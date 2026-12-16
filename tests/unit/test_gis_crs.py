import math

import pytest
from shapely.geometry import Point, box, mapping

from gis.crs import area_km2, distance_km, normalize


@pytest.mark.parametrize("lon,lat", [(115.86, -31.95), (138.6, -34.93)])
def test_web_mercator_control(lon, lat):
    r = 6378137
    x = r * math.radians(lon)
    y = r * math.asinh(math.tan(math.radians(lat)))
    result = normalize(mapping(Point(x, y)), 3857)
    assert result.distance(Point(lon, lat)) < 1e-7


def test_metric_units():
    # Independent GRS80 differential lengths near 30 S, one hundredth of a degree.
    parcel = box(118, -30.005, 118.01, -29.995)
    assert area_km2(parcel) == pytest.approx(1.06957, abs=0.0001)
    assert distance_km(Point(119, -30), Point(121, -30)) == pytest.approx(192.9701, abs=0.001)
    assert distance_km(Point(120, -30), Point(120, -30)) == 0
    with pytest.raises(ValueError):
        area_km2(Point(120, -30))


@pytest.mark.parametrize(
    "geometry,epsg",
    [
        (mapping(Point(-30, 118)), 7844),
        (mapping(Point(118, -30)), 3857),
        (mapping(Point(118, -30)), 0),
        (mapping(Point(115, -32, 5)), 7844),
        (mapping(Point(float("nan"), -30)), 7844),
        ({"type": "Polygon", "coordinates": [[[118, -30], [119, -30], [118, -31]]]}, 7844),
        (
            {
                "type": "Polygon",
                "coordinates": [[[118, -30], [119, -31], [119, -30], [118, -31], [118, -30]]],
            },
            7844,
        ),
        ({"type": "LineString", "coordinates": []}, 7844),
    ],
)
def test_invalid(geometry, epsg):
    with pytest.raises(ValueError):
        normalize(geometry, epsg)


@pytest.mark.parametrize("zone,lon", [(50, 117), (54, 141)])
def test_mga_central_meridian(zone, lon):
    # GRS80 meridian arc at 30°S, UTM k0=.9996 and 10,000 km false northing.
    point = normalize(mapping(Point(500000, 6681214.6475)), 7800 + zone)
    assert point.x == pytest.approx(lon, abs=1e-8)
    assert point.y == pytest.approx(-30, abs=1e-6)


def test_projected_numbers_are_not_geographic():
    with pytest.raises(ValueError):
        distance_km(Point(510000, 6700000), Point(511000, 6700000))
    with pytest.raises(ValueError):
        area_km2(box(150, 40, 151, 41))
