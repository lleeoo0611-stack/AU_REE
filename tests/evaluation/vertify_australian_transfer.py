"""Replay frozen Australian trials or run a separately labelled development regression."""

import argparse
import json
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from contracts.snapshot import config
from evaluation.vertify_table_semantics import prediction
from evaluation.vertify_table_transfer import DEPENDENCIES as BASE
from evaluation.vertify_table_transfer import MANIFEST as PRIOR
from evaluation.vertify_table_transfer import ROOT, validate_set
from extraction.document_layout import LayoutReader
from extraction.pipeline import approved_pdf, save
from extraction.resource_tables import locate
from extraction.table_semantics import interpret
from ingestion.documents import poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from validation.transfer import Reading, assess
from validation.units import UnitNormalizer

MANIFEST = PRIOR.with_name("australian_transfer_set.json")
REPORT = PRIOR.with_name("australian_transfer_metrics.json")
GENERALIZATION = PRIOR.with_name("generalization_set.json")
DEPENDENCIES = (
    BASE
    | {"config/extraction_assets.json", "src/domain/headers.py", "src/validation/checks.py"}
    | {
        f"src/extraction/{name}.py"
        for name in (
            "docling_parser",
            "document_layout",
            "evaluation",
            "layout_quality",
            "ocr_router",
            "pipeline",
            "table_context",
            "table_grid",
            "table_parser",
            "table_regions",
            "table_semantics",
        )
    }
)


def reader_hashes():
    return {p: sha256((ROOT / p).read_bytes()).hexdigest() for p in sorted(DEPENDENCIES)}


def check_reader(manifest):
    if manifest["reader"] != reader_hashes():
        raise ValueError("Unexpected reader or policy")


def check(manifest):
    projects = manifest["projects"]
    if (
        manifest["use"] != "RESEARCH_ONLY"
        or not projects
        or {p["panel"] for p in projects} != {"initial", "supplement"}
        or any(
            not p["jurisdiction"].startswith("AU-") or p["cohort"] not in {"JORC", "CONTROL"}
            for p in projects
        )
    ):
        raise ValueError("Unexpected Australian trial")
    # Joint validation catches collisions with previous transfer cases as well as
    # pilot, discovery, golden, regression and holdout sources (including aliases).
    previous = read_json(PRIOR)
    return validate_set({**previous, "projects": [*previous["projects"], *projects]})[
        -len(projects) :
    ]


def score_trial(manifest, predictions):
    cases = check(manifest)
    return _score(manifest, predictions, cases, ("initial", "supplement", "pooled"))


def panels(frozen):
    """Bind both development sets by hash and isolate the new projects jointly."""
    archives = {"legacy": PRIOR, "regression": MANIFEST}
    if frozen["archives"] != {
        p.name: sha256(p.read_bytes()).hexdigest() for p in archives.values()
    }:
        raise ValueError("Changed regression archive")
    if (
        frozen["use"] != "RESEARCH_ONLY"
        or {p["jurisdiction"] for p in frozen["projects"]} != {"AU-WA", "AU-SA"}
        or any(p["cohort"] not in {"JORC", "CONTROL"} for p in frozen["projects"])
    ):
        raise ValueError("Invalid fresh projects")
    projects = [
        dict(p, panel=panel)
        for panel, path in archives.items()
        for p in read_json(path)["projects"]
    ]
    projects.extend(dict(p, panel="fresh") for p in frozen["projects"])
    combined = dict(frozen, projects=projects)
    validate_set(combined)
    return combined


def score_panels(manifest, predictions):
    return _score(manifest, predictions, validate_set(manifest), ("legacy", "regression", "fresh"))


def _score(manifest, predictions, cases, groups):
    items = {p["document_sha256"]: p for p in manifest["projects"]}
    if predictions.keys() != items.keys():
        raise ValueError("Incomplete trial")
    scores = {}
    for panel in groups:
        group = [
            c for c in cases if panel == "pooled" or items[c.document_sha256]["panel"] == panel
        ]
        keys = [c.document_sha256 for c in group]
        truth = [Reading(d, *r) for d in keys for r in items[d]["reference"]]
        readings = [Reading(d, *r) for d in keys for r in predictions[d]]
        if any(r.page > items[r.document_sha256]["pages"] for r in readings):
            raise ValueError("Reading outside document")
        scores[panel] = assess(group, truth, readings)
    return scores


def regression_report(manifest, documents, predictions):
    """All cases are now development data. Store changed documents in full, even losses."""
    baseline = GENERALIZATION.with_name("generalization_metrics.json")
    previous = read_json(baseline)
    if previous["manifest_sha256"] != sha256(GENERALIZATION.read_bytes()).hexdigest():
        raise ValueError("Unexpected baseline manifest")
    cases = validate_set(manifest)
    if previous["predictions"].keys() != predictions.keys() or set(documents) != {
        c.issuer for c in cases
    }:
        raise ValueError("Incomplete regression")
    for c in cases:
        if documents[c.issuer]["status"].get("READING", 0) != len(predictions[c.document_sha256]):
            raise ValueError("Missing reading in regression")
    return dict(
        use="REGRESSION_ONLY",
        published=0,
        reader=reader_hashes(),
        baseline_sha256=sha256(baseline.read_bytes()).hexdigest(),
        documents=documents,
        changed_predictions={
            d: rows for d, rows in predictions.items() if rows != previous["predictions"][d]
        },
        scores=_score(manifest, predictions, cases, ("pooled",))["pooled"],
    )


def replay(args):
    path = GENERALIZATION if args.generalization or args.regression else MANIFEST
    frozen = read_json(path)
    if not args.regression:
        check_reader(frozen)
    if args.generalization or args.regression:
        manifest = panels(frozen)
    else:
        manifest = frozen
        check(manifest)
    rights = Rights(
        license_status="RESTRICTED",
        acquire=args.local_rights_confirmed,
        retain=args.local_rights_confirmed,
        basis="Local Australian test only",
    )
    reader = LayoutReader(args.cache, args.assets)
    units = UnitNormalizer(config().domain)
    documents = {}
    predictions = {}
    locations = {}
    diagnostics = {}
    for case in manifest["projects"]:
        digest = case["document_sha256"]
        data = approved_pdf(args.directory, digest, rights, digest)
        pages = poppler(data)
        if (
            len(pages) != case["pages"]
            or sha256("\f".join(pages).encode()).hexdigest() != case["layout_sha256"]
        ):
            raise ValueError("Source layout changed")
        native = locate(pages, units).rows
        result = reader.analyze(
            data, digest, pages, native, stage="all" if args.stage == "score" else args.stage
        )
        if args.stage != "score":
            continue
        decisions = interpret(
            result.recovery, pages, units, ocr=reader.candidate_words(result), native=native
        )
        predictions[digest] = prediction(data, digest, decisions)
        locations[digest] = {(d.page, d.line) for d in decisions if d.line is not None}
        diagnostics[digest] = (
            set(result.pages),
            {n for n, t in result.pages.items() if t.ocr_reasons},
            {r.page for r in result.recovery.regions},
            [(i.page, i.code) for i in result.recovery.issues],
        )
        documents[case["issuer"]] = dict(
            pages=len(pages),
            layout_pages=len(result.pages),
            ocr_pages=sum(bool(t.ocr_reasons) for t in result.pages.values()),
            evidence_sha256=sha256(
                json.dumps(asdict(result), sort_keys=True, allow_nan=False).encode()
            ).hexdigest(),
            candidates=len(decisions),
            unanchored=sum(d.line is None for d in decisions),
            status=Counter(d.status for d in decisions),
            kinds=Counter(d.context.kind for d in decisions),
            layout_failures=sum("LAYOUT_FAILED" in t.ocr_reasons for t in result.pages.values()),
            reasons=Counter(reason for d in decisions for reason in d.reasons),
        )
    if args.stage == "score":
        # Position alone is diagnostic. Only the strict metric counts a recovered fact.
        for case in manifest["projects"]:
            digest = case["document_sha256"]
            positions = locations[digest]
            routed, ocr, tables, issues = diagnostics[digest]
            target = {p for p, *_ in case["reference"]}
            documents[case["issuer"]]["reference_diagnostics"] = dict(
                pages=len(target),
                routed=len(target & routed),
                ocr=len(target & ocr),
                with_tables=len(target & tables),
                issues=Counter(code for page, code in issues if page in target),
            )
            documents[case["issuer"]]["reference_positions_seen"] = sum(
                (p, n) in positions for p, n, *_ in case["reference"]
            )
        if args.regression:
            report = regression_report(manifest, documents, predictions)
            save(args.output, report)
            print(json.dumps(report["scores"]["overall"], allow_nan=False))
            return
        scores = (
            score_panels(manifest, predictions)
            if args.generalization
            else score_trial(manifest, predictions)
        )
        save(
            args.output,
            dict(
                use="RESEARCH_ONLY",
                published=0,
                manifest_sha256=sha256(path.read_bytes()).hexdigest(),
                documents=documents,
                predictions=predictions,
                scores=scores,
            ),
        )
        summary = (
            {k: v["overall"] for k, v in scores.items()}
            if args.generalization
            else scores["pooled"]
        )
        print(json.dumps(summary, allow_nan=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    trial = parser.add_mutually_exclusive_group()
    trial.add_argument(
        "--regression",
        action="store_true",
        help="Current reader, development data only. Never score as a fresh trial.",
    )
    trial.add_argument(
        "--generalization",
        action="store_true",
        help="Replay disjoint legacy, regression and fresh panels with the new reader",
    )
    parser.add_argument("--mode", choices=["live"], required=True)
    parser.add_argument("--local-rights-confirmed", action="store_true", required=True)
    for name in ("directory", "cache", "assets", "output"):
        parser.add_argument("--" + name, type=Path, required=name in {"directory", "cache"})
    parser.add_argument("--stage", choices=["layout", "ocr", "score"], required=True)
    args = parser.parse_args()
    if args.stage == "score":
        if args.assets or not args.output:
            parser.error("Scoring requires --output and a prepared cache without --assets")
    elif args.output or not args.assets:
        parser.error("Preparation requires --assets and no output")
    replay(args)


if __name__ == "__main__":
    main()
