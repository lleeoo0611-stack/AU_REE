import json
from hashlib import sha256
from io import BytesIO

import httpx
import pytest
from pydantic import ValidationError
from pypdf import PdfWriter

from ingestion.national_documents import Grant, Request, collect, gaps, priority
from ingestion.national_roster import load_roster
from ingestion.registry import Registry


@pytest.mark.parametrize(
    ("headline", "level"),
    [
        ("Maiden JORC Resource Estimate", "L1"),
        ("Mineral Resource Update", "L1"),
        ("Significant Resource Upgrade", "L1"),
        ("Resource Expansions", "L1"),
        ("Mineral resources and ore reserves update", "L1"),
        ("Resource assessment confirms discovery", "UNKNOWN"),
        ("JORC PFS", "L2"),
        ("Project Scoping Report", "L2"),
        ("MREO leach testwork", "L3"),
        ("Quarterly activities report", "L4"),
        ("Annual Report - MRE", "L4"),
        ("Drilling Results", "L5"),
        ("DFS investor presentation", "L6"),
        ("MREO", "UNKNOWN"),
        ("JORC", "UNKNOWN"),
    ],
)
def test_title_priority_is_not_a_claim_of_resources(headline, level):
    assert priority(headline) == level


def pdf(width=10):
    stream = BytesIO()
    doc = PdfWriter()
    doc.add_blank_page(width=width, height=10)
    doc.write(stream)
    return stream.getvalue()


@pytest.fixture
def entry():
    a, b = load_roster().projects[:2]
    return dict(
        provider="CompanyWebsite",
        key="events/1",
        url="https://miner.example.org/a.pdf",
        title="Maiden MRE",
        published_at="2025-01-02T00:00:00Z",
        project_ids=[str(a.project_id), str(b.project_id)],
        relation="MENTION",
    )


def request(entry, **kwargs):
    return Request.model_validate_json(json.dumps(entry | kwargs))


def grants(*items):
    return {
        r.uid: Grant.model_validate(
            dict(
                url=r.url,
                rights=dict(acquire=True, retain=True, license_status="RESTRICTED", basis="test"),
            )
        )
        for r in items
    }


def test_one_transfer_preserves_separate_occurrences_and_projects(entry, tmp_path):
    calls = []

    def fetch(req):
        calls.append(str(req.url))
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=pdf())

    reg = Registry(tmp_path)
    a, b, c = [request(entry, key=f"events/{i}") for i in range(3)]
    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        res = collect(
            reg,
            [a, b, c],
            grants(a, b),
            tmp_path,
            load_roster(),
            client=client,
            pause=lambda _: None,
        )
        assert [r.status for r in res] == ["REGISTERED", "REGISTERED", "DENIED"]
        assert res[0].occurrence_id != res[1].occurrence_id
        assert len(calls) == 1
        assert len(list(reg.raw.iterdir())) == 1
        assert collect(reg, [a], grants(a), tmp_path, load_roster())[0].status == "REUSED"
        # The trace digest for pre-existing requests is stable across new optional fields.
        assert all(
            "project_pages" not in json.loads(t)["request"] for _, t, _ in reg.current_research()
        )
        first, second, *_ = gaps(reg, load_roster())
        assert first.documents == second.documents == 1 and first.occurrences == 2
        assert "L1" not in first.missing and "L2" in first.missing
        assert not reg.history(c.provider, c.key)
        next(reg.raw.iterdir()).write_bytes(pdf(20))
        assert collect(reg, [a], grants(a), tmp_path, load_roster())[0].status == "REJECTED"


def test_legacy_grants_never_authorize_new_url_or_unverified_live_download(entry, tmp_path):
    reg = Registry(tmp_path)
    a = request(entry)
    b = request(entry, url="https://other.example.org/report.pdf")
    assert collect(reg, [b], grants(a), tmp_path, load_roster())[0].status == "DENIED"
    assert collect(reg, [a], grants(a), tmp_path, load_roster())[0].status == "OFFLINE"

    def redirect(req):
        return httpx.Response(302, headers={"Location": "https://other.example.org/report.pdf"})

    with httpx.Client(transport=httpx.MockTransport(redirect)) as client:
        r = collect(
            reg, [a], grants(a), tmp_path, load_roster(), client=client, pause=lambda _: None
        )
        assert r[0].status == "HTTP_302"
    assert not reg.history(a.provider, a.key)


@pytest.mark.parametrize(
    ("provider", "url"),
    [
        ("WAMEX", "https://geoscience.nt.gov.au/file.pdf"),
        ("GEMIS", "https://nt.gov.au.other.example.org/file.pdf"),
        ("StateGeological", "https://abc.gov.au@localhost/file.pdf"),
        ("MarkitDigital", "https://some.example.org/file.pdf"),
        ("Local", "https://miner.example.org/file.pdf"),
        ("CompanyWebsite", "http://miner.example.org/file.pdf"),
        ("CompanyWebsite", "https://127.0.0.1/file.pdf"),
        ("CompanyWebsite", "https://localhost/a.pdf"),
        ("SARIG", "https://other.blob.core.windows.net/mesac-public/file.pdf"),
    ],
)
def test_provider_and_url_must_agree(entry, provider, url):
    with pytest.raises(ValidationError):
        request(entry, provider=provider, url=url)


def test_local_digest_revision_and_prospective_isolation(entry, tmp_path):
    reg = Registry(tmp_path)
    roster = load_roster()
    items = []
    for width in (10, 20):
        data = pdf(width)
        digest = sha256(data).hexdigest()
        (tmp_path / f"{digest}.pdf").write_bytes(data)
        items.append(
            request(entry, provider="Local", sha256=digest, title="MRE" if width == 10 else "DFS")
        )
    a, b = items
    first = collect(reg, [a], grants(a), tmp_path, roster)[0]
    assert first.status == "REGISTERED"
    assert collect(reg, [b], grants(b), tmp_path, roster)[0].status == "REJECTED"
    revised = b.model_copy(
        update=dict(revision_of=first.occurrence_id, revision_reason="Correction")
    )
    assert collect(reg, [revised], grants(b), tmp_path, roster)[0].status == "REGISTERED"
    assert len(reg.history(a.provider, a.key)) == 2
    assert "L1" in gaps(reg, roster)[0].missing and "L2" not in gaps(reg, roster)[0].missing
    blocked = request(entry, key="events/reserved", project_ids=[str(roster.reserved[0])])
    assert collect(reg, [blocked], grants(blocked), tmp_path, roster)[0].status == "RESERVED"
    assert not reg.history(blocked.provider, blocked.key)


def test_cli_keeps_research_offline_by_default(entry, tmp_path):
    from au_ree.cli import main

    entries = tmp_path / "entries.json"
    entries.write_text(json.dumps([entry]))
    grants = tmp_path / "grants.json"
    grants.write_text("{}")
    main(
        [
            "national",
            "collect",
            "--manifest",
            str(entries),
            "--grants",
            str(grants),
            "--root",
            str(tmp_path),
            "--directory",
            str(tmp_path),
            "--output",
            str(tmp_path),
        ]
    )
    assert json.loads((tmp_path / "results.json").read_text())[0]["status"] == "DENIED"
    assert len((tmp_path / "gaps.csv").read_text().splitlines()) == 1 + len(load_roster().projects)
    assert not list(tmp_path.rglob("*.pdf"))


@pytest.mark.parametrize(
    ("provider", "url"),
    [
        ("WAMEX", "https://wamex.dmp.wa.gov.au/abc.pdf"),
        ("GEMIS", "https://geoscience.nt.gov.au/gemis/abc.pdf"),
        ("StateGeological", "https://resources.nsw.gov.au/abc.pdf"),
        ("MarkitDigital", "https://asx.api.markitdigital.com/asx-research/1.0/file/123"),
    ],
)
def test_official_source_urls_use_same_registry_and_never_grant_external_use(
    entry, provider, url, tmp_path
):
    r = request(entry, provider=provider, key="ABC/123", url=url)

    def fetch(req):
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=pdf())

    reg = Registry(tmp_path)
    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        result = collect(
            reg, [r], grants(r), tmp_path, load_roster(), client=client, pause=lambda _: None
        )
    assert result[0].status == "REGISTERED"
    assert not reg.get(result[0].occurrence_id).document.external_llm_allowed


def test_proxy_denial_is_a_distinct_failure(entry, tmp_path):
    def blocked(req):
        raise httpx.ProxyError("403 Forbidden")

    a = request(entry)
    reg = Registry(tmp_path)
    with httpx.Client(transport=httpx.MockTransport(blocked)) as client:
        result = collect(
            reg, [a], grants(a), tmp_path, load_roster(), client=client, pause=lambda _: None
        )
    assert result[0].status == "PROXY_403"
    assert not reg.current_research()


def test_second_provider_may_reuse_a_pinned_digest_only_after_rights_check(entry, tmp_path):
    reg = Registry(tmp_path / "ledger")
    data = pdf()
    digest = sha256(data).hexdigest()
    (tmp_path / f"{digest}.pdf").write_bytes(data)
    roster = load_roster()
    local = request(entry, provider="Local", sha256=digest)
    other = request(entry, sha256=digest)
    assert collect(reg, [local], grants(local), tmp_path, roster)[0].status == "REGISTERED"
    assert collect(reg, [other], {}, tmp_path / "empty", roster)[0].status == "DENIED"
    assert (
        collect(reg, [other], grants(other), tmp_path / "empty", roster)[0].status == "REGISTERED"
    )
    row = gaps(reg, roster)[0]
    assert row.documents == 1 and row.occurrences == 2
    assert row.unlinked_evidence > 0
    (reg.raw / f"{digest}.pdf").write_bytes(pdf(20))
    with pytest.raises(ValueError, match="Corrupt"):
        gaps(reg, roster)


def test_reserve_not_linked_under_an_alternative_project_id(entry, tmp_path):
    roster = load_roster()
    source = roster.index[roster.reserved[0]].evidence[0].source
    r = request(entry, sha256=roster.sources[source].sha256)
    assert collect(Registry(tmp_path), [r], grants(r), tmp_path, roster)[0].status == "RESERVED"


@pytest.mark.parametrize(("fault", "linked"), [("none", 1), ("hash", 0), ("url", 0)])
def test_roster_evidence_cannot_spread_by_issuer_or_digest_alone(entry, tmp_path, fault, linked):
    roster = load_roster()
    p = roster.projects[2]
    src = p.evidence[0].source
    digest = sha256(pdf()).hexdigest()
    source = roster.sources[src]
    source.sha256 = digest if fault != "hash" else "f" * 64
    source.url = entry["url"] if fault != "url" else "https://issuer.example.org/other.pdf"
    (tmp_path / f"{digest}.pdf").write_bytes(pdf())
    r = request(entry, provider="Local", sha256=digest)
    reg = Registry(tmp_path / "ledger")
    collect(reg, [r], grants(r), tmp_path, roster)
    assert gaps(reg, roster)[2].documents == linked


def test_unknown_digest_cannot_import_reserved_bytes_from_another_url(entry, tmp_path):
    roster = load_roster()
    source = roster.index[roster.reserved[0]].evidence[0].source
    data = pdf()
    roster.sources[source].sha256 = sha256(data).hexdigest()
    r = request(entry)
    future = request(entry, key="events/future", published_at="2099-01-01T00:00:00Z")
    reg = Registry(tmp_path)

    def fetch(req):
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=data)

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        items = collect(
            reg,
            [r, future],
            grants(r, future),
            tmp_path,
            roster,
            client=client,
            pause=lambda _: None,
        )
    assert [i.status for i in items] == ["RESERVED", "AFTER_CUTOFF"]
    assert not reg.history(r.provider, r.key)
    assert not list(reg.raw.iterdir())
