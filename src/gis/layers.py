"""Adapters for the two state title systems and three Digital Atlas layers."""

import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import RootModel
from shapely.geometry import mapping

from ingestion.gis_client import Layer, Source
from schemas import Infrastructure, Tenement
from schemas.entities import State
from schemas.spatial import Area, Geometry

from .crs import area_km2, normalize

WA_TYPES = {
    "E": "EXPLORATION LICENCE",
    "M": "MINING LEASE",
    "P": "PROSPECTING LICENCE",
    "G": "GENERAL PURPOSE LEASE",
    "L": "MISCELLANEOUS LICENCE",
}


class _Parcel(RootModel[Area]):
    pass


class _Shape(RootModel[Geometry]):
    pass


def title(state: State, raw: str) -> str:
    value = raw.upper().strip()
    if state == "WA":
        wa = re.fullmatch(r"([EMGPL])\s*([0-9]{1,2})\s*/\s*([0-9]+)", value)
        if wa and int(wa[2]) and int(wa[3]):
            return f"{wa[1]} {int(wa[2]):02}/{int(wa[3])}"
    if state == "SA":
        sa = re.fullmatch(r"EL\s*([0-9]+)", value)
        if sa and int(sa[1]):
            return f"EL {int(sa[1])}"
    raise ValueError("Unsupported title for jurisdiction")


def _wa_date(value: int | None) -> date | None:
    return datetime.fromtimestamp(value / 1000, UTC).date() if value is not None else None


def _sa_date(value: str | None) -> date | None:
    # Preserve the WFS calendar day, do not guess the issuing office's time zone.
    return date.fromisoformat(value.removesuffix("Z")) if value else None


def tenement(state: State, row: dict[str, Any], version: str) -> Tenement:
    props = row["properties"]
    geom = normalize(row["geometry"], 7844)
    # Coarse jurisdiction guard, not an official border intersection.
    west, south, east, north = geom.bounds
    if (state == "WA" and (east > 129.1 or south < -36)) or (
        state == "SA" and (west < 128.9 or east > 141.1 or north > -25.9)
    ):
        raise ValueError("Geometry outside title jurisdiction")
    if state == "WA":
        number = title(state, props["fmt_tenid"])
        kind = number.split()[0]
        if props["type"].strip().upper() != WA_TYPES[kind]:
            raise ValueError("WA type conflict")
        status = props["tenstatus"]
        start, end = _wa_date(props.get("startdate")), _wa_date(props.get("enddate"))
        if end == date(2999, 12, 31):
            end = None
    else:
        number = title(state, props["tenement_label"])
        kind = props["tenement_type"]
        if number != f"{kind} {props['tenement_number']}":
            raise ValueError("SA number conflict")
        status = props["tenement_status"]
        start, end = (
            _sa_date(props.get("tenement_start_date")),
            _sa_date(props.get("tenement_expiry_date")),
        )
    return Tenement(
        tenement_id=uuid5(NAMESPACE_URL, f"au-ree/{state}/{kind}/{number}"),
        jurisdiction=state,
        official_tenement_number=number,
        tenement_type=kind,
        tenement_status=status,
        valid_from=start,
        valid_to=end,
        area_km2=Decimal(str(area_km2(geom))),
        geometry=_Parcel.model_validate_json(json.dumps(mapping(geom))).root,
        source_layer_version=version,
    )


def facility(layer: Layer, source: Source, row: dict[str, Any], version: str) -> Infrastructure:
    props = {k.lower(): v for k, v in row["properties"].items()}
    geom = normalize(row["geometry"], source.epsg)
    if layer not in ("grid", "port", "rail") or geom.geom_type not in (
        ("Point",) if layer == "port" else ("LineString", "MultiLineString")
    ):
        raise ValueError("Wrong facility geometry")
    key = UUID(props["globalid"])
    return Infrastructure(
        infrastructure_id=uuid5(key, layer),
        infrastructure_type="PORT"
        if layer == "port"
        else "RAILWAY"
        if layer == "rail"
        else "TRANSMISSION_GRID",
        infrastructure_name=props["feature_name" if layer == "grid" else "name"],
        operational_status=props.get(
            {"grid": "status", "rail": "operational_status", "port": "operational"}[layer]
        ),
        geometry=_Shape.model_validate_json(json.dumps(mapping(geom))).root,
        source_layer=source.url,
        source_version=version,
    )
