"""Research roster. New jurisdictions never expand the formal WA/SA publishing contract."""

import json
import re
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal, Self
from unicodedata import normalize
from uuid import UUID

from pydantic import Field, model_validator

from schemas._base import StrictModel, Text

from .intake import read_json
from .pilot import Pilot, Source

CONFIG = Path(__file__).resolve().parents[2] / "config"
ROSTER = CONFIG / "national_roster.json"
RESERVE = CONFIG / "reserved_projects.json"
STATES = ("WA", "SA", "NT", "QLD", "NSW", "VIC", "TAS", "ACT")
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def words(value: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", normalize("NFKC", value).casefold()).split())


def identity(value: str) -> str:
    return words(value).removesuffix(" project").replace(" ", "")


class Authority(StrictModel):
    provider: Text
    catalogue: Source
    access: Literal["METADATA", "PORTAL", "NOT_VERIFIED"]
    note: Text


class Origin(StrictModel):
    url: Source
    sha256: Digest
    medium: Literal["PDF", "WEB", "MAP", "DATASET"]


class Citation(StrictModel):
    source: Text
    locator: Text


class History(StrictModel):
    """Time-bounded observations, not authority to publish an ownership link."""

    kind: Literal["ISSUER", "TITLE_HOLDER", "SUBSIDIARY", "OWNER", "RENAME", "ACQUISITION"]
    organization: Text
    related: Text | None = None
    start: date
    end: date
    evidence: Citation

    @model_validator(mode="after")
    def bounds(self) -> Self:
        if (
            self.start > self.end
            or self.kind in {"SUBSIDIARY", "RENAME", "ACQUISITION"}
            and not self.related
        ):
            raise ValueError("Incomplete corporate history")
        return self


class ResearchProject(StrictModel):
    project_id: UUID
    key: Text
    state: Text
    name: Text
    aliases: list[Text] = Field(default_factory=list)
    issuer: Text | None = None
    family: Text
    stage: Literal[
        "UNKNOWN", "EXPLORATION", "RESOURCE_DEFINITION", "STUDY", "DEVELOPMENT", "PRODUCTION"
    ] = "UNKNOWN"
    geology: Literal[
        "UNKNOWN",
        "CLAY_HOSTED",
        "IONIC_CLAY",
        "HARD_ROCK",
        "HEAVY_MINERAL_SANDS",
        "CARBONATITE",
        "OTHER",
    ] = "UNKNOWN"
    scope: Literal["PROJECT", "DEPOSIT", "EXPLORATION_TARGET"]
    evidence: list[Citation] = Field(min_length=1)
    history: list[History] = Field(default_factory=list)

    @property
    def names(self) -> set[str]:
        return {words(s) for s in (self.name, *self.aliases)}


class NationalRoster(StrictModel):
    as_of: date
    authorities: dict[str, list[Authority]]
    sources: dict[str, Origin]
    projects: list[ResearchProject] = Field(min_length=1)
    reserved: list[UUID]

    @property
    def index(self) -> dict[UUID, ResearchProject]:
        return {r.project_id: r for r in self.projects}

    @property
    def protected_sources(self) -> tuple[set[str], set[str]]:
        projects = self.index
        protected = [
            self.sources[c.source] for pid in self.reserved for c in projects[pid].evidence
        ]
        return {s.sha256 for s in protected}, {s.url for s in protected}

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if set(self.authorities) != set(STATES) or not all(self.authorities.values()):
            raise ValueError("Missing jurisdiction")
        if len(self.index) != len(self.projects) or len({p.key for p in self.projects}) != len(
            self.projects
        ):
            raise ValueError("Duplicate project or source identity")
        if (
            len(set(self.reserved)) != len(self.reserved)
            or not set(self.reserved) <= self.index.keys()
        ):
            raise ValueError("Invalid reserved ID")
        seen: dict[tuple[str, str], UUID] = {}
        groups: dict[tuple[str, str], bool] = {}
        for p in self.projects:
            if not re.fullmatch(r"[a-z]+/\S(?:.*\S)?", p.key):
                raise ValueError("Invalid project source key")
            if p.state not in self.authorities:
                raise ValueError("Unsupported jurisdiction")
            for name in p.names:
                label = identity(name)
                if not label or seen.setdefault((p.state, label), p.project_id) != p.project_id:
                    raise ValueError("Ambiguous project alias")
            if any(h.end > self.as_of for h in p.history):
                raise ValueError("History outside snapshot")
            if any(
                c.source not in self.sources
                for c in [*p.evidence, *(h.evidence for h in p.history)]
            ):
                raise ValueError("Unbound evidence")
            keys = [("family", identity(p.family)), *(("name", identity(n)) for n in p.names)]
            if p.issuer:
                keys.append(("issuer", identity(p.issuer)))
            for h in p.history:
                keys.extend(("party", identity(v)) for v in (h.organization, h.related) if v)
            reserved = p.project_id in self.reserved
            if any(not k[1] or groups.setdefault(k, reserved) != reserved for k in keys):
                raise ValueError("Reserved group overlaps development")
        return self


def reserve_snapshot(roster: NationalRoster) -> dict[str, object]:
    return dict(
        use="PROSPECTIVE_ONLY",
        groups=[
            dict(
                project_id=str(i),
                identity_sha256=sha256(
                    json.dumps(roster.index[i].model_dump(mode="json"), sort_keys=True).encode()
                ).hexdigest(),
            )
            for i in sorted(roster.reserved)
        ],
    )


def verify_reserve(roster: NationalRoster) -> None:
    if reserve_snapshot(roster) != read_json(RESERVE):
        raise ValueError("Reserved project identities changed")


def load_roster() -> NationalRoster:
    roster = NationalRoster.model_validate_json(json.dumps(read_json(ROSTER)))
    pilot = Pilot.model_validate_json(json.dumps(read_json(CONFIG / "pilot.json")))
    for old in pilot.candidates:
        p = roster.index.get(old.project_id)
        if (
            not p
            or (old.project_name, old.state, old.issuer) != (p.name, p.state, p.issuer)
            or p.project_id in roster.reserved
        ):
            raise ValueError("Pilot identity changed")
    verify_reserve(roster)
    return roster
