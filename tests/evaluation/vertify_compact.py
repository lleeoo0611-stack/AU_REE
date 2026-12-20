"""Explicit local replay against authorized, cached tables. Emit counts only."""

import argparse
import hashlib
import json
import time
from collections import Counter
from pathlib import Path
from uuid import UUID

from au_ree.research_audit import research_sources
from au_ree.semantic_audit import bind_grid, inventory
from au_ree.tables import native_pages
from evaluation.vertify_pilot import MODEL_PARTS
from evaluation.vertify_semantic_baseline import BASELINE, compare
from extraction.compact import INSTRUCTIONS, contract, expand, request
from extraction.docling_parser import DoclingParser
from extraction.layout_comparison import compare_layout
from extraction.logical_evidence import fingerprint, text_fingerprints
from extraction.pipeline import approved_pdf, bind
from extraction.semantic import readback
from extraction.semantic_comparison import from_plan, paired
from extraction.table_regions import recover
from ingestion.documents import poppler
from ingestion.intake import read_json
from ingestion.national_roster import load_roster, words
from resolution.semantic_validation import assess


def load_model(folder):
    for name, digest in MODEL_PARTS.items():
        with (folder / name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise ValueError("Unexpected model weights")
    from llama_cpp import Llama

    return Llama(
        model_path=str(folder / next(iter(MODEL_PARTS))),
        n_ctx=16384,
        n_batch=512,
        n_threads=4,
        n_threads_batch=4,
        seed=11,
        verbose=False,
        chat_format="chatml",
    )


def generate(model, source, rights):
    rights.require_local()
    if not any(not c.header and c.text.strip() for p in source.parts for c in p.cells):
        return None, dict(calls=0, finish="NO_DATA_CELLS", elapsed=0, tokens=0, output=0)
    from llama_cpp import LlamaGrammar

    grammar = LlamaGrammar.from_json_schema(json.dumps(contract(source)), verbose=False)
    messages = [
        dict(role="system", content=INSTRUCTIONS),
        dict(role="user", content=request(source)),
    ]
    start = time.monotonic()
    response = model.create_chat_completion(
        messages=messages, grammar=grammar, max_tokens=160, temperature=0, seed=11
    )
    result = response["choices"][0]
    stats = dict(
        calls=1,
        elapsed=round(time.monotonic() - start, 2),
        tokens=response["usage"]["total_tokens"],
        output=response["usage"]["completion_tokens"],
        finish=result["finish_reason"],
    )
    return result["message"]["content"] if stats["finish"] == "stop" else None, stats


def layout_trial(root, digest, rights, page, assets):
    rights.require_local()
    data = approved_pdf(root / "raw" / "pdf", digest, rights, digest)

    def convert(fast):
        raw = DoclingParser(assets, fast=fast).convert(data, (page, page))
        return bind(raw, digest, 1, first=page)[0]

    return compare_layout(digest, convert(False), lambda: convert(True))


def source_replay(digest, pages, layout, reference, linked):
    """Compare new source locators with the locked historical positives, never grade them."""
    n = layout.number
    keys = text_fingerprints(digest, pages)
    source = recover(digest, pages, [], {n: layout}, {}, {})
    for candidate in source.candidates:
        if candidate.page != n or candidate.conflict or not candidate.line:
            continue
        line = candidate.line
        for witness in candidate.evidence:
            if witness.engine == "DOCLING":
                keys.add(
                    fingerprint(
                        digest,
                        n,
                        line,
                        pages[n - 1].splitlines()[line - 1],
                        witness.ore.header,
                        witness.grade.header,
                    )
                )
    # Labels enter only after both literal readers have finished.
    projects = set(map(str, linked))
    targets = {
        r["anchor_id"]
        for r in reference["documents"][digest]["rows"]
        if r["project_id"] in projects
        and r["page"] == n
        and r["level"] in ("A", "B")
        and r["anchor_kind"] == "TEXT_LINE"
    }
    return dict(historical_lines=len(targets), reproduced_lines=len(keys & targets), regraded=False)


def detail_counts(plan, checks, aliases):
    """A page may report several projects. Count only the requested owner's details."""
    owner = words(plan.project.quote or "") in aliases
    details = {row.row_id for row in plan.rows if row.role == "DETAIL"}
    local = [
        c for c in checks if owner and c.row_id in details and "PROJECT_CONFLICT" not in c.issues
    ]
    return dict(
        target_details=len(local),
        target_without_conflicts=sum(not c.issues for c in local),
        regraded=False,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", required=True, help="Run an authorised local evaluation"
    )
    for key in ("root", "run", "weights", "assets"):
        parser.add_argument("--" + key, type=Path, required=key == "root")
    parser.add_argument("--digest", required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--source-id")
    target.add_argument("--compare-page", type=int)
    target.add_argument("--anchor-page", type=int)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--project-id", type=UUID, help="Score only after local inference")
    args = parser.parse_args()
    roster = load_roster()
    names = {p.project_id: p.names for p in roster.projects}
    rights, linked = research_sources(args.root, roster)[args.digest]
    if args.project_id is not None and args.project_id not in linked:
        parser.error("Target project is not linked to this document")
    if args.anchor_page is not None:
        if not args.reference or not args.assets or args.anchor_page < 1:
            parser.error("anchor replay requires a positive page, --assets and --reference")
        reference = read_json(args.reference)
        compare(read_json(BASELINE), reference, reference)
        n = args.anchor_page
        rights.require_local()
        data = approved_pdf(args.root / "raw" / "pdf", args.digest, rights, args.digest)
        layout = bind(DoclingParser(args.assets).convert(data, (n, n)), args.digest, 1, first=n)[0]
        targets = {args.project_id} if args.project_id else linked
        print(json.dumps(source_replay(args.digest, poppler(data), layout, reference, targets)))
        return
    if args.compare_page is not None:
        if args.compare_page < 1 or not args.assets:
            parser.error("comparison requires a positive page and --assets")
        print(
            json.dumps(layout_trial(args.root, args.digest, rights, args.compare_page, args.assets))
        )
        return
    if not args.run or not args.weights:
        parser.error("table evaluation requires --run and --weights")
    data, pages, items = inventory(args.root, args.run, args.digest, rights)
    source, grid = bind_grid(pages, items, args.source_id)
    model = load_model(args.weights)
    try:
        raw, report = generate(model, source, rights)
    finally:
        model.close()
    if raw is not None:
        try:
            plan = expand(source, raw, {a for ns in names.values() for a in ns})
            values = readback(source, plan)
            checks = assess(
                source, plan, native_pages(data, {p.page for p in source.parts}), names, linked
            )
            report.update(
                status="READBACK" if values else "ABSTAIN",
                issues=Counter(i for r in checks for i in r.issues),
                comparison=paired(grid, from_plan(source, plan)),
            )
            if args.project_id:
                report.update(detail_counts(plan, checks, names[args.project_id]))
        except ValueError as exc:
            report.update(
                status="REJECTED",
                reason=str(exc)
                if str(exc).replace("_", "").isalpha() and str(exc).isupper()
                else "INVALID_PLAN",
            )
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
