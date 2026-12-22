"""Run a local evidence replay from a private reference on stdin. No model or publication."""

import argparse
import json
import sys
from pathlib import Path

from au_ree.research_audit import research_sources
from au_ree.semantic_audit import bind_grid, snapshot
from au_ree.tables import native_pages
from au_ree.validator_oracle import Reference, compare
from extraction.compact import unique_keys
from extraction.docling_parser import DoclingParser
from extraction.pipeline import approved_pdf, bind
from extraction.table_evidence import document_input
from ingestion.national_roster import load_roster


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", required=True, help="Authorized local data only"
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--digest", required=True)
    opt = parser.add_mutually_exclusive_group(required=True)
    opt.add_argument("--run", type=Path, help="Existing layout snapshot")
    opt.add_argument("--page", type=int, help="Rebuild one previously selected PDF page")
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--compact", type=Path, help="Previously captured compact response")
    parser.add_argument("--document", type=Path, help="Previously captured document response")
    parser.add_argument("--table", type=Path, help="Previously captured table response")
    args = parser.parse_args(argv)
    if bool(args.document) != bool(args.table):
        parser.error("supply both --document and --table")
    if args.page is not None and (args.page < 1 or not args.assets):
        parser.error("single-page replay requires a positive page and local --assets")
    roster = load_roster()
    rights, linked = research_sources(args.root, roster)[args.digest]
    rights.require_local()
    raw = json.load(sys.stdin, object_pairs_hook=unique_keys)
    ref = Reference.model_validate_json(json.dumps(raw))
    if ref.target not in linked:
        parser.error("target not linked to document")
    if args.page is not None:
        data = approved_pdf(args.root / "raw" / "pdf", args.digest, rights, args.digest)
        layout = DoclingParser(args.assets).convert(data, (args.page, args.page))
        pages = bind(layout, args.digest, 1, first=args.page)
        doc = document_input(args.digest, pages)
    else:
        data, pages, doc = snapshot(args.root, args.run, args.digest, rights)
    src, grid = bind_grid(pages, doc.tables, ref.source_id)
    report = compare(
        doc,
        ref,
        native_pages(data, {p.page for p in src.parts}),
        {p.project_id: p.names for p in roster.projects},
        linked,
        grid=grid,
        compact_raw=args.compact.read_text(encoding="utf8") if args.compact else None,
        two_stage_raw=(
            args.document.read_text(encoding="utf8"),
            args.table.read_text(encoding="utf8"),
        )
        if args.document
        else None,
    )
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
