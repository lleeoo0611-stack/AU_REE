"""Synthetic resource grids, page text and independent release checks."""

from dataclasses import replace

import pytest

from domain.basis import resolve_basis
from domain.headers import grid_field, header_field, research_column
from extraction.llm_mapper import grid_record
from test_disclosures import inspect
from test_row_evidence import TITLE, Cached, band, read
from test_table_semantics import HEAD, table

NON_TOTAL = (
    "soluble",
    "water-soluble",
    "exchangeable",
    "ion exchangeable",
    "leachable",
    "ammonium sulfate extractable",
    "ammonium sulphate extracted",
    "(NH₄)₂SO₄ extractable",
    "weak acid soluble",
    "partial digestion",
    "recoverable",
)


@pytest.mark.parametrize("description", NON_TOTAL)
@pytest.mark.parametrize("contained", [True, False])
def test_partial_extraction_never_upgraded_by_mass_or_missing_amount(description, contained):
    note = f"TREO is defined as {description} TREO."
    h = HEAD + (("Contained TREO (kt)",) if contained else ())
    row = ("Measured", "2", "500") + (("1",) if contained else ())
    text = "\n".join((TITLE, band(*h), band(*row), note))
    grid = replace(table(h, [row], title=TITLE), notes=(note,))
    for reader in [None, Cached(grid)]:
        result = read(text, reader=reader)
        assert result.rows
        assert all(r.level not in ("A", "B") for r in result.rows)
    with pytest.raises(ValueError, match="SEMANTIC_BASIS_CONFLICT"):
        grid_record(grid, 1, "TREO")
    assert not resolve_basis("TREO", tuple(text.splitlines())).usable


@pytest.mark.parametrize("contained", [True, False])
def test_explicit_total_digest_keeps_existing_positive_evidence(contained):
    note = "TREO is defined as total digestion TREO."
    h = HEAD + (("Contained TREO (kt)",) if contained else ())
    row = ("Measured", "2", "500") + (("1",) if contained else ())
    text = "\n".join((TITLE, band(*h), band(*row), note))
    grid = replace(table(h, [row], title=TITLE), notes=(note,))
    assert grid_record(grid, 1, "TREO")[1] == "Measured"
    assert [r.level for r in read(text).rows] == ["A" if contained else "C"]
    assert [r.level for r in read(text, reader=Cached(grid)).rows] == ["A" if contained else "B"]


def test_distinguish_sample_from_method_and_measured_quantity():
    whole = resolve_basis("TREO ppm", ("TREO is determined by total digestion.",))
    assert whole.usable and whole.method == "TOTAL_DIGESTION" and whole.material == "WHOLE_ORE"
    assert resolve_basis("TREO ppm").method == "UNSPECIFIED"
    salt = resolve_basis("TREO ppm", ("Ammonium sulphate extractable TREO.",))
    assert not salt.usable and salt.method == "SALT_EXTRACTION"
    assert salt.measurement == "EXTRACTABLE" and salt.material == "WHOLE_ORE"
    assert not resolve_basis("TREO* ppm", ("* Total rare earth oxides, exchangeable",)).usable
    assert not resolve_basis(
        "TREO ppm", ("TREO determined by an unspecified extraction method",)
    ).usable
    assert resolve_basis("TREO ppm", ("Separate copper leach test on a different sample",)).usable


@pytest.mark.parametrize(
    ("header", "role"),
    [
        ("Oxide total grade (ppm) | Total REO", "treo_ppm"),
        ("Grade | Total rare earth oxides | %", "treo_ppm"),
        ("Contained material | TREO | t", "contained_treo_kt"),
        ("Oxide content (tonnes) | Total REO", "contained_treo_kt"),
        ("Containing grade | TREO | t", None),
        ("Total REO | ppm", None),
        ("Grade | MREO | % TREO", None),
        ("Oxide grade (ppm) | Total REO / HM", None),
        ("Soluble | Grade | TREO ppm", None),
        ("Previous | TREO ppm", None),
        ("Grade | TREO | (ppm) | %", None),
        ("Oxide content (tonnes) | Total REO (ppm)", None),
    ],
)
def test_qualified_header_roles_never_drop_a_dangerous_parent(header, role):
    assert grid_field(header, "TREO") == role
    if role:
        assert header_field(header, "TREO") == role
        assert research_column(header)[0] == role.rsplit("_", 1)[0]


def test_layered_headers_reordered_and_total_reo_requires_a_definition():
    h = (
        "Oxide content (tonnes) | Total REO",
        "Class",
        "Oxide total grade (ppm) | Total REO",
        "Mass | Mt",
    )
    grid = table(h, [("1000", "Measured", "500", "2")])
    assert all(r.level not in ("A", "B") for r in inspect(grid))
    with pytest.raises(ValueError):
        grid_record(grid, 1, "TREO")
    grid = replace(grid, notes=("TREO means total rare earth oxides (Total REO).",))
    (r,) = inspect(grid)
    assert r.level == "A" and r.reported_raw == "1000" and r.treo.raw_value == "500"
    assert grid_record(grid, 1, "TREO")[1] == "Measured"
    bad = replace(grid, notes=("Total REO is soluble TREO excluding CeO2.",))
    assert all(r.level not in ("A", "B") for r in inspect(bad))


@pytest.mark.parametrize(
    "title",
    [
        "Table B: Estimated rare earth resources at Alpha",
        "Table 4 – Rare earth mineral resource statement",
        "Table C: JORC 2012 rare earth resources",
    ],
)
def test_bounded_resource_captions_and_aggregate_classes(title):
    grid = table(
        HEAD,
        [("Measured", "2", "500"), ("Indicated", "1", "420"), ("Meas + Ind", "3", "473")],
        title=title,
    )
    a, b, c = inspect(grid)
    assert a.level == b.level == "B"
    assert c.row_type in {"SUBTOTAL", "COMBINED_CATEGORY"} and c.level == "C"


@pytest.mark.parametrize(
    "caption",
    [
        "Ore reserves",
        "Exploration target",
        "Peer comparison",
        "Prior",
        "Historical",
        "Previous year",
    ],
)
def test_qualified_caption_never_makes_a_current_estimate(caption):
    title = f"{caption} – Rare earth mineral resource estimate"
    (r,) = inspect(table(HEAD, [("Indicated", "2", "500")], title=title))
    assert r.level not in ("A", "B")


def test_current_and_previous_row_bands_are_not_pooled():
    grid = table(
        ("Period", *HEAD),
        [("Current", "Measured", "2", "500"), ("Previous", "Measured", "1", "490")],
    )
    current, prior = inspect(grid)
    assert current.level == "B" and prior.level == "C" and "HISTORICAL" in prior.reasons
    mixed = table(
        ("Current | Tonnes Mt", "Class", "Previous | TREO ppm"), [("2", "Measured", "500")]
    )
    assert not any(r.level in ("A", "B") for r in inspect(mixed))


def test_side_by_side_scopes_pair_within_parent_only():
    from test_table_semantics import read as interpret

    h = (
        "Class",
        "Previous | TREO ppm",
        "Current | Tonnes Mt",
        "Previous | Tonnes Mt",
        "Current | TREO ppm",
    )
    grid = table(h, [("Inferred", "420", "8", "7", "480")])
    pair = interpret(grid)
    assert {(d.context.period, d.ore.raw_value, d.treo.raw_value) for d in pair} == {
        (("Previous",), "7", "420"),
        (("Current",), "8", "480"),
    }
    assert {d.context.scenario for d in pair} == {"HISTORICAL", "PERIOD"}
    assert all(not d.publishable for d in pair)
    # If one arm loses its grade, no other period can lend a substitute.
    broken = table(h[:-1], [("Inferred", "420", "8", "7")])
    assert not any(d.ore and d.ore.raw_value == "8" for d in interpret(broken))


def test_lettered_continuation_needs_the_same_table_and_no_project_switch():
    from test_row_evidence import SAMPLE, A

    start = SAMPLE.replace("Table 1", "Table B")
    end = "Table B (continued)\n" + band("Inferred", "2", "500", "1")
    follow = [r for r in read(start, end).rows if r.page == 2]
    assert len(follow) == 1 and follow[0].project_id == str(A)
    for changed in (end.replace("Table B", "Table D"), "Beta Project\n" + end):
        assert not any(r.level in ("A", "B") for r in read(start, changed).rows if r.page == 2)


def test_section_boundary_and_different_table_letters_block_stale_attribution():
    from test_row_evidence import SAMPLE

    start = "Alpha Project\n" + SAMPLE.replace("Alpha ", "").replace("Table 1", "Table A")
    second = SAMPLE.replace("Alpha ", "").replace("Table 1", "Table B")
    assert read(start + "\n" + second).rows[-1].level == "C"
    grid = table(
        ("Project", *HEAD), [("Alpha", "Inferred", "3", "200"), ("Beta", "Inferred", "4", "300")]
    )
    rows = read("Alpha Inferred 3 200\nBeta Inferred 4 300", reader=Cached(grid)).rows
    assert len({r.project_id for r in rows if r.assignment == "ROW"}) == 2


def test_assay_note_does_not_cross_into_another_table():
    from test_row_evidence import SAMPLE

    note = "TREO is soluble TREO."
    x = read(SAMPLE + "\nTable 2: Beta Mineral Resources\n" + note)
    assert x.rows[0].level == "A"
    y = read(SAMPLE + "\n" + note + "\nTable 2: Beta Mineral Resources")
    assert y.rows[0].level not in ("A", "B")


def test_scan_and_single_panel_ocr_cannot_clear_soluble_treo():
    from extraction.native_resources import scan
    from extraction.ocr_router import Word
    from extraction.source_rows import ocr_rows
    from extraction.table_parser import Box
    from test_row_evidence import SAMPLE

    obs = scan(SAMPLE + "\nExchangeable TREO only.")
    assert obs and all(r.status() == "BASIS_CONFLICT" for r in obs)
    words = tuple(
        Word(s, 0.99, Box(x, y, x + 14, y + 8))
        for s, x, y in [
            ("TREO", 5, 10),
            ("Tonnes", 140, 10),
            ("Category", 80, 10),
            ("Mt", 140, 21),
            ("ppm", 5, 21),
            ("Indicated", 80, 36),
            ("1,200", 5, 36),
            ("100", 140, 36),
            ("Water soluble", 0, 60),
            ("TREO", 42, 60),
        ]
    )
    with pytest.raises(ValueError, match="SEMANTIC_BASIS_CONFLICT"):
        ocr_rows(words)


def test_ocr_assay_qualifier_vetoes_structured_reading():
    from extraction.ocr_router import Word
    from extraction.table_parser import Box
    from extraction.table_semantics import interpret
    from test_layout_recovery import layout, run
    from test_table_semantics import UNITS

    words = tuple(
        Word(s, 0.99, Box(x, y, x + 30, y + 10))
        for s, x, y in [
            ("Mineral Resource Estimate", 0, 2),
            ("TREO", 42, 20),
            ("Tonnes", 84, 20),
            ("ppm", 42, 31),
            ("Mt", 84, 31),
            ("Indicated", 0, 46),
            ("1,230", 42, 46),
            ("2", 84, 46),
            ("Soluble", 0, 60),
            ("TREO only", 42, 60),
        ]
    )
    text = "Indicated 1,230 2"
    r = run(text, layout(), words)
    [d] = interpret(r, [text], UNITS, ocr={1: words})
    assert d.status != "READING" and "UNRESOLVED_GRADE_NOTE" in d.reasons


def test_past_and_mixed_periods_do_not_enter_current_mapper():
    grid = table(
        ("Period", *HEAD),
        [("Current", "Measured", "2", "500"), ("Previous", "Measured", "1", "490")],
    )
    assert grid_record(grid, 1, "TREO")[1] == "Measured"
    with pytest.raises(ValueError, match="PERIOD"):
        grid_record(grid, 2, "TREO")


@pytest.mark.parametrize("header", ["Grade | TREO | t", "Contained TREO ppm", "TREO | Grade (kt)"])
def test_grade_and_mass_parent_cannot_change_quantity(header):
    assert grid_field(header, "TREO") is None


def test_unknown_assay_and_mixed_method_are_isolated():
    for phrase in [
        "TREO assay method unknown",
        "TREO derived by unspecified digestion",
        "TREO soluble and total digestion grades",
    ]:
        value = resolve_basis("TREO ppm", (phrase,))
        assert not value.usable and value.measurement == "UNKNOWN"


def test_ambiguous_oxide_amount_cannot_confirm_plain_treo():
    h = ("Class", "Tonnes Mt", "TREO ppm", "Oxide content (tonnes) | Total REO")
    grid = table(h, [("Measured", "2", "500", "1000")])
    (row,) = inspect(grid)
    assert row.level not in ("A", "B") and "UNRESOLVED_CONTAINED_HEADER" in row.reasons
    with pytest.raises(ValueError, match="SEMANTIC_BASIS_CONFLICT"):
        grid_record(grid, 1, "TREO")
