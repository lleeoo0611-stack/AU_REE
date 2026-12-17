"""South Australian catalogue discovery. Never follow record links or grant PDF rights."""

import argparse
import json
import re
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import httpx

from .gis_client import catalog

ENDPOINT = "https://data.sa.gov.au/data/api/3/action/package_search"
AGENCY = "department-for-energy-and-mining"
MAX_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class Record:
    id: str
    title: str
    abstract: str
    modified: str | None
    license: str | None
    links: tuple[str, ...]
    source: str
    name: str | None = None


def _iso(data: bytes) -> list[Record]:
    # Accept UTF-8 metadata exports. Reject DTDs before invoking the XML parser.
    if b"\0" in data or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", data, re.I):
        raise ValueError("Unsafe metadata")
    try:
        root = ET.fromstring(data.decode("utf-8-sig"))
    except ET.ParseError as exc:
        raise ValueError("Malformed metadata") from exc
    for element in root.iter():
        element.tag = element.tag.split("}")[-1]
    found = []
    for node in root.iter("MD_Metadata"):

        def first(*paths: str, record: ET.Element = node) -> str | None:
            for path in paths:
                element = record.find(path)
                if element is not None and (text := " ".join(" ".join(element.itertext()).split())):
                    return text
            return None

        key = first("./fileIdentifier", "./metadataIdentifier//code")
        title = first("./identificationInfo//title")
        if not key or not title:
            raise ValueError("Missing ISO metadata identity")
        links = tuple(
            link
            for item in node.iter("CI_OnlineResource")
            if (link := first("./linkage", record=item)) and link.startswith("https://")
        )
        found.append(
            Record(
                key,
                title,
                first("./identificationInfo//abstract") or "",
                first("./dateStamp", "./dateInfo//date"),
                first(".//useLimitation", ".//otherConstraints"),
                links,
                "ISO19115",
            )
        )
    if not found:
        raise ValueError("No ISO records")
    return found


def records(data: bytes) -> list[Record]:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Invalid catalogue size")
    if data.lstrip().startswith(b"{"):
        raw = json.loads(data)
        if raw.get("success") is not True:
            raise ValueError("Catalogue error")
        result = raw["result"]
        entries = result["results"]
        if len(entries) != result["count"]:
            raise ValueError("Partial catalogue")
        items = [
            Record(
                e["id"],
                e["title"],
                e.get("notes") or "",
                e.get("metadata_modified"),
                e.get("license_url"),
                tuple(r["url"] for r in e["resources"] if r.get("url", "").startswith("https://")),
                "DATA_SA",
                e["name"],
            )
            for e in entries
            if (e.get("organization") or {}).get("name") == AGENCY
        ]
    else:
        items = _iso(data)
    if len({r.id for r in items}) != len(items) or any(not r.id or not r.title for r in items):
        raise ValueError("Duplicate or missing catalogue identity")
    return items


def title_service(r: Record) -> str | None:
    """Match an advertised service to the established SA provider. No dynamic hosts."""
    if (
        r.source != "DATA_SA"
        or r.name != "mineral-exploration-production-tenements"
        or not re.fullmatch(r"https?://creativecommons\.org/licenses/by/4\.0/?", r.license or "")
    ):
        return None
    source = catalog().layers["sa"]
    endpoints = [urlsplit(url)._replace(query="", fragment="").geturl() for url in r.links]
    return (
        source.url if source.license == "CC BY 4.0" and endpoints.count(source.url) == 1 else None
    )


def _store(directory: Path, data: bytes) -> str:
    records(data)
    digest = sha256(data).hexdigest()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / digest
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(data)
    replay(directory, digest)
    return digest


def search(client: httpx.Client, directory: Path) -> str:
    with client.stream(
        "GET", ENDPOINT, params={"q": "sarig", "rows": "100"}, follow_redirects=False
    ) as response:
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            if len(body) + len(chunk) > MAX_BYTES:
                raise ValueError("Catalogue too large")
            body.extend(chunk)
    return _store(directory, bytes(body))


def replay(directory: Path, digest: str) -> list[Record]:
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid digest")
    data = (directory / digest).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("Catalogue digest mismatch")
    return records(data)


def main(argv: list[str]) -> None:
    p = argparse.ArgumentParser(prog="au-ree gis sarig", description=__doc__)
    options = p.add_mutually_exclusive_group(required=True)
    options.add_argument("--sha256")
    options.add_argument("--import-file", type=Path)
    options.add_argument("--mode", choices=["live"], help="Query Data.SA once")
    p.add_argument("--directory", type=Path, required=True)
    p.add_argument("--query", default="")
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args(argv)
    if args.output.exists():
        raise FileExistsError(args.output)
    if args.mode:
        with httpx.Client(timeout=30) as client:
            digest = search(client, args.directory)
    elif args.import_file:
        digest = _store(args.directory, args.import_file.read_bytes())
    else:
        digest = args.sha256
    rows = replay(args.directory, digest)
    matches = [
        dict(asdict(r), sa_wfs=title_service(r))
        for r in rows
        if args.query.casefold() in (r.title + " " + r.abstract).casefold()
    ]
    result = dict(sha256=digest, discovery_only=True, query=args.query, matches=matches)
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(json.dumps(dict(source=digest, records=len(rows), matches=len(matches), published=0)))
