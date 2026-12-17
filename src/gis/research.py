"""Non-publishing WA/SA GIS observations. A site intersection never grants ownership."""

from datetime import UTC, date, datetime
from typing import Any

from pyproj import Transformer
from shapely import STRtree, box, union_all
from shapely.geometry import Point, shape
from shapely.geometry.base import BaseGeometry

from .spatial_analyzer import _bound, nearest_km


def lifecycle(props: dict[str, Any], at: date) -> str:
    if "tenstatus" in props:
        if props["tenstatus"] != "LIVE":
            return "NOT_LIVE"
        start, end = props["startdate"], props["enddate"]
        if not start or not end:
            return "UNKNOWN_TERM"
        first, last = (datetime.fromtimestamp(x / 1000, UTC).date() for x in (start, end))
    else:
        if (
            props["tenement_status"] != "Active"
            or props.get("tenement_surrender_date")
            or props.get("surrender_date")
        ):
            return "NOT_LIVE"
        start = props.get("tenement_start_date") or props.get("registration_grant_date")
        end = props.get("tenement_expiry_date") or props.get("expiry_date")
        if not start or not end:
            return "UNKNOWN_TERM"
        first, last = (date.fromisoformat(x[:10]) for x in (start, end))
    return "IN_TERM" if first <= at <= last else "DATE_CONFLICT"


def nearest(origin: BaseGeometry, items: dict[int, BaseGeometry]) -> dict[str, int | str]:
    best = None
    for lower, key in sorted((_bound(origin, geo), k) for k, geo in items.items()):
        if best and lower > float(best[0]):
            break
        candidate = (nearest_km(origin, items[key]), key)
        if best is None or candidate < best:
            best = candidate
    if not best:
        raise ValueError("Empty layer")
    return dict(objectid=best[1], km=str(round(best[0], 3)))


class FacilityIndex:
    """Use the angular nearest only as a seed, then refine every possible closer asset."""

    def __init__(self, items: dict[int, BaseGeometry]):
        if not items:
            raise ValueError("Empty layer")
        self.keys = list(items)
        self.items = items
        self.tree = STRtree(list(items.values()))

    def nearest(self, origin: BaseGeometry) -> dict[str, int | str]:
        seed = self.keys[int(self.tree.nearest(origin))]
        limit = float(nearest_km(origin, self.items[seed])) + 1e-6
        dx, dy = limit / 70, limit / 109
        x, y, u, v = origin.bounds
        indices = self.tree.query(box(x - dx, y - dy, u + dx, v + dy))
        choices = {self.keys[i]: self.items[self.keys[i]] for i in indices}
        return nearest(origin, choices)


def resolve(
    claim: dict[str, Any], titles: dict[str, dict[str, Any]], sites: dict[str, Point], at: date
) -> tuple[dict[str, str], BaseGeometry | None]:
    states: dict[str, str] = {}
    polygons = []
    for key in claim["ids"]:
        if key not in titles:
            states[key] = "NO_MATCH"
            continue
        row = titles[key]
        if "operation" in claim and row["properties"]["operation_name"] != claim["operation"]:
            raise ValueError("Operation mismatch")
        geo = shape(row["geometry"])
        if not geo.is_valid or geo.is_empty or geo.geom_type not in {"Polygon", "MultiPolygon"}:
            raise ValueError("Invalid title polygon")
        states[key] = lifecycle(row["properties"], at)
        if states[key] == "IN_TERM":
            polygons.append(geo)
    if not polygons:
        return states, None
    origin: BaseGeometry = union_all(polygons)
    if "site" in claim or "approximate_xy" in claim:
        if "site" in claim:
            pt = sites[claim["site"]]
        else:
            transform = Transformer.from_crs(claim["epsg"], 7844, always_xy=True)
            pt = Point(*transform.transform(*claim["approximate_xy"]))
        if not origin.covers(pt):
            raise ValueError("Site outside registered title")
        origin = pt
    return states, origin
