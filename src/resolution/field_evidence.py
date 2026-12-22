"""Field observations are a diagnostic view, never a publication or comparison grant."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from extraction.compact import assemble, compact_headings
from extraction.field_mapping import ROLES, Answer, core_choice, mapped_rows, passages
from extraction.semantic import Quantity, verified_unit
from extraction.table_evidence import GridCell, TableInput
from extraction.table_grid import NUMBER, path_roles
from validation.units import UnitNormalizer

from .semantic_validation import FIELD_NAMES, RowCheck, assess, basis_issues, native_panel


@dataclass(frozen=True)
class Observation:
    source_id: str
    page: int
    row_id: str
    concept: Quantity
    evidence_ids: tuple[str, ...]
    header_path: tuple[str, ...]
    raw_value: str | None
    raw_unit: str | None
    normalized_value: Decimal | None
    normalized_unit: str | None
    material: str
    measurement: str
    missing_reason: str | None
    issues: tuple[str, ...]
    row_issues: tuple[str, ...]
    mass_status: str
    comparable: bool = field(default=False, init=False)
    publishable: bool = field(default=False, init=False)

    @property
    def level(self) -> str:
        if self.issues or self.raw_value is None:
            return "L1"
        return "L3" if self.normalized_value is not None else "L2"


def _literal(
    cell: GridCell | None, unit: str | None, issues: list[str]
) -> tuple[str | None, str | None]:
    if not cell or not cell.text.strip():
        issues.append("EMPTY_CELL")
        return None, "EMPTY_CELL"
    if cell.row_section or cell.end_row != cell.row + 1 or cell.end_col != cell.col + 1:
        issues.append("AMBIGUOUS_SPAN")
        return None, "AMBIGUOUS_SPAN"
    if not re.fullmatch(rf"\s*{NUMBER}\s*%?\s*", cell.text):
        issues.append("VALUE_CELL_CONFLICT")
    if cell.text.strip().endswith("%") and unit not in {"%", "wt%"}:
        issues.append("UNIT_EVIDENCE_CONFLICT")
    return cell.text, None


def _selected_columns(
    mapping: dict[str, str], columns: list[list[GridCell]]
) -> Iterator[tuple[int, Quantity, list[GridCell], str | None, list[str]]]:
    """Classify once per header origin, after inference and before reading any rows."""
    roles = path_roles([" | ".join(h.text for h in path) for path in columns])
    for slot, concept in ROLES.items():
        alias = mapping[slot]
        if not alias.startswith("H"):
            continue
        index = int(alias[1:]) - 1
        path = columns[index]
        issues = []
        name = FIELD_NAMES[concept]
        if roles[index] != name or roles.count(name) != 1:
            issues.append("FIELD_EVIDENCE_CONFLICT")
        try:
            unit = verified_unit(concept, path)
        except ValueError as exc:
            unit = None
            issues.append(str(exc))
        if not any(h.end_col == h.col + 1 and h.text.strip() for h in path):
            issues.append("HEADER_PATH_CONFLICT")
        yield index, concept, path, unit, issues


def evaluate(
    source: TableInput,
    answer: Answer,
    pages: dict[int, str],
    names: dict[UUID, set[str]],
    linked: set[UUID],
    *,
    units: UnitNormalizer | None = None,
) -> tuple[Observation, ...]:
    """Cross-check complete rows independently. A failed row never erases source literals."""
    key = source.source_id
    if answer.binding != key:
        raise ValueError("SOURCE_CONFLICT")
    mapping = dict(answer.entries)
    local = (
        compact_headings(source)
        if answer.compact
        else passages(source, raw=answer.row_roles is not None)
    )
    conflicts = tuple(dict.fromkeys(c.code for c in answer.conflicts))
    scope = tuple(local[mapping[k]].id for k in ("title", "project") if mapping[k] != "?")
    checks: dict[str, RowCheck] = {}
    accepted: set[tuple[Quantity, str]] = set()
    failure = "INCOMPLETE_MAPPING"
    try:
        rows = mapped_rows(source, answer)
        secondary = {
            role: mapping[k]
            for k, role in ROLES.items()
            if k not in {"ore", "treo", "contained"} and mapping[k].startswith("H")
        }
        plan = assemble(
            source,
            core_choice(mapping),
            local,
            {a for group in names.values() for a in group},
            row_choices=rows,
            secondary_ids=secondary if rows is not None else None,
        )
        checked = assess(source, plan, pages, names, linked, units=None if conflicts else units)
        checks = {r.row_id: r for r in checked}
        accepted = {(c.field, cell) for c in plan.columns for cell in c.value_ids}
    except ValueError as exc:
        failure = str(exc) if re.fullmatch("[A-Z_]+", str(exc)) else "INVALID_MAPPING"

    paths = source.header_paths()
    results = []
    for part in source.parts:
        parent = next(p for p in source.parts if p.id == part.header_origin)
        columns = [paths.get((parent.id, i), []) for i in range(parent.width)]
        selected = tuple(_selected_columns(mapping, columns))
        # If there is no complete plan, grade observations still need basis evidence.
        fallback_basis = []
        if not checks and any(concept != "ORE_MASS" for _, concept, *_ in selected):
            headers = tuple(" | ".join(h.text for h in path) for path in columns)
            fallback_basis = basis_issues(
                source,
                {k: mapping[k] for k in ("material", "measurement")},
                headers,
                path_roles(list(headers)),
                pages,
            )
        body, native, panel = native_panel(part, parent, pages)
        for row_id, cells in body.items():
            row = checks.get(row_id, RowCheck(row_id, (failure,)))
            if conflicts:
                row = RowCheck(row_id, tuple(dict.fromkeys((*conflicts, *row.issues))))
            literal = " ".join(" ".join(c.text for c in cells).split())
            for index, concept, path, unit, problems in selected:
                issues = [*panel, *problems]
                if native[literal] != 1:
                    issues.append("NATIVE_ROW_CONFLICT")
                evidence = [*scope, *(h.id for h in path)]
                value = next((c for c in cells if c.col <= index < c.end_col), None)
                if value:
                    evidence.append(value.id)
                raw, missing = _literal(value, unit, issues)
                if concept != "ORE_MASS":
                    issues.extend(fallback_basis)
                    if "GRADE_BASIS_CONFLICT" in row.issues:
                        issues.append("GRADE_BASIS_CONFLICT")
                normalized = None
                if not issues and units and raw and unit and value and row.checked:
                    if (concept, value.id) not in accepted:
                        issues.append("FIELD_EVIDENCE_CONFLICT")
                    else:
                        normalized = units.resource_field(
                            FIELD_NAMES[concept], raw.strip().removesuffix("%").strip(), unit
                        )
                results.append(
                    Observation(
                        key,
                        part.page,
                        row_id,
                        concept,
                        tuple(evidence),
                        tuple(h.text for h in path),
                        raw,
                        unit,
                        normalized.normalized_value if normalized else None,
                        normalized.normalized_unit if normalized else None,
                        mapping["material"] if concept != "ORE_MASS" else "UNKNOWN",
                        mapping["measurement"] if concept != "ORE_MASS" else "UNKNOWN",
                        missing,
                        tuple(dict.fromkeys(issues)),
                        row.issues,
                        row.mass_status,
                    )
                )
    return tuple(results)


def supported_pairs(fields: tuple[Observation, ...]) -> frozenset[tuple[str, str]]:
    """Same-row supported literals only. No grade, project or release inference."""
    rows: dict[tuple[str, str], dict[Quantity, str]] = {}
    for f in fields:
        if f.level != "L1" and f.concept in {"ORE_MASS", "TREO"}:
            rows.setdefault((f.source_id, f.row_id), {})[f.concept] = f.evidence_ids[-1]
    return frozenset(
        (row["ORE_MASS"], row["TREO"])
        for row in rows.values()
        if "ORE_MASS" in row and "TREO" in row
    )
