"""Explicit scoped queries. Snapshot unmodified source responses for offline replay."""

import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Any, Literal

import httpx
from pydantic import AwareDatetime, Field
from pyproj import CRS

from schemas._base import StrictModel, Text, Versioned
from schemas.loader import _load

Layer = Literal["wa", "sa", "port", "rail", "grid"]
URL = Annotated[str, Field(pattern=r"^https://[^/\s]+/\S+$")]


class Source(StrictModel):
    provider: Text
    catalogue: URL
    url: URL
    coverage: Text
    license: Literal["CC BY 4.0"]
    epsg: Literal[3857, 7844]
    vintage: Text


class Catalog(Versioned):
    layers: dict[Layer, Source] = Field(min_length=5)


def catalog(path: Path = Path("config/data_sources.yaml")) -> Catalog:
    return _load(path, Catalog)


class Snapshot(StrictModel):
    source: Source
    params: dict[str, str]
    fetched_at: AwareDatetime
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    count: int = Field(gt=0)


def query(
    layer: Layer, *, titles: list[str] | None = None, bbox: str | None = None
) -> dict[str, str]:
    """Bound queries to exact canonical titles or a small WGS84 control window."""
    if layer in ("wa", "sa"):
        if not titles or bbox or len(titles) > 100:
            raise ValueError("Supply 1-100 titles")
        ids = sorted(set(titles))
        if layer == "sa":
            if not all(re.fullmatch(r"EL [0-9]+", n) for n in ids):
                raise ValueError("Invalid SA licence")
            return dict(
                service="WFS",
                version="1.1.0",
                request="GetFeature",
                typeName="mineral_tenements:mineral_and_or_opal_exploration_licence",
                outputFormat="application/json",
                srsName="EPSG:7844",
                CQL_FILTER="tenement_number IN (" + ",".join(n[3:] for n in ids) + ")",
            )
        if not all(re.fullmatch(r"[EMGPL] [0-9]{2}/[0-9]+", n) for n in ids):
            raise ValueError("Invalid WA title")
        return dict(
            where="fmt_tenid IN (" + ",".join(f"'{n}'" for n in ids) + ")",
            outFields="fmt_tenid,type,tenstatus,startdate,enddate,extract_da",
            outSR="7844",
            f="geojson",
        )
    if titles or not bbox:
        raise ValueError("Explicit bounding box required")
    w, s, e, n = map(float, bbox.split(","))
    if not (108 <= w < e <= 155 and -45 <= s < n <= -9):
        raise ValueError("Invalid Australian bounding box")
    return dict(
        geometry=bbox,
        geometryType="esriGeometryEnvelope",
        inSR="4326",
        spatialRel="esriSpatialRelIntersects",
        where="1=1",
        outFields="*",
        f="geojson",
        outSR="7844" if layer == "grid" else "3857",
    )


def read_features(data: bytes, epsg: int) -> list[dict[str, Any]]:
    obj = json.loads(data)
    if not isinstance(obj, dict) or obj.get("type") != "FeatureCollection" or "error" in obj:
        raise ValueError("Expected GeoJSON FeatureCollection")
    rows = obj.get("features")
    if (
        not isinstance(rows, list)
        or not rows
        or obj.get("exceededTransferLimit")
        or obj.get("properties", {}).get("exceededTransferLimit")
        or any(
            k in obj and str(obj[k]) != str(len(rows))
            for k in ("totalFeatures", "numberMatched", "numberReturned")
        )
    ):
        raise ValueError("Empty or truncated response; narrow the scope")
    try:
        name = obj["crs"]["properties"]["name"]
    except (KeyError, TypeError) as exc:
        raise ValueError("Missing response CRS") from exc
    if CRS.from_user_input(name).to_epsg() != epsg:
        raise ValueError("Unexpected CRS")
    if any(
        not isinstance(r, dict)
        or r.get("type") != "Feature"
        or not r.get("geometry")
        or not isinstance(r.get("properties"), dict)
        for r in rows
    ):
        raise ValueError("Incomplete feature")
    return rows


def fetch(
    client: httpx.Client,
    source: Source,
    params: dict[str, str],
    directory: Path,
    *,
    live: bool = False,
) -> Snapshot:
    if not live:
        raise PermissionError("Explicit live mode required")
    with client.stream("GET", source.url, params=params, follow_redirects=False) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            if len(data) + len(chunk) > 64 * 1024**2:
                raise ValueError("Query too large")
            data.extend(chunk)
    content = bytes(data)
    count = len(read_features(content, source.epsg))
    digest = sha256(content).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{digest}.geojson"
    if not path.exists():
        with NamedTemporaryFile(dir=directory) as f:
            f.write(content)
            f.flush()
            path.hardlink_to(f.name)
    snap = Snapshot(
        source=source, params=params, fetched_at=datetime.now(UTC), sha256=digest, count=count
    )
    replay(snap, directory)
    return snap


def replay(snap: Snapshot, directory: Path) -> list[dict[str, Any]]:
    data = (directory / f"{snap.sha256}.geojson").read_bytes()
    if sha256(data).hexdigest() != snap.sha256:
        raise ValueError("Snapshot hash mismatch")
    features = read_features(data, snap.source.epsg)
    if len(features) != snap.count:
        raise ValueError("Snapshot count mismatch")
    return features
