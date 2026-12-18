"""A cut-off expression and the grade basket have different evidence scopes."""

from dataclasses import replace

import pytest

from domain.basis import resolve_basis, resolve_table_basis
from extraction.llm_mapper import grid_record
from extraction.logical_evidence import raw_grades
from test_table_semantics import HEAD, read, table
from unit.test_mapper import receipt as receipt
from unit.test_mapper import record as record

COLUMNS = (*HEAD, "Sc₂O₃ (ppm)")
TITLE = "Mineral Resource Estimate (≥250 ppm TREO + Sc₂O₃ cut-off grade)"
ROW = ("Measured", "1", "220", "51")


@pytest.mark.parametrize("caption", [TITLE, "MRE (> 850ppm TREO + Sc2O3 cutoff)"])
def test_cutoff_is_not_a_basket(caption):
    t = table(COLUMNS, [ROW], title=caption)
    assert not resolve_basis(HEAD[-1], (caption,)).usable
    grade = resolve_table_basis(HEAD[-1], t.headers, t.captions, t.notes)
    assert grade.usable and grade.scandium == "UNSPECIFIED" and grade.definition is None
    assert grid_record(t, 1, "TREO")[1] == "Measured"
    assert not list(raw_grades("a" * 64, t))
    [d] = read(t)
    assert d.status == "READING"
    assert caption in {c.text for c in d.context.evidence}


@pytest.mark.parametrize(
    "headers,caption,notes",
    [
        (HEAD, TITLE, ()),
        ((*COLUMNS, COLUMNS[-1]), TITLE, ()),
        ((*COLUMNS, "TREO + Sc2O3 (ppm)"), TITLE, ()),
        (COLUMNS, TITLE, ("TREO excludes Sc2O3",)),
        (COLUMNS, TITLE, ("TREO is leachable",)),
        (COLUMNS, TITLE, (TITLE,)),
        (COLUMNS, TITLE + " TREO + Sc2O3", ()),
        (COLUMNS, "MRE TREO + Sc2O3 cut-off", ()),
        (COLUMNS, "MRE (250 ppm TREO + Sc2O3)", ()),
        (COLUMNS, "MRE (250 ppm TREO + Sc2O3 cut-off) in concentrate", ()),
    ],
)
def test_ambiguous_and_contradictory_evidence_still_vetoes(headers, caption, notes):
    t = replace(table(headers, [ROW[: len(headers)]], title=caption), notes=notes)
    assert not resolve_table_basis(HEAD[-1], t.headers, t.captions, t.notes).usable
    with pytest.raises(ValueError, match="SEMANTIC_BASIS_CONFLICT"):
        grid_record(t, 1, "TREO")


def test_independent_native_veto_requires_one_exact_caption_line():
    from domain.headers import native_basis

    printed = TITLE + "\n" + " ".join(COLUMNS)
    assert native_basis(printed, COLUMNS, (TITLE,)).usable
    assert not native_basis(TITLE, COLUMNS, (TITLE,)).usable
    assert not native_basis(printed.replace("Sc₂O₃ (ppm)", "Sc (ppm)"), COLUMNS, (TITLE,)).usable
    assert not native_basis(printed + "\nTREO excludes Sc2O3", COLUMNS, (TITLE,)).usable
    assert not native_basis(TITLE, HEAD, (TITLE,)).usable
    assert not native_basis(TITLE, COLUMNS, ()).usable
    assert not native_basis(TITLE + "\n" + printed, COLUMNS, (TITLE,)).usable
    assert not native_basis(TITLE + "\nTREO excludes Sc2O3", COLUMNS, (TITLE,)).usable
    assert not native_basis(TITLE + " in concentrate", COLUMNS, (TITLE,)).usable


@pytest.mark.parametrize("prefix", ["Leachable ", "Heavy mineral fraction ", "Concentrate "])
def test_qualifiers_in_the_title_are_not_lost_with_the_cutoff(prefix):
    assert not resolve_table_basis(HEAD[-1], COLUMNS, (prefix + TITLE,), ()).usable


def test_separate_cerium_column_does_not_override_an_independent_footnote():
    from domain.headers import native_basis

    columns = (*HEAD, "TREO - CeO2 (ppm)")
    printed = " ".join(columns)
    assert native_basis(printed, columns, ()).usable
    assert not native_basis(printed + "\nTREO excludes CeO2", columns, ()).usable
    assert not native_basis(printed + "\n" + printed, columns, ()).usable
    assert not native_basis(printed, HEAD, ()).usable


def test_shared_basket_runs_again_during_row_validation(record):
    from extraction.llm_mapper import from_table, validate_row
    from test_table_semantics import UNITS
    from unit.test_mapper import candidate

    headers = ("Class", "Tonnes (kt)", "TREO (ppm)", "Sc2O3 (ppm)", "Contained TREO (kt)")
    t = table(headers, [("Indicated", "100,000", "12000", "800", "1200")], title=TITLE)
    mapped = from_table(t, 1, record.context, record.sha256)
    item = candidate()
    grade = next(v for v in item.values if v.field == "treo_ppm")
    grade.header, grade.value, grade.unit = "TREO (ppm)", "12000", "ppm"
    assert mapped.prompt()["notes"] == [TITLE]
    assert validate_row(mapped, item, UNITS).mass_status == "PASS"
    mapped.notes.append("TREO excludes Sc2O3")
    with pytest.raises(ValueError, match="SEMANTIC_BASIS_CONFLICT"):
        validate_row(mapped, item, UNITS)
