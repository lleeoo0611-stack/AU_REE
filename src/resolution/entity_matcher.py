"""Conservative, evidence-scoped project to tenement links."""

import json
import re
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from unicodedata import normalize
from uuid import UUID, uuid5

from pydantic import Field
from shapely.geometry import shape

from domain.titles import title
from ingestion.registry import content_id
from schemas import Project, Tenement
from schemas._base import StrictModel, Text
from schemas.entities import State


class Claim(StrictModel):
    project_id: UUID
    label: Text
    state: State
    number: Text
    status: Text
    reported_on: date
    published_on: date
    document_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    page: int = Field(ge=1)


class Decision(StrictModel):
    claim: Claim
    as_of: date
    status: Literal["MATCHED", "REVIEW_REQUIRED"]
    reason: str | None = None
    tenement_id: UUID | None = None
    suggestions: list[UUID] = Field(default_factory=list)
    source_versions: list[str] = Field(default_factory=list)
    valid_from: date | None = None
    valid_to: date | None = None


def _name(label: str) -> str:
    label = re.sub("[‐‑–—]", "-", normalize("NFC", label))
    return re.sub(r"\s+project$", "", " ".join(label.casefold().split()))


def _names(project: Project) -> set[str]:
    return {_name(n) for n in [project.project_name, *project.aliases]}


def _decide(projects: list[Project], c: Claim, leases: list[Tenement], at: date) -> Decision:
    versions: list[str] = []

    def review(reason: str) -> Decision:
        suggestions = [
            p.project_id
            for p in projects
            if p.state == c.state
            and any(SequenceMatcher(None, _name(c.label), n).ratio() >= 0.8 for n in _names(p))
        ]
        return Decision(
            claim=c,
            as_of=at,
            status="REVIEW_REQUIRED",
            reason=reason,
            source_versions=versions,
            suggestions=suggestions,
        )

    if not c.reported_on <= c.published_on <= at:
        return review("NOT_VISIBLE")
    try:
        number = title(c.state, c.number)
    except ValueError:
        return review("INVALID_NUMBER")
    candidates = [
        t for t in leases if t.jurisdiction == c.state and t.official_tenement_number == number
    ]
    versions = [t.source_layer_version for t in candidates]
    if len(candidates) > 1:
        # Discard only fully dated versions wholly outside the reporting interval.
        # An overlapping or undated title cannot be resolved by taking the latest.
        possible = [
            t
            for t in candidates
            if t.valid_from is None
            or t.valid_to is None
            or t.valid_from > t.valid_to
            or not (t.valid_to < c.reported_on or t.valid_from > at)
        ]
        if len(possible) != 1:
            return review("AMBIGUOUS")
        candidates = possible
    if len(candidates) != 1:
        return review("AMBIGUOUS" if candidates else "NOT_FOUND")
    t = candidates[0]
    if t.tenement_type != number.split()[0]:
        return review("TYPE_CONFLICT")
    names = [p for p in projects if p.state == c.state and _name(c.label) in _names(p)]
    if len(names) != 1 or names[0].project_id != c.project_id:
        return review("NAME_CONFLICT")
    project = names[0]
    if project.geometry and not shape(project.geometry.model_dump()).intersects(
        shape(t.geometry.model_dump())
    ):
        return review("LOCATION_CONFLICT")
    if c.status.upper() != t.tenement_status.upper():
        return review("STATUS_CONFLICT")
    if t.tenement_status.upper() not in ("ACTIVE", "LIVE"):
        return review("NOT_GRANTED")
    if t.valid_from is None or t.valid_to is None:
        return review("NO_PERIOD")
    if not t.valid_from <= c.reported_on <= at <= t.valid_to:
        return review("OUTSIDE_PERIOD")
    return Decision(
        claim=c,
        as_of=at,
        status="MATCHED",
        tenement_id=t.tenement_id,
        source_versions=versions,
        valid_from=t.valid_from,
        valid_to=t.valid_to,
    )


def resolve(
    projects: list[Project], claims: list[Claim], leases: list[Tenement], at: date
) -> list[Decision]:
    by_id = {p.project_id: p for p in projects}
    if len(by_id) != len(projects):
        raise ValueError("Duplicate project UUID")
    answers = []
    for c in claims:
        if c.project_id not in by_id or by_id[c.project_id].state != c.state:
            answers.append(
                Decision(claim=c, as_of=at, status="REVIEW_REQUIRED", reason="STATE_CONFLICT")
            )
        else:
            answers.append(_decide(projects, c, leases, at))
    return answers


def queue_reviews(path: Path, decisions: list[Decision]) -> None:
    """Single-writer batch. Retain earlier decisions, including manual resolutions."""
    items = json.loads(path.read_bytes()) if path.exists() else []
    seen = {i["review_id"] for i in items}
    for d in decisions:
        if d.status != "REVIEW_REQUIRED":
            continue
        c = d.claim
        key = str(uuid5(c.project_id, d.model_dump_json()))
        if key in seen:
            continue

        items.append(
            dict(
                review_id=key,
                document_id=str(content_id(c.document_sha256)),
                page_number=c.page,
                field_name="official_tenement_number",
                original_value=c.number,
                corrected_value=None,
                error_code=d.reason,
                validation_error_pct=None,
                escalation_attempts=0,
                status=d.status,
                review_reason=d.reason,
                reviewed_at=None,
                evidence=d.model_dump(mode="json"),
            )
        )
        seen.add(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(json.dumps(items, ensure_ascii=False, indent=2).encode())
    Path(f.name).replace(path)
