"""Research-only SA report links. A search hit is a lead, never title ownership."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from shapely.errors import ShapelyError
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from domain.titles import title
from ingestion.national_roster import ResearchProject, words
from ingestion.sarig import Record


def normalize(raw: str) -> str | None:
    """Preserve SA series. Only EL/ML are backed by the two pilot layers."""
    label = raw.strip().upper()
    m = re.fullmatch(r"(EL|ML|EML|MPL|MC|MO|T|OEL|RL|GEL)\s*([0-9]{1,10})", label)
    if not m or not int(m[2]):
        return None
    return title("SA", label) if m[1] == "EL" else f"{m[1]} {int(m[2])}"


def _party(s: str) -> str:
    return re.sub(r"\blimited\b", "ltd", words(s))


@dataclass(frozen=True)
class Lease:
    label: str
    holder: str
    start: date
    end: date
    geometry: BaseGeometry


class ClaimIndex:
    """Candidate blocks keyed by title or complete project name, scoped to SA."""

    def __init__(
        self,
        projects: list[ResearchProject],
        claims: dict[UUID, dict[str, str]],
        leases: list[Lease],
    ):
        self.projects = {p.project_id: p for p in projects if p.state == "SA"}
        self.claims = claims
        self.leases = {v.label: v for v in leases}
        if len(self.leases) != len(leases) or not claims.keys() <= self.projects.keys():
            raise ValueError("Ambiguous lease or foreign claimant")
        self.by_title: dict[str, set[UUID]] = defaultdict(set)
        self.names: dict[str, set[UUID]] = defaultdict(set)
        for pid, p in self.projects.items():
            for n in p.names:
                self.names[n].add(pid)
            for k in claims.get(pid, {}):
                self.by_title[k].add(pid)

    def matching(self, text: str) -> set[UUID]:
        value = " " + words(text) + " "
        return {pid for n, ids in self.names.items() if f" {n} " in value for pid in ids}


@dataclass(frozen=True)
class Link:
    record_id: str
    labels: list[str]
    invalid: list[str]
    projects: list[UUID]
    status: Literal["CANDIDATE", "CONFLICT", "CONFIRMED"]
    reasons: list[str]
    checks: dict[str, list[str]]
    publishable: bool = field(default=False, init=False)


def _holder_link(p: ResearchProject, who: str, current: str, when: date) -> bool:
    if not who or not current:
        return False
    if _party(who) == _party(current):
        return True
    # Require bracketing observations of this exact parent/subsidiary pair.
    support = [
        h
        for h in p.history
        if h.kind == "SUBSIDIARY"
        and h.related
        and _party(h.related) == _party(who)
        and _party(h.organization) == _party(current)
    ]
    return any(h.start <= when for h in support) and any(h.end >= when for h in support)


def _spatial(r: Record, lease: Lease) -> str:
    if r.crs != "GDA2020 (EPSG:7844)" or not r.spatial:
        return "UNVERIFIED_GEOMETRY"
    try:
        geom = shape(json.loads(r.spatial))
        if geom.geom_type not in ("Polygon", "MultiPolygon") or geom.is_empty or not geom.is_valid:
            return "UNVERIFIED_GEOMETRY"
        left, bottom, right, top = geom.bounds
        if (
            not (128 <= left < right <= 142 and -40 <= bottom < top <= -24)
            or right - left >= 10
            or top - bottom >= 10
        ):
            return "NONSPECIFIC_EXTENT"
        return "INTERSECTS" if geom.relate_pattern(lease.geometry, "2********") else "DISJOINT"
    except (ShapelyError, TypeError, IndexError, ValueError, KeyError, AttributeError):
        return "UNVERIFIED_GEOMETRY"


def resolve(index: ClaimIndex, r: Record, term: str) -> Link:
    pairs = [(k, normalize(k)) for k in r.tenements]
    labels = [norm for _, norm in pairs if norm]
    invalid = [raw for raw, norm in pairs if not norm]
    direct = index.matching(r.title)
    titles = {pid for k in labels for pid in index.by_title.get(k, ())}
    hits = direct | titles
    reasons = []
    checks: dict[str, list[str]] = {}
    if not direct:
        reasons.append("NO_PROJECT_IN_TITLE")
    if not titles:
        reasons.append("NO_SHARED_TENEMENT")
    if not hits:
        hits = index.matching(term)
        reasons.append("KEYWORD_ONLY")
    if len(titles | direct) > 1:
        reasons.append("AMBIGUOUS_PROJECT")
    if invalid:
        reasons.append("MALFORMED_TENEMENT")
    if r.source != "SARIG_CKAN":
        reasons.append("UNVERIFIED_SOURCE")
    try:
        when = datetime.strptime(r.publication_date or "", "%d/%m/%Y").date()
    except ValueError:
        when = None
        reasons.append("DATE_UNVERIFIED")
    for pid in sorted(titles):
        p = index.projects[pid]
        for k in sorted(set(labels) & index.claims[pid].keys()):
            evid = checks.setdefault(k, [])
            if index.claims[pid][k] not in {"REPORT_SCHEDULE", "SARIG_OPERATION"}:
                evid.append("PROXY_ONLY")
            lease = index.leases.get(k)
            if lease is None:
                evid.append("NO_LEASE")
            else:
                evid.append(_spatial(r, lease))
                if when:
                    evid.append(
                        "WITHIN_TERM" if lease.start <= when <= lease.end else "OUT_OF_TERM"
                    )
                    evid.append(
                        "PARTY_SUPPORTED"
                        if _holder_link(p, r.holder, lease.holder, when)
                        else "PARTY_UNVERIFIED"
                    )
            reasons.extend(
                c for c in evid if c not in {"INTERSECTS", "WITHIN_TERM", "PARTY_SUPPORTED"}
            )
    status: Literal["CANDIDATE", "CONFLICT", "CONFIRMED"] = "CANDIDATE"
    if set(reasons) & {"AMBIGUOUS_PROJECT", "OUT_OF_TERM", "DISJOINT"}:
        status = "CONFLICT"
    elif not reasons and checks and len(direct & titles) == 1:
        status = "CONFIRMED"
    return Link(r.id, labels, invalid, sorted(hits), status, sorted(set(reasons)), checks)
