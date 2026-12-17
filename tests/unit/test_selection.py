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


def reissue(mt="100", **changes):
    result = version(mt, document_id=str(uuid4()), published_at="2025-05-20T07:00:00Z", **changes)
    result.rows[0].evidence_ids = [uuid4()]
    return result


def test_exact_reprint_has_an_auditable_parent_and_no_extra_tonnage():
    first = version("100.00")
    copy = reissue()
    alt = version("180", is_primary_scenario=False, scenario_id="upside")
    other = version("20", coverage=("south",), resource_domain_id="south")
    before = select_as_of([copy, first], first.estimate.published_at)
    assert not before.reprints and before.rows == first.rows
    for batch in [[first, copy, alt, other], [copy, other, alt, first]]:
        chosen = select_as_of(batch, BEFORE)
        assert chosen.reprints == {copy.estimate.estimate_set_id: first.estimate.estimate_set_id}
        assert {r.resource_id for r in chosen.rows} == {
            first.rows[0].resource_id,
            other.rows[0].resource_id,
        }


def test_stale_reprint_cannot_resurrect_superseded_or_withdrawn_resource():
    first = version()
    copy = reissue()
    copy.estimate.published_at = AFTER
    for status in ("ACTIVE", "WITHDRAWN"):
        revised = version("125", prior=first, estimate_status=status)
        revised.estimate.published_at = BEFORE
        chosen = select_as_of([copy, first, revised], AFTER)
        assert chosen.rows == (revised.rows if status == "ACTIVE" else [])
        assert chosen.reprints[copy.estimate.estimate_set_id] == first.estimate.estimate_set_id


@pytest.mark.parametrize(
    "changes",
    [
        dict(mt="100.1"),
        dict(scenario_id="unknown"),
        dict(effective_date="2025-03-02"),
        dict(cutoff_basis="TREO", cutoff_unit="ppm", cutoff_value="450"),
        dict(coverage=["north", "south"]),
        dict(validation_status="PENDING"),
    ],
)
def test_similar_publications_cannot_be_silently_deduplicated(changes):
    with pytest.raises(ValueError, match="ESTIMATE_CONFLICT"):
        select_as_of([version(), reissue(**changes)], AFTER)


def test_no_reprint_for_mismatched_assays_or_same_document_or_incomplete_parts():
    a = version()
    b = reissue()
    b.rows[0].th_ppm = a.rows[0].treo_ppm
    c = reissue()
    c.estimate.document_id = a.estimate.document_id
    d = reissue()
    d.rows[0].estimate_set_id = uuid4()
    e = reissue()
    e.rows[0].evidence_ids = a.rows[0].evidence_ids
    for other in (b, c, d, e):
        with pytest.raises(ValueError, match="ESTIMATE_CONFLICT"):
            select_as_of([a, other], AFTER)


def test_explain_version_trace_excludes_alternatives_and_handles_partial_revision():
    from validation.selection import explain_selection

    orig = version()
    reprint = reissue()
    update = version("125", prior=orig)
    rest = version("40", resource_domain_id="separate", coverage=("south",))
    upside = version("180", is_primary_scenario=False)
    history = [orig, reprint, update, rest, upside]

    def statuses(t):
        return {r["estimate_set_id"]: r for r in explain_selection(history, t, [])}

    prior = statuses(BEFORE)
    assert update.estimate.estimate_set_id not in prior
    rows = statuses(AFTER)
    assert rows[orig.estimate.estimate_set_id]["disposition"] == "SUPERSEDED"
    assert rows[reprint.estimate.estimate_set_id]["reprint_of"] == orig.estimate.estimate_set_id
    assert rows[upside.estimate.estimate_set_id]["disposition"] == "ALTERNATIVE"
    assert rows[update.estimate.estimate_set_id]["included_rows"] == [update.rows[0].resource_id]
    assert rows[rest.estimate.estimate_set_id]["disposition"] == "SELECTED"
