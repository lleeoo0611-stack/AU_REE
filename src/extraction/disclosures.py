"""Row-level evidence grades. A reading, even a mass match, cannot approve a version."""

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from domain.basis import GradeBasis, Sample, oxide_path, resolve_basis
from domain.checks import component_conflicts, mass_balance
from domain.headers import source_units
from validation.units import Measurement, UnitNormalizer

from .llm_mapper import _category, grid_record
from .ocr_router import Word
from .resource_tables import TableRow
from .source_rows import literal_values
from .table_grid import (
    GRID_ENGINES,
    Witness,
    column_period,
    column_roles,
    header_paths,
    period_view,
)
from .table_parser import Table
from .table_regions import Recovery
from .table_semantics import Decision, grade_basis, interpret

Level = Literal["A", "B", "C", "D"]


def evidence_level(status: str, problems: list[str]) -> Level:
    """Only confirmed, complete disclosure or absence can earn A or B."""
    if any(
        "CONFLICT" in item
        or item in {"ZERO_DENOMINATOR_REVIEW", "MASS_BALANCE_ERROR", "MREO_EXCEEDS_TREO"}
        for item in problems
    ):
        return "D"
    if not problems and status in {"PASS", "NOT_REPORTED"}:
        return "A" if status == "PASS" else "B"
    return "C"


@dataclass(frozen=True)
class Report:
    header: str
    raw: str
    unit: str | None
    col: int
    engine: str


@dataclass(frozen=True)
class OxideCell(Report):
    oxide: str
    denominator: Sample


@dataclass(frozen=True)
class Disclosure:
    candidate_id: str
    page: int
    table_id: str
    row: int
    cells: tuple[Witness, ...]
    basis: GradeBasis
    category: str | None
    row_type: str | None
    ore: Measurement | None
    treo: Measurement | None
    components: tuple[Report, ...]
    oxide_cells: tuple[OxideCell, ...]
    reports: tuple[Report, ...]
    reported_raw: str | None
    reported_kt: Decimal | None
    derived_kt: Decimal | None
    grid_status: str
    mass_status: str
    level: Level
    reasons: tuple[str, ...]
    publishable: bool = field(default=False, init=False)


def compatibility(t: Table | None, w: Witness, d: Decision) -> str:
    """Run the actual per-row formal adapter. No issuer, version or scenario is inferred."""
    if t is None or w.engine != "DOCLING":
        return "NO_DOCLING_ROW"
    try:
        cells, label = grid_record(t, w.row, "TREO")
        fields = {str(f.field): f for f in literal_values(cells, "TREO")}
    except ValueError as exc:
        return str(exc) if re.fullmatch("[A-Z_]+", str(exc)) else "MAPPING_FAILED"
    if _category(label) != d.context.category:
        return "CLASS_CONFLICT"
    for name, reading in (("tonnage_mt", d.ore), ("treo_ppm", d.treo)):
        f = fields.get(name)
        if not f or not reading or (f.value, f.unit) != (reading.raw_value, reading.raw_unit):
            return "GRID_VALUE_MISMATCH"
    return "ROW_COMPATIBLE"


def _reports(t: Table, w: Witness, problems: list[str]) -> list[Report]:
    roles = column_roles(t)
    reports = []
    for index, (role, header) in enumerate(zip(roles, header_paths(t), strict=True)):
        # An unlabelled column can hide a second grade or a reported amount.
        # A blank title cannot prove that the issuer omitted contained TREO.
        if (
            role is None
            and re.fullmatch(r"[\s()|]*(?:Mt|kt|t|ppm|wt%|%)?[\s()|]*", header)
            and any(
                not c.header and c.col <= index < c.end_col and re.search(r"\d", c.text)
                for c in t.cells
            )
        ):
            problems.append("INCOMPLETE_COLUMN_INVENTORY")
        if role != "contained_treo_kt":
            if role is None and (
                re.search(r"\b(?:contained|metal content)\b", header, re.I)
                or ("treo" in header.casefold() and source_units(header) & {"Mt", "kt", "t"})
            ):
                problems.append("UNRESOLVED_CONTAINED_HEADER")
            continue
        if not resolve_basis(header, t.notes + t.captions).usable:
            problems.append("UNRESOLVED_CONTAINED_HEADER")
        if roles.count(role) > 1:
            problems.append("AMBIGUOUS_CONTAINED_COLUMN")
        cells = [
            c
            for c in t.cells
            if not c.header and c.row <= w.row < c.end_row and c.col <= index < c.end_col
        ]
        if len(cells) != 1:
            problems.append("MISSING_CONTAINED_CELL")
        for c in cells:
            if (c.end_row - c.row, c.end_col - c.col) != (1, 1):
                problems.append("AMBIGUOUS_CONTAINED_CELL")
            scales = source_units(header, c.text)
            reports.append(
                Report(
                    t.headers[index],
                    c.text,
                    next(iter(scales)) if len(scales) == 1 else None,
                    index,
                    w.engine,
                )
            )
    return reports


def _oxides(t: Table, w: Witness) -> list[OxideCell]:
    cells = []
    paths = header_paths(t)
    for c in t.cells:
        if c.header or (c.row, c.end_row, c.end_col) != (w.row, w.row + 1, c.col + 1):
            continue
        path = oxide_path(paths[c.col])
        if path is None:
            continue
        units = source_units(paths[c.col], c.text)
        unit = next(iter(units)) if len(units) == 1 else None
        cells.append(OxideCell(t.headers[c.col], c.text, unit, c.col, w.engine, *path))
    return cells


def _components(
    grid: Table, v: Witness, d: Decision, units: UnitNormalizer, problems: list[str]
) -> list[Report]:
    components: list[Report] = []
    roles, headers = column_roles(grid), header_paths(grid)
    for c in grid.cells:
        if (
            c.header
            or not c.row <= v.row < c.end_row
            or roles[c.col] not in {"treo_no_ce_ppm", "mreo_ppm", "ndpr_ppm", "u_ppm", "th_ppm"}
        ):
            continue
        role = roles[c.col]
        scales = source_units(headers[c.col], c.text)
        unit = next(iter(scales)) if len(scales) == 1 else None
        components.append(Report(grid.headers[c.col], c.text, unit, c.col, v.engine))
        if (
            not d.treo
            or not role
            or not unit
            or roles.count(role) != 1
            or c.end_col != c.col + 1
            or c.end_row != c.row + 1
        ):
            problems.append("UNRESOLVED_COMPONENT")
            continue
        try:
            val = units.convert(
                "mass_grade",
                c.text.strip().removesuffix(unit).strip(),
                unit,
                source_basis=role,
                target_basis=role,
            )
        except ValueError:
            problems.append("UNRESOLVED_COMPONENT")
            continue
        problems.extend(
            component_conflicts(
                d.treo.normalized_value,
                without_cerium=val.normalized_value if role == "treo_no_ce_ppm" else None,
                magnetic=val.normalized_value if role == "mreo_ppm" else None,
            )
        )
    return components


def disclosures(
    recovery: Recovery,
    decisions: list[Decision],
    units: UnitNormalizer,
    native: list[TableRow] | None = None,
) -> list[Disclosure]:
    """Record what this row discloses. Never infer absence from an OCR miss or a failed parse."""
    tables = {(t.page, t.ref): t for t in recovery.regions}
    lines = {(n.page, n.line, n.header_sha256): n for n in native or []}
    out = []
    for i, (candidate, d) in enumerate(zip(recovery.candidates, decisions, strict=True)):
        if d.candidate_index != i or d.page != candidate.page or d.line != candidate.line:
            raise ValueError("SEMANTIC_INVENTORY_CONFLICT")
        cells = candidate.evidence
        w = next((v for v in cells if v.engine in GRID_ENGINES), cells[0])
        t = tables.get((d.page, w.ref)) if w.engine in GRID_ENGINES else None
        basis = grade_basis(w, t, d.context)
        problems = [*d.reasons, *basis.issues]
        components: list[Report] = []
        oxides: list[OxideCell] = []
        reports = []
        complete = False
        for v in cells:
            if v.engine in GRID_ENGINES:
                grid = tables[v.page, v.ref]
                period = column_period(v.grade.header)
                if period and period == column_period(v.ore.header):
                    if any(
                        column_period(h) is None
                        and (source_units(h) or re.search(r"\b(?:treo|contained)\b", h, re.I))
                        for h in grid.headers
                    ):
                        problems.append("PERIOD_COLUMN_SCOPE")
                    grid = period_view(grid, period)
                roles = column_roles(grid)
                if roles.count("tonnage_mt") == roles.count("treo_ppm") == 1:
                    complete = True
                scoped = _reports(grid, v, problems)
                if period:
                    scoped = [
                        Report(tables[v.page, v.ref].headers[x.col], x.raw, x.unit, x.col, x.engine)
                        for x in scoped
                        if column_period(tables[v.page, v.ref].headers[x.col]) == period
                    ]
                reports.extend(scoped)
                oxides.extend(_oxides(grid, v))
                components.extend(_components(grid, v, d, units, problems))
            elif (
                v.engine == "POPPLER"
                and (n := lines.get((v.page, v.row, v.ref)))
                and (raw := n.cells.get("contained_treo"))
            ):
                reports.append(Report(raw.header, raw.raw, raw.raw_unit, raw.start, v.engine))
        if not complete and not reports:
            problems.append("INCOMPLETE_COLUMN_INVENTORY")
        values = set()
        for report in reports:
            if not report.unit:
                problems.append("UNRESOLVED_CONTAINED_UNIT")
                continue
            try:
                token = report.raw.strip().removesuffix(report.unit).strip()
                values.add(units.convert("contained_mass", token, report.unit).normalized_value)
            except ValueError:
                problems.append("UNREADABLE_CONTAINED")
        if len(values) > 1:
            problems.append("CONTAINED_WITNESS_CONFLICT")
        reported = next(iter(values)) if len(values) == 1 else None
        status = "REVIEW_REQUIRED"
        derived = None
        if d.ore and d.treo and d.ore.normalized_value > 0 and basis.usable:
            check = mass_balance(
                d.ore.normalized_value,
                d.treo.normalized_value,
                reported,
                missing_reason="NOT_REPORTED"
                if complete and not reports and not problems
                else "UNKNOWN",
            )
            derived = check.calculated_kt
            status = check.status
            if status not in {"PASS", "NOT_REPORTED", "REVIEW_REQUIRED"}:
                problems.append(status)
        else:
            problems.append("MISSING_OR_INCOMPATIBLE_GRADE")
        if any(clue.source == "PERIOD_HEADER" for clue in d.context.evidence) and (
            len(reports) != 1 or status != "PASS" or not complete
        ):
            # A parallel panel cannot prove the absence of a contained column.
            problems.append("PERIOD_COLUMN_SCOPE")
        if d.context.scenario in {"HISTORICAL", "PERIOD"} and not (
            d.context.scenario == "PERIOD"
            and d.context.period
            and all(re.fullmatch("current", item.strip(), re.I) for item in d.context.period)
        ):
            problems.append(d.context.scenario)
        if d.status != "READING" or d.context.row_type != "DETAIL" or d.context.aggregate:
            problems.append("OUTSIDE_DETAIL_SCOPE")
        level = evidence_level(status, problems)
        out.append(
            Disclosure(
                d.candidate_id,
                d.page,
                w.ref,
                w.row,
                cells,
                basis,
                d.context.category,
                d.context.row_type,
                d.ore,
                d.treo,
                tuple(components),
                tuple(oxides),
                tuple(reports),
                reports[0].raw if reports else None,
                reported,
                derived,
                compatibility(t, w, d),
                status,
                level,
                tuple(dict.fromkeys(problems)),
            )
        )
    return out


def evaluate_rows(
    recovery: Recovery,
    pages: list[str],
    units: UnitNormalizer,
    native: list[TableRow],
    ocr: dict[int, tuple[Word, ...]],
) -> tuple[list[Decision], list[Disclosure]]:
    """The same semantic and evidence checks for national and table research."""
    decisions = interpret(recovery, pages, units, ocr=ocr, native=native)
    return decisions, disclosures(recovery, decisions, units, native)
