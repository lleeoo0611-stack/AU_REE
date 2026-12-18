"""Ground structured outputs in layout source cells before any arithmetic."""

import re
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field, PositiveInt

from domain.basis import resolve_basis
from domain.headers import _UNIT as _UNIT
from domain.headers import grid_field as header_field
from domain.headers import source_units
from ingestion.golden import Digest
from ingestion.registry import content_id
from schemas import EstimateSet, Evidence, MineralResource
from schemas._base import StrictModel, Text
from schemas.scalars import Basket
from validation.checks import mass_balance
from validation.units import UnitNormalizer

from .llm_provider import Candidate, FieldName, RawValue, TableKind
from .table_context import context as table_context
from .table_grid import column_roles, grid_rows, header_paths
from .table_parser import Box, Table


class Context(StrictModel):
    """Independent catalogue/analyst constraints. A model cannot assign these IDs or permissions."""

    project: Text
    deposit: Text
    estimate: EstimateSet
    table_type: TableKind
    oxide_basis: Text
    mreo_definition: Basket | None = None
    same_sample_basis: bool = False
    not_reported: list[FieldName] = Field(default_factory=list)

    @property
    def cutoff(self) -> str | None:
        e = self.estimate
        parts = (e.cutoff_value, e.cutoff_unit, e.cutoff_basis)
        if all(x is None for x in parts):
            return None
        if any(x is None or not str(x).strip() for x in parts):
            raise ValueError("CUTOFF_MAPPING_ERROR")
        return " ".join(map(str, parts))


class SourceCell(StrictModel):
    header: Text
    text: str
    box: Box | None = None
    method: Literal["DOCLING", "OCR"] = "DOCLING"
    original_header: str | None = None
    bare_ore: bool = False

    def field(self, basis: str) -> FieldName | None:
        if self.bare_ore and re.fullmatch(r"(?:Mt|kt|t|\((?:Mt|kt|t)\))", self.header.strip()):
            return "tonnage_mt"
        return header_field(self.header, basis)


class Record(StrictModel):
    sha256: Digest
    context: Context
    page_number: PositiveInt
    table_id: Text
    row: int = Field(ge=0)
    label: Text
    cells: list[SourceCell]
    notes: list[str] = Field(default_factory=list)

    @property
    def record_id(self) -> UUID:
        # A change of output, model, reviewer or claimed category cannot reset the retry budget.
        return uuid5(content_id(self.sha256), f"{self.page_number}/{self.table_id}/{self.row}")

    def has_resource_signal(self, page_text: str) -> bool:
        """A contradictory OTHER route cannot silently drop a mapped resource row."""
        return bool(
            self.context.table_type == "MINERAL_RESOURCE"
            and re.search(r"\b(?:mineral\s+resources?|MRE)\b", page_text, re.I)
            and re.search(r"\bTREO\b", page_text, re.I)
            and {"tonnage_mt", "treo_ppm"}
            <= {c.field(self.context.oxide_basis) for c in self.cells}
        )

    def prompt(self) -> dict[str, object]:
        cells = []
        for cell in self.cells:
            units = source_units(cell.header, cell.text)
            cells.append(
                dict(
                    cell.model_dump(mode="json"),
                    field_hint=cell.field(self.context.oxide_basis),
                    unit_hint=next(iter(units)) if len(units) == 1 else None,
                )
            )
        return dict(
            project=self.context.project,
            deposit=self.context.deposit,
            scenario=self.context.estimate.scenario_id,
            cutoff=self.context.cutoff,
            table_type=self.context.table_type,
            page=self.page_number,
            table=self.table_id,
            row=self.row,
            label=self.label,
            cells=cells,
            notes=self.notes,
        )


def _category(label: str) -> str:
    name = re.sub(r"\s+", "", label).casefold()
    aliases = {
        "measured": "MEASURED",
        "indicated": "INDICATED",
        "inferred": "INFERRED",
        "total": "TOTAL",
        "m+i": "MEASURED_INDICATED",
        "measured+indicated": "MEASURED_INDICATED",
        "measured&indicated": "MEASURED_INDICATED",
        "measuredandindicated": "MEASURED_INDICATED",
    }
    return aliases.get(name, "UNCLASSIFIED")


def grid_record(table: Table, row: int, basis: str) -> tuple[list[SourceCell], str]:
    """Keep only single-column cells with resolved headers. Row IDs are local to the page."""
    cells = []
    labels = []
    roles = column_roles(table, basis)
    paths = header_paths(table)
    if any(
        re.search(r"\b(?:historical|historic|previous|prior)\b", title, re.I)
        for title in table.captions
    ) or any(
        not c.header
        and c.row <= row < c.end_row
        and re.fullmatch(r"period|year|date", paths[c.col].strip(), re.I)
        and c.text.strip().casefold() != "current"
        for c in table.cells
    ):
        raise ValueError("PERIOD_SCOPE_CONFLICT")
    required = {i for i, role in enumerate(roles) if role}
    if any(roles.count(role) > 1 for role in roles if role):
        raise ValueError("HEADER_MAPPING_ERROR")
    if any(
        roles[i] in {"treo_ppm", "contained_treo_kt"}
        and not resolve_basis(paths[i], table.notes + table.captions).usable
        for i in required
    ):
        raise ValueError("SEMANTIC_BASIS_CONFLICT")
    seen: set[int] = set()
    for c in table.cells:
        if c.header or not c.row <= row < c.end_row:
            continue
        if c.end_col != c.col + 1 or c.end_row != c.row + 1:
            if required.intersection(range(c.col, c.end_col)):
                raise ValueError("INSUFFICIENT_EVIDENCE")
            continue
        if c.col in seen:
            raise ValueError("HEADER_MAPPING_ERROR")
        seen.add(c.col)
        h = paths[c.col]
        if _category(c.text) != "UNCLASSIFIED":
            if c.col in required:
                raise ValueError("SEMANTIC_AMBIGUITY")
            labels.append(c.text)
        elif h:
            cells.append(
                SourceCell(
                    header=h,
                    text=c.text,
                    box=c.box,
                    original_header=table.headers[c.col] if h != table.headers[c.col] else None,
                    bare_ore=roles[c.col] == "tonnage_mt" and header_field(h, basis) is None,
                )
            )
    if not required.issubset(seen):
        raise ValueError("INSUFFICIENT_EVIDENCE")
    # Only a physically present class supported by this grid may supply the label.
    if len(labels) != 1:
        witnesses = [w for w in grid_rows(table, []) if w.row == row]
        if len(witnesses) == 1:
            local = table_context(table, witnesses[0], [], None)
            scope_total = any(
                c.source == "SCOPE" and c.text.strip().casefold() == "total" for c in local.evidence
            )
            if local.row_type in {"DETAIL", "COMBINED_CATEGORY"} and (
                not local.aggregate or scope_total
            ):
                support = [
                    c.text
                    for c in local.evidence
                    if c.source in {"CLASS_CELL", "CLASS_SECTION", "CLASS_BLOCK"}
                    and _category(c.text) == local.category
                ]
                if support and (
                    not labels
                    or (
                        scope_total
                        and len(labels) == 2
                        and support[0] in labels
                        and "TOTAL" in {_category(x) for x in labels}
                    )
                ):
                    labels = [support[0]]
    if len(labels) != 1:
        raise ValueError("SEMANTIC_AMBIGUITY")
    return cells, labels[0]


def from_table(table: Table, row: int, context: Context, digest: str) -> Record:
    cells, label = grid_record(table, row, context.oxide_basis)
    return Record(
        sha256=digest,
        context=context,
        page_number=table.page,
        table_id=table.ref,
        row=row,
        label=label,
        cells=cells,
        notes=list(table.captions + table.notes),
    )


class Validated(StrictModel):
    resource: MineralResource
    evidence: list[Evidence]
    mass_status: Literal["PASS", "NOT_REPORTED"]
    missing: dict[str, str]


class MappingError(ValueError):
    def __init__(self, code: str, field: str = "record", pct: Decimal | None = None):
        super().__init__(code)
        self.field = field
        self.pct = pct


def source_number(cell: SourceCell, unit: str) -> str:
    """Accept one source unit prefix or suffix, never strip units between digits."""
    text = cell.text.strip()
    if text.startswith(unit):
        text = text.removeprefix(unit).strip()
    elif text.endswith(unit):
        text = text.removesuffix(unit).strip()
    if _UNIT.search(text):
        raise MappingError("INSUFFICIENT_EVIDENCE")
    return text


def _resolve(record: Record, value: RawValue) -> SourceCell:
    matches = [c for c in record.cells if c.header == value.header]
    if len(matches) != 1 or not value.value.strip():
        raise MappingError("INSUFFICIENT_EVIDENCE", value.field)
    cell = matches[0]
    if cell.method == "OCR" and not cell.box:
        raise MappingError("INSUFFICIENT_EVIDENCE", value.field)
    units = source_units(cell.header, cell.text)
    if units != {value.unit}:
        raise MappingError("UNIT_ERROR", value.field)
    if source_number(cell, value.unit) != value.value:
        raise MappingError("INSUFFICIENT_EVIDENCE", value.field)
    if cell.field(record.context.oxide_basis) != value.field:
        raise MappingError("HEADER_MAPPING_ERROR", value.field)
    return cell


def validate_row(
    record: Record, item: Candidate, units: UnitNormalizer, *, model: str | None = None
) -> Validated:
    context = record.context
    e = context.estimate
    if content_id(record.sha256) != e.document_id or not item.values:
        raise MappingError("INSUFFICIENT_EVIDENCE")
    resolved = [(v, _resolve(record, v)) for v in item.values]
    if any(
        v.field in {"treo_ppm", "contained_treo_kt"}
        and not resolve_basis(v.header, tuple(record.notes)).usable
        for v in item.values
    ):
        raise MappingError("SEMANTIC_BASIS_CONFLICT", "treo_ppm")
    if item.project != context.project or item.deposit != context.deposit:
        raise MappingError("ESTIMATE_CONFLICT")
    if (
        item.scenario != e.scenario_id
        or item.cutoff != context.cutoff
        or e.is_primary_scenario is None
    ):
        raise MappingError("CUTOFF_MAPPING_ERROR")
    if context.table_type != "MINERAL_RESOURCE" or item.table_type != context.table_type:
        raise MappingError("ESTIMATE_CONFLICT")
    if item.category == "UNCLASSIFIED" or _category(record.label) != item.category:
        raise MappingError("SEMANTIC_AMBIGUITY", "category")
    rid = uuid5(e.estimate_set_id, str(record.record_id))
    proof = []
    values: dict[str, Decimal] = {}
    for raw, cell in resolved:
        field = raw.field
        if field in values:
            raise MappingError("HEADER_MAPPING_ERROR", field)
        kind = (
            "ore_mass"
            if field == "tonnage_mt"
            else "contained_mass"
            if field.startswith("contained")
            else "mass_grade"
        )
        try:
            measure = units.convert(
                kind, raw.value, raw.unit, source_basis=field, target_basis=field
            )
        except ValueError as exc:
            raise MappingError("UNIT_ERROR", field) from exc
        values[field] = measure.normalized_value
        box = cell.box
        proof.append(
            Evidence(
                evidence_id=uuid5(rid, raw.model_dump_json()),
                document_id=e.document_id,
                page_number=record.page_number,
                table_id=record.table_id,
                row_label=record.label,
                column_header=cell.original_header or cell.header,
                bounding_box=[Decimal(str(n)) for n in (box.left, box.top, box.right, box.bottom)]
                if box
                else None,
                field_name=field,
                raw_value=raw.value,
                raw_unit=raw.unit,
                normalized_value=measure.normalized_value,
                normalized_unit=measure.normalized_unit,
                extraction_method=cell.method,
                extraction_version="W5",
                model_id=model,
            )
        )

    expected = [k for c in record.cells if (k := c.field(context.oxide_basis))]
    if len(set(expected)) != len(expected):
        raise MappingError("HEADER_MAPPING_ERROR")
    if any(
        c.field(context.oxide_basis) in context.not_reported
        and c.text.strip() not in ("", "-", "—", "N/A")
        for c in record.cells
    ):
        raise MappingError("MISSING_VALUE_CONFLICT")
    if set(context.not_reported) & values.keys():
        raise MappingError("MISSING_VALUE_CONFLICT")
    for needed in ("tonnage_mt", "treo_ppm", *expected, "contained_treo_kt"):
        if needed not in values and (
            needed in ("tonnage_mt", "treo_ppm") or needed not in context.not_reported
        ):
            raise MappingError("INSUFFICIENT_EVIDENCE", needed)
    if "mreo_ppm" in values and not (context.mreo_definition and context.same_sample_basis):
        raise MappingError("NOT_COMPARABLE", "mreo_ppm")
    check = mass_balance(values["tonnage_mt"], values["treo_ppm"], values.get("contained_treo_kt"))
    if check.status not in ("PASS", "NOT_REPORTED"):
        raise MappingError(
            check.status,
            "contained_treo_kt",
            check.relative_error * 100 if check.relative_error is not None else None,
        )
    total = item.category == "TOTAL"
    row_type = (
        "TOTAL"
        if total
        else "COMBINED_CATEGORY"
        if item.category == "MEASURED_INDICATED"
        else "DETAIL"
    )
    resource = MineralResource.model_validate(
        dict(
            resource_id=rid,
            estimate_set_id=e.estimate_set_id,
            category=item.category,
            row_type=row_type,
            is_total=total,
            oxide_basis=context.oxide_basis,
            mreo_definition=context.mreo_definition,
            evidence_ids=[ev.evidence_id for ev in proof],
            validation_status="VALIDATED",
            **values,
        )
    )
    missing = {
        k: ("NOT_REPORTED" if k in context.not_reported else "UNKNOWN")
        for k in MineralResource.model_fields
        if k.endswith(("_ppm", "_kt")) and k not in values
    }
    return Validated(
        resource=resource,
        evidence=proof,
        mass_status="PASS" if check.status == "PASS" else "NOT_REPORTED",
        missing=missing,
    )
