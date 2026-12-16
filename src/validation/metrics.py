"""INV-05/07/08 for preselected disjoint resource domains, before project-level joins."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from schemas.resource import EstimateSet, MineralResource


@dataclass(frozen=True)
class ResourceMetrics:
    tonnage_mt: Decimal
    contained_mreo_kt: Decimal | None
    mreo_ratio: Decimal | None
    mreo_coverage: Decimal
    mi_ratio: Decimal | None


def resource_metrics(
    rows: Sequence[MineralResource],
    *,
    selected_sets: Sequence[EstimateSet] | None = None,
    complete_partition: bool = False,
) -> ResourceMetrics:
    """Cross-domain input requires an explicitly selected, disjoint, as-of cohort.

    This does not select the historical version. Only set complete_partition
    when completeness of every domain is independently established.
    """
    ids = {r.estimate_set_id for r in rows}
    if not ids or (selected_sets is None and len(ids) != 1):
        raise ValueError("ESTIMATE_CONFLICT")
    if selected_sets is not None:
        scopes = {(s.deposit_id, s.resource_domain_id) for s in selected_sets}
        if (
            ids != {s.estimate_set_id for s in selected_sets}
            or len(ids) != len(selected_sets)
            or len(scopes) != len(ids)
            or any(
                s.validation_status != "APPROVED"
                or s.is_primary_scenario is not True
                or s.estimate_status != "ACTIVE"
                for s in selected_sets
            )
        ):
            raise ValueError("ESTIMATE_CONFLICT: ambiguous or unapproved domain")
    if len({r.resource_id for r in rows}) != len(rows):
        raise ValueError("duplicate resource_id")
    if len({r.oxide_basis for r in rows}) != 1:
        raise ValueError("NOT_COMPARABLE: oxide basis")
    classes = {key: set[str]() for key in ids}
    baskets: set[frozenset[str]] = set()
    tonnes = treo = mreo = covered = mi = Decimal(0)
    for row in rows:
        if row.validation_status != "APPROVED" or row.row_type in {"SUBTOTAL", "TOTAL"}:
            raise ValueError("requires approved, disjoint detail or combined rows")
        parts = set(row.category.split("_"))
        if parts & classes[row.estimate_set_id]:
            raise ValueError("RESOURCE_PARTITION_CONFLICT")
        classes[row.estimate_set_id].update(parts)
        tonnes += row.tonnage_mt
        treo += row.tonnage_mt * row.treo_ppm
        if row.category != "INFERRED":
            mi += row.tonnage_mt
        if row.mreo_ppm is not None and row.mreo_definition:
            baskets.add(frozenset(row.mreo_definition))
            covered += row.tonnage_mt
            mreo += row.tonnage_mt * row.mreo_ppm
    if len(baskets) > 1:
        raise ValueError("NOT_COMPARABLE: different oxide baskets")
    complete = complete_partition or all(
        group == {"MEASURED", "INDICATED", "INFERRED"} for group in classes.values()
    )
    return ResourceMetrics(
        tonnes,
        mreo / 1000 if covered == tonnes else None,
        mreo / treo if covered == tonnes and treo else None,
        covered / tonnes,
        mi / tonnes if complete else None,
    )
