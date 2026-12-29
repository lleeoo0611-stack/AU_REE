"""Immutable model inputs, scoped to one rebuilt table. No geometry or value imputation."""

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass, replace
from functools import cached_property

from domain.headers import research_column, source_units

from .logical_evidence import fingerprint
from .ocr_router import Word
from .table_grid import CLASS_HEADER, NUMBER
from .table_parser import Page, Table, rebuild


@dataclass(frozen=True)
class Passage:
    id: str
    kind: str
    text: str
    confidence: float | None = None


@dataclass(frozen=True)
class GridCell:
    id: str
    row_id: str
    row: int
    end_row: int
    col: int
    end_col: int
    text: str
    header: bool
    row_header: bool
    row_section: bool


def _unmarked_header(cells: tuple[GridCell, ...]) -> tuple[GridCell, ...]:
    """Only a flat, unique heading with corresponding, unit-compatible detail cells."""
    rows: dict[int, dict[int, GridCell]] = {}
    for c in cells:
        rows.setdefault(c.row, {})[c.col] = c
    if len(rows) < 2:
        return cells
    first = min(rows)
    band = rows[first]
    if any(
        c.end_row != first + 1 or c.end_col != c.col + 1 or c.row_section for c in band.values()
    ):
        return cells
    roles = {i: research_column(c.text) for i, c in band.items()}
    classes = [i for i, c in band.items() if CLASS_HEADER.search(c.text)]
    mass = [i for i, role in roles.items() if role and role[0] == "tonnage"]
    grade = [i for i, role in roles.items() if role and role[0] == "treo"]
    if len(classes) != 1 or len(mass) != 1 or len(grade) != 1:
        return cells
    supported = False
    for row, body in rows.items():
        if row == first:
            continue
        if any(research_column(c.text) or CLASS_HEADER.search(c.text) for c in body.values()):
            return cells
        label = body.get(classes[0])
        if not label or not re.fullmatch(r"Measured|Indicated|Inferred", label.text.strip(), re.I):
            continue
        for i in (mass[0], grade[0]):
            value, role = body.get(i), roles[i]
            if (
                not value
                or not role
                or value.end_row != row + 1
                or value.end_col != i + 1
                or value.row_section
                or not re.fullmatch(rf"{NUMBER}\s*(?:{re.escape(role[1])})?", value.text.strip())
            ):
                return cells
        supported = True
    if not supported:
        return cells
    return tuple(replace(c, header=True) if c.row == first else c for c in cells)


def _local_headers(cells: tuple[GridCell, ...], units: str) -> set[str]:
    """Additional header evidence for the relation reader only."""
    rows: dict[int, list[GridCell]] = {}
    for c in cells:
        if c.text.strip():
            rows.setdefault(c.row, []).append(c)
    markers: set[str] = set()
    promoted: set[str] = set()
    for row in sorted(rows):
        items = rows[row]
        if any(c.row_section for c in items):
            continue
        if any(c.header for c in items):
            markers.update(c.text.casefold() for c in items if CLASS_HEADER.search(c.text))
            continue
        # A repeated class label with fresh measurement names ends the old panel,
        # even when the replacement panel contains no ore or TREO at all.
        repeated = (
            any(c.text.casefold() in markers for c in items)
            and any(source_units(c.text) for c in items)
            and not any(re.match(NUMBER, c.text.strip()) for c in items)
        )
        # A spanning label may end after an unmarked unit row.
        unit_band = (
            row + 1 in rows
            and any(c.header or c.id in promoted for c in rows.get(row - 1, []))
            and all(
                c.end_row == row + 1
                and c.end_col == c.col + 1
                and re.fullmatch(units, c.text.strip())
                for c in items
            )
        )
        if repeated or unit_band:
            promoted.update(c.id for c in items)
    return promoted


@dataclass(frozen=True)
class Fragment:
    id: str
    page: int
    ref: str
    header_origin: str
    width: int
    context: tuple[Passage, ...]
    cells: tuple[GridCell, ...]

    def semantic_cells(self, *, relation_headers: bool = False) -> tuple[GridCell, ...]:
        """Recover a supported missing header, unit band or class heading.

        Retain all original IDs and parser flags in the immutable evidence index.
        """
        if self.header_origin != self.id:
            return self.cells
        boundary = max((c.end_row for c in self.cells if c.header), default=0)
        if not boundary:
            return _unmarked_header(self.cells)
        band = [c for c in self.cells if c.row == boundary]
        unit = r"(?:Mt|kt|t|ppm|wt%|g/t|%)"
        units = rf"(?:{unit}|\(\s*{unit}\s*\)|% (?:of )?TREO)"
        category = r"(?:JORC\s+)?(?:class(?:ification)?|category)"
        promote = {
            c.id
            for c in self.cells
            if not c.header
            and c.row < boundary
            and c.end_row <= boundary
            and c.end_col == c.col + 1
            and re.fullmatch(category, c.text.strip(), re.I)
        }
        if (
            len(band) == self.width
            and sum(bool(re.fullmatch(category, c.text.strip(), re.I)) for c in band) == 1
            and all(
                c.end_row == boundary + 1
                and c.end_col == c.col + 1
                and not c.row_section
                and (
                    re.fullmatch(category, c.text.strip(), re.I)
                    or re.fullmatch(units, c.text.strip())
                )
                for c in band
            )
            and any(c.row > boundary and not c.header for c in self.cells)
        ):
            promote.update(c.id for c in band)
        if relation_headers:
            promote.update(_local_headers(self.cells, units))
        return tuple(replace(c, header=True) if c.id in promote else c for c in self.cells)


@dataclass(frozen=True)
class TableInput:
    document_sha256: str
    parts: tuple[Fragment, ...]
    parser: str
    contract: str = "table-evidence/1"

    @property
    def source_id(self) -> str:
        return fingerprint(asdict(self))

    def prompt(self) -> str:
        return json.dumps(
            dict(source_id=self.source_id, **asdict(self)),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )

    def index(self) -> dict[str, Passage | GridCell]:
        entries: dict[str, Passage | GridCell] = {}
        for part in self.parts:
            values: tuple[Passage | GridCell, ...] = (*part.context, *part.cells)
            for entry in values:
                if entry.id in entries:
                    raise ValueError("Repeated evidence ID")
                entries[entry.id] = entry
        return entries

    def header_paths(self) -> dict[tuple[str, int], list[GridCell]]:
        """Bind every physical column to its ordered parents, including merged spans."""
        paths: dict[tuple[str, int], list[GridCell]] = {}
        for part in self.parts:
            for cell in part.semantic_cells():
                if cell.header:
                    for col in range(cell.col, cell.end_col):
                        paths.setdefault((part.id, col), []).append(cell)
        return paths


def _context(page: Page, table: Table, key: str, words: tuple[Word, ...]) -> Iterator[Passage]:
    # Reading order, never a fixed number of text lines. Don't borrow another
    # table's lead or present page-wide OCR as a witness to a specific grid.
    refs = {t.ref for t in page.tables}
    blocks = {b.ref: b for b in page.blocks if b.ref not in page.furniture}
    if table.ref in page.body_order:
        i = page.body_order.index(table.ref)
        start = max((j + 1 for j, r in enumerate(page.body_order[:i]) if r in refs), default=0)
        before = page.body_order[start:i]
        after = page.body_order[i + 1 :] if len(refs) == 1 else ()
        local = [blocks[r] for r in (*before, *after) if r in blocks]
    else:
        local = list(blocks.values()) if len(refs) == 1 else []
    for i, b in enumerate(local):
        kind = "SECTION" if b.label in {"title", "section_header"} else "TEXT"
        yield Passage(f"{key}:B{i}", kind, b.text)
    for kind, values in (("CAPTION", table.captions), ("FOOTNOTE", table.notes)):
        for i, text in enumerate(values):
            yield Passage(f"{key}:{kind}{i}", kind, text)
    if len(refs) == 1:
        for i, w in enumerate(words):
            yield Passage(f"{key}:OCR{i}", "OCR", w.text, w.confidence)


def _cells(table: Table, key: str) -> Iterator[GridCell]:
    # Spans are half-open. Preserve explicit blanks without inventing missing cells.
    active: dict[int, int] = {}
    for cell in sorted(table.cells, key=lambda c: (c.row, c.col)):
        if not (
            0 <= cell.row < cell.end_row and 0 <= cell.col < cell.end_col <= len(table.headers)
        ):
            raise ValueError("Invalid cell span")
        for col in range(cell.col, cell.end_col):
            if active.get(col, 0) > cell.row:
                raise ValueError("Overlapping cell spans")
            active[col] = cell.end_row
        row = f"{key}:R{cell.row}"
        yield GridCell(
            f"{row}:C{cell.col}",
            row,
            cell.row,
            cell.end_row,
            cell.col,
            cell.end_col,
            cell.text,
            cell.header,
            cell.row_header,
            cell.row_section,
        )


def table_inputs(
    digest: str,
    pages: tuple[Page, ...],
    ocr: Mapping[int, tuple[Word, ...]] | None = None,
    *,
    parser: str = "docling",
) -> Iterator[TableInput]:
    """Consume the existing layout before any TREO, project or unit filters."""
    if not re.fullmatch("[a-f0-9]{64}", digest) or not parser.strip():
        raise ValueError("Invalid source identity")
    by_page = {p.number: p for p in pages}
    if len(by_page) != len(pages) or any(
        p.number < 1
        or len({t.ref for t in p.tables}) != len(p.tables)
        or any(t.page != p.number or not t.ref for t in p.tables)
        for p in pages
    ):
        raise ValueError("Ambiguous table address")
    for group in rebuild(pages):
        origins: dict[tuple[int, str], str] = {}
        parts = []
        for i, t in enumerate(group, 1):
            key = f"T{i}"
            origins[t.page, t.ref] = key
            parent = origins.get((t.header_page or t.page, t.header_source))
            if not parent:
                raise ValueError("Unbound header source")
            context = _context(by_page[t.page], t, key, (ocr or {}).get(t.page, ()))
            parts.append(
                Fragment(
                    key,
                    t.page,
                    t.ref,
                    parent,
                    len(t.headers),
                    tuple(context),
                    tuple(_cells(t, key)),
                )
            )
        yield TableInput(digest, tuple(parts), parser)


@dataclass(frozen=True)
class DocumentInput:
    """One document index shared by both grid readers. Table addresses stay local."""

    document_sha256: str
    passages: tuple[Passage, ...]
    tables: tuple[TableInput, ...]

    @cached_property
    def source_id(self) -> str:
        return fingerprint(
            "document/1",
            self.document_sha256,
            [asdict(b) for b in self.passages],
            [t.source_id for t in self.tables],
        )


def document_input(
    digest: str,
    pages: tuple[Page, ...],
    ocr: Mapping[int, tuple[Word, ...]] | None = None,
    *,
    parser: str = "docling",
) -> DocumentInput:
    tables = tuple(table_inputs(digest, pages, ocr, parser=parser))
    passages = tuple(
        Passage(f"D{n}", kind, text)
        for n, (kind, text) in enumerate(
            (
                (f"p{p.number}:{b.label}", b.text)
                for p in pages
                for b in p.blocks
                if b.ref not in p.furniture and b.text.strip()
            ),
            1,
        )
    )
    return DocumentInput(digest, passages, tables)
