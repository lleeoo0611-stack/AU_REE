"""Optional local research trace. No source words, values, geometry or database access."""

import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID

from extraction.logical_evidence import fingerprint
from ingestion.intake import read_json

from .row_audit import Audit

SCHEMA = "project-audit/1"


def reader_digest() -> str:
    root = Path(__file__).resolve().parents[1]
    paths = sorted(p for p in root.rglob("*.py") if p.is_file())
    return fingerprint(
        [(str(p.relative_to(root)), sha256(p.read_bytes()).hexdigest()) for p in paths]
    )


def _covered(trace: dict[str, Any]) -> set[str]:
    return {pid for pid, p in trace["projects"].items() if p["best_level"] in ("A", "B")}


def report(
    eligible: set[UUID],
    audits: dict[str, tuple[set[UUID], Audit]],
    *,
    ocr: bool,
    cached: set[str],
    diagnostics: Path | None,
    compare_to: Path | None,
) -> dict[str, int]:
    """Write once. Unassigned rows stay at document scope even in a single-project file."""
    inputs = {digest: sorted(map(str, ids)) for digest, (ids, _) in sorted(audits.items())}
    keys = sorted(map(str, eligible))
    docs: dict[str, Any] = {}
    linked: dict[str, list[str]] = defaultdict(list)
    grades: dict[str, Counter[str]] = defaultdict(Counter)
    reasons: dict[str, Counter[str]] = defaultdict(Counter)
    for digest, ids in inputs.items():
        for pid in ids:
            linked[pid].append(digest)
        review = audits[digest][1]
        traces = []
        for r in review.rows:
            if r.project_id is not None:
                if r.project_id not in ids:
                    raise ValueError("Unexpected project evidence")
                grades[r.project_id][r.level] += 1
                reasons[r.project_id].update(r.reasons)
            traces.append(
                dict(
                    page=r.page,
                    project_id=r.project_id,
                    assignment=r.assignment,
                    anchor_kind=r.anchor_kind,
                    anchor_id=r.anchor_id,
                    scope_id=r.scope_id,
                    level=r.level,
                    reasons=r.reasons,
                )
            )
        docs[digest] = dict(
            project_ids=ids, rows=traces, routing=review.routing, pages=review.pages
        )
    projects = {}
    for pid in keys:
        levels = grades[pid]
        best = min(levels, default=None)
        if not linked[pid]:
            stage = "NO_DOCUMENT"
        elif best in ("A", "B"):
            stage = "RESEARCH_EVIDENCE"
        elif best:
            stage = "ROW_VALIDATION"
        elif any(audits[d][1].rows for d in linked[pid]):
            stage = "NO_ATTRIBUTION"
        elif any(audits[d][1].routing.get("layout") for d in linked[pid]):
            stage = "NO_READING"
        else:
            stage = "NO_LAYOUT"
        projects[pid] = dict(
            documents=linked[pid], best_level=best, levels=levels, stage=stage, reasons=reasons[pid]
        )
    snapshot = fingerprint(SCHEMA, keys, inputs, sorted(cached), ocr)
    result: dict[str, Any] = dict(
        schema=SCHEMA,
        reader_sha256=reader_digest(),
        snapshot=snapshot,
        eligible_for_publication=False,
        ocr=ocr,
        cached=sorted(cached),
        projects=projects,
        documents=docs,
    )
    change = {}
    if compare_to:
        old = read_json(compare_to)
        if not isinstance(old, dict):
            raise ValueError("Invalid diagnostic snapshot")
        checksum = old.pop("checksum", None)
        if (
            checksum != fingerprint(old)
            or old.get("schema") != SCHEMA
            or old.get("snapshot") != snapshot
            or sorted(old.get("projects", {})) != keys
        ):
            raise ValueError("Incompatible or changed diagnostic snapshot")
        prior, current = _covered(old), _covered(result)
        result["change"] = dict(
            gained=sorted(current - prior),
            lost=sorted(prior - current),
            retained=sorted(current & prior),
        )
        result["prior_reader_sha256"] = old["reader_sha256"]
        change = {key: len(ids) for key, ids in result["change"].items()}
    if diagnostics:
        result["checksum"] = fingerprint(result)
        with diagnostics.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, sort_keys=True, allow_nan=False)
            stream.write("\n")
    return change
