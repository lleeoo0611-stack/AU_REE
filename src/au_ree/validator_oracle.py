"""Offline diagnostic only. Hold the validator fixed and vary the evidence selection."""

import re
from collections import Counter
from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from domain.basis import Measurement, Sample
from extraction.compact import Choice, assemble, column_paths, compact_headings
from extraction.field_mapping import (
    Answer,
    compact_answer,
    core_choice,
    document_request,
    passages,
    table_request,
)
from extraction.semantic_comparison import Projection, from_plan
from extraction.table_evidence import DocumentInput, GridCell, TableInput
from extraction.table_grid import path_roles
from ingestion.national_roster import words
from resolution.field_evidence import evaluate, supported_pairs
from resolution.semantic_validation import FIELD_NAMES, assess
from schemas._base import StrictModel


class Reference(StrictModel):
    """Independently reviewed local aliases, never inferred from the tested readers."""

    source_id: str
    target: UUID
    material: Sample
    measurement: Measurement
    title: str
    project: str
    ore: str
    treo: str
    contained: str
    details: dict[str, Literal["MEASURED", "INDICATED", "INFERRED"]] = Field(min_length=1)


def _reference(src: TableInput, ref: Reference) -> Answer:
    columns = next(iter(column_paths(src, all_headers=True).values()))
    chosen = [ref.ore, ref.treo]
    if ref.contained != "absent":
        chosen.append(ref.contained)
    labels = passages(src)
    body = {
        c.row_id for p in src.parts for c in p.semantic_cells() if not c.header and c.text.strip()
    }
    if (
        len(set(chosen)) != len(chosen)
        or not set(chosen) <= columns.keys()
        or not ref.details.keys() <= body
        or any(p not in labels for p in (ref.title, ref.project))
    ):
        raise ValueError("INVALID_REFERENCE")
    info = dict(
        tag=src.source_id[:24],
        kind="resource",
        title=ref.title,
        project=ref.project,
        ore=ref.ore,
        treo=ref.treo,
        contained=ref.contained,
        material=ref.material,
        measurement=ref.measurement,
        ndpr="?",
        mreo="?",
        u="?",
        th="?",
    )
    return Answer(src.source_id, tuple(info.items()))


def _roles(src: TableInput, choice: Choice) -> dict[str, str]:
    """Report an absent rule match separately. Never change the rule's decision."""
    columns = src.header_paths()
    part = src.parts[0]
    roles = path_roles(
        [
            " | ".join(h.text for h in columns.get((part.header_origin, i), []))
            for i in range(part.width)
        ]
    )
    statuses = {}
    for slot, alias, concept in (("ore", choice.ore, "ORE_MASS"), ("treo", choice.treo, "TREO")):
        name = FIELD_NAMES[concept]
        if alias == "?":
            statuses[slot] = "UNSELECTED"
            continue
        role = roles[int(alias[1:]) - 1]
        if role is None:
            statuses[slot] = "UNKNOWN"
        elif role != name:
            statuses[slot] = "CONTRADICTION"
        elif roles.count(name) > 1:
            statuses[slot] = "AMBIGUOUS"
        else:
            statuses[slot] = "MATCH"
    return statuses


def _pairs(src: TableInput, ref: Reference) -> dict[str, tuple[str, str]]:
    """Exact original intersections. Missing or merged cells are not invented."""
    result = {}
    for part in src.parts:
        cells = {
            (c.row_id, c.col): c.id
            for c in part.semantic_cells()
            if not c.header and c.end_col == c.col + 1 and c.end_row == c.row + 1 and c.text.strip()
        }
        for row in ref.details:
            a, b = (cells.get((row, int(h[1:]) - 1)) for h in (ref.ore, ref.treo))
            if a and b:
                result[row] = (a, b)
    return result


def _score(
    src: TableInput,
    ref: Reference,
    answer: Answer,
    native: dict[int, str],
    names: dict[UUID, set[str]],
    linked: set[UUID],
    *,
    selected: frozenset[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    if answer.binding != src.source_id:
        raise ValueError("SOURCE_CONFLICT")
    choice = core_choice(dict(answer.entries))
    pairs = _pairs(src, ref)
    fields = evaluate(src, answer, native, names, linked, units=None)
    supported = supported_pairs(fields)
    if selected is not None:
        supported = supported & selected
    report: dict[str, Any] = dict(
        expected=len(ref.details),
        intact=len(pairs),
        accepted=0,
        validator_clear=0,
        stage="ASSEMBLY",
        supported_pairs=len(set(pairs.values()) & supported),
        roles=_roles(src, choice),
        mapped=0,
        issues=Counter(),
        field_issues=Counter(i for f in fields if f.row_id in ref.details for i in f.issues),
    )
    try:
        plan = assemble(
            src,
            choice,
            compact_headings(src) if answer.compact else passages(src),
            {alias for group in names.values() for alias in group},
        )
        report["stage"] = "READBACK"
        predicted = from_plan(src, plan).cells
        report["stage"] = "VALIDATION"
        checks = {r.row_id: r for r in assess(src, plan, native, names, linked, units=None)}
    except ValueError as exc:
        code = str(exc) if re.fullmatch("[A-Z_]+", str(exc)) else "INVALID_PLAN"
        report["issues"][code] = len(ref.details)
        return report
    rows = {row.row_id: row for row in plan.rows}
    owner = words(plan.project.quote or "") in names[ref.target]
    for key, category in ref.details.items():
        problems = {c.code for c in answer.conflicts}
        if key not in pairs:
            problems.add("MISSING_INTERSECTION")
        elif selected is not None and pairs[key] not in selected:
            problems.add("GRID_MISS")
        elif pairs[key] not in predicted:
            problems.add("PAIR_MISS")
        else:
            report["mapped"] += 1
        if key not in checks:
            problems.add("NO_ROW_CHECK")
        else:
            problems.update(checks[key].issues)
        if not owner:
            problems.add("TARGET_MISS")
        if key not in rows or rows[key].role != "DETAIL" or rows[key].category != category:
            problems.add("CATEGORY_MISS")
        if not problems:
            report["validator_clear"] += 1
        if key in pairs and pairs[key] not in supported:
            problems.add("PAIR_NOT_SUPPORTED")
        if not problems:
            report["accepted"] += 1
        report["issues"].update(sorted(problems))
    report["stage"] = "VALIDATION" if checks else "NO_ROW_CHECK"
    return report


def compare(
    doc: DocumentInput,
    ref: Reference,
    native: dict[int, str],
    names: dict[UUID, set[str]],
    linked: set[UUID],
    *,
    grid: Projection | None = None,
    compact_raw: str | None = None,
    two_stage_raw: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """Read-only. The grid supplies only cell pairs, so hold other reference facts fixed."""
    matches = [
        t
        for t in doc.tables
        if t.source_id == ref.source_id and t.document_sha256 == doc.document_sha256
    ]
    if len(matches) != 1 or ref.target not in linked or ref.target not in names:
        raise ValueError("SOURCE_CONFLICT")
    src = matches[0]
    oracle = _reference(src, ref)
    result: dict[str, Any] = dict(
        source_id=src.source_id,
        oracle=None,
        two_stage=None,
        grid=None,
        compact=None,
        publishable=False,
        regraded=False,
    )
    if (ref.material, ref.measurement) != ("WHOLE_ORE", "TOTAL"):
        result["scope"] = "OUTSIDE_BASIS"
        return result
    result["scope"] = "IN_SCOPE"
    result["oracle"] = _score(src, ref, oracle, native, names, linked)
    if grid is not None:
        if grid.source_id != src.source_id:
            raise ValueError("SOURCE_CONFLICT")
        index = src.index()
        roles = set()
        for first, second in grid.cells:
            a, b = index.get(first), index.get(second)
            if (
                not isinstance(a, GridCell)
                or not isinstance(b, GridCell)
                or a.header
                or b.header
                or a.row_id != b.row_id
                or a.col == b.col
            ):
                raise ValueError("INVALID_GRID_PAIR")
            roles.add((f"H{a.col + 1}", f"H{b.col + 1}"))
        if len(roles) == 1:
            ore, treo = roles.pop()
            mapped = Answer(
                src.source_id, tuple((dict(oracle.entries) | dict(ore=ore, treo=treo)).items())
            )
            result["grid"] = _score(src, ref, mapped, native, names, linked, selected=grid.cells)
        else:
            result["grid"] = dict(
                stage="AMBIGUOUS_GRID" if roles else "NO_GRID_PAIR", accepted=0, supported_pairs=0
            )
    if compact_raw is not None:
        result["compact"] = _score(
            src, ref, compact_answer(src, compact_raw), native, names, linked
        )
    if two_stage_raw is not None:
        context = document_request(doc).parse(two_stage_raw[0])
        reply = table_request(doc, src, context, legacy=True).parse_fields(two_stage_raw[1])
        result["two_stage"] = _score(src, ref, reply, native, names, linked)
    return result
