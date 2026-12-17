import csv
import json
from hashlib import sha256
from io import BytesIO

import pytest
from pypdf import PdfWriter

from au_ree import tables
from au_ree.cli import main

PROSE = """Yangibana Mineral Resource statement
Category       Tonnes (Mt)       TREO (ppm)       TREO (kt)
Measured           2                1000              2
Inferred           3                1000              8"""


def setup(tmp_path, monkeypatch, *, london=False):
    buf = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=400, height=400)
    writer.write(buf)
    contents = buf.getvalue()
    catalog = []
    rights = {}
    for key in ("event", "repeat", "observation", "denied"):
        record = dict(
            symbol="HAS",
            documentKey=key,
            headline="Annual Report",
            provider="Local",
            url=f"https://example.org/{key}.pdf",
            sha256=sha256(contents).hexdigest(),
        )
        if key == "observation":
            record["observed_on"] = "2026-10-15"
        else:
            record["date"] = "2026-10-15T08:00:00+11:00"
            if london:
                record.update(date="2026-12-17T19:15:00Z", exchange="LSE")
        catalog.append(record)
        if key != "denied":
            rights["Local/HAS/" + key] = dict(
                license_status="RESTRICTED", acquire=True, retain=True, basis="Fixture"
            )
            (tmp_path / (key + ".pdf")).write_bytes(contents)
    (tmp_path / "catalog").write_text(json.dumps(catalog))
    (tmp_path / "rights").write_text(json.dumps(rights))
    monkeypatch.setattr("au_ree.coverage.native", lambda data: [PROSE])
    with pytest.raises(SystemExit, match="1"):
        main(
            [
                "coverage",
                "--directory",
                str(tmp_path),
                "--root",
                str(tmp_path / "root"),
                "--catalog",
                str(tmp_path / "catalog"),
                "--rights",
                str(tmp_path / "rights"),
                "--as-of",
                "2026-12-17",
                "--output",
                str(tmp_path / "coverage"),
            ]
        )
    monkeypatch.setattr(tables, "poppler", lambda data: [PROSE])
    monkeypatch.setattr(tables, "native_pages", lambda data, selected: {1: PROSE})
    monkeypatch.setattr(tables, "which", lambda tool: "fixture")
    return [
        "tables",
        "--root",
        str(tmp_path / "root"),
        "--catalog",
        str(tmp_path / "catalog"),
        "--report",
        str(tmp_path / "coverage/report.json"),
        "--rights",
        str(tmp_path / "rights"),
        "--output",
    ]


def test_batch_uses_distinct_receipts_once_per_blob_and_replays(tmp_path, monkeypatch):
    args = setup(tmp_path, monkeypatch)
    for run in ("a", "b"):
        main([*args, str(tmp_path / run)])
    for name in (
        "resource_rows.json",
        "table_projects.csv",
        "table_documents.csv",
        "table_metrics.json",
    ):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    summary = json.loads((tmp_path / "a/table_metrics.json").read_bytes())
    assert summary["documents"] == 1 and summary["events"] == 2 and summary["published"] == 0
    assert summary["status"] == {"MASS_PASS": 1, "CONFLICT": 1}
    assert summary["skipped"] == {"OBSERVED_ONLY": 1, "SOURCE_RESTRICTED": 1}
    assert summary["corroborated"] == 2
    with (tmp_path / "a/table_projects.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 17
    assert sum(int(r["documents_with_rows"]) for r in rows) == 1
    assert not list(tmp_path.rglob("*.gpkg"))
    [issue] = json.loads((tmp_path / "root/review/review_queue.json").read_bytes())
    assert issue["error_code"] == "MASS_BALANCE_ERROR"
    with pytest.raises(FileExistsError):
        main([*args, str(tmp_path / "a")])


@pytest.mark.parametrize(
    "action",
    ["sha256", "uid", "duplicate", "bytes", "rights", "time", "pages", "roster", "catalog"],
)
def test_cannot_silently_rebind_or_use_newer_documents(tmp_path, monkeypatch, action):
    args = setup(tmp_path, monkeypatch)
    path = tmp_path / "coverage/report.json"
    report = json.loads(path.read_bytes())
    target = next(e for e in report["events"] if e["status"] == "REGISTERED")
    if action == "bytes":
        next((tmp_path / "root/raw/pdf").glob("*.pdf")).write_bytes(b"Other")
    elif action == "catalog":
        (tmp_path / "catalog").write_text("[]")
    elif action == "rights":
        (tmp_path / "rights").write_text("{}")
    elif action == "duplicate":
        report["events"].append(target)
    elif action == "roster":
        report["inputs"]["roster"] = "f" * 64
    elif action == "time":
        report["as_of"] = "2026-10-01"
    elif action == "pages":
        target["pages"] += 1
    else:
        target[action] = "b" * 64
    path.write_text(json.dumps(report))
    with pytest.raises((ValueError, PermissionError)):
        main([*args, str(tmp_path / "out")])
    assert not (tmp_path / "out").exists()


def test_native_sequence_must_be_unambiguous_and_in_order():
    assert tables.corroborates("Indicated    30.5  500  9", "Indicated\n30.5 500 9")
    assert not tables.corroborates("Indicated    30.5  500  9", "Indicated 30.5 9 500")
    assert not tables.corroborates("Inferred 5 700", "Inferred 5 700 Inferred 5 700")
    assert not tables.corroborates("Measured 5 700", "Measured 5 7000")


def test_alternate_bases_and_prose_are_separate_search_leads():
    page = """Table 1 Mineral Resource Estimate
Class    Tonnes    TREO + Y2O3
          Mt           ppm
Indicated  12        1,210
Inferred Mineral Resource of 22 Mt at 200 ppm TREO"""
    reports = tables.additional_leads([page], [])
    assert [r["kind"] for r in reports] == ["COMBINED_OXIDE", "PROSE"]
    assert reports[0]["fields"]["treo_y_ppm"] == "1,210"
    assert reports[1]["page"] == 1
    assert reports[1]["status"] == "LITERAL_ONLY"


def test_measured_document_indexes_reconcile_with_coverage():
    from pathlib import Path

    folder = Path("tests/evaluation")
    metrics = json.loads((folder / "table_metrics.json").read_bytes())

    def read(name):
        with (folder / name).open() as stream:
            return list(csv.DictReader(stream))

    for name in ("table_documents.csv", "table_projects.csv"):
        assert sha256((folder / name).read_bytes()).hexdigest() == metrics["files"][name]
    documents = read("table_documents.csv")
    registered = {r["sha256"] for r in read("document_sources.csv") if r["status"] == "REGISTERED"}
    assert len(documents) == metrics["documents"] == len(registered)
    assert {r["sha256"] for r in documents} == registered
    assert metrics["published"] == 0
    assert metrics["use"] == "RESEARCH_ONLY"
    assert sum(int(d["events"]) for d in documents) == metrics["events"]
    assert sum(int(d["rows"]) for d in documents) == sum(metrics["status"].values())
    assert sum(int(d["rejected"]) for d in documents) == sum(metrics["rejected"].values())
    assert sum(int(d["additional"]) for d in documents) == sum(metrics["additional"].values())
    assert sum(int(d["corroborated"]) for d in documents) == metrics["corroborated"]
    projects = read("table_projects.csv")
    assert sum(int(d["rows"]) for d in projects) + metrics["without_unique_project"] == sum(
        metrics["status"].values()
    )
    for project, entry in zip(projects, read("coverage.csv"), strict=True):
        assert entry["project_id"] == project["project_id"]
        assert project["documents"] == entry["registered"]


def test_london_publication_does_not_shift_to_the_following_sydney_day(tmp_path, monkeypatch):
    args = setup(tmp_path, monkeypatch, london=True)
    main([*args, str(tmp_path / "out")])
    summary = json.loads((tmp_path / "out/table_metrics.json").read_bytes())
    assert summary["events"] == 2


@pytest.mark.parametrize(
    "caption,prefix,expected",
    [
        ("Mineral Resources", "Measured + Indicated", ()),
        ("Mineral Resources", "Total", ()),
        ("Mineral Resources", "Total Inferred", ("AMBIGUOUS_CATEGORY",)),
        ("Mineral Resources", "Measured Sub-Total", ("AMBIGUOUS_CATEGORY",)),
        ("Mineral Resources, comparison across years", "Measured", ("COMPARISON_SCOPE",)),
        ("Mineral Resources of selected peers", "Inferred", ("COMPARISON_SCOPE",)),
        ("Mineral Resources", "Indicated", ()),
    ],
)
def test_context_alerts_do_not_silently_reclassify_a_reading(caption, prefix, expected):
    assert tables.context_flags(caption, prefix) == expected


def test_readback_excludes_summaries_and_does_not_pass_parser_answers(monkeypatch):
    from evaluation import vertify_table_readback as rb

    target = PROSE.replace("Measured", "Total   ")
    pages = [target]
    seen = []

    def inspect(model, task, headers, source):
        seen.append((task, headers, source))
        return {"ore_tonnage": "3", "treo_grade": "100"}

    monkeypatch.setattr(rb, "ask", inspect)
    report = rb.check_one(None, pages, 2)
    assert report["page"] == 1 and report["line"] == 4
    assert report["tonnage_agrees"] and not report["grade_agrees"]
    assert report["status"] == "CONFLICT"
    assert "1000" not in str(report)
    [(task, headers, source)] = seen
    assert not headers and "1000" not in str(task)
    assert source.endswith(pages[0].splitlines()[-1])
    assert "Total" not in source
    with pytest.raises(ValueError):
        rb.check_one(None, pages, 3)
    assert rb.check_one(None, [target.rsplit("\n", 1)[0]], 1) == {"status": "SUMMARY_ONLY"}


def test_readback_fails_closed_before_loading_weights(tmp_path):
    from evaluation import vertify_table_readback as rb

    with pytest.raises(SystemExit):
        rb.main(
            [
                "--directory",
                str(tmp_path),
                "--rights",
                str(tmp_path / "rights"),
                "--models",
                str(tmp_path),
                "--output",
                str(tmp_path / "result"),
            ]
        )
    assert not (tmp_path / "result").exists()


def test_page_projection_is_cached_and_conservative():
    calls = []

    def match(symbol, pages):
        calls.append(symbol)
        return {"first": {}} if pages == ["one"] else {"first": {}, "second": {}}

    resolve = tables._project_lookup({"ABC"}, ["one", "two"], match)
    assert resolve(1) == resolve(1) == "first"
    assert resolve(2) is None
    assert tables._project_lookup({"ABC", "DEF"}, ["one"], match)(1) is None
    assert calls == ["ABC", "ABC"]


def test_readback_changed_grants_fail_before_inference(tmp_path, monkeypatch):
    from evaluation import vertify_table_readback as rb

    grants = tmp_path / "rights"
    grants.write_text("{}")
    monkeypatch.setattr(rb, "load_model", lambda *_: pytest.fail("Unexpected model load"))
    with pytest.raises(ValueError, match="permissions"):
        rb.main(
            [
                "--live",
                "--directory",
                str(tmp_path),
                "--rights",
                str(grants),
                "--models",
                str(tmp_path),
                "--output",
                str(tmp_path / "result"),
            ]
        )


def test_model_readbacks_bind_the_same_complete_sample_and_summary():
    from collections import Counter
    from pathlib import Path

    folder = Path("tests/evaluation")
    result = json.loads((folder / "table_readback.json").read_bytes())
    selection = folder / "table_documents.csv"
    with selection.open() as f:
        eligible = {r["sha256"] for r in csv.DictReader(f) if int(r["rows"])}
    assert set(result) == {"small", "large"}
    assert result["small"]["weights"] != result["large"]["weights"]
    for batch in result.values():
        assert batch["use"] == "RESEARCH_ONLY"
        assert batch["selection_sha256"] == sha256(selection.read_bytes()).hexdigest()
        checks = batch["checks"]
        assert set(checks) == eligible
        rows = [row for row in checks.values() if row["status"] != "SUMMARY_ONLY"]
        assert batch["summary"] == dict(
            documents=len(eligible),
            calls=len(rows),
            incomplete=sum(r["incomplete"] for r in rows),
            both=sum(r["tonnage_agrees"] and r["grade_agrees"] for r in rows),
            tonnage=sum(r["tonnage_agrees"] for r in rows),
            grade=sum(r["grade_agrees"] for r in rows),
            parser_status=Counter(v["status"] for v in checks.values()),
        )
    for key, small in result["small"]["checks"].items():
        large = result["large"]["checks"][key]
        for field in ("line", "page", "source_sha256", "status"):
            assert small.get(field) == large.get(field)


def test_unattributed_readings_are_quarantined_even_with_good_arithmetic(tmp_path, monkeypatch):
    args = setup(tmp_path, monkeypatch)
    page = PROSE.replace("Yangibana", "Unknown")
    monkeypatch.setattr(tables, "poppler", lambda data: [page])
    monkeypatch.setattr(tables, "native_pages", lambda data, selected: {1: page})
    for name in ("first", "second"):
        main([*args, str(tmp_path / name)])
    checks = json.loads((tmp_path / "root/review/review_queue.json").read_bytes())
    assert sum(c["error_code"] == "PROJECT_UNRESOLVED" for c in checks) == 2
    assert all(c["status"] == "REVIEW_REQUIRED" for c in checks)
    summary = json.loads((tmp_path / "first/table_metrics.json").read_bytes())
    assert summary["corroborated_mass_details"] == 1
    assert summary["without_unique_project"] == 2
    assert summary["corroborated_mass_project_leads"] == summary["published"] == 0


def test_opt_in_recovery_is_read_only_and_keeps_existing_results(tmp_path, monkeypatch):
    from extraction.document_layout import LayoutCache

    args = setup(tmp_path, monkeypatch)
    main([*args, str(tmp_path / "baseline")])
    cache = tmp_path / "cache"
    target = tmp_path / "hybrid"
    with pytest.raises(FileNotFoundError):
        main([*args, str(target), "--layout-cache", str(cache)])
    assert not target.exists()
    digest = sha256((tmp_path / "event.pdf").read_bytes()).hexdigest()
    doc = {
        "origin": {"binary_hash": int(digest[-16:], 16)},
        "pages": {"1": {"page_no": 1, "size": {"width": 400, "height": 400}}},
        "texts": [],
        "tables": [],
        "pictures": [],
        "au_ree_grade": "poor",
    }
    store = LayoutCache(cache)
    store.save_page(digest, 1, doc, ())
    with pytest.raises(FileNotFoundError):
        main([*args, str(target), "--layout-cache", str(cache)])
    store.save_words(digest, 1, store.page(digest, 1).checksum, ())
    main([*args, str(target), "--layout-cache", str(cache)])
    result = json.loads((target / "layout_candidates.json").read_bytes())[digest]
    assert not result["recovery"]["publishable"]
    assert len(result["recovery"]["candidates"]) == 2
    assert result["pages"]["1"]["ocr_reasons"]
    assert not (tmp_path / "baseline/semantic_rows.json").exists()
    rows = json.loads((target / "semantic_rows.json").read_bytes())[digest]
    assert [r["candidate_index"] for r in rows] == [0, 1]
    assert [r["context"]["category"] for r in rows] == ["MEASURED", "INFERRED"]
    assert all(not r["publishable"] for r in rows)
    assert (
        rows[0]["ore"]["normalized_unit"] == "Mt" and rows[0]["treo"]["normalized_value"] == "1000"
    )
    assert rows[0]["status"] == "READING"
    metrics = json.loads((target / "table_metrics.json").read_bytes())
    assert metrics["semantics"]["candidates"] == 2
    assert metrics["published"] == 0
    assert (
        metrics["files"]["semantic_rows.json"]
        == sha256((target / "semantic_rows.json").read_bytes()).hexdigest()
    )

    assert (target / "resource_rows.json").read_bytes() == (
        tmp_path / "baseline/resource_rows.json"
    ).read_bytes()
    assert not list(tmp_path.rglob("*.gpkg"))


def test_separate_layout_ocr_workers_then_replay_without_assets(tmp_path, monkeypatch):
    from extraction import document_layout

    calls = []

    class Parser:
        def __init__(self, assets):
            calls.append("docling")

        def convert(self, data, page_range):
            return {
                "origin": {"binary_hash": int(sha256(data).hexdigest()[-16:], 16)},
                "pages": {"1": {"page_no": 1, "size": {"width": 400, "height": 400}}},
                "texts": [],
                "tables": [],
                "pictures": [],
            }

    class OCR:
        def __init__(self, assets):
            calls.append("paddle")

        def read(self, data, n):
            return []

    monkeypatch.setattr(document_layout, "DoclingParser", Parser)
    monkeypatch.setattr(document_layout, "PaddleReader", OCR)
    monkeypatch.setattr(document_layout, "include_images", lambda data, pages: pages)
    base = setup(tmp_path, monkeypatch)[:-1] + ["--layout-cache", str(tmp_path / "cache")]
    prepare = [*base, "--layout-assets", str(tmp_path / "assets"), "--prepare"]
    with pytest.raises(FileNotFoundError):
        main([*prepare, "ocr"])
    main([*prepare, "layout"])
    assert calls == ["docling"]
    main([*prepare, "ocr"])
    assert calls == ["docling", "paddle"]
    main([*base, "--output", str(tmp_path / "final")])
    assert calls == ["docling", "paddle"]
    assert not list(tmp_path.rglob("*.gpkg"))
    assert (tmp_path / "final/layout_candidates.json").exists()
    assert len(list(tmp_path.rglob("*.layout.json"))) == 1
    assert len(list(tmp_path.rglob("*.words.json"))) == 1


def test_quarantined_semantics_preserve_source_and_issue_identity(tmp_path):
    from extraction.table_semantics import interpret
    from test_layout_recovery import DIGEST, layout, run
    from test_table_semantics import HEAD, UNITS, table
    from validation.review_queue import ReviewQueue

    t = table(HEAD, [("Indicated or Inferred", "2", "1500")])
    raw = "Indicated or Inferred 2 1500"
    result = run(raw, layout(t))
    queue = ReviewQueue(tmp_path / "review.json")
    rows = interpret(result, [raw], UNITS)
    assert len(rows) == 1 and rows[0].status == "UNRESOLVED"
    for _ in range(2):
        tables.record_semantic_issues(queue, DIGEST, rows)
    [event] = json.loads(queue.path.read_bytes())
    assert event["error_code"] == "UNRESOLVED_CATEGORY"
    assert event["source_hash"] == DIGEST and rows[0].candidate_id in event["review_reason"]
    assert event["status"] == "REVIEW_REQUIRED"


def test_native_semantics_is_explicit_offline_and_does_not_upgrade_a_mass_error(
    tmp_path, monkeypatch
):
    args = setup(tmp_path, monkeypatch)
    paths = [tmp_path / "text", tmp_path / "again"]
    for path in paths:
        main([*args, str(path), "--native-semantics"])
    summary = json.loads((paths[0] / "table_metrics.json").read_bytes())
    assert summary["semantics"]["mode"] == "TEXT_ONLY" and summary["layout"]["selected_pages"] == 0
    assert summary["semantics"]["status"] == {"READING": 1, "UNRESOLVED": 1}
    assert summary["semantics"]["reasons"] == {"MASS_BALANCE_ERROR": 1}
    assert (paths[0] / "semantic_rows.json").read_bytes() == (
        paths[1] / "semantic_rows.json"
    ).read_bytes()
    with pytest.raises(SystemExit, match="2"):
        main(
            [
                *args,
                str(tmp_path / "mixed"),
                "--layout-cache",
                str(tmp_path / "cache"),
                "--native-semantics",
            ]
        )
