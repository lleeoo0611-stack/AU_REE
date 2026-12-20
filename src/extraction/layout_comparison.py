"""Non-authoritative, page-local comparison. Never merge or publish the two layouts."""

from collections.abc import Callable
from dataclasses import replace

from .table_evidence import table_inputs
from .table_parser import Page


def _counts(digest: str, page: Page) -> dict[str, int]:
    invalid = empty = spanning = rows = 0
    for t in page.tables:
        try:
            list(table_inputs(digest, (replace(page, tables=(t,)),)))
        except ValueError:
            invalid += 1
            continue
        body = [c for c in t.cells if not c.header and c.text.strip()]
        rows += len({c.row for c in body})
        empty += int(not body)
        spanning += int(
            any(
                not c.row_section and (c.end_row > c.row + 1 or c.end_col > c.col + 1) for c in body
            )
        )
    return dict(tables=len(page.tables), rows=rows, invalid=invalid, empty=empty, spanning=spanning)


def compare_layout(digest: str, original: Page, retry: Callable[[], Page]) -> dict[str, object]:
    before = _counts(digest, original)
    if not any(before[k] for k in ("invalid", "empty", "spanning")):
        return dict(status="NOT_NEEDED", accurate=before)
    other = retry()
    if (original.number, original.width, original.height) != (
        other.number,
        other.width,
        other.height,
    ):
        raise ValueError("SOURCE_CONFLICT")
    return dict(status="COMPARED", accurate=before, fast=_counts(digest, other))
