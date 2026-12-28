"""Known semantic mappings test structural expansion independently of the model."""

import json
from collections import Counter
from dataclasses import replace
from itertools import product
from unittest.mock import Mock

import pytest

from evaluation.table_variants import Variant, render, representatives
from evaluation.vertify_table_relations import score
from extraction import local_model
from extraction.cell_candidates import alias, candidates, normalize_cell
from extraction.cell_pointers import map_table
from extraction.table_relations import describe, expand, map_relations
from test_cell_pointers import Backend


def oracle(view):
    # Synthetic labels only. Never passed to live inference.
    def key(name):
        (ref,) = [
            ref
            for ref, path in view.headers.items()
            if any(word.split()[0] == name for word in path.labels)
        ]
        return ref

    return json.dumps({"pairs": [{"ore": key("Tonnes"), "treo": key("TREO")}]})


def check(v, monkeypatch):
    case = render(v)
    before = case.table.source_id
    check_control(case, monkeypatch)
    view = describe(case.table)
    actual = expand(view, oracle(view))
    assert Counter(actual) == Counter(case.truth), v
    assert case.table.source_id == before
    pool = candidates(case.table.parts[0].cells)
    assert all(
        alias(d.classification) in pool.categories
        and alias(d.tonnage) in pool.numbers
        and alias(d.treo) in pool.numbers
        and alias(d.domain) in pool.domains
        for d in case.truth
    )
    by_value = {
        link.value.id: view.headers[link.header].unit
        for link in view.links
        if any(s.startswith(("TREO", "Tonnes")) for s in view.headers[link.header].labels)
    }
    facts = Counter(
        (
            d.domain.text,
            normalize_cell(d.classification.text).value_text,
            normalize_cell(d.tonnage.text).value_text,
            by_value[d.tonnage.id],
            normalize_cell(d.treo.text).value_text,
            by_value[d.treo.id],
        )
        for d in actual
    )
    assert facts == Counter(case.facts), v


@pytest.mark.parametrize(
    "layout,units,depth",
    list(product(("down", "across", "transpose"), ("header", "band", "suffix"), range(1, 4))),
)
def test_permutations_and_axes(layout, units, depth, monkeypatch):
    for seed in range(8):
        check(
            Variant(
                layout,
                depth,
                units,
                domains=2,
                merged=layout == "down" and bool(seed % 2),
                totals=bool(seed & 2),
                notes=bool(seed & 4),
                distractor=seed % 3 != 0,
                seed=seed,
            ),
            monkeypatch,
        )


def test_hundred_rows_cost_one_mapping(monkeypatch):
    case = render(Variant(domains=34, merged=True))
    view = describe(case.table)
    response = Mock(return_value=oracle(view))
    monkeypatch.setattr(local_model, "complete", response)
    assert len(map_relations(case.table, Backend())) == 102
    response.assert_called_once()
    assert len(view.headers) == 2
    assert (
        response.call_args.args[2]
        == describe(render(Variant(domains=1, merged=True)).table).payload()
    )


@pytest.mark.parametrize("name", representatives())
def test_pointer_control_with_perfect_answers(name, monkeypatch):
    check_control(render(representatives()[name]), monkeypatch)


def check_control(case, monkeypatch):

    def replay(model, instruction, payload, schema, *, max_tokens):
        allowed = schema["properties"]["details"]["items"]["properties"]["tonnage_cell"]["enum"]
        return json.dumps(
            {
                "details": [
                    dict(
                        classification_cell=alias(d.classification),
                        domain_cell=alias(d.domain),
                        tonnage_cell=alias(d.tonnage),
                        treo_cell=alias(d.treo),
                    )
                    for d in case.truth
                    if alias(d.tonnage) in allowed
                ]
            }
        )

    monkeypatch.setattr(local_model, "complete", replay)
    assert score(case, map_table(case.table, Backend()))["correct"] == len(case.truth)


def alter(case, cell, **changes):
    (part,) = case.table.parts
    return replace(
        case.table,
        parts=(
            replace(
                part, cells=tuple(replace(c, **changes) if c == cell else c for c in part.cells)
            ),
        ),
    )


@pytest.mark.parametrize(
    "field,change",
    [
        ("treo", {"text": ""}),
        ("classification", {"text": "Indicated Inferred"}),
        ("tonnage", {"text": "12 ppm"}),
        ("treo", {"end_row": 8}),
    ],
)
def test_damaged_input_does_not_borrow_another_value(field, change):
    case = render(Variant())
    table = alter(case, getattr(case.truth[0], field), **change)
    view = describe(table)
    assert Counter(expand(view, oracle(view))) == Counter(case.truth[1:])


def test_bad_mappings_rejected():
    view = describe(render(Variant(distractor=True, depth=2)).table)
    pair = json.loads(oracle(view))["pairs"][0]
    extra = next(k for k, path in view.headers.items() if any("NdPr" in s for s in path.labels))
    for bad, reason in [
        ([dict(pair, ore=pair["treo"])], "INCOMPATIBLE_HEADINGS"),
        ([dict(pair, treo="missing")], "UNKNOWN_HEADING"),
        ([dict(pair, treo=extra)], "CONFLICTING_HEADING"),
        ([pair, pair], "DUPLICATE_PAIR"),
        ([dict(pair, value="15")], "INVALID_PAIR"),
    ]:
        with pytest.raises(ValueError, match=reason):
            expand(view, json.dumps(dict(pairs=bad)))
    with pytest.raises(ValueError, match="DUPLICATE_KEY"):
        expand(view, '{"pairs":[],"pairs":[]}')


def test_ambiguous_grade_and_missing_unit():
    case = render(Variant(distractor=True, domains=1))
    h = next(c for c in case.table.parts[0].cells if c.text == "NdPr ppm")
    duplicate = describe(alter(case, h, text="TREO ppm"))
    with pytest.raises(ValueError, match="AMBIGUOUS_INTERSECTION"):
        expand(duplicate, oracle(duplicate))
    grade = next(c for c in case.table.parts[0].cells if c.text == "TREO ppm")
    missing = describe(alter(case, grade, text="TREO"))
    assert not any("TREO" in h.labels for h in missing.headers.values())


def test_repeated_section_headers_change_mapping():
    first = render(Variant(domains=1))
    second = render(Variant(domains=1, seed=1))
    (part,) = first.table.parts
    shift = max(c.end_row for c in part.cells)
    cells = tuple(
        replace(
            c,
            row=c.row + shift,
            end_row=c.end_row + shift,
            id="b" + c.id,
            row_id="b" + c.row_id,
            text={"TREO ppm": "TREO %", "Zone 1": "Zone 2"}.get(c.text, c.text),
        )
        for c in second.table.parts[0].cells
    )
    table = replace(first.table, parts=(replace(part, cells=part.cells + cells),))
    view = describe(table)
    (mass,) = [k for k, h in view.headers.items() if h.unit == "Mt"]
    pairs = [dict(ore=mass, treo=k) for k, h in view.headers.items() if h.unit in {"ppm", "%"}]
    actual = expand(view, json.dumps(dict(pairs=pairs)))
    assert len(actual) == 6
    assert Counter(d.domain.text for d in actual) == {"Zone 1": 3, "Zone 2": 3}
    assert all(d.tonnage.row == d.treo.row == d.classification.row for d in actual)


def test_unmarked_blanks_cannot_prove_an_inherited_domain():
    case = render(Variant(merged=True))
    zone = case.truth[0].domain
    table = alter(case, zone, end_row=zone.row + 1)
    view = describe(table)
    actual = expand(view, oracle(view))
    assert sum(d.domain is None for d in actual) == 2
    assert Counter(d.domain.text for d in actual if d.domain) == {"Zone 1": 1, "Zone 2": 3}


def test_unknown_measures_cannot_cross_group_boundaries():
    case = render(Variant(domains=1, depth=2))
    (part,) = case.table.parts
    first = part.cells[0]
    parent = replace(first, end_col=2)
    other = replace(first, id="scenario-b", col=2, text="Other scenario")
    table = replace(case.table, parts=(replace(part, cells=(parent, other, *part.cells[1:])),))
    view = describe(table)
    assert not expand(view, oracle(view))


def test_forged_columns_conflicting_scope_and_untrusted_json():
    case = render(Variant())
    table = case.table
    (part,) = table.parts
    duplicate = replace(part.cells[0], id="foreign")
    with pytest.raises(ValueError, match="AMBIGUOUS_CELL"):
        describe(replace(table, parts=(replace(part, cells=(*part.cells, duplicate)),)))
    with pytest.raises(ValueError, match="EXPECTED_ONE_GRID"):
        describe(replace(table, parts=(part, part)))
    with pytest.raises(ValueError, match="INVALID_RELATIONS"):
        expand(describe(table), '{"pairs":"not a list"}')
    with pytest.raises(ValueError, match="HEADINGS_EXCEED_CONTEXT"):
        map_relations(table, Backend(60))


def test_scoring_uses_ids_not_equal_text_or_duplicate_predictions():
    case = render(Variant())
    first, second, *rest = case.truth
    changed = replace(first, tonnage=replace(first.tonnage, id="wrong"))
    assert score(case, (changed, second, second, *rest)) == dict(
        expected=6, correct=5, returned=7, missed=1, incorrect=2
    )


def test_relation_reader_never_sends_body_values(monkeypatch):
    case = render(Variant(layout="across", depth=2, domains=4, notes=True, distractor=True))
    view = describe(case.table)

    def replay(model, instruction, payload, schema, *, max_tokens):
        ids = set(schema["properties"]["pairs"]["items"]["properties"]["ore"]["enum"])
        assert ids == set(view.headers) == set(json.loads(payload))
        assert not any(d.treo.text in payload for d in case.truth)
        return oracle(view)

    monkeypatch.setattr(local_model, "complete", replay)
    assert score(case, map_relations(case.table, Backend()))["correct"] == 12


@pytest.mark.parametrize("name", ["vertical", "transposed"])
def test_negative_controls_use_identical_values_without_target(name):
    from evaluation.vertify_table_relations import without_treo

    case = render(representatives()[name])
    control = without_treo(case)
    assert control.truth == control.facts == ()
    assert (
        candidates(control.table.parts[0].cells).numbers
        == candidates(case.table.parts[0].cells).numbers
    )
    assert "TREO" not in describe(control.table).payload()
    assert "Dy2O3" in describe(control.table).payload()
    assert score(control, case.truth)["incorrect"] == len(case.truth)


@pytest.mark.parametrize("name", ["transposed", "grouped"])
def test_removing_distractor_holds_target_cells_fixed(name):
    from evaluation.vertify_table_relations import without_distractor

    case = render(representatives()[name])
    blank = without_distractor(case)
    assert len(case.table.parts[0].cells) == len(blank.table.parts[0].cells)
    assert blank.truth == case.truth
    view = describe(blank.table)
    assert len(view.headers) == 2
    assert Counter(expand(view, oracle(view))) == Counter(case.truth)
