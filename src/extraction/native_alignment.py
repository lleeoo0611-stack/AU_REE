"""Recover only table-local relations witnessed independently in layout text."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import groupby

from domain.headers import research_column

from .cell_candidates import normalize_cell
from .logical_evidence import fingerprint
from .table_evidence import GridCell
from .table_grid import CLASS_HEADER, NUMBER, NUMBERED_TOTAL

_CATEGORY = re.compile(r"\b(?:Measured|Indicated|Inferred)\b", re.I)
_TOTAL = re.compile(r"\b(?:sub[ -]?)?total(?:\d+)?\b", re.I)


@dataclass(frozen=True)
class NativeMatch:
    anchor: GridCell
    category: str
    headings: tuple[GridCell, ...]
    line_hash: str


@dataclass(frozen=True)
class _Line:
    domain: str | None
    category: str
    values: tuple[str, ...]
    raw: str


def _compact(text: str) -> str:
    return "".join(text.split())


def _body(text: str, headers: list[GridCell]) -> list[str]:
    """Require the complete heading sequence, allowing one wrapped auxiliary heading."""
    labels = [_compact(c.text) for c in headers if c.text.strip()]
    complete = "".join(labels)
    lines = text.splitlines()
    hits = []
    for i, line in enumerate(lines):
        key = _compact(line)
        if not key:
            continue
        if key == complete:
            hits.append(i + 1)
        elif 0 < i < len(lines) - 1:
            wrapped = _compact(lines[i - 1] + lines[i + 1])
            if (
                labels.count(wrapped) == 1
                and not research_column(headers[labels.index(wrapped)].text)
                and key == "".join(x for x in labels if x != wrapped)
            ):
                hits.append(i + 2)
    return lines[hits[0] :] if len(hits) == 1 else []


def _lines(body: list[str]) -> list[_Line]:
    """Stop at foreign text. Never concatenate distinct labels above a shared total."""
    result: list[_Line] = []
    group: list[_Line] = []
    domain = ""
    for raw in body:
        if not raw.strip():
            continue
        if _TOTAL.search(raw):
            if not re.match(r"^\s*(?:sub[ -]?)?total(?:\d+)?(?:\s|$)", raw, re.I):
                break
            if len({r.domain for r in group if r.domain}) > 1:
                # The two readers cannot distinguish a wrapped name from two domains.
                group = [_Line(None, r.category, r.values, r.raw) for r in group]
            result.extend(group)
            group = []
            domain = ""
            continue
        classes = list(_CATEGORY.finditer(raw))
        if not classes and all(re.fullmatch(NUMBER, x) for x in raw.split()):
            continue
        if len(classes) != 1:
            break
        (label,) = classes
        prefix = raw[: label.start()].strip()
        if prefix:
            domain = prefix
        tokens = tuple(raw[label.end() :].split())
        if not tokens:
            continue
        if not all(re.fullmatch(NUMBER, x) for x in tokens):
            break
        group.append(_Line(domain, label.group(), tokens, raw))
    return result + group


def align(cells: list[GridCell], text: str) -> dict[int, NativeMatch | None]:
    """Absent = original grid. None = damaged or ambiguous. Match = verified association."""
    headers = [c for c in cells if c.header and c.text.strip()]
    if len({c.row for c in headers}) != 1 or any(
        c.end_col != c.col + 1 or c.row_section for c in headers
    ):
        return {}
    labels = [h for h in headers if CLASS_HEADER.search(h.text)]
    if len(labels) > 1:
        return {}
    metrics = tuple(h for h in headers if not labels or h.col > labels[0].col)
    roles = [role[0] if (role := research_column(h.text)) else None for h in metrics]
    if roles.count("tonnage") != 1 or roles.count("treo") != 1:
        return {}
    mass, grade = roles.index("tonnage"), roles.index("treo")
    width = len(metrics)
    grouped: dict[tuple[str, str], list[_Line]] = defaultdict(list)
    for line in _lines(_body(text, headers)):
        if len(line.values) > max(mass, grade):
            grouped[line.values[mass], line.values[grade]].append(line)

    result: dict[int, NativeMatch | None] = {}
    counts: Counter[tuple[str, str]] = Counter()
    selected: dict[int, tuple[str, str]] = {}
    domains: dict[int, list[GridCell]] = defaultdict(list)
    if labels:
        for cell in cells:
            if cell.col < labels[0].col and cell.text.strip():
                for line_no in range(cell.row, cell.end_row):
                    domains[line_no].append(cell)
    previous: GridCell | None = None
    for row, group in groupby(cells, key=lambda c: c.row):
        band = list(group)
        if any(c.header or c.row_section or _TOTAL.search(c.text) for c in band):
            previous = None
            continue
        values = [c for c in band if normalize_cell(c.text).type == "numeric"]
        classes = [c for c in band if _CATEGORY.search(c.text)]
        if len(classes) == 1:
            anchor = classes[0]
            previous = anchor if len(_CATEGORY.findall(anchor.text)) > 1 else None
        elif (
            not classes
            and previous
            and labels
            and previous.col == labels[0].col
            and row == previous.row + 1
            and not any(c.col == previous.col and c.text.strip() for c in band)
        ):
            anchor = previous
            previous = None
        else:
            continue
        shifted = any(h.col == anchor.col for h in metrics)
        merged = len(_CATEGORY.findall(anchor.text)) > 1
        if shifted or merged:
            result[row] = None
        if len(values) <= max(mass, grade):
            continue
        tokens = tuple(c.text.strip() for c in values)
        key = tokens[mass], tokens[grade]
        counts[key] += 1
        candidates = grouped.get(key, [])
        if len(candidates) != 1 or len(tokens) != width:
            continue
        (match,) = candidates
        if match.values != tokens or any(
            c.end_row != row + 1 or c.end_col != c.col + 1 for c in values
        ):
            continue
        if match.domain is None or (
            domains[row] and _compact(match.domain) != _compact(domains[row][0].text)
        ):
            result[row] = None
            continue
        if not (shifted or merged):
            continue
        if len({h.col - v.col for h, v in zip(metrics, values, strict=True)}) != 1:
            continue
        choices = anchor.text.casefold().split()
        if (
            len(domains[row]) > 1
            or bool(match.domain) != bool(domains[row])
            or len(set(choices)) != len(choices)
            or not all(_CATEGORY.fullmatch(t) for t in choices)
            or match.category.casefold() not in choices
        ):
            continue
        selected[row] = key
        result[row] = NativeMatch(anchor, match.category, metrics, fingerprint(match.raw))
    for row, key in selected.items():
        if counts[key] != 1:
            result[row] = None
    return result


def numbered_grade(cells: list[GridCell], text: str) -> dict[str, tuple[str, ...]]:
    """Witness a detached footnote marker and a separate grade scale in one header.

    The grid alone cannot distinguish a numbered analyte from a flattened value.
    Require one matching native class/tonnage heading and its local unit sequence.
    """
    result: dict[str, tuple[str, ...]] = {}
    lines = [line for line in text.splitlines() if line.strip()]
    for cell in cells:
        if not cell.header:
            continue
        label, _, unit = cell.text.strip().rpartition(" ")
        if not (marker := NUMBERED_TOTAL.fullmatch(f"{label} ({unit})")):
            continue
        peers = [c for c in cells if c.header and c.row == cell.row]
        if sum(c.text == cell.text for c in cells if c.header) != 1:
            continue
        masses = [r[1] for c in peers if (r := research_column(c.text)) and r[0] == "tonnage"]
        if len(masses) != 1 or not any(CLASS_HEADER.search(c.text) for c in peers):
            continue
        # Bind this header to the first complete classification row on both readers.
        first = next(
            (
                c.row
                for c in cells
                if c.row > cell.row and not c.header and _CATEGORY.fullmatch(c.text.strip())
            ),
            None,
        )
        if first is None:
            continue
        body = [c.text.strip() for c in cells if c.row == first and c.text.strip()]
        hits = []
        for i, line in enumerate(lines):
            if not CLASS_HEADER.search(line) or not re.search(r"\btonn(?:es?|age)\b", line, re.I):
                continue
            if not re.search(rf"\bTREO\s+{marker[1]}\s*$", line, re.I):
                continue
            for j, band in enumerate(lines[i + 1 :], i + 1):
                if (
                    _CATEGORY.search(band)
                    or CLASS_HEADER.search(band)
                    or re.search(r"^\s*\d", band)
                ):
                    break
                if re.search(rf"(?<!\w){masses[0]}\s+{re.escape(unit)}(?!\w)", band):
                    witness = next(
                        (
                            s
                            for s in lines[j + 1 :]
                            if _CATEGORY.search(s) or CLASS_HEADER.search(s)
                        ),
                        "",
                    )
                    if witness.split() == body:
                        hits.append((line, band, witness))
                    break
        if len(hits) == 1:
            result[cell.id] = hits[0]
    return result


def trailing_note(cells: list[GridCell], text: str) -> str | None:
    """Only a marked note immediately after a unique first/last row sequence."""
    rows = [
        [c.text.strip() for c in group if c.text.strip()]
        for _, group in groupby(cells, key=lambda c: c.row)
    ]
    body = [
        row
        for row in rows
        if any(_CATEGORY.fullmatch(t) or _TOTAL.fullmatch(t) for t in row)
        and sum(bool(re.fullmatch(NUMBER, t)) for t in row) >= 2
    ]
    if not body:
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    tokens = [line.split() for line in lines]
    # A wrapped label at the start of the row need not be present on the same line.
    first = body[0]
    last = body[-1]
    if tokens.count(first) != 1 or tokens.count(last) != 1:
        return None
    start, finish = tokens.index(first), tokens.index(last)
    if (
        finish < start
        or finish + 1 >= len(lines)
        or any(re.match(r"table\s+\w", line, re.I) for line in lines[start : finish + 1])
    ):
        return None
    note = lines[finish + 1]
    return note if re.match(r"(?:[*†‡]|\d+[.)]\s|notes?:)", note, re.I) else None
