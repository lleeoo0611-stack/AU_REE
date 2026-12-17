"""Reconcile pinned issuer announcements and project mentions before local collection."""

import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urljoin, urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import Field

from schemas._base import StrictModel

from .documents import poppler
from .local_importer import read_pdf
from .national_documents import Grant, Request
from .national_roster import Digest, NationalRoster, words
from .pilot import Source
from .registry import Registry


class Release(StrictModel):
    kind: Literal["WEBLINK", "INVESTORHUB", "LIST", "EXISTING"]
    symbol: str = Field(pattern=r"^[A-Z0-9]{2,6}$")
    event: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    index_url: Source | None = None
    index_sha256: Digest | None = None
    url: Source
    sha256: Digest
    pages: dict[UUID, Annotated[int, Field(gt=0)]] = Field(min_length=1)

    @property
    def provider(self) -> Literal["Local", "InvestorHub", "CompanyWebsite"]:
        if self.kind == "EXISTING":
            return "Local"
        return "InvestorHub" if self.kind == "INVESTORHUB" else "CompanyWebsite"

    @property
    def uid(self) -> str:
        return f"{self.provider}/{self.symbol}/{self.event}"


class _Reports(HTMLParser):
    """Only consider a single link and its own list item's visible publication date."""

    def __init__(self, index: str, target: str) -> None:
        super().__init__()
        self.index = index
        self.target = target
        self.items: list[tuple[str, str]] = []
        self.parts: list[str] | None = None
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "li":
            self.links = []
            self.parts = []
        if tag == "a" and self.parts is not None:
            self.links.append(urljoin(self.index, dict(attrs).get("href") or ""))

    def handle_data(self, data: str) -> None:
        if self.parts is not None:
            self.parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag != "li" or self.parts is None:
            return
        if self.target in self.links:
            text = " ".join(" ".join(self.parts).split())
            dates = re.findall(r"\b\d{2}/\d{2}/\d{4}\b", text)
            if len(dates) != 1 or len(self.links) != 1:
                raise ValueError("Ambiguous report listing")
            self.items.append((text.replace(dates[0], "").strip(" -"), dates[0]))
        self.parts = None


def announcement(r: Release, source: str, size: int, pages: int) -> tuple[str, datetime]:
    if not r.index_url:
        raise ValueError("Missing issuer URL")
    if r.kind == "WEBLINK":
        wrapper = re.fullmatch(r"\s*wl_headlinesFunction\((.*)\)\s*;?\s*", source, re.S)
        if (
            not wrapper
            or urlsplit(r.index_url).netloc != "wcsecure.weblink.com.au"
            or not re.fullmatch(
                rf"https://wcsecure\.weblink\.com\.au/pdf/{r.symbol}/\d{{8}}\.pdf", r.url
            )
        ):
            raise ValueError("Invalid Weblink source")
        headlines = json.loads("[" + wrapper[1] + "]")[0]["headlines"]
        (event,) = [
            e
            for e in headlines
            if e["Symbol"] == r.symbol
            and re.fullmatch(
                rf"https://wcsecure\.weblink\.com\.au/clients/[\w/-]+/headline\.aspx\?headlineid={re.escape(r.event)}",
                e["pdfLink"],
                re.I,
            )
        ]
        stamp = re.fullmatch(r"/Date\((\d+)\)/", event["datetime"])
        if not stamp or event["pages"] != pages or event["fileSize"] != size:
            raise ValueError("Announcement does not corroborate PDF")
        return event["HeadlineText"], datetime.fromtimestamp(int(stamp[1]) / 1000, UTC)
    if r.kind == "INVESTORHUB":
        (script,) = re.findall(
            r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', source, re.S
        )
        seeds = json.loads(script)["props"]["pageProps"]["newsflowSeeds"]
        (node,) = [
            e["node"]
            for seed in seeds
            for e in seed.get("data", {}).get("mediaAnnouncements", {}).get("edges", [])
            if str(e["node"]["id"]) == r.event
            and e["node"]["listingKey"] == r.symbol
            and e["node"]["marketKey"] == "ASX"
        ]
        if node["pdfUrl"].split("?")[0] != r.url:
            raise ValueError("Different InvestorHub document")
        return node["header"], datetime.fromisoformat(node["postedAt"])
    if r.kind != "LIST" or urlsplit(r.index_url).netloc != urlsplit(r.url).netloc:
        raise ValueError("Unexpected report host")
    listing = _Reports(r.index_url, r.url)
    listing.feed(source)
    listing.close()
    ((title, date),) = listing.items
    return title, datetime.strptime(date, "%d/%m/%Y").replace(tzinfo=ZoneInfo("Australia/Sydney"))


def releases(
    items: list[Release],
    roster: NationalRoster,
    registry: Registry,
    cache: Path,
    folder: Path,
    grants: dict[str, Grant],
) -> list[Request]:
    """No downloads or ledger writes. Validate every item before returning any requests."""
    hashes, urls = roster.protected_sources
    result = []
    for r in items:
        if (
            r.sha256 in hashes
            or r.url in urls
            or any(
                pid in roster.reserved
                or pid not in roster.index
                or roster.index[pid].issuer != r.symbol
                for pid in r.pages
            )
        ):
            raise ValueError("Ineligible project or issuer")
        grant = grants.get(r.uid)
        if not grant or grant.url != r.url:
            raise PermissionError("Missing issuer grant")
        grant.rights.require_local()
        key = f"{r.symbol}/{r.event}"
        if r.kind == "EXISTING":
            history = registry.history(r.provider, key)
            if (
                not history
                or history[-1].document.sha256 != r.sha256
                or r.index_sha256
                or r.index_url
            ):
                raise ValueError("Missing current receipt")
            pub = history[-1].publication
            if pub.source_url != r.url or pub.rights != grant.rights:
                raise ValueError("Historic receipt mismatch")
            title, stamp = pub.title, pub.published_at
        else:
            if not r.index_sha256:
                raise ValueError("Missing issuer snapshot")
            path = cache / r.index_sha256
            if path.is_symlink() or path.stat().st_size > 16 * 1024**2:
                raise ValueError("Invalid snapshot")
            raw = path.read_bytes()
            if sha256(raw).hexdigest() != r.index_sha256:
                raise ValueError("Changed issuer snapshot")
        data = read_pdf(
            registry.raw if r.kind == "EXISTING" else folder, r.sha256 + ".pdf", grant.rights
        )
        if sha256(data).hexdigest() != r.sha256:
            raise ValueError("Changed issuer PDF")
        pages = poppler(data)
        if r.kind != "EXISTING":
            title, stamp = announcement(r, raw.decode(), len(data), len(pages))
        for pid, page in r.pages.items():
            if page > len(pages) or not any(
                f" {name} " in f" {words(pages[page - 1])} " for name in roster.index[pid].names
            ):
                raise ValueError(f"Missing named project in {key} page {page}")
        result.append(
            Request(
                provider=r.provider,
                key=key,
                url=r.url,
                title=title,
                published_at=stamp,
                date_precision="DAY" if r.kind == "LIST" else "TIME",
                sha256=r.sha256,
                project_ids=list(r.pages),
                relation="MENTION",
                catalogue_pages=[r.index_sha256] if r.index_sha256 else [],
                project_pages=r.pages,
            )
        )
    return result
