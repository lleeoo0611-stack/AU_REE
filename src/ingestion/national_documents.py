"""Grant-bound research sources. Titles set discovery priority, never resource eligibility."""

import json
import random
import re
import time
from collections import defaultdict
from collections.abc import Callable
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, Self
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import AwareDatetime, Field, model_validator

from schemas._base import StrictModel, Text

from .documents import classify
from .local_importer import Rights
from .markit import stream_pdf
from .national_roster import Citation as RosterCitation
from .national_roster import Digest, NationalRoster
from .reference_resolver import Citation, Listing
from .registry import Publication, Receipt, Registry

LEVELS = ("L1", "L2", "L3", "L4", "L5", "L6")
GOVERNMENT = {"SARIG", "WAMEX", "GEMIS", "StateGeological"}


def priority(title: str) -> str:
    # Document form outranks a passing mention in a slide deck or quarterly.
    if re.search(r"\b(?:presentation|slide deck|webinar)\b", title, re.I):
        return "L6"
    if re.search(r"\b(?:annual|quarterly|half[ -]year)\b|activities report", title, re.I):
        return "L4"
    if re.search(
        r"\b(?:MRE|Mineral Resources?|Resource (?:Estimate|Upgrade|Update|Expansions?)|(?:maiden|updated?|initial) (?:\w+ )?resource)\b",
        title,
        re.I,
    ):
        return "L1"
    if re.search(r"\b(?:PFS|DFS|BFS|scoping|(?:pre[ -]?)?feasibility)\b", title, re.I):
        return "L2"
    if classify(title) == "METALLURGY" and re.search(
        r"metallurg|leach|recovery|processing", title, re.I
    ):
        return "L3"
    if re.search(r"\b(?:drill\w*|exploration|assays?|intercepts?)\b", title, re.I):
        return "L5"
    return "UNKNOWN"


class Grant(StrictModel):
    url: Text
    rights: Rights


class Request(StrictModel):
    provider: Literal[
        "MarkitDigital",
        "InvestorHub",
        "Local",
        "CompanyWebsite",
        "SARIG",
        "WAMEX",
        "GEMIS",
        "StateGeological",
    ]
    key: str = Field(pattern=r"^[A-Za-z0-9][\w.-]*(?:/[A-Za-z0-9][\w.-]*)?$")
    url: Text
    title: Text
    published_at: AwareDatetime
    date_precision: Literal["DAY", "TIME"] = "TIME"
    sha256: Digest | None = None
    project_ids: list[UUID]
    project_pages: dict[UUID, int] = Field(default_factory=dict)
    relation: Literal["CATALOGUE", "MENTION", "SOURCE"]
    references: list[Citation] = Field(default_factory=list)
    catalogue_pages: list[Digest] = Field(default_factory=list)
    revision_of: UUID | None = None
    revision_reason: Text | None = None

    @property
    def uid(self) -> str:
        return f"{self.provider}/{self.key}"

    @model_validator(mode="after")
    def validate_origin(self) -> Self:
        if self.project_pages and (
            set(self.project_pages) != set(self.project_ids) or min(self.project_pages.values()) < 1
        ):
            raise ValueError("Incomplete project page provenance")
        parts = urlsplit(self.url)
        host = parts.hostname or ""
        if (
            parts.scheme != "https"
            or parts.username is not None
            or parts.port not in (None, 443)
            or parts.fragment
            or "\\" in self.url
            or re.search(r"[\x00-\x20]", self.url)
            or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host)
            or host.endswith((".localhost", ".local", ".internal", ".home.arpa"))
        ):
            raise ValueError("Expected a clean public HTTPS source")
        if self.provider == "Local" and not self.sha256:
            raise ValueError("Local observations require a digest")
        if self.provider in {"MarkitDigital", "InvestorHub"}:
            symbol, key = self.key.split("/")
            legacy = Listing.model_validate(
                dict(
                    provider=self.provider,
                    symbol=symbol,
                    documentKey=key,
                    headline=self.title,
                    date=self.published_at,
                    url=None if self.provider == "MarkitDigital" else self.url,
                )
            )
            if legacy.source != self.url:
                raise ValueError("Source does not match announcement identifier")
        if self.provider == "SARIG" and (
            host != "demstedpprodaue12.blob.core.windows.net"
            or not parts.path.startswith("/mesac-public/resources/files/")
            or not self.catalogue_pages
            or self.relation != "CATALOGUE"
        ):
            raise ValueError("Missing SARIG resource provenance")
        if self.provider in {"WAMEX", "GEMIS", "StateGeological"}:
            suffix = {"WAMEX": ".wa.gov.au", "GEMIS": ".nt.gov.au"}.get(self.provider, ".gov.au")
            if not host.endswith(suffix):
                raise ValueError("Unexpected government domain")
        if len(set(self.project_ids)) != len(self.project_ids) or any(
            r.source != self.uid for r in self.references
        ):
            raise ValueError("Invalid project or citation identity")
        return self


class Result(StrictModel):
    uid: str
    status: str
    occurrence_id: UUID | None = None
    sha256: Digest | None = None


class Gap(StrictModel):
    project_id: UUID
    name: str
    scope: str
    state: str
    reserved: bool
    documents: int
    occurrences: int
    unlinked_evidence: int
    counts: dict[str, int]
    missing: list[str]
    reason: str | None


class ReservedSource(ValueError):
    """Do not reintroduce reserved content via a mirror or renamed issuer."""


def _check_archive(registry: Registry, digest: str) -> None:
    archived = registry.raw / f"{digest}.pdf"
    if archived.is_symlink() or not archived.is_file():
        raise ValueError("Missing or linked archive")
    with archived.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != digest:
            raise ValueError("Corrupt archive")


def _store(
    registry: Registry,
    item: Request,
    rights: Rights,
    folder: Path,
    download: Callable[[str], tuple[Path, str]],
    protected: set[str],
) -> tuple[Receipt, str]:
    rights.require_local()
    pub = Publication(
        provider=item.provider,
        event_key=item.key,
        title=item.title,
        source_url=item.url,
        published_at=item.published_at,
        rights=rights,
        source_type="GOVERNMENT_REPORT"
        if item.provider in GOVERNMENT
        else "LICENSED_PDF"
        if item.provider == "CompanyWebsite"
        else "LOCAL_PDF",
        revision_of=item.revision_of,
        revision_reason=item.revision_reason,
    )
    history = registry.history(pub.provider, pub.event_key)
    expected = item.sha256
    if (
        history
        and history[-1].publication == pub
        and expected in (None, history[-1].document.sha256)
    ):
        receipt = history[-1]
        if receipt.document.sha256 in protected:
            raise ReservedSource
        _check_archive(registry, receipt.document.sha256)
        return receipt, "REUSED"
    if (history[-1].occurrence_id if history else None) != item.revision_of:
        raise ValueError("Explicit revision required")
    path = folder / f"{expected}.pdf" if expected else None
    if expected and path and not path.exists():
        path = registry.raw / f"{expected}.pdf"
    if path is None or not path.exists():
        if item.provider == "Local":
            raise FileNotFoundError
        path, downloaded = download(item.url)
        if downloaded in protected:
            raise ReservedSource
        expected = expected or downloaded
    return registry.register(path.parent, path.name, pub, expected_sha256=expected), "REGISTERED"


def collect(
    registry: Registry,
    items: list[Request],
    grants: dict[str, Grant],
    folder: Path,
    roster: NationalRoster,
    *,
    client: httpx.Client | None = None,
    pause: Callable[[float], None] = time.sleep,
) -> list[Result]:
    """A client is supplied only in live mode. Each event must qualify even on cache hits."""
    if len({r.uid for r in items}) != len(items):
        raise ValueError("Duplicate source event")
    if any(not set(r.project_ids) <= roster.index.keys() for r in items):
        raise ValueError("Unknown project")
    hashes, urls = roster.protected_sources
    citations: dict[tuple[str, str], dict[UUID, list[RosterCitation]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for p in roster.projects:
        if p.project_id not in roster.reserved:
            for c in p.evidence:
                source = roster.sources[c.source]
                if source.medium == "PDF":
                    citations[source.sha256, source.url][p.project_id].append(c)
    results = []
    with TemporaryDirectory(dir=registry.root) as tmp:
        cached: dict[str, tuple[Path, str]] = {}

        def download(url: str) -> tuple[Path, str]:
            if not client:
                raise FileNotFoundError
            path = Path(tmp) / (sha256(url.encode()).hexdigest() + ".pdf")
            if url not in cached:
                try:
                    cached[url] = (path, stream_pdf(client, url, path))
                finally:
                    pause(random.uniform(2, 5))
            return cached[url]

        for r in items:
            grant = grants.get(r.uid)
            status = ""
            if (
                set(r.project_ids).intersection(roster.reserved)
                or r.sha256 in hashes
                or r.url in urls
            ):
                status = "RESERVED"
            elif r.published_at.date() > roster.as_of:
                status = "AFTER_CUTOFF"
            elif grant is None or grant.url != r.url:
                status = "DENIED"
            else:
                try:
                    receipt, status = _store(registry, r, grant.rights, folder, download, hashes)
                    cited = citations.get((receipt.document.sha256, r.url), {})
                    trace = json.dumps(
                        dict(
                            request=r.model_dump(
                                mode="json",
                                exclude={"project_pages"} if not r.project_pages else None,
                            ),
                            citations={
                                str(pid): [c.model_dump() for c in evidence]
                                for pid, evidence in cited.items()
                            },
                        ),
                        sort_keys=True,
                    )
                    registry.link_research(
                        receipt.occurrence_id, sorted(set(r.project_ids) | cited.keys()), trace
                    )
                    results.append(
                        Result(
                            uid=r.uid,
                            status=status,
                            occurrence_id=receipt.occurrence_id,
                            sha256=receipt.document.sha256,
                        )
                    )
                    continue
                except ReservedSource:
                    status = "RESERVED"
                except PermissionError:
                    status = "DENIED"
                except FileNotFoundError:
                    status = "OFFLINE" if not client else "MISSING"
                except httpx.ProxyError as exc:
                    status = "PROXY_403" if str(exc).startswith("403") else "PROXY_ERROR"
                except httpx.HTTPStatusError as exc:
                    status = f"HTTP_{exc.response.status_code}"
                except (ValueError, OSError, httpx.HTTPError):
                    status = "REJECTED"
            registry.record_failure(sha256(r.model_dump_json().encode()).hexdigest(), r.uid, status)
            results.append(Result(uid=r.uid, status=status))
    return results


def gaps(registry: Registry, roster: NationalRoster) -> list[Gap]:
    docs: dict[UUID, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    occurrences: dict[UUID, set[UUID]] = defaultdict(set)
    verified: set[str] = set()
    for receipt, _, ids in registry.current_research():
        digest = receipt.document.sha256
        if digest not in verified:
            _check_archive(registry, digest)
            verified.add(digest)
        for pid in ids:
            docs[pid][priority(receipt.publication.title)].add(receipt.document.sha256)
            occurrences[pid].add(receipt.occurrence_id)
    rows = []
    for p in roster.projects:
        pid = p.project_id
        held = pid in roster.reserved
        counts = {k: len(docs[pid][k]) for k in (*LEVELS, "UNKNOWN")}
        attached: set[str] = set().union(*docs[pid].values())
        cited = {
            roster.sources[c.source].sha256
            for c in p.evidence
            if roster.sources[c.source].medium == "PDF"
        }
        pending = cited - attached
        rows.append(
            Gap(
                project_id=pid,
                name=p.name,
                scope=p.scope,
                state=p.state,
                reserved=held,
                documents=len(attached),
                unlinked_evidence=len(pending),
                occurrences=len(occurrences[pid]),
                counts=counts,
                missing=[k for k in LEVELS if not counts[k]],
                reason="RESERVED"
                if held
                else "VERIFY_CITED_PDF"
                if not occurrences[pid] and pending
                else "NO_LINKED_DOCUMENT"
                if not occurrences[pid]
                else "NO_RESOURCE_HEADLINE"
                if not counts["L1"]
                else None,
            )
        )
    return rows
