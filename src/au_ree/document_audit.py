"""Count project evidence from an existing local snapshot without opening a writer."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import UUID

from extraction.docling_parser import DoclingParser, PaddleReader
from extraction.document_layout import (
    ConvertedPage,
    GridCache,
    LayoutReader,
    PriorityReader,
    transient_page,
)
from extraction.layout_quality import priority_pages
from extraction.logical_evidence import fingerprint
from extraction.ocr_router import Word
from extraction.pipeline import approved_pdf
from extraction.table_relations import extract_python
from ingestion.documents import poppler
from ingestion.local_importer import read_pdf
from ingestion.national_roster import CONFIG, load_roster
from ingestion.pilot import Pilot
from ingestion.registry import Receipt

from .audit_diagnostics import report as diagnostic_report
from .relation_audit import EvidenceMismatch, relation_rows
from .research_audit import research_receipts, research_sources
from .research_coverage import project_coverage
from .row_audit import Audit, audit_rows


def _by_level(reviews: list[Audit], eligible: set[UUID]) -> dict[str, set[str]]:
    projects: dict[str, set[str]] = defaultdict(set)
    allowed = {str(pid) for pid in eligible}
    for report in reviews:
        for row in report.rows:
            if row.project_id is not None and row.project_id in allowed:
                projects[row.level].add(row.project_id)
    return projects


def summarize(reviews: list[Audit], eligible: set[UUID]) -> dict[str, object]:
    """Count evidence occurrences separately from distinct eligible projects."""
    projects = _by_level(reviews, eligible)
    levels = Counter(row.level for report in reviews for row in report.rows)
    routing: Counter[str] = Counter()
    for report in reviews:
        routing.update(report.routing)
    return dict(
        documents=len(reviews),
        levels=dict(levels),
        projects_by_level={k: len(projects[k]) for k in "ABCD"},
        projects_ab=len(projects["A"] | projects["B"]),
        eligible_projects=len(eligible),
        routing=dict(routing),
    )


def measure(
    index: Path,
    reader: PriorityReader,
    archives: list[Path],
    *,
    diagnostics: Path | None = None,
    compare_to: Path | None = None,
) -> dict[str, object]:
    roster = load_roster()
    eligible = {p.project_id for p in roster.projects if p.scope == "PROJECT"} - set(
        roster.reserved
    )
    names = {p.project_id: p.names for p in roster.projects}
    sources = research_sources(index, roster)
    if not sources:
        raise ValueError("No eligible local documents")
    caches = [LayoutReader(folder) for folder in archives]
    if not all(folder.is_dir() for folder in archives):
        raise FileNotFoundError("Missing layout archive")
    fresh: list[Audit] = []
    existing: list[Audit] = []
    native: list[Audit] = []
    pages_seen = 0
    audited = {}
    replayed: set[str] = set()
    for digest, (rights, links) in sorted(sources.items()):
        data = read_pdf(index / "raw" / "pdf", digest + ".pdf", rights)
        pages = poppler(data)
        pages_seen += len(pages)
        cached = [c for c in caches if (c.cache.root / digest).is_dir()]
        if len(cached) > 1:
            raise ValueError("Ambiguous layout source")
        audit = audit_rows(
            pages, digest, names, links, data=data, layout=cached[0] if cached else reader
        )
        audited[digest] = (links, audit)
        if cached:
            replayed.add(digest)
        (existing if cached else fresh).append(audit)
        if not cached:
            native.append(audit_rows(pages, digest, names, links, data=data))

    def covered(reviews: list[Audit]) -> set[str]:
        projects = _by_level(reviews, eligible)
        return projects["A"] | projects["B"]

    prior = covered(existing + native)
    current = covered(existing + fresh)
    result: dict[str, object] = dict(
        use="RESEARCH_ONLY",
        pages=pages_seen,
        cached=len(existing),
        screened=len(fresh),
        converted=sum(bool(a.routing["layout"]) for a in fresh),
        selected=summarize(fresh, eligible),
        baseline=summarize(existing + native, eligible),
        gained=len(current - prior),
        lost=len(prior - current),
        combined=summarize(existing + fresh, eligible),
    )
    if diagnostics or compare_to:
        delta = diagnostic_report(
            eligible,
            audited,
            ocr=reader.recognize is not None,
            cached=replayed,
            diagnostics=diagnostics,
            compare_to=compare_to,
        )
        if delta:
            result["prior_run_change"] = delta
    return result


def python_coverage(index: Path, cache: GridCache) -> dict[str, Any]:
    """Read every linked digest once. Page/row data are transient, only locators leave the CLI."""
    started = perf_counter()
    roster = load_roster()
    pilot = Pilot.model_validate_json((CONFIG / "pilot.json").read_bytes())
    names = {p.project_id: p.names for p in roster.projects}
    entries: dict[str, list[tuple[Receipt, list[UUID]]]] = defaultdict(list)
    citations: dict[str, set[str]] = {}
    for event, ids in research_receipts(index, roster, citations=citations):
        entries[event.document.sha256].append((event, ids))
    docs: dict[str, dict[str, Any]] = {}
    cache.counts.clear()
    elapsed: dict[str, float] = defaultdict(float)
    for digest, links in sorted(entries.items()):
        receipt = links[0][0]
        events: dict[str, dict[str, str]] = defaultdict(dict)
        linked = set()
        for event, ids in links:
            linked.update(ids)
            for pid in ids:
                events[str(pid)][str(event.occurrence_id)] = (
                    event.publication.published_at.isoformat()
                )
        published = min(e.publication.published_at for e, _ in links).date()
        doc: dict[str, Any] = dict(
            events=dict(events),
            cited_documents=sorted(citations[digest]),
            revisions={
                str(e.occurrence_id): str(e.publication.revision_of)
                for e, _ in links
                if e.publication.revision_of
            },
            document_id=str(receipt.document.document_id),
            occurrences=len({e.occurrence_id for e, _ in links}),
            selected=[],
            pages=0,
            readable=False,
            grids=0,
            matches=0,
            contextual=0,
            unresolved=[],
            errors=[],
            rows=[],
        )
        docs[digest] = doc
        try:
            start = perf_counter()
            data = approved_pdf(index / "raw/pdf", digest, receipt.publication.rights, digest)
            pages = poppler(data)
            elapsed["read"] += perf_counter() - start
            start = perf_counter()
            doc["pages"] = len(pages)
            doc["readable"] = True
            doc["selected"] = list(priority_pages(pages))
            elapsed["screen"] += perf_counter() - start
        except Exception as exc:
            doc["errors"].append(dict(stage="read", reason=type(exc).__name__))
            continue
        for n in doc["selected"]:
            try:
                start = perf_counter()
                tables = cache.read(data, digest, n)
                elapsed["layout"] += perf_counter() - start
            except Exception as exc:
                doc["errors"].append(dict(stage="layout", page=n, reason=type(exc).__name__))
                continue
            doc["grids"] += len(tables)
            for table in tables:
                start = perf_counter()
                try:
                    result = extract_python(table, native_text=pages[n - 1])
                    doc["matches"] += len(result.details)
                    doc["contextual"] += len(result.contextual)
                    rows = relation_rows(
                        result,
                        pages,
                        names,
                        linked,
                        published,
                        unresolved=doc["unresolved"],
                        sole_table=len(tables) == 1,
                    )
                    doc["rows"].extend(
                        [
                            dict(
                                **asdict(row),
                                **proof,
                                sha256=digest,
                                published=published.isoformat(),
                            )
                            for row, proof in rows
                        ]
                    )
                except Exception as exc:
                    doc["errors"].append(
                        dict(
                            stage="relations",
                            page=n,
                            table_id=table.source_id,
                            reason=str(exc)
                            if isinstance(exc, EvidenceMismatch)
                            else type(exc).__name__,
                        )
                    )
                elapsed["relations"] += perf_counter() - start
    projects = {
        str(p.project_id): project_coverage(roster.index[p.project_id], docs)
        for p in pilot.candidates
    }
    return dict(
        use="RESEARCH_ONLY",
        eligible_for_publication=False,
        eligible_for_mcda=False,
        profile=cache.profile,
        documents=docs,
        projects=projects,
        other_projects={
            str(p.project_id): project_coverage(p, docs)
            for p in roster.projects
            if str(p.project_id) not in projects
            and any(str(p.project_id) in doc["events"] for doc in docs.values())
        },
        performance=dict(
            seconds=perf_counter() - started, stages=dict(elapsed), cache=dict(cache.counts)
        ),
    )


def run_coverage(index: Path, cache: GridCache, runs: int) -> dict[str, Any]:
    if runs < 1:
        raise ValueError("Expected at least one audit")
    signatures = []
    timings = []
    for _ in range(runs):
        result = python_coverage(index, cache)
        timings.append(result.pop("performance"))
        signatures.append(fingerprint(result))
    return dict(**result, signatures=signatures, timings=timings)


def main(argv: list[str]) -> None:
    cli = argparse.ArgumentParser(prog="au-ree national audit-tables", description=__doc__)
    cli.add_argument("--index", type=Path, required=True)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument(
        "--cache",
        type=Path,
        action="append",
        default=[],
        help="Previously verified full layout archive",
    )
    cli.add_argument("--mode", choices=["live"], required=True)
    cli.add_argument("--local-rights-confirmed", action="store_true", required=True)
    cli.add_argument(
        "--ocr", action="store_true", help="Use the local Paddle backend on flagged new pages"
    )
    cli.add_argument("--diagnostics", type=Path, help="Write a new private coordinate-free report")
    cli.add_argument(
        "--compare-to", type=Path, help="Earlier report using the same source snapshot"
    )
    cli.add_argument(
        "--python-coverage",
        action="store_true",
        help="Read-only pilot coverage with the frozen Python relation reader",
    )
    cli.add_argument(
        "--runs",
        type=int,
        default=1,
        help="Repeat coverage using only the current in-memory grid cache",
    )
    args = cli.parse_args(argv)
    if args.python_coverage:
        if args.ocr or args.compare_to or args.diagnostics or args.runs < 1:
            cli.error("Coverage requires positive runs and no OCR or legacy diagnostics")
        cache = GridCache(args.assets, args.cache)
        report = run_coverage(args.index, cache, args.runs)
        print(json.dumps(report, sort_keys=True))
        if len(set(report["signatures"])) != 1:
            raise SystemExit("Research replay mismatch")
        return
    if args.runs != 1:
        cli.error("--runs requires --python-coverage")
    if args.diagnostics and args.diagnostics.exists():
        cli.error("Diagnostics already exist")
    parser: DoclingParser | None = None
    ocr: PaddleReader | None = None

    def convert(data: bytes, n: int) -> ConvertedPage:
        nonlocal parser
        if parser is None:
            parser = DoclingParser(args.assets)
        return transient_page(parser, data, n)

    def recognize(data: bytes, n: int) -> tuple[Word, ...]:
        nonlocal ocr
        if ocr is None:
            ocr = PaddleReader(args.assets)
        return tuple(ocr.read(data, n))

    reader = PriorityReader(convert, recognize if args.ocr else None)
    print(
        json.dumps(
            measure(
                args.index,
                reader,
                args.cache,
                diagnostics=args.diagnostics,
                compare_to=args.compare_to,
            ),
            sort_keys=True,
        )
    )
