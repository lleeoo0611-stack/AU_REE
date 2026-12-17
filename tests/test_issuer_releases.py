import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from ingestion.issuer_releases import Release, announcement, releases
from ingestion.national_roster import load_roster
from ingestion.registry import Registry

FEED = "https://wcsecure.weblink.com.au/clients/sample/HeadlineJsonP.aspx"
PDF = "https://wcsecure.weblink.com.au/pdf/XYZ/01234567.pdf"
EVENT = dict(
    Symbol="XYZ",
    pdfLink="https://wcsecure.weblink.com.au/clients/sample/headline.aspx?headlineid=14",
    HeadlineText="Report",
    datetime="/Date(1704067200000)/",
    pages=2,
    fileSize=75,
)


def pin(**changes):
    return Release.model_validate(
        dict(
            dict(
                kind="WEBLINK",
                symbol="XYZ",
                event="14",
                index_url=FEED,
                index_sha256="f" * 64,
                url=PDF,
                sha256="0" * 64,
                pages={uuid4(): 1},
            ),
            **changes,
        )
    )


def wrapped(*events):
    return "wl_headlinesFunction(" + json.dumps(dict(headlines=events)) + ',{"totalHeadlines":2})'


def test_distinct_headline_id_even_when_title_identical():
    other = dict(EVENT, pdfLink=EVENT["pdfLink"] + "0", datetime="/Date(1704099999000)/")
    assert announcement(pin(), wrapped(other, EVENT), 75, 2) == (
        "Report",
        datetime(2024, 1, 1, tzinfo=UTC),
    )


@pytest.mark.parametrize(
    "source",
    [
        wrapped(EVENT, EVENT),
        wrapped(dict(EVENT, Symbol="AAA")),
        wrapped(dict(EVENT, fileSize=76)),
        wrapped(dict(EVENT, pages=1)),
        wrapped(EVENT) + ";bad()",
        wrapped(dict(EVENT, pdfLink="https://wrong.test/?headlineid=14")),
    ],
)
def test_uncorroborated_redirects_rejected(source):
    with pytest.raises(ValueError):
        announcement(pin(), source, 75, 2)


def test_issuer_li_disambiguation_and_no_filename_dates():
    p = pin(
        kind="LIST", url="https://issuer.test/20241201.pdf", index_url="https://issuer.test/reports"
    )
    link = '<a href="/20241201.pdf">Annual Report</a>'
    html = (
        f'<li>02/12/2024 - {link}</li><li>05/12/2024 - <a href="/other.pdf">Annual Report</a></li>'
    )
    title, observed = announcement(p, html, 20, 1)
    assert title == "Annual Report" and observed.isoformat() == "2024-12-02T00:00:00+11:00"
    for bad in (
        html + html,
        f"<li>{link}</li>",
        html.replace("02/12/2024", "02/12/2024 updated 03/12/2024"),
    ):
        with pytest.raises(ValueError):
            announcement(p, bad, 20, 1)


def test_investorhub_uses_posted_at_with_matching_event_and_pdf():
    p = pin(
        kind="INVESTORHUB",
        url="https://hermes-cdn.investorhub.com/announcement-pdfs/asx/14.pdf",
        index_url="https://issuer.test/annual",
    )
    node = dict(
        id="14",
        header="Annual",
        listingKey="XYZ",
        marketKey="ASX",
        pdfUrl=p.url + "?v=99",
        postedAt="2024-02-02T00:00:00Z",
        updatedAt="2025-01-01T00:00:00Z",
    )

    def body():
        seeds = [dict(data=dict(mediaAnnouncements=dict(edges=[dict(node=node)])))]
        return (
            '<script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(dict(props=dict(pageProps=dict(newsflowSeeds=seeds))))
            + "</script>"
        )

    assert announcement(p, body(), 33, 1)[1].year == 2024
    node["pdfUrl"] = p.url + "0"
    with pytest.raises(ValueError):
        announcement(p, body(), 33, 1)


def test_excluded_projects_rejected_before_reading_files(tmp_path: Path):
    roster = load_roster()
    p = pin(pages={next(iter(roster.reserved)): 1})
    with pytest.raises(ValueError, match="Ineligible"):
        releases([p], roster, Registry(tmp_path), tmp_path, tmp_path, {})


def test_bound_manifest_rejects_wrong_index_and_unlicensed_files(tmp_path: Path):
    from ingestion.local_importer import Rights
    from ingestion.national_documents import Grant

    roster = load_roster()
    project = next(p for p in roster.projects if p.issuer and p.project_id not in roster.reserved)
    p = pin(
        symbol=project.issuer,
        pages={project.project_id: 1},
        index_sha256=sha256(b"listed").hexdigest(),
    )
    reg = Registry(tmp_path)
    with pytest.raises(PermissionError):
        releases([p], roster, reg, tmp_path, tmp_path, {})
    grant = Grant(
        url=p.url,
        rights=Rights(license_status="RESTRICTED", basis="Test", acquire=True, retain=True),
    )
    (tmp_path / p.index_sha256).write_bytes(b"modified")
    with pytest.raises(ValueError, match="snapshot"):
        releases([p], roster, reg, tmp_path, tmp_path, {p.uid: grant})


def test_released_documents_keep_page_receipt_and_replay(tmp_path, monkeypatch):
    from pypdf import PdfWriter

    from ingestion.local_importer import Rights
    from ingestion.national_documents import Grant, collect

    roster = load_roster()
    project = next(p for p in roster.projects if p.issuer and p.project_id not in roster.reserved)
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    source = tmp_path / "sample.pdf"
    writer.write(source)
    digest = sha256(source.read_bytes()).hexdigest()
    source.rename(tmp_path / (digest + ".pdf"))
    listing = b'<li>13/09/2024 - <a href="/sample.pdf">Annual Report</a></li>'
    index = sha256(listing).hexdigest()
    (tmp_path / index).write_bytes(listing)
    reg = Registry(tmp_path)
    p = pin(
        kind="LIST",
        url="https://issuer.test/sample.pdf",
        index_url="https://issuer.test/reports",
        symbol=project.issuer,
        pages={project.project_id: 1},
        index_sha256=index,
        sha256=digest,
    )
    grant = Grant(
        url=p.url,
        rights=Rights(license_status="RESTRICTED", basis="Test", acquire=True, retain=True),
    )
    grants = {p.uid: grant}
    monkeypatch.setattr("ingestion.issuer_releases.poppler", lambda _: ["Unrelated"])
    with pytest.raises(ValueError, match="Missing named project"):
        releases([p], roster, reg, tmp_path, tmp_path, grants)
    assert not reg.current_research()
    monkeypatch.setattr("ingestion.issuer_releases.poppler", lambda _: [project.name])
    for status in ["REGISTERED", "REUSED"]:
        items = releases([p], roster, reg, tmp_path, tmp_path, grants)
        assert items[0].date_precision == "DAY"
        assert collect(reg, items, grants, tmp_path, roster)[0].status == status
    ((_, trace, projects),) = reg.current_research()
    assert projects == [project.project_id]
    assert json.loads(trace)["request"]["project_pages"] == {str(project.project_id): 1}
    assert json.loads(trace)["request"]["catalogue_pages"] == [index]
    reserved = roster.index[roster.reserved[0]]
    changed = p.model_copy(update=dict(sha256=roster.sources[reserved.evidence[0].source].sha256))
    with pytest.raises(ValueError, match="Ineligible"):
        releases([changed], roster, reg, tmp_path, tmp_path, grants)
