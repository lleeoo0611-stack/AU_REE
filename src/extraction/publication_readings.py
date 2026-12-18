"""Reconstruct a one-to-one bridge from research readings to live extraction jobs."""

import json
from dataclasses import asdict
from hashlib import sha256
from uuid import UUID

from domain.headers import native_basis
from schemas import Evidence
from validation.selection import Version
from validation.units import UnitNormalizer

from .disclosures import Disclosure, disclosures
from .extract_resource import Job
from .native_scope import NativeIndex
from .ocr_router import Word
from .table_parser import Page
from .table_regions import recover
from .table_semantics import Decision, interpret


def bind_readings(
    digest: str,
    native: NativeIndex,
    pages: tuple[Page, ...],
    words: dict[int, tuple[Word, ...]],
    jobs: list[Job],
    version: Version,
    proofs: dict[UUID, Evidence],
    units: UnitNormalizer,
) -> str:
    """Re-read the bound layout against original pypdf lines, never a caller's JSON.

    The independent native scope check has already selected the sole matching
    project, deposit, date and cut-off. A research decision cannot grant approval.
    """
    if len(jobs) != len(version.rows):
        raise ValueError("SEMANTIC_INVENTORY_CONFLICT")
    pairs = bound_evidence(digest, native, pages, words, jobs, units)
    selected = []
    used: set[tuple[int, int]] = set()
    for job, row, (d, grade) in zip(jobs, version.rows, pairs, strict=True):
        if (
            grade.mass_status != "PASS"
            or grade.reported_kt != row.contained_treo_kt
            or (
                grade.level != "A"
                and not (row.row_type == "TOTAL" and grade.reasons == ("OUTSIDE_DETAIL_SCOPE",))
            )
        ):
            raise ValueError("SEMANTIC_DISCLOSURE_CONFLICT")
        ctx = d.context
        tables = [t for p in pages if p.number == d.page for t in p.tables if t.ref == job.table_id]
        if (
            d.status != "READING"
            or d.reasons
            or ctx.table_ref != job.table_id
            or d.line is None
            or (d.page, d.line) in used
            or ctx.kind != "MINERAL_RESOURCE"
            or ctx.scenario not in {"BASE_CASE", "UNSPECIFIED"}
            or (ctx.category, ctx.row_type) != (row.category, row.row_type)
            or len(tables) != 1
            or not native_basis(native.pages[d.page], tables[0].headers, tables[0].captions).usable
        ):
            raise ValueError("SEMANTIC_SCOPE_CONFLICT")
        used.add((d.page, d.line))
        fields = {proofs[i].field_name: proofs[i] for i in row.evidence_ids}
        for name, value in (("tonnage_mt", d.ore), ("treo_ppm", d.treo)):
            e = fields.get(name)
            if (
                not value
                or not e
                or e.table_id != job.table_id
                or e.page_number != d.page
                or e.document_id != version.estimate.document_id
                or (e.raw_value, e.raw_unit, e.normalized_value, e.normalized_unit)
                != (value.raw_value, value.raw_unit, value.normalized_value, value.normalized_unit)
                or getattr(row, name) != value.normalized_value
            ):
                raise ValueError("SEMANTIC_VALUE_CONFLICT")
        selected.append(
            dict(resource=str(row.resource_id), reading=asdict(d), disclosure=asdict(grade))
        )
    payload = json.dumps(
        selected, default=str, sort_keys=True, allow_nan=False, separators=(",", ":")
    )
    return sha256(payload.encode()).hexdigest()


def bound_evidence(
    digest: str,
    native: NativeIndex,
    pages: tuple[Page, ...],
    words: dict[int, tuple[Word, ...]],
    jobs: list[Job],
    units: UnitNormalizer,
) -> list[tuple[Decision, Disclosure]]:
    """Repeatable local evidence. Invoked again from scratch on promotion."""
    texts = [native.pages[n] for n in range(1, len(pages) + 1)]
    recovery = recover(digest, texts, [], {p.number: p for p in pages}, words, {})
    decisions = interpret(recovery, texts, units, ocr=words, native=[])
    matches: dict[tuple[int, str, int], list[Decision]] = {}
    if len(decisions) != len(recovery.candidates):
        raise ValueError("SEMANTIC_INVENTORY_CONFLICT")
    for i, (c, d) in enumerate(zip(recovery.candidates, decisions, strict=True)):
        if d.candidate_index != i or d.page != c.page or d.line != c.line or d.publishable:
            raise ValueError("SEMANTIC_SOURCE_CONFLICT")
        for witness in c.evidence:
            if witness.engine == "DOCLING":
                matches.setdefault((witness.page, witness.ref, witness.row), []).append(d)
    grades = disclosures(recovery, decisions, units)
    result = []
    for job in jobs:
        hits = matches.get((job.page_number, job.table_id, job.row), [])
        if len(hits) != 1:
            raise ValueError("SEMANTIC_INVENTORY_CONFLICT")
        d = hits[0]
        result.append((d, grades[d.candidate_index]))
    return result
