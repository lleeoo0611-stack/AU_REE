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


def setup(tmp_path, monkeypatch):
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
    "action", ["sha256", "uid", "duplicate", "bytes", "rights", "time", "pages", "roster"]
)
def test_cannot_silently_rebind_or_use_newer_documents(tmp_path, monkeypatch, action):
    args = setup(tmp_path, monkeypatch)
    path = tmp_path / "coverage/report.json"
    report = json.loads(path.read_bytes())
    target = next(e for e in report["events"] if e["status"] == "REGISTERED")
    if action == "bytes":
        next((tmp_path / "root/raw/pdf").glob("*.pdf")).write_bytes(b"Other")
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
