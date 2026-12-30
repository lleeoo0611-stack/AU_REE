"""Project the frozen reader's links into research rows. No resource arithmetic or publication."""

from collections.abc import Iterator
from dataclasses import asdict
from datetime import date
from typing import Any
from uuid import UUID, uuid5

from domain.headers import source_units
from extraction.cell_candidates import normalize_cell
from extraction.logical_evidence import Anchor, fingerprint
from extraction.native_scope import _cutoff, _dates, compact
from extraction.table_context import (
    Clue,
    Context,
    cutoff_column,
    domain_level,
    introduction,
    linked_passages,
    row_class,
    table_kind,
)
from extraction.table_evidence import GridCell
from extraction.table_relations import Link, PythonExtraction
from ingestion.coverage_planner import FIELDS
from ingestion.registry import content_id
from resolution.row_projects import Assignment, assign_project

from .row_audit import Row, audit_row


class EvidenceMismatch(ValueError):
    """Only fixed machine-readable reasons may reach the report."""


def _metadata(
    labels: list[str], qualifiers: tuple[GridCell, ...], published: date, issues: list[str]
) -> tuple[str | None, str | None]:
    """Use existing, explicit date and cutoff recognizers. A heading year is not a date."""
    dates = set()
    limits = set()
    conflict = False
    for text in labels:
        if FIELDS["estimate_date"].search(text):
            dates.update(_dates(compact(text)))
        try:
            cutoff = _cutoff(compact(text))
        except ValueError:
            conflict = True
        else:
            if cutoff:
                limits.add(fingerprint(*map(str, cutoff)))
    for h, v in zip(qualifiers[::2], qualifiers[1::2], strict=True):
        if cutoff_column(h.text):
            units = source_units(h.text, v.text)
            if (
                normalize_cell(v.text).type != "numeric"
                or len(units) != 1
                or not units <= {"ppm", "%", "wt%"}
            ):
                conflict = True
            else:
                limits.add(fingerprint(compact(h.text), compact(v.text)))
    if len(dates) > 1 or any(x > published for x in dates):
        issues.append("EFFECTIVE_DATE_CONFLICT")
        dates.clear()
    if len(limits) > 1 or conflict:
        issues.append("CUTOFF_UNRESOLVED")
        limits.clear()
    return (fingerprint(dates.pop().isoformat()) if dates else None, next(iter(limits), None))


def relation_rows(
    result: PythonExtraction,
    pages: list[str],
    names: dict[UUID, set[str]],
    linked: set[UUID],
    published: date,
    *,
    unresolved: list[dict[str, Any]],
    sole_table: bool = False,
) -> Iterator[tuple[Row, dict[str, Any]]]:
    """Only direct detail/match pairs may produce a core row. Redact source literals at output."""
    source = result.source
    (part,) = source.parts
    index = source.index()
    paths = source.header_paths()
    passages = linked_passages(part.context)
    titles = [p.text for p in passages if p.kind == "CAPTION"]
    if sole_table and not titles:
        leads = [
            p
            for p in part.context
            if introduction(p)
            or (p.kind == "SECTION" and table_kind(p.text, "", "", "", False) == "MINERAL_RESOURCE")
        ]
        if len(leads) == 1:
            passages += tuple(leads)
            titles.append(leads[0].text)
    headers = " ".join(c.text for c in part.semantic_cells() if c.header)
    kind = table_kind(" ".join(titles), headers, "", "", False)
    table_id = source.source_id
    digest = source.document_sha256
    doc_id = content_id(digest)
    n = part.page
    title_clues = [Clue("CAPTION", t) for t in titles]

    def resolve(
        clues: list[Clue], category: str | None = None, role: str | None = None
    ) -> Assignment:
        context = Context(kind, category, role, False, "UNKNOWN", (), (), tuple(clues), part.ref, n)
        owner = assign_project(pages, names, linked, n, None, context)
        return Assignment(None, owner.source) if owner.source == "PAGE_ONLY" else owner

    if result.error:
        failed = resolve(title_clues)
        unresolved.append(
            dict(
                page=n,
                table_id=table_id,
                reason=result.error,
                kind=kind,
                project_id=failed.project_id,
                assignment=failed.source,
                evidence=[p.id for p in passages],
            )
        )
    if not result.details and not result.contextual and not result.matches:
        return
    native = {fingerprint(line): line for line in pages[n - 1].splitlines()}

    def pair(m: Link, g: Link, category_text: str, contextual: bool) -> tuple[Row, dict[str, Any]]:
        s = m.scope
        if s != g.scope or contextual != bool(s.closure):
            raise EvidenceMismatch("SCOPE_CONFLICT")
        pointers = [
            c
            for c in (
                s.classification,
                s.domain,
                s.section,
                s.closure,
                m.value,
                g.value,
                *(index[key] for key in s.parents),
                *s.domain_path,
                *s.context,
                *m.evidence,
                *g.evidence,
                *passages,
            )
            if c
        ]
        # The reader also returns a fingerprinted trailing note from the native
        # page. It has no physical grid ID. Check it against that page only.
        notes = []
        for passage in dict.fromkeys((*m.passages, *g.passages)):
            if passage.id in index:
                pointers.append(passage)
            elif (
                passage.kind == "FOOTNOTE"
                and passage.id == fingerprint(passage.text)
                and any(line.strip() == passage.text for line in native.values())
            ):
                notes.append(passage.id)
            else:
                raise EvidenceMismatch("NATIVE_CONFLICT")
        if any(c.id not in index or index[c.id].text != c.text for c in pointers):
            raise EvidenceMismatch("CELL_CONFLICT")
        lines = [fingerprint(v) for v in (*m.native_header, *g.native_header)]
        if s.native:
            lines.append(s.native.line_hash)
        if any(fingerprint(v) not in native for v in s.native_group) or any(
            h not in native or (not contextual and result.native_lines.get(h) != native[h])
            for h in lines
        ):
            raise EvidenceMismatch("NATIVE_CONFLICT")
        category, role = row_class(normalize_cell(category_text).value_text)
        clues = title_clues.copy()
        deposits = set()
        for c in s.domain_path:
            path = paths.get((part.header_origin, c.col), [])
            pointers.extend(path)
            level = domain_level(path[-1].text) if path else None
            if level == "deposit":
                deposits.add(compact(c.text))
            clues.append(
                Clue("PROJECT_CELL" if level in {"project", "asset"} else "ROW_PREFIX", c.text)
            )
        parents = [index[key].text for key in s.parents]
        sections = [c.text for c in s.context if c.row_section]
        clues.extend(Clue("SCOPE", text) for text in parents + sections)
        owner = resolve(clues, category, role)
        pid = owner.project_id
        issues = ["MASS_NOT_CHECKED"]
        if kind != "MINERAL_RESOURCE":
            issues.append(kind)
        if contextual:
            issues.append("CONTEXT_ONLY")
        dims = tuple(c for c in s.context if not c.row_section)
        effective, limit = _metadata([*titles, *parents, *sections], dims, published, issues)
        deposit = (
            str(uuid5(UUID(pid), "deposit/" + next(iter(deposits))))
            if pid and len(deposits) == 1
            else None
        )
        if not deposit:
            issues.append("DEPOSIT_UNRESOLVED")
        if not effective:
            issues.append("EFFECTIVE_DATE_UNRESOLVED")
        if not limit:
            issues.append("CUTOFF_UNRESOLVED")
        units = [result.view.headers[x.header].unit for x in (m, g)]
        if not all(units) or role != "DETAIL" or not category:
            issues.append("DETAIL_CONFLICT")
        scenario = fingerprint(
            kind,
            [compact(t) for t in titles],
            parents,
            [c.text for c in s.context],
            limit,
            asdict(g.basis) if g.basis else None,
        )
        group = fingerprint(pid, deposit, effective, scenario)
        scope = (
            fingerprint(
                table_id,
                group,
                s.parents,
                [c.id for c in s.context if c.row_section],
                [c.id for c in dims[::2]],
            )
            if pid
            else None
        )
        cells = list(dict.fromkeys(c.id for c in pointers))
        locator = fingerprint(table_id, cells, lines + notes, s.native_group)
        anchor = Anchor(
            "TABLE_CELL",
            digest,
            n,
            part.ref,
            m.value.row,
            (m.value.col, g.value.col),
            locator,
            bool(lines or notes or s.native_group),
        )
        row = audit_row(
            fingerprint(doc_id.hex, locator),
            n,
            None,
            owner,
            category,
            {"DOCLING", "NATIVE"} if anchor.corroborated else {"DOCLING"},
            "REVIEW_REQUIRED",
            issues,
            table_id=table_id,
            row_type=role,
            anchor=anchor,
            scope_id=scope,
        )
        direct = bool(pid and not contextual and kind == "MINERAL_RESOURCE" and row.level != "D")
        version = group if direct and effective and deposit and limit else None
        return row, dict(
            kind=kind,
            direct=direct,
            contextual=contextual,
            cells=cells,
            classification_cell=s.classification.id,
            domain_cells=[c.id for c in s.domain_path],
            values=[m.value.id, g.value.id],
            parents=list(s.parents),
            context_cells=[c.id for c in s.context],
            resource_candidate=str(uuid5(doc_id, locator)),
            headers=[[c.id for c in x.evidence] for x in (m, g)],
            units=units,
            native=lines,
            native_notes=notes,
            native_group=[fingerprint(v) for v in s.native_group],
            closure=s.closure.id if s.closure else None,
            deposit_candidate=deposit,
            effective=effective,
            cutoff=limit,
            scenario=scenario,
            version=version,
            estimate_candidate=str(uuid5(doc_id, scope)) if scope else None,
            literal_signature=fingerprint(
                group, category, [c.text for c in s.domain_path], units, m.value.text, g.value.text
            ),
        )

    for detail, (m, g) in zip(result.details, result.matches, strict=True):
        if (detail.tonnage, detail.treo, detail.classification, detail.domain) != (
            m.value,
            g.value,
            m.scope.classification,
            m.scope.domain,
        ):
            raise EvidenceMismatch("ROW_CONFLICT")
        yield pair(m, g, detail.classification_text, False)
    for m, g in result.contextual:
        yield pair(m, g, m.scope.classification.text, True)
