"""Read-only field audit. Share one document pass across the selected tables."""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any
from uuid import UUID

from extraction import compact as compact_reader
from extraction import table_first as split
from extraction.field_mapping import (
    ROLES,
    Request,
    compact_answer,
    document_request,
    passages,
    table_request,
)
from extraction.local_model import LARGE, complete, load_local
from extraction.logical_evidence import fingerprint
from extraction.semantic_comparison import Projection
from extraction.table_evidence import DocumentInput, TableInput
from ingestion.local_importer import Rights
from resolution.field_evidence import evaluate, supported_pairs
from resolution.row_projects import matches
from validation.units import UnitNormalizer


def _has_data(table: TableInput) -> bool:
    return any(not c.header and c.text.strip() for p in table.parts for c in p.cells)


def audit(
    doc: DocumentInput,
    rights: Rights,
    native: dict[int, str] | Callable[[], dict[int, str]],
    names: dict[UUID, set[str]],
    linked: set[UUID],
    *,
    source_id: str | None,
    fixtures: Path | None,
    weights: Path | None,
    units: UnitNormalizer | None = None,
    compact: bool = False,
    grids: dict[str, Projection] | None = None,
    baseline: Callable[[], dict[str, Projection]] | None = None,
    legacy: bool = False,
    table_first: str | None = None,
) -> dict[str, Any]:
    rights.require_local()
    if (legacy and compact) or (grids is not None and baseline is not None):
        raise ValueError("CONFLICTING_MODES")
    if table_first is not None and (
        table_first not in {"C", "D"} or units is not None or legacy or compact
    ):
        raise ValueError("CONFLICTING_MODES")
    structured = not (legacy or compact or table_first)
    if (fixtures is None) == (weights is None):
        raise ValueError("EXPLICIT_BACKEND_REQUIRED")
    sources = [t for t in doc.tables if source_id is None or source_id == t.source_id]
    if source_id and len(sources) != 1:
        raise ValueError("SOURCE_CONFLICT")
    if grids is not None and any(
        t.source_id not in grids or grids[t.source_id].source_id != t.source_id for t in sources
    ):
        raise ValueError("SOURCE_CONFLICT")
    has_data = any(_has_data(t) for t in sources)
    model = load_local(weights) if weights and has_data else None
    trace = []

    def ask(key: str, instructions: str, payload: str, schema: dict[str, Any]) -> str:
        if fixtures:
            folder = "compact" if compact else "fields"
            raw = (fixtures / folder / (key + ".json")).read_text(encoding="utf8")
        elif compact:
            raw = complete(model, instructions, payload, schema, max_tokens=160)
        elif table_first or structured and "amount" in schema["properties"]:
            limit = min(4096, 320 + 20 * len(schema["properties"]))
            raw = complete(model, instructions, payload, schema, max_tokens=limit)
        else:
            raw = complete(model, instructions, payload, schema)
        trace.append(
            dict(request=key, contract=fingerprint(instructions, schema), response=fingerprint(raw))
        )
        return raw

    def ask_fields(req: Request) -> str:
        return ask(req.source_id, req.instructions, req.payload, req.schema)

    results: list[dict[str, Any]] = []
    pairs_by_table: dict[str, frozenset[tuple[str, str]]] = {}
    try:
        context = None
        if has_data and not compact and not table_first:
            request = document_request(doc)
            context = request.parse(ask_fields(request))
        for table in sources:
            record: dict[str, Any] = dict(source_id=table.source_id, level="L1")
            results.append(record)
            try:
                if not _has_data(table):
                    record.update(status="ABSTAIN", reason="NO_DATA_CELLS")
                    continue
                if table_first:
                    answer = split.select(table, ask_fields)
                elif compact:
                    raw = ask(
                        table.source_id,
                        compact_reader.INSTRUCTIONS,
                        compact_reader.request(table),
                        compact_reader.contract(table),
                    )
                    answer = compact_answer(table, raw)
                else:
                    assert context is not None
                    req = table_request(doc, table, context, legacy=legacy)
                    answer = req.parse_fields(ask_fields(req))
                record["conflicts"] = [asdict(c) for c in answer.conflicts]
                mapping = dict(answer.entries)
                record["unresolved"] = [slot for slot in ROLES if mapping[slot] == "?"]
                record["contained_claim"] = (
                    mapping["contained"] if mapping["contained"] in {"?", "absent"} else "present"
                )
                if callable(native):
                    native = native()
                fields = evaluate(table, answer, native, names, linked, units=units)
                if table_first:
                    record["context_requested"] = False
                    record["header_groups"] = split.grouped_columns(table, answer)
                if table_first == "D":
                    # A caption without any known owner is missing evidence. Never
                    # replace a contradictory named owner with a document hint.
                    owner = mapping["project"]
                    if owner != "?" and not matches(passages(table, raw=True)[owner].text, names):
                        mapping["project"] = "?"
                    candidate = replace(answer, entries=tuple(mapping.items()))
                    before = len(trace)
                    enriched = split.enrich(table, candidate, ask_fields)
                    record["context_requested"] = len(trace) > before
                    if enriched != candidate:
                        answer = enriched
                        fields = evaluate(table, answer, native, names, linked, units=None)
                records = {f.row_id: f for f in fields}
                pairs = supported_pairs(fields)
                pairs_by_table[table.source_id] = pairs
                if answer.row_roles is not None:
                    record["row_decisions"] = Counter(v for _, v in answer.row_roles)
                    record["clear_detail_pairs"] = len(
                        supported_pairs(tuple(f for f in fields if not f.row_issues))
                    )
                status = "OBSERVED" if fields else "ABSTAIN"
                if answer.conflicts:
                    status = "PARTIAL" if fields else "CONFLICT"
                record.update(
                    supported_pairs=len(pairs),
                    status=status,
                    level=max((f.level for f in fields), default="L1"),
                    levels=Counter(f.level for f in fields),
                    by_concept={
                        concept: Counter(f.level for f in fields if f.concept == concept)
                        for concept in sorted({f.concept for f in fields})
                    },
                    missing=Counter(f.missing_reason for f in fields if f.missing_reason),
                    field_issues=Counter(i for f in fields for i in f.issues),
                    row_issues=Counter(i for f in records.values() for i in f.row_issues),
                    mass=Counter(f.mass_status for f in records.values()),
                )
            except ValueError as exc:
                reason = str(exc) if re.fullmatch("[A-Z_]+", str(exc)) else "INVALID_MAPPING"
                record.update(status="REJECTED", reason=reason)
    finally:
        if model is not None:
            model.close()
    # Baseline rules never select, filter or seed a model request.
    if baseline is not None:
        grids = baseline()
    if grids is not None:
        for record in results:
            key = record["source_id"]
            if key not in grids or grids[key].source_id != key:
                raise ValueError("SOURCE_CONFLICT")
            record["grid_pairs"] = len(grids[key].cells)
            if key in pairs_by_table:
                record["shared_pairs"] = len(grids[key].cells & pairs_by_table[key])
    return dict(
        contract="table-first/1"
        if table_first
        else "field-audit/3"
        if structured
        else "field-audit/2",
        reader=table_first
        or ("structured" if structured else "compact" if compact else "document"),
        document_id=doc.source_id,
        level=max((r["level"] for r in results), default="L0"),
        tables=results,
        model=LARGE if weights else "mock",
        trace=trace,
        comparable=False,
        publishable=False,
    )
