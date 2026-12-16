"""Explicit live replay. Only validation PDFs are opened. Outputs stay in a private run folder."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from pydantic import TypeAdapter

from extraction.docling_parser import ASSETS, DoclingParser, PaddleReader, include_images
from extraction.evaluation import Labels, Probe, compare, metrics, probe_hits
from extraction.ocr_router import apply_ocr, reasons
from extraction.pipeline import approved_pdf, load_layout, load_ocr, save, store_layout, store_ocr
from extraction.table_parser import rebuild
from ingestion.golden import Corpus
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from ingestion.pilot import Pilot

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures"


def references():
    corpus = Corpus.model_validate_json((FIXTURES / "golden/split.json").read_bytes())
    corpus.check_split(Pilot.model_validate_json((ROOT / "config/pilot.json").read_bytes()))
    labels = TypeAdapter(dict[str, Labels]).validate_python(
        read_json(FIXTURES / "layout/validation.json")
    )
    if set(labels) != {d.key for d in corpus.documents if d.split == "validation"}:
        raise ValueError("Use the complete locked validation split")
    digests = {gold.sha256 for gold in labels.values()}
    if len(digests) != len(labels) or digests & {
        d.sha256 for d in corpus.documents if d.split != "validation"
    }:
        raise ValueError("Source overlap")
    return labels


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", required=True, choices=["live"])
    parser.add_argument("--stage", required=True, choices=["layout", "ocr", "report"])
    for arg in ("directory", "rights", "run", "assets"):
        parser.add_argument("--" + arg, required=True, type=Path)
    parser.add_argument("--key", help="Prepare one validation document at a time")
    parser.add_argument("--threads", type=int, default=1)
    args = parser.parse_args()
    labels = references()
    if args.key and (args.key not in labels or args.stage == "report"):
        parser.error(
            "Report requires all validation documents; preparation accepts only validation keys"
        )
    permissions = TypeAdapter(dict[str, Rights]).validate_python(read_json(args.rights))
    probes = TypeAdapter(dict[str, dict[str, list[Probe]]]).validate_python(
        read_json(FIXTURES / "layout/probes.json")
    )
    asset_hash = sha256(ASSETS.read_bytes()).hexdigest()
    converter = reader = None
    docs = {}
    for key, gold in labels.items():
        if args.key and args.key != key:
            continue
        data = approved_pdf(args.directory, key, permissions[key], gold.sha256)
        folder = args.run / gold.sha256
        if args.stage == "layout":
            converter = converter or DoclingParser(args.assets, args.threads)
            export = converter.convert(data)
            store_layout(folder, export, gold.sha256, gold.page_count)
            continue
        pages = include_images(data, load_layout(folder, gold.sha256, gold.page_count))
        if args.stage == "ocr":
            reader = reader or PaddleReader(args.assets)

            def recognize(number, pdf=data, engine=reader):
                return engine.read(pdf, number)

            results = apply_ocr(pages, recognize)
            store_ocr(folder, gold.sha256, results)
            continue
        words = load_ocr(folder, gold.sha256)
        counts = compare(gold, pages, words)
        spots = {}
        for number, targets in probes.get(key, {}).items():
            page = pages[int(number) - 1]
            spots[number] = dict(
                total=len(targets),
                baseline=probe_hits(page, (), targets),
                hybrid=probe_hits(page, words.get(page.number, ()), targets),
            )
        groups = rebuild(pages)
        docs[key] = dict(
            sha256=gold.sha256,
            pages=len(pages),
            tables=sum(len(p.tables) for p in pages),
            linked_pages=[[t.page for t in g] for g in groups if len(g) > 1],
            routes={p.number: reasons(p) for p in pages if reasons(p)},
            footnote_blocks=sum(b.label == "footnote" for p in pages for b in p.blocks),
            empty_ocr=[n for n, items in words.items() if not items],
            probes=spots,
            **counts,
        )
    if args.stage == "report":
        aggregate = {
            name: metrics(d[name] for d in docs.values()) for name in ("baseline", "hybrid")
        }
        save(
            args.run / "page_recall_metrics.json",
            dict(split="validation", asset_manifest_sha256=asset_hash, documents=docs, **aggregate),
        )
        print(json.dumps(aggregate))
        if not aggregate["hybrid"]["passed"]:
            raise SystemExit("KPI-01 failed")


if __name__ == "__main__":
    main()
