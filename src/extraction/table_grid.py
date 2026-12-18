"""Local, lossless pointers into a text line, Docling cell or Paddle word.

No category, unit conversion or estimate is inferred at this stage. Offsets
are zero-based, end exclusive. Row and column are local to the source grid.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, replace
from typing import Literal

from domain.basis import GRADE_MARK as GRADE_MARK
from domain.basis import NUMBERED_TOTAL as NUMBERED_TOTAL
from domain.headers import column_period as column_period
from domain.headers import grid_field, source_units

from .ocr_router import Word
from .resource_tables import TableRow
from .table_parser import Box, Cell, Table

GridEngine = Literal["DOCLING", "PP_TABLEMAGIC", "PDFPLUMBER", "DOCLING_UNMATCHED"]
GRID_ENGINES = ("DOCLING", "PP_TABLEMAGIC", "PDFPLUMBER", "DOCLING_UNMATCHED")
Engine = Literal["POPPLER", "OCR"] | GridEngine
NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_SINGLE = re.compile(rf"\s*({NUMBER})\s*%?\s*")
_INLINE = re.compile(
    rf"(?<![\w.,+/-])({NUMBER})\s*(?:Mt|kt|t)\s*(?:at|@)\s*({NUMBER})\s*(?:%|ppm)\s*TREO\b(?!\s*(?:[-−+/]|excluding))",
    re.I,
)
_CLASS = re.compile(r"\b(?:measured|inferred|indicated|total|M\s*\+\s*I)\b", re.I)
CLASS_HEADER = re.compile(r"\b(?:class(?:ification)?|category|categories|confidence)\b", re.I)
SECTION_TITLE = re.compile(
    r"(?:measured(?:\s*(?:and|&|\+)\s*indicated)?|indicated|inferred|m\s*\+\s*i)"
    r"(?:\s+(?:mineral\s+)?resources?)?",
    re.I,
)


@dataclass(frozen=True)
class Token:
    raw: str
    header: str
    start: int
    end: int
    col: int | None = None
    box: Box | None = None
    raw_unit: str | None = None


@dataclass(frozen=True)
class Witness:
    engine: Engine
    page: int
    ref: str
    row: int
    ore: Token
    grade: Token
    label: str
    line: int | None = None
    inline_start: int | None = None


@dataclass(frozen=True)
class Issue:
    page: int
    ref: str
    row: int | None
    code: str


def primary(row: TableRow) -> Witness:
    def token(name: str) -> Token:
        c = row.cells[name]
        return Token(c.raw, c.header, c.start, c.end, raw_unit=c.raw_unit)

    return Witness(
        "POPPLER",
        row.page,
        row.header_sha256,
        row.line,
        token("tonnage"),
        token("treo"),
        row.category,
        row.line,
    )


def inline(page: int, text: str) -> list[Witness]:
    """One compound value per physical field, never a Cartesian product of a line."""
    lines = text.splitlines()
    found = []
    for i, line in enumerate(lines):
        matches = list(_INLINE.finditer(line))
        if not matches:
            continue
        band = " ".join(lines[max(0, i - 10) : i])
        if not _CLASS.search(band) or not re.search(
            r"\b(?:resources?|MRE)\b", " ".join(lines[:i]), re.I
        ):
            continue
        if len(matches) < 2 and not re.search(r"\S\s{2,}" + NUMBER, line):
            continue
        for m in matches:
            ore = Token(m[1], m[0], *m.span(1))
            grade = Token(m[2], m[0], *m.span(2))
            found.append(
                Witness(
                    "POPPLER",
                    page,
                    "inline",
                    i + 1,
                    ore,
                    grade,
                    line[: matches[0].start()].strip(),
                    i + 1,
                    m.start(1),
                )
            )
    return found


def section_cell(t: Table, row: int) -> Cell | None:
    """Only a single, whole-width, one-row heading can label the next row."""
    cells = [c for c in t.cells if c.row <= row < c.end_row and c.text.strip()]
    if len(cells) == 1:
        c = cells[0]
        if (
            not c.header
            and c.col == 0
            and c.end_col == len(t.headers)
            and c.row == row
            and c.end_row == row + 1
            and SECTION_TITLE.fullmatch(c.text.strip())
        ):
            return c
    return None


def split_caption(table: Table) -> str | None:
    """Recognize a title split mid-parenthesis across adjacent merged header cells."""
    top = sorted((c for c in table.cells if c.row == 0), key=lambda c: c.col)
    if len(top) < 2:
        return None
    boundary = 0
    depth = 0
    for c in top:
        if (
            not c.header
            or c.end_row != 1
            or c.col != boundary
            or c.end_col - c.col < 2
            or not c.text.strip()
            or (boundary and depth <= 0)
        ):
            return None
        if any(h.partition(" | ")[0] != c.text.strip() for h in table.headers[c.col : c.end_col]):
            return None
        depth += c.text.count("(") - c.text.count(")")
        boundary = c.end_col
    title = " ".join(c.text.strip() for c in top)
    if (
        boundary != len(table.headers)
        or depth
        or source_units(title)
        or not re.search(r"\b(?:mineral resources?|resource estimate|MRE)\b", title, re.I)
        or not re.search(r"\bcut[ -]?off\b", title, re.I)
        or re.search(
            r"\b(?:contained|concentrate|HM|leachable|recoverable|previous|current|prior)\b",
            title,
            re.I,
        )
        or len(set(re.findall(r"\b(?:19|20)\d\d\b", title))) > 1
    ):
        return None
    return title


def header_paths(table: Table) -> list[str]:
    """One role per physical column, shared by discovery, research and revalidation."""
    headers = table.headers
    if split_caption(table):
        headers = tuple(h.partition(" | ")[2] for h in headers)
    paths = [h.split(" | ") for h in headers]
    # Docling sometimes promoted a table-wide caption to a parent column.
    while (
        paths
        and all(len(h) > 1 for h in paths)
        and len({h[0] for h in paths}) == 1
        and not re.search(
            r"TREO|CeO|Y2O|excluding|cut[ -]?off|prior|previous|historical|current|leach|soluble|exchangeable|extractable",
            paths[0][0],
            re.I,
        )
        and re.search(r"\b(?:figure|table|resources?|MRE)\b", paths[0][0], re.I)
    ):
        paths = [h[1:] for h in paths]
    return [
        " | ".join(
            path[1:]
            if len(path) > 1 and re.fullmatch(r"mineral resources?", path[0], re.I)
            else path
        )
        for path in paths
    ]


def column_roles(table: Table, basis: str = "TREO") -> list[str | None]:
    return path_roles(header_paths(table), basis)


def path_roles(leaves: list[str], basis: str = "TREO") -> list[str | None]:
    """Resolve complete paths identically for the grid and a model-independent audit."""
    roles: list[str | None] = [grid_field(h, basis) for h in leaves]
    # A bare mass scale is usable only in a uniquely typed grid. Never infer
    # ore mass from a contained-metal column or choose between competing masses.
    bare = [
        i for i, h in enumerate(leaves) if re.fullmatch(r"(?:Mt|kt|t|\((?:Mt|kt|t)\))", h.strip())
    ]
    if bare:
        if (
            len(bare) == 1
            and roles.count("treo_ppm") == 1
            and "tonnage_mt" not in roles
            and sum(
                bool(CLASS_HEADER.fullmatch(path[-1].strip()))
                for path in (h.split(" | ") for h in leaves)
            )
            == 1
            and not any(
                source_units(h) & {"Mt", "kt", "t"} for i, h in enumerate(leaves) if i not in bare
            )
        ):
            roles[bare[0]] = "tonnage_mt"
        else:
            roles = [None if role == "tonnage_mt" else role for role in roles]
    return roles


def _cell_token(c: Cell, h: str) -> Token | None:
    m = _SINGLE.fullmatch(c.text)
    if m is None or c.end_col != c.col + 1 or c.end_row != c.row + 1:
        return None
    return Token(m[1], h, *m.span(1), c.col, c.box)


def _compound(text: str, header: str, col: int, box: Box | None) -> tuple[Token, Token] | None:
    m = _INLINE.fullmatch(text.strip())
    if m is None:
        return None
    offset = len(text) - len(text.lstrip())
    return (
        Token(m[1], header, offset + m.start(1), offset + m.end(1), col, box),
        Token(m[2], header, offset + m.start(2), offset + m.end(2), col, box),
    )


def period_view(table: Table, parent: str) -> Table:
    """A role-only view. Preserve physical column identifiers and never mix sibling periods."""

    def local(path: str) -> str:
        period = column_period(path)
        if period is None:
            return path
        return path.partition(" | ")[2] if period == parent else "Other period"

    return replace(table, headers=tuple(local(h) for h in table.headers))


def _period_pairs(table: Table) -> list[tuple[int, int]]:
    scopes = list(dict.fromkeys(p for h in table.headers if (p := column_period(h))))
    if len(scopes) < 2:
        return []
    pairs = []
    for parent in scopes:
        roles = column_roles(period_view(table, parent))
        if roles.count("tonnage_mt") != 1 or roles.count("treo_ppm") != 1:
            continue
        pair = (roles.index("tonnage_mt"), roles.index("treo_ppm"))
        if all(column_period(table.headers[c]) == parent for c in pair):
            pairs.append(pair)
    return pairs


def grid_rows(table: Table, issues: list[Issue], engine: GridEngine = "DOCLING") -> list[Witness]:
    """Collect candidate rows even when a sibling row or table is unusable."""
    if not any(c.text.strip() for c in table.cells if not c.header):
        issues.append(Issue(table.page, table.ref, None, "EMPTY_GRID"))
        return []
    roles = column_roles(table)
    periods = _period_pairs(table)
    body: dict[int, list[Cell]] = defaultdict(list)
    for c in table.cells:
        if not c.header:
            body[c.row].append(c)
    found: list[Witness] = []
    if not any(table.headers) and any(_CLASS.search(c.text) for c in table.cells):
        issues.append(Issue(table.page, table.ref, None, "MISSING_HEADER_CONTEXT"))
    for idx, items in sorted(body.items()):
        items.sort(key=lambda c: c.col)
        if any(re.search(r"\b(?:proved|probable)\b", c.text, re.I) for c in items):
            issues.append(Issue(table.page, table.ref, idx, "RESERVE_CONTEXT"))
            continue
        labels = " ".join(c.text for c in items if c.row_header or _CLASS.search(c.text))
        for pair_cols in periods:
            tokens = []
            for col in pair_cols:
                matching = [c for c in items if c.col <= col < c.end_col]
                if len(matching) == 1 and (token := _cell_token(matching[0], table.headers[col])):
                    tokens.append(token)
            if len(tokens) == 2:
                found.append(
                    Witness(engine, table.page, table.ref, idx, tokens[0], tokens[1], labels)
                )
            else:
                issues.append(Issue(table.page, table.ref, idx, "UNRESOLVED_GRID_ROW"))
        for c in items:
            if (
                c.end_col == c.col + 1
                and c.end_row == c.row + 1
                and _CLASS.search(table.headers[c.col])
            ):
                pair = _compound(c.text, table.headers[c.col], c.col, c.box)
                if pair:
                    found.append(Witness(engine, table.page, table.ref, idx, *pair, labels))
        if "treo_ppm" not in roles or "tonnage_mt" not in roles:
            continue
        if not any(c.text.strip() for c in items) or (len(items) == 1 and section_cell(table, idx)):
            continue
        pairs = []
        for role in ("tonnage_mt", "treo_ppm"):
            cells = [c for c in items if role in roles[c.col : c.end_col]]
            if roles.count(role) == 1 and len(cells) == 1:
                c = cells[0]
                tok = _cell_token(c, table.headers[c.col])
                if tok:
                    pairs.append(tok)
        if len(pairs) != 2:
            issues.append(Issue(table.page, table.ref, idx, "UNRESOLVED_GRID_ROW"))
            continue
        found.append(Witness(engine, table.page, table.ref, idx, pairs[0], pairs[1], labels))
    if not found and (
        any(re.search(r"\bTREO\b", c.text, re.I) for c in table.cells)
        or any("treo" in h.casefold() for h in table.headers)
    ):
        issues.append(Issue(table.page, table.ref, None, "UNRESOLVED_TABLE"))
    return found


def _banded(words: tuple[Word, ...]) -> list[list[tuple[int, Word]]]:
    def mid(w: Word) -> float:
        return (w.box.top + w.box.bottom) / 2

    bands: list[list[tuple[int, Word]]] = []
    for i, w in sorted(enumerate(words), key=lambda item: mid(item[1])):
        if w.confidence < 0.6 or w.box.bottom <= w.box.top or w.box.right <= w.box.left:
            continue
        if not bands or abs(mid(w) - mid(bands[-1][0][1])) > (w.box.bottom - w.box.top) * 0.55:
            bands.append([])
        bands[-1].append((i, w))
    return bands


def _header_pair(
    upper: list[tuple[int, Word]], lower: list[tuple[int, Word]]
) -> list[tuple[int, Word]] | None:
    """Fold only adjacent, aligned, complete OCR header paths. Keep original word IDs."""
    if (
        sum(bool(CLASS_HEADER.fullmatch(w.text.strip())) for _, w in upper) != 1
        or not lower
        or any(_SINGLE.fullmatch(w.text) or _CLASS.fullmatch(w.text) for _, w in lower)
    ):
        return None
    gap = min(w.box.top for _, w in lower) - max(w.box.bottom for _, w in upper)
    if gap > 1.5 * max(w.box.bottom - w.box.top for _, w in upper):
        return None
    merged = []
    owned: set[int] = set()
    for k, word in upper:
        hits = [
            (i, w)
            for i, w in lower
            if word.box.left <= (w.box.left + w.box.right) / 2 <= word.box.right
        ]
        if len(hits) > 1 or hits and hits[0][0] in owned:
            return None
        if hits:
            owned.add(hits[0][0])
            word = replace(word, text=word.text + " | " + hits[0][1].text)
        merged.append((k, word))
    roles = [grid_field(w.text, "TREO") for _, w in merged]
    if (
        len(owned) == len(lower)
        and roles.count("tonnage_mt") == 1
        and roles.count("treo_ppm") == 1
        and all(
            not r or len(source_units(w.text)) == 1 for r, (_, w) in zip(roles, merged, strict=True)
        )
    ):
        return merged
    return None


def _heading_bands(words: tuple[Word, ...]) -> list[list[tuple[int, Word]]]:
    bands = _banded(words)
    output = []
    i = 0
    while i < len(bands):
        pair = _header_pair(bands[i], bands[i + 1]) if i + 1 < len(bands) else None
        output.append(pair or bands[i])
        i += 2 if pair else 1
    return output


def ocr_candidates(page: int, words: tuple[Word, ...], issues: list[Issue]) -> list[Witness]:
    """Separate repeated header bands. Require unique, horizontally aligned numbers."""
    found = []
    anchors: dict[str, Word] = {}
    ref = "ocr"
    categories: list[Word] = []
    for band in _heading_bands(words):
        band.sort(key=lambda item: item[1].box.left)
        if any(re.search(r"\b(?:table|reserves?|notes?)\b", w.text, re.I) for _, w in band):
            categories = []
            anchors = {}
        headings = [w for _, w in band if _CLASS.fullmatch(w.text.strip())]
        # A summary line can carry both a domain Total and a class label.
        # Only retain it as data when both numeric columns are already anchored.
        numbers = sum(bool(_SINGLE.fullmatch(w.text)) for _, w in band)
        if len(headings) > 1 and not (anchors and numbers >= 2):
            categories = headings
            anchors = {}
            ref = f"ocr/{band[0][0]}"
            continue
        phrases = [(i, w) for i, w in band if _INLINE.fullmatch(w.text.strip())]
        if phrases:
            for i, w in phrases:
                above = [
                    h
                    for h in categories
                    if w.box.left <= (h.box.left + h.box.right) / 2 <= w.box.right
                ]
                if len(above) != 1:
                    issues.append(Issue(page, ref, i, "AMBIGUOUS_OCR_HEADER"))
                    continue
                label = above[0].text
                pair = _compound(w.text, label, i, w.box)
                if pair:
                    found.append(Witness("OCR", page, ref, i, *pair, label))
            continue
        columns = [(grid_field(w.text, "TREO"), w) for _, w in band]
        relevant = [(k, w) for k, w in columns if k in {"tonnage_mt", "treo_ppm"}]
        if relevant:
            categories = []
            anchors = {k: w for k, w in relevant if k}
            ref = f"ocr/{band[0][0]}"
            if len(anchors) != 2 or len(relevant) != 2:
                anchors = {}
                issues.append(Issue(page, ref, None, "AMBIGUOUS_OCR_HEADER"))
            continue
        if not anchors:
            continue
        labels = [w.text for _, w in band if _CLASS.search(w.text)]
        if not labels and not numbers:
            continue
        matched = []
        for key in ("tonnage_mt", "treo_ppm"):
            h = anchors[key]
            tokens = []
            for i, w in band:
                x = (w.box.left + w.box.right) / 2
                m = _SINGLE.fullmatch(w.text)
                if m and h.box.left <= x <= h.box.right:
                    tokens.append(Token(m[1], h.text, *m.span(1), i, w.box))
            if len(tokens) == 1:
                matched.extend(tokens)
        if len(matched) != 2 or matched[0].col == matched[1].col or not labels:
            issues.append(Issue(page, ref, band[0][0], "UNRESOLVED_OCR_ROW"))
            continue
        if len(labels) > 1:
            issues.append(Issue(page, ref, band[0][0], "AMBIGUOUS_OCR_CLASS"))
        found.append(
            Witness("OCR", page, ref, band[0][0], matched[0], matched[1], " | ".join(labels))
        )
    return found
