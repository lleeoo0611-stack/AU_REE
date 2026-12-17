"""Read approved state services by digest. Refreshes produce new research pins only."""

import json
from datetime import date
from importlib import import_module
from io import BytesIO
from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import httpx
from pydantic import model_validator
from shapely import from_wkb
from shapely.geometry import mapping

from schemas._base import StrictModel

from .catalogue_cache import read_blob, save_blob
from .national_roster import Digest

ENDPOINTS = {
    "WA": "https://public-services.slip.wa.gov.au/public/rest/services/SLIP_Public_Services/Industry_and_Mining/MapServer/3/query",
    "NT": "https://geoscience.nt.gov.au/contents/prod/Downloads/NT_MineralTitles_shp.zip",
    "VIC": "https://opendata.maps.vic.gov.au/geoserver/ows",
    "QLD": "https://spatial-gis.information.qld.gov.au/arcgis/rest/services/Economy/CurrentQldResourceAuthorities/FeatureServer/40/query",
    "NSW": "https://public-gs.geoscience.nsw.gov.au/geoserver/ows",
}
MAX_BYTES = 32 * 1024 * 1024


class Asset(StrictModel):
    state: Literal["WA", "VIC", "QLD", "NSW", "NT"]
    url: str
    sha256: Digest
    licence: Literal["CC BY 4.0", "CC BY"]
    captured: date

    @model_validator(mode="after")
    def official(self) -> Self:
        parts = urlsplit(self.url)
        if (
            parts._replace(query="", fragment="").geturl() != ENDPOINTS[self.state]
            or parts.fragment
        ):
            raise ValueError("Unrecognised service")
        args = parse_qs(parts.query)
        if self.state in {"NSW", "VIC"}:
            types = {
                "NSW": {"mining-and-exploration:titles_title_granted"},
                "VIC": {"open-data-platform:" + x for x in ("min", "el", "rl")},
            }
            if (
                args.get("request") != ["GetFeature"]
                or len(args.get("typeNames", [])) != 1
                or args["typeNames"][0] not in types[self.state]
            ):
                raise ValueError("Expected the granted title service")
        return self


def read_asset(cache: Path, asset: Asset) -> bytes:
    return read_blob(cache, asset.sha256)


def capture(client: httpx.Client, cache: Path, asset: Asset, today: date) -> Asset:
    with client.stream("GET", asset.url, follow_redirects=False) as response:
        response.raise_for_status()
        data = bytearray()
        for block in response.iter_bytes(65536):
            if len(data) + len(block) > MAX_BYTES:
                raise ValueError("Oversized title layer")
            data.extend(block)
    if asset.state == "NT":
        check_zip(bytes(data))
    else:
        doc = json.loads(data)
        if "error" in doc or not ("features" in doc or "objectIds" in doc):
            raise ValueError("Missing title service response")
    digest = save_blob(cache, bytes(data))
    return asset.model_copy(update=dict(sha256=digest, captured=today))


def check_zip(data: bytes) -> None:
    with ZipFile(BytesIO(data)) as archive:
        names = archive.namelist()
        if (
            len(set(names)) != len(names)
            or len(names) > 256
            or sum(f.file_size for f in archive.infolist()) > 256 * 1024 * 1024
            or any("/" in n or "\\" in n or ".." in n for n in names)
            or not {"MIN_TITLE_PROD_GRNT.shp", "MIN_TITLE_EXPL_GRNT.shp"} <= set(names)
        ):
            raise ValueError("Unexpected NT archive")


def nt_rows(data: bytes, labels: set[str]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Read only the holder role from public grant tables, without a dataframe or extraction."""
    check_zip(data)
    try:
        raw = import_module("pyogrio.raw")
    except ModuleNotFoundError as exc:
        raise ValueError("NT replay requires pyogrio. Use --extra gis") from exc
    result = []
    for layer in ("MIN_TITLE_EXPL_GRNT", "MIN_TITLE_PROD_GRNT"):
        meta, _, geometries, columns = raw.read(
            data,
            layer=layer,
            columns=["TITLEID", "STATUS", "DT_GRNT", "DT_EXPIRY", "HLD_TYPE", "PTY_NAME"],
            where="HLD_TYPE='Holder'",
            datetime_as_string=True,
        )
        if meta["crs"] != "EPSG:4283":
            raise ValueError("Changed NT source CRS")
        for wkb, row in zip(geometries, zip(*columns, strict=True), strict=True):
            props = dict(zip(meta["fields"], row, strict=True))
            if props["TITLEID"] in labels:
                result.append((props, mapping(from_wkb(wkb))))
    return result
