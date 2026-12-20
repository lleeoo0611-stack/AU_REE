"""Explicit local replay against authorized, cached tables. Emit counts only."""

import argparse
import hashlib
import json
import time
from collections import Counter
from pathlib import Path

from au_ree.research_audit import research_sources
from au_ree.semantic_audit import bind_grid, inventory
from au_ree.tables import native_pages
from evaluation.vertify_pilot import MODEL_PARTS
from extraction.compact import INSTRUCTIONS, contract, expand, request
from extraction.semantic import readback
from extraction.semantic_comparison import from_plan, paired
from ingestion.national_roster import load_roster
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", required=True, help="Run the local model only"
    )
    for key in ("root", "run", "weights"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--digest", required=True)
    parser.add_argument("--source-id", required=True)
    args = parser.parse_args()
    roster = load_roster()
    names = {p.project_id: p.names for p in roster.projects}
    rights, linked = research_sources(args.root, roster)[args.digest]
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
