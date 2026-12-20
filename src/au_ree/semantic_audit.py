"""List evidence IDs or map one table from an existing research snapshot. No publication."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import UUID

from pypdf import PdfReader

from extraction.docling_parser import ASSETS
from extraction.llm_provider import Provider, TableRejection
from extraction.pipeline import approved_pdf, load_layout, load_ocr
from extraction.semantic_comparison import Projection, from_grid, from_plan, paired
from extraction.table_evidence import TableInput, table_inputs
from extraction.table_parser import Page, rebuild
from ingestion.local_importer import Rights
from ingestion.national_roster import load_roster
from ingestion.registry import Registry
from resolution.semantic_validation import assess
from schemas import load_config
from validation.units import UnitNormalizer

from .research_audit import research_sources
from .tables import native_pages


def inventory(
    root: Path, run: Path, digest: str, rights: Rights
) -> tuple[bytes, tuple[Page, ...], tuple[TableInput, ...]]:
    data = approved_pdf(root / "raw" / "pdf", digest, rights, digest)
    folder = run / digest
    pages = load_layout(folder, digest, len(PdfReader(BytesIO(data), strict=True).pages))
    items = table_inputs(
        digest,
        pages,
        load_ocr(folder, digest),
        parser="docling:" + sha256(ASSETS.read_bytes()).hexdigest(),
    )
    return data, pages, tuple(items)


def bind_grid(
    pages: tuple[Page, ...], items: tuple[TableInput, ...], key: str
) -> tuple[TableInput, Projection]:
    selected = [t for t in items if t.source_id == key]
    if len(selected) != 1:
        raise ValueError("SOURCE_CONFLICT")
    source = selected[0]
    grids = {(t.page, t.ref): t for group in rebuild(pages) for t in group}
    grid = from_grid(source, tuple(grids[p.page, p.ref] for p in source.parts))
    return source, grid


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="au-ree semantic", description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument(
        "--run", type=Path, required=True, help="Parent of existing SHA-256 layout folders"
    )
    parser.add_argument("--occurrence-id", type=UUID, required=True)
    parser.add_argument(
        "--source-id", help="One exact ID from the local inventory. Omit to list only."
    )
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Select closed evidence aliases and expand original cells locally",
    )
    parser.add_argument(
        "--check-mass",
        action="store_true",
        help="Explicitly enable unit, component and mass checks on authorized inputs",
    )
    parser.add_argument("--fixtures", type=Path)
    args = parser.parse_args(argv)
    if args.mode == "live" and (args.fixtures or not args.source_id):
        parser.error("live requires one table ID and no fixtures")
    if args.check_mass and not args.source_id:
        parser.error("--check-mass requires one table ID")
    roster = load_roster()
    allowed = research_sources(args.root, roster)
    matches = [
        r
        for r, _, ids in Registry.research_snapshot(args.root)
        if ids and r.occurrence_id == args.occurrence_id and r.document.sha256 in allowed
    ]
    if not matches:
        raise ValueError("Ineligible research source")
    receipt = matches[0]
    config = load_config()
    settings = config.llm.llm.model_copy(deep=True)
    if args.fixtures:
        settings.offline.fixtures_path = str(args.fixtures)
    provider = Provider(settings, mode=args.mode)
    provider.authorize(receipt)
    digest = receipt.document.sha256
    data, pages, items = inventory(args.root, args.run, digest, receipt.publication.rights)
    if args.source_id is None:
        print(
            json.dumps(
                {
                    "tables": [
                        dict(source_id=t.source_id, pages=[p.page for p in t.parts]) for t in items
                    ]
                }
            )
        )
        return
    source, grid = bind_grid(pages, items, args.source_id)
    try:
        result = provider.table(
            receipt,
            source,
            compact=args.compact,
            names={name for p in roster.projects for name in p.names}
            if args.compact
            else frozenset(),
        )
    except TableRejection as error:
        print(
            json.dumps(
                dict(
                    source_id=source.source_id,
                    status="REJECTED",
                    reason=str(error),
                    grid_pairs=len(grid.cells),
                    readings=0,
                    publishable=False,
                )
            )
        )
        return
    checks = (
        assess(
            source,
            result.plan,
            native_pages(data, {p.page for p in source.parts}),
            {p.project_id: p.names for p in roster.projects},
            allowed[digest][1],
            units=UnitNormalizer(config.domain) if args.check_mass else None,
        )
        if result.values
        else ()
    )
    print(
        json.dumps(
            dict(
                status=result.plan.status,
                trace=result.trace,
                readings=len(result.values),
                comparison=paired(grid, from_plan(source, result.plan)),
                validation=dict(
                    contract="semantic-check/1",
                    rows=len(checks),
                    checked_rows=sum(row.checked for row in checks),
                    mass=Counter(row.mass_status for row in checks),
                    issues=Counter(issue for row in checks for issue in row.issues),
                ),
                publishable=result.publishable,
            ),
            sort_keys=True,
        )
    )
