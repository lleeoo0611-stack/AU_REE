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
from extraction.table_relations import describe, expand, extract_python, map_relations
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
    assert Counter(extract_python(case.table).details) == Counter(case.truth), v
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


def test_measure_groups_inherit_units_but_not_scenario_price_or_cutoff():
    from test_cell_pointers import cell, grid

    source = grid(
        [
            cell(0, 0, "Resources at $30/t and 200 ppm cut-off", width=5, header=True),
            cell(1, 0, "Class", height=2, header=True),
            cell(1, 1, "Million tonnes", height=2, header=True),
            cell(1, 2, "Grade (ppm)", width=2, header=True),
            cell(1, 4, "Contained material", header=True),
            cell(2, 2, "Dy", header=True),
            cell(2, 3, "TREO", header=True),
            cell(2, 4, "TREO t", header=True),
            *[cell(3, i, v) for i, v in enumerate(("Measured", "2", "3", "100", "1"))],
        ]
    )
    result = extract_python(source)
    ((mass, grade),) = result.matches
    assert (mass.value.id, grade.value.id) == ("id-3-1", "id-3-3")
    assert [result.view.headers[x.header].unit for x in (mass, grade)] == ["Mt", "ppm"]
    assert [c.id for c in grade.evidence] == ["id-0-0", "id-1-2", "id-2-3"]
    assert mass.scope.parents == grade.scope.parents == ("id-0-0",)
    assert any(v == "contained_treo" for v in result.roles.values())
    for change in ("TREO %", "REO", "TREO - CeO2"):
        assert not extract_python(replace_cell(source, "id-2-3", change)).details
    assert not extract_python(replace_cell(source, "id-1-1", "Tonnes")).details


def replace_cell(source, key, text):
    (part,) = source.parts
    return replace(
        source,
        parts=(
            replace(
                part, cells=tuple(replace(c, text=text) if c.id == key else c for c in part.cells)
            ),
        ),
    )


def test_independent_unit_rows_with_missing_class_marker_and_repeated_blocks():
    from test_cell_pointers import cell, grid

    cells = []
    for i, m, g in ((0, "(kt)", "(%)"), (3, "t", "ppm")):
        cells.extend(
            [
                cell(i, 0, "Category", header=True, height=2),
                cell(i, 1, "Tonnage", header=True, height=2),
                cell(i, 2, "TREO", header=True),
                cell(i + 1, 1, m),
                cell(i + 1, 2, g),
                cell(i + 2, 0, "Indicated"),
                cell(i + 2, 1, "3"),
                cell(i + 2, 2, "2"),
            ]
        )
    source = grid(cells)
    result = extract_python(source)
    assert [
        (result.view.headers[a.header].unit, result.view.headers[b.header].unit)
        for a, b in result.matches
    ] == [("kt", "%"), ("t", "ppm")]
    assert all(
        not source.index()[x.evidence[-1].id].header for pair in result.matches for x in pair
    )
    for bad in ("5 ppm", "% ppm", "Unknown", ""):
        (good,) = extract_python(replace_cell(source, "id-1-2", bad)).details
        assert good.treo.id == "id-5-2"


def test_cutoff_and_section_evidence_survives_repeated_classes():
    from test_cell_pointers import cell, grid

    source = grid(
        [
            *[
                cell(0, i, v, header=True)
                for i, v in enumerate(("Cut-off TREO ppm", "Class", "Ore kt", "TREO ppm"))
            ],
            cell(1, 0, "Resource estimate 2025", section=True, width=4),
            cell(2, 1, "Oxide", section=True, width=3),
            *[
                cell(i, j, v)
                for i, cut in ((3, "100"), (4, "200"))
                for j, v in enumerate((cut, "Inferred", "12", "300"))
            ],
            cell(5, 0, "Resource estimate 2026", section=True, width=4),
            *[cell(6, j, v) for j, v in enumerate(("100", "Inferred", "12", "300"))],
        ]
    )
    result = extract_python(source)
    assert [d.domain.text if d.domain else None for d in result.details] == ["Oxide", "Oxide", None]
    assert [[c.id for c in m.scope.context] for m, _ in result.matches] == [
        ["id-1-0", "id-2-1", "id-0-0", "id-3-0"],
        ["id-1-0", "id-2-1", "id-0-0", "id-4-0"],
        ["id-5-0", "id-0-0", "id-6-0"],
    ]
    assert not any(link.value.col == 0 for link in result.view.links)
    assert len(extract_python(replace_cell(source, "id-4-0", "")).details) == 2


def test_numbered_grade_requires_separate_native_note_and_unit_evidence():

    source = panel(("Category", "Tonnes Mt", "TREO 7 ppm"), ("Inferred", "4", "123"))
    native = "Category    Tonnes    TREO  7\n            Mt        ppm\nInferred 4 123"
    out = extract_python(source, native_text=native)
    assert out.details[0].treo.id == "id-1-2"
    assert out.matches[0][1].evidence[-1].text == "TREO 7 ppm"
    for bad in (
        "",
        native.replace("7", "3"),
        native.replace("ppm", "%"),
        native + chr(10) + native,
    ):
        assert not extract_python(source, native_text=bad).details


@pytest.mark.parametrize("second_grade", ["Dy ppm", "TREO %"])
def test_unmarked_repeated_category_replaces_all_previous_headings(second_grade):
    from test_cell_pointers import cell, grid

    table = grid(
        [
            cell(0, 0, "Resource category", header=True),
            cell(0, 1, "Ore Mt", header=True),
            cell(0, 2, "TREO ppm", header=True),
            cell(1, 0, "Inferred"),
            cell(1, 1, "1"),
            cell(1, 2, "2"),
            cell(2, 0, "Other measures", section=True, width=3),
            cell(3, 0, "Resource category"),
            cell(3, 1, second_grade),
            cell(3, 2, "Tonnes kt"),
            cell(4, 0, "Inferred"),
            cell(4, 1, "1"),
            cell(4, 2, "2"),
        ]
    )
    out = extract_python(table)
    assert [(d.tonnage.id, d.treo.id) for d in out.details] == (
        [("id-1-1", "id-1-2"), ("id-4-2", "id-4-1")]
        if second_grade == "TREO %"
        else [("id-1-1", "id-1-2")]
    )
    if len(out.details) == 2:
        assert out.details[1].domain.id == "id-2-0"
        assert out.matches[1][1].evidence[-1].id == "id-3-1"


def test_parallel_scenarios_never_share_a_class_or_missing_cutoff():
    from test_cell_pointers import cell, grid

    table = grid(
        [
            cell(0, 0, "FY 2024", header=True, width=4),
            cell(0, 4, "FY 2025", header=True, width=4),
            *[
                cell(1, i, v, header=True)
                for i, v in enumerate(("Cut-off ppm", "Class", "Ore kt", "TREO ppm") * 2)
            ],
            *[
                cell(2, i, v)
                for i, v in enumerate(("", "Inferred", "1", "2", "100", "Indicated", "1", "2"))
            ],
            *[
                cell(3, i, v)
                for i, v in enumerate(("200", "Total", "1", "2", "100", "Measured", "1", "2"))
            ],
        ]
    )
    result = extract_python(table)
    assert [(d.classification.id, d.tonnage.id, d.treo.id) for d in result.details] == [
        ("id-2-5", "id-2-6", "id-2-7"),
        ("id-3-5", "id-3-6", "id-3-7"),
    ]
    assert [[c.id for c in m.scope.context] for m, _ in result.matches] == [
        ["id-1-4", "id-2-4"],
        ["id-1-4", "id-3-4"],
    ]


def test_numbered_header_cannot_be_borrowed_from_another_table():

    table = panel(("Category", "Tonnes Mt", "TREO 7 ppm"), ("Indicated", "4", "123"))
    other = "Category    Tonnes    TREO  7\n            Mt        ppm\nIndicated 5 223"
    assert not extract_python(table, native_text=other).details


def test_unmarked_cutoff_beside_marked_headers_keeps_only_explicit_spans():
    from test_cell_pointers import cell, grid

    source = grid(
        [
            cell(0, 0, "Cut-off (TREO ppm)"),
            cell(0, 1, "Class", header=True),
            cell(0, 2, "Tonnes Mt", header=True),
            cell(0, 3, "TREO ppm", header=True),
            cell(1, 0, "300", height=2),
            *[
                cell(i, j, v)
                for i, label in enumerate(("Measured", "Indicated", "Inferred"), 1)
                for j, v in enumerate((label, "3", "500"), 1)
            ],
        ]
    )
    result = extract_python(source)
    assert [d.classification.id for d in result.details] == ["id-1-1", "id-2-1"]
    assert all([c.id for c in m.scope.context] == ["id-0-0", "id-1-0"] for m, _ in result.matches)


def test_sibling_sections_do_not_leak_across_a_shared_class_row():
    from test_cell_pointers import cell, grid

    table = grid(
        [
            *[
                cell(0, i, v, header=True)
                for i, v in enumerate(("Class", "Mt", "TREO ppm", "Mt", "TREO ppm"))
            ],
            cell(1, 1, "Clay", width=2, section=True),
            cell(1, 3, "Rock", width=2, section=True),
            *[cell(2, i, v) for i, v in enumerate(("Inferred", "7", "150", "7", "150"))],
        ]
    )
    result = extract_python(table)
    assert [(d.domain.id, d.tonnage.id, d.treo.id) for d in result.details] == [
        ("id-1-1", "id-2-1", "id-2-2"),
        ("id-1-3", "id-2-3", "id-2-4"),
    ]


def with_passages(table, *context):
    from extraction.table_evidence import Passage

    (part,) = table.parts
    notes = tuple(Passage(f"p{i}", kind, text) for i, (kind, text) in enumerate(context))
    return replace(table, parts=(replace(part, context=notes),))


@pytest.mark.parametrize(
    "name,unit", [("Metric tonnes", "t"), ("Thousand tonnes", "kt"), ("Million tonnes", "Mt")]
)
def test_explicit_mass_scales_preserve_the_label(name, unit):
    result = extract_python(panel(("Class", name, "TREO wt%"), ("Measured", "10", "1")))
    ((mass, grade),) = result.matches
    assert result.view.headers[mass.header].unit == unit
    assert result.view.headers[grade.header].unit == "wt%"
    assert mass.evidence[0].text == name


def test_field_units_require_local_attribution_and_agreement():
    source = panel(("Class", "Tonnes¹", "TREO"), ("Measured", "10", "1"))
    table = with_passages(
        source,
        ("CAPTION", "Mineral Resources – TREO grade in ppm"),
        ("FOOTNOTE", "1. Tonnages reported in thousand tonnes"),
        ("FOOTNOTE", "2. Waste tonnage in Mt"),
    )
    result = extract_python(table)
    ((mass, grade),) = result.matches
    assert [result.view.headers[x.header].unit for x in (mass, grade)] == ["kt", "ppm"]
    assert [p.id for p in mass.passages] == ["p1"]
    assert [p.id for p in grade.passages] == ["p0"]
    assert not extract_python(replace_cell(table, "id-0-1", "Tonnes (Mt)¹")).details
    assert not extract_python(replace_cell(table, "id-0-2", "TREO %")).details
    assert not extract_python(replace_cell(table, "id-0-1", "Tonnes³")).details
    assert not extract_python(
        with_passages(source, ("TEXT", "Tonnes in Mt, TREO grade in ppm"))
    ).details


def test_only_explicitly_linked_narrative_supplies_a_scale():
    source = panel(("Class", "Tonnage", "TREO ppm"), ("Inferred", "8", "100"))
    caption = ("CAPTION", "Table 5: Resource estimate")
    for ref, expected in (("Table 5", 1), ("Table 51", 0), ("Other table", 0)):
        table = with_passages(source, caption, ("TEXT", f"{ref}: tonnage in million tonnes"))
        assert len(extract_python(table).details) == expected


@pytest.mark.parametrize(
    "note",
    [
        "REO is rare earth oxides",
        "REO means total rare earth oxides excluding Ce.",
        "REO = MREO + NdPr",
        "REO recovery includes all lanthanides plus yttrium oxide",
        "REO includes lanthanides",
        "REO means TREO. Cerium is excluded.",
        "Contained REO = TREO",
    ],
)
def test_incomplete_or_incompatible_oxide_definitions_are_not_equivalent(note):
    source = panel(("Class", "Tonnes kt", "REO %"), ("Inferred", "8", "1"))
    assert not extract_python(with_passages(source, ("FOOTNOTE", note))).details


def test_oxide_equivalence_preserves_definition_and_rejects_multiple_tables():
    table = panel(("Category", "Ore Mt", "REO (%)"), ("Measured", "7", "2"), ("Total", "7", "2"))
    definition = "*REO (%) includes all lanthanide elements plus yttrium oxide."
    note = with_passages(table, ("FOOTNOTE", definition))
    ((_, g),) = extract_python(note).matches
    assert g.basis.definition == definition and g.basis.usable
    assert g.basis.cerium == g.basis.yttrium == "INCLUDED"
    assert g.evidence[0].text == "REO (%)" and g.passages[0].id == "p0"
    assert not extract_python(
        with_passages(table, ("FOOTNOTE", definition), ("FOOTNOTE", "REO excludes cerium"))
    ).details
    text = f"Category Ore Mt REO (%)\nMeasured 7 2\nTotal 7 2\n{definition}"
    assert len(extract_python(table, native_text=text).details) == 1
    assert not extract_python(table, native_text=text.replace("Measured 7", "Measured 5")).details
    assert not extract_python(table, native_text=text.replace("*REO", "Table 8\n*REO")).details
    assert not extract_python(table, native_text=text + "\n" + text).details


def test_merged_threshold_and_class_needs_a_single_caption_and_clean_class():
    from test_cell_pointers import cell, grid

    g = grid(
        [
            cell(0, 0, "Cut-off grade Category"),
            cell(0, 1, "Ore Mt", header=True),
            cell(0, 2, "TREO ppm", header=True),
            cell(1, 0, "Indicated"),
            cell(1, 1, "2"),
            cell(1, 2, "10"),
            cell(2, 0, "TREO Inferred"),
            cell(2, 1, "1"),
            cell(2, 2, "9"),
        ]
    )
    assert not extract_python(g).details
    table = with_passages(g, ("CAPTION", "Resources at a 70 ppm TREO cut-off grade"))
    ((mass, grade),) = extract_python(table).matches
    assert mass.scope.classification.id == "id-1-0"
    assert grade.passages[0].id == "p0"
    assert not extract_python(
        with_passages(g, ("CAPTION", "Resources with variable cut-offs"))
    ).details


def test_mass_multiplier_below_dated_caption_still_needs_explicit_scale():
    from test_cell_pointers import cell, grid

    table = grid(
        [
            cell(0, 0, "Resources as of April 2024", width=3, header=True),
            cell(1, 0, "Class", header=True),
            cell(1, 1, "Ore Tonnes (Millions)", header=True),
            cell(1, 2, "TREO ppm", header=True),
            cell(2, 0, "Measured"),
            cell(2, 1, "8"),
            cell(2, 2, "12"),
        ]
    )
    out = extract_python(table)
    assert out.view.headers[out.matches[0][0].header].unit == "Mt"
    assert not extract_python(replace_cell(table, "id-1-1", "Ore Tonnes")).details


def test_independent_named_levels_preserve_all_source_ids():
    table = panel(
        ("Permit", "Class", "Material type", "Ore Mt", "TREO ppm"),
        ("East", "Measured", "Clay", "12", "400"),
        ("West", "Measured", "Clay", "12", "400"),
    )
    result = extract_python(table)
    assert [[c.id for c in m.scope.domain_path] for m, _ in result.matches] == [
        ["id-1-0", "id-1-2"],
        ["id-2-0", "id-2-2"],
    ]
    assert [m.scope.domain.text for m, _ in result.matches] == ["Clay", "Clay"]
    assert not extract_python(replace_cell(table, "id-0-2", "Permit")).details
    assert not extract_python(replace_cell(table, "id-0-2", "Unlabelled")).details


def test_named_domain_ending_in_total_requires_span_and_child_classes():
    from test_cell_pointers import cell, grid

    cells = [
        cell(0, i, v, header=True)
        for i, v in enumerate(("Deposit", "Category", "Ore kt", "TREO %"))
    ]
    cells.append(cell(1, 0, "East Total", height=3))
    for i, cls in enumerate(("Measured", "Inferred", "Total"), 1):
        cells.extend((cell(i, 1, cls), cell(i, 2, "5"), cell(i, 3, "1")))
    result = extract_python(grid(cells))
    assert [(d.domain.id, d.classification.id) for d in result.details] == [
        ("id-1-0", "id-1-1"),
        ("id-1-0", "id-2-1"),
    ]
    for name in ("Grand Total", "Total", "Sub Total", "Measured Total"):
        assert not extract_python(replace_cell(grid(cells), "id-1-0", name)).details
    assert not extract_python(replace_cell(grid(cells), "id-3-1", "")).details


def test_centered_class_is_contextual_only_and_needs_agreeing_closure():
    table = panel(
        ("Category", "Licence", "Tonnes Mt", "TREO ppm"),
        ("", "East", "6", "420"),
        ("Measured", "Central", "6", "420"),
        ("", "West", "9", "460"),
        ("Measured Sub-Total", "", "21", "430"),
        ("", "South", "6", "420"),
        ("Measured", "North", "9", "460"),
        ("Measured Sub-Total", "", "15", "445"),
        ("", "Other", "1", "100"),
    )
    result = extract_python(table)
    assert len(result.details) == 2
    assert [
        (m.scope.classification.id, m.scope.closure.id, g.value.id) for m, g in result.contextual
    ] == [
        ("id-2-0", "id-4-0", "id-1-3"),
        ("id-2-0", "id-4-0", "id-3-3"),
        ("id-6-0", "id-7-0", "id-5-3"),
    ]
    assert len(expand(result.view, oracle(result.view))) == 2
    for replacement in ("Inferred Sub-Total", "Total", "Sub-Total", ""):
        assert len(extract_python(replace_cell(table, "id-4-0", replacement)).contextual) == 1


def test_class_never_transfers_across_cutoffs_or_repeated_header():
    table = panel(
        ("Case", "Class", "Zone", "Mass Mt", "TREO ppm"),
        ("East", "Measured", "Clay", "10", "450"),
        ("West", "", "Clay", "12", "420"),
        ("West", "Measured Sub-Total", "", "12", "420"),
    )
    assert not extract_python(table).contextual
    from test_cell_pointers import cell, grid

    def header(i):
        return [
            cell(i, j, s, header=True)
            for j, s in enumerate(("Class", "Material", "Tonnes Mt", "TREO ppm"))
        ]

    g = grid(
        [
            *header(0),
            cell(1, 0, "Measured", height=4),
            cell(1, 1, "Clay"),
            cell(1, 2, "6"),
            cell(1, 3, "7"),
            cell(2, 1, "Sand"),
            cell(2, 2, "6"),
            cell(2, 3, "7"),
            *header(3),
            cell(4, 1, "All"),
            cell(4, 2, "1"),
            cell(4, 3, "9"),
            cell(5, 0, "Measured Sub-Total"),
        ]
    )
    r = extract_python(g)
    assert [d.classification.id for d in r.details] == ["id-1-0"] * 2 and not r.contextual


def test_domain_without_span_requires_matching_native_group_and_closure():
    table = panel(
        ("Zone", "Category", "Ore Mt", "TREO ppm"),
        ("Upper", "Measured", "8", "400"),
        ("", "Inferred", "6", "330"),
        ("", "Measured + Inferred", "14", "370"),
        ("Lower", "Inferred", "1", "430"),
    )
    text = "Measured 8 400\nInferred 6 330\nUpper\nMeasured +\n14 370\nInferred"
    out = extract_python(table, native_text=text)
    assert [d.tonnage.id for d in out.details] == ["id-1-2", "id-4-2"]
    ((mass, _),) = out.contextual
    assert mass.scope.domain.id == "id-1-0" and mass.scope.closure.id == "id-3-1"
    assert mass.scope.native_group == tuple(text.splitlines())
    for wrong in (text.replace("Upper", "Lower"), text.replace("330", "1"), text + "\n" + text, ""):
        assert not extract_python(table, native_text=wrong).contextual


@pytest.mark.parametrize("boundary", ["total", "section", "cutoff"])
def test_merged_class_cannot_continue_under_a_new_scope(boundary):
    from test_cell_pointers import cell, grid

    cells = [
        cell(0, col, name, header=True)
        for col, name in enumerate(("Class", "Deposit", "Ore kt", "TREO ppm"))
    ]
    cells.extend(
        [
            cell(1, 0, "Measured", height=3),
            cell(1, 1, "East"),
            cell(1, 2, "1"),
            cell(1, 3, "2"),
            cell(3, 1, "West"),
            cell(3, 2, "3"),
            cell(3, 3, "4"),
        ]
    )
    if boundary == "total":
        cells.append(cell(2, 1, "Total"))
    elif boundary == "section":
        cells.append(cell(2, 1, "Other case", section=True, width=3))
    else:
        cells.extend(
            [
                cell(0, 4, "Scenario", header=True),
                cell(1, 4, "Upper", height=2),
                cell(3, 4, "Lower"),
            ]
        )
    assert [d.tonnage.id for d in extract_python(grid(cells)).details] == ["id-1-2"]


def test_explicit_scale_in_title_and_local_grade_basis_veto():
    source = panel(("Category", "Tonnes", "TREO ppm"), ("Measured", "8", "19"))
    title = ("CAPTION", "Mineral resources (million tonnes, TREO ppm)")
    good = extract_python(with_passages(source, title))
    assert len(good.matches) == 1 and good.matches[0][0].passages[0].id == "p0"
    for text in ("Leachable TREO", "TREO excludes Ce", "TREO recovery"):
        assert not extract_python(with_passages(source, title, ("FOOTNOTE", text))).details
    assert not extract_python(
        with_passages(source, ("CAPTION", "Resources of 12 million tonnes"))
    ).details


def test_alias_cannot_override_a_conflicting_target_definition():
    table = panel(("Category", "Ore Mt", "REO (%)"), ("Inferred", "7", "2"))
    alias_note = ("FOOTNOTE", "REO means TREO")
    assert extract_python(with_passages(table, alias_note)).details
    for other in (("FOOTNOTE", "TREO excludes Ce"), ("CAPTION", "Leachable TREO")):
        assert not extract_python(with_passages(table, alias_note, other)).details


def test_a_different_cutoff_basket_does_not_define_the_grade():
    table = panel(("Category", "Ore Mt", "TREO ppm"), ("Inferred", "7", "2"))
    cutoff = ("CAPTION", "Resources above a 90 ppm TREO-CeO2 cut-off grade")
    assert len(extract_python(with_passages(table, cutoff)).details) == 1
    assert not extract_python(
        with_passages(table, cutoff, ("FOOTNOTE", "TREO excludes Ce"))
    ).details
    assert not extract_python(
        with_passages(table, ("CAPTION", "TREO excludes Ce at a 5% cut-off"))
    ).details
