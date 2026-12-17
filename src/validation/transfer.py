"""Cross-project evaluation of table readings, including abstentions and extra rows."""

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from statistics import mean
from typing import Any
from unicodedata import normalize
from uuid import UUID

from pydantic import Field

from schemas._base import StrictModel, Text

from .field_scores import score


class Identity(StrictModel):
    project_id: UUID
    issuer: str = Field(pattern=r"^[A-Z0-9]{2,10}$")
    project: Text
    aliases: list[Text] = Field(default_factory=list)
    document_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


def _names(case: Identity) -> set[str]:
    return {
        re.sub(r"[\W_]+", "", normalize("NFKC", label).casefold()).removesuffix("project")
        for label in (case.project, *case.aliases)
    }


def guard(cases: Sequence[Identity], history: Sequence[Identity]) -> None:
    """Isolate the project, issuer and publication family, including known aliases."""
    if not cases:
        raise ValueError("Empty test set")
    ids = {c.project_id for c in history}
    names = {n for c in history for n in _names(c)}
    issuers = {c.issuer for c in history}
    hashes = {c.document_sha256 for c in history}
    for case in cases:
        aliases = _names(case)
        if (
            case.project_id in ids
            or "" in aliases
            or aliases & names
            or case.issuer in issuers
            or case.document_sha256 in hashes
        ):
            raise ValueError("Overlapping project, name, issuer or document")
        ids.add(case.project_id)
        names.update(aliases)
        issuers.add(case.issuer)
        hashes.add(case.document_sha256)


def signature(raw: str, raw_unit: str, normalized: str, unit: str) -> str:
    """Include original precision and canonical unit without distributing a source cell."""
    value = Decimal(normalized)
    if not value.is_finite() or value < 0 or not raw or not raw_unit or not unit:
        raise ValueError("Invalid numeric reading")
    number = format(value, "f")
    if "." in number:
        number = number.rstrip("0").rstrip(".")
    return sha256(
        json.dumps([raw, raw_unit, number, unit], separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(frozen=True)
class Reading:
    document_sha256: str
    page: int
    line: int
    category: str
    tonnage: str
    treo: str

    @property
    def key(self) -> tuple[str, int, int, str]:
        return self.document_sha256, self.page, self.line, self.category


def bind_reading(salt: bytes, row: Reading) -> Reading:
    """Bind fingerprints to the original PDF bytes and position, keeping raw values local."""

    def cell(field: str) -> str:
        payload = json.dumps([*row.key, field, getattr(row, field)], separators=(",", ":"))
        return sha256(salt + payload.encode()).hexdigest()

    return Reading(*row.key, cell("tonnage"), cell("treo"))


def assess(
    cases: Sequence[Identity], truth: list[Reading], proposals: list[Reading]
) -> dict[str, Any]:
    """One occurrence per match. For a wrong value count both the extra and the miss."""
    guard(cases, [])
    known = {c.document_sha256 for c in cases}
    if len({r.key for r in truth}) != len(truth):
        raise ValueError("Repeated reference position")
    for row in truth + proposals:
        if (
            row.document_sha256 not in known
            or type(row.page) is not int
            or type(row.line) is not int
            or min(row.page, row.line) < 1
            or row.category
            not in {"MEASURED", "INDICATED", "INFERRED", "MEASURED_INDICATED", "SUBTOTAL", "TOTAL"}
            or not all(re.fullmatch("[0-9a-f]{64}", d) for d in (row.tonnage, row.treo))
        ):
            raise ValueError("Invalid evaluation identity or signature")

    def compare(
        selected: set[str], fields: tuple[str, ...] = ("tonnage", "treo")
    ) -> dict[str, int | float | None]:
        return score(
            *[
                [
                    (r.key, field, getattr(r, field))
                    for r in rows
                    if r.document_sha256 in selected
                    for field in fields
                ]
                for rows in (truth, proposals)
            ]
        )

    per_project = {c.issuer: compare({c.document_sha256}) for c in cases}
    eligible = {r.document_sha256 for r in truth}
    f1 = [float(per_project[c.issuer]["f1"] or 0) for c in cases if c.document_sha256 in eligible]
    reference = {(r.document_sha256, r.page) for r in truth}
    discovered = {(r.document_sha256, r.page) for r in proposals}
    return dict(
        overall=compare(known),
        per_project=per_project,
        fields={field: compare(known, (field,)) for field in ("tonnage", "treo")},
        rows_exact=(Counter(truth) & Counter(proposals)).total(),
        reference_rows=len(truth),
        predictions=len(proposals),
        pages_hit=len(reference & discovered),
        pages_reference=len(reference),
        eligible_projects=len(eligible),
        macro_f1=mean(f1) if f1 else None,
        leave_one_out_f1={c.issuer: compare(known - {c.document_sha256})["f1"] for c in cases},
    )
