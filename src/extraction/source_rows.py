"""Deterministic local diagnostics for simple single-row units and boxed OCR grids."""

from dataclasses import dataclass
from statistics import median

from domain.basis import resolve_basis
from domain.headers import grid_field as header_field
from domain.headers import source_units

from .llm_mapper import _UNIT, SourceCell, _category, source_number
from .llm_provider import RawValue
from .ocr_router import Word, assay_lines


def literal_values(cells: list[SourceCell], basis: str) -> list[RawValue]:
    values = []
    for cell in cells:
        field = cell.field(basis)
        if field is None:
            continue
        units = source_units(cell.header, cell.text)
        if len(units) != 1:
            raise ValueError("UNIT_ERROR")
        unit = units.pop()
        values.append(
            RawValue(
                field=field,
                header=cell.header,
                value=source_number(cell, unit),
                unit=unit,
            )
        )
    return values


@dataclass(frozen=True)
class OCRRow:
    index: int
    label: str
    cells: list[SourceCell]


def _x(w: Word) -> float:
    return (w.box.left + w.box.right) / 2


def _y(w: Word) -> float:
    return (w.box.top + w.box.bottom) / 2


def ocr_rows(words: tuple[Word, ...]) -> list[OCRRow]:
    """Single-panel fallback. Require an unambiguous header, unit band and row label."""
    good = [w for w in words if w.confidence >= 0.6 and w.box.bottom > w.box.top]
    anchors = [w for w in good if w.text.strip().casefold() in ("category", "classification")]
    if len(anchors) != 1:
        raise ValueError("REPARSE_OR_OCR")
    if not resolve_basis("TREO", tuple(assay_lines(good))).usable:
        raise ValueError("SEMANTIC_BASIS_CONFLICT")
    anchor = anchors[0]
    height = median(w.box.bottom - w.box.top for w in good)
    headers = [
        w for w in good if abs(_y(w) - _y(anchor)) <= height and header_field(w.text, "TREO")
    ]
    columns = []
    for header in headers:
        units = [
            w
            for w in good
            if abs(_x(w) - _x(header)) < height
            and 0 < _y(w) - _y(header) < 2 * height
            and _UNIT.fullmatch(w.text.strip(" ()"))
        ]
        if len(units) != 1:
            raise ValueError("UNIT_ERROR")
        columns.append((header, header.text + " " + units[0].text))
    if not columns:
        raise ValueError("REPARSE_OR_OCR")
    rows = []
    for i, label in enumerate(words):
        if label not in good or abs(_x(label) - _x(anchor)) > height or _y(label) <= _y(anchor):
            continue
        if _category(label.text) not in ("INDICATED", "MEASURED", "INFERRED"):
            continue
        band = [w for w in good if abs(_y(w) - _y(label)) <= height * 0.55]
        if any("total" in w.text.casefold() for w in band):
            continue
        cells = []
        for h, name in columns:
            hits = [w for w in band if abs(_x(w) - _x(h)) <= height]
            if len(hits) != 1:
                raise ValueError("REPARSE_OR_OCR")
            w = hits[0]
            cells.append(SourceCell(header=name, text=w.text, box=w.box, method="OCR"))
        rows.append(OCRRow(i, label.text, cells))
    return rows
