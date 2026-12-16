"""Full snapshot input. Candidate records never update the live database in place."""

import json
from datetime import date
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import AwareDatetime, Field
from pypdf import PdfReader

from domain.headers import header_field
from ingestion.local_importer import read_pdf
from ingestion.registry import Receipt, Registry, content_id
from schemas import (
    Company,
    Config,
    Deposit,
    Evidence,
    Infrastructure,
    MineralResource,
    Project,
    Tenement,
    load_config,
)
from schemas._base import StrictModel, Text
from schemas.scalars import EvidenceIDs, Nonnegative
from schemas.spatial import Area
from validation.selection import Version, select_as_of
from validation.units import UnitNormalizer


@lru_cache(maxsize=1)
def config() -> Config:
    return load_config()


class Period(StrictModel):
    valid_from: date | None = None
    valid_to: date | None = None

    def active(self, at: date) -> bool:
        return (not self.valid_from or self.valid_from <= at) and (
            not self.valid_to or self.valid_to >= at
        )


class Owns(Period):
    company_id: UUID
    project_id: UUID
    ownership_pct: Nonnegative | None = Field(default=None, le=100)


class Hosts(StrictModel):
    project_id: UUID
    deposit_id: UUID
    evidence_ids: EvidenceIDs


class Covers(Period):
    project_id: UUID
    tenement_id: UUID
    match_method: Text
    confidence_score: Nonnegative | None = Field(default=None, le=1)
    match_status: Literal["VERIFIED", "AUTO_MATCHED"]


class Overlay(StrictModel):
    source_version: Text
    areas: list[Area]


FacilityKind = Literal["PORT", "RAILWAY", "TRANSMISSION_GRID", "WATER_SOURCE"]


class Coverage(StrictModel):
    project_id: UUID
    kind: FacilityKind
    reviewer: Text
    basis: Text
    input_hash: str = Field(pattern="^[0-9a-f]{64}$")


class Snapshot(StrictModel):
    coverage: list[Coverage] = []
    historical_only: list[UUID] = []
    as_of: AwareDatetime
    sources: dict[str, Text] = {}
    events: list[Receipt] = []
    companies: list[Company] = []
    projects: list[Project] = []
    deposits: list[Deposit] = []
    tenements: list[Tenement] = []
    infrastructure: list[Infrastructure] = []
    versions: list[Version] = []
    evidence: list[Evidence] = []
    owns: list[Owns] = []
    hosts: list[Hosts] = []
    covers: list[Covers] = []
    missing: dict[UUID, dict[str, str]] = {}
    overlays: dict[
        Literal["protected", "native_title", "application", "determination", "agreement"], Overlay
    ] = {}

    @property
    def legacy_digest(self) -> str:
        data = self.model_dump(mode="json", exclude={"coverage", "historical_only"})
        return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @property
    def digest(self) -> str:
        return sha256(
            json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    @property
    def snapshot_id(self) -> UUID:
        return uuid5(NAMESPACE_URL, "ree:v3.1:" + self.digest)

    def preserves(self, old: "Snapshot") -> None:
        if not set(old.historical_only) <= set(self.historical_only):
            raise ValueError("HISTORY_CONFLICT: research restriction")
        if self.as_of < old.as_of:
            raise ValueError("CUTOFF_REGRESSION")
        for prev, current in (
            (old.events, self.events),
            (old.versions, self.versions),
            (old.evidence, self.evidence),
        ):
            if not {x.model_dump_json() for x in prev}.issubset(
                {x.model_dump_json() for x in current}
            ):
                raise ValueError("HISTORY_CONFLICT")


NUMERIC = {k for k in MineralResource.model_fields if k.endswith(("_ppm", "_mt", "_kt"))}


def located(e: Evidence) -> bool:
    box = e.bounding_box
    return bool(
        (box and 0 <= box[0] < box[2] and 0 <= box[1] < box[3])
        or all(s and s.strip() for s in (e.table_id, e.row_label, e.column_header))
    )


def verify_row(
    row: MineralResource, document_id: UUID, proofs: dict[UUID, Evidence], units: UnitNormalizer
) -> None:
    required = {k for k in NUMERIC if getattr(row, k) is not None}
    found = set()
    labels: dict[str, str] = {}
    for key in row.evidence_ids:
        e = proofs.get(key)
        if not e or e.document_id != document_id or not located(e):
            raise ValueError("INSUFFICIENT_EVIDENCE: document or location")
        k = e.field_name
        if k not in NUMERIC:
            continue
        if k not in required or not e.raw_unit or e.extraction_method == "DERIVED":
            raise ValueError("INSUFFICIENT_EVIDENCE: unreported value")
        if e.table_id and e.row_label:
            label = " ".join(e.row_label.casefold().split())
            if labels.setdefault(e.table_id, label) != label:
                raise ValueError("INSUFFICIENT_EVIDENCE: conflicting source rows")
        if e.column_header:
            header = e.column_header.strip()
            name = {"TREO t": "contained_treo_kt", "M Tonnes": "tonnage_mt"}.get(
                header, header_field(header, row.oxide_basis)
            )
            if name != k:
                raise ValueError("INSUFFICIENT_EVIDENCE: column mismatch")
        kind = (
            "ore_mass"
            if k == "tonnage_mt"
            else "contained_mass"
            if k.endswith("_kt")
            else "mass_grade"
        )
        m = units.convert(kind, e.raw_value, e.raw_unit, source_basis=k, target_basis=k)
        if (
            m.normalized_value != getattr(row, k)
            or e.normalized_value not in (None, m.normalized_value)
            or e.normalized_unit not in (None, m.normalized_unit)
        ):
            raise ValueError("INSUFFICIENT_EVIDENCE: numeric mismatch")
        found.add(k)
    if required != found:
        raise ValueError("INSUFFICIENT_EVIDENCE: missing field")


def validate(s: Snapshot, root: Path | None = None) -> None:
    """Verify registered PDF bytes on publish. Recheck portable content on every read."""
    units = UnitNormalizer(config().domain)
    pages = {}
    events = set()
    registry = Registry(root) if root and s.events else None
    for event in s.events:
        doc, pub = event.document, event.publication
        pub.rights.require_local()
        if (
            doc.document_id != content_id(doc.sha256)
            or doc.published_at != pub.published_at
            or doc.published_at > s.as_of
        ):
            raise ValueError("SOURCE_CONFLICT")
        if registry:
            if registry.get(event.occurrence_id) != event:
                raise ValueError("SOURCE_CONFLICT: registry")
            data = read_pdf(registry.raw, doc.sha256 + ".pdf", pub.rights)
            if sha256(data).hexdigest() != doc.sha256:
                raise ValueError("SOURCE_CONFLICT: digest")
            pages[doc.document_id] = len(PdfReader(BytesIO(data)).pages)
        events.add((doc.document_id, doc.published_at))
    proofs = {e.evidence_id: e for e in s.evidence}
    for e in s.evidence:
        if not located(e) or (registry and e.page_number > pages.get(e.document_id, 0)):
            raise ValueError("INSUFFICIENT_EVIDENCE: location")
    for link in [*s.owns, *s.covers]:
        if link.valid_from and link.valid_to and link.valid_from > link.valid_to:
            raise ValueError("INVALID_PERIOD")
    states = {p.project_id: p.state for p in s.projects}
    jurisdictions = {t.tenement_id: t.jurisdiction for t in s.tenements}
    for link_t in s.covers:
        if states.get(link_t.project_id) != jurisdictions.get(link_t.tenement_id):
            raise ValueError("MATCH_CONFLICT")
    if set(s.historical_only) - {v.estimate.estimate_set_id for v in s.versions}:
        raise ValueError("Unknown historical restriction")
    ids = set()
    used: set[UUID] = set()
    for v in s.versions:
        est = v.estimate
        if (
            v.table_type != "MINERAL_RESOURCE"
            or est.validation_status != "APPROVED"
            or est.is_primary_scenario is None
        ):
            raise ValueError("UNAPPROVED_ESTIMATE")
        if (est.document_id, est.published_at) not in events or est.effective_date > s.as_of.date():
            raise ValueError("SOURCE_CONFLICT: date")
        if (not v.rows) != (est.estimate_status == "WITHDRAWN") or est.deposit_id not in {
            h.deposit_id for h in s.hosts
        }:
            raise ValueError("ESTIMATE_CONFLICT: missing scope")
        for r in v.rows:
            if r.validation_status != "APPROVED" or r.estimate_set_id != est.estimate_set_id:
                raise ValueError("UNAPPROVED_RESOURCE")
            verify_row(r, est.document_id, proofs, units)
            if used.intersection(r.evidence_ids):
                raise ValueError("INSUFFICIENT_EVIDENCE: shared row")
            used.update(r.evidence_ids)
            missing = s.missing.get(r.resource_id, {})
            if any(
                k not in NUMERIC
                or getattr(r, k) is not None
                or reason not in config().ontology.enums["missing_reason"]
                for k, reason in missing.items()
            ):
                raise ValueError("MISSING_VALUE_CONFLICT")
            if r.contained_treo_kt is None and missing.get("contained_treo_kt") != "NOT_REPORTED":
                raise ValueError("MISSING_VALUE_CONFLICT: unconfirmed absence")
            if r.mreo_ppm is not None and not r.mreo_definition:
                raise ValueError("NOT_COMPARABLE: unknown basket")
            ids.add(r.resource_id)
    if s.missing.keys() - ids:
        raise ValueError("MISSING_VALUE_CONFLICT: orphan")
    for at in {s.as_of, *(v.estimate.published_at for v in s.versions)}:
        select_as_of(s.versions, at)
