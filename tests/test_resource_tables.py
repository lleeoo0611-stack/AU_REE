from decimal import Decimal

import pytest

from contracts.snapshot import config
from extraction.resource_tables import locate
from validation.units import UnitNormalizer


def band(*items):
    return "  ".join(f"{v:^15}" for v in items).rstrip()


def extract(*pages):
    return locate(list(pages), UnitNormalizer(config().domain))


CAPTION = "Table 3. Example Mineral Resource Estimate as at 7 August 2025"
HEAD = band("Category", "Tonnes (Mt)", "TREO (ppm)", "MREO (ppm)", "TREO (kt)")
DATA = band("Indicated", "20.50", "1,000", "210", "20.5")


def test_reorder_units_positions_and_same_row_values():
    page = "\n".join(
        [
            CAPTION,
            band("Category", "TREO*", "TREO - CeO2", "Tonnes", "Contained TREO"),
            band("", "(%)", "ppm", "kt", "t"),
            band("Indicated", "0.10", "650", "20,500", "20,500"),
        ]
    )
    result = extract(page)
    [row] = result.rows
    assert (row.page, row.line, row.header_page, row.category, row.status) == (
        1,
        4,
        1,
        "INDICATED",
        "MASS_PASS",
    )
    assert row.cells["treo"].value == 1000
    assert row.cells["treo_no_ce"].value == 650
    assert row.cells["contained_treo"].value == Decimal("20.5")
    mass = row.cells["tonnage"]
    assert mass.value == Decimal("20.5") and mass.unit == "Mt" and mass.raw_unit == "kt"
    assert page.splitlines()[3][mass.start : mass.end] == mass.raw == "20,500"
    assert len(row.row_sha256) == 64 and row.header_sha256 != row.row_sha256


def test_column_insertions_ratios_and_mixed_analytes():
    page = "\n".join(
        [
            CAPTION,
            band(
                "Classification",
                "Tonnes (m)",
                "NdPr/TREO %",
                "U3O8 ppm",
                "TREO %",
                "Th ppm",
                "NdPr ppm",
                "MREO ppm",
            ),
            band("Inferred", "0.70", "25", "11", "0.85", "8", "2,000", "2,100"),
        ]
    )
    [row] = extract(page).rows
    assert set(row.cells) == {"tonnage", "treo", "th", "ndpr", "mreo"}
    assert row.cells["treo"].value == 8500 and row.cells["th"].value == 8
    assert row.status == "LITERAL_ONLY"


@pytest.mark.parametrize(
    ("ore", "amount", "grade", "extra", "reason"),
    [
        ("0", "1", "1000", "800", "ZERO_TONNAGE"),
        ("10", "0", "1000", "500", "ZERO_DENOMINATOR_REVIEW"),
        ("10.201", "10", "1,000", "700", "MASS_BALANCE_ERROR"),
        ("10", "10", "1000", "1,100", "MREO_EXCEEDS_TREO"),
    ],
)
def test_mass_or_subset_conflict_quarantined(ore, amount, grade, extra, reason):
    record = extract("\n".join([CAPTION, HEAD, band("Measured", ore, grade, extra, amount)]))
    [row] = record.rows
    assert row.status == "CONFLICT" and reason in row.issues


def test_exact_tolerance_and_missing_and_summary():
    page = "\n".join([CAPTION, HEAD, band("Total", "10.20", "1,000", "-", "10")])
    [row] = extract(page).rows
    assert row.status == "MASS_PASS" and row.summary and "mreo" not in row.cells


@pytest.mark.parametrize(
    "scope",
    ["Ore Reserve", "Exploration Target", "Mineral Resource and Ore Reserves", "Assay Results"],
)
def test_non_resources_not_emitted(scope):
    assert not extract("\n".join([scope, HEAD, DATA])).rows


def test_duplicated_grade_or_unknown_scale_not_silently_selected():
    for headings in [
        ("Tonnes (Mt)", "TREO ppm", "TREO ppm"),
        ("Tonnes", "TREO ppm", "NdPr ppm"),
        ("Tonnes (Mt)", "TREO+Y2O3 ppm", "MREO ppm"),
        ("Tonnes lb", "TREO ppm", "Th ppm"),
    ]:
        page = "\n".join(
            [CAPTION, band("Category", *headings), band("Inferred", "10", "1,000", "500")]
        )
        result = extract(page)
        assert not result.rows and result.rejected


def test_multiline_grade_and_reserved_ratio():
    page = "\n".join(
        [
            CAPTION,
            band("Resource", "Million", "TREO", "TREO-", "NdPr % of"),
            band("Class", "Tonnes", "ppm", "CeO2", "TREO"),
            band("", "", "", "ppm", ""),
            band("Indicated", "8", "987", "1,000", "31.3"),
        ]
    )
    [row] = extract(page).rows
    assert row.issues == ("TREO_SEMANTIC_CONFLICT",)
    assert "ndpr" not in row.cells


def test_continuation_requires_explicit_matching_caption():
    first = "\n".join([CAPTION, HEAD, DATA])
    continuation = "Table 3 (continued)\n" + DATA.replace("Indicated", "Inferred ")
    rows = extract(first, continuation).rows
    assert [(r.header_page, r.page) for r in rows] == [(1, 1), (1, 2)]
    for page in [DATA, continuation.replace("3", "4"), "Ore Reserves\n" + continuation]:
        assert len(extract(first, page).rows) == 1


def test_multi_table_boundary_and_treo_in_notes():
    page = "\n".join([CAPTION, HEAD, DATA, "Table 4. Ore Reserves", HEAD, DATA])
    assert len(extract(page).rows) == 1
    assert not extract(
        "\n".join([CAPTION, "The TREO grade is in ppm for the reported tonnes (Mt).", DATA])
    ).rows


def test_differently_justified_table_keeps_grade_and_mass_distinct():
    page = "\n".join(
        [
            CAPTION,
            "Category             M Tonnes       % TREO       % Nd2O3+Pr6O11      TREO t",
            "Indicated                  45          1.5                 0.25     675,000",
        ]
    )
    [row] = extract(page).rows
    assert row.status == "MASS_PASS" and row.cells["treo"].value == 15000
    assert row.cells["contained_treo"].value == 675 and "ndpr" not in row.cells


def test_period_subhead_and_footnote_stop():
    page = "\n".join(
        [
            CAPTION,
            HEAD,
            "FY23 Test Mineral Resource estimate",
            DATA,
            "FY24 Test Mineral Resource estimate",
            DATA,
            "Notes: estimates are reported above cut-off.",
            DATA,
        ]
    )
    assert [r.line for r in extract(page).rows] == [4, 6]


def test_cannot_cross_realigned_continuation_or_share_of_total():
    page = "\n".join(
        [
            CAPTION,
            band("Class", "MILLION", "TREO", "Pr6O11", ""),
            band("", "TONNES", "ppm", "ppm", "% TREO"),
            band("Indicated", "5.0", "200", "31", "15.5"),
        ]
    )
    [row] = extract(page).rows
    assert set(row.cells) == {"treo", "tonnage", "pr6o11"}
    assert row.cells["treo"].value == 200
    assert not extract(CAPTION + "\n" + HEAD + "\n" + DATA.replace("20.50", "-20.5")).rows


def test_split_oxide_basket_and_unreported_ore_scale_are_not_treo():
    page = "\n".join(
        [
            CAPTION,
            band("Class", "Tonnes", "TREO +", "MREO"),
            band("", "Mt", "Y2O3", "ppm"),
            band("", "", "ppm", ""),
            band("Indicated", "1", "800", "300"),
        ]
    )
    assert not extract(page).rows


def test_total_grade_and_explicit_percentage_of_treo_not_interchangeable():
    page = "\n".join(
        [
            CAPTION,
            band("Class", "Million Tonnes", "%TREO", "TREO Tonnes", "MREO", "NdPr"),
            band("", "", "", "", "%TREO", "% of TREO"),
            band("Indicated", "20", "0.8", "160,000", "28.8", "24.6"),
        ]
    )
    [row] = extract(page).rows
    assert row.status == "MASS_PASS"
    assert row.cells["mreo_share_pct"].value == Decimal("28.8")
    assert row.cells["ndpr_share_pct"].unit == "% TREO"
    assert not {"mreo", "ndpr"} & row.cells.keys()


def test_ore_unit_cannot_be_inferred_from_modified_total():
    for word in ["TREO plus Y2O3", "TREO-Y2O3", "TREO+Y2O3", "recoverable TREO", "TREO equivalent"]:
        page = "\n".join(
            [
                CAPTION,
                band("Category", "Tonnes Mt", word),
                band("", "", "ppm"),
                band("Measured", "20", "1,000"),
            ]
        )
        assert not extract(page).rows


def test_conflicting_subgroup_not_a_primary_ore_grade():
    page = "\n".join(
        [
            CAPTION,
            band("Category", "Tonnes Mt", "TREO %", "MREO % TREO"),
            band("Measured", "20", "1", "105"),
        ]
    )
    [row] = extract(page).rows
    assert "RATIO_OUT_OF_RANGE" in row.issues


def test_sequential_oxide_block_cannot_inherit_tonnage_header():
    page = "\n".join(
        [
            CAPTION,
            HEAD,
            DATA,
            band("", "Tb4O7", "U3O8", "ThO2", "Y2O3"),
            band("", "ppm", "ppm", "ppm", "ppm"),
            DATA,
        ]
    )
    assert [r.line for r in extract(page).rows] == [3]


def test_parallel_rows_and_shadow_columns_are_rejected():
    page = "\n".join([CAPTION, HEAD, DATA + "    " + DATA])
    result = extract(page)
    assert not result.rows and result.rejected[0].reason == "MULTIPLE_LABELS"


def test_no_reuse_across_new_nonresource_section_or_unaligned_extra_basket():
    page = "\n".join([CAPTION, HEAD, DATA, "Table 9 Other metrics", DATA])
    assert len(extract(page).rows) == 1
    page = "\n".join(
        [
            CAPTION,
            band("Category", "Tonnes (Mt)", "TREO +", "MREO"),
            band("", "", "Y2O3 ppm", "ppm"),
            band("Indicated", "5", "500", "120"),
        ]
    )
    assert not extract(page).rows
