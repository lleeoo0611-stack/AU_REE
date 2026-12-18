"""Independent table-plan checks. No writes, version selection or publication authority."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from uuid import UUID

from domain.basis import resolve_table_basis
from domain.checks import mass_balance
from domain.headers import inventory_issue, native_basis, source_units
from extraction.semantic import Reading, TablePlan, readback
from extraction.table_context import (
    cutoff_column,
    multiple_periods,
    project_column,
    row_class,
    table_kind,
)
from extraction.table_evidence import Fragment, GridCell, TableInput
from extraction.table_grid import path_roles
from ingestion.national_roster import words
from validation.units import UnitNormalizer

from .row_projects import matches

_FIELDS = {
    "ORE_MASS": "tonnage_mt",
    "TREO": "treo_ppm",
    "CONTAINED_TREO": "contained_treo_kt",
    "MREO": "mreo_ppm",
    "NDPR": "ndpr_ppm",
    "U": "u_ppm",
    "TH": "th_ppm",
}


@dataclass(frozen=True)
class RowCheck:
    row_id: str
    issues: tuple[str, ...]
    mass_status: str = "NOT_CHECKED"
    publishable: bool = field(default=False, init=False)
    comparable: bool = field(default=False, init=False)

    @property
    def checked(self) -> bool:
        """A checked literal is still subject to independent version and release gates."""
        return not self.issues and self.mass_status in {"PASS", "NOT_REPORTED"}


def _line(text: str) -> str:
    return " ".join(text.split())


def _scope(
    source: TableInput,
    plan: TablePlan,
    pages: dict[int, str],
    names: dict[UUID, set[str]],
    linked: set[UUID],
    paths: dict[tuple[str, int], list[GridCell]],
) -> list[str]:
    issues = []
    headings = {
        b.id: b.text for p in source.parts for b in p.context if b.kind in {"CAPTION", "SECTION"}
    }
    corroborated = {
        b.id
        for p in source.parts
        for b in p.context
        if b.kind != "OCR"
        and sum(_line(line) == _line(b.text) for line in pages.get(p.page, "").splitlines()) == 1
    }
    claim = plan.project
    owners = {pid for pid, aliases in names.items() if words(claim.quote or "") in aliases}
    cutoffs = set()
    for part in source.parts:
        for cell in part.cells:
            if cell.header:
                continue
            path = " | ".join(c.text for c in paths.get((part.header_origin, cell.col), []))
            if cutoff_column(path):
                cutoffs.add(_line(cell.text))
            if project_column(path) and words(cell.text) not in {
                name for pid in owners for name in names[pid]
            }:
                issues.append("PROJECT_CONFLICT")
    local = [*headings.values(), *(c.text for p in source.parts for c in p.cells if not c.header)]
    if (
        claim.status != "SUPPORTED"
        or not claim.quote
        or len(owners) != 1
        or not owners <= linked
        or not any(
            k in corroborated
            and k in headings
            and claim.quote in headings[k]
            and matches(headings[k], names) == owners
            for k in claim.evidence_ids
        )
        or {pid for text in local for pid in matches(text, names)} != owners
    ):
        issues.append("PROJECT_CONFLICT")
    title = " ".join(headings.values())
    header = " ".join(c.text for p in source.parts for c in p.cells if c.header)
    body = " ".join(c.text for p in source.parts for c in p.cells if not c.header)
    cited = " ".join(
        headings[k] for k in plan.table_evidence if k in corroborated and k in headings
    )
    index = source.index()
    for context in (plan.deposit, plan.effective_date, plan.cutoff, plan.scenario):
        if context.status == "SUPPORTED" and not any(
            k in corroborated and context.quote and context.quote in index[k].text
            for k in context.evidence_ids
        ):
            issues.append("CONTEXT_EVIDENCE_CONFLICT")
    if plan.contained_status == "NOT_REPORTED" and any(
        re.search(r"\b(?:contained|metal content)\b", pages.get(p.page, ""), re.I)
        for p in source.parts
    ):
        issues.append("CONTAINED_STATUS_CONFLICT")
    if (
        plan.table_type != "MINERAL_RESOURCE"
        or table_kind(cited, "", "", "", False) != "MINERAL_RESOURCE"
        or table_kind(title, header, body, body, len(cutoffs) > 1) != "MINERAL_RESOURCE"
        or multiple_periods(title + " " + header)
        or re.search(
            r"\b(?:prior|previous|historical|historic|period|scenario|year)\b",
            title + " " + header,
            re.I,
        )
    ):
        issues.append("TABLE_SCOPE_CONFLICT")
    return issues


def _inventory(
    part: Fragment,
    headers: tuple[str, ...],
    roles: list[str | None],
    plan: TablePlan,
) -> list[str]:
    issues = []
    for header, role in zip(headers, roles, strict=True):
        if role is None:
            if problem := inventory_issue(header, True):
                issues.append(problem)
        elif roles.count(role) != 1:
            issues.append("AMBIGUOUS_COLUMN")
    if not {"tonnage_mt", "treo_ppm"} <= set(roles):
        issues.append("FIELD_EVIDENCE_CONFLICT")
    expected = "SUPPORTED" if "contained_treo_kt" in roles else "NOT_REPORTED"
    if plan.contained_status != expected:
        issues.append("CONTAINED_STATUS_CONFLICT")
    if part.width != len(headers) or any(not h.strip() for h in headers):
        issues.append("INCOMPLETE_COLUMN_INVENTORY")
    return issues


def _basis(
    source: TableInput,
    plan: TablePlan,
    headers: tuple[str, ...],
    roles: list[str | None],
    pages: dict[int, str],
) -> list[str]:
    if roles.count("treo_ppm") != 1:
        return ["FIELD_EVIDENCE_CONFLICT"]
    context = [b for p in source.parts for b in p.context]
    titles = tuple(b.text for b in context if b.kind == "CAPTION")
    notes = tuple(b.text for b in context if b.kind != "CAPTION")
    grade = resolve_table_basis(headers[roles.index("treo_ppm")], headers, titles, notes)
    expected = plan.grade.model_dump(exclude={"evidence_ids"})
    if not grade.usable or any(getattr(grade, key) != value for key, value in expected.items()):
        return ["GRADE_BASIS_CONFLICT"]
    for p in source.parts:
        captions = tuple(b.text for b in p.context if b.kind == "CAPTION")
        if not native_basis(pages.get(p.page, ""), headers, captions).usable:
            return ["GRADE_BASIS_CONFLICT"]
    return []


def _numeric(
    values: list[Reading],
    units: UnitNormalizer,
    cells: list[GridCell],
    headers: tuple[str, ...],
    roles: list[str | None],
) -> tuple[str, tuple[str, ...]]:
    try:
        normalized = {
            v.quantity: units.resource_field(
                _FIELDS[v.quantity], v.raw.strip().removesuffix("%").strip(), v.unit
            ).normalized_value
            for v in values
            if v.quantity in {"TREO", "ORE_MASS", "CONTAINED_TREO"}
        }
    except ValueError:
        return "NOT_CHECKED", ("UNIT_ERROR",)
    ore, grade = normalized["ORE_MASS"], normalized["TREO"]
    if ore <= 0:
        return "NOT_CHECKED", ("INVALID_ORE_MASS",)
    # Include secondary columns even if the model failed to mention them.
    for cell in cells:
        role = roles[cell.col]
        if role in {"treo_no_ce_ppm", "mreo_ppm", "u_ppm", "th_ppm", "ndpr_ppm"}:
            scales = source_units(headers[cell.col], cell.text)
            unit = next(iter(scales)) if len(scales) == 1 else None
            if errors := units.component_issues(grade, role, cell.text, unit):
                return "NOT_CHECKED", errors
            if role != "treo_no_ce_ppm" and cell.id not in {v.cell_id for v in values}:
                return "NOT_CHECKED", ("INCOMPLETE_MAPPING",)
    if "CONTAINED_TREO" not in normalized:
        return "NOT_REPORTED", ()
    result = mass_balance(ore, grade, normalized["CONTAINED_TREO"])
    return result.status, () if result.status == "PASS" else (result.status,)


def assess(
    source: TableInput,
    plan: TablePlan,
    pages: dict[int, str],
    names: dict[UUID, set[str]],
    linked: set[UUID],
    *,
    units: UnitNormalizer | None = None,
) -> tuple[RowCheck, ...]:
    """Read the original cells again. Omitting units disables all resource calculations."""
    values = readback(source, plan)
    if not values:
        return ()
    by_row: dict[str, list[Reading]] = defaultdict(list)
    for reading in values:
        by_row[reading.row_id].append(reading)
    rows = {r.row_id: r for r in plan.rows}
    paths = source.header_paths()
    shared = _scope(source, plan, pages, names, linked, paths)
    results = []
    for part in source.parts:
        origin = next(p for p in source.parts if p.id == part.header_origin)
        columns = [paths.get((origin.id, col), []) for col in range(origin.width)]
        headers = tuple(" | ".join(c.text for c in path) for path in columns)
        roles = path_roles(list(headers))
        common = shared + _inventory(part, headers, roles, plan)
        common += _basis(source, plan, headers, roles, pages)
        lines = [_line(line) for line in pages.get(part.page, "").splitlines() if line.strip()]
        native = Counter(lines)
        header_lines = [
            _line(line) for line in pages.get(origin.page, "").splitlines() if line.strip()
        ]
        body: dict[str, list[GridCell]] = defaultdict(list)
        for c in part.cells:
            if not c.header:
                body[c.row_id].append(c)
        band = []
        for level in sorted({c.row for c in origin.cells if c.header}):
            literal = _line(" ".join(c.text for c in origin.cells if c.header and c.row == level))
            band.append(literal)
            if not literal or header_lines.count(literal) != 1:
                common.append("NATIVE_HEADER_CONFLICT")
        # Match the uninterrupted block, not a row from a different table on the same page.
        panel = band if origin.id == part.id else []
        panel = panel + [_line(" ".join(c.text for c in group)) for group in body.values()]
        if not any(lines[n : n + len(panel)] == panel for n in range(len(lines))):
            common.append("NATIVE_ROW_CONFLICT")
        for key, cells in body.items():
            if key not in rows:
                continue
            row = rows[key]
            issues = common.copy()
            literal = _line(" ".join(c.text for c in cells))
            label = " ".join(c.text for c in cells if c.id in row.evidence_ids)
            expected = row.category, row.role
            if expected != row_class(label) or expected != row_class(literal):
                issues.append("ROW_SCOPE_CONFLICT")
            if row.role != "DETAIL":
                issues.append("OUTSIDE_DETAIL_SCOPE")
            if native[literal] != 1:
                issues.append("NATIVE_ROW_CONFLICT")
            if {c.col for c in cells if c.end_col == c.col + 1} != set(range(part.width)):
                issues.append("INCOMPLETE_COLUMN_INVENTORY")
            for v in by_row[key]:
                col = next(c.col for c in cells if c.id == v.cell_id)
                if col >= len(roles) or roles[col] != _FIELDS[v.quantity]:
                    issues.append("FIELD_EVIDENCE_CONFLICT")
                elif v.quantity == "TREO" and not any(
                    h.id in plan.grade.evidence_ids and "treo" in h.text.casefold()
                    for h in columns[col]
                ):
                    issues.append("GRADE_EVIDENCE_CONFLICT")
            status = "NOT_CHECKED"
            if not issues and units is not None:
                status, extra = _numeric(by_row[key], units, cells, headers, roles)
                issues.extend(extra)
            results.append(RowCheck(key, tuple(dict.fromkeys(issues)), status))
    return tuple(results)
