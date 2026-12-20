"""Logical locators for research. Do not persist geometry, images or OCR output."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from domain.basis import GradeBasis, resolve_table_basis
from domain.headers import grade_analyte, grid_field, source_units

from .ocr_router import Word
from .resource_tables import literal_headers
from .table_grid import NUMBER, Witness, column_roles
from .table_parser import Table


@dataclass(frozen=True)
class Anchor:
    kind: Literal["TEXT_LINE", "TABLE_CELL", "IMAGE_TABLE"]
    sha256: str
    page: int
    ref: str
    row: int
    columns: tuple[int, ...]
    fingerprint: str
    corroborated: bool = False


def fingerprint(*parts: object) -> str:
    return sha256(
        json.dumps(parts, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


def text_fingerprints(digest: str, pages: list[str]) -> set[str]:
    """Source-only locator replay. Neither a research grade nor an authorisation."""
    return {fingerprint(digest, *literal) for literal in literal_headers(pages)}


def cell_anchor(digest: str, t: Table, row: int, columns: tuple[int, ...]) -> Anchor:
    cells = sorted(
        (c.row, c.end_row, c.col, c.end_col, c.text, c.header, c.row_header, c.row_section)
        for c in t.cells
        if c.header or c.row <= row < c.end_row
    )
    key = fingerprint(
        digest,
        t.page,
        t.ref,
        row,
        columns,
        t.header_page,
        t.header_source,
        t.headers,
        t.captions,
        t.notes,
        cells,
    )
    return Anchor("TABLE_CELL", digest, t.page, t.ref, row, columns, key)


@dataclass(frozen=True)
class RawGrade:
    """A printed disclosure, never a substitute for the normalized resource grade."""

    source: Anchor
    header: str
    analyte: str
    raw: str
    unit: str | None
    basis: GradeBasis
    comparable: bool = False


def raw_grades(digest: str, t: Table) -> Iterator[RawGrade]:
    for col, header in enumerate(t.headers):
        analyte = grade_analyte(header)
        if not analyte or source_units(header) & {"t", "kt", "Mt"}:
            continue
        basis = resolve_table_basis(header, t.headers, t.captions, t.notes)
        if basis.usable:
            continue
        for c in t.cells:
            if (
                c.header
                or c.col != col
                or c.end_row != c.row + 1
                or c.end_col != col + 1
                or not re.fullmatch(rf"\s*{NUMBER}\s*%?\s*", c.text)
            ):
                continue
            units = source_units(header, c.text)
            yield RawGrade(
                cell_anchor(digest, t, c.row, (col,)),
                header,
                analyte,
                c.text,
                next(iter(units)) if len(units) == 1 else None,
                basis,
            )


def ocr_fingerprint(words: tuple[Word, ...]) -> str:
    return fingerprint([(w.text, w.confidence) for w in words])


def _amount_agrees(t: Table, row: int, band: list[Word], top: float) -> bool:
    """A partial grid cannot prove absence of a column seen in the OCR header."""
    headings = [
        v
        for v in band
        if v.box.bottom <= top
        and (
            grid_field(v.text, "TREO") == "contained_treo_kt"
            or re.search(r"\bcontained\b", v.text, re.I)
        )
    ]
    roles = column_roles(t)
    if not headings and "contained_treo_kt" not in roles:
        return True
    if len(headings) != 1 or roles.count("contained_treo_kt") != 1:
        return False
    col = roles.index("contained_treo_kt")
    if source_units(t.headers[col]) != source_units(headings[0].text):
        return False
    cells = [
        c
        for c in t.cells
        if c.row == row and c.col == col and c.end_col == col + 1 and c.end_row == row + 1
    ]
    if len(cells) != 1 or not cells[0].box:
        return False
    b = cells[0].box
    observed = [
        v.text.strip()
        for v in band
        if b.left <= (v.box.left + v.box.right) / 2 <= b.right
        and b.top <= (v.box.top + v.box.bottom) / 2 <= b.bottom
    ]
    return observed == [cells[0].text.strip()]


def image_anchor(
    digest: str,
    w: Witness,
    grid: Anchor | None,
    words: tuple[Word, ...],
    word_hash: str,
    table: Table | None,
) -> Anchor | None:
    """Require unique high-confidence source words. Never create a physical line."""
    cols = (w.ore.col, w.grade.col)
    if (
        not words
        or cols[0] is None
        or cols[1] is None
        or cols[0] == cols[1]
        or not w.ref.startswith("ocr/")
        or not w.ref[4:].isdigit()
    ):
        return None
    start = int(w.ref[4:])
    last = max(cols[0], cols[1], w.row)
    if start >= len(words) or not 0 <= w.row <= last < len(words):
        return None
    if not re.fullmatch(r"(?:measured|indicated|inferred)", w.label.strip(), re.I):
        return None
    # Word IDs are local input indices, not necessarily in reading order.
    origin = words[start].box.top
    bottom = max(words[k].box.bottom for k in (cols[0], cols[1]))
    band = [v for v in words if origin <= v.box.top < bottom]
    if not band or any(v.confidence < 0.9 for v in band):
        return None
    if sum(v.text == w.label for v in band if v.box.bottom > words[cols[0]].box.top) != 1:
        return None
    if grid and (not table or not _amount_agrees(table, grid.row, band, words[cols[0]].box.top)):
        return None
    key = fingerprint(
        digest, w.page, w.ref, w.row, cols, word_hash, grid.fingerprint if grid else None
    )
    if grid:
        return Anchor(
            "IMAGE_TABLE", digest, w.page, grid.ref, grid.row, grid.columns, key, corroborated=True
        )
    return Anchor("IMAGE_TABLE", digest, w.page, w.ref, w.row, (cols[0], cols[1]), key)
