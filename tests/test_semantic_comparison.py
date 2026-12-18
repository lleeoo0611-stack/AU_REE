"""Equal inputs, different addresses, abstentions and explicitly labelled negatives."""

from dataclasses import replace

import pytest

from extraction.semantic_comparison import Projection, from_grid, from_plan, paired
from extraction.table_evidence import table_inputs
from test_grade_scope import TITLE
from test_semantic_validation import BODY, HEADERS, example
from test_table_evidence import SOURCE, page
from test_table_semantics import table


def test_same_addresses_and_independent_labels():
    item, proposal, _ = example()
    grid = from_grid(item, (table(HEADERS, [BODY], title=TITLE),))
    model = from_plan(item, proposal)
    reference = Projection(item.source_id, frozenset({("T1:R1:C1", "T1:R1:C2")}))
    assert grid == model == reference
    stats = paired(grid, model)
    assert stats["same"] == 1 and stats["grid_only"] == stats["plan_only"] == 0
    assert stats["grid_score"] is None and stats["plan_score"] is None
    assert paired(grid, model, reference)["plan_score"]["recall"] == 1


def test_repeated_number_in_neighbouring_column_is_not_a_match():
    same = (*BODY[:3], BODY[2], BODY[-1])
    item, proposal, _ = example(row=same)
    grid = from_grid(item, (table(HEADERS, [same], title=TITLE),))
    grade = proposal.columns[1]
    grade.unit_id = "T1:R0:C3"
    grade.header_ids = [grade.unit_id]
    grade.value_ids = ["T1:R1:C3"]
    other = from_plan(item, proposal)
    stats = paired(grid, other, grid)
    assert stats["same"] == 0 and stats["grid_only"] == stats["plan_only"] == 1
    assert stats["plan_score"] == dict(tp=0, fp=1, fn=1, precision=0, recall=0, f1=0)


def test_metrics_require_the_same_table_even_for_empty_controls():
    item, proposal, _ = example()
    other = replace(item, parser=item.parser + "-different")
    t = table(HEADERS, [BODY], title=TITLE)
    grid = from_grid(item, (t,))
    with pytest.raises(ValueError, match="SOURCE"):
        paired(grid, from_grid(other, (t,)))
    with pytest.raises(ValueError, match="SOURCE"):
        paired(grid, grid, Projection(other.source_id, frozenset()))
    negative = Projection(item.source_id, frozenset())
    stats = paired(grid, negative, negative)
    assert stats["grid_score"]["fp"] == 1 and stats["grid_score"]["recall"] is None
    assert stats["plan_score"]["precision"] is None


def test_different_grid_or_missing_fragment_cannot_be_paired():
    item, _, _ = example()
    for changes in [
        (),
        (table(HEADERS, [("Inferred", *BODY[1:])], title=TITLE),),
        (table(HEADERS, [BODY], title="Another title"),),
    ]:
        with pytest.raises(ValueError, match="SOURCE"):
            from_grid(item, changes)


def test_no_core_roles_get_no_credit_for_readable_labels():
    t = table(("Class", "Dry material", "Sc2O3 (ppm)"), [BODY[:3]])
    [item] = table_inputs(SOURCE, (page(t),))
    assert not from_grid(item, (t,)).cells
