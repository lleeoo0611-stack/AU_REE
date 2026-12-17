"""Join the coverage queue to local ASX annual metadata, never to an inferred PDF.

An idsId from the public year index is neither a Markit documentKey nor a grant
to retrieve a file. Day matches are search leads, including when unique.
"""

import argparse
import csv
import html
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

_SYMBOL = re.compile(r"[A-Z0-9]{2,6}")
_SYDNEY = ZoneInfo("Australia/Sydney")
_BASE = "https://www.asx.com.au/asx/v2/statistics/announcements.do"
_DATE = re.compile(
    r'(\d{2}/\d{2}/\d{4})<br>\s*<span class="dates-time">(\d{1,2}:\d{2} [ap]m)</span>'
)
_LINK = re.compile(
    r'href="/asx/v2/statistics/displayAnnouncement\.do\?display=pdf&amp;idsId=(\d{8})">\s*([^<]+)<br>'
)
_PAGES = re.compile(r'<span class="page">\s*(\d+)\s+pages?\s*</span>')


@dataclass(frozen=True)
class Release:
    key: str
    title: str
    published_at: datetime
    pages: int


def index_url(symbol: str, year: int) -> str:
    if not _SYMBOL.fullmatch(symbol) or not 1900 <= year <= 9999:
        raise ValueError("Invalid annual index key")
    return f"{_BASE}?by=asxCode&asxCode={symbol}&timeframe=Y&year={year}"


def parse_index(data: bytes, symbol: str, year: int) -> list[Release]:
    """Fail closed on a partial index or an issuer / calendar mismatch."""
    index_url(symbol, year)
    body = data.decode("utf-8")
    if f"Released between 01/01/{year} and 31/12/{year}" not in body:
        raise ValueError("Unexpected ASX date range")
    if (
        f"No announcements were released by {symbol} during your search period." in body
        and "idsId=" not in body
    ):
        return []
    if re.findall(r"<caption>([^<]+)</caption>", body) != [f"Announcements released as {symbol}"]:
        raise ValueError("Wrong or ambiguous ASX code")
    ids = set()
    releases = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", body, re.S):
        if "<td" not in row:
            continue
        [(day, clock)] = _DATE.findall(row)
        [(key, title)] = _LINK.findall(row)
        [pages] = _PAGES.findall(row)
        stamp = datetime.strptime(day + " " + clock, "%d/%m/%Y %I:%M %p").replace(tzinfo=_SYDNEY)
        label = " ".join(html.unescape(title).split())
        if stamp.year != year or key in ids or not label or int(pages) < 1:
            raise ValueError("Conflicting or incomplete ASX record")
        releases.append(Release(key, label, stamp, int(pages)))
        ids.add(key)
    if (
        not releases
        or len(ids) != body.count("idsId=")
        or body.count("<tr>") != body.count("</tr>")
    ):
        raise ValueError("Incomplete ASX annual index")
    return releases


def reconcile(queue: Path, cache: Path, output: Path, as_of: date) -> None:
    """Keep the original queue intact. Do not infer historical ticker changes."""
    tasks: dict[tuple[str, date], int] = {}
    with queue.open(encoding="utf-8", newline="") as stream:
        records = csv.DictReader(stream)
        if records.fieldnames != ["issuer", "cited_on", "mentions"]:
            raise ValueError("Expected coverage reference_search.csv")
        for row in records:
            symbol = row["issuer"]
            day = date.fromisoformat(row["cited_on"])
            count = int(row["mentions"])
            index_url(symbol, day.year)
            if day > as_of or count < 1 or (symbol, day) in tasks or None in row:
                raise ValueError("Invalid or duplicated search task")
            tasks[symbol, day] = count
    if not tasks:
        raise ValueError("Empty reference queue")
    sources: dict[tuple[str, int], str] = {}
    matches: dict[tuple[str, date], list[str]] = defaultdict(list)
    for symbol, year in sorted({(s, d.year) for s, d in tasks}):
        path = cache / f"{symbol}{year}.html"
        if path.is_symlink():
            raise ValueError("Symlink in archive cache")
        if not path.exists():
            continue
        raw = path.read_bytes()
        for entry in parse_index(raw, symbol, year):
            matches[symbol, entry.published_at.date()].append(entry.key)
        sources[symbol, year] = sha256(raw).hexdigest()
    with output.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(
            ["issuer", "cited_on", "mentions", "status", "ids", "index_sha256", "index_url"]
        )
        for (symbol, day), count in sorted(tasks.items()):
            digest = sources.get((symbol, day.year))
            ids = sorted(matches[symbol, day])
            status = (
                "NO_INDEX"
                if not digest
                else "NO_MATCH"
                if not ids
                else "SINGLE"
                if len(ids) == 1
                else "MULTIPLE"
            )
            writer.writerow(
                [symbol, day, count, status, " ".join(ids), digest, index_url(symbol, day.year)]
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("queue", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    reconcile(args.queue, args.cache, args.output, args.as_of)
