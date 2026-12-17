"""Research title records, with jurisdiction-specific validity and holder checks."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from shapely import union_all
from shapely.geometry.base import BaseGeometry

from domain.titles import research_title
from ingestion.national_roster import words

from .crs import STORAGE, normalize


@dataclass(frozen=True)
class Parcel:
    state: str
    label: str
    holder: str
    active: bool
    start: date | None
    end: date | None
    geom: BaseGeometry


# Source label, holder, first grant, expiry, required status field and value.
_FIELDS = {
    "VIC": ("tno", "own_name", "grant1_dt", "expl_dt", "status", "CURRE"),
    "QLD": (
        "displayname",
        "authorisedholdername",
        "approvedate",
        "expirydate",
        "permitstatus",
        "Granted",
    ),
    "NT": ("TITLEID", "PTY_NAME", "DT_GRNT", "DT_EXPIRY", "STATUS", "Current"),
    "WA": ("fmt_tenid", "holder1", "startdate", "enddate", "tenstatus", "LIVE"),
    # NSW publishes granted, historical and application records on different layers.
    "NSW": ("title", "holder", "grant_date", "expiry_date", None, None),
}


def _day(state: str, raw: str | int | None) -> date | None:
    if not raw:
        return None
    if isinstance(raw, int):
        tz = {"QLD": "Australia/Brisbane", "WA": "Australia/Perth"}[state]
        return datetime.fromtimestamp(raw / 1000, ZoneInfo(tz)).date()
    return datetime.fromisoformat(raw).date()


def regional_row(state: str, props: dict[str, Any], geom: BaseGeometry) -> Parcel:
    key, holder, start, end, status, value = _FIELDS[state]
    if geom.geom_type not in ("Polygon", "MultiPolygon") or geom.is_empty or not geom.is_valid:
        raise ValueError("Invalid title polygon")
    if state == "NT" and props["HLD_TYPE"] != "Holder":
        raise ValueError("NT agent records are not holders")
    return Parcel(
        state,
        research_title(state, props[key]),
        props[holder] or "",
        not status or props[status] == value,
        _day(state, props[start]),
        _day(state, props[end]),
        geom,
    )


def party(value: str) -> str:
    return re.sub(r"\blimited\b", "ltd", words(value))


def combine(rows: list[Parcel], at: date, holder: str) -> tuple[str, BaseGeometry | None]:
    """Only dissolve parcels with matching identity, term and holder, never add duplicate area."""
    if not rows:
        return "NO_MATCH", None
    if len({(r.state, r.label, r.start, r.end) for r in rows}) != 1:
        return "CONFLICT", None
    if not holder.strip() or any(party(r.holder) != party(holder) for r in rows):
        return "HOLDER_CONFLICT", None
    if not all(r.active for r in rows):
        return "NOT_ACTIVE", None
    r = rows[0]
    if not r.start or not r.end:
        return "UNKNOWN_TERM", None
    if not r.start <= at <= r.end:
        return "DATE_CONFLICT", None
    return "IN_TERM", union_all([p.geom for p in rows])


def features(
    doc: dict[str, Any], ids: dict[str, Any] | None
) -> list[tuple[dict[str, Any], BaseGeometry]]:
    if (
        doc.get("type") != "FeatureCollection"
        or doc.get("error")
        or doc.get("exceededTransferLimit")
        or doc.get("crs", {}).get("properties", {}).get("name")
        not in {"EPSG:7844", "urn:ogc:def:crs:EPSG::7844"}
    ):
        raise ValueError("Incomplete or misprojected layer")
    rows = doc["features"]
    if ids is None:
        if any(
            doc.get(k) != len(rows) for k in ("totalFeatures", "numberMatched", "numberReturned")
        ) or len({r["id"] for r in rows}) != len(rows):
            raise ValueError("Partial WFS response")
    else:
        key = ids["objectIdFieldName"]
        expected = ids["objectIds"]
        actual = [r["properties"][key] for r in rows]
        if (
            ids.get("exceededTransferLimit")
            or len(expected) != len(set(expected))
            or len(actual) != len(expected)
            or set(actual) != set(expected)
            or any(r["id"] != r["properties"][key] for r in rows)
        ):
            raise ValueError("Truncated or changed object IDs")
    result = []
    for row in rows:
        geom = normalize(row["geometry"], STORAGE)
        if geom.geom_type not in ("Polygon", "MultiPolygon"):
            raise ValueError("Expected a title polygon")
        result.append((row["properties"], geom))
    return result
