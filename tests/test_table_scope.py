"""Adversarial project names, multilevel periods and incompatible oxide baskets."""

from dataclasses import replace

import pytest

from domain.basis import resolve_basis
from resolution.row_projects import assign_project
from test_disclosures import inspect
from test_row_evidence import NAMES, A, B
from test_table_semantics import HEAD, read, table


def test_count_only_strictly_nested_names_in_the_same_mention():
    names = {A: {"north"}, B: {"north ridge"}}

    def link(label, ids=None):
        if ids is None:
            ids = {A, B}
        return assign_project([""], names, ids, 1, None, None, label)

    assert link("North Ridge Mineral Resources").project_id == str(B)
    assert link("North Ridge and North").source == "PROJECT_CONFLICT"
    assert link("North, North Ridge").source == "PROJECT_CONFLICT"
    assert link("North Ridge", {A}).project_id is None
    assert link("North Ridge", {B}).project_id == str(B)
    assert (
        assign_project([""], {A: {"hill"}, B: {"hill"}}, {A, B}, 1, None, None, "Hill").project_id
        is None
    )


def test_deposit_requires_local_explicit_parent_not_a_company_or_page():
    [d] = read(
        table(HEAD, [("Measured", "3", "222")], title="Table 2 Quartz Deposit Mineral Resources")
    )

    def link(first, heading="Table 2 Quartz Deposit Mineral Resources"):
        return assign_project([first, heading + "\nMeasured 3 222"], NAMES, {A, B}, 2, 2, d.context)

    assert link("Quartz Deposit is part of the Alpha Project.").project_id == str(A)
    for negative in (
        "Quartz Deposit. Alpha Project.",
        "Quartz Deposit is adjacent to Alpha Project.",
        "Quartz Deposit is part of Alpha Project.\nQuartz Deposit is part of Beta Project.",
        "Quartz Deposit is part of Alpha Project.\nBeta Project",
    ):
        assert link(negative).project_id is None


def test_periods_scope_the_entire_disclosure_including_contained_values():
    h = (
        "Class",
        "Current | Ore tonnes | Mt",
        "Previous | TREO | ppm",
        "Current | TREO | ppm",
        "Previous | Tonnes | Mt",
        "Previous | Contained TREO | kt",
        "Current | Contained TREO | kt",
    )
    grid = table(h, [("Measured", "2", "600", "500", "5", "3", "1")])
    a, b = inspect(grid)
    assert (a.reported_raw, b.reported_raw) == ("1", "3")
    assert a.level == "A" and b.level == "C" and "HISTORICAL" in b.reasons
    bad = table(h, [("Measured", "2", "600", "500", "5", "3", "9")])
    assert inspect(bad)[0].level == "D"
    lost = table(
        h[:-1] + ("Contained TREO | kt",), [("Measured", "2", "600", "500", "5", "3", "1")]
    )
    assert all(r.level not in "AB" for r in inspect(lost))


def test_year_groups_bare_mt_and_reordered_columns():
    h = (
        "Class",
        "2025 Resource | Mt",
        "2024 Resource | TREO ppm",
        "2024 Resource | Mt",
        "2025 Resource | TREO ppm",
    )
    t = table(h, [("Inferred", "4", "350", "6", "780")])
    ds = read(t)
    assert {(d.context.period, d.ore.raw_value, d.treo.raw_value) for d in ds} == {
        (("2025",), "4", "780"),
        (("2024",), "6", "350"),
    }
    assert all(g.level == "C" for g in inspect(t))
    broken = table(h[:-1], [("Inferred", "4", "350", "6")])
    assert all(d.ore.raw_value != "4" for d in read(broken))


@pytest.mark.parametrize(
    "h",
    [
        "TREO + Sc₂O₃ ppm",
        "TREO including scandium ppm",
        "Heavy mineral fraction | TREO | ppm",
        "Leachable TREO ppm",
        "TREO excluding CeO₂ ppm",
        "ΣREO ppm",
        "TREY ppm",
    ],
)
def test_incompatible_observation_kept_without_creating_an_ordinary_grade(h):
    from extraction.table_regions import recover
    from test_layout_recovery import DIGEST, layout

    t = table(("Classification", "Ore tonnes (Mt)", h), [("Inferred", "6", "1100")])
    r = recover(DIGEST, ["Inferred 6 1100"], [], {1: layout(t)}, {}, {})
    [m] = r.measurements
    assert m.header == h and m.raw == "1100" and m.unit == "ppm" and not m.comparable
    assert m.source.sha256 == DIGEST and m.source.kind == "TABLE_CELL" and m.source.page == 1
    assert not any(g.level in "AB" for g in inspect(t))
    assert not resolve_basis(h).usable


def test_formula_equivalence_requires_a_local_unambiguous_definition():
    h = ("Class", "Mass (Mt)", "ΣREO ppm")
    t = table(h, [("Inferred", "6", "1100")])
    assert not any(g.level in "AB" for g in inspect(t))
    assert inspect(replace(t, notes=("ΣREO = TREO",)))[0].level == "B"
    assert not any(g.level in "AB" for g in inspect(replace(t, notes=("ΣREO = TREO + Sc2O3",))))


def test_non_header_spanning_years_are_preserved_only_as_unambiguous_parents():
    from extraction.table_parser import _table

    def raw(values):
        return {
            "self_ref": "ref",
            "prov": [{"bbox": {"l": 1, "r": 300, "t": 1, "b": 230, "coord_origin": "TOPLEFT"}}],
            "data": {
                "num_rows": 3,
                "num_cols": 5,
                "table_cells": [
                    dict(
                        start_row_offset_idx=r,
                        end_row_offset_idx=r + 1,
                        start_col_offset_idx=c,
                        end_col_offset_idx=end,
                        text=label,
                        column_header=is_header,
                    )
                    for r, c, end, label, is_header in values
                ],
            },
        }

    lower = [
        (r, c, c + 1, v, r == 1)
        for r, line in enumerate(
            [("Class", "Mt", "TREO ppm", "Mt", "TREO ppm"), ("Indicated", "4", "110", "7", "220")],
            1,
        )
        for c, v in enumerate(line)
    ]
    parents = [(0, 1, 3, "2026 Resource", False), (0, 3, 5, "2022 Resource", False)]
    t = _table(raw(parents + lower), 1, 300, {}, None)
    assert t.headers[1:] == (
        "2026 Resource | Mt",
        "2026 Resource | TREO ppm",
        "2022 Resource | Mt",
        "2022 Resource | TREO ppm",
    )
    assert len(read(t)) == 2
    damaged = _table(raw([(0, 1, 4, "2026 Resource", False), parents[1]] + lower), 1, 300, {}, None)
    assert not read(damaged)


def test_nested_names_are_still_conflicts_across_separate_evidence():
    [d] = read(
        table(
            ("Project", *HEAD),
            [("North", "Measured", "5", "1000")],
            title="North Ridge Mineral Resource Estimate",
        )
    )
    names = {A: {"north"}, B: {"north ridge"}}
    assert assign_project([""], names, {A, B}, 1, None, d.context).source == "PROJECT_CONFLICT"


def test_ambiguous_noncomparable_grade_must_not_be_normalized_as_total():
    t = table(("Class", "Ore Mt", "TREO ppm"), [("Inferred", "6", "1100")])
    for note in ("TREO + Sc2O3", "TREO is TREO + Sc₂O₃", "TREO includes Sc₂O₃"):
        [d] = read(replace(t, notes=(note,)))
        assert d.status == "UNRESOLVED" and d.treo is None


def test_no_line_grid_uses_independent_witness_but_never_promotes_a_lone_grid():
    from extraction.disclosures import evaluate_rows
    from extraction.document_layout import ConvertedPage, PriorityReader
    from test_layout_recovery import layout
    from test_visual_tables import DATA, KEY, UNITS, image_grid, image_words

    text = "Table B Alpha Mineral Resources\nClassification Tonnes Mt TREO ppm\nMeasured"
    for words in [(), image_words()]:
        reader = PriorityReader(
            lambda *_: ConvertedPage(layout(image_grid()), KEY, None),
            lambda *_, current=words: current,
        )
        parsed = reader.analyze(DATA, KEY, [text], [])
        [d], [g] = evaluate_rows(parsed.recovery, [text], UNITS, [], reader.candidate_words(parsed))
        assert d.line is None and d.anchor.kind == "TABLE_CELL" and not g.publishable
        assert (d.status, g.level) == (("READING", "B") if words else ("UNRESOLVED", "C"))
        assert d.anchor.corroborated == bool(words)


def test_deposit_statement_needs_a_verified_boundary_on_the_next_page():
    [d] = read(table(HEAD, [("Indicated", "2", "321")], title="Quartz Deposit Mineral Resources"))
    link = assign_project(
        ["Quartz Deposit is part of Alpha Project.", ""], NAMES, {A, B}, 2, None, d.context
    )
    assert not link.project_id
