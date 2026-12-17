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
CATALOGUE = "https://catalog.sarig.sa.gov.au/api/3/action/package_search"
PAGE_SIZE = 50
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
    record_no: str | None = None
    tenements: tuple[str, ...] = ()
    publication_date: str | None = None


@dataclass(frozen=True)
class SearchPage:
    term: str
    start: int
    count: int
    next_start: int | None


def _parameters(term: str, start: int) -> dict[str, str]:
    if (
        not isinstance(term, str)
        or not re.fullmatch(r"[\w][\w /.-]{0,99}", term)
        or type(start) is not int
        or start < 0
    ):
        raise ValueError("Expected a literal catalogue term and nonnegative offset")
    return dict(q=f'"{term}"', sort="name asc", start=str(start), rows=str(PAGE_SIZE))


def _catalogue(data: bytes) -> tuple[list[Record], SearchPage]:
    envelope = json.loads(data)
    start, term = envelope["start"], envelope["term"]
    _parameters(term, start)
    doc = json.loads(envelope["response"])
    if doc.get("success") is not True:
        raise ValueError("SARIG service error")
    count = doc["result"]["count"]
    results = doc["result"]["results"]
    if type(count) is not int or start > count or len(results) != min(count - start, PAGE_SIZE):
        raise ValueError("Invalid catalogue window")
    items = []
    for e in results:
        titles = e.get("tenement", [])
        if (
            e.get("private") is not False
            or e.get("state") != "active"
            or (e.get("organization") or {}).get("name") != AGENCY
            or not isinstance(titles, list)
            or any(not isinstance(t, str) or not t.strip() for t in titles)
        ):
            raise ValueError("Unconfirmed public SARIG record")
        items.append(
            Record(
                e["id"],
                e["title"],
                e.get("abstract") or e.get("notes") or "",
                e.get("metadata_modified"),
                e.get("license_url"),
                tuple(
                    r["url"]
                    for r in e.get("resources", [])
                    if (r.get("url") or "").startswith("https://")
                ),
                "SARIG_CKAN",
                e["name"],
                e.get("record_no"),
                tuple(titles),
                e.get("publication_date") or None,
            )
        )
    end = start + len(results)
    return items, SearchPage(term, start, count, end if end < count else None)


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


def _decode(data: bytes) -> tuple[list[Record], SearchPage | None]:
    page = None
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Invalid catalogue size")
    if data.lstrip().startswith(b"{"):
        raw = json.loads(data)
        if raw.get("endpoint") == CATALOGUE:
            items, page = _catalogue(data)
        else:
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
                    tuple(
                        r["url"] for r in e["resources"] if r.get("url", "").startswith("https://")
                    ),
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
    return items, page


def records(data: bytes) -> list[Record]:
    return _decode(data)[0]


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


def _request(client: httpx.Client, url: str, params: dict[str, str]) -> bytes:
    with client.stream(
        "GET",
        url,
        params=params,
        headers={"User-Agent": "AU-REE/1.0 (research metadata discovery)"},
        follow_redirects=False,
    ) as response:
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            if len(body) + len(chunk) > MAX_BYTES:
                raise ValueError("Catalogue too large")
            body.extend(chunk)
    return bytes(body)


def search(client: httpx.Client, directory: Path) -> str:
    return _store(directory, _request(client, ENDPOINT, {"q": "sarig", "rows": "100"}))


def catalogue_search(client: httpx.Client, directory: Path, term: str, start: int = 0) -> str:
    response = _request(client, CATALOGUE, _parameters(term, start))
    envelope = dict(endpoint=CATALOGUE, term=term, start=start, response=response.decode("utf-8"))
    return _store(directory, json.dumps(envelope, ensure_ascii=False, sort_keys=True).encode())


def _load(directory: Path, digest: str) -> tuple[list[Record], SearchPage | None]:
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid digest")
    data = (directory / digest).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("Catalogue digest mismatch")
    return _decode(data)


def replay(directory: Path, digest: str) -> list[Record]:
    return _load(directory, digest)[0]


def main(argv: list[str]) -> None:
    p = argparse.ArgumentParser(prog="au-ree gis sarig", description=__doc__)
    options = p.add_mutually_exclusive_group(required=True)
    options.add_argument("--sha256")
    options.add_argument("--import-file", type=Path)
    options.add_argument(
        "--mode", choices=["live"], help="Query Data.SA or search the SARIG Catalogue with --term"
    )
    p.add_argument("--directory", type=Path, required=True)
    p.add_argument("--query", default="", help="Local text filter")
    p.add_argument("--term", help="Live SARIG CKAN phrase search, one page at a time")
    p.add_argument("--start", type=int, default=0)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args(argv)
    if args.output.exists():
        raise FileExistsError(args.output)
    if (args.term is not None and not args.mode) or (args.start and not args.term):
        p.error("--term needs --mode live, --start needs --term")
    if args.mode:
        with httpx.Client(timeout=30) as client:
            digest = (
                catalogue_search(client, args.directory, args.term, args.start)
                if args.term is not None
                else search(client, args.directory)
            )
    elif args.import_file:
        digest = _store(args.directory, args.import_file.read_bytes())
    else:
        digest = args.sha256
    rows, page = _load(args.directory, digest)
    matches = [
        dict(asdict(r), sa_wfs=title_service(r))
        for r in rows
        if args.query.casefold() in (r.title + " " + r.abstract).casefold()
    ]
    result = dict(sha256=digest, discovery_only=True, query=args.query, matches=matches)
    if page:
        result["page"] = asdict(page)
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(json.dumps(dict(source=digest, records=len(rows), matches=len(matches), published=0)))
