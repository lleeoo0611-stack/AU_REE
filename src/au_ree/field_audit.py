"""Read-only field audit. Share one document pass across the selected tables."""

import re
from collections import Counter
from pathlib import Path
from typing import Any
from uuid import UUID

from extraction.field_mapping import ROLES, Request, document_request, table_request
from extraction.local_model import LARGE, complete, load_local
from extraction.logical_evidence import fingerprint
from extraction.table_evidence import DocumentInput
from ingestion.local_importer import Rights
from resolution.field_evidence import evaluate
from validation.units import UnitNormalizer


def audit(
    doc: DocumentInput,
    rights: Rights,
    native: dict[int, str],
    names: dict[UUID, set[str]],
    linked: set[UUID],
    *,
    source_id: str | None,
    fixtures: Path | None,
    weights: Path | None,
    units: UnitNormalizer | None = None,
) -> dict[str, Any]:
    rights.require_local()
    if (fixtures is None) == (weights is None):
        raise ValueError("EXPLICIT_BACKEND_REQUIRED")
    sources = [t for t in doc.tables if source_id is None or source_id == t.source_id]
    if source_id and len(sources) != 1:
        raise ValueError("SOURCE_CONFLICT")
    model = load_local(weights) if weights and sources else None
    trace = []

    def ask(req: Request) -> str:
        raw = (
            (fixtures / "fields" / (req.source_id + ".json")).read_text(encoding="utf8")
            if fixtures
            else complete(model, req.instructions, req.payload, req.schema)
        )
        trace.append(
            dict(
                request=req.source_id,
                contract=fingerprint(req.instructions, req.schema),
                response=fingerprint(raw),
            )
        )
        return raw

    results: list[dict[str, Any]] = []
    try:
        request = document_request(doc)
        context = request.parse(ask(request)) if sources else None
        for table in sources:
            assert context is not None
            record: dict[str, Any] = dict(source_id=table.source_id, level="L1")
            results.append(record)
            try:
                req = table_request(doc, table, context)
                answer = req.parse(ask(req))
                mapping = dict(answer.entries)
                record["unresolved"] = [slot for slot in ROLES if mapping[slot] == "?"]
                record["contained_claim"] = (
                    mapping["contained"] if mapping["contained"] in {"?", "absent"} else "present"
                )
                fields = evaluate(table, answer, native, names, linked, units=units)
                records = {f.row_id: f for f in fields}
                record.update(
                    status="OBSERVED" if fields else "ABSTAIN",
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
    return dict(
        contract="field-audit/1",
        document_id=doc.source_id,
        level=max((r["level"] for r in results), default="L0"),
        tables=results,
        model=LARGE if weights else "mock",
        trace=trace,
        comparable=False,
        publishable=False,
    )
