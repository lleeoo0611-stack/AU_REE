import json
from datetime import date
from hashlib import sha256

import pytest
from shapely.geometry import box

from gis.national import Claim, evaluate_claim, load_plan, validate_claims
from gis.regional import Parcel
from ingestion.national_roster import load_roster
from ingestion.regional_layers import Asset, read_asset


def test_manifest_rejects_other_hosts_and_corrupted_cache(tmp_path):
    v = dict(
        state="NT",
        url="https://geoscience.nt.gov.au/contents/prod/Downloads/NT_MineralTitles_shp.zip",
        sha256=sha256(b"ok").hexdigest(),
        licence="CC BY 4.0",
        captured="2026-12-17",
    )
    item = Asset.model_validate_json(json.dumps(v))
    (tmp_path / item.sha256).write_bytes(b"bad")
    with pytest.raises(ValueError, match="digest"):
        read_asset(tmp_path, item)
    with pytest.raises(ValueError):
        Asset.model_validate_json(json.dumps(v | dict(url="https://other.example.org/a.zip")))
    with pytest.raises(ValueError):
        Asset.model_validate_json(json.dumps(v | dict(state="NSW")))


def test_regional_claims_never_cross_the_reserve_or_state():
    roster = load_roster()
    plan = load_plan()
    validate_claims(plan, roster)
    for i in (roster.reserved[0], roster.projects[0].project_id):
        bad = plan.claims[0].model_copy(update=dict(project_id=i))
        with pytest.raises(ValueError):
            validate_claims(plan.model_copy(update=dict(claims=[bad])), roster)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Alpha EL 006666 Example Limited", "IN_TERM"),
        ("Alpha EL 0066661 Example Limited", "TITLE_NOT_IN_EVIDENCE"),
        ("Alpha EL 006666 Other Company", "HOLDER_NOT_IN_EVIDENCE"),
    ],
)
def test_title_and_holder_require_independent_evidence(text, expected):
    p = next(p for p in load_roster().projects if p.state == "VIC")
    c = Claim(
        project_id=p.project_id,
        state="VIC",
        titles=["EL6666"],
        holder="Example Ltd",
        source_sha256="f" * 64,
        page=1,
        holder_page=1,
        anchor="Alpha",
    )
    parcel = Parcel(
        "VIC",
        "EL6666",
        "Example Limited",
        True,
        date(2020, 1, 1),
        date(2029, 1, 1),
        box(142, -36, 143, -35),
    )
    status, geom = evaluate_claim(c, {("VIC", "EL6666"): [parcel]}, text, text, date(2026, 1, 1))
    assert status == {"EL6666": expected}
    assert (geom is not None) == (expected == "IN_TERM")
    status, _ = evaluate_claim(
        c, {("NSW", "EL6666"): [parcel]}, text.replace("Alpha", "Other"), text, date(2026, 1, 1)
    )
    assert status["EL6666"] == "PROJECT_NOT_IN_EVIDENCE"


def test_same_page_does_not_transfer_a_neighbouring_project_title():
    c = load_plan().claims[0]
    assert c.same_row
    s, _ = evaluate_claim(
        c, {}, f"{c.anchor} EL0001\nOther {c.titles[0]}", c.holder, date(2026, 12, 17)
    )
    assert s[c.titles[0]] == "TITLE_NOT_IN_EVIDENCE"


def test_projected_topology_failure_does_not_fabricate_area(monkeypatch):
    from shapely.geometry import Point, Polygon

    from gis import crs
    from gis.national import observed_area

    poly = box(142, -36, 143, -35)
    assert observed_area(poly)[0] > 0
    assert observed_area(Point(142, -36)) == (None, "SITE_POINT")
    bow = Polygon([(0, 0), (2, 2), (2, 0), (0, 2), (0, 0)])
    monkeypatch.setattr(crs, "_convert", lambda *args: bow)
    assert observed_area(poly) == (None, "INVALID_PROJECTED_GEOMETRY")
    with pytest.raises(ValueError):
        observed_area(bow)
    with pytest.raises(ValueError):
        crs.area_km2(poly)


def test_nt_archive_shape_and_optional_reader(monkeypatch):
    from io import BytesIO
    from zipfile import ZipFile

    from ingestion import regional_layers

    def archive(extra):
        buf = BytesIO()
        with ZipFile(buf, "w") as z:
            for name in ["MIN_TITLE_EXPL_GRNT.shp", "MIN_TITLE_PROD_GRNT.shp", extra]:
                z.writestr(name, b"x")
        return buf.getvalue()

    def missing(name):
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(regional_layers, "import_module", missing)
    with pytest.raises(ValueError, match="archive"):
        regional_layers.nt_rows(archive("../title.shp"), {"ML123"})
    with pytest.raises(ValueError, match="--extra gis"):
        regional_layers.nt_rows(archive("note.txt"), {"ML123"})
