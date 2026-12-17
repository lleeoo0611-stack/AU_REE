"""INV-05/06. Replay immutable publications, including explicit withdrawal events."""

import json
from collections.abc import Collection, Sequence
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field

from schemas import EstimateSet, MineralResource
from schemas._base import StrictModel, Text
from schemas.scalars import Positive

from .review_queue import Review, ReviewQueue


class Version(StrictModel):
    estimate: EstimateSet
    table_type: Literal["MINERAL_RESOURCE", "ORE_RESERVE"]
    # Trusted, indivisible spatial/domain identifiers within a deposit.
    coverage: list[Text] = Field(min_length=1)
    rows: list[MineralResource]
    # Only supply independently documented display increments in normalized Mt.
    tonnage_increments_mt: dict[UUID, Positive] = Field(default_factory=dict)


class Selection(StrictModel):
    estimates: list[EstimateSet]
    rows: list[MineralResource]
    # Publication IDs are preserved even when a later document repeats the same estimate.
    reprints: dict[UUID, UUID] = Field(default_factory=dict)


def _facts(v: Version) -> list[dict[str, object]] | None:
    """Compare the complete reporting basis, including optional assays and precision."""
    if (
        not v.rows
        or v.estimate.validation_status != "APPROVED"
        or v.estimate.estimate_status != "ACTIVE"
        or len(v.coverage) != len(set(v.coverage))
        or len({r.resource_id for r in v.rows}) != len(v.rows)
        or any(
            r.estimate_set_id != v.estimate.estimate_set_id or r.validation_status != "APPROVED"
            for r in v.rows
        )
    ):
        return None
    return [
        dict(
            r.model_dump(exclude={"resource_id", "estimate_set_id", "evidence_ids"}),
            increment=v.tonnage_increments_mt.get(r.resource_id),
        )
        for r in sorted(v.rows, key=lambda r: (r.row_type, r.category))
    ]


def _reprints(visible: dict[UUID, Version]) -> dict[UUID, UUID]:
    """A reprint requires identical approved facts in a different, strictly later source.

    A revision is never inferred from its publication date. Old facts may reappear
    after withdrawal. Link them to the original even if it is no longer current.
    """
    originals: dict[tuple[object, ...], list[Version]] = {}
    copies: dict[UUID, UUID] = {}
    for v in sorted(
        visible.values(), key=lambda v: (v.estimate.published_at, v.estimate.estimate_set_id)
    ):
        e = v.estimate
        key = (
            e.deposit_id,
            e.resource_domain_id,
            tuple(sorted(v.coverage)),
            e.effective_date,
            e.scenario_id,
            e.cutoff_basis,
            e.cutoff_unit,
            e.cutoff_value,
        )
        group = originals.setdefault(key, [])
        facts = _facts(v)
        if not group or facts is None or e.supersedes_id is not None:
            group.append(v)
            continue
        matches = [
            p
            for p in group
            if p.estimate.published_at < e.published_at
            and p.estimate.document_id != e.document_id
            and _facts(p) == facts
        ]
        if len(matches) != 1:
            group.append(v)
            continue
        parent = matches[0]
        if {i for r in parent.rows for i in r.evidence_ids}.intersection(
            i for r in v.rows for i in r.evidence_ids
        ) or {r.resource_id for r in parent.rows}.intersection(r.resource_id for r in v.rows):
            raise ValueError("ESTIMATE_CONFLICT: recycled reprint identity")
        copies[e.estimate_set_id] = parent.estimate.estimate_set_id
    return copies


def select_as_of(versions: Sequence[Version], as_of: datetime) -> Selection:
    """An unresolved overlap is never resolved by picking the largest/latest row.

    Split partial revisions into independently versioned domains upstream. A changed
    coverage cannot be subtracted from one aggregate without its original partitions.
    """
    if as_of.utcoffset() is None:
        raise ValueError("timezone required")
    visible: dict[UUID, Version] = {}
    for version in versions:
        e = version.estimate
        if (
            version.table_type != "MINERAL_RESOURCE"
            or e.published_at > as_of
            or e.effective_date > as_of.date()
            or e.is_primary_scenario is False
        ):
            continue
        cutoff = (e.cutoff_value, e.cutoff_unit, e.cutoff_basis)
        if any(x is not None for x in cutoff) and not all(
            x is not None and str(x).strip() for x in cutoff
        ):
            raise ValueError("CUTOFF_MAPPING_ERROR")
        if e.is_primary_scenario is None:
            raise ValueError("CUTOFF_MAPPING_ERROR")
        if visible.setdefault(e.estimate_set_id, version) != version:
            raise ValueError("ESTIMATE_CONFLICT: divergent snapshots")
    copies = _reprints(visible)
    replaced: set[UUID] = set()
    for version in visible.values():
        e = version.estimate
        prior = e.supersedes_id
        if prior is None:
            continue
        parent = visible.get(prior)
        if (
            not parent
            or prior in copies
            or prior in replaced
            or parent.estimate.published_at >= e.published_at
            or parent.estimate.effective_date > e.effective_date
            or (
                parent.estimate.effective_date == e.effective_date
                and e.estimate_status != "WITHDRAWN"
                and (
                    parent.estimate.cutoff_value,
                    parent.estimate.cutoff_unit,
                    parent.estimate.cutoff_basis,
                )
                != (e.cutoff_value, e.cutoff_unit, e.cutoff_basis)
            )
            or parent.estimate.deposit_id != e.deposit_id
            or parent.estimate.resource_domain_id != e.resource_domain_id
            or set(parent.coverage) != set(version.coverage)
        ):
            raise ValueError("ESTIMATE_CONFLICT: revision lineage")
        replaced.add(prior)

    chosen = Selection(estimates=[], rows=[], reprints=copies)
    occupied: set[tuple[UUID, str]] = set()
    scopes: set[tuple[UUID, str]] = set()
    seen: dict[UUID, MineralResource] = {}
    for key, v in sorted(visible.items()):
        e = v.estimate
        if key in replaced or key in copies or e.estimate_status == "WITHDRAWN":
            continue
        scope = (e.deposit_id, e.resource_domain_id)
        units = {(e.deposit_id, part) for part in v.coverage}
        if (
            e.estimate_status != "ACTIVE"
            or scope in scopes
            or units & occupied
            or len(units) != len(v.coverage)
        ):
            raise ValueError("ESTIMATE_CONFLICT: ambiguous coverage or version")
        scopes.add(scope)
        occupied.update(units)
        if e.validation_status != "APPROVED":
            continue
        classes: set[str] = set()
        detail: list[MineralResource] = []
        totals: list[MineralResource] = []
        for row in v.rows:
            if row.estimate_set_id != key:
                raise ValueError("ESTIMATE_CONFLICT: wrong parent")
            if row.resource_id in seen:
                if seen[row.resource_id] != row:
                    raise ValueError("ESTIMATE_CONFLICT: resource_id")
                continue
            seen[row.resource_id] = row
            if row.validation_status == "APPROVED" and row.is_total:
                totals.append(row)
            if (
                row.validation_status != "APPROVED"
                or row.is_total
                or row.row_type in ("SUBTOTAL", "TOTAL")
            ):
                continue
            parts = set(row.category.split("_"))
            if classes & parts:
                raise ValueError("RESOURCE_PARTITION_CONFLICT")
            classes.update(parts)
            detail.append(row)
        if len(totals) > 1:
            raise ValueError("RESOURCE_PARTITION_CONFLICT: duplicate totals")
        if totals and classes == {"MEASURED", "INDICATED", "INFERRED"}:
            discrepancy = abs(
                sum((row.tonnage_mt for row in detail), Decimal(0)) - totals[0].tonnage_mt
            )
            tolerance = (
                sum(
                    (
                        v.tonnage_increments_mt.get(row.resource_id, Decimal(0))
                        for row in [*detail, *totals]
                    ),
                    Decimal(0),
                )
                / 2
            )
            if discrepancy > tolerance:
                raise ValueError("RESOURCE_PARTITION_CONFLICT: reported total")
        chosen.rows.extend(detail)
        if classes:
            chosen.estimates.append(e)
    return chosen


def explain_selection(
    versions: Sequence[Version], as_of: datetime, historical_only: Collection[UUID]
) -> list[dict[str, object]]:
    """Trace visible publications at the same cut-off and grain as the graph query."""
    chosen = select_as_of(versions, as_of)
    included: dict[UUID, list[UUID]] = {}
    for row in chosen.rows:
        if row.estimate_set_id not in historical_only:
            included.setdefault(row.estimate_set_id, []).append(row.resource_id)
    visible = [
        v
        for v in versions
        if v.estimate.published_at <= as_of
        and v.estimate.effective_date <= as_of.date()
        and v.table_type == "MINERAL_RESOURCE"
    ]
    replaced = {v.estimate.supersedes_id for v in visible if v.estimate.is_primary_scenario}
    audit = []
    for v in sorted(visible, key=lambda v: (v.estimate.published_at, v.estimate.estimate_set_id)):
        e = v.estimate
        key = e.estimate_set_id
        if not e.is_primary_scenario:
            status = "ALTERNATIVE"
        elif key in chosen.reprints:
            status = "REPRINT"
        elif e.estimate_status == "WITHDRAWN":
            status = "WITHDRAWN"
        elif key in replaced:
            status = "SUPERSEDED"
        elif key in historical_only:
            status = "HISTORICAL_ONLY"
        elif key in included:
            status = "SELECTED"
        else:
            status = "NO_APPROVED_DETAIL"
        audit.append(
            dict(
                **e.model_dump(),
                coverage=v.coverage,
                historical_only=key in historical_only,
                reprint_of=chosen.reprints.get(key),
                disposition=status,
                included_rows=included.get(key, []),
            )
        )
    return audit


def select_or_review(
    versions: Sequence[Version], as_of: datetime, queue: ReviewQueue
) -> Selection | None:
    """Quarantine the whole conflicting cohort without returning a partial total."""
    if as_of.utcoffset() is None:
        raise ValueError("timezone required")
    try:
        return select_as_of(versions, as_of)
    except ValueError as exc:
        code = str(exc).split(":")[0]
        snapshots = sorted(
            v.model_dump_json()
            for v in versions
            if v.table_type == "MINERAL_RESOURCE"
            and v.estimate.published_at <= as_of
            and v.estimate.effective_date <= as_of.date()
            and v.estimate.is_primary_scenario is not False
        )
        digest = sha256(json.dumps([as_of.isoformat(), snapshots]).encode()).hexdigest()
        for snapshot in snapshots:
            e = Version.model_validate_json(snapshot).estimate
            queue.append(
                Review(
                    review_id=uuid5(e.estimate_set_id, digest),
                    document_id=e.document_id,
                    source_hash=digest,
                    page_number=None,
                    field_name="estimate_set_id",
                    original_value=str(e.estimate_set_id),
                    error_code=code,
                    review_reason=f"Selection conflict at {as_of.isoformat()}",
                ),
                expected=0,
            )
        return None
