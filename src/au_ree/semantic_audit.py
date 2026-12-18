"""List evidence IDs or map one table from an existing research snapshot. No publication."""

import argparse
import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import UUID

from pypdf import PdfReader

from extraction.docling_parser import ASSETS
from extraction.llm_provider import Provider
from extraction.pipeline import approved_pdf, load_layout, load_ocr
from extraction.table_evidence import table_inputs
from ingestion.national_roster import load_roster
from ingestion.registry import Registry
from schemas import load_config

from .research_audit import research_sources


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
    parser.add_argument("--fixtures", type=Path)
    args = parser.parse_args(argv)
    if args.mode == "live" and (args.fixtures or not args.source_id):
        parser.error("live requires one table ID and no fixtures")
    allowed = research_sources(args.root, load_roster())
    matches = [
        r
        for r, _, ids in Registry.research_snapshot(args.root)
        if ids and r.occurrence_id == args.occurrence_id and r.document.sha256 in allowed
    ]
    if not matches:
        raise ValueError("Ineligible research source")
    receipt = matches[0]
    settings = load_config().llm.llm.model_copy(deep=True)
    if args.fixtures:
        settings.offline.fixtures_path = str(args.fixtures)
    provider = Provider(settings, mode=args.mode)
    provider.authorize(receipt)
    digest = receipt.document.sha256
    data = approved_pdf(args.root / "raw" / "pdf", digest, receipt.publication.rights, digest)
    folder = args.run / digest
    pages = load_layout(folder, digest, len(PdfReader(BytesIO(data), strict=True).pages))
    items = table_inputs(
        digest,
        pages,
        load_ocr(folder, digest),
        parser="docling:" + sha256(ASSETS.read_bytes()).hexdigest(),
    )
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
    selected = [t for t in items if t.source_id == args.source_id]
    if len(selected) != 1:
        raise ValueError("SOURCE_CONFLICT")
    result = provider.table(receipt, selected[0])
    print(
        json.dumps(
            dict(
                status=result.plan.status,
                trace=result.trace,
                readings=len(result.values),
                publishable=result.publishable,
            ),
            sort_keys=True,
        )
    )
