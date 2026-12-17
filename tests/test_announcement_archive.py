import csv
from datetime import date
from hashlib import sha256

import pytest

from ingestion.announcement_archive import parse_index, reconcile


def document(body, symbol="XYZ"):
    return f"""Released between 01/01/2026 and 31/12/2026
    <table><caption>Announcements released as {symbol}</caption>
    <tr><th>Date</th></tr>{body}</table>""".encode()


ROW = """<tr><td>02/01/2026<br><span class="dates-time">8:40 am</span></td>
    <td></td><td><a href="/asx/v2/statistics/displayAnnouncement.do?display=pdf&amp;idsId=01234567">
    Exploration &amp; Resource Update<br><img><span class="page">12 pages</span></a>
    </td></tr>"""


def test_annual_index_time_zone_and_identity():
    result = parse_index(document(ROW), "XYZ", 2026)
    assert len(result) == 1
    hit = result[0]
    assert hit.published_at.isoformat() == "2026-01-02T08:40:00+11:00"
    assert hit.title == "Exploration & Resource Update"
    assert hit.key == "01234567" and hit.pages == 12
    blank = b"Released between 01/01/2026 and 31/12/2026 No announcements were released by XYZ during your search period."
    assert parse_index(blank, "XYZ", 2026) == []


@pytest.mark.parametrize(
    "page",
    [
        b"access denied",
        document(ROW, "ABC"),
        document(ROW + ROW),
        document(ROW.replace("02/01/2026", "02/01/2025")),
        document(ROW.replace("8:40 am", "invalid")),
        document(ROW.replace("/asx/v2", "https://untrusted.example/asx/v2")),
        document(ROW.replace("12 pages", "unknown")),
    ],
)
def test_archive_rejects_partial_and_aliased_index(page):
    with pytest.raises(ValueError):
        parse_index(page, "XYZ", 2026)


def test_reconcile_preserves_dates_multiplicity_and_missing_cache(tmp_path):
    queue = tmp_path / "queue.csv"
    queue.write_text(
        "issuer,cited_on,mentions\nXYZ,2026-01-02,5\nXYZ,2026-01-03,1\nXYZ,2025-05-02,3\n"
    )
    path = tmp_path / "XYZ2026.html"
    path.write_bytes(document(ROW + ROW.replace("01234567", "01234568")))
    out = tmp_path / "result.csv"
    reconcile(queue, tmp_path, out, date(2026, 1, 4))
    with out.open() as stream:
        rows = list(csv.DictReader(stream))
    assert [r["status"] for r in rows] == ["NO_INDEX", "MULTIPLE", "NO_MATCH"]
    assert rows[1]["ids"] == "01234567 01234568"
    assert rows[1]["index_sha256"] == sha256(path.read_bytes()).hexdigest()
    assert sum(int(r["mentions"]) for r in rows) == 9
    assert all(r["issuer"] == "XYZ" for r in rows)
    with pytest.raises(FileExistsError):
        reconcile(queue, tmp_path, out, date(2026, 1, 4))
    path.write_bytes(document(ROW))
    reconcile(queue, tmp_path, tmp_path / "one.csv", date(2026, 1, 4))
    assert "SINGLE" in (tmp_path / "one.csv").read_text()


@pytest.mark.parametrize(
    "line",
    [
        "../XYZ,2026-01-02,1",
        "XYZ,2027-01-01,1",
        "XYZ,2026-01-02,0",
        "XYZ,2026-01-02,2\nXYZ,2026-01-02,2",
    ],
)
def test_bad_queue_fails_before_export(tmp_path, line):
    queue = tmp_path / "queue.csv"
    queue.write_text("issuer,cited_on,mentions\n" + line + "\n")
    with pytest.raises(ValueError):
        reconcile(queue, tmp_path, tmp_path / "out", date(2026, 2, 3))
    assert not (tmp_path / "out").exists()


def test_archive_indexes_cover_exact_queue_and_bound_events():
    from pathlib import Path

    def load(name):
        with (Path("tests/evaluation") / name).open() as stream:
            return list(csv.DictReader(stream))

    requests = load("reference_search.csv")
    for request, out in zip(requests, load("announcement_matches.csv"), strict=True):
        assert request.items() <= out.items()
        ids = out["ids"].split()
        assert ids == sorted(set(ids))
        assert out["status"] == (
            "NO_MATCH" if not ids else "SINGLE" if len(ids) == 1 else "MULTIPLE"
        )
        assert len(out["index_sha256"]) == 64 and request["issuer"] in out["index_url"]
    local = {
        r["source"]: r
        for r in load("document_sources.csv")
        if r["source"].startswith("Local/") and r["status"] == "REGISTERED"
    }
    for entry in load("release_sources.csv"):
        registered = local.pop(entry["source"])
        for field in ("published_at", "sha256", "pages"):
            assert registered[field] == entry[field]
        assert entry["metadata_url"].startswith("https://")
        assert len(entry["metadata_sha256"]) == 64
    assert not local


def test_evidence_requires_matching_symbol_report_period_and_title():
    from ingestion.announcement_archive import check_cover

    cover = "Annual report 2025\fFY2025 XYZ"
    check_cover(cover, "XYZ", "Annual Report to Shareholders", 2025, "https://example.com/test.pdf")
    check_cover(
        "2025 annual report",
        "XYZ",
        "FY2025 Annual Report",
        2026,
        "https://example.com/pdf/XYZ/1.pdf",
    )
    for invalid in ("Annual report 2024 XYZ", "Half year 2025 XYZ", "Annual report 2025 ABC"):
        with pytest.raises(ValueError):
            check_cover(invalid, "XYZ", "Annual Report", 2025, "https://example.com/test.pdf")


def test_rns_date_title_issuer_id_and_overlap_are_required():
    from datetime import datetime

    from ingestion.announcement_archive import Release, check_rns

    stamp = datetime.fromisoformat("2026-09-11T07:00:00+01:00")
    url = "https://www.investegate.co.uk/announcement/rns/miner--xyz/half-year-report/789"
    row = f'<tr><td>11 Sep 2026</td><td>07:00 AM</td><td>RNS</td><td><a href="{url}">Half Year Report</a></td></tr>'
    words = "11 September 2026 release of the current mineral resource estimate from XYZ"

    def verify(index=row, content=words, key="789"):
        return check_rns(
            index, content, words, url, "XYZ", Release(key, "Half Year Report", stamp, 1)
        )

    assert verify() == 1
    for override in [
        {"index": row + row},
        {"content": "different"},
        {"key": "788"},
        {"index": row.replace("07:00", "12:00")},
        {"index": row.replace("Report", "Accounts")},
    ]:
        with pytest.raises(ValueError):
            verify(**override)


def test_archived_metadata_requires_stable_digest_and_regular_file(tmp_path):
    from evaluation.vertify_release_sources import snapshot

    raw = b"source"
    digest = sha256(raw).hexdigest()
    path = tmp_path / (digest + ".html")
    path.write_bytes(raw)
    assert snapshot(tmp_path, digest) == raw
    path.write_bytes(b"wrong")
    with pytest.raises(ValueError):
        snapshot(tmp_path, digest)
    with pytest.raises(ValueError):
        snapshot(tmp_path, "../other")
    original = tmp_path / "original"
    original.write_bytes(raw)
    path.unlink()
    path.symlink_to(original)
    with pytest.raises(ValueError):
        snapshot(tmp_path, digest)
