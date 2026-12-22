"""Independent table-plan checks. No writes, version selection or publication authority."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from uuid import UUID

from domain.basis import resolve_table_basis
from domain.checks import mass_balance
from domain.headers import grade_analyte, inventory_issue, native_basis, source_units
from extraction.semantic import Reading, TablePlan, readback
from extraction.table_context import (
    cutoff_column,
    introduction,
    multiple_periods,
    project_cells,
    project_column,
    row_class,
    table_kind,
)
from extraction.table_evidence import Fragment, GridCell, TableInput
from extraction.table_grid import path_roles
from ingestion.national_roster import words
from validation.units import UnitNormalizer

from .row_projects import matches

FIELD_NAMES = {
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


def _lines(text: str) -> list[str]:
    return [_line(x) for x in text.splitlines() if x.strip()]


def _locations(lines: list[str], key: str) -> list[tuple[int, int]]:
    """Complete line boundaries only. Do not join digits or discard punctuation."""
    if not key:
        return []
    result = []
    for i, line in enumerate(lines):
        if not key.startswith(line):
            continue
        length = len(line)
        j = i + 1
        while j < len(lines) and length < len(key):
            length += 1 + len(lines[j])
            j += 1
        if length == len(key) and " ".join(lines[i:j]) == key:
            result.append((i, j))
    return result


def _caption(text: str) -> str:
    return re.sub(r"(?<=\s)[–—](?=\s)", "-", _line(text))


def _header_band(part: Fragment) -> list[str]:
    groups: dict[int, list[str]] = defaultdict(list)
    for c in part.semantic_cells():
        if c.header:
            groups[c.row].append(c.text)
    return [_line(" ".join(groups[k])) for k in sorted(groups)]


def _corroborated(source: TableInput, pages: dict[int, str]) -> set[str]:
    result = set()
    for p in source.parts:
        lines = [_caption(x) for x in _lines(pages.get(p.page, ""))]
        for b in p.context:
            if b.kind == "OCR":
                continue
            spans = _locations(lines, _caption(b.text))
            if len(spans) != 1:
                continue
            if introduction(b):
                # A prose introduction must immediately precede the header or
                # its caption. Never borrow another table's preceding text.
                end = spans[0][1]
                heads = _locations(lines, _caption(" ".join(_header_band(p))))
                if len(heads) != 1 or end > heads[0][0]:
                    continue
                gap = " ".join(lines[end : heads[0][0]])
                if gap and not any(
                    c.kind == "CAPTION" and _caption(c.text) == gap for c in p.context
                ):
                    continue
            result.add(b.id)
    return result


def _scope(
    source: TableInput,
    plan: TablePlan,
    pages: dict[int, str],
    names: dict[UUID, set[str]],
    linked: set[UUID],
    paths: dict[tuple[str, int], list[GridCell]],
) -> list[str]:
    issues = []
    corroborated = _corroborated(source, pages)
    headings = {
        b.id: b.text
        for p in source.parts
        for b in p.context
        if b.kind in {"CAPTION", "SECTION"} or (introduction(b) and b.id in corroborated)
    }
    project_evidence = headings.copy()
    for project in project_cells(source):
        project_evidence[project.id] = project.text
        # Only eligible alongside a full, independently corroborated body below.
        for p in source.parts:
            if owner := next((c for c in p.cells if c.id == project.id), None):
                line = _line(" ".join(c.text for c in p.cells if c.row_id == owner.row_id))
                if _lines(pages.get(p.page, "")).count(line) == 1:
                    corroborated.add(project.id)
    claim = plan.project
    owners = {pid for pid, aliases in names.items() if words(claim.quote or "") in aliases}
    cutoffs = set()
    for part in source.parts:
        for cell in part.semantic_cells():
            if cell.header:
                continue
            path = " | ".join(c.text for c in paths.get((part.header_origin, cell.col), []))
            if cutoff_column(path):
                cutoffs.add(_line(cell.text))
            if project_column(path) and words(cell.text) not in {
                name for pid in owners for name in names[pid]
            }:
                issues.append("PROJECT_CONFLICT")
    cells = [c for p in source.parts for c in p.semantic_cells()]
    local = [*headings.values(), *(c.text for c in cells if not c.header)]
    if (
        claim.status != "SUPPORTED"
        or not claim.quote
        or len(owners) != 1
        or not owners <= linked
        or not any(
            k in corroborated
            and k in project_evidence
            and claim.quote in project_evidence[k]
            and matches(project_evidence[k], names) == owners
            for k in claim.evidence_ids
        )
        or {pid for text in local for pid in matches(text, names)} != owners
    ):
        issues.append("PROJECT_CONFLICT")
    title = " ".join(headings.values())
    header = " ".join(c.text for c in cells if c.header)
    body = " ".join(c.text for c in cells if not c.header)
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


def basis_issues(
    source: TableInput,
    expected: dict[str, str],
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
    if not grade.usable or any(getattr(grade, key) != value for key, value in expected.items()):
        return ["GRADE_BASIS_CONFLICT"]
    for p in source.parts:
        captions = tuple(b.text for b in p.context if b.kind == "CAPTION")
        lines = _lines(pages.get(p.page, ""))
        label = _line(" ".join(headers))
        spans = _locations(lines, label)
        if len(spans) == 1:
            start, end = spans[0]
            lines[start:end] = [label]
        if not native_basis("\n".join(lines), headers, captions).usable:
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
                FIELD_NAMES[v.quantity], v.raw.strip().removesuffix("%").strip(), v.unit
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


def native_panel(
    part: Fragment, origin: Fragment, pages: dict[int, str]
) -> tuple[dict[str, list[GridCell]], Counter[str], list[str]]:
    """Check the exact same header and panel for row and field audits."""
    common: list[str] = []
    lines = _lines(pages.get(part.page, ""))
    native = Counter(lines)
    header_lines = _lines(pages.get(origin.page, ""))
    body: dict[str, list[GridCell]] = defaultdict(list)
    for c in part.semantic_cells():
        if not c.header:
            body[c.row_id].append(c)
    band = _header_band(origin)
    header = _locations(header_lines, " ".join(band))
    if not band or len(header) != 1 or any(len(_locations(header_lines, h)) != 1 for h in band):
        common.append("NATIVE_HEADER_CONFLICT")
    literals = [_line(" ".join(c.text for c in group)) for group in body.values()]
    # Require exactly one uninterrupted panel. A heading may wrap over
    # several lines, but a row cannot be transplanted or reordered.
    panel = _locations(lines, " ".join(literals))
    if len(panel) != 1 or (
        origin.id == part.id and (len(header) != 1 or header[0][1] != panel[0][0])
    ):
        common.append("NATIVE_PANEL_CONFLICT")
        if len(header) == len(panel) == 1 and header[0][1] != panel[0][0]:
            common.append("NATIVE_ROW_CONFLICT")
    return body, native, common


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
        common += basis_issues(
            source, plan.grade.model_dump(exclude={"evidence_ids"}), headers, roles, pages
        )
        body, native, panel_issues = native_panel(part, origin, pages)
        common += panel_issues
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
                issues.append("NATIVE_ROW_DUPLICATE" if native[literal] else "NATIVE_ROW_MISSING")
            if {c.col for c in cells if c.end_col == c.col + 1} != set(range(part.width)):
                issues.append("INCOMPLETE_COLUMN_INVENTORY")
            for v in by_row[key]:
                col = next(c.col for c in cells if c.id == v.cell_id)
                if col >= len(roles) or roles[col] != FIELD_NAMES[v.quantity]:
                    issues.append("FIELD_EVIDENCE_CONFLICT")
                elif v.quantity == "TREO" and not any(
                    h.id in plan.grade.evidence_ids and grade_analyte(h.text) is not None
                    for h in columns[col]
                ):
                    issues.append("GRADE_EVIDENCE_CONFLICT")
            status = "NOT_CHECKED"
            if not issues and units is not None:
                status, extra = _numeric(by_row[key], units, cells, headers, roles)
                issues.extend(extra)
            results.append(RowCheck(key, tuple(dict.fromkeys(issues)), status))
    return tuple(results)
