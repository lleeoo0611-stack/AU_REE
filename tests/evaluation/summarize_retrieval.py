"""Offline scoring after predictions have been frozen. No raw responses in the report."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from evaluation.vertify_jorc_retrieval import locate, source_text
from evaluation.vertify_pilot import HISTORICAL_LARGE, HISTORICAL_SMALL, MODEL_PARTS, SMALL, seal
from extraction.native_resources import scan
from ingestion.registry import content_id
from validation.review_queue import Review, ReviewQueue

ROOT = Path(__file__).resolve().parents[2]
PILOT = ROOT / "config/pilot_evidence.json"
HISTORY = Path(__file__).with_name("jorc_regression.json")


def grade(case, record, ref):
    attempts = record.get("attempts", [])
    actual = record.get("fields", {})
    if len(attempts) > 2 or (len(attempts) == 2 and attempts[0] == actual):
        raise ValueError("Retry budget violated")
    if set(ref) != set(case["fields"]):
        raise ValueError("Incomplete reference")
    start, end = case.get("lines", (1, 10**6))
    located = case["page"] == record.get("page") and start <= record.get("line", 0) <= end
    agree = bool(attempts and actual and attempts[-1] == actual)
    prediction = actual if agree else {}
    matched = sum(located and prediction.get(k) == v for k, v in ref.items())
    return dict(
        status=record["status"],
        located=located,
        attempts=len(attempts),
        agreement=agree,
        checks_clear=agree and record["status"] in {"MASS_PASS", "LITERAL_ONLY"},
        expected=len(ref),
        predicted=len(prediction),
        matched=matched,
        exact=located and prediction == ref,
    )


def historical():
    for ref in json.loads(HISTORY.with_name("jorc_sources.json").read_bytes()):
        values = {
            "tonnage_mt": ref["tonnage_mt"],
            "treo_pct" if ref["grade_unit"] == "%" else "treo_ppm": ref["treo"],
        }
        for key in ("treo_no_ce_ppm", "contained_t"):
            if ref[key] is not None:
                values[key] = ref[key]
        yield ref["sha256"], (ref["page"], values)


def totals(rows):
    tp = sum(r["matched"] for r in rows)
    reference = sum(r["expected"] for r in rows)
    predicted = sum(r["predicted"] for r in rows)
    return dict(
        tasks=len(rows),
        located=sum(r["located"] for r in rows),
        exact=sum(r["exact"] for r in rows),
        tp=tp,
        fp=predicted - tp,
        fn=reference - tp,
        precision=tp / predicted if predicted else None,
        recall=tp / reference if reference else None,
        f1=2 * tp / (reference + predicted) if reference + predicted else None,
    )


def audit(manifest, folder, pdfs, references, queue):
    history = dict(historical())
    meta = json.loads((folder / "run.json").read_bytes())
    raw = (folder / "final.jsonl").read_bytes()
    if (
        meta["manifest"] != sha256(manifest.read_bytes()).hexdigest()
        or meta["attempts"] != sha256(raw).hexdigest()
        or (meta["initial_model"], meta["retry_model"])
        not in {(seal(SMALL), seal(MODEL_PARTS)), (HISTORICAL_SMALL, HISTORICAL_LARGE)}
    ):
        raise ValueError("Unrecognised run")
    initial = (folder / "initial.jsonl").read_bytes().splitlines()
    cases = json.loads(manifest.read_bytes())["projects"]
    results = []
    for case, before, after in zip(cases, initial, raw.splitlines(), strict=True):
        digest = case["document_sha256"]
        pid = case["project_id"]
        record = json.loads(after)
        text = source_text(pdfs, digest)
        rows = scan(text)
        if case["scope"] == "RESOURCE_WINDOW":
            data, _ = locate(case, text, rows)
        else:
            data = {"status": "OUT_OF_SCOPE"}
        expected = dict(project_id=pid, document_sha256=digest, candidates=len(rows), **data)
        attempts = record.get("attempts", [])
        if attempts:
            expected["attempts"] = attempts[:1]
        if expected != json.loads(before) or expected != {
            **record,
            **({"attempts": attempts[:1]} if attempts else {}),
        }:
            raise ValueError("Source replay mismatch")
        if case["scope"] != "RESOURCE_WINDOW":
            continue
        if manifest == HISTORY:
            page, ref = history[digest]
            case = dict(case, page=page)
        else:
            ref = references[pid]
            if seal(ref) != case["reference"]:
                raise ValueError("Changed reference")
        summary = grade(case, record, ref)
        results.append(dict(project_id=pid, document_sha256=digest, **summary))
        if (
            not summary["checks_clear"]
            or not summary["exact"]
            or len(attempts) > 1
            or case.get("exclusion")
        ):
            failure = (
                record["status"]
                if not attempts
                else "MODEL_DISAGREEMENT"
                if not summary["agreement"]
                else "REFERENCE_CONFLICT"
                if not summary["exact"]
                else case.get("exclusion", "RETRY_RECORDED")
            )
            key = uuid5(NAMESPACE_URL, "native/" + pid + "/" + seal(record))
            queue.append(
                Review(
                    review_id=key,
                    document_id=content_id(digest),
                    source_hash=digest,
                    page_number=record.get("page"),
                    field_name="native_resources",
                    original_value=json.dumps(attempts[0]) if attempts else None,
                    corrected_value=json.dumps(attempts[1]) if len(attempts) == 2 else None,
                    escalation_attempts=int(len(attempts) == 2),
                    error_code=failure,
                    review_reason="Diagnostic only",
                ),
                expected=0,
            )
    return dict(run=meta, summary=totals(results), results=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    folder = args.directory
    queue = ReviewQueue(folder / "review_queue.json")
    references = json.loads((folder / "native_references.json").read_bytes())
    report = dict(
        use="RESEARCH_ONLY",
        independent_holdout=False,
        published=0,
        pilot=audit(PILOT, folder / "retrieval_pilot", folder / "pdfs", references, queue),
        historical=audit(HISTORY, folder / "regression", folder / "pdfs", {}, queue),
    )
    with args.output.open("x") as stream:
        print(json.dumps(report, indent=2), file=stream)
    print(report["pilot"]["summary"], report["historical"]["summary"])
