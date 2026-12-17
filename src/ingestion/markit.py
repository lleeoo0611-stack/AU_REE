"""Opt-in public announcement sampling. No login, consent automation or redirect following."""

import argparse
import json
import random
import re
import time
from collections.abc import Callable, Iterable
from hashlib import file_digest, sha256
from http.cookiejar import Cookie
from importlib import import_module
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import httpx
from pydantic import AwareDatetime, BaseModel, Field

HOST = "asx.api.markitdigital.com"
API = f"https://{HOST}/asx-research/1.0"
MAX_BYTES = 100 * 1024 * 1024


class AccessError(ValueError):
    """The source or authorization does not permit this transfer."""


class Announcement(BaseModel):
    date: AwareDatetime
    headline: str = Field(min_length=1)
    documentKey: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


def parse_listing(symbol: str, payload: object) -> list[Announcement]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if (
        not isinstance(data, dict)
        or data.get("symbol") != symbol
        or not isinstance(data.get("items"), list)
    ):
        raise ValueError("Invalid company announcement response")
    return [Announcement.model_validate(item) for item in data["items"]]


def _browser_listing(url: str) -> Any:
    """Optional anonymous session only. Never attach to a user browser or import a profile."""
    try:
        session_class = import_module("scrapling.fetchers").StealthySession
    except ImportError as exc:
        raise RuntimeError("Install the announcements extra in setup") from exc
    with session_class(
        headless=True, solve_cloudflare=False, google_search=False, retries=1
    ) as session:
        return session.fetch(url)


def _session_cookies(client: httpx.Client, cookies: Iterable[dict[str, Any]]) -> None:
    """Copy only this session's first-party cookies, keeping their path and lifetime."""
    for item in cookies:
        if item.get("domain") != HOST or item.get("partitionKey"):
            continue
        path = item.get("path", "/")
        expires = item.get("expires", -1)
        if not path.startswith("/") or (expires != -1 and expires <= time.time()):
            continue
        cookie = Cookie(
            version=0,
            name=item["name"],
            value=item["value"],
            port=None,
            port_specified=False,
            domain=HOST,
            domain_specified=False,
            domain_initial_dot=False,
            path=path,
            path_specified=True,
            secure=True,
            expires=None if expires == -1 else int(expires),
            discard=True,
            comment=None,
            comment_url=None,
            rest={},
        )
        client.cookies.jar.set_cookie(cookie)


def fetch_listing(
    client: httpx.Client, symbol: str, *, browser: bool = False
) -> list[Announcement]:
    if not re.fullmatch(r"[A-Z0-9]{2,6}", symbol):
        raise ValueError("Expected an ASX symbol")
    url = f"{API}/companies/{symbol}/announcements?count=20&market_sensitive=false"
    if browser:
        response = _browser_listing(url)
        if response.status != 200 or httpx.URL(response.url) != httpx.URL(url):
            raise AccessError("Listing refused or redirected")
        items = parse_listing(symbol, json.loads(response.body))
        _session_cookies(client, response.cookies)
        return items
    result = client.get(url, follow_redirects=False)
    result.raise_for_status()
    return parse_listing(symbol, result.json())


def _download(client: httpx.Client, item: Announcement, directory: Path) -> str:
    """Write only a complete PDF. Reuse a previously verified local file by key."""
    return stream_pdf(
        client, f"{API}/file/{item.documentKey}", directory / f"{item.documentKey}.pdf"
    )


def stream_pdf(client: httpx.Client, url: str, destination: Path) -> str:
    """Caller must construct the URL from a validated first-party listing."""
    if destination.is_symlink():
        raise AccessError("Unexpected link")
    if destination.exists():
        with destination.open("rb") as existing:
            if existing.read(5) != b"%PDF-":
                raise ValueError("unexpected local content")
            existing.seek(max(0, destination.stat().st_size - 2048))
            if b"%%EOF" not in existing.read():
                raise ValueError("incomplete local content")
            existing.seek(0)
            return file_digest(existing, "sha256").hexdigest()
    with client.stream("GET", url, follow_redirects=False) as response:
        response.raise_for_status()
        mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if response.status_code != 200 or mime not in {
            "application/pdf",
            "application/octet-stream",
        }:
            raise AccessError("Not a PDF response")
        digest = sha256()
        with NamedTemporaryFile(dir=destination.parent, delete=False) as tmp:
            temp_path = Path(tmp.name)
            try:
                for chunk in response.iter_bytes(chunk_size=65536):
                    if tmp.tell() + len(chunk) > MAX_BYTES:
                        raise ValueError("oversize PDF")
                    if tmp.tell() == 0 and not chunk.startswith(b"%PDF-"):
                        raise AccessError("Missing PDF signature")
                    digest.update(chunk)
                    tmp.write(chunk)
                tmp.seek(max(tmp.tell() - 2048, 0))
                if b"%%EOF" not in tmp.read():
                    raise ValueError("incomplete PDF")
                tmp.close()
                destination.hardlink_to(temp_path)
            finally:
                temp_path.unlink(missing_ok=True)
    return digest.hexdigest()


def collect(
    symbols: Iterable[str],
    directory: Path,
    *,
    authorized: bool,
    browser: bool = False,
    match: str = "JORC|Mineral Resource|Annual Report",
    listing_only: bool = False,
    pause: Callable[[float], None] = time.sleep,
    transport: httpx.BaseTransport | None = None,
) -> list[dict[str, str]]:
    """One isolated session per company. Record refusals without retrying or logging headers."""
    if not authorized:
        raise AccessError("Confirm source and processing permissions before collection")
    pattern = re.compile(match, re.IGNORECASE)
    results: list[dict[str, str]] = []
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for symbol in symbols:
        record = {"symbol": symbol}
        try:
            with httpx.Client(transport=transport, timeout=45, follow_redirects=False) as client:
                items = fetch_listing(client, symbol, browser=browser)
                if not items:
                    results.append({**record, "status": "EMPTY_LIST"})
                for item in items:
                    record = {
                        "symbol": symbol,
                        "documentKey": item.documentKey,
                        "headline": item.headline,
                        "date": item.date.isoformat(),
                    }
                    if listing_only or not pattern.search(item.headline):
                        results.append({**record, "status": "LISTED"})
                        continue
                    checksum = _download(client, item, directory)
                    results.append({**record, "sha256": checksum, "status": "DOWNLOADED"})
        except (httpx.HTTPError, ValueError, OSError) as exc:
            reason = (
                str(exc.response.status_code)
                if isinstance(exc, httpx.HTTPStatusError)
                else type(exc).__name__
            )
            results.append({**record, "status": "REVIEW_REQUIRED", "reason": reason})
        finally:
            pause(random.uniform(2, 5))
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbols", nargs="+")
    parser.add_argument("--authorized", action="store_true", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scrapling", action="store_true")
    parser.add_argument("--list-only", action="store_true")
    parser.add_argument("--match", default="JORC|Mineral Resource|Annual Report")
    args = parser.parse_args()
    records = collect(
        args.symbols,
        args.output,
        authorized=args.authorized,
        browser=args.scrapling,
        match=args.match,
        listing_only=args.list_only,
    )
    print(json.dumps(records, indent=2, ensure_ascii=False))
    if any(row["status"] == "REVIEW_REQUIRED" for row in records):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
