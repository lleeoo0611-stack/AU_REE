"""W2 candidate register. Provisional screening context is not an approved Deposit."""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from schemas import Project
from schemas._base import StrictModel, Text

Split = Literal["development", "validation", "holdout"]
Source = Annotated[str, Field(pattern=r"^https://[^/\s]+/\S*$")]


class Candidate(Project):
    issuer: Text
    source_url: Source
    scope: Text
    rank_exclusion: Text
    split: Split


class Pilot(StrictModel):
    checked_on: date
    candidates: list[Candidate] = Field(min_length=15, max_length=20)

    @model_validator(mode="after")
    def validate_sampling(self) -> Self:
        if {p.state for p in self.candidates} != {"WA", "SA"}:
            raise ValueError("Both pilot jurisdictions required")
        if len({p.project_id for p in self.candidates}) != len(self.candidates):
            raise ValueError("Duplicate project")
        labels: set[tuple[str, str]] = set()
        issuers: dict[str, Split] = {}
        for p in self.candidates:
            key = p.issuer.strip().casefold()
            if issuers.setdefault(key, p.split) != p.split:
                raise ValueError("Issuer overlaps splits")
            for name in [p.project_name, *p.aliases]:
                identity = (p.state, name.strip().casefold())
                if identity in labels:
                    raise ValueError("Check potential project alias overlap")
                labels.add(identity)
        return self
