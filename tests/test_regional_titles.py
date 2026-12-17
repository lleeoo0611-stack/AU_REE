from datetime import date

import pytest
from shapely.geometry import Point, box, mapping

from domain.titles import research_title
from gis.regional import Parcel, combine, features, regional_row
from gis.research import FacilityIndex, nearest

TODAY = date(2026, 12, 17)


@pytest.mark.parametrize(
    "state,raw,label",
    [
        ("VIC", "MIN 005532", "MIN5532"),
        ("VIC", "EL006666", "EL6666"),
        ("WA", "E 59/02463", "E59/2463"),
        ("SA", " ML 06315 ", "ML6315"),
        ("TAS", "EL 07/2010", "EL7/2010"),
        ("QLD", "EPM 28001", "EPM28001"),
        ("NT", "ML 026659", "ML26659"),
        ("NSW", "EL 5548", "EL5548"),
    ],
)
def test_jurisdiction_scoped_numbers(state, raw, label):
    assert research_title(state, raw) == label


@pytest.mark.parametrize(
    "state,raw",
    [
        ("ACT", "EL9"),
        ("NSW", "EPM1"),
        ("TAS", "EL1"),
        ("VIC", "EL0"),
        ("NT", "EL 1 ML 2"),
        ("WA", "E59/1-I"),
        ("SA", "EL1EL2"),
        ("QLD", "EL1"),
    ],
)
def test_foreign_ambiguous_or_malformed_series(state, raw):
    with pytest.raises(ValueError):
        research_title(state, raw)


def parcel(**changes):
    data = dict(
        state="VIC",
        label="EL6666",
        holder="Example Ltd",
        active=True,
        start=date(2020, 1, 1),
        end=date(2028, 1, 1),
        geom=box(142, -36, 143, -35),
    )
    return Parcel(**(data | changes))


def test_multipart_grants_are_unioned_without_double_counting():
    a = parcel()
    b = parcel(geom=box(143, -36, 144, -35))
    result, geom = combine([a, b, a], TODAY, "Example Limited")
    assert result == "IN_TERM" and geom.equals(box(142, -36, 144, -35))
    assert combine([], TODAY, "Example Ltd") == ("NO_MATCH", None)


@pytest.mark.parametrize(
    "change,status",
    [
        (dict(start=None), "UNKNOWN_TERM"),
        (dict(end=date(2025, 1, 1)), "DATE_CONFLICT"),
        (dict(start=date(2027, 1, 1)), "DATE_CONFLICT"),
        (dict(active=False), "NOT_ACTIVE"),
        (dict(holder="Elsewhere Ltd"), "HOLDER_CONFLICT"),
    ],
)
def test_disagreement_is_not_repaired(change, status):
    assert combine([parcel(**change)], TODAY, "Example Ltd") == (status, None)
    assert combine([parcel(), parcel(**change)], TODAY, "Example Ltd")[1] is None


def test_regional_rows_normalize_source_fields_and_timezone():
    a = regional_row(
        "QLD",
        {
            "displayname": "EPM 28001",
            "permitstatus": "Granted",
            "approvedate": 1652623200000,
            "expirydate": 1810303200000,
            "authorisedholdername": "Example Ltd",
        },
        parcel().geom,
    )
    assert a.start == date(2022, 5, 16)
    assert a.label == "EPM28001"
    r = regional_row(
        "VIC",
        dict(
            tno="EL006666",
            status="RENEW",
            grant1_dt="2000-01-01",
            expl_dt="2027-06-23",
            own_name="Example",
        ),
        parcel().geom,
    )
    assert not r.active


def collection():
    return dict(
        type="FeatureCollection",
        crs=dict(properties=dict(name="EPSG:7844")),
        features=[
            dict(type="Feature", id=1, geometry=mapping(parcel().geom), properties={"oid": 1})
        ],
    )


@pytest.mark.parametrize(
    "fault",
    ["bad_crs", "missing", "duplicates", "truncated", "swapped", "invalid", "total", "unexpected"],
)
def test_incomplete_title_services_fail_closed(fault):
    doc = collection()
    ids = dict(objectIdFieldName="oid", objectIds=[1])
    if fault == "bad_crs":
        doc["crs"]["properties"]["name"] = "EPSG:3857"
    if fault == "missing":
        ids["objectIds"].append(3)
    if fault == "duplicates":
        ids["objectIds"].append(1)
    if fault == "truncated":
        doc["exceededTransferLimit"] = True
    if fault == "swapped":
        doc["features"][0]["properties"]["oid"] = 2
    if fault == "invalid":
        doc["features"][0]["geometry"] = mapping(Point(145, -34))
    if fault == "total":
        ids = None
        doc.update(numberMatched=3, numberReturned=1, totalFeatures=3)
    if fault == "unexpected":
        doc["features"] *= 2
    with pytest.raises(ValueError):
        features(doc, ids)


def test_geodesic_refinement_equals_exhaustive_candidates_and_is_deterministic():
    # A shorter angular separation to the north need not be a shorter geodesic.
    locations = {5: Point(144, -39.1), 2: Point(145, -40), 1: Point(145, -40), 7: Point(121, -30)}
    for origin in (Point(144, -40), box(144, -40, 144.01, -39.99)):
        indexed = FacilityIndex(locations).nearest(origin)
        assert indexed == nearest(origin, locations)
        assert indexed["objectid"] == 1
    with pytest.raises(ValueError):
        FacilityIndex({})
