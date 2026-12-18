"""Synthetic page-local evidence. No text, numbers or identities from the archive."""

import json
from dataclasses import replace
from hashlib import sha256

import pytest

from extraction.ocr_router import Word
from extraction.table_evidence import table_inputs
from extraction.table_parser import Block, Box, Cell, Page, Table

SOURCE = sha256(b"synthetic input").hexdigest()
BOX = Box(0, 0, 200, 300)


def cell(row, col, text, *, header=False, span=1, section=False):
    return Cell(row, row + 1, col, col + span, text, header, None, row_section=section)


def grid():
    return Table(
        1,
        "grid",
        BOX,
        ("Table A. Mineral resources at a combined cut-off",),
        ("Cut-off uses TREO + Sc2O3. Grade is whole ore.",),
        (
            cell(0, 0, "Category", header=True),
            cell(0, 1, "Assay", header=True, span=2),
            cell(0, 3, "Dry material", header=True),
            cell(1, 1, "TREO (ppm)", header=True),
            cell(1, 2, "Sc2O3 (ppm)", header=True),
            cell(1, 3, "kt", header=True),
            cell(2, 0, "Indicated"),
            cell(2, 1, "810.00"),
            cell(2, 2, "12"),
            cell(2, 3, "2,001"),
            cell(3, 0, "Inferred"),
            cell(3, 1, "930"),
            cell(3, 2, "19"),
            cell(3, 3, "3,001"),
        ),
        ("Category", "Assay | TREO (ppm)", "Assay | Sc2O3 (ppm)", "Dry material | kt"),
        "grid",
        None,
        1,
    )


def page(*tables, n=1):
    blocks = (
        Block("sec", "section_header", "Example Ridge Project", BOX),
        Block("lead", "text", "New estimate for South Body dated 2031-04-02.", BOX),
        Block("foot", "text", "Ignored footer", BOX),
    )
    return Page(
        n, 200, 300, blocks, (), tables, None, ("sec", "lead", *(t.ref for t in tables)), ("foot",)
    )


def packet():
    [item] = table_inputs(SOURCE, (page(grid()),))
    return item


def test_spans_titles_context_and_confidence_are_bound_without_geometry():
    [item] = table_inputs(SOURCE, (page(grid()),), {1: (Word("witness", 0.91, BOX),)})
    payload = json.loads(item.prompt())
    assert payload["source_id"] == item.source_id
    assert "Ignored footer" not in item.prompt() and "box" not in item.prompt()
    assert "tonnage_mt" not in item.prompt() and "field_hint" not in item.prompt()
    [part] = item.parts
    assert [b.kind for b in part.context] == ["SECTION", "TEXT", "CAPTION", "FOOTNOTE", "OCR"]
    assert part.context[-1].confidence == 0.91
    assert part.cells[1].end_col == 3 and part.cells[1].col == 1
    assert part.cells[1].text == "Assay" and part.cells[1].header
    assert len(item.index()) == len(part.cells) + len(part.context)
    assert item.source_id != packet().source_id
    assert packet() == packet()


def test_changed_evidence_cannot_reuse_a_mapping():
    t = grid()
    key = packet().source_id
    for altered in (
        replace(t, captions=("Changed",)),
        replace(t, notes=()),
        replace(t, cells=(*t.cells[:-1], replace(t.cells[-1], text="301"))),
    ):
        [x] = table_inputs(SOURCE, (page(altered),))
        assert x.source_id != key
    [x] = table_inputs("b" * 64, (page(t),))
    assert x.source_id != key


def test_headerless_continuations_retain_source_and_all_local_body_ids():
    t = grid()
    next_page = replace(
        t,
        page=2,
        ref="more",
        header_page=2,
        header_source="more",
        captions=("Table A. continued",),
        notes=(),
        headers=("",) * 4,
        cells=tuple(c for c in t.cells if not c.header),
    )
    [item] = table_inputs(SOURCE, (page(t), page(next_page, n=2)))
    first, second = item.parts
    assert second.header_origin == first.id and first.page != second.page
    assert not {c.id for c in first.cells} & {c.id for c in second.cells}
    assert not any(c.header for c in second.cells)
    two = list(table_inputs(SOURCE, (page(t, replace(t, ref="other", header_source="other")),)))
    assert len(two) == 2 and two[0].source_id != two[1].source_id
    assert "Example Ridge" not in two[1].prompt()


@pytest.mark.parametrize("bad", [cell(0, 1, "copy"), cell(0, 2, "overlap"), cell(2, 4, "outside")])
def test_ambiguous_source_addresses_fail_before_any_model(bad):
    t = grid()
    with pytest.raises(ValueError):
        list(table_inputs(SOURCE, (page(replace(t, cells=t.cells + (bad,))),)))
    with pytest.raises(ValueError):
        list(table_inputs(SOURCE, (page(t, t),)))
    with pytest.raises(ValueError):
        list(table_inputs("partial", (page(t),)))
