"""Audit research evidence by verified text line or logical table location. Return diagnostics without source data or write access."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
from uuid import UUID

from contracts.snapshot import config
from extraction.disclosures import Disclosure, Level, evaluate_rows, evidence_level
from extraction.document_layout import LayoutReader, PriorityReader
from extraction.logical_evidence import Anchor, fingerprint
from extraction.native_resources import Observation, scan
from extraction.resource_tables import locate
from extraction.table_grid import GRID_ENGINES
from extraction.table_regions import recover
from extraction.table_semantics import Decision
from ingestion.coverage_planner import FIELDS
from resolution.row_projects import Assignment, assign_project
from validation.units import UnitNormalizer


@dataclass(frozen=True)
class Row:
    candidate_id: str
    page: int
    line: int | None
    table_id: str | None
    row_type: str | None
    project_id: str | None
    assignment: str
    category: str | None
    readers: tuple[str, ...]
    mass_status: str
    level: Level
    reasons: tuple[str, ...]
    anchor_kind: str | None = None
    anchor_id: str | None = None
    scope_id: str | None = None
    publishable: bool = field(default=False, init=False)


@dataclass(frozen=True)
class Audit:
    rows: list[Row]
    pages: list[dict[str, object]]
    tables: dict[str, dict[str, int]]
    routing: dict[str, int] = field(default_factory=dict)


def _scan_issues(obs: Observation) -> list[str]:
    flag = obs.status()
    if flag == "MASS_CONFLICT":
        return ["MASS_BALANCE_ERROR"]
    if flag not in {"MASS_PASS", "LITERAL_ONLY"}:
        return [flag]
    return ["BASIS_UNCONFIRMED"] if "treo_y_ppm" in obs.fields else []


def _compare(obs: Observation, grade: Disclosure, units: UnitNormalizer) -> list[str]:
    """Compare the same literal and scale. Coincidentally equal converted values are insufficient."""
    reasons = _scan_issues(obs)
    if (
        obs.label.upper() in {"INFERRED", "MEASURED", "INDICATED", "TOTAL"}
        and grade.category
        and obs.label.upper() != grade.category
    ):
        reasons.append("CLASS_CONFLICT")
    for prefix, reading in (("tonnage", grade.ore), ("treo", grade.treo)):
        if reading is None:
            continue
        key = next(
            (
                k
                for k in obs.fields
                if k in {prefix + "_mt", prefix + "_t", prefix + "_ppm", prefix + "_pct"}
            ),
            None,
        )
        if key is None:
            continue
        if obs.fields[key] != reading.raw_value:
            reasons.append("VALUE_CONFLICT")
        unit = {"mt": "Mt", "t": "t", "ppm": "ppm", "pct": "%"}[key.split("_")[-1]]
        if reading.raw_unit != unit and not (
            unit == "Mt" and reading.raw_unit.lower() == "million tonnes"
        ):
            reasons.append("UNIT_CONFLICT")
    if "BASIS_UNCONFIRMED" not in reasons:
        for key, scale in (("contained_t", "t"), ("contained_kt", "kt")):
            if key in obs.fields:
                amount = units.convert("contained_mass", obs.fields[key], scale)
                if not grade.reports:
                    reasons.append("INCOMPLETE_COLUMN_INVENTORY")
                elif any(r.unit != scale for r in grade.reports):
                    reasons.append("UNIT_CONFLICT")
                elif amount.normalized_value != grade.reported_kt:
                    reasons.append("CONTAINED_WITNESS_CONFLICT")
    return reasons


def _table_id(digest: str, d: Decision, g: Disclosure) -> str | None:
    """A header's position disambiguates repeated captions. Do not invent tables for prose."""
    if any(c.engine in GRID_ENGINES for c in g.cells):
        anchor = f"grid/{d.page}/{g.table_id}"
    else:
        header = next((c for c in d.context.evidence if c.source == "NATIVE_HEADER"), None)
        if not header:
            return None
        anchor = f"text/{d.context.header_page}/{header.row}/{g.table_id}"
    return sha256(f"{digest}/{anchor}".encode()).hexdigest()


def audit_row(
    key: str,
    n: int,
    line: int | None,
    assignment: Assignment,
    category: str | None,
    readers: set[str],
    status: str,
    issues: list[str],
    *,
    table_id: str | None = None,
    row_type: str | None = None,
    anchor: Anchor | None = None,
    scope_id: str | None = None,
) -> Row:
    if not assignment.project_id or assignment.source == "PAGE_ONLY":
        issues.append(assignment.source)
    return Row(
        key,
        n,
        line,
        table_id,
        row_type,
        assignment.project_id,
        assignment.source,
        category,
        tuple(sorted(readers)),
        status,
        evidence_level(status, issues),
        tuple(dict.fromkeys(issues)),
        anchor.kind if anchor else None,
        anchor.fingerprint if anchor else None,
        scope_id,
    )


def _scope_id(digest: str, d: Decision, grade: Disclosure, link: Assignment) -> str | None:
    """Group within a document, without guessing a formal estimate version."""
    ctx = d.context
    table_id = _table_id(digest, d, grade)
    if table_id is None or not link.project_id or link.source == "PAGE_ONLY":
        return None
    scope = [
        (x.source, x.text)
        for x in ctx.evidence
        if x.source
        in {"SCOPE", "CAPTION", "PARENT_CAPTION", "TEXT_HEADING", "PROJECT_CELL", "CUTOFF_CELL"}
    ]
    return fingerprint(
        digest, link.project_id, table_id, ctx.kind, ctx.scenario, ctx.period, ctx.cutoffs, scope
    )


def audit_rows(
    pages: list[str],
    digest: str,
    names: dict[UUID, set[str]],
    linked: set[UUID],
    *,
    data: bytes,
    layout: LayoutReader | PriorityReader | None = None,
    observations: list[Observation] | None = None,
) -> Audit:
    """Read the full document. A keyword match can add a lead but cannot veto a table."""
    if sha256(data).hexdigest() != digest or not linked or not linked <= names.keys():
        raise ValueError("Invalid research input")
    units = UnitNormalizer(config().domain)
    native = locate(pages, units)
    routing = {}
    if layout is None:
        result = recover(digest, pages, native.rows, {}, {}, {})
        ocr = {}
    else:
        parsed = layout.analyze(data, digest, pages, native.rows)
        result = parsed.recovery
        if result.sha256 != digest:
            raise ValueError("Different layout source")
        ocr = layout.candidate_words(parsed)
        traces = parsed.pages.values()
        routing = dict(
            layout=len(parsed.pages),
            failed=sum("LAYOUT_FAILED" in t.ocr_reasons for t in traces),
            ocr_requests=sum(bool(t.ocr_reasons) for t in traces),
            ocr_suppressed=sum(bool(t.suppressed_ocr) for t in traces),
            ocr_processed=sum(t.word_hash is not None for t in traces),
        )
    decisions, grades = evaluate_rows(result, pages, units, native.rows, ocr)
    quick: dict[tuple[int, int | None], list[Observation]] = defaultdict(list)
    for obs in observations if observations is not None else scan("\f".join(pages)):
        quick[obs.page, obs.line].append(obs)
    slots = Counter((d.page, d.line) for d in decisions)
    rows = []
    for d, g in zip(decisions, grades, strict=True):
        slot = d.page, d.line
        link = assign_project(pages, names, linked, d.page, d.line, d.context)
        readers: set[str] = {w.engine for w in g.cells}
        reasons = list(g.reasons)
        if d.line is not None and slot in quick:
            if slots[slot] == len(quick[slot]) == 1:
                obs = quick.pop(slot)[0]
                readers.add("SCAN")
                reasons.extend(_compare(obs, g, units))
            else:
                reasons.append("AMBIGUOUS_ALIGNMENT")
        rows.append(
            audit_row(
                g.candidate_id,
                d.page,
                d.line,
                link,
                g.category,
                readers,
                g.mass_status,
                reasons,
                table_id=_table_id(digest, d, g),
                row_type=g.row_type,
                anchor=d.anchor,
                scope_id=_scope_id(digest, d, g, link),
            )
        )
    for (page, line), observations in quick.items():
        for i, obs in enumerate(observations):
            link = assign_project(pages, names, linked, page, line, None, obs.scope)
            problems = ["SCAN_ONLY", *_scan_issues(obs)]
            if (page, line) in slots:
                problems.append("AMBIGUOUS_ALIGNMENT")
            key = sha256(f"{digest}/scan/{page}/{line}/{i}".encode()).hexdigest()
            label = (obs.group or obs.label).upper()
            category = label if label in {"INFERRED", "INDICATED", "MEASURED", "TOTAL"} else None
            rows.append(
                audit_row(key, page, line, link, category, {"SCAN"}, "REVIEW_REQUIRED", problems)
            )
    rows.sort(key=lambda x: (x.page, x.line or 0, x.candidate_id))
    levels: dict[int, Counter[str]] = defaultdict(Counter)
    errors: dict[int, Counter[str]] = defaultdict(Counter)
    tables: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        levels[row.page][row.level] += 1
        if row.table_id is not None:
            tables[row.table_id][row.level] += 1
    for rejected in native.rejected:
        errors[rejected.page][rejected.reason] += 1
    for raw in result.measurements:
        for reason in raw.basis.issues:
            errors[raw.source.page][reason] += 1
    for issue in result.issues:
        errors[issue.page][issue.code] += 1
    summaries = []
    for n, text in enumerate(pages, 1):
        if (
            n not in levels
            and n not in errors
            and not all(FIELDS[k].search(text) for k in ("category", "tonnage", "treo"))
        ):
            continue
        counts = levels[n]
        if not counts:
            status = "UNRESOLVED" if errors[n] else "MENTION_ONLY"
        else:
            status = "MIXED" if len(counts) > 1 or errors[n] else "ROWS"
        summaries.append(dict(page=n, status=status, levels=dict(counts), issues=dict(errors[n])))
    return Audit(rows, summaries, {k: dict(v) for k, v in tables.items()}, routing)
