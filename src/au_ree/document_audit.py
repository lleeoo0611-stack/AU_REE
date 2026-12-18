"""Count project evidence from an existing local snapshot without opening a writer."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from uuid import UUID

from extraction.docling_parser import DoclingParser, PaddleReader
from extraction.document_layout import ConvertedPage, LayoutReader, PriorityReader, transient_page
from extraction.ocr_router import Word
from ingestion.documents import poppler
from ingestion.local_importer import read_pdf
from ingestion.national_roster import load_roster

from .audit_diagnostics import report as diagnostic_report
from .research_audit import research_sources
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
    args = cli.parse_args(argv)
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
