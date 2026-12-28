"""Fit whole sections or consecutive row groups into a local model context."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import groupby

from .cell_candidates import normalize_cell
from .table_evidence import GridCell

type Cells = tuple[GridCell, ...]


@dataclass(frozen=True)
class Window:
    cells: Cells
    payload: str
    input_tokens: int
    max_tokens: int


def _groups(cells: Cells) -> Iterator[Cells]:
    """Rows linked by a vertical span must be scheduled together."""
    end = 0
    pending: list[GridCell] = []
    for row, items in groupby(cells, key=lambda c: c.row):
        if pending and row >= end:
            yield tuple(pending)
            pending.clear()
        for cell in items:
            end = max(end, cell.end_row)
            pending.append(cell)
    if pending:
        yield tuple(pending)


def _sections(cells: Cells) -> tuple[Cells, list[list[Cells]]]:
    shared: list[GridCell] = []
    sections: list[list[Cells]] = []
    for group in _groups(cells):
        section = any(c.row_section for c in group)
        if not sections and not section and not _has_values(group):
            shared.extend(group)
            continue
        if not sections or (section and any(_has_values(g) for g in sections[-1])):
            sections.append([])
        sections[-1].append(group)
    return tuple(shared), sections


def _has_values(group: Cells) -> bool:
    return any(not c.header and normalize_cell(c.text).type == "numeric" for c in group)


def _split(
    prefix: Cells, groups: list[Cells], fit: Callable[[Cells], Window | None]
) -> Iterator[Window]:
    # Repeat section headings and unit bands, never data from a previous slice.
    start = 0
    while start < len(groups) and not _has_values(groups[start]):
        prefix += groups[start]
        start += 1
    if start == len(groups):
        raise ValueError("EMPTY_SECTION")

    def attempt(first: int, stop: int) -> Window | None:
        return fit(prefix + tuple(cell for group in groups[first:stop] for cell in group))

    while start < len(groups):
        # Probe exponentially, then bisect to avoid linear scans of growing prefixes.
        lo, hi = start, start + 1
        best = None
        while candidate := attempt(start, hi):
            best, lo = candidate, hi
            if hi == len(groups):
                break
            hi = min(len(groups), start + 2 * (hi - start))
        while hi - lo > 1:
            mid = (hi + lo) // 2
            if candidate := attempt(start, mid):
                best, lo = candidate, mid
            else:
                hi = mid
        if best is None:
            raise ValueError("ROW_EXCEEDS_CONTEXT")
        yield best
        start = lo


def windows(cells: Cells, fit: Callable[[Cells], Window | None]) -> Iterator[Window]:
    """Pack whole adjacent sections before considering cuts within a section."""
    if whole := fit(cells):
        yield whole
        return
    shared, sections = _sections(cells)
    if not sections:
        raise ValueError("NO_BODY_ROWS")
    pending = None
    for groups in sections:
        section = tuple(cell for group in groups for cell in group)
        if pending:
            if combined := fit(pending.cells + section):
                pending = combined
                continue
            yield pending
        pending = fit(shared + section)
        if not pending:
            yield from _split(shared, groups, fit)
    if pending:
        yield pending
