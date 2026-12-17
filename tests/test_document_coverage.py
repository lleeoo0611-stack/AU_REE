import json
from datetime import UTC, date
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from pypdf import PdfWriter

from ingestion.documents import Listing, acquire
from ingestion.local_importer import Rights
from ingestion.reference_resolver import references
from ingestion.registry import Registry

AT = date(2026, 12, 16)
LOCAL = Rights(basis="synthetic", license_status="RESTRICTED", acquire=True, retain=True)


def item(key="ABC1", day="2026-12-01", symbol="ABC", **kw):
    return Listing.model_validate_json(
        json.dumps(
            dict(symbol=symbol, documentKey=key, headline="Annual Report", date=day + "T09:00:00Z")
            | kw
        )
    )


def pdf():
    buf = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(700, 500)
    writer.write(buf)
    return buf.getvalue()


def run(tmp_path, items, *, pages=("No citation",), blocked=(), depth=1, live=True, request=None):
    seen = []

    def respond(req):
        seen.append(str(req.url))
        return (
            request(req)
            if request
            else httpx.Response(200, content=pdf(), headers={"Content-Type": "application/pdf"})
        )

    events, links = acquire(
        Registry(tmp_path),
        tmp_path / "drop",
        items,
        {i.uid: LOCAL for i in items if i.uid not in blocked},
        AT,
        depth=depth,
        live=live,
        transport=httpx.MockTransport(respond),
        pause=lambda _: None,
        reader=lambda _: list(pages),
    )
    return events, links, seen


def test_issuer_date_and_bounded_follow(tmp_path):
    a = item()
    b = item("ABC2", "2025-01-01", seed=False)
    c = item("DEF1", "2025-01-01", "DEF", seed=False)
    d = item("ABC3", "2024-01-01", seed=False)
    pages = ["Refer to ASX announcement dated 1 January 2025.", "ASX release 01/01/2024"]
    events, links, seen = run(tmp_path, [a, b, c, d, a], pages=pages, depth=0)
    assert len(seen) == len(events) == 1 and len(links) == 2
    assert links[0].candidates == [b.uid] and links[0].page == 1
    events, links, seen = run(tmp_path, [a, b, c, d], pages=pages, depth=2)
    assert len(events) == 3 and len(seen) == 2
    assert len({e.occurrence_id for e in events}) == 3 and len({e.sha256 for e in events}) == 1
    assert all(e.status == "REGISTERED" for e in events)
    again, _, seen = run(tmp_path, [a, b, c, d], pages=pages, depth=2, live=False)
    assert again == events and not seen


def test_permission_refusal_future_and_ambiguous(tmp_path):
    a = item()
    b = item("B", "2025-02-21", seed=False)
    c = item("C", "2025-02-21", seed=False)
    d = item("D", "2026-12-23")
    e = item("E")
    events, links, seen = run(
        tmp_path, [a, b, c, d, e], blocked=[e.uid], pages=["ASX announcement dated 21st Feb 2025."]
    )
    assert len(seen) == 1 and links[0].status == "AMBIGUOUS"
    assert {r.status for r in events} == {"REGISTERED", "SOURCE_RESTRICTED"}
    assert len(links[0].candidates) == 2


def test_stream_failure_and_fingerprint(tmp_path):
    a, b = item(), item("ABC2")
    events, _, seen = run(tmp_path, [a, b], request=lambda _: httpx.Response(403))
    assert len(seen) == 1 and all(e.status != "REGISTERED" for e in events)
    assert not list((tmp_path / "raw/pdf").glob("*.pdf"))
    bad = item(sha256="0" * 64)
    events, _, _ = run(tmp_path, [bad])
    assert events[0].status == "INVALID_SOURCE" and not list((tmp_path / "raw/pdf").glob("*.pdf"))


def test_unknown_hosts_and_mismatched_keys():
    for url in (
        "https://other.invalid/2.pdf",
        "https://hermes-cdn.investorhub.com/announcement-pdfs/asx/3.pdf",
    ):
        with pytest.raises(ValueError):
            item("2", provider="InvestorHub", url=url)
    with pytest.raises(ValueError):
        item("../bad")


def test_reference_qualifiers_timezone_and_date():
    source = item()
    other = item("B", date="2025-02-20T23:00:00Z", seed=False)
    pages = [
        "ASX Announcement\n21 February 2025",
        "ASX: XYZ announcement 1 January 2024",
        "ASX release 31/02/2025",
        "Ore Reserve as at 2 June 2023",
        "ASX release 2027-01-01",
        "ASX announcement 3 Mar 2025",
    ]
    links = references(source, pages, [source, other])
    assert [(r.page, r.status) for r in links] == [(1, "DATE_CANDIDATE"), (6, "UNRESOLVED")]
    assert links[0].candidates == [other.uid]


def test_conflicting_event_cannot_replace_original(tmp_path):
    with pytest.raises(ValueError, match="Conflicting"):
        run(tmp_path, [item(), item(headline="Replacement")])


def test_separate_prior_evidence_signals_and_spatial_observations():
    from ingestion.coverage_planner import baseline, plan, scanner
    from ingestion.documents import Event

    roster, prior = baseline()
    inspect = scanner(roster)
    projects = [c for c in roster if c.issuer == "HAS"]
    assert len(projects) == 2
    ids = [str(p.project_id) for p in projects]
    pages = [
        projects[0].project_name + " Mineral Resource MREO 300 ppm",
        "NdPr 400 ppm",
        projects[1].project_name + " Grade TREO-CeO2",
    ]
    mentions = inspect("HAS", pages)
    assert mentions[ids[0]]["mreo"] == 1 and "ndpr" not in mentions[ids[0]]
    assert "mreo" not in mentions[ids[1]] and "treo" not in mentions[ids[1]]
    assert not inspect("XYZ", pages)
    assert len(plan(roster, prior, [])) == 17
    events = [
        Event(
            uid="Local/HAS/doc",
            kind="RESOURCE",
            status="REGISTERED",
            depth=0,
            sha256="a" * 64,
            mentions=mentions,
        )
    ]
    profile = plan(roster, prior, events * 2)[ids[0]]
    assert profile["documents"] == 1
    assert profile["fields"]["mreo"] == "SEARCH_HIT"
    assert profile["fields"]["ndpr"] == "INSUFFICIENT_EVIDENCE"
    assert profile["fields"]["port"] == "OBSERVATION_ONLY"
    assert "mreo" in profile["search"]["RESOURCE"]
    assert profile["exclusion"] == "HISTORICAL_ONLY"


def test_cannot_promote_conflicts_or_mix_baselines(tmp_path):
    from ingestion.coverage_planner import baseline, plan

    roster, prior = baseline()
    matrix = plan(roster, prior, [])
    assert len({str(c.project_id) for c in roster} & matrix.keys()) == 17
    assert not any("APPROVED" in r["fields"].values() for r in matrix.values())
    assert any(r["fields"]["contained_treo"] == "UNIT_CONFLICT" for r in matrix.values())
    assert any(
        r["fields"]["treo_y"] == "LITERAL_ONLY" and r["fields"]["treo"] == "INSUFFICIENT_EVIDENCE"
        for r in matrix.values()
    )
    bad = tmp_path / "manifest.json"
    bad.write_bytes(Path("config/pilot_evidence.json").read_bytes() + b" ")
    with pytest.raises(ValueError, match="manifest"):
        baseline(evidence=bad)


def test_budget_serves_seed_documents_first(tmp_path):
    src = item()
    other = item("Z", symbol="XYZ")
    ref = item("ref", "2025-11-08", seed=False)
    events, _ = acquire(
        Registry(tmp_path),
        tmp_path,
        [src, ref, other],
        {x.uid: LOCAL for x in (src, ref, other)},
        AT,
        limit=2,
        live=True,
        reader=lambda _: ["ASX announcement dated 8 November 2025"],
        pause=lambda _: None,
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200, content=pdf(), headers={"Content-Type": "application/pdf"}
            )
        ),
    )
    assert {e.uid for e in events if e.status == "REGISTERED"} == {src.uid, other.uid}
    assert events[-1].status == "BUDGET_LIMIT"


def test_local_catalog_roundtrip(tmp_path):
    import csv
    from hashlib import sha256

    from au_ree.cli import main

    blob = pdf()
    src = item(
        symbol="HAS",
        provider="Local",
        url="https://example.org/issuer.pdf",
        sha256=sha256(blob).hexdigest(),
    )
    path = tmp_path / (src.uid + ".pdf")
    path.parent.mkdir(parents=True)
    path.write_bytes(blob)
    listing = tmp_path / "list.json"
    listing.write_text(json.dumps([src.model_dump(mode="json")]))
    grants = tmp_path / "grants.json"
    grants.write_text(json.dumps({src.uid: LOCAL.model_dump()}))
    for n in range(2):
        main(
            [
                "coverage",
                "--catalog",
                str(listing),
                "--directory",
                str(tmp_path),
                "--rights",
                str(grants),
                "--root",
                str(tmp_path / "research"),
                "--output",
                str(tmp_path / str(n)),
                "--as-of",
                str(AT),
            ]
        )
    for name in ("coverage.csv", "report.json"):
        assert (tmp_path / "0" / name).read_bytes() == (tmp_path / "1" / name).read_bytes()
    report = json.loads((tmp_path / "0/report.json").read_bytes())
    assert report["summary"]["unique_pdfs"] == 1
    assert report["events"][0]["status"] == "OCR_REQUIRED"
    assert len(list(csv.DictReader((tmp_path / "0/coverage.csv").open()))) == 17
    assert not list(tmp_path.rglob("*.gpkg"))


def test_observation_has_no_fictional_publication_date(tmp_path):
    from hashlib import sha256

    raw = pdf()
    doc = item(
        "UNDATED",
        provider="Local",
        url="https://local.example/abc",
        date=None,
        observed_on="2025-01-01",
        sha256=sha256(raw).hexdigest(),
    )
    folder = tmp_path / "drop"
    folder.mkdir()
    (folder / "UNDATED.pdf").write_bytes(raw)
    events, links, seen = run(
        tmp_path, [doc, item()], pages=["ASX announcement dated 1 January 2025"]
    )
    assert len(links) == 1 and links[0].status == "UNRESOLVED"
    record = next(e for e in events if e.uid == doc.uid)
    assert record.status == "OBSERVED_ONLY" and record.occurrence_id is None
    assert len(seen) == 1 and not Registry(tmp_path).history("Local", "ABC/UNDATED")
    with pytest.raises(ValueError):
        item(date=None, observed_on="2025-01-01")


def test_exact_title_resolves_only_distinct_match():
    candidates = [
        item("B", "2025-01-01", headline="Updated Mineral Resource Estimate"),
        item("C", "2025-01-01", headline="Quarterly Activities Report"),
    ]
    one, two = references(
        item(),
        [
            "ASX release 1 Jan 2025: Updated Mineral Resource Estimate",
            "ASX release dated 1 Jan 2025 – Quarterly Activities",
        ],
        candidates,
    )
    assert one.status == "TITLE_CANDIDATE" and one.candidates == [candidates[0].uid]
    assert two.status == "AMBIGUOUS"


def test_existing_receipt_rejects_silent_source_replacement(tmp_path):
    src = item()
    run(tmp_path, [src])
    path = tmp_path / "drop" / (src.uid + ".pdf")
    path.write_bytes(b"%PDF-damaged")
    events, _, seen = run(tmp_path, [src])
    assert not seen and events[0].status == "INVALID_SOURCE"
    assert len(Registry(tmp_path).history("MarkitDigital", "ABC/ABC1")) == 1


def test_markit_import_and_directory_escape(tmp_path):
    from au_ree.coverage import read_catalog

    row = dict(
        symbol="ABC",
        documentKey="xyz",
        date="2026-01-01T00:00:00Z",
        headline="Update",
        status="LISTED",
    )
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([row]))
    (src,) = read_catalog(manifest)
    assert src.uid == "MarkitDigital/ABC/xyz"
    manifest.write_text(json.dumps([row | dict(status="DOWNLOADED")]))
    with pytest.raises(ValueError):
        read_catalog(manifest)
    drop = tmp_path / "drop"
    drop.mkdir()
    (drop / "MarkitDigital").symlink_to(tmp_path)
    events, _, seen = run(tmp_path, [src])
    assert not seen and events[0].status == "INVALID_SOURCE"


def test_no_false_tonnage_from_mount():
    from ingestion.coverage_planner import baseline, scanner

    roster, _ = baseline()
    hit = scanner(roster)("LYC", ["Mt Weld Project, Western Australia"])
    assert "tonnage" not in next(iter(hit.values()))


def test_research_indexes_reconcile():
    import csv
    from collections import Counter
    from hashlib import sha256

    from ingestion.coverage_planner import FIELDS

    folder = Path("tests/evaluation")
    metrics = json.loads((folder / "document_metrics.json").read_text())
    assert metrics["use"] == "RESEARCH_ONLY"
    rows = {}
    for name, digest in metrics["files"].items():
        assert sha256((folder / name).read_bytes()).hexdigest() == digest
        with (folder / name).open() as f:
            rows[name] = list(csv.DictReader(f))
    sources = rows["document_sources.csv"]
    totals = metrics["summary"]
    assert Counter(r["status"] for r in sources) == totals["event_status"]
    assert len({r["sha256"] for r in sources if r["sha256"]}) == totals["unique_pdfs"]
    assert (
        sum(int(r["mentions"]) for r in rows["reference_search.csv"])
        == totals["citations"]["UNRESOLVED"]
    )
    assert len(rows["citation_candidates.csv"]) + totals["citations"]["UNRESOLVED"] == sum(
        totals["citations"].values()
    )
    assert len(rows["coverage.csv"]) == 17
    assert (
        Counter(row[field] for row in rows["coverage.csv"] for field in FIELDS) == metrics["fields"]
    )
    for row in rows["coverage.csv"]:
        documents = [r for r in sources if row["project_id"] in r["projects"].split()]
        assert all(r["source"].split("/")[1] == row["issuer"] for r in documents)
        assert len({r["sha256"] for r in documents}) == int(row["documents"])
        assert len({r["sha256"] for r in documents if r["status"] == "REGISTERED"}) == int(
            row["registered"]
        )


def test_separate_local_exchange_and_cross_provider_duplicate():
    from datetime import datetime

    stamp = datetime(2026, 1, 2, 20, tzinfo=UTC)
    base = dict(symbol="XYZ", documentKey="x", headline="Mineral Resource Update", date=stamp)
    uk = Listing(
        **base,
        provider="Local",
        url="https://issuer.example/report.pdf",
        sha256="a" * 64,
        exchange="LSE",
    )
    assert uk.day == date(2026, 1, 2)
    other = Listing(**base)
    page = ["ASX release 3 January 2026"]
    assert not references(uk, page, [other])
    assert references(other, page, [uk])[0].status == "UNRESOLVED"
    us = uk.model_copy(update={"exchange": "ASX"})
    assert references(other, page, [us])[0].status == "UNRESOLVED"
    with pytest.raises(ValueError):
        Listing(**base, exchange="LSE")
