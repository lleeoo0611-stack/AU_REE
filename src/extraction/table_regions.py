"""Read-only structural recovery. Evidence remains separate from verified resources."""

import re
from collections import defaultdict
from dataclasses import dataclass, field, replace

from domain.headers import source_units

from .logical_evidence import RawGrade, ocr_fingerprint, raw_grades
from .ocr_router import Word
from .resource_tables import TableRow
from .table_grid import (
    GRID_ENGINES,
    NUMBER,
    GridEngine,
    Issue,
    Witness,
    grid_rows,
    inline,
    ocr_candidates,
    primary,
)
from .table_parser import Box, Page, Table, rebuild


@dataclass(frozen=True)
class Candidate:
    page: int
    line: int | None
    tonnage: str
    treo: str
    evidence: tuple[Witness, ...]
    conflict: bool = False


@dataclass(frozen=True)
class Recovery:
    sha256: str
    regions: tuple[Table, ...]
    candidates: tuple[Candidate, ...]
    issues: tuple[Issue, ...]
    verified_spans: int
    image_pages: tuple[int, ...] = ()
    measurements: tuple[RawGrade, ...] = ()
    ocr_hashes: tuple[tuple[int, str], ...] = ()
    publishable: bool = field(default=False, init=False)


def _overlap(a: Box | None, b: Box | None) -> bool:
    if not a or not b:
        return False
    w = min(a.right, b.right) - max(a.left, b.left)
    h = min(a.bottom, b.bottom) - max(a.top, b.top)
    return (
        w > 0
        and h > 0
        and w * h >= 0.5 * min((r.right - r.left) * (r.bottom - r.top) for r in (a, b))
    )


def _anchors(
    text: str, rows: list[Witness], issues: list[Issue], tables: dict[str, Table]
) -> list[Witness]:
    """Link literal pairs to physical lines. Preserve repetitions in reading order."""
    pattern = re.compile(rf"(?<![\w.,]){NUMBER}(?![\w.,])")
    raw_lines = text.splitlines()
    lines = [pattern.findall(line) for line in raw_lines]
    groups: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        if r.line is None:
            groups[r.engine, r.ore.raw, r.grade.raw].append(i)
    for (_, ore, grade), indexes in groups.items():
        slots = [
            p
            for p in rows
            if p.inline_start is not None
            and p.engine == "POPPLER"
            and (p.ore.raw, p.grade.raw) == (ore, grade)
        ]
        if len(slots) == len(indexes) and len({p.line for p in slots}) == 1:
            for idx, slot in zip(indexes, slots, strict=True):
                rows[idx] = replace(rows[idx], line=slot.line, inline_start=slot.inline_start)
            continue
        hits = [
            n
            for n, nums in enumerate(lines, 1)
            if ore in nums and grade in nums and (ore != grade or nums.count(ore) > 1)
        ]
        if len(indexes) == 1 and len(hits) > 1:
            w = rows[indexes[0]]
            if w.engine in GRID_ENGINES:
                # A pair may be repeated in prose. Require the complete ordered
                # numeric row, with at least one further independent cell.
                cells = [
                    c.text
                    for c in sorted(tables[w.ref].cells, key=lambda cell: cell.col)
                    if c.row == w.row and c.end_col == c.col + 1 and c.end_row == c.row + 1
                ]
                if sum(bool(re.fullmatch(rf"\s*{NUMBER}\s*%?\s*", cell)) for cell in cells) >= 3:
                    # A vertically centred leading domain may be on another
                    # physical line. Retain every number and all printed labels.
                    line = " ".join(cells)
                    tokens = line.split()
                    numbers = pattern.findall(line)
                    exact = [
                        n
                        for n in hits
                        if lines[n - 1] == numbers
                        and (parts := raw_lines[n - 1].split()) == tokens[-len(parts) :]
                    ]
                    if len(exact) == 1:
                        hits = exact
        if hits and len(hits) == len(indexes):
            for idx, n in zip(indexes, hits, strict=True):
                rows[idx] = replace(rows[idx], line=n)
            continue
        for idx in indexes:
            r = rows[idx]
            if hits:
                issues.append(Issue(r.page, r.ref, r.row, "AMBIGUOUS_LINE"))
                continue
            # A single conflicting parser may preserve a label and only one field.
            partial = [
                p
                for p in rows
                if p.engine == "POPPLER"
                and p.ref != "inline"
                and (p.ore.raw == ore or p.grade.raw == grade)
                and p.label.casefold() == r.label.strip().casefold()
            ]
            if len(partial) == 1:
                rows[idx] = replace(r, line=partial[0].line)
    return rows


def _same_slot(a: Witness, b: Witness) -> bool:
    if a.engine == b.engine:
        return False
    if a.line is not None and b.line is not None:
        if a.line != b.line:
            return False
        if a.inline_start is not None or b.inline_start is not None:
            return a.inline_start == b.inline_start
        return True
    return _overlap(a.ore.box, b.ore.box) and _overlap(a.grade.box, b.grade.box)


def _unit_conflict(group: list[Witness]) -> bool:
    for ore, allowed in ((True, {"t", "kt", "Mt"}), (False, {"%", "wt%", "g/t", "ppm"})):
        units = set()
        for w in group:
            token = w.ore if ore else w.grade
            if token.raw_unit:
                units.add(token.raw_unit)
            units.update(source_units(token.header) & allowed)
        if len(units) > 1:
            return True
    return False


def _merge(
    text: str, rows: list[Witness], issues: list[Issue], tables: dict[str, Table]
) -> list[Candidate]:
    # Duplicate detections in two overlapping regions must not consume a second
    # native line. Distinct lines with equal amounts remain separate observations.
    unique: list[Witness] = []
    extras: dict[int, list[Witness]] = defaultdict(list)
    seen: dict[tuple[str, Box, Box], int] = {}
    for row in rows:
        a, b = row.ore.box, row.grade.box
        if a and b and _overlap(a, a) and _overlap(b, b):
            key = (row.engine, a, b)
            if key in seen:
                extras[seen[key]].append(row)
                issues.append(Issue(row.page, row.ref, row.row, "DUPLICATE_REGION"))
                continue
            seen[key] = len(unique)
        unique.append(row)
    rows = _anchors(text, unique, issues, tables)
    groups: list[list[Witness]] = []
    for index, row in enumerate(rows):
        matches = [
            g
            for g in groups
            if not any(p.engine == row.engine for p in g) and any(_same_slot(p, row) for p in g)
        ]
        witnesses = [row, *extras.get(index, [])]
        if len(matches) == 1:
            matches[0].extend(witnesses)
        else:
            if matches:
                issues.append(Issue(row.page, row.ref, row.row, "AMBIGUOUS_REGION"))
            groups.append(witnesses)
    result = []
    for group in groups:
        r = group[0]
        conflict = len({(p.ore.raw, p.grade.raw) for p in group}) > 1
        if conflict:
            issues.append(Issue(r.page, r.ref, r.row, "VALUE_CONFLICT"))
        if _unit_conflict(group):
            conflict = True
            issues.append(Issue(r.page, r.ref, r.row, "UNIT_CONFLICT"))
        result.append(Candidate(r.page, r.line, r.ore.raw, r.grade.raw, tuple(group), conflict))
    return result


def _verify_spans(
    pages: list[str],
    layouts: dict[int, Page],
    words: dict[int, tuple[Word, ...]],
    candidates: list[Candidate],
) -> int:
    """Check every literal against its own source, including conflicting witnesses."""
    lines = {n: pages[n - 1].splitlines() for n in {c.page for c in candidates}}
    cells: dict[tuple[int, str, int, int], str] = {}
    for n, page in layouts.items():
        for table in page.tables:
            for cell in table.cells:
                cells[n, table.ref, cell.row, cell.col] = cell.text
    count = 0
    for candidate in candidates:
        for w in candidate.evidence:
            for token in (w.ore, w.grade):
                original = ""
                if w.engine == "POPPLER":
                    if 1 <= w.row <= len(lines[w.page]):
                        original = lines[w.page][w.row - 1]
                elif token.col is not None:
                    if w.engine in GRID_ENGINES:
                        original = cells.get((w.page, w.ref, w.row, token.col), "")
                    elif 0 <= token.col < len(words[w.page]):
                        original = words[w.page][token.col].text
                if not (
                    0 <= token.start < token.end <= len(original)
                    and original[token.start : token.end] == token.raw
                ):
                    raise ValueError("Invalid source span")
                count += 1
    return count


def recover(
    digest: str,
    pages: list[str],
    native: list[TableRow],
    layouts: dict[int, Page],
    ocr: dict[int, tuple[Word, ...]],
    failures: dict[int, str],
    *,
    grid_engine: GridEngine = "DOCLING",
    image_pages: tuple[int, ...] = (),
    bind_ocr: bool = False,
) -> Recovery:
    """No target page, project, expected value or reference category is an input."""
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or not pages:
        raise ValueError("Missing source identity")
    numbers = set(image_pages) | set(layouts) | set(ocr) | set(failures) | {r.page for r in native}
    if any(n < 1 or n > len(pages) for n in numbers) or any(
        p.number != n or any(t.page != n for t in p.tables) for n, p in layouts.items()
    ):
        raise ValueError("Invalid page binding")
    rows: dict[int, list[Witness]] = defaultdict(list)
    issues = [Issue(n, "page", None, code) for n, code in sorted(failures.items())]
    for record in native:
        rows[record.page].append(primary(record))
    for n, text in enumerate(pages, 1):
        rows[n].extend(inline(n, text))
    tables = []
    for group in rebuild(tuple(layouts[n] for n in sorted(layouts))):
        for table in group:
            tables.append(table)
            rows[table.page].extend(grid_rows(table, issues, grid_engine))
    for n, words in sorted(ocr.items()):
        if words:
            rows[n].extend(ocr_candidates(n, words, issues))
        else:
            issues.append(Issue(n, "ocr", None, "EMPTY_OCR"))
    candidates = []
    for n, items in sorted(rows.items()):
        if items:
            regions = {t.ref: t for t in tables if t.page == n}
            candidates.extend(_merge(pages[n - 1], items, issues, regions))
    verified = _verify_spans(pages, layouts, ocr, candidates)
    return Recovery(
        digest,
        tuple(tables),
        tuple(candidates),
        tuple(issues),
        verified,
        image_pages,
        tuple(m for t in tables for m in raw_grades(digest, t)),
        tuple(
            (n, ocr_fingerprint(words)) for n, words in ocr.items() if bind_ocr or n in image_pages
        ),
    )
