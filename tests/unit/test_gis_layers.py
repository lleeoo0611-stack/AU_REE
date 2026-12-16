import json
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest

from gis.layers import facility, tenement, title
from ingestion.gis_client import catalog

WA = json.loads(Path("tests/fixtures/gis/wa.geojson").read_text())["features"][0]
SA = json.loads(Path("tests/fixtures/gis/sa.geojson").read_text())["features"][0]


@pytest.mark.parametrize(
    "raw,expected",
    [("m09/123", "M 09/123"), (" M 9 / 00123 ", "M 09/123"), ("E09/123", "E 09/123")],
)
def test_wa_id(raw, expected):
    assert title("WA", raw) == expected


@pytest.mark.parametrize(
    "state,number",
    [("WA", "EL 12"), ("WA", "M00/00"), ("SA", "E09/123"), ("SA", "EL1 2"), ("SA", "EL0")],
)
def test_invalid_id(state, number):
    with pytest.raises(ValueError):
        title(state, number)


def test_convert():
    wa = tenement("WA", WA, "v1")
    sa = tenement("SA", SA, "v2")
    assert wa.area_km2 > 0 and wa.valid_from == date(2020, 1, 1)
    assert wa.tenement_id == tenement("WA", WA, "v3").tenement_id
    assert sa.valid_to == date(2030, 1, 1) and sa.tenement_type == "EL"
    for state, feature, patch in [
        ("WA", WA, {"type": "EXPLORATION LICENCE"}),
        ("SA", SA, {"tenement_number": 999}),
    ]:
        with pytest.raises(ValueError):
            tenement(state, feature | {"properties": feature["properties"] | patch}, "v1")


def test_infra():
    source = catalog().layers["grid"]
    row = {
        "geometry": {"type": "LineString", "coordinates": [[135, -35], [136, -35]]},
        "properties": {"globalid": str(uuid4()), "feature_name": "link", "status": "Operational"},
    }
    line = facility("grid", source, row, "v")
    assert line.infrastructure_type == "TRANSMISSION_GRID"
    with pytest.raises(ValueError):
        facility(
            "grid", source, row | {"geometry": {"type": "Point", "coordinates": [135, -35]}}, "v"
        )


def test_wrong_state_geometry():
    with pytest.raises(ValueError, match="jurisdiction"):
        tenement("WA", WA | {"geometry": SA["geometry"]}, "v1")
