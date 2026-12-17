"""Shared offline reader for the pinned pilot and national research layers."""

import json
import re
from hashlib import sha256
from pathlib import Path
from typing import Any

from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry


def read(directory: Path, lock: dict[str, Any], key: str) -> dict[str, Any]:
    data = (directory / (key + ".json")).read_bytes()
    if sha256(data).hexdigest() != lock[key]["sha256"]:
        raise ValueError("Changed source: " + key)
    obj: dict[str, Any] = json.loads(data)
    if "features" in obj:
        crs = obj["crs"]["properties"]["name"]
        if crs not in {"EPSG:7844", "urn:ogc:def:crs:EPSG::7844"} or obj.get(
            "exceededTransferLimit"
        ):
            raise ValueError("Invalid or truncated layer")
        if int(obj.get("totalFeatures", len(obj["features"]))) != len(obj["features"]):
            raise ValueError("Incomplete WFS")
    return obj


def title_id(props: dict[str, Any]) -> str:
    return re.sub(
        r"(\d\d)/0+(\d+)",
        r"\1/\2",
        (props.get("fmt_tenid") or props["tenement_label"]).replace(" ", ""),
    )


def layer(directory: Path, lock: dict[str, Any], kind: str) -> dict[int, BaseGeometry]:
    ids = read(directory, lock, kind + "-ids")["objectIds"]
    items: dict[int, BaseGeometry] = {}
    for start in range(0, len(ids), 900):
        for row in read(directory, lock, kind + str(start))["features"]:
            key = row["properties"]["objectid"]
            geo = shape(row["geometry"])
            if key in items or not geo.is_valid or geo.is_empty:
                raise ValueError("Duplicate or invalid facility")
            items[key] = geo
    if not ids or len(ids) != len(items) or set(items) != set(ids):
        raise ValueError("Incomplete service IDs")
    return items


def title_index(directory: Path, lock: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for k in lock:
        if k not in {"sa", "saML"} and not re.fullmatch("leases[0-9]+", k):
            continue
        for f in read(directory, lock, k)["features"]:
            props = f["properties"]
            key = title_id(props)
            if key in result:
                raise ValueError("Ambiguous title: " + key)
            result[key] = f
    return result
