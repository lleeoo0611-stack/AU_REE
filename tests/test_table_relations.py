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


def panel(*rows, header=True):
    from test_cell_pointers import cell, grid

    return grid(
        [
            cell(i, j, text, header=header and not i)
            for i, row in enumerate(rows)
            for j, text in enumerate(row)
        ]
    )


def test_relation_uses_semantic_unit_band():
    def table(unit):
        return panel(("JORC", "TREO", "Tonnes"), ("Category", unit, "Mt"), ("Inferred", "403", "6"))

    source = table("ppm")
    view = describe(source)
    assert len(expand(view, oracle(view))) == 1
    assert not source.index()["id-1-1"].header
    assert not describe(table("5 ppm")).links


def test_missing_flags_recover_only_a_unique_supported_header():
    columns = ("Resource category", "TREO (%)", "Tonnes (Mt)")
    body = ("Inferred", "1.4", "3")
    source = panel(columns, body, header=False)
    before = source.source_id
    view = describe(source)
    (detail,) = expand(view, oracle(view))
    assert detail.treo is source.index()["id-1-1"]
    assert detail.tonnage is source.index()["id-1-2"]
    assert source.source_id == before and not source.index()["id-0-1"].header
    for rows in [
        (columns, columns, body),
        ((*columns, "TREO ppm"), (*body, "400")),
        (columns, ("Indicated", "unknown", "4")),
        (columns, ("Indicated", "1.4", "4 ppm")),
        (columns, ("Total", "1.4", "4")),
        (("Category", "TREO", "Tonnes (Mt)"), body),
        (("Category", "TREO-Ce (%)", "Tonnes (Mt)"), body),
    ]:
        assert not describe(panel(*rows, header=False)).links


def test_native_binds_original_cells_across_shifted_heading():
    source = panel(("", "Tonnes (m)", "TREO %"), ("8", "1.6", "Measured"))
    before = source.source_id
    native = "Tonnes (m)    TREO %\nMeasured 8 1.6"
    view = describe(source, native_text=native)
    (detail,) = expand(view, oracle(view))
    assert detail.tonnage is source.index()["id-1-0"]
    assert detail.treo is source.index()["id-1-1"]
    assert detail.classification_text == "Measured"
    assert [e.id for e in view.links[0].evidence] == ["id-0-1"]
    assert source.source_id == before
    for damaged in (
        "",
        native.replace("8", "7"),
        native.replace("Measured", "Indicated"),
        native.replace("TREO %", "Dy %"),
        native.replace("TREO %", "TREO % excluding Ce"),
        native.replace("Measured", "Other table\nMeasured"),
        native + "\n" + native,
    ):
        assert not describe(source, native_text=damaged).links


def test_native_binds_merged_class_without_mutating_the_pointer():
    table = panel(
        ("Category", "Tonnes Mt", "TREO ppm"), ("Measured Indicated", "8", "500"), ("", "7", "600")
    )
    native = "Category  Tonnes Mt  TREO ppm\nMeasured 8 500\nIndicated 7 600"
    view = describe(table, native_text=native)
    details = expand(view, oracle(view))
    assert [d.classification_text for d in details] == ["Measured", "Indicated"]
    assert all(d.classification is table.index()["id-1-0"] for d in details)
    assert [d.tonnage.text for d in details] == ["8", "7"]
    assert [d.treo.text for d in details] == ["500", "600"]
    assert not describe(table).links


@pytest.mark.parametrize("change", ["row", "pair", "heading", "other", "missing", "aggregate"])
def test_native_refuses_unproven_class(change):
    header = "Category  Tonnes Mt  TREO ppm"
    line = "Indicated 8 500"
    repeated = (("Inferred Measured", "8", "500"),) if change == "pair" else ()
    table = panel(
        ("Category", "Tonnes Mt", "TREO ppm"), ("Measured Indicated", "8", "500"), *repeated
    )
    native = {
        "row": f"{header}\n{line}\nMeasured 8 500",
        "pair": f"{header}\n{line}",
        "heading": f"{header}\n{line}\n{header}\n{line}",
        "other": f"{header}\nNotes\n{line}",
        "missing": f"{header}\nInferred 8 500",
        "aggregate": f"{header}\nTotal {line}",
    }[change]
    assert not describe(table, native_text=native).links


def test_native_detail_requires_full_numeric_and_domain_agreement():
    table = panel(
        ("Zone", "Class", "Tonnes Mt", "TREO ppm", "Dy ppm"),
        ("East", "Measured Inferred", "9", "205", "5"),
    )
    header = "Zone   Class   Tonnes Mt   TREO ppm   Dy ppm"
    native = f"{header}\nEast Measured\nInferred 9 205 5\nTotal 9 205 5"
    view = describe(table, native_text=native)
    (detail,) = expand(view, oracle(view))
    assert detail.domain.text == "East" and detail.classification_text == "Inferred"
    assert not describe(table, native_text=native.replace("East", "West")).links
    assert not describe(table, native_text=native.replace("205 5", "205 8")).links
    assert not describe(
        table, native_text=native.replace("5\nTotal", "5\nEast Indicated 9 205 6\nTotal")
    ).links


def test_inconsistent_domain_before_shared_total_stays_unresolved():
    table = panel(
        ("Zone", "Class", "Tonnes Mt", "TREO ppm"),
        ("Upper", "Measured", "9", "205"),
        ("Bench", "Indicated", "7", "503"),
        ("", "Total", "16", "335"),
    )
    native = (
        "Zone Class Tonnes Mt TREO ppm\nUpper Measured 9 205\nBench Indicated 7 503\nTotal 16 335"
    )
    assert not describe(table, native_text=native).links


def test_native_rejects_combined_and_impossible_class_sequences():
    for label in ("Measured and Indicated", "Measured Measured", "Measured + Indicated"):
        table = panel(("Class", "Tonnes Mt", "TREO ppm"), (label, "4", "300"))
        view = describe(table, native_text="Class Tonnes Mt TREO ppm\nMeasured 4 300")
        assert not view.links


def test_wrapped_auxiliary_heading_still_requires_the_full_header():
    source = panel(
        ("Category", "Tonnes Mt", "TREO ppm", "Y ppm"), ("Inferred Measured", "7", "200", "9")
    )
    native = "Y\nCategory Tonnes Mt TREO ppm\nppm\nInferred 7 200 9"
    view = describe(source, native_text=native)
    assert expand(view, oracle(view))[0].classification_text == "Inferred"
    assert not describe(source, native_text=native.replace("Y", "Dy")).links


def test_mapping_entrypoint_passes_only_headings_to_the_model(monkeypatch):
    table = panel(("Class", "Tonnes Mt", "TREO ppm"), ("Inferred Measured", "6", "207"))
    native = "Class Tonnes Mt TREO ppm\nMeasured 6 207"
    view = describe(table, native_text=native)
    reply = Mock(return_value=oracle(view))
    monkeypatch.setattr(local_model, "complete", reply)
    (detail,) = map_relations(table, Backend(), native_text=native)
    assert detail.classification_text == "Measured"
    assert reply.call_args.args[2] == view.payload()
    assert "207" not in reply.call_args.args[2]


def test_python_extract_retains_source_repairs_and_units(monkeypatch):
    from extraction.table_relations import extract_python

    monkeypatch.setattr(local_model, "complete", lambda *a, **kw: pytest.fail("unexpected model"))
    table = panel(
        ("Category", "TREO ppm", "Dy ppm", "Tonnes Mt"),
        ("Measured Inferred", "200", "7", "12"),
        header=True,
    )
    text = "Title\nCategory TREO ppm Dy ppm Tonnes Mt\nInferred 200 7 12\nNotes"
    result = extract_python(table, native_text=text)
    assert result.source is table and not result.error
    ((mass, grade),) = result.pairs
    assert result.view.headers[mass].unit == "Mt"
    assert result.view.headers[grade].unit == "ppm"
    (d,) = result.details
    assert d.classification_text == "Inferred" and d.classification.text == "Measured Inferred"
    assert result.native_lines == {d.native.line_hash: "Inferred 200 7 12"}
    assert d.tonnage is table.index()["id-1-3"]
    assert d.treo is table.index()["id-1-1"]
    assert extract_python(table, native_text=text) == result


def test_python_extract_reuses_semantic_headers_and_does_not_guess():
    from extraction.table_relations import extract_python

    table = panel(("JORC", "TREO", "Ore"), ("Category", "ppm", "Mt"), ("Inferred", "400", "8"))
    result = extract_python(table)
    assert len(result.details) == 1 and not result.native_lines
    assert not table.index()["id-1-1"].header
    assert any(e.id == "id-1-1" and e.header for link in result.view.links for e in link.evidence)
    unmarked = panel(("Class", "Tonnes Mt", "TREO ppm"), ("Measured", "8", "200"), header=False)
    assert extract_python(unmarked).details[0].classification_text == "Measured"
    for label in ("Dy ppm", "TREO - CeO2 ppm", "Contained TREO t"):
        missing = panel(("Class", "Mt", label), ("Measured", "4", "123"))
        rejected = extract_python(missing)
        assert not rejected.pairs and not rejected.details and rejected.error == "NO_UNIQUE_PAIR"
    ambiguous = panel(("Class", "Mt", "TREO ppm", "TREO %"), ("Measured", "4", "123", "1"))
    assert len(extract_python(ambiguous).pairs) == 2
    assert not extract_python(ambiguous).details
    assert extract_python(replace(table, parts=table.parts * 2)).error == "EXPECTED_ONE_GRID"


def test_local_pairs_keep_period_and_equal_values_separate():
    from extraction.table_relations import extract_python
    from test_cell_pointers import cell, grid

    source = grid(
        [
            cell(0, 0, "Class", header=True, height=2),
            cell(0, 1, "Prior", header=True, width=2),
            cell(0, 3, "Current", header=True, width=2),
            *[
                cell(1, i, label, header=True)
                for i, label in enumerate(("Ore Mt", "TREO ppm", "TREO %", "Ore kt"), 1)
            ],
            *[cell(2, i, value) for i, value in enumerate(("Inferred", "8", "2", "2", "8"))],
        ]
    )
    result = extract_python(source)
    assert not result.error
    assert [(d.classification.id, d.tonnage.id, d.treo.id) for d in result.details] == [
        ("id-2-0", "id-2-1", "id-2-2"),
        ("id-2-0", "id-2-4", "id-2-3"),
    ]
    assert [a.scope.parents for a, b in result.matches if a.scope == b.scope] == [
        ("id-0-1",),
        ("id-0-3",),
    ]
    assert len(result.pairs) == 2


@pytest.mark.parametrize("duplicate", ["TREO ppm", "TREO %"])
def test_ambiguous_intersection_does_not_suppress_adjacent_panel(duplicate):
    from extraction.table_relations import extract_python
    from test_cell_pointers import cell, grid

    source = grid(
        [
            cell(0, 0, "Class", header=True, height=2),
            cell(0, 1, "Oxide", header=True, width=2),
            cell(0, 3, "Fresh", header=True, width=3),
            *[
                cell(1, i, label, header=True)
                for i, label in enumerate(
                    ("Ore Mt", "TREO ppm", "Ore Mt", "TREO ppm", duplicate), 1
                )
            ],
            *[cell(2, i, value) for i, value in enumerate(("Measured", "8", "2", "8", "2", "3"))],
        ]
    )
    (good,) = extract_python(source).details
    assert (good.tonnage.id, good.treo.id) == ("id-2-1", "id-2-2")
    missing = replace(
        source,
        parts=(
            replace(
                source.parts[0],
                cells=tuple(c for c in source.parts[0].cells if c.id not in {"id-2-2", "id-2-3"}),
            ),
        ),
    )
    assert not extract_python(missing).details


def test_repeated_headers_are_local_to_their_own_units():
    from extraction.table_relations import extract_python
    from test_cell_pointers import cell, grid

    table = grid(
        [
            cell(i, j, text, header=i % 2 == 0)
            for i, row in enumerate(
                (
                    ("Category", "Ore Mt", "TREO ppm"),
                    ("Indicated", "6", "4"),
                    ("Category", "TREO %", "Ore kt"),
                    ("Indicated", "4", "6"),
                )
            )
            for j, text in enumerate(row)
        ]
    )
    result = extract_python(table)
    assert [(d.tonnage.id, d.treo.id) for d in result.details] == [
        ("id-1-1", "id-1-2"),
        ("id-3-2", "id-3-1"),
    ]
    assert [
        (result.view.headers[a.header].unit, result.view.headers[b.header].unit)
        for a, b in result.matches
    ] == [("Mt", "ppm"), ("kt", "%")]
