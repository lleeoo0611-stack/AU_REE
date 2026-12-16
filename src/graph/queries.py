"""WA screen. Select the disjoint resource grain before joining to project attributes."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from validation.metrics import resource_metrics
from validation.selection import Version, select_as_of


@dataclass(frozen=True)
class ProjectHit:
    project_id: UUID
    snapshot_id: UUID
    tonnage_mt: Decimal
    mreo_ratio: Decimal
    dist_port_km: Decimal
    u_ppm: Decimal
    th_ppm: Decimal
    resource_ids: tuple[UUID, ...]


def screen(
    pid: UUID,
    sid: UUID,
    versions: list[Version],
    at: datetime,
    port: Decimal | None,
    u_limit: Decimal,
    th_limit: Decimal,
    historical_only: Collection[UUID] = (),
) -> ProjectHit | None:
    if port is None or port > 200:
        return None
    cohort = select_as_of(versions, at)
    # Preserve ancestors for lineage checks, then discard research-only winners.
    cohort.rows = [r for r in cohort.rows if r.estimate_set_id not in historical_only]
    cohort.estimates = [e for e in cohort.estimates if e.estimate_set_id not in historical_only]
    if not cohort.rows:
        return None
    stats = resource_metrics(cohort.rows, selected_sets=cohort.estimates)
    if stats.mreo_ratio is None or stats.mreo_ratio <= Decimal("0.25"):
        return None
    u = th = Decimal(0)
    for r in cohort.rows:
        if r.u_ppm is None or r.th_ppm is None:
            return None
        u += r.tonnage_mt * r.u_ppm
        th += r.tonnage_mt * r.th_ppm
    if u >= u_limit * stats.tonnage_mt or th >= th_limit * stats.tonnage_mt:
        return None
    return ProjectHit(
        pid,
        sid,
        stats.tonnage_mt,
        stats.mreo_ratio,
        port,
        u / stats.tonnage_mt,
        th / stats.tonnage_mt,
        tuple(r.resource_id for r in cohort.rows),
    )
