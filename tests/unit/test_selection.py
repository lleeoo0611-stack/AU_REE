import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import pytest

from schemas import EstimateSet, MineralResource
from validation.metrics import resource_metrics
from validation.selection import Version, select_as_of

DATA = json.loads(Path("tests/fixtures/domain/examples.json").read_text())
BEFORE = datetime.fromisoformat("2025-06-01T14:59:59+08:00")
AFTER = datetime.fromisoformat("2025-06-01T15:00:00+08:00")


def version(mt="100", *, prior=None, coverage=("north",), kind="MINERAL_RESOURCE", **updates):
    fields = {
        **DATA["EstimateSet"],
        "estimate_set_id": str(uuid4()),
        "validation_status": "APPROVED",
        "is_primary_scenario": True,
        **updates,
    }
    if prior:
        fields.update(
            supersedes_id=str(prior.estimate.estimate_set_id), published_at="2025-06-01T07:00:00Z"
        )
    estimate = EstimateSet.model_validate_json(json.dumps(fields))
    row = MineralResource.model_validate_json(
        json.dumps(
            {
                **DATA["MineralResource"],
                "resource_id": str(uuid4()),
                "tonnage_mt": mt,
                "estimate_set_id": fields["estimate_set_id"],
                "validation_status": "APPROVED",
            }
        )
    )
    return Version(estimate=estimate, coverage=list(coverage), table_type=kind, rows=[row])


def test_t12_t13_t14_cutoff_grain_and_time_zone():
    old = version("80")
    new = version(prior=old)
    new.rows.append(new.rows[0])
    new.rows.append(
        new.rows[0].model_copy(
            update=dict(resource_id=uuid4(), category="TOTAL", row_type="TOTAL", is_total=True)
        )
    )
    batch = [new, version("60", is_primary_scenario=False), old, version("40", kind="ORE_RESERVE")]
    for when, total in [(BEFORE, 80), (AFTER, 100)]:
        selected = select_as_of(batch, when)
        assert resource_metrics(selected.rows, selected_sets=selected.estimates).tonnage_mt == total
    with pytest.raises(ValueError, match="timezone"):
        select_as_of(batch, AFTER.replace(tzinfo=None))


def test_as_of_withdrawal_and_partial_change_leave_independent_domain_alone():
    a = version()
    b = version("33", coverage=("south",), resource_domain_id="B")
    withdrawal = version(prior=a, estimate_status="WITHDRAWN")
    assert len(select_as_of([a, b, withdrawal], BEFORE).rows) == 2
    assert select_as_of([a, b, withdrawal], AFTER).rows == b.rows
    assert not select_as_of([version(effective_date="2026-01-01")], AFTER).rows
    assert not select_as_of([version(validation_status="PENDING")], AFTER).rows


@pytest.mark.parametrize(
    "batch",
    [
        [version(), version()],
        [version(is_primary_scenario=None)],
        [version(), version(resource_domain_id="B")],
        [version(supersedes_id=str(uuid4()))],
        [version(prior=version())],
        [version(estimate_status="PARTIALLY_SUPERSEDED")],
    ],
)
def test_conflicts_are_not_silently_selected(batch):
    with pytest.raises(ValueError, match="CONFLICT|CUTOFF"):
        select_as_of(batch, AFTER)


def test_no_scope_shrink_or_stale_fallback():
    old = version(coverage=("north", "south"))
    with pytest.raises(ValueError, match="CONFLICT"):
        select_as_of([old, version(prior=old)], AFTER)
    new = version(prior=old, coverage=("north", "south"), validation_status="REVIEW_REQUIRED")
    assert not select_as_of([old, new], AFTER).rows


def test_conflicting_join_duplicates_and_combined_rows_rejected():
    for update in [
        dict(tonnage_mt="80"),
        dict(category="MEASURED_INDICATED", row_type="COMBINED_CATEGORY", resource_id=str(uuid4())),
    ]:
        item = version()
        item.rows.append(
            MineralResource.model_validate_json(
                json.dumps({**item.rows[0].model_dump(mode="json"), **update})
            )
        )
        with pytest.raises(ValueError, match="CONFLICT"):
            select_as_of([item], AFTER)


def test_ambiguous_selection_queued_once(tmp_path):
    from validation.review_queue import ReviewQueue
    from validation.selection import select_or_review

    q = ReviewQueue(tmp_path / "queue.json")
    versions = [version(is_primary_scenario=None)]
    for _ in range(2):
        assert select_or_review(versions, AFTER, q) is None
    assert len(json.loads(q.path.read_text())) == 1


def test_total_intervals_require_complete_disjoint_partition():
    from decimal import Decimal

    data = version("10")

    def add(category, mt):
        row = MineralResource.model_validate_json(
            json.dumps(
                {
                    **data.rows[0].model_dump(mode="json"),
                    "resource_id": str(uuid4()),
                    "category": category,
                    "row_type": "TOTAL" if category == "TOTAL" else "DETAIL",
                    "tonnage_mt": mt,
                    "is_total": category == "TOTAL",
                }
            )
        )
        data.rows.append(row)

    add("TOTAL", "30.1")
    add("MEASURED", "10")
    assert len(select_as_of([data], AFTER).rows) == 2
    add("INFERRED", "10")
    with pytest.raises(ValueError, match="PARTITION_CONFLICT"):
        select_as_of([data], AFTER)
    data.tonnage_increments_mt = {r.resource_id: Decimal("0.1") for r in data.rows}
    assert len(select_as_of([data], AFTER).rows) == 3
    data.rows[1].tonnage_mt = Decimal("30.3")
    with pytest.raises(ValueError, match="PARTITION_CONFLICT"):
        select_as_of([data], AFTER)


def test_revisions_cannot_rewind_or_swap_same_day_cutoff():
    old = version(cutoff_value="200", cutoff_basis="TREO", cutoff_unit="ppm")
    for new in (
        version(prior=old, effective_date="2024-12-31"),
        version(prior=old, cutoff_value="300", cutoff_basis="TREO", cutoff_unit="ppm"),
    ):
        with pytest.raises(ValueError, match="ESTIMATE_CONFLICT"):
            select_as_of([new, old], AFTER)
    revised = version(
        prior=old,
        effective_date="2025-04-01",
        cutoff_value="300",
        cutoff_basis="TREO",
        cutoff_unit="ppm",
    )
    assert select_as_of([revised, old], AFTER).rows == revised.rows
    with pytest.raises(ValueError, match="CUTOFF_MAPPING_ERROR"):
        select_as_of([version(cutoff_value="100")], AFTER)
