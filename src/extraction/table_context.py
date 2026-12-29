"""Table-local resource semantics. No project identity, evaluation label or ranking."""

import re
from dataclasses import dataclass
from decimal import Decimal
from itertools import groupby

from domain.headers import source_units
from ingestion.national_roster import words

from .ocr_router import Word, assay_lines
from .table_evidence import GridCell, Passage, TableInput
from .table_grid import (
    CLASS_HEADER,
    GRADE_MARK,
    NUMBER,
    NUMBERED_TOTAL,
    SECTION_TITLE,
    Witness,
    column_period,
    section_cell,
    split_caption,
)
from .table_parser import Cell, Table

_CLASS = re.compile(
    r"\b(measured\s*(?:and|&|\+)\s*indicated|m\s*\+\s*i|measured|indicated|inferred|sub[ -]?total|total)\b",
    re.I,
)
_RESERVE = re.compile(
    r"\b(?:(?:ore|mineral) reserves?|reserve estimates?|proved|proven|probable)\b", re.I
)
_RESOURCE = re.compile(
    r"\b(?:mineral resources?|resources? estimates?|MRE|JORC resources?|"
    r"(?:measured|indicated|inferred)\s+resources?|(?:estimated |JORC (?:2012 )?)?rare[ -]earth (?:oxide )?resources?)\b",
    re.I,
)
_PEER = re.compile(
    r"\b(?:peers?|benchmark(?:ing)?|comparative projects?|project comparison|other companies|competitors?)\b",
    re.I,
)
_TARGET = re.compile(
    r"\b(?:exploration targets?|exploration results?|drill results?|assays?)\b", re.I
)
_DELTA = re.compile(
    r"\b(?:changes?|delta|difference|variance|movement|increase|decrease)\b|Δ", re.I
)
_CUTOFF = re.compile(r"\bcut[ -]?offs?\b", re.I)
_SENSITIVE = re.compile(
    r"\b(?:sensitivit(?:y|ies)|grade[ -]tonnage|(?:alternative|varying|multiple|different|range of) cut[ -]?offs?)\b",
    re.I,
)
_ALT = re.compile(
    r"\b(?:alternative|alternate|upside|downside|optimistic|pessimistic)\s+(?:case|scenario)\b",
    re.I,
)
_PERIOD = re.compile(
    r"\b(?:FY\s*\d{2,4}|(?:19|20)\d{2}|previous|current|prior|historic(?:al)?)\b", re.I
)
_SCOPE = re.compile(
    r"\b(?:domain|deposit|prospect|licen[cs]e|material|zone|region|area|period|scenario|year|date|resource|case|ownership|interest|attributable|weathering|horizon)\b",
    re.I,
)


@dataclass(frozen=True)
class Clue:
    source: str
    text: str
    row: int | None = None
    col: int | None = None


@dataclass(frozen=True)
class Context:
    kind: str
    category: str | None
    row_type: str | None
    aggregate: bool
    scenario: str
    period: tuple[str, ...]
    cutoffs: tuple[str, ...]
    evidence: tuple[Clue, ...]
    table_ref: str
    header_page: int


def _matches(text: str) -> set[str]:
    labels = set()
    if re.fullmatch(r"meas\.?\s*(?:\+|&|and)\s*ind\.?", text.strip(), re.I):
        return {"MEASURED_INDICATED"}
    for m in _CLASS.finditer(text.replace("_", " ")):
        s = re.sub(r"[- ]", "", m[0].upper())
        labels.add(
            s
            if s in {"TOTAL", "SUBTOTAL", "INFERRED", "MEASURED", "INDICATED"}
            else "MEASURED_INDICATED"
        )
    return labels


def _category(labels: set[str]) -> tuple[str | None, str | None]:
    detail = labels - {"TOTAL", "SUBTOTAL"}
    if len(detail) > 1 or {"TOTAL", "SUBTOTAL"} <= labels:
        return None, None
    if "SUBTOTAL" in labels:
        return next(iter(detail), "UNCLASSIFIED"), "SUBTOTAL"
    if detail:
        value = next(iter(detail))
        return value, "COMBINED_CATEGORY" if value == "MEASURED_INDICATED" else "DETAIL"
    if "TOTAL" in labels:
        return "TOTAL", "TOTAL"
    return None, None


def _label(t: Table, c: Cell) -> str:
    return t.headers[c.col].split(" | ")[-1]


# A group inferred from a closing label is evidence, never a synthetic cell span.
def _agrees(text: str, closing: set[str]) -> bool:
    return _matches(text) == closing - {"SUBTOTAL"}


def domain_level(label: str) -> str | None:
    match = re.fullmatch(
        r"(project|asset|deposit|prospect|licen[cs]e|permit|material|zone|domain|area|weathering|horizon|region|lithology)(?: (?:name|type|id))?",
        label.strip(),
        re.I,
    )
    return match[1].lower().replace("license", "licence") if match else None


def named_parent(cell: GridCell, classes: list[GridCell]) -> bool:
    """A named parent may end in Total only with distinct children and its own total."""
    if (
        not re.fullmatch(r".+\s+total", cell.text.strip(), re.I)
        or re.match(r"(?:sub|grand|overall|global|project|resource)\b", cell.text.strip(), re.I)
        or _matches(cell.text) != {"TOTAL"}
    ):
        return False
    children = [c for c in classes if cell.row <= c.row < cell.end_row]
    return (
        len(children) == cell.end_row - cell.row
        and len(children) >= 3
        and all(c.row == cell.row + i and c.end_row == c.row + 1 for i, c in enumerate(children))
        and children[-1].text.strip().casefold() == "total"
        and all(SECTION_TITLE.fullmatch(c.text.strip()) for c in children[:-1])
        and len({_category(_matches(c.text))[0] for c in children[:-1]}) > 1
    )


def closed_groups(
    cells: list[GridCell], native_text: str
) -> dict[int, tuple[GridCell, GridCell, tuple[str, ...]]]:
    """Recover a missing stub only between boundaries with positive closing evidence."""
    result: dict[int, tuple[GridCell, GridCell, tuple[str, ...]]] = {}
    classes: set[int] = set()
    levels: set[int] = set()
    block: list[dict[int, GridCell]] = []
    last = -1
    for row, group in groupby(cells, key=lambda c: c.row):
        band = {c.col: c for c in group if c.text.strip()}
        headers = [c for c in band.values() if c.header and c.col + 1 == c.end_col]
        if any(c.header for c in band.values()):
            if last >= 0:
                classes.clear()
                levels.clear()
            last = -1
            classes.update(h.col for h in headers if CLASS_HEADER.search(h.text))
            levels.update(h.col for h in headers if domain_level(h.text))
            block.clear()
            continue
        if row != last + 1:
            block.clear()
        if len(classes) != 1 or len(levels) != 1:
            continue
        last = row
        cat, level = next(iter(classes)), next(iter(levels))
        marker = band.get(cat)
        found = _matches(marker.text) if marker else set()
        if any(c.row_section for c in band.values()):
            block.clear()
            continue
        if marker and "SUBTOTAL" in found:
            anchors = [b[cat] for b in block if cat in b]
            if len(anchors) == 1 and _agrees(anchors[0].text, found):
                for b in block:
                    if cat not in b and level in b:
                        result[b[level].row] = (anchors[0], marker, ())
            block.clear()
            continue
        if not marker or SECTION_TITLE.fullmatch(marker.text.strip()):
            if (
                (not marker and level not in band)
                or (level in band and _matches(band[level].text))
                or sum(bool(re.fullmatch(NUMBER, c.text.strip())) for c in band.values()) < 2
            ):
                block.clear()
            else:
                block.append(band)
            continue
        if native_text and level not in band and len(block) > 1 and all(cat in b for b in block):
            anchors = [b[level] for b in block if level in b]
            labels = [b[cat].text.strip().casefold() for b in block]
            parts = re.split(r"\s*\+\s*", marker.text.strip().casefold())
            if len(anchors) == 1 and labels == parts and len(set(parts)) == len(parts):
                lines = domain_witness(native_text, block, band, cat, anchors[0])
                if lines:
                    for b in block:
                        if level not in b:
                            result[b[cat].row] = (anchors[0], marker, lines)
        block.clear()
    return result


def domain_witness(
    text: str,
    block: list[dict[int, GridCell]],
    closing: dict[int, GridCell],
    cat: int,
    anchor: GridCell,
) -> tuple[str, ...]:
    """Accept one contiguous sequence of full detail lines and a centred domain.
    The combined closing label may wrap around its printed values.
    """

    def numbers(row: dict[int, GridCell]) -> list[str]:
        return [
            c.text.strip()
            for c in row.values()
            if re.fullmatch(NUMBER, c.text.strip()) and c.end_row == c.row + 1
        ]

    lines = [s for s in text.splitlines() if s.strip()]
    normalized = [" ".join(s.split()) for s in lines]
    name = " ".join(anchor.text.split())
    body = [" ".join([b[cat].text.strip(), *numbers(b)]) for b in block]
    if normalized.count(name) != 1 or normalized.count(body[0]) != 1:
        return ()
    start = normalized.index(body[0])
    end = start + len(body) + 1
    if normalized[start:end] != [*body, name]:
        return ()
    # Compare both sequences in order. Never accept a shuffled set of numbers.
    values = numbers(closing)
    words = closing[cat].text.split()
    for i in range(end, len(lines)):
        for token in lines[i].split():
            queue = values if re.fullmatch(NUMBER, token) else words
            if not queue or queue.pop(0) != token:
                return ()
        if not values and not words:
            return tuple(lines[start : i + 1])
    return ()


def _classes(t: Table, w: Witness, body: list[Cell]) -> list[Clue]:
    if w.ore.col == w.grade.col and w.ore.col is not None:
        return [Clue("COLUMN_CLASS", w.ore.header.split(" | ")[-1], col=w.ore.col)]
    columns = {i for i, h in enumerate(t.headers) if CLASS_HEADER.search(h.split(" | ")[-1])}
    cells = [c for c in body if not columns or any(c.col <= i < c.end_col for i in columns)]
    direct = [Clue("CLASS_CELL", c.text, c.row, c.col) for c in cells if _matches(c.text)]
    section = section_cell(t, w.row - 1)
    if section:
        clue = Clue("CLASS_SECTION", section.text, section.row, section.col)
        if direct:
            return (
                [*direct, clue]
                if all(_matches(c.text) == _matches(section.text) for c in direct)
                else []
            )
        if not any(_matches(c.text) for c in body) and not (
            columns and any(c.text.strip() for c in cells)
        ):
            return [clue]
    if direct or (columns and any(c.text.strip() for c in cells)):
        return direct
    totals = [c for c in body if _SCOPE.search(_label(t, c)) and c.text.strip().upper() == "TOTAL"]
    if len(totals) == 1 and not any(_matches(c.text) for c in body if c not in totals):
        total = totals[0]
        return [Clue("SCOPE_TOTAL", total.text, total.row, total.col)]
    if len(columns) != 1:
        return []
    # A vertically centred category may appear only once. Infer it only in a
    # contiguous group with an explicit agreeing class AND named closing subtotal.
    col = next(iter(columns))
    group: list[Cell] = []
    for c in sorted(t.cells, key=lambda x: x.row):
        if c.header or not c.col <= col < c.end_col or not c.text.strip():
            continue
        found = _matches(c.text)
        if c.row_section or not found or _RESERVE.search(c.text) or "TOTAL" in found:
            if c.row >= w.row:
                break
            group = []
        elif "SUBTOTAL" in found:
            if c.row > w.row:
                if group and all(_agrees(x.text, found) for x in group):
                    return [Clue("CLASS_BLOCK", x.text, x.row, x.col) for x in group] + [
                        Clue("CLOSING_SUBTOTAL", c.text, c.row, c.col)
                    ]
                break
            group = []
        else:
            group.append(c)
    return []


def _combined_total(t: Table, w: Witness, classes: list[Clue], labels: list[str]) -> list[Clue]:
    """Two distinct named classes are not interchangeable with the M+I class."""
    if len(classes) != 1 or classes[0].source != "CLASS_CELL":
        return []
    label = classes[0]
    parts = re.split(r"\s*\+\s*", label.text.strip().casefold())
    if (
        len(parts) != 2
        or len(set(parts)) != 2
        or not set(parts) <= {"measured", "indicated", "inferred"}
    ):
        return []
    if any(s.strip().upper() == "TOTAL" for s in labels):
        return [Clue("COMBINED_TOTAL", label.text, w.row, label.col)]
    # Only the immediately preceding two rows in one scope may close a
    # subtotal. The grade is read verbatim, never summed or reconstructed.
    support: list[Clue] = []
    seen = set()
    mass = Decimal(0)
    scopes: dict[int, set[str]] = {}
    for c in t.cells:
        if (
            not c.header
            and c.row <= w.row
            and c.end_row > w.row - 2
            and c.text.strip()
            and _SCOPE.search(_label(t, c))
        ):
            scopes.setdefault(c.col, set()).add(c.text.strip().casefold())
    if any(len(values) > 1 for values in scopes.values()):
        return []
    for n in (w.row - 2, w.row - 1):
        row = [
            c
            for c in t.cells
            if not c.header and c.row == n and c.end_row == n + 1 and c.end_col == c.col + 1
        ]
        names = [c for c in row if c.col == label.col]
        amounts = [c for c in row if c.col == w.ore.col and re.fullmatch(NUMBER, c.text.strip())]
        if len(names) != 1 or len(amounts) != 1:
            return []
        seen.add(names[0].text.strip().casefold())
        mass += Decimal(amounts[0].text.replace(",", ""))
        support.extend(
            Clue("SUBTOTAL_MEMBER", c.text, c.row, c.col) for c in (names[0], amounts[0])
        )
    return support if seen == set(parts) and mass == Decimal(w.ore.raw.replace(",", "")) else []


def row_class(text: str) -> tuple[str | None, str | None]:
    """Independent class and aggregation labels, with no position assumptions."""
    return _category(_matches(text))


def project_column(header: str) -> bool:
    return bool(re.fullmatch(r"(?:project|asset)(?: name)?", header.split(" | ")[-1].strip(), re.I))


def cutoff_column(header: str, *, band: bool = False) -> bool:
    return any(
        _CUTOFF.search(part) and len(part.split()) <= 6
        for part in header.split(" | ")[1 if band else 0 :]
    )


def multiple_periods(text: str) -> bool:
    return len(set(_PERIOD.findall(text))) > 1


def table_kind(title: str, headers: str, labels: str, body: str, variable: bool) -> str:
    heading = title + " " + headers
    if _PEER.search(heading) or (
        re.search(r"\b(?:company|issuer|operator)\b", headers, re.I)
        and re.search(r"\b(?:project|asset|source|ticker)\b", headers, re.I)
    ):
        return "PEER_COMPARISON"
    if _RESERVE.search(heading) or _RESERVE.search(body):
        return "ORE_RESERVE"
    if _TARGET.search(heading):
        return "EXPLORATION_TARGET"
    if re.search(r"\b(?:comparison|comparative|compared (?:with|to)|vs\.?)\b", heading, re.I):
        if multiple_periods(heading):
            return "PERIOD_COMPARISON"
        return "AMBIGUOUS_COMPARISON"
    if _DELTA.search(labels) or re.search(
        r"\b(?:change in|changes in|movement in|reconciliation of)\b", title, re.I
    ):
        return "CHANGE"
    if _SENSITIVE.search(heading):
        return "CUTOFF_SENSITIVITY"
    if variable:
        return "MULTIPLE_CUTOFFS"
    if _ALT.search(heading + " " + labels):
        return "ALTERNATIVE"
    if _RESOURCE.search(heading):
        return "MINERAL_RESOURCE"
    return "UNKNOWN"


def _heading(lines: list[str], first: int, grouped: bool) -> Clue | None:
    # Last local title only. A preceding table's classification is not a heading.
    for n in range(first - 1, max(0, first - 11), -1):
        line = lines[n - 1].strip()
        if not line or (grouped and SECTION_TITLE.fullmatch(line)):
            continue
        if any(p.search(line) for p in (_RESOURCE, _TARGET, _PEER, _SENSITIVE, _RESERVE)):
            return Clue("TEXT_HEADING", line, n)
        if re.search(r"^\s*(?:table|figure)\s+(?:\d+|[a-z]\b)", line, re.I) or (
            _CLASS.search(line) and re.search(r"\d", line)
        ):
            break
    return None


def ocr_clues(w: Witness, words: tuple[Word, ...]) -> list[Clue]:
    """Read units from the next header band only, never from the nearest data row."""
    for token in (w.ore, w.grade):
        i = token.col
        if (
            i is None
            or not 0 <= i < len(words)
            or words[i].box != token.box
            or words[i].text[token.start : token.end] != token.raw
        ):
            raise ValueError("Unbound OCR cell")
    if w.ore.col == w.grade.col:
        return []
    ref = w.ref.removeprefix("ocr/")
    if not ref.isdecimal() or int(ref) >= len(words):
        raise ValueError("Unbound OCR header")
    anchor = words[int(ref)].box
    height = anchor.bottom - anchor.top
    if height <= 0:
        return []
    clues: list[Clue] = []
    local = [(i, item) for i, item in enumerate(words) if item.confidence >= 0.6]
    titles = [
        (v.box.bottom, i, v.text)
        for i, v in local
        if 0 <= anchor.top - v.box.bottom <= 4 * height
        and any(p.search(v.text) for p in (_RESOURCE, _RESERVE, _SENSITIVE, _TARGET, _PEER))
    ]
    if w.ore.box is None or w.grade.box is None:
        raise ValueError("Unbound OCR cell")
    clues.extend(
        Clue("OCR_ASSAY", text)
        for text in assay_lines(
            v
            for _, v in local
            if anchor.top - 4 * height
            <= v.box.top
            <= max(w.ore.box.bottom, w.grade.box.bottom) + 4 * height
        )
    )
    # A spanning qualifier can sit above the word containing the analyte.
    # Keep it as a veto even if the remaining OCR cells agree with the grid.
    xgrade = (w.grade.box.left + w.grade.box.right) / 2
    for i, v in local:
        if (
            v.box.left <= xgrade <= v.box.right
            and anchor.top - 2 * height <= v.box.top < anchor.top
            and not source_units(v.text)
            and not _RESOURCE.search(v.text)
        ):
            clues.append(Clue("OCR_PARENT", v.text, col=i))
    if titles:
        _, index, title = max(titles)
        clues.append(Clue("OCR_TITLE", title, col=index))
    for token in (w.ore, w.grade):
        if not token.box or source_units(token.header):
            continue
        x = (token.box.left + token.box.right) / 2
        headers = [
            v
            for i, v in local
            if v.text == token.header
            and v.box.left <= x <= v.box.right
            and abs(v.box.top - anchor.top) <= height * 0.65
        ]
        if len(headers) != 1:
            continue
        header = headers[0]
        hits = [
            (i, v)
            for i, v in local
            if v.box.left <= x <= v.box.right
            and header.box.top + height * 0.5 <= v.box.top <= header.box.bottom + height
            and v.box.top < token.box.top
            and re.fullmatch(r"[(\[]?\s*(?:Mt|kt|t|ppm|%|wt%|g/t)\s*[)\]]?", v.text.strip())
        ]
        if len(hits) == 1:
            i, unit = hits[0]
            clues.append(Clue("OCR_UNIT", unit.text, token.col, i))
    return clues


def context(
    t: Table | None,
    w: Witness,
    lines: list[str],
    first: int | None,
    extra: tuple[Clue, ...] = (),
    header_page: int | None = None,
) -> Context:
    clues: list[Clue] = list(extra)
    labels = []
    cutoffs = []
    variable = False
    headers = ""
    body_flags = ""
    if t:
        clues.extend(Clue("CAPTION", x) for x in t.captions)
        headers = " ".join(t.headers)
        band = split_caption(t)
        if band:
            clues.append(Clue("HEADER_BAND", band, row=0))
        body = [c for c in t.cells if not c.header and c.row <= w.row < c.end_row]
        classes = _classes(t, w, body)
        for col, header in enumerate(t.headers):
            if project_column(header):
                cells = [c for c in body if c.col == col and c.end_col == col + 1]
                # A missing or ambiguous project cell cannot inherit the caption.
                value = cells[0].text if len(cells) == 1 else ""
                clues.append(Clue("PROJECT_CELL", value, w.row, col))
        for c in body:
            if c.col in (w.ore.col, w.grade.col) or not c.text.strip():
                continue
            name = _label(t, c)
            if cutoff_column(t.headers[c.col], band=bool(band)):
                name = t.headers[c.col]
                cutoffs.append(name + " = " + c.text)
                values = {
                    v.text.strip()
                    for v in t.cells
                    if not v.header and v.col == c.col and v.text.strip()
                }
                variable |= len(values) > 1
                clues.append(Clue("CUTOFF_CELL", c.text, c.row, c.col))
            elif _SCOPE.search(name) or c.row_header or _DELTA.search(c.text):
                labels.append(c.text)
                clues.append(Clue("SCOPE", c.text, c.row, c.col))
        for c in t.cells:
            if c.header:
                continue
            if _RESERVE.search(c.text) and len(c.text) < 80:
                clues.append(Clue("RESERVE_CLASS", c.text, c.row, c.col))
                body_flags = c.text
                break
        clues.extend(
            Clue("HEADER", h, col=i)
            for i, h in enumerate(t.headers)
            if _RESOURCE.search(h)
            or _RESERVE.search(h)
            or _PEER.search(h)
            or _SENSITIVE.search(h)
            or re.search(r"\b(?:company|project|source|issuer)\b", h, re.I)
        )
        clues.extend(Clue("NOTE", x) for x in t.notes if _CUTOFF.search(x))
        for field, token in (("ORE_HEADER", w.ore), ("GRADE_HEADER", w.grade)):
            if " | " in token.header:
                clues.append(Clue(field, token.header, col=token.col))
        if number := NUMBERED_TOTAL.fullmatch(w.grade.header.split(" | ")[-1]):
            clues.append(Clue("NUMBERED_GRADE", w.grade.header, col=w.grade.col))
            clues.extend(
                Clue("GRADE_NOTE", x) for x in t.notes if re.match(rf"^\s*{number[1]}[.)]?\s+", x)
            )
        elif mark := GRADE_MARK.search(w.grade.header):
            clues.append(Clue("MARKED_GRADE", w.grade.header, col=w.grade.col))
            clues.extend(
                Clue("GRADE_NOTE", x)
                for x in t.notes
                if (symbol := re.match(r"\s*([*†‡]+)", x)) and symbol[1] == mark[1]
            )
    else:
        classes = [Clue("ROW_LABEL", w.label, w.row)] if w.ref != "inline" else []
        if w.line and w.engine == "POPPLER":
            prefix = lines[w.line - 1][: min(w.ore.start, w.grade.start)].strip()
            labels.append(prefix)
            clues.append(Clue("ROW_PREFIX", prefix, w.line))
        headers = " ".join(c.text for c in clues if c.source == "NATIVE_HEADER")
    title_sources = {
        "CAPTION",
        "OCR_TITLE",
        "PARENT_CAPTION",
        "TEXT_HEADING",
        "NATIVE_HEADER",
        "HEADER_BAND",
    }
    grouped = any(c.source == "CLASS_SECTION" for c in classes)
    if (
        first
        and not any(c.source in title_sources or c.source == "HEADER" for c in clues)
        and (heading := _heading(lines, first, grouped))
    ):
        clues.append(heading)
    title = " ".join(c.text for c in clues if c.source in title_sources)
    title += " " + " ".join(c.text for c in classes if c.source == "CLASS_SECTION")
    kind = table_kind(title, headers, " ".join(labels), body_flags, variable)
    # A JORC category with an actual resource class can identify an assemblage
    # table. Never let this fallback override a reserve, target or alternative.
    if t and kind == "UNKNOWN":
        category_columns = [
            i
            for i, h in enumerate(t.headers)
            if re.fullmatch(r"JORC\s*\|\s*(?:category|classification)", h, re.I)
        ]
        if len(category_columns) == 1:
            col = category_columns[0]
            category_cells = [
                c
                for c in t.cells
                if not c.header
                and c.col == col
                and c.end_col == col + 1
                and re.fullmatch(r"measured|indicated|inferred", c.text.strip(), re.I)
            ]
            if category_cells:
                kind = "MINERAL_RESOURCE"
                clues.append(Clue("JORC_CLASS", category_cells[0].text, category_cells[0].row, col))
    for clue in clues:
        if (clue.source in title_sources or clue.source == "NOTE") and _CUTOFF.search(clue.text):
            cutoffs.append(clue.text)
    if (column_scope := column_period(w.grade.header)) and column_period(
        w.ore.header
    ) == column_scope:
        labels.append(column_scope)
        clues.append(Clue("PERIOD_HEADER", column_scope, col=w.grade.col))
    periods = tuple(s for s in labels if _PERIOD.search(s))
    scenario = "UNSPECIFIED"
    if kind in {
        "ALTERNATIVE",
        "CUTOFF_SENSITIVITY",
        "MULTIPLE_CUTOFFS",
        "PERIOD_COMPARISON",
        "CHANGE",
    }:
        scenario = kind
    elif re.search(r"\b(?:historic(?:al)?|prior|previous)\b", title + " " + " ".join(labels), re.I):
        scenario = "HISTORICAL"
    elif periods:
        scenario = "PERIOD"
    elif re.search(r"\b(?:base case|primary scenario)\b", title + " " + " ".join(labels), re.I):
        scenario = "BASE_CASE"
    codes = {code for c in classes if c.source != "CLOSING_SUBTOTAL" for code in _matches(c.text)}
    # A mixed OCR band has no resolved label column. Its raw numbers remain auditable.
    category, role = (None, None) if w.engine == "OCR" and " | " in w.label else _category(codes)
    if t and category is None and (support := _combined_total(t, w, classes, labels)):
        clues.extend(support)
        codes = {"TOTAL" if support[0].source == "COMBINED_TOTAL" else "SUBTOTAL"}
        category, role = _category(codes)
    aggregate = bool({"SUBTOTAL", "TOTAL"} & codes) or any("TOTAL" in _matches(x) for x in labels)
    return Context(
        kind,
        category,
        role,
        aggregate,
        scenario,
        periods,
        tuple(cutoffs),
        tuple(clues + classes),
        w.ref,
        header_page or w.page,
    )


def project_cells(source: TableInput) -> tuple[Passage, ...]:
    """A single named project column can identify a table, never its reporting type."""
    paths = source.header_paths()
    cells = [
        c
        for p in source.parts
        for c in p.semantic_cells()
        if not c.header
        and c.end_col == c.col + 1
        and c.text.strip()
        and project_column(" | ".join(h.text for h in paths.get((p.header_origin, c.col), [])))
    ]
    if len({words(c.text) for c in cells}) != 1:
        return ()
    return (Passage(cells[0].id, "PROJECT_CELL", cells[0].text),)


def introduction(block: Passage) -> bool:
    """Require explicit table language, not a company mention elsewhere in prose."""
    return bool(
        block.kind == "TEXT"
        and len(block.text) <= 600
        and re.search(r"\b(?:mineral resources?|MRE)\b", block.text, re.I)
        and re.search(
            r"^\s*table\s+\d+[a-z]?\s*[:.\-–]|\b(?:following table|table (?:below|follows)|summari[sz]ed below|as follows)\b",
            block.text,
            re.I,
        )
    )


def linked_passages(context: tuple[Passage, ...]) -> tuple[Passage, ...]:
    """Captions and notes belong to the grid. Prose needs a unique table reference."""
    reference = re.compile(r"\btable\s+([a-z]?\d+[a-z]?)\b", re.I)
    captions = [p for p in context if p.kind == "CAPTION"]
    refs = reference.findall(captions[0].text.casefold()) if len(captions) == 1 else []
    return tuple(
        p
        for p in context
        if p.kind in {"CAPTION", "FOOTNOTE"}
        or (
            p.kind in {"TEXT", "SECTION"}
            and len(refs) == 1
            and reference.findall(p.text.casefold()) == refs
        )
    )


def field_notes(path: tuple[str, ...], passages: tuple[Passage, ...]) -> tuple[Passage, ...]:
    """Numbered notes bind to matching header marks, never by reading order."""
    from unicodedata import normalize

    markers = set()
    for label in path:
        if mark := re.search(r"([*†‡]+|[⁰¹²³⁴⁵⁶⁷⁸⁹]+|\[\d+\])(?=\s|$)", label):
            markers.add(normalize("NFKC", mark[1]).strip("[]"))
    result = []
    for p in passages:
        marker = re.match(r"\s*([*†‡]+|\[?\d+\]?)[.)]?\s*", p.text)
        if (
            p.kind == "FOOTNOTE"
            and marker
            and marker[1].strip("[]") not in markers
            and (markers or marker[1][0].isdigit() or marker[1].startswith("["))
        ):
            continue
        result.append(p)
    return tuple(result)


def grade_passage(p: Passage) -> bool:
    """A declared threshold may use a different basket than the reported grade."""
    text = p.text
    mentions = re.findall(r"\bTREO\b", text, re.I)
    if p.kind == "FOOTNOTE" or len(mentions) != 1:
        return bool(mentions)
    threshold = rf"{NUMBER}\s*(?:ppm|%|wt%|g/t)\s*(?:total rare earth oxides?\s*\()?TREO\b(?:\s*[-−]\s*Ce(?:O2)?)?\)?"
    return not re.search(
        rf"(?:{threshold}\s+cut[ -]?off\b|\bcut[ -]?off(?: grade)? (?:of )?{threshold}(?=\s*[.,;)]|\s*$))",
        text,
        re.I,
    )
