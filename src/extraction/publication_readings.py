"""Reconstruct a one-to-one bridge from research readings to live extraction jobs."""

import json
import re
from dataclasses import asdict
from hashlib import sha256
from uuid import UUID

from schemas import Evidence
from validation.selection import Version
from validation.units import UnitNormalizer

from .extract_resource import Job
from .native_scope import NativeIndex
from .ocr_router import Word
from .table_parser import Page
from .table_regions import recover
from .table_semantics import Decision, interpret

# A TREO percentage of the heavy-mineral fraction is not a whole-ore grade.
_FRACTION = re.compile(
    r"(?:%|percent(?:age)?s?)\s+of\s+(?:the\s+)?(?:total\s+)?(?:HM|heavy minerals?|concentrate)\b",
    re.I,
)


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
    texts = [native.pages[n] for n in range(1, len(pages) + 1)]
    recovery = recover(digest, texts, [], {p.number: p for p in pages}, words, {})
    decisions = interpret(recovery, texts, units, ocr=words, native=[])
    matches: dict[tuple[int, str, int], list[Decision]] = {}
    if len(decisions) != len(recovery.candidates) or len(jobs) != len(version.rows):
        raise ValueError("SEMANTIC_INVENTORY_CONFLICT")
    for i, (c, d) in enumerate(zip(recovery.candidates, decisions, strict=True)):
        if d.candidate_index != i or d.page != c.page or d.line != c.line or d.publishable:
            raise ValueError("SEMANTIC_SOURCE_CONFLICT")
        for witness in c.evidence:
            if witness.engine == "DOCLING":
                matches.setdefault((witness.page, witness.ref, witness.row), []).append(d)
    selected = []
    used: set[tuple[int, int]] = set()
    for job, row in zip(jobs, version.rows, strict=True):
        hits = matches.get((job.page_number, job.table_id, job.row), [])
        if len(hits) != 1:
            raise ValueError("SEMANTIC_INVENTORY_CONFLICT")
        d = hits[0]
        ctx = d.context
        if (
            d.status != "READING"
            or d.reasons
            or ctx.table_ref != job.table_id
            or d.line is None
            or (d.page, d.line) in used
            or ctx.kind != "MINERAL_RESOURCE"
            or ctx.scenario not in {"BASE_CASE", "UNSPECIFIED"}
            or (ctx.category, ctx.row_type) != (row.category, row.row_type)
            or _FRACTION.search(native.pages[d.page])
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
        selected.append(dict(resource=str(row.resource_id), reading=asdict(d)))
    payload = json.dumps(
        selected, default=str, sort_keys=True, allow_nan=False, separators=(",", ":")
    )
    return sha256(payload.encode()).hexdigest()
