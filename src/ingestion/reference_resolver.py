"""ASX citation leads, never proof that an estimate belongs to a project."""

import re
from datetime import date as CalendarDate
from datetime import datetime
from hashlib import sha256
from typing import Literal, Self
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, Field, model_validator

from schemas._base import StrictModel, Text

from .markit import API


class Listing(StrictModel):
    symbol: str = Field(pattern=r"^[A-Z0-9]{2,6}$")
    documentKey: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    headline: Text
    date: AwareDatetime | None = None
    observed_on: CalendarDate | None = None
    provider: Literal["MarkitDigital", "InvestorHub", "Local"] = "MarkitDigital"
    url: str | None = None
    sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    seed: bool = True
    exchange: Literal["ASX", "LSE"] | None = None

    @model_validator(mode="after")
    def safe_source(self) -> Self:
        if (self.observed_on is None) == (self.date is None) or (
            self.observed_on and self.provider != "Local"
        ):
            raise ValueError(
                "Only undated local observations may replace publication time with observed_on"
            )
        if self.exchange is not None and self.provider != "Local":
            raise ValueError("Only Local sources need an explicit exchange")
        if self.provider == "MarkitDigital":
            if self.url is not None:
                raise ValueError("Markit URL is derived from documentKey")
        elif self.provider == "InvestorHub":
            if not self.documentKey.isdigit() or self.url not in {
                f"https://hermes-cdn.investorhub.com/announcement-pdfs/{market}/{self.documentKey}.pdf"
                for market in ("lse", "asx")
            }:
                raise ValueError("Unexpected issuer PDF URL")
        elif not self.sha256 or not self.url or not self.url.startswith("https://"):
            raise ValueError("Local entries require a digest and source URL")
        return self

    @property
    def uid(self) -> str:
        return f"{self.provider}/{self.symbol}/{self.documentKey}"

    @property
    def source(self) -> str:
        return self.url or f"{API}/file/{self.documentKey}"

    @property
    def london(self) -> bool:
        return self.exchange == "LSE" or (self.provider == "InvestorHub" and "/lse/" in self.source)

    @property
    def day(self) -> CalendarDate:
        if self.date is None:
            assert self.observed_on
            return self.observed_on
        return self.date.astimezone(
            ZoneInfo("Europe/London" if self.london else "Australia/Sydney")
        ).date()


class Citation(StrictModel):
    source: str
    page: int
    context_sha256: str
    cited_on: CalendarDate
    candidates: list[str]
    status: Literal["UNRESOLVED", "DATE_CANDIDATE", "AMBIGUOUS", "TITLE_CANDIDATE"]


_DATE = r"(?:\d{4}-\d\d-\d\d|\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{1,2}(?:st|nd|rd|th)?\s+[a-z]{3,9}\.?[,]?\s+\d{4})"
_CITE = re.compile(
    r"\bASX(?:\s*:\s*(?P<ticker>[a-z0-9]{2,6}))?\s+(?:market\s+)?(?:announcements?|releases?|reports?|lodgements?)\b(?:\s+(?:dated|on|of|from|released|announced|to|the|ASX))*[\s,:–-]*(?P<day>"
    + _DATE
    + r")\b",
    re.I,
)


def _parse(value: str) -> CalendarDate | None:
    value = re.sub(r"(?<=\d)(st|nd|rd|th)\b|[.,]", "", value.lower())
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def references(item: Listing, pages: list[str], catalog: list[Listing]) -> list[Citation]:
    if item.date is None or item.london:
        return []
    links = []
    for number, page in enumerate(pages, 1):
        text = " ".join(page.split())
        for match in _CITE.finditer(text):
            ticker = match["ticker"]
            if ticker and ticker.upper() != item.symbol:
                continue
            when = _parse(match["day"])
            if when is None or when > item.day:
                continue
            eligible = {
                row.uid: row
                for row in catalog
                if row.symbol == item.symbol
                and row.date is not None
                and row.day == when
                and row.uid != item.uid
                and row.date <= item.date
                and not row.london
                and not (item.sha256 and item.sha256 == row.sha256)
                and not (
                    row.provider != item.provider
                    and row.date == item.date
                    and row.headline.strip().casefold() == item.headline.strip().casefold()
                )
            }
            # Match only an immediately adjacent full headline. Never fuzzy-match
            # against an arbitrary sentence elsewhere on the page.
            tail = re.sub(
                r"[^a-z0-9]+", " ", text[match.end() : match.end() + 320].casefold()
            ).strip()
            tail = re.sub(r"^(?:titled|entitled) ", "", tail)
            titles = []
            for key, row in eligible.items():
                title = re.sub(r"[^a-z0-9]+", " ", row.headline.casefold()).strip()
                if len(title) >= 12 and (tail + " ").startswith(title + " "):
                    titles.append(key)
            candidates = sorted(titles or list(eligible))
            context = text[max(0, match.start() - 64) : match.end() + 128]
            links.append(
                Citation(
                    source=item.uid,
                    page=number,
                    cited_on=when,
                    context_sha256=sha256(context.encode()).hexdigest(),
                    candidates=candidates,
                    status="UNRESOLVED"
                    if not candidates
                    else "TITLE_CANDIDATE"
                    if len(titles) == 1
                    else "DATE_CANDIDATE"
                    if len(candidates) == 1
                    else "AMBIGUOUS",
                )
            )
    return links
