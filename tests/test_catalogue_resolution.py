from dataclasses import replace
from datetime import date

import pytest
from shapely.geometry import box

from ingestion.national_roster import load_roster
from ingestion.sarig import Record
from resolution.catalogue import ClaimIndex, Lease, normalize, resolve


@pytest.fixture
def evidence():
    p = load_roster().projects[0]
    lease = Lease(
        "EL 1",
        "RDBD Developments Pty Ltd",
        date(2020, 1, 1),
        date(2029, 1, 1),
        box(140, -38, 141, -37),
    )
    index = ClaimIndex([p], {p.project_id: {"EL 1": "REPORT_SCHEDULE"}}, [lease])
    row = Record(
        "rec",
        "Koppamurra project",
        "",
        None,
        None,
        (),
        "SARIG_CKAN",
        tenements=("EL 0001",),
        publication_date="02/11/2025",
        holder="Australian Rare Earths Ltd",
        spatial='{"type":"Polygon","coordinates":[[[140,-38],[140,-37],[140.5,-37],[140.5,-38],[140,-38]]]}',
        crs="GDA2020 (EPSG:7844)",
    )
    return row, index


def test_independent_lease_and_historical_group_agree(evidence):
    r, i = evidence
    d = resolve(i, r, "Koppamurra")
    assert d.status == "CONFIRMED" and d.labels == ["EL 1"] and len(d.projects) == 1
    assert not d.publishable


@pytest.mark.parametrize(
    ("change", "status"),
    [
        (dict(publication_date=None), "CANDIDATE"),
        (dict(publication_date="01/01/2019"), "CONFLICT"),
        (dict(tenements=("EL 08",)), "CANDIDATE"),
        (dict(holder="Unknown Co"), "CANDIDATE"),
        (dict(holder=""), "CANDIDATE"),
        (dict(crs="Other"), "CANDIDATE"),
        (dict(tenements=("EL 1", "ML 4763ML04")), "CANDIDATE"),
        (dict(title="Background report"), "CANDIDATE"),
        (
            dict(
                spatial='{"type":"Polygon","coordinates":[[[131,-34],[132,-34],[132,-35],[131,-34]]]}'
            ),
            "CONFLICT",
        ),
        (
            dict(
                spatial='{"type":"Polygon","coordinates":[[[129,-39],[141,-39],[141,-26],[129,-26],[129,-39]]]}'
            ),
            "CANDIDATE",
        ),
    ],
)
def test_weak_or_contradictory_support_never_auto_links(evidence, change, status):
    r, i = evidence
    d = resolve(i, replace(r, **change), "Koppamurra")
    assert d.status == status and d.reasons


def test_shared_tenement_cannot_identify_a_project(evidence):
    r, i = evidence
    a, b = [p for p in load_roster().projects if p.state == "SA"][:2]
    shared = ClaimIndex(
        [a, b], {p.project_id: {"EL 1": "REPORT_SCHEDULE"} for p in (a, b)}, list(i.leases.values())
    )
    assert resolve(shared, r, "Koppamurra").status == "CONFLICT"


@pytest.mark.parametrize("bad", ["ML 4763ML04", "EML 6333EML", "EL-1", "EL 0", "", "1"])
def test_ambiguous_tokens_not_repaired(bad):
    assert normalize(bad) is None
    assert normalize("  ml 006315 ") == "ML 6315"


def test_only_supported_licensed_pdf_links_become_requests(evidence):
    from au_ree.national import requests_for
    from ingestion.sarig import Resource
    from resolution.catalogue_replay import Entry

    row, index = evidence
    asset = Resource(
        "r1",
        "https://demstedpprodaue12.blob.core.windows.net/mesac-public/resources/files/1234/a b.pdf",
        "PDF",
    )
    record = replace(
        row, resources=(asset, asset), license="https://creativecommons.org/licenses/by/4.0/"
    )

    def sources(r):
        return requests_for(Entry(r, {"Alpha": "f" * 64}), resolve(index, r, "Alpha"))

    assert not sources(replace(record, license=None))
    assert not sources(replace(record, publication_date=None))
    assert not sources(replace(record, resources=(replace(asset, format="XML"),)))
    result = sources(record)
    assert len(result) == 1 and result[0].uid == "SARIG/rec/r1"
    assert result[0].url.endswith("a%20b.pdf")
    assert result[0].catalogue_pages == ["f" * 64] and result[0].date_precision == "DAY"


def test_adjacent_title_boundary_is_not_an_overlap(evidence):
    r, index = evidence
    other = replace(
        r,
        spatial='{"type":"Polygon","coordinates":[[[141,-38],[141,-37],[141.5,-37],[141.5,-38],[141,-38]]]}',
    )
    assert "DISJOINT" in resolve(index, other, "Koppamurra").reasons
