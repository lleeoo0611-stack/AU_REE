"""INV-09. All internal positions are longitude first, GDA2020."""

import math
from functools import lru_cache
from typing import Any

import numpy as np
from numpy.typing import NDArray
from pyproj import Geod, Transformer
from shapely import transform
from shapely.geometry import Point, shape
from shapely.geometry.base import BaseGeometry

STORAGE = 7844
ALBERS = 9473
GRS80 = Geod(ellps="GRS80")


@lru_cache(maxsize=16)
def _project(source: int, target: int) -> Transformer:
    return Transformer.from_crs(source, target, always_xy=True, allow_ballpark=False)


def _convert(geom: BaseGeometry, source: int, target: int) -> BaseGeometry:
    def convert_xy(xy: NDArray[np.float64]) -> NDArray[np.float64]:
        result = xy.copy()
        result[:, 0], result[:, 1] = _project(source, target).transform(
            xy[:, 0].tolist(), xy[:, 1].tolist(), errcheck=True
        )
        return result

    return transform(geom, convert_xy)


def _valid(geom: BaseGeometry) -> None:
    if (
        geom.is_empty
        or geom.has_z
        or geom.has_m
        or not geom.is_valid
        or not all(map(math.isfinite, geom.bounds))
    ):
        raise ValueError("Empty, invalid or non-2D geometry")


def normalize(raw: dict[str, Any], epsg: int) -> BaseGeometry:
    if epsg not in {4326, 3857, 4283, STORAGE, ALBERS, *range(7846, 7860)}:
        raise ValueError("Unknown or unsupported source CRS")
    kind = raw.get("type")
    if kind not in ("Point", "LineString", "MultiLineString", "Polygon", "MultiPolygon"):
        raise ValueError("Unsupported shape")
    # Shapely otherwise silently closes an incomplete ring.
    if kind in ("Polygon", "MultiPolygon"):
        parts = raw["coordinates"] if kind == "MultiPolygon" else [raw["coordinates"]]
        for rings in parts:
            if not rings or any(len(ring) < 4 or ring[0] != ring[-1] for ring in rings):
                raise ValueError("Unclosed ring")
    geom = shape(raw)
    _valid(geom)
    if epsg != STORAGE:
        geom = _convert(geom, epsg, STORAGE)
        _valid(geom)
    _geographic(geom)
    return geom


def _geographic(geom: BaseGeometry) -> None:
    west, south, east, north = geom.bounds
    if not (108 <= west <= east <= 155 and -45 <= south <= north <= -9):
        raise ValueError("Unexpected Australian bounds or axis order")


class InvalidProjectedGeometry(ValueError):
    """A valid 7844 input lost topology when projected to 9473."""


def albers(geom: BaseGeometry) -> BaseGeometry:
    _valid(geom)
    if geom.geom_type not in ("Polygon", "MultiPolygon"):
        raise ValueError("Area requires a polygon")
    _geographic(geom)
    projected = _convert(geom, STORAGE, ALBERS)
    try:
        _valid(projected)
    except ValueError as exc:
        raise InvalidProjectedGeometry(str(exc)) from exc
    return projected


def area_km2(geom: BaseGeometry) -> float:
    return albers(geom).area / 1_000_000


def distance_km(a: Point, b: Point) -> float:
    """GRS80 point controls. Nearest facility selection lives in spatial_analyzer."""
    _valid(a)
    _valid(b)
    _geographic(a)
    _geographic(b)
    metres = float(GRS80.inv(a.x, a.y, b.x, b.y)[2])
    if not math.isfinite(metres):
        raise ValueError("Invalid geographic positions")
    return metres / 1000
