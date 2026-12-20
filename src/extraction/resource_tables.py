"""Read-only discovery of resource tables in fixed-width PDF text.

Offsets are zero-based character spans in the *original* layout line; page and
line numbers are one-based. No page numbers, answers or project-specific rules
are supplied to the reader. This module has no path to formal publication.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256

from domain.basis import assay_note, resolve_basis
from domain.checks import component_conflicts, mass_balance
from domain.headers import GRADE_FIELDS, research_column
from validation.units import UnitNormalizer

_SCOPE = re.compile(
    r"\b(?:mineral resources?|resources? estimate|MRE|JORC resources?|rare[ -]earth (?:oxide )?resources?)\b",
    re.I,
)
_STOP = re.compile(
    r"\b(?:ore reserves?|mineral reserves?|proved|probable|exploration targets?|drill results?|assay results?)\b",
    re.I,
)
_TABLE = re.compile(r"\btable\s+(\d+[a-z]?|[a-z])\b", re.I)
_LABEL = re.compile(
    r"\b(measured\s*(?:and|&|\+)\s*indicated|m\s*\+\s*i|measured|indicated|inferred|sub[ -]?total|total)\b",
    re.I,
)
_NUMBER = re.compile(r"(?<!\S)(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?=%?(?:\s|$))")
_TREO = re.compile(r"\bTREO\b", re.I)
# Adjacent names in tight tables can share a single space. Split at a new analyte,
# never at the space inside a unit, a minus-cerium basis or a ratio.
_NAMES = re.compile(
    r"\b(?:TREO|MREO|NdPr|Nd2O3|Pr6O11|Dy\s*2O3|Tb4O7|U|Th|Tonnes?|Tonnage|Mass)\b", re.I
)


@dataclass(frozen=True)
class Cell:
    header: str
    raw: str
    raw_unit: str
    start: int
    end: int
    value: Decimal
    unit: str


@dataclass(frozen=True)
class TableRow:
    page: int
    line: int
    category: str
    header_page: int
    header_start: int
    header_end: int
    header_sha256: str
    row_sha256: str
    cells: dict[str, Cell]
    issues: tuple[str, ...]
    status: str
    summary: bool


@dataclass(frozen=True)
class Rejection:
    page: int
    line: int
    reason: str


@dataclass(frozen=True)
class Discovery:
    rows: list[TableRow]
    rejected: list[Rejection]


@dataclass(frozen=True)
class _Band:
    page: int
    first: int
    last: int
    number: str
    headings: tuple[str, ...]
    digest: str


def _category(raw: str) -> str:
    compact = re.sub(r"[ -]", "", raw.casefold())
    if compact in {"measured", "indicated", "inferred", "total", "subtotal"}:
        return compact.upper()
    return "MEASURED_INDICATED"


def _fragments(line: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    for piece in re.finditer(r"\S+(?: \S+)*", line):
        token = piece.group()
        if re.fullmatch(r"(?:\(ppm\) )+\(ppm\)", token, re.I):
            spans.extend(
                (piece.start() + m.start(), piece.start() + m.end(), m.group())
                for m in re.finditer(r"\S+", token)
            )
            continue
        terms = list(_NAMES.finditer(token))
        prefix = re.match(r"(?:Resource|Category|Class) (?=Million|Tonnes|Mt)", token, re.I)
        parts = [prefix.end() if prefix else 0]
        if (
            len(terms) > 1
            and not re.fullmatch(r"TREO Tonnes?", token, re.I)
            and not re.search(r"[/+]|%\s*(?:of\s+)?TREO", token, re.I)
        ):
            parts.extend(m.start() for m in terms[1:])
        parts.append(len(token))
        for start, end in zip(parts, parts[1:], strict=False):
            fragment = token[start:end].rstrip()
            left = piece.start() + start
            spans.append((left, left + len(fragment), fragment))
    return spans


def _labels(
    band: _Band, row: str, numbers: list[re.Match[str]]
) -> Iterator[tuple[str, str, str, re.Match[str]]]:
    # Project header fragments onto the observed x centres of this row. Refuse
    # unresolved ties rather than shifting following columns left into a gap.
    anchors = [(m.start() + m.end()) / 2 for m in numbers]
    columns: list[list[str]] = [[] for _ in numbers]
    for line in band.headings:
        fragments = _fragments(line)
        # Report exports may left-align all headings and right-align values.
        # Require a complete labelled band with the same pitch; an omitted
        # cell cannot shift its neighbour into the expected position.
        if (
            len(fragments) == len(anchors) + 1
            and re.fullmatch(r"(?:JORC )?(?:Class(?:ification)?|Category)", fragments[0][2], re.I)
            and not re.search(r"(?<!\S)[–—-](?!\S)", row)
        ):
            shifts = [
                p - (left + right) / 2
                for p, (left, right, _) in zip(anchors, fragments[1:], strict=True)
            ]
            pitch = min(right - left for left, right in zip(anchors, anchors[1:], strict=False))
            if max(shifts) - min(shifts) <= pitch * 0.65 and max(map(abs, shifts)) < pitch:
                for col, (_, _, word) in zip(columns, fragments[1:], strict=True):
                    col.append(word)
                continue
        for start, end, part in fragments:
            centre = (start + end) / 2
            nearest = sorted((abs(p - centre), idx) for idx, p in enumerate(anchors))
            delta, index = nearest[0]
            if delta > max(5, len(part) / 2) or delta == nearest[1][0]:
                continue
            columns[index].append(part)
    for parts, match in zip(columns, numbers, strict=True):
        header = " | ".join(parts)
        if re.search(r"\bppm\s{2,}%\s*TREO", " ".join(band.headings), re.I) and re.fullmatch(
            r"%\s*TREO", header, re.I
        ):
            continue
        mapped = research_column(header)
        if mapped is None:
            continue
        name, unit = mapped
        yield name, unit, header, match


def _align(
    band: _Band, row: str, numbers: list[re.Match[str]], units: UnitNormalizer
) -> dict[str, Cell]:
    cells = {}
    for name, unit, header, match in _labels(band, row, numbers):
        if name in cells:
            raise ValueError("DUPLICATE_HEADER")
        if unit == "% TREO":
            cells[name] = Cell(
                header,
                match.group(),
                unit,
                match.start(),
                match.end(),
                Decimal(match.group().replace(",", "")),
                unit,
            )
            continue
        if row[match.end() :].startswith("%") and unit not in {"%", "wt%"}:
            raise ValueError("UNIT_CONFLICT")
        quantity = (
            "mass_grade"
            if name in GRADE_FIELDS
            else "ore_mass"
            if name == "tonnage"
            else "contained_mass"
        )
        value = units.convert(quantity, match.group(), unit, source_basis=name, target_basis=name)
        cells[name] = Cell(
            header,
            match.group(),
            unit,
            match.start(),
            match.end(),
            value.normalized_value,
            value.normalized_unit,
        )
    if not {"tonnage", "treo"} <= cells.keys():
        raise ValueError("HEADER_OR_UNIT_UNRESOLVED")
    return cells


def assay_notes(lines: list[str], line: int) -> tuple[str, ...]:
    """Collect local, explicit measurement qualifiers without crossing a table boundary."""
    notes = []
    for indices in (range(line - 2, -1, -1), range(line, len(lines))):
        for i in indices:
            label = lines[i].strip()
            if (
                _TABLE.match(label)
                or _STOP.search(label)
                or re.match(r"^figure\s+\w+", label, re.I)
            ):
                break
            if assay_note(label):
                notes.append(label)
            elif _SCOPE.search(label) and not _LABEL.match(label):
                break
    return tuple(notes)


def _record(
    band: _Band,
    page: int,
    line: int,
    raw: str,
    category: str,
    cells: dict[str, Cell],
    notes: tuple[str, ...],
) -> TableRow:
    issues = []
    if notes and not resolve_basis(cells["treo"].header, notes).usable:
        issues.append("UNRESOLVED_GRADE_NOTE")
    ore = cells["tonnage"].value
    grade = cells["treo"].value
    if ore <= 0:
        issues.append("ZERO_TONNAGE")
    if any(v.value > 1_000_000 for k, v in cells.items() if k in GRADE_FIELDS):
        issues.append("GRADE_OUT_OF_RANGE")
    if any(v.value > 100 for k, v in cells.items() if k.endswith("_share_pct")):
        issues.append("RATIO_OUT_OF_RANGE")
    issues.extend(
        component_conflicts(
            grade,
            without_cerium=cells["treo_no_ce"].value if "treo_no_ce" in cells else None,
            magnetic=cells["mreo"].value if "mreo" in cells else None,
        )
    )
    if "contained_treo" in cells and ore > 0:
        check = mass_balance(ore, grade, cells["contained_treo"].value)
        if check.status != "PASS":
            issues.append(check.status)
    return TableRow(
        page,
        line,
        category,
        band.page,
        band.first,
        band.last,
        band.digest,
        sha256(raw.encode()).hexdigest(),
        cells,
        tuple(issues),
        "CONFLICT" if issues else "MASS_PASS" if "contained_treo" in cells else "LITERAL_ONLY",
        category in {"TOTAL", "SUBTOTAL", "MEASURED_INDICATED"},
    )


def _header(lines: list[str], start: int, end: int, page: int) -> _Band | None:
    caption = lines[start]
    block = lines[start + 1 : end]
    if not block or not any(_TREO.search(s) for s in block):
        return None
    # Reset to the nearest band, excluding caption narrative and footnotes.
    meaningful = [s for s in block if s.strip()][-7:]
    headings = tuple(s for s in meaningful if len(_fragments(s)) >= 2 or len(s.split()) <= 2)
    if not any(_TREO.search(s) for s in headings):
        return None
    key = _TABLE.search(caption)
    return _Band(
        page,
        start + 1,
        end,
        key[1].lower() if key else "",
        headings,
        sha256("\n".join(lines[start:end]).encode()).hexdigest(),
    )


def _candidates(
    pages: list[str], rejected: list[Rejection]
) -> Iterator[tuple[_Band, int, int, list[str], list[re.Match[str]], str]]:
    """Walk pages once. Carry a band only across a numbered explicit continuation."""
    previous = None
    for page, body in enumerate(pages, 1):
        lines = body.splitlines()
        start = None
        band = None
        blocked = False
        for i, raw in enumerate(lines):
            if _STOP.search(raw) or re.match(
                r"\s*(?:notes?\s*[:.]|source:|footnotes?\b)", raw, re.I
            ):
                band = start = None
                blocked = True
                continue
            table = _TABLE.search(raw)
            if start is not None and re.match(r"\s*FY\d+\b", raw, re.I) and _SCOPE.search(raw):
                continue
            if table or _SCOPE.search(raw):
                continuation = bool(table and re.search(r"\b(?:continued|cont[’']?d)\b", raw, re.I))
                if (
                    continuation
                    and not blocked
                    and previous
                    and table
                    and table[1].lower() == previous.number
                    and i < 8
                ):
                    band = previous
                    start = i
                else:
                    band = None
                    start = i if _SCOPE.search(raw) else None
                continue
            if start is None:
                continue
            if (
                band
                and not _TREO.search(raw)
                and (
                    len(re.findall(r"\b(?:[A-Z][a-z]?\d*O\d+|ppm|kg/t|wt%)\b", raw)) >= 2
                    or re.search(r"\b(?:Tonnes|Tonnage)\b", raw, re.I)
                )
            ):
                # The next block can have the same categories but different analytes.
                # Require fresh table context and units before using those numbers.
                start = band = None
                continue
            if _TREO.search(raw) and band is not None:
                # A repeated header supersedes inherited geometry.
                if band.page == page:
                    start = i - 1
                band = None
            label = _LABEL.search(raw)
            if not label:
                continue
            values = list(_NUMBER.finditer(raw, label.end()))
            if (
                len(values) < 2
                or raw[label.end() : values[0].start()].strip()
                and not re.fullmatch(
                    r"\s{2,}[A-Za-z -]{1,24}\s{2,}", raw[label.end() : values[0].start()]
                )
            ):
                continue
            if band is None:
                band = _header(lines, start, i, page)
            if not band:
                continue
            if _LABEL.search(raw, values[0].end()):
                rejected.append(Rejection(page, i + 1, "MULTIPLE_LABELS"))
                continue
            yield band, page, i, lines, values, _category(label[1])
        previous = band


def literal_headers(pages: list[str]) -> Iterator[tuple[int, int, str, str, str]]:
    """Replay the native table locator without normalisation or arithmetic."""
    for band, page, i, lines, values, _ in _candidates(pages, []):
        labels = [(name, header) for name, _, header, _ in _labels(band, lines[i], values)]
        headers = dict(labels)
        if len(headers) == len(labels) and {"tonnage", "treo"} <= headers.keys():
            yield page, i + 1, lines[i], headers["tonnage"], headers["treo"]


def locate(pages: list[str], units: UnitNormalizer) -> Discovery:
    rows = []
    rejected: list[Rejection] = []
    for band, page, i, lines, values, category in _candidates(pages, rejected):
        raw = lines[i]
        try:
            cells = _align(band, raw, values, units)
        except ValueError as exc:
            rejected.append(Rejection(page, i + 1, str(exc)))
            continue
        notes = assay_notes(lines, i + 1)
        if band.page != page:
            notes += assay_notes(pages[band.page - 1].splitlines(), band.last + 1)
        rows.append(_record(band, page, i + 1, raw, category, cells, notes))
    return Discovery(rows, rejected)
