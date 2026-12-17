"""Offline, research-only replay. Do not use these development documents as a blind test."""

import argparse
import json
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from contracts.snapshot import config
from evaluation.vertify_table_transfer import (
    MANIFEST,
    check_reader,
    evaluate,
    predict,
    validate_set,
)
from extraction.docling_parser import ASSETS
from extraction.document_layout import LayoutReader
from extraction.layout_quality import route
from extraction.pipeline import approved_pdf, save
from extraction.resource_tables import locate
from extraction.table_grid import primary
from ingestion.documents import poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from validation.units import UnitNormalizer


def structural_counts(reference, proposed):
    """Only exact, same-location pairs count. Extra and repeated proposals remain visible."""
    gold = Counter(reference)
    predictions = Counter(proposed)
    hits = gold & predictions
    return dict(
        reference=gold.total(),
        candidates=predictions.total(),
        matched=hits.total(),
        unmatched=(predictions - gold).total(),
        missed=(gold - predictions).total(),
        unanchored=sum(r[1] is None for r in proposed),
        reference_pages=len({r[0] for r in gold}),
        pages_hit=len({r[0] for r in hits}),
    )


def collect(args, manifest):
    reader = LayoutReader(args.cache, args.assets)
    rights = Rights(
        basis="Local research replay only",
        license_status="RESTRICTED",
        acquire=args.local_rights_confirmed,
        retain=args.local_rights_confirmed,
    )
    proposals = {}
    summaries = {}
    previous = {}
    for item in manifest["projects"]:
        digest = item["document_sha256"]
        data = approved_pdf(args.directory, digest, rights, digest)
        pages = poppler(data)
        if (
            len(pages) != item["pages"]
            or sha256("\f".join(pages).encode()).hexdigest() != item["layout_sha256"]
        ):
            raise ValueError("Changed text layer")
        native = locate(pages, UnitNormalizer(config().domain)).rows
        stage = "all" if args.stage == "score" else args.stage
        result = reader.analyze(data, digest, pages, native, stage=stage)
        if set(route(pages)) != result.pages.keys():
            raise ValueError("Incomplete layout run")
        if args.stage != "score":
            continue
        # Prove the legacy proposals survived consolidation, including position and category.
        got = Counter(
            w
            for c in result.recovery.candidates
            for w in c.evidence
            if w.engine == "POPPLER" and w.ref != "inline"
        )
        if got != Counter(primary(row) for row in native):
            raise ValueError("Lost or changed baseline evidence")
        previous[digest] = predict(data, pages)
        proposals[digest] = [
            (c.page, c.line, c.tonnage, c.treo) for c in result.recovery.candidates
        ]
        summaries[digest] = dict(
            pages=len(pages),
            selected=len(result.pages),
            tables=len(result.recovery.regions),
            ocr_pages=sum(bool(p.ocr_reasons) for p in result.pages.values()),
            ocr_empty=sum(bool(p.ocr_reasons) and not p.word_count for p in result.pages.values()),
            conflicts=sum(c.conflict for c in result.recovery.candidates),
            verified_spans=result.recovery.verified_spans,
            witnesses=sum(len(c.evidence) for c in result.recovery.candidates),
            issues=dict(Counter(i.code for i in result.recovery.issues)),
            readers=dict(
                Counter("+".join(w.engine for w in c.evidence) for c in result.recovery.candidates)
            ),
            evidence_sha256=sha256(
                json.dumps(asdict(result), sort_keys=True, allow_nan=False).encode()
            ).hexdigest(),
        )
    return proposals, summaries, previous


def page_validation(directory, rights):
    labels = read_json(Path(__file__).parents[1] / "fixtures/layout/validation.json")
    grants = read_json(rights)
    results = {}
    for key, case in labels.items():
        data = approved_pdf(directory, key, Rights.model_validate(grants[key]), case["sha256"])
        pages = poppler(data)
        if len(pages) != case["page_count"]:
            raise ValueError("Changed page count")
        selected = set(route(pages))
        gold = set(case["key_pages"])
        results[key] = dict(
            pages=len(pages),
            selected=len(selected),
            reference=len(gold),
            hit=len(gold & selected),
            missed=sorted(gold - selected),
        )
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=["layout", "ocr", "score"], required=True)
    parser.add_argument("--local-rights-confirmed", action="store_true", required=True)
    for key in (
        "directory",
        "cache",
        "assets",
        "annotations",
        "output",
        "validation-directory",
        "validation-rights",
    ):
        parser.add_argument("--" + key, type=Path, required=key in {"directory", "cache"})
    args = parser.parse_args()
    if args.stage == "score":
        if args.assets or not all(
            (args.annotations, args.output, args.validation_directory, args.validation_rights)
        ):
            parser.error(
                "Score uses cache only. Supply annotations, output, validation directory and rights."
            )
        if args.output.exists():
            raise FileExistsError(args.output)
    elif not args.assets:
        parser.error("Local assets required for preparation")
    manifest = read_json(MANIFEST)
    check_reader(manifest)
    validate_set(manifest)
    proposals, results, legacy = collect(args, manifest)
    if args.stage != "score":
        return
    previous = read_json(MANIFEST.with_name("table_transfer_metrics.json"))
    if (
        previous["predictions"] != legacy
        or previous["manifest_sha256"] != sha256(MANIFEST.read_bytes()).hexdigest()
    ):
        raise ValueError("Baseline replay mismatch")
    if sha256(args.annotations.read_bytes()).hexdigest() != manifest["annotations_sha256"]:
        raise ValueError("Unsealed annotations")
    labels = read_json(args.annotations)
    totals = Counter()
    documents = {}
    for p in manifest["projects"]:
        issuer = p["issuer"]
        digest = p["document_sha256"]
        truth = [(r["page"], r["line"], r["tonnage"], r["treo"]) for r in labels[issuer]]
        if len(truth) != len(p["reference"]):
            raise ValueError("Incomplete rows")
        counts = structural_counts(truth, proposals[digest])
        documents[issuer] = results[digest] | counts
        totals.update({k: v for k, v in documents[issuer].items() if isinstance(v, int)})
    validation = page_validation(args.validation_directory, args.validation_rights)
    kept = evaluate(manifest, legacy)["all"]["rows_exact"]
    report = dict(
        use="RESEARCH_ONLY",
        published=0,
        manifest_sha256=previous["manifest_sha256"],
        annotations_sha256=manifest["annotations_sha256"],
        assets_sha256=sha256(ASSETS.read_bytes()).hexdigest(),
        comparison="PDF, page, Poppler line, raw tonnage and TREO digits including precision. No category or unit credit.",
        previous_exact_retained=kept,
        documents=documents,
        totals=dict(totals),
        validation_route=validation,
    )
    save(args.output, report)
    print(json.dumps(totals, sort_keys=True))
    if (
        totals["matched"] < 153
        or totals["verified_spans"] != 2 * totals["witnesses"]
        or totals["pages_hit"] != totals["reference_pages"]
        or kept != previous["scores"]["all"]["rows_exact"]
        or any(item["missed"] for item in validation.values())
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
