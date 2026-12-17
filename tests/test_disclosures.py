"""INV-01, 02, 04, 05 and 11 across structural, semantic and publication boundaries."""

from dataclasses import replace
from decimal import Decimal

import pytest

from domain.basis import resolve_basis
from extraction.disclosures import disclosures
from extraction.table_semantics import interpret
from test_layout_recovery import layout, run
from test_table_semantics import UNITS, read, table


@pytest.mark.parametrize(
    "note",
    [
        "TREO does not include CeO₂",
        "TREO = total rare earth oxides less CeO2",
        "TREO = total rare earth oxides except CeO2",
        "TREO is total rare earth oxides as % of total heavy minerals",
        "TREO excludes Y2O3",
        "TREO includes CeO2 but excludes Sc2O3",
        "TREO includes CeO2 as a percentage of concentrate",
        "TREO is leachable TREO with CeO2",
        "TREO = total rare earth oxides, net of cerium",
        "TREO = total rare earth oxides excluding cerium",
        "TREO = total rare earth oxides as % of mixed product",
    ],
)
def test_adverse_footnote_kept_out_of_both_readers(note):
    t = table(("Category", "Tonnes (Mt)", "TREO* (ppm)"), [("Measured", "17", "480")])
    [d] = read(replace(t, notes=("* " + note,)))
    assert d.status == "UNRESOLVED" and "UNRESOLVED_GRADE_NOTE" in d.reasons


def test_basis_is_typed_and_preserves_issuer_definition():
    note = "1 Total REO (TREO) = La₂O₃ + CeO₂ + Y₂O₃ + Sc₂O₃"
    b = resolve_basis("Total REO TREO 1 Total (ppm)", (note,))
    assert b.usable and b.definition == note
    assert (b.cerium, b.yttrium, b.scandium, b.sample) == (
        "INCLUDED",
        "INCLUDED",
        "INCLUDED",
        "WHOLE_ORE",
    )
    assert resolve_basis("TREO ppm", ("TREO does not include CeO₂",)).cerium == "EXCLUDED"
    assert not resolve_basis("TREO ppm", ("TREO less CeO2",)).usable
    assert not resolve_basis(
        "TREO* ppm",
        (
            "* TREO includes CeO2",
            "* TREO = CeO2",
        ),
    ).usable
    assert resolve_basis("TREO (ppm)").yttrium == "UNSPECIFIED"


@pytest.mark.parametrize(
    ("suffix", "sample"),
    [
        ("% of total HM", "HEAVY_MINERAL_FRACTION"),
        ("in concentrate", "CONCENTRATE"),
        ("recovered", "RECOVERED"),
        ("leachable", "LEACHABLE"),
        ("% of feed product", "UNKNOWN"),
    ],
)
def test_incompatible_measurement_basis(suffix, sample):
    basis = resolve_basis("TREO ppm " + suffix)
    assert basis.sample == sample and not basis.usable


def inspect(t):
    text = "\n".join(
        " ".join(c.text for c in t.cells if c.row == n) for n in sorted({c.row for c in t.cells})
    )
    recovery = run(text, layout(t))
    return disclosures(recovery, interpret(recovery, [text], UNITS), UNITS)


@pytest.mark.parametrize(
    ("raw", "level", "status"),
    [
        ("10", "A", "PASS"),
        ("0", "D", "ZERO_DENOMINATOR_REVIEW"),
        ("9", "D", "MASS_BALANCE_ERROR"),
        ("bad", "C", "REVIEW_REQUIRED"),
        ("—", "C", "REVIEW_REQUIRED"),
    ],
)
def test_reported_contained_is_preserved_even_on_failure(raw, level, status):
    [r] = inspect(
        table(
            ("Contained TREO (kt)", "Class", "TREO (%)", "Tonnes (Mt)"),
            [(raw, "Indicated", "1", "1")],
        )
    )
    assert (r.level, r.mass_status, r.derived_kt) == (level, status, Decimal("10"))
    assert r.reported_raw == raw and not r.publishable
    assert r.reported_kt == (Decimal(raw) if raw.isdecimal() else None)
    assert r.cells and r.cells[0].grade.header == "TREO (%)"


def test_known_absence_and_unrecognized_column_are_different():
    h = ("Class", "Mt", "TREO (ppm)")
    [r] = inspect(table(h, [("Measured", "2", "500")]))
    assert r.level == "B" and r.reported_kt is None and r.derived_kt == 1
    assert r.mass_status == "NOT_REPORTED" and not r.publishable
    [bad] = inspect(
        table(
            ("Class", "Tonnes (Mt)", "TREO (ppm)", "Contained REO (kg)"),
            [("Inferred", "2", "500", "1000")],
        )
    )
    assert bad.level == "C" and bad.mass_status == "REVIEW_REQUIRED"


def test_rows_are_diagnosed_individually_without_certifying_the_group():
    a, b = inspect(
        table(
            ("Category", "Tonnes (million)", "TREO grade (%)"),
            [("Inferred", "3", "0.13"), ("Unclear", "5", "0.20")],
        )
    )
    assert a.level == "B" and b.level == "C"
    assert b.reasons and a.row != b.row and a.table_id == b.table_id
    assert a.grid_status == "ROW_COMPATIBLE" and b.grid_status == "SEMANTIC_AMBIGUITY"
    assert not any(x.publishable for x in (a, b))


def test_same_bare_mass_rule_is_used_by_formal_literals():
    from extraction.llm_mapper import grid_record
    from extraction.source_rows import literal_values

    t = table(("TREO grade (ppm)", "Class", "Mt"), [("300", "Inferred", "4")])
    cells, label = grid_record(t, 1, "TREO")
    values = literal_values(cells, "TREO")
    assert label == "Inferred"
    assert [(v.field, v.header, v.value) for v in values] == [
        ("treo_ppm", "TREO grade (ppm)", "300"),
        ("tonnage_mt", "Mt", "4"),
    ]


def test_negative_definition_never_cleared_by_unrelated_positive_note():
    b = resolve_basis("TREO* ppm", ("* TREO includes CeO₂", "TREO does not include CeO2"))
    assert not b.usable
    assert not resolve_basis(
        "TREO ppm", ("TREO is expressed as a percentage of recovered product",)
    ).usable
    assert not resolve_basis("TREO ppm", ("TREO is expressed on a concentrate basis",)).usable


def test_annotated_unknown_contained_never_claims_known_absence():
    [r] = inspect(
        table(
            ("Class", "Tonnes (Mt)", "TREO (ppm)", "TREO content (tonnes)"),
            [("Indicated", "2", "500", "1,000")],
        )
    )
    assert r.reported_kt == 1 and r.level == "A"


def test_excluded_sibling_and_group_total_do_not_change_the_selected_field():
    from extraction.llm_mapper import grid_record

    h = ("Domain", "Class", "Tonnes (Mt)", "Total REO TREO 1 Total (ppm)")
    t = replace(
        table(h, [("Total", "Indicated", "8", "250")]),
        notes=("0 TREO minus CeO₂ = TREO 1 - CeO₂", "1 Total REO (TREO) = La₂O₃ + CeO₂ + Y₂O₃"),
    )
    [r] = inspect(t)
    assert r.basis.usable and r.level == "C"
    assert grid_record(t, 1, "TREO")[1] == "Indicated"


@pytest.mark.parametrize(
    ("header", "reason"),
    [("TREO - CeO2 (ppm)", "TREO_SEMANTIC_CONFLICT"), ("MREO (ppm)", "MREO_EXCEEDS_TREO")],
)
def test_non_total_columns_cannot_bypass_shared_consistency_checks(header, reason):
    [r] = inspect(
        table(
            ("Class", "Tonnes (Mt)", "TREO (ppm)", header, "Contained TREO (kt)"),
            [("Measured", "1", "500", "900", "0.5")],
        )
    )
    assert r.level == "D" and reason in r.reasons and r.reported_kt == Decimal("0.5")
    assert r.components[0].raw == "900" and r.components[0].unit == "ppm"


@pytest.mark.parametrize("reverse", [True, False])
def test_nested_in_situ_column_is_distinct_from_hm_and_proportions(reverse):
    from extraction.llm_mapper import grid_record
    from extraction.source_rows import literal_values

    parent = "In-situ grades - Rare Earth Oxides | "
    fields = [
        ("JORC | Category", "Inferred"),
        ("Tonnes | Mt", "15"),
        ("TREO | % of HM", "3.8"),
        (parent + "Nd₂O₃ | % TREO", "22%"),
        (parent + "Nd₂O₃ | ppm", "110"),
        (parent + "TREO | ppm", "500"),
    ]
    if reverse:
        fields.reverse()
    h, row = zip(*fields, strict=True)
    t = table(h, [row], title="Rare earth assemblage at 2% cut-off")
    [r] = inspect(t)
    assert r.level == "B" and r.treo.normalized_value == 500
    assert r.basis.sample == "WHOLE_ORE"
    assert {(c.oxide, c.denominator, c.raw) for c in r.oxide_cells} == {
        ("Nd2O3", "TREO_SHARE", "22%"),
        ("Nd2O3", "WHOLE_ORE", "110"),
        ("TREO", "HEAVY_MINERAL_FRACTION", "3.8"),
        ("TREO", "WHOLE_ORE", "500"),
    }
    cells, _ = grid_record(t, 1, "TREO")
    assert {f.field: f.value for f in literal_values(cells, "TREO")} == {
        "tonnage_mt": "15",
        "treo_ppm": "500",
    }


@pytest.mark.parametrize(
    "group",
    [
        "Concentrate",
        "In-situ grades - leachable",
        "Recovered",
        "HM",
        "In-Situ Grades - excluding CeO2",
    ],
)
def test_parent_qualifiers_cannot_be_dropped_to_infer_whole_ore(group):
    from domain.headers import grid_field

    assert grid_field(group + " | TREO | ppm", "TREO") is None


def test_jorc_category_alone_is_not_evidence_of_resource_kind():
    [d] = read(
        table(
            ("JORC | Category", "Tonnes | Mt", "TREO | ppm"),
            [("Total", "7", "600")],
            title="Inventory",
        )
    )
    assert d.status != "READING"


def test_combined_category_is_retained_but_not_elevated_to_a_detail():
    [r] = inspect(
        table(
            ("Category", "Tonnes (Mt)", "TREO (%)", "Contained TREO (kt)"),
            [("Measured and Indicated", "2", "1", "20")],
        )
    )
    assert r.category == "MEASURED_INDICATED" and r.mass_status == "PASS"
    assert r.level == "C" and "OUTSIDE_DETAIL_SCOPE" in r.reasons and not r.publishable
