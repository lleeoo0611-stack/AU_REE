"""Compare two readers at the same cell-address boundary, before research grading."""

import re
from collections import defaultdict
from dataclasses import dataclass

from validation.field_scores import score

from .llm_mapper import grid_record
from .semantic import TablePlan, readback
from .table_evidence import TableInput, _cells
from .table_grid import NUMBER, column_roles
from .table_parser import Table


@dataclass(frozen=True)
class Projection:
    source_id: str
    cells: frozenset[tuple[str, str]]  # ordered (ore cell, total grade cell)


def from_grid(source: TableInput, tables: tuple[Table, ...]) -> Projection:
    """Use the original row adapter, requiring both literal numbers and both roles."""
    pairs = set()
    if len(tables) != len(source.parts):
        raise ValueError("SOURCE_CONFLICT")
    origins = {p.id: p for p in source.parts}
    for part, table in zip(source.parts, tables, strict=True):
        origin = origins[part.header_origin]
        labels = tuple(
            " | ".join(
                h.text.strip()
                for h in origin.cells
                if h.header and h.col <= i < h.end_col and h.text.strip()
            )
            for i in range(origin.width)
        )
        if (
            (table.page, table.ref) != (part.page, part.ref)
            or table.headers != labels
            or (table.header_page or table.page, table.header_source) != (origin.page, origin.ref)
            or tuple(_cells(table, part.id)) != part.cells
            or tuple(b.text for b in part.context if b.kind == "CAPTION") != table.captions
            or tuple(b.text for b in part.context if b.kind == "FOOTNOTE") != table.notes
        ):
            raise ValueError("SOURCE_CONFLICT")
        roles = column_roles(table)
        if any(roles.count(name) != 1 for name in ("tonnage_mt", "treo_ppm")):
            continue
        body: dict[int, dict[str | None, str]] = defaultdict(dict)
        for c in part.cells:
            if (
                not c.header
                and c.end_col == c.col + 1
                and c.end_row == c.row + 1
                and re.fullmatch(rf"\s*{NUMBER}\s*%?\s*", c.text)
            ):
                body[c.row][roles[c.col]] = c.id
        for row, values in body.items():
            if not {"tonnage_mt", "treo_ppm"} <= values.keys():
                continue
            try:
                grid_record(table, row, "TREO")
            except ValueError:
                continue
            pairs.add((values["tonnage_mt"], values["treo_ppm"]))
    return Projection(source.source_id, frozenset(pairs))


def from_plan(source: TableInput, plan: TablePlan) -> Projection:
    body: dict[str, dict[str, str]] = defaultdict(dict)
    for value in readback(source, plan):
        body[value.row_id][value.quantity] = value.cell_id
    return Projection(
        source.source_id, frozenset((r["ORE_MASS"], r["TREO"]) for r in body.values())
    )


def paired(grid: Projection, plan: Projection, gold: Projection | None = None) -> dict[str, object]:
    """Missing labels are unscored. An explicitly empty gold set is a negative control."""
    if grid.source_id != plan.source_id or (gold is not None and gold.source_id != grid.source_id):
        raise ValueError("SOURCE_CONFLICT")
    return dict(
        same=len(grid.cells & plan.cells),
        grid_only=len(grid.cells - plan.cells),
        plan_only=len(plan.cells - grid.cells),
        grid_score=score(list(gold.cells), list(grid.cells)) if gold is not None else None,
        plan_score=score(list(gold.cells), list(plan.cells)) if gold is not None else None,
    )
