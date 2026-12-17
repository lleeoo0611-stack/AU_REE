"""Synthetic table contexts. Neither project names nor a gold row are classifier inputs."""

from decimal import Decimal

import pytest

from contracts.snapshot import config
from extraction.table_parser import Box, Cell, Table
from extraction.table_regions import recover
from extraction.table_semantics import interpret
from test_layout_recovery import DIGEST, TEXT, grid, layout, run
from validation.units import UnitNormalizer

UNITS = UnitNormalizer(config().domain)


def table(headers, rows, *, title="Mineral Resource Estimate", ref="table"):
    cells = tuple(
        Cell(
            row,
            row + 1,
            col,
            col + 1,
            value,
            row == 0,
            Box(40 * col, 20 * row, 40 * col + 36, 20 * row + 17),
        )
        for row, values in enumerate([headers, *rows])
        for col, value in enumerate(values)
        if value
    )
    return Table(
        1, ref, Box(0, 0, 500, 400), (title,) if title else (), (), cells, headers, ref, None
    )


HEAD = ("Class", "Tonnes (Mt)", "TREO ppm")


def read(t, text=None):
    if text is None:
        text = "\n".join(
            " ".join(c.text for c in t.cells if c.row == n)
            for n in sorted({c.row for c in t.cells})
        )
    r = run(text, layout(t))
    return interpret(r, [text], UNITS)


@pytest.mark.parametrize(
    ("label", "category", "role"),
    [
        ("Indicated", "INDICATED", "DETAIL"),
        ("Measured & Indicated", "MEASURED_INDICATED", "COMBINED_CATEGORY"),
        ("M + I", "MEASURED_INDICATED", "COMBINED_CATEGORY"),
        ("Measured Sub-Total", "MEASURED", "SUBTOTAL"),
        ("Total", "TOTAL", "TOTAL"),
        ("Global Total Resource", "TOTAL", "TOTAL"),
        ("Total Inferred", "INFERRED", "DETAIL"),
    ],
)
def test_category_is_separate_from_summary_role(label, category, role):
    [d] = read(table(HEAD, [(label, "4", "130")]))
    assert d.status == "READING" and not d.publishable
    assert d.context.category == category and d.context.row_type == role
    assert d.context.evidence and d.context.kind == "MINERAL_RESOURCE"
    if "Total" in label:
        assert d.context.aggregate


def test_category_column_beats_domain_total_but_records_disagreement():
    t = table(("Domain", *HEAD), [("Total", "Indicated", "4", "130")])
    [d] = read(t)
    assert d.context.category == "INDICATED" and d.context.aggregate
    assert d.context.row_type == "DETAIL"


def test_unit_paths_not_numeric_magnitudes():
    t = table(("TREO grade (%)", "Class", "Tonnes (million)"), [("0.10", "Measured", "0.120")])
    [d] = read(t)
    assert d.ore.raw_value == "0.120" and d.ore.raw_unit == "Mt"
    assert d.treo.raw_unit == "%" and d.treo.normalized_value == Decimal("1000")
    assert d.ore.normalized_value == Decimal("0.12")
    u = table(("Class", "Tonnes | (kt)", "TREO (g/t)"), [("Inferred", "1,200", "300")])
    [d] = read(u)
    assert d.ore.normalized_value == Decimal("1.2") and d.treo.normalized_unit == "ppm"
    assert d.treo.normalized_value == 300


@pytest.mark.parametrize(
    ("title", "kind"),
    [
        ("Mineral Resource at alternative cut-offs", "CUTOFF_SENSITIVITY"),
        ("Resource Estimate - sensitivity analysis", "CUTOFF_SENSITIVITY"),
        ("Exploration Target", "EXPLORATION_TARGET"),
        ("Ore Reserve Estimate", "ORE_RESERVE"),
        ("Peer comparison: Mineral Resources", "PEER_COMPARISON"),
        ("Resource Estimate - alternative scenario", "ALTERNATIVE"),
    ],
)
def test_ineligible_contexts_are_preserved_outside_readings(title, kind):
    [d] = read(table(HEAD, [("Total", "5", "150")], title=title))
    assert d.status == "EXCLUDED" and d.context.kind == kind
    assert d.reasons and not d.publishable


def test_reserve_total_excluded_without_contaminating_neighbor():
    a = table(
        HEAD,
        [("Proved", "1", "700"), ("Probable", "2", "700"), ("Total", "3", "700")],
        title="",
        ref="a",
    )
    b = table(HEAD, [("Inferred", "6", "710")], ref="b")
    text = "Proved 1 700\nProbable 2 700\nTotal 3 700\nInferred 6 710"
    result = run(text, layout(a, b))
    rows = interpret(result, [text], UNITS)
    assert [(r.status, r.context.kind) for r in rows] == [
        ("EXCLUDED", "ORE_RESERVE"),
        ("READING", "MINERAL_RESOURCE"),
    ]


def test_structural_peer_evidence_needs_no_document_target():
    t = table(
        ("Company", "Project", "Source", *HEAD),
        [("North", "West", "ref", "Inferred", "3", "104")],
        title="",
    )
    [d] = read(t)
    assert d.context.kind == "PEER_COMPARISON" and d.status == "EXCLUDED"


def test_period_and_cutoff_stay_separate_from_delta_and_primary():
    t = table(
        ("Period", "Cut-off ppm TREO", *HEAD),
        [
            ("April 2025", "500", "Indicated", "6", "1500"),
            ("April 2024", "500", "Indicated", "4", "1380"),
            ("Change", "500", "Indicated", "2", "120"),
        ],
    )
    a, b, c = read(t)
    assert a.status == b.status == "READING" and a.context.period != b.context.period
    assert a.context.cutoffs and a.context.scenario == "PERIOD"
    assert c.status == "EXCLUDED" and c.context.kind == "CHANGE"
    assert len({d.candidate_id for d in (a, b, c)}) == 3


def test_different_cutoffs_not_interpreted_as_a_single_primary_case():
    t = table(
        ("Cut-off TREO ppm", *HEAD), [("200", "Total", "6", "320"), ("400", "Total", "3", "550")]
    )
    rows = read(t)
    assert len(rows) == 2 and all(r.status != "READING" for r in rows)
    assert rows[0].context.cutoffs != rows[1].context.cutoffs


def test_blank_category_requires_closed_matching_subtotal_block():
    t = table(
        HEAD,
        [
            ("", "2", "410"),
            ("Indicated", "3", "420"),
            ("", "1", "440"),
            ("Indicated Subtotal", "6", "420"),
        ],
    )
    rows = read(t)
    assert [r.context.category for r in rows] == ["INDICATED"] * 4
    assert rows[0].context.evidence != rows[1].context.evidence
    assert rows[-1].context.row_type == "SUBTOTAL"
    unbounded = table(HEAD, [("Measured", "2", "410"), ("", "3", "420"), ("Inferred", "1", "440")])
    assert read(unbounded)[1].status == "UNRESOLVED"


def test_compound_header_and_units_come_from_each_cell():
    text = "Mineral Resource\nArea   Indicated    Total\nX    3 Mt at 0.4% TREO   3 Mt at 0.4% TREO"
    t = table(("Area", "Indicated", "Total"), [("X", "3 Mt at 0.4% TREO", "3 Mt at 0.4% TREO")])
    a, b = read(t, text)
    assert [a.context.category, b.context.category] == ["INDICATED", "TOTAL"]
    assert a.candidate_id != b.candidate_id
    assert a.ore.raw_unit == b.ore.raw_unit == "Mt" and b.treo.normalized_value == 4000


def test_no_unit_guess_or_silent_resolution_of_conflicts():
    for header in ("TREO", "TREO ppm (%)"):
        [r] = read(table(("Class", "Tonnes Mt", header), [("Total", "9", "540")]))
        assert r.status == "UNRESOLVED" and r.treo is None and r.reasons
    r = run(TEXT, layout(grid(grade="999")))
    [d] = interpret(r, [TEXT], UNITS)
    assert d.status == "UNRESOLVED" and not d.publishable


def test_missing_line_unknown_table_and_ambiguous_class_never_pass():
    [d] = read(table(HEAD, [("Total", "4", "432")], title=""))
    assert d.status == "UNRESOLVED"
    [d] = read(table(HEAD, [("Indicated / Inferred", "4", "432")]))
    assert d.status == "UNRESOLVED"
    t = table(HEAD, [("Measured", "4", "432")])
    [d] = read(t, "")
    assert d.status == "UNRESOLVED" and "UNANCHORED" in d.reasons
    empty = recover(DIGEST, [""], [], {}, {}, {})
    assert not interpret(empty, [""], UNITS)


def test_ocr_stacked_units_bind_to_their_columns_without_creating_a_native_anchor():
    from extraction.ocr_router import Word

    def box(text, x, y, confidence=0.92):
        return Word(text, confidence, Box(x, y, x + 30, y + 10))

    words = (
        box("Mineral Resource Estimate", 0, 2),
        box("TREO", 42, 20),
        box("Tonnes", 84, 20),
        box("(ppm)", 42, 31),
        box("(Mt)", 84, 31),
        box("(%)", 128, 31),
        box("Indicated", 0, 46),
        box("1,230", 42, 46),
        box("2", 84, 46),
    )
    r = run("", layout(), words)
    [d] = interpret(r, [""], UNITS, ocr={1: words})
    assert d.context.category == "INDICATED" and d.context.kind == "MINERAL_RESOURCE"
    assert d.treo.raw_unit == "ppm" and d.ore.raw_unit == "Mt"
    assert d.reasons == ("UNANCHORED",) and d.status == "UNRESOLVED"
    assert {e.col for e in d.context.evidence if e.source == "OCR_UNIT"} == {3, 4}
    low = (*words[:3], box("(ppm)", 42, 31, 0.1), *words[4:])
    [bad] = interpret(r, [""], UNITS, ocr={1: low})
    assert bad.treo is None and "UNIT_MISSING_MASS_GRADE" in bad.reasons
    with pytest.raises(ValueError):
        interpret(r, [""], UNITS, ocr={1: words[:-1]})


def test_class_ambiguity_is_not_repaired_by_a_subtotal_in_another_section():
    t = table(
        HEAD,
        [
            ("", "2", "410"),
            ("Other area", "3", "420"),
            ("Indicated", "1", "440"),
            ("Indicated Subtotal", "6", "420"),
        ],
    )
    assert read(t)[0].status == "UNRESOLVED"


def test_conflicting_percent_in_a_grade_cell_is_not_discarded():
    [d] = read(table(HEAD, [("Inferred", "8", "2%")]))
    assert d.treo is None and d.status == "UNRESOLVED"
    assert "UNIT_CONFLICT_MASS_GRADE" in d.reasons


def test_explicit_historical_and_base_case_remain_research_readings():
    for prefix, scenario in [("Historic", "HISTORICAL"), ("Base case", "BASE_CASE")]:
        t = table(HEAD, [("Measured", "4", "130")], title=prefix + " Mineral Resource")
        [d] = read(t)
        assert d.status == "READING" and d.context.scenario == scenario and not d.publishable


def test_native_readings_retain_existing_arithmetic_rejections_and_header_provenance():
    from test_table_workflow import PROSE

    recovered = run(PROSE, layout())
    a, b = interpret(recovered, [PROSE], UNITS)
    assert a.status == "READING" and b.status == "UNRESOLVED"
    assert "MASS_BALANCE_ERROR" in b.reasons
    assert any(c.source == "NATIVE_HEADER" for c in a.context.evidence)
    with pytest.raises(ValueError, match="native"):
        interpret(recovered, [PROSE.replace("Mineral", "Ore")], UNITS)


@pytest.mark.parametrize(
    ("heading", "kind"),
    [
        ("Comparison of FY2021 with FY2023 Mineral Resource Estimates", "PERIOD_COMPARISON"),
        ("Mineral Resource Estimates of peers", "PEER_COMPARISON"),
    ],
)
def test_native_context_does_not_admit_comparison_tables(heading, kind):
    text = TEXT.replace("Mineral Resource Estimate", heading)
    [d] = interpret(run(text, layout()), [text], UNITS)
    assert d.context.kind == kind and d.status != "READING"


def test_total_plus_detail_without_structured_label_is_ambiguous():
    text = TEXT.replace("Measured           ", "Total  Inferred    ")
    [d] = interpret(run(text, layout()), [text], UNITS)
    assert "AMBIGUOUS_CATEGORY" in d.reasons and d.status == "UNRESOLVED"


def test_owning_table_title_is_reused_only_on_linked_continuations():
    from dataclasses import replace

    source = table(HEAD, [("Indicated", "2", "440")], title="Table 9: Mineral Resource Estimate")
    fragment = table(HEAD, [("Inferred", "3", "450")], title="Table 9 continued")
    fragment = replace(fragment, page=2, headers=("", "", ""), cells=fragment.cells[3:])
    pages = ["Indicated 2 440", "Inferred 3 450"]
    result = recover(
        DIGEST, pages, [], {1: layout(source), 2: replace(layout(fragment), number=2)}, {}, {}
    )
    a, b = interpret(result, pages, UNITS)
    assert a.status == b.status == "READING"
    assert b.context.header_page == 1 and b.page == 2
    assert any(c.source == "PARENT_CAPTION" for c in b.context.evidence)


def test_cutoff_axis_can_be_above_basis_and_unit_in_a_multiline_header():
    t = table(
        ("Cut-off | TREO (ppm)", *HEAD),
        [("500", "Inferred", "9", "800"), ("700", "Inferred", "6", "910")],
    )
    rows = read(t)
    assert {d.status for d in rows} == {"UNRESOLVED"}
    assert all(d.context.cutoffs and "MULTIPLE_CUTOFFS" in d.reasons for d in rows)


def test_native_peer_title_and_grid_caption_disagreement_is_quarantined():
    text = TEXT.replace("Mineral Resource Estimate", "Peer comparison of Mineral Resources")
    t = table(HEAD, [("Measured", "2", "1000")])
    [d] = read(t, text)
    assert d.status == "UNRESOLVED" and "CONTEXT_CONFLICT" in d.reasons


def test_ocr_and_docling_disagreement_cannot_silently_change_the_grade_scale():
    from extraction.ocr_router import Word

    t = table(HEAD, [("Measured", "2", "1000")])
    words = tuple(Word(c.text, 0.96, c.box) for c in t.cells)
    result = run(TEXT, layout(t), words)
    [d] = interpret(result, [TEXT], UNITS, ocr={1: words})
    assert d.status == "READING" and d.treo.raw_unit == "ppm"
    with pytest.raises(ValueError):
        interpret(result, [TEXT], UNITS, ocr={})


def test_ocr_numeric_band_with_multiple_class_labels_survives_without_forcing_a_class():
    from extraction.ocr_router import Word

    words = tuple(
        Word(s, 0.97, Box(i * 45, y, i * 45 + 42, y + 10))
        for y, row in [
            (10, ("Area", "Class", "TREO ppm", "Tonnes Mt")),
            (23, ("Total", "Indicated", "1400", "24")),
            (36, ("South", "Inferred", "1700", "18")),
        ]
        for i, s in enumerate(row)
    )
    r = run("", layout(), words)
    assert [(c.tonnage, c.treo) for c in r.candidates] == [("24", "1400"), ("18", "1700")]
    assert any(i.code == "AMBIGUOUS_OCR_CLASS" for i in r.issues)
    a, b = interpret(r, [""], UNITS, ocr={1: words})
    assert a.context.category is None and a.status == "UNRESOLVED"
    assert "UNRESOLVED_CATEGORY" in a.reasons
    assert b.context.category == "INFERRED" and not b.publishable
