"""Synthetic multi-parser research evidence. No real PDF, external engine or network."""

from dataclasses import asdict, replace

import pytest

from contracts.snapshot import config
from extraction.layout_quality import route
from extraction.ocr_router import Word
from extraction.resource_tables import locate
from extraction.table_parser import Box, Cell, Page, Table, parse_layout
from extraction.table_regions import recover
from validation.units import UnitNormalizer

DIGEST = "e" * 64
TEXT = """Mineral Resource Estimate
Category       Tonnes (Mt)       TREO (ppm)
Measured           2                1000"""
OTHER = "ordinary operational disclosure with no scheduled resource release " * 3


def grid(ref="a", top=20, *, tonnage="2", grade="1000"):
    headers = ("Class", "Tonnes (Mt)", "TREO (ppm)")
    cells = tuple(
        Cell(
            r,
            r + 1,
            c,
            c + 1,
            text,
            r == 0,
            Box(c * 100, top + 20 * r, c * 100 + 80, top + 20 * r + 12),
        )
        for r, values in enumerate((headers, ("Measured", tonnage, grade)))
        for c, text in enumerate(values)
    )
    return Table(
        1, ref, Box(0, top, 290, top + 40), ("Resources",), ("cut-off",), cells, headers, ref, None
    )


def layout(*tables):
    return Page(1, 500, 700, (), (), tuple(tables), None)


def run(text, page, words=()):
    primary = locate([text], UnitNormalizer(config().domain))
    return recover(DIGEST, [text], primary.rows, {1: page}, {1: words}, {})


def test_routes_context_uncertain_sections_and_images_without_labels():
    plan = route(
        [
            OTHER,
            OTHER,
            TEXT,
            OTHER,
            OTHER,
            "",
            OTHER,
            OTHER + " Section 3 Estimation",
            OTHER,
            OTHER + " �",
        ]
    )
    assert list(plan) == [2, 3, 4, 6, 7, 8, 9, 10]
    assert "ADJACENT" in plan[2] and "LOW_TEXT" in plan[6]
    assert "GARBLED" in plan[10] and "SECTION" in plan[8]
    assert route([OTHER]) == {}
    assert "RESOURCE" in route([OTHER + " Mineral Resource estimate 15 Mt"])[1]
    assert "SECTION" in route([OTHER + " Section 4 Reporting of Ore Reserves"])[1]


def test_blend_preserves_native_evidence_and_never_publishes():
    result = run(TEXT, layout(grid()))
    [candidate] = result.candidates
    assert result.sha256 == DIGEST and candidate.page == 1 and candidate.line == 3
    assert {r.engine for r in candidate.evidence} == {"POPPLER", "DOCLING"}
    assert candidate.tonnage == "2" and candidate.treo == "1000"
    assert candidate.evidence[0].ore.start == TEXT.splitlines()[2].index("2")
    assert not result.publishable
    assert len(result.regions) == 1
    assert asdict(result)["regions"][0]["notes"] == ("cut-off",)


def test_multiple_tables_preserve_failures_and_distinct_occurrences():
    bad = grid("empty", 95, tonnage="???")
    page = layout(grid("first"), bad, grid("last", 180))
    result = run(TEXT + "\n" + TEXT, page)
    assert len(result.candidates) == 2
    assert len({c.line for c in result.candidates}) == 2
    assert any(x.ref == "empty" and x.row == 1 for x in result.issues)
    assert not result.publishable
    assert {t.ref for t in result.regions} == {"first", "last", "empty"}


def test_inline_pairs_keep_separate_char_spans_not_grade_combinations():
    line = "Domain A    1.40 Mt at 7.0% TREO   0.55 Mt at 6.2% TREO"
    page = "Mineral Resource\nDomain    Indicated   Inferred\n" + line
    result = run(page, layout())
    assert [(r.tonnage, r.treo) for r in result.candidates] == [("1.40", "7.0"), ("0.55", "6.2")]
    for c in result.candidates:
        (evidence,) = c.evidence
        assert line[evidence.ore.start : evidence.ore.end] == c.tonnage
        assert line[evidence.grade.start : evidence.grade.end] == c.treo
    assert not run("Narrative 3 Mt at 4% TREO", layout()).candidates


def test_numeric_disagreement_survives_for_quarantine():
    result = run(TEXT, layout(grid(grade="9000")))
    assert any(x.code == "VALUE_CONFLICT" for x in result.issues)
    assert {r.grade.raw for c in result.candidates for r in c.evidence} == {"1000", "9000"}
    assert all(c.conflict for c in result.candidates)
    assert not result.publishable


def test_ocr_handles_extra_region_on_native_page_and_low_confidence():
    def words(y, grade):
        return tuple(
            Word(text, 0.98, Box(i * 100, y + 20 * j, i * 100 + 75, y + 20 * j + 10))
            for j, values in enumerate(
                (("Category", "Tonnes (Mt)", "TREO ppm"), ("Inferred", "7", grade))
            )
            for i, text in enumerate(values)
        )

    result = run(TEXT, layout(grid()), words(100, "300") + words(200, "400"))
    assert {c.treo for c in result.candidates} == {"1000", "300", "400"}
    assert all(c.evidence[0].grade.box for c in result.candidates if c.tonnage == "7")
    weak = words(100, "300")
    result = run(TEXT, layout(grid()), weak[:-1] + (replace(weak[-1], confidence=0.15),))
    assert [c.treo for c in result.candidates] == ["1000"]
    assert result.issues


def test_reordered_columns_deducted_cerium_excluded_and_spans_preserved():
    base = grid()
    headers = ("TREO - CeO2 ppm", "TREO ppm", "Tonnes (kt)")
    table = replace(
        base,
        headers=headers,
        cells=tuple(
            replace(c, text=headers[c.col] if c.header else ("123", "222", "4")[c.col])
            for c in base.cells
        ),
    )
    [pair] = run("Mineral Resource\n123 222 4", layout(table)).candidates
    assert (pair.tonnage, pair.treo) == ("4", "222")
    merged = replace(table, cells=table.cells[:-1] + (replace(table.cells[-1], end_row=3),))
    rejected = run("Mineral Resource\n123 222 4", layout(merged))
    assert not rejected.candidates and rejected.issues


def test_docling_optional_roles_survive_conversion():
    from test_layout import sample

    d = sample()
    raw = d["tables"][0]["data"]["table_cells"][-1]
    raw.update(row_header=True, row_section=True)
    cell = parse_layout(d)[0].tables[0].cells[-1]
    assert cell.row_header and cell.row_section
    assert not parse_layout(sample())[0].tables[0].cells[-1].row_section


@pytest.mark.parametrize("bad", ["", "e" * 63, "a" * 65])
def test_source_identity_required(bad):
    with pytest.raises(ValueError):
        recover(bad, [TEXT], [], {1: layout()}, {}, {})


def test_stage_cache_binds_page_assets_and_words(tmp_path):
    import json

    from extraction.document_layout import LayoutCache
    from test_layout import sample

    source = sample()
    source["pages"].pop("2")
    source["tables"].pop()
    source["texts"] = source["texts"][:2]
    source["origin"] = {"binary_hash": int(DIGEST[-16:], 16)}
    source["au_ree_grade"] = "poor"
    cache = LayoutCache(tmp_path)
    with pytest.raises(FileNotFoundError):
        cache.page(DIGEST, 1)
    with pytest.raises(ValueError):
        cache.save_page(DIGEST, 2, source, ())
    cache.save_page(DIGEST, 1, source, ())
    pg = cache.page(DIGEST, 1)
    assert pg.grade == "poor" and pg.page.number == 1
    with pytest.raises(FileExistsError):
        cache.save_page(DIGEST, 1, source, ())
    words = (Word("TREO", 0.9, Box(1, 2, 3, 4)),)
    cache.save_words(DIGEST, 1, pg.checksum, words)
    assert cache.words(DIGEST, 1, pg.checksum) == words
    with pytest.raises(ValueError):
        cache.words(DIGEST, 1, "f" * 64)
    for path in tmp_path.rglob("*.json"):
        record = json.loads(path.read_bytes())
        record["payload"] = {}
        path.write_text(json.dumps(record))
    with pytest.raises(ValueError):
        cache.page(DIGEST, 1)
    with pytest.raises(ValueError):
        cache.words(DIGEST, 1, pg.checksum)


def test_bad_page_falls_back_to_ocr_once_and_replays_without_a_model(tmp_path, monkeypatch):
    from hashlib import sha256

    from extraction import document_layout
    from extraction.docling_parser import IncompleteLayout

    class Parser:
        def __init__(self, assets):
            pass

        def convert(self, data, pages):
            raise IncompleteLayout("conversion failure")

    called = []

    class Reader:
        def __init__(self, assets):
            pass

        def read(self, data, n):
            called.append(n)
            return []

    monkeypatch.setattr(document_layout, "DoclingParser", Parser)
    monkeypatch.setattr(document_layout, "PaddleReader", Reader)
    digest = sha256(b"fixture").hexdigest()
    args = (b"fixture", digest, [TEXT], [])
    result = document_layout.LayoutReader(tmp_path, tmp_path).analyze(*args)
    assert result.pages[1].ocr_reasons == ("LAYOUT_FAILED",)
    assert {i.code for i in result.recovery.issues} == {"EMPTY_OCR", "LAYOUT_FAILED"}
    assert not result.recovery.publishable
    assert document_layout.LayoutReader(tmp_path).analyze(*args) == result
    assert called == [1]


def test_conflicts_schedule_ocr_and_remain_quarantined(tmp_path, monkeypatch):
    from hashlib import sha256

    from extraction.document_layout import ConvertedPage, LayoutReader

    reader = LayoutReader(tmp_path)
    monkeypatch.setattr(
        reader, "_page", lambda *_: ConvertedPage(layout(grid(grade="1111")), "b" * 64, "excellent")
    )
    called = []
    monkeypatch.setattr(reader, "_words", lambda *a: called.append(a[2]) or ())
    digest = sha256(b"x").hexdigest()
    primary = locate([TEXT], UnitNormalizer(config().domain)).rows
    result = reader.analyze(b"x", digest, [TEXT], primary)
    assert "VALUE_CONFLICT" in result.pages[1].ocr_reasons
    assert called == [1]
    assert result.recovery.candidates[0].conflict


def test_repeated_captions_avoid_ambiguous_region_overrides():
    t = grid()
    h = tuple("Mineral Resource Estimate | " + k for k in t.headers)
    result = run(TEXT, layout(replace(t, headers=h)))
    assert len(result.candidates) == 1
    assert result.candidates[0].evidence[-1].ore.header == h[1]


def test_ocr_duplicate_blends_by_physical_position_without_text_layer():
    words = tuple(Word(c.text, 0.96, c.box) for c in grid().cells)
    result = run("", layout(grid()), words)
    [candidate] = result.candidates
    assert candidate.line is None
    assert {w.engine for w in candidate.evidence} == {"DOCLING", "OCR"}
    assert not candidate.conflict


def test_same_page_table_roles_cannot_turn_a_reserve_into_a_resource():
    t = grid()
    cells = tuple(replace(c, text="Probable") if c.text == "Measured" else c for c in t.cells)
    result = run("Ore Reserve", layout(replace(t, cells=cells)))
    assert not result.candidates
    assert any(i.code == "RESERVE_CONTEXT" for i in result.issues)


def test_identical_local_references_do_not_lose_cross_page_header_origin():
    t = grid()
    a = layout(t)
    continuation = replace(
        t, page=2, headers=("", "", ""), captions=("Resources continued",), cells=t.cells[3:]
    )
    b = replace(layout(continuation), number=2)
    result = recover(DIGEST, [TEXT, TEXT], [], {1: a, 2: b}, {}, {})
    assert [c.page for c in result.candidates] == [1, 2]
    assert result.regions[1].header_page == 1
    assert result.regions[1].page == 2
    assert result.regions[1].ref == result.regions[0].ref
    gap = replace(b, number=3, tables=(replace(continuation, page=3),))
    broken = recover(DIGEST, [TEXT, "", TEXT], [], {1: a, 3: gap}, {}, {})
    assert [c.page for c in broken.candidates] == [1]
    assert any(i.page == 3 for i in broken.issues)


def test_coincident_duplicate_grid_witnesses_are_not_new_occurrences():
    t = grid()
    result = run(TEXT, layout(t, replace(t, ref="duplicate")))
    assert len(result.candidates) == 1
    assert len(result.candidates[0].evidence) == 3
    assert any(i.code == "DUPLICATE_REGION" for i in result.issues)


def test_two_equal_compound_pairs_on_one_line_keep_distinct_source_cells():
    line = "Domain A    1.40 Mt at 7.0% TREO   1.40 Mt at 7.0% TREO"
    text = "Mineral Resource\nDomain    Indicated   Inferred\n" + line
    t = grid()
    body = tuple(replace(c, text="1.40 Mt at 7.0% TREO") for c in t.cells[4:])
    t = replace(t, cells=body, headers=("Domain", "Indicated", "Inferred"))
    result = run(text, layout(t))
    assert len(result.candidates) == 2
    assert all(len(c.evidence) == 2 for c in result.candidates)
    assert result.candidates[0].evidence[1].ore.col == 1
    assert result.candidates[1].evidence[1].ore.col == 2


def test_no_double_credit_for_overlapping_numeric_cells_in_one_region():
    t = grid()
    overlap = replace(t.cells[-2], end_col=3)
    double = replace(t, cells=(*t.cells[:-2], overlap, *t.cells[-2:]))
    result = run(TEXT, layout(double))
    assert len(result.candidates) == 1
    assert len(result.candidates[0].evidence) == 1
    assert result.issues


def test_same_digits_different_scales_are_not_corroboration():
    t = grid()
    mixed = replace(t, headers=("Class", "Tonnes (kt)", "TREO (%)"))
    result = run(TEXT, layout(mixed))
    [candidate] = result.candidates
    assert candidate.conflict
    assert any(i.code == "UNIT_CONFLICT" for i in result.issues)


def test_no_header_alias_removes_chemical_basis():
    base = grid()
    h = tuple("Mineral Resource TREO excluding CeO2 | " + k for k in base.headers)
    result = run("Mineral Resource\nMeasured 2 1000", layout(replace(base, headers=h)))
    assert not result.candidates and result.issues


def test_retains_reading_order_and_separates_furniture():
    from test_layout import sample

    doc = sample()
    doc["body"] = {"children": [{"$ref": "#/groups/0"}]}
    doc["groups"] = [
        {"self_ref": "#/groups/0", "children": [{"$ref": "#/tables/0"}, {"$ref": "#/texts/0"}]}
    ]
    doc["furniture"] = {"children": [{"$ref": "#/texts/1"}]}
    page = parse_layout(doc)[0]
    assert page.body_order == ("#/tables/0", "#/texts/0")
    assert page.furniture == ("#/texts/1",)
    assert page.tables[0].notes == ("* Cut-off 400 ppm",)


def test_tampered_native_anchor_is_never_counted_as_source_evidence():
    native = locate([TEXT], UnitNormalizer(config().domain)).rows
    with pytest.raises(ValueError, match="source span"):
        recover(DIGEST, [TEXT.replace("1000", "2222")], native, {}, {}, {})
    with pytest.raises(ValueError, match="source span"):
        recover(DIGEST, [TEXT], [replace(native[0], line=30)], {}, {}, {})


def test_empty_table_stays_flagged_when_ocr_finds_other_words():
    from extraction.layout_quality import ocr_triggers

    empty = replace(grid(), cells=(), headers=("",))
    page = layout(empty)
    assert "MISSING_TABLE" in ocr_triggers(page, (), "excellent")
    result = run("Mineral Resources", page, (Word("Commentary", 0.95, Box(0, 0, 80, 20)),))
    assert not result.candidates
    assert any(i.code == "EMPTY_GRID" for i in result.issues)


def test_compound_ocr_witnesses_are_grounded_once_with_labels_above():
    text = "Mineral Resource\nDomain  Indicated   Inferred\nA  1.40 Mt at 7.0% TREO   2.60 Mt at 8.0% TREO"
    t = grid()
    phrases = ("1.40 Mt at 7.0% TREO", "2.60 Mt at 8.0% TREO")
    cells = tuple(replace(c, text=s) for c, s in zip(t.cells[4:], phrases, strict=True))
    doc = replace(t, cells=cells, headers=("Domain", "Indicated", "Inferred"))
    words = (
        Word("Indicated", 0.96, Box(100, 20, 135, 32)),
        Word("Inferred", 0.95, Box(200, 20, 240, 32)),
        Word(phrases[0], 0.99, Box(101, 40, 182, 52)),
        Word(phrases[1], 0.97, Box(202, 40, 281, 52)),
    )
    result = run(text, layout(doc), words)
    assert len(result.candidates) == 2
    assert all(
        [w.engine for w in c.evidence] == ["POPPLER", "DOCLING", "OCR"] for c in result.candidates
    )
    assert result.verified_spans == 12
    assert not run("", layout(), words[2:]).candidates
    assert run("", layout(), words[2:]).issues
