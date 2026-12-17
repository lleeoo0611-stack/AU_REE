"""Bounded multi-document research intake. Network access requires explicit source grants."""

import random
import re
import subprocess
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import date
from hashlib import file_digest, sha256
from io import BytesIO
from pathlib import Path
from uuid import UUID

import httpx
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from schemas._base import StrictModel

from .local_importer import Rights, read_pdf
from .markit import AccessError, stream_pdf
from .reference_resolver import Citation, references
from .reference_resolver import Listing as Listing
from .registry import Publication, Registry


class Event(StrictModel):
    uid: str
    status: str
    depth: int
    kind: str
    occurrence_id: UUID | None = None
    sha256: str | None = None
    pages: int = 0
    mentions: dict[str, dict[str, int]] = {}


_TYPES = {
    "RESOURCE": r"\b(?:MRE|JORC|Mineral Resources?|Resource Estimate)\b",
    "METALLURGY": r"metallurg|leach|recovery|processing|MREO",
    "STUDY": r"\b(?:DFS|PFS|scoping|feasibility)\b",
    "ANNUAL": r"annual (?:and sustainability )?report",
    "PERIODIC": r"quarter|half.year|activities report",
    "PRESENTATION": r"presentation",
}


def classify(title: str) -> str:
    return next(
        (kind for kind, pattern in _TYPES.items() if re.search(pattern, title, re.I)), "OTHER"
    )


def native(data: bytes) -> list[str]:
    return [page.extract_text() for page in PdfReader(BytesIO(data), strict=True).pages]


def poppler(data: bytes) -> list[str]:
    result = subprocess.run(
        ["pdftotext", "-layout", "-", "-"], input=data, capture_output=True, timeout=120, check=True
    )
    return result.stdout.decode().removesuffix("\f").split("\f")


def _register(
    registry: Registry,
    folder: Path,
    item: Listing,
    rights: Rights,
    client: httpx.Client,
    live: bool,
    event: Event,
) -> bytes:
    rights.require_local()
    path = folder / (item.uid + ".pdf")
    if not path.resolve().is_relative_to(folder.resolve()):
        raise ValueError("Link outside dropzone")
    expected = item.sha256
    flat = folder / (item.documentKey + ".pdf")
    if expected and not path.exists() and flat.is_file():
        path = flat
    if item.date is None:
        data = read_pdf(path.parent, path.name, rights)
        if sha256(data).hexdigest() != expected:
            raise ValueError("Observation digest mismatch")
        event.sha256 = expected
        return data
    pub = Publication(
        provider=item.provider,
        event_key=f"{item.symbol}/{item.documentKey}",
        title=item.headline,
        published_at=item.date,
        source_url=item.source,
        rights=rights,
    )
    history = registry.history(pub.provider, pub.event_key)
    if history:
        prior = history[-1]
        if prior.publication != pub or item.sha256 not in (None, prior.document.sha256):
            raise ValueError("Publication conflict")
        if path.is_symlink():
            raise ValueError("Unexpected dropzone link")
        if path.exists():
            with path.open("rb") as source:
                if file_digest(source, "sha256").hexdigest() != prior.document.sha256:
                    raise ValueError("Changed local file requires explicit revision")
        receipt = prior
    else:
        if not path.exists() and live and item.provider != "Local":
            path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            digest = stream_pdf(client, item.source, path)
            expected = expected or digest
        elif not expected:
            if not path.exists():
                raise FileNotFoundError
            raise ValueError("Unregistered dropzone file requires digest")
        receipt = registry.register(path.parent, path.name, pub, expected_sha256=expected)
    digest = receipt.document.sha256
    data = read_pdf(registry.raw, digest + ".pdf", rights)
    if sha256(data).hexdigest() != digest:
        raise ValueError("Corrupt archive")
    event.occurrence_id = receipt.occurrence_id
    event.sha256 = digest
    return data


def acquire(
    registry: Registry,
    folder: Path,
    items: list[Listing],
    grants: dict[str, Rights],
    at: date,
    *,
    depth: int = 1,
    live: bool = False,
    limit: int = 100,
    transport: httpx.BaseTransport | None = None,
    pause: Callable[[float], None] = time.sleep,
    reader: Callable[[bytes], list[str]] = native,
    inspect_pages: Callable[[str, list[str]], dict[str, dict[str, int]]] | None = None,
) -> tuple[list[Event], list[Citation]]:
    if not 0 <= depth <= 3 or not 1 <= limit <= 1000:
        raise ValueError("Invalid crawl bounds")
    catalog: dict[str, Listing] = {}
    for item in items:
        if item.day <= at and catalog.setdefault(item.uid, item) != item:
            raise ValueError("Conflicting announcement identity")
    events = []
    links = []
    visited = set()
    remaining = limit
    blocked: set[str] = set()
    pending: dict[str, list[Listing]] = defaultdict(list)
    for entry in catalog.values():
        if entry.seed:
            pending[entry.symbol].append(entry)
    for level in range(depth + 1):
        following: dict[str, list[Listing]] = defaultdict(list)
        for symbol, group in sorted(pending.items()):
            with httpx.Client(transport=transport, timeout=45, follow_redirects=False) as client:
                for item in sorted(group, key=lambda x: (x.day, x.uid), reverse=True):
                    if item.uid in visited:
                        continue
                    visited.add(item.uid)
                    event = Event(
                        uid=item.uid,
                        status="SOURCE_RESTRICTED",
                        depth=level,
                        kind=classify(item.headline),
                    )
                    events.append(event)
                    if item.uid not in grants:
                        continue
                    if remaining <= 0:
                        event.status = "BUDGET_LIMIT"
                        continue
                    remaining -= 1
                    try:
                        data = _register(
                            registry,
                            folder,
                            item,
                            grants[item.uid],
                            client,
                            live and symbol not in blocked,
                            event,
                        )
                        pages = reader(data)
                        event.pages = len(pages)
                        if not any(p.strip() for p in pages):
                            event.status = "OCR_REQUIRED"
                            continue
                        if inspect_pages:
                            event.mentions = inspect_pages(symbol, pages)
                        for link in references(item, pages, list(catalog.values())):
                            links.append(link)
                            if (
                                level < depth
                                and len(link.candidates) == 1
                                and link.candidates[0] not in visited
                            ):
                                following[symbol].append(catalog[link.candidates[0]])
                        event.status = "REGISTERED" if item.date else "OBSERVED_ONLY"
                    except PermissionError:
                        event.status = "SOURCE_RESTRICTED"
                    except FileNotFoundError:
                        if event.sha256:
                            event.status = "EXTRACTION_FAILED"
                        else:
                            event.status = (
                                "TRANSFER_REFUSED" if symbol in blocked else "SOURCE_NOT_FOUND"
                            )
                    except (httpx.HTTPError, AccessError):
                        blocked.add(symbol)
                        event.status = "TRANSFER_REFUSED"
                    except (
                        ValueError,
                        OSError,
                        subprocess.SubprocessError,
                        PyPdfError,
                        RuntimeError,
                    ) as exc:
                        event.status = "EXTRACTION_FAILED" if event.sha256 else "INVALID_SOURCE"
                        registry.record_failure(
                            sha256(item.model_dump_json().encode()).hexdigest(),
                            item.uid,
                            type(exc).__name__,
                        )
            if live:
                pause(random.uniform(2, 5))
        pending = following
    return events, links
