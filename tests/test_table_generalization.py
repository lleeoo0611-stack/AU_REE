"""Structural variations and adversarial near misses, independent of issuers."""

from dataclasses import replace
from hashlib import sha256

import pytest

from extraction.document_layout import ConvertedPage, LayoutReader
from extraction.table_semantics import interpret
from test_layout_recovery import layout
from test_table_semantics import HEAD, UNITS, read, table


def section_grid(label="Indicated Mineral Resource", title=""):
    t = table(
        ("Million Tonnes", "TREO ppm", "Pr ppm"),
        [(label,), ("4", "550", "18"), ("Inferred Mineral Resource",), ("7", "620", "21")],
        title=title,
    )
    return replace(t, cells=tuple(replace(c, end_col=3) if c.row in (1, 3) else c for c in t.cells))


def test_full_width_sections_bind_one_row_and_disambiguate_repeated_prose():
    t = section_grid()
    text = "Earlier 4 Mt at 550 ppm\nIndicated Mineral Resource\n4 550 18\nInferred Mineral Resource\n7 620 21"
    a, b = read(t, text)
    assert (a.line, b.line) == (3, 5)
    assert [r.context.category for r in (a, b)] == ["INDICATED", "INFERRED"]
    assert all(r.status == "READING" and not r.publishable for r in (a, b))
    assert a.ore.raw_unit == "Million Tonnes" and a.ore.normalized_unit == "Mt"
    assert any(c.source == "CLASS_SECTION" and c.row == 1 for c in a.context.evidence)


def test_section_must_be_unambiguous_and_does_not_override_exclusions():
    assert read(section_grid("Indicated / Inferred"))[0].context.category is None
    assert all(r.status == "EXCLUDED" for r in read(section_grid(title="Exploration Target")))
    t = section_grid()
    broken = replace(t, cells=tuple(c for c in t.cells if c.row != 3))
    assert read(broken)[1].context.category is None
    short = replace(t, cells=tuple(replace(c, end_col=1) if c.row == 1 else c for c in t.cells))
    assert read(short)[0].context.category is None
    a, _ = read(t, "Indicated Mineral Resource\n4 550 18\n4 550 18\n7 620 21")
    assert a.line is None and "UNANCHORED" in a.reasons


@pytest.mark.parametrize("mark", ["*", "†", "‡"])
def test_marked_grade_preserves_note_and_units_with_reordered_columns(mark):
    header = f"TREO{mark} | ppm"
    t = table((header, "Category", "(kt)", "TREO - CeO2 ppm"), [("320", "Measured", "900", "280")])
    note = f"{mark} TREO includes CeO2"
    [d] = read(replace(t, notes=(note,)))
    assert d.status == "READING" and d.treo.raw_value == "320"
    assert str(d.ore.normalized_value) == "0.900"
    assert any(c.text == note for c in d.context.evidence)
    [bad] = read(replace(t, notes=(f"{mark} TREO excludes CeO2",)))
    assert bad.status == "UNRESOLVED"


@pytest.mark.parametrize("other", ["Mt", "Tonnes (Mt)", "Contained TREO (kt)"])
def test_ambiguous_mass_columns_never_choose_by_position(other):
    t = table(("Category", "Mt", other, "TREO ppm"), [("Indicated", "3", "4", "700")])
    assert not any(d.status == "READING" for d in read(t))


@pytest.mark.parametrize(
    "h", ["TREO* - CeO2 ppm", "TREO* kg/t", "TREO* (kt)", "TREO* + Y ppm", "Cut-off TREO* ppm"]
)
def test_adornment_never_removes_basis_or_cutoff(h):
    t = table(("Category", "Mt", h), [("Measured", "3", "700")])
    assert not read(t)


def test_scope_total_in_empty_class_and_short_resource_heading():
    t = table(
        ("Category", "Zone", "Mt", "TREO ppm"),
        [("Inferred", "Lower", "8", "701"), ("", "Total", "8", "701")],
        title="",
    )
    a, b = read(
        t, "Inferred Resource\nCategory Zone Mt TREO ppm\nInferred Lower 8 701\nTotal 8 701"
    )
    assert a.status == b.status == "READING"
    assert (a.context.category, b.context.category, b.context.aggregate) == (
        "INFERRED",
        "TOTAL",
        True,
    )


def test_sum_of_distinct_classes_is_a_subtotal_only_when_supported():
    rows = [
        ("North", "Indicated", "2.2", "250"),
        ("", "Inferred", "3.1", "270"),
        ("", "Indicated + Inferred", "5.3", "262"),
        ("South", "Inferred", "7", "410"),
        ("Total", "Indicated + Inferred", "12.3", "346"),
    ]
    t = ("Deposit", *HEAD)
    a, b, sub, other, total = read(table(t, rows))
    assert all(d.status == "READING" for d in (a, b, sub, other, total))
    assert sub.context.aggregate and sub.context.row_type == "SUBTOTAL"
    assert total.context.aggregate and total.context.row_type == "TOTAL"
    for label, mass in (("Indicated + Inferred", "8"), ("Indicated / Inferred", "5.3")):
        last = read(table(t, [*rows[:2], ("", label, mass, "262")]))[-1]
        assert "UNRESOLVED_CATEGORY" in last.reasons
    assert read(table(t, [rows[0], ("South", *rows[1][1:]), rows[2]]))[-1].status == "UNRESOLVED"


@pytest.mark.parametrize(
    ("label", "reason"), [("Unknown", "UNRESOLVED_CATEGORY"), ("Measured", None)]
)
def test_semantic_ocr_once_on_clean_layout_without_promoting_ambiguous_rows(
    tmp_path, monkeypatch, label, reason
):
    reader = LayoutReader(tmp_path)
    t = table(HEAD, [(label, "5", "810"), (label, "3", "712")])
    pages = [f"Mineral Resource Estimate\nClass Tonnes (Mt) TREO ppm\n{label} 5 810\n{label} 3 712"]
    monkeypatch.setattr(reader, "_page", lambda *_: ConvertedPage(layout(t), "b" * 64, "excellent"))
    calls = []
    monkeypatch.setattr(reader, "_words", lambda *a: calls.append(a[2]) or ())
    digest = sha256(b"x").hexdigest()
    plan = reader.analyze(b"x", digest, pages, [], stage="layout")
    assert not calls
    result = reader.analyze(b"x", digest, pages, [])
    assert result.pages[1].ocr_reasons == plan.pages[1].ocr_reasons
    if reason:
        assert reason in result.pages[1].ocr_reasons and calls == [1]
        assert all(
            d.status == "UNRESOLVED" for d in interpret(result.recovery, pages, UNITS, native=[])
        )
    else:
        assert not calls


@pytest.mark.parametrize(
    "note",
    [
        "",
        "** TREO includes CeO2",
        "* TREO + Y2O3",
        "* TREO = La2O3 + Nd2O3",
        "* TREO in concentrate",
        "* TREO is leachable only",
    ],
)
def test_marked_grade_needs_matching_whole_ore_note(note):
    t = table(("Class", "Tonnes | Mt", "TREO* (ppm)"), [("Measured", "17", "480")])
    [d] = read(replace(t, notes=(note,)))
    assert "UNRESOLVED_GRADE_NOTE" in d.reasons


def test_section_cannot_hide_earlier_exclusion_or_conflicting_class():
    t = section_grid()
    text = "Table 5 Exploration Target\nMillion Tonnes TREO ppm Pr ppm\nIndicated Mineral Resource\n4 550 18\nInferred Mineral Resource\n7 620 21"
    assert all(d.status == "EXCLUDED" for d in read(t, text))
    conflict = table(HEAD, [("Measured Mineral Resource",), ("Inferred", "8", "610")])
    conflict = replace(
        conflict, cells=tuple(replace(c, end_col=3) if c.row == 1 else c for c in conflict.cells)
    )
    [d] = read(conflict)
    assert "UNRESOLVED_CATEGORY" in d.reasons


@pytest.mark.parametrize(
    ("headers", "label", "reason"),
    [
        (("Class", "Tonnes", "TREO ppm"), "Indicated", "UNIT_MISSING_ORE_MASS"),
        (("Category", "Mt", "TREO / HM %"), "Measured", "UNRESOLVED_TABLE"),
        (("Category", "Mt", "TREO* ppm"), "Inferred", "UNRESOLVED_GRADE_NOTE"),
    ],
)
def test_structural_or_unit_failure_routes_without_visual_degradation(
    tmp_path, monkeypatch, headers, label, reason
):
    reader = LayoutReader(tmp_path)
    t = table(headers, [(label, "8", "510")])
    monkeypatch.setattr(reader, "_page", lambda *_: ConvertedPage(layout(t), "b" * 64, "excellent"))
    calls = []
    monkeypatch.setattr(reader, "_words", lambda *a: calls.append(a[2]) or ())
    pages = ["Mineral Resource Estimate\n" + " ".join(headers) + f"\n{label} 8 510"]
    result = reader.analyze(b"x", sha256(b"x").hexdigest(), pages, [])
    assert reason in result.pages[1].ocr_reasons and calls == [1]
    assert not any(
        d.status == "READING" for d in interpret(result.recovery, pages, UNITS, native=[])
    )


def test_tiered_ore_and_grade_headers_keep_original_parent_evidence():
    headers = ("Grades | TREO | ppm", "Category", "Ore | Tonnes | (Mt)")
    t = table(headers, [("380", "Measured", "16")])
    [d] = read(t)
    assert d.status == "READING" and d.ore.raw_value == "16" and d.treo.raw_value == "380"
    assert {c.text for c in d.context.evidence if c.source in {"ORE_HEADER", "GRADE_HEADER"}} == {
        headers[0],
        headers[2],
    }
    for parent in ("Cut-off", "Contained", "Concentrate", "Leachable"):
        bad = table((f"{parent} | {headers[0]}", *headers[1:]), [("380", "Measured", "16")])
        assert not read(bad)


def test_section_and_raw_grade_never_override_variable_cutoff():
    t = table(
        ("Category", "Cut-off | TREO ppm", "Grades | TREO (ppm)", "Mt"),
        [("Inferred", "210", "680", "5"), ("Inferred", "260", "702", "4")],
    )
    results = read(t)
    assert len(results) == 2 and all("MULTIPLE_CUTOFFS" in d.reasons for d in results)


def test_only_exact_numeric_table_line_can_break_a_tie():
    text = "Inferred 4 Mt at 550 ppm with 18 ppm Pr\nIndicated Mineral Resource\n4 550 18 20\nInferred Mineral Resource\n7 620 21"
    a, _ = read(section_grid(), text)
    assert a.status == "UNRESOLVED" and "UNANCHORED" in a.reasons


def test_first_label_centered_off_the_physical_line_still_needs_all_numbers():
    t = table(("Deposit", *HEAD, "Pr ppm"), [("North", "Indicated", "3", "1400", "30")])
    text = "Resource estimate 3 Mt at 1400 ppm\nIndicated 3 1400 30\nNorth"
    [d] = read(t, text)
    assert d.line == 2 and d.status == "READING"
    [bad] = read(t, text.replace("Indicated", "Inferred"))
    assert "UNANCHORED" in bad.reasons


@pytest.mark.parametrize(
    ("domain", "label", "words", "agrees"),
    [
        ("North", "Measured + Indicated", ("Measured + Indicated",), True),
        ("Total", "Inferred", ("Total", "Inferred"), True),
        ("", "Total Inferred", ("Total", "Inferred"), True),
        ("Total", "Measured + Indicated", ("Total", "Measured + Indicated"), True),
        ("North", "Inferred", ("Total", "Inferred"), False),
        ("Total", "Indicated", ("Total", "Inferred"), False),
        ("Total", "Measured + Indicated", ("Total", "Measured", "Indicated"), False),
    ],
)
def test_ocr_split_labels_require_exact_structured_support(domain, label, words, agrees):
    from extraction.ocr_router import Word
    from extraction.table_parser import Box
    from test_layout_recovery import run

    t = table(("Domain", *HEAD), [(domain, label, "8", "1640")])
    text = f"{domain} {label} 8 1640"
    ocr = tuple(
        Word(s, 0.97, Box(i * 45, y, i * 45 + 42, y + 10))
        for y, row in [(10, ("Tonnes Mt", "TREO ppm")), (23, ("8", "1640", *words))]
        for i, s in enumerate(row)
    )
    recovery = run(text, layout(t), ocr)
    [d] = interpret(recovery, [text], UNITS, ocr={1: ocr})
    assert (d.status == "READING") == agrees
    assert ("CLASS_CONFLICT" in d.reasons) != agrees


def banner_grid(
    note="5 Total REO (TREO) = La2O3 + CeO2 + Y2O3",
    *,
    parent="Mineral Resource Estimate at cut-off (TREO -",
    suffix="CeO2) for all domains",
    grade="Total REO TREO 5 Total (ppm)",
):
    from extraction.table_parser import Cell

    headers = ("Category", "Cut-off TREO - CeO2 (ppm)", "Tonnes (Mt)", "TREO - CeO2 ppm", grade)
    t = table(headers, [("Measured", "150", "3", "610", "880")])
    parents = (parent, parent, parent, suffix, suffix)
    top = (Cell(0, 1, 0, 3, parent, True, None), Cell(0, 1, 3, 5, suffix, True, None))
    return replace(
        t,
        headers=tuple(f"{p} | {h}" for p, h in zip(parents, headers, strict=True)),
        cells=top + tuple(replace(c, row=c.row + 1, end_row=c.end_row + 1) for c in t.cells),
        notes=(note,),
    )


def test_caption_fragments_never_become_grade_or_cutoff_columns():
    t = banner_grid()
    [d] = read(t)
    assert d.status == "READING" and not d.publishable
    assert d.treo.raw_value == "880" and d.ore.raw_value == "3"
    assert d.context.cutoffs and any(x.endswith(" = 150") for x in d.context.cutoffs)
    assert any(c.source == "GRADE_HEADER" and c.text == t.headers[-1] for c in d.context.evidence)
    assert any(c.source == "GRADE_NOTE" and c.text == t.notes[0] for c in d.context.evidence)
    assert any(c.source == "HEADER_BAND" and "cut-off" in c.text for c in d.context.evidence)


@pytest.mark.parametrize(
    "note",
    [
        "",
        "15 Total REO (TREO) = CeO2",
        "5 TREO excludes CeO2",
        "5 Total REO (TREO) = La2O3 + Nd2O3",
        "5 TREO in concentrate includes CeO2",
    ],
)
def test_numbered_marker_must_have_local_definition_including_cerium(note):
    assert not any(d.status == "READING" for d in read(banner_grid(note)))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"parent": "Historical 2010", "suffix": "Current 2025"},
        {"parent": "Mineral Resource at cut-off", "suffix": "Contained quantities"},
        {"grade": "Total REO TREO 5 Total (kt)"},
        {"grade": "Total REO TREO 5 - CeO2 Total (ppm)"},
        {"grade": "Total REO TREO 5 Total (%) of HM"},
    ],
)
def test_never_flatten_period_or_basis_conflicts(kwargs):
    assert not any(d.status == "READING" for d in read(banner_grid(**kwargs)))


def test_broken_top_row_and_ambiguous_notes_are_not_resolved():
    t = banner_grid()
    assert not any(d.status == "READING" for d in read(replace(t, cells=t.cells[1:])))
    assert not any(d.status == "READING" for d in read(replace(t, notes=t.notes * 2)))
