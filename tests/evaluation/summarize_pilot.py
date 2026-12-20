"""Recheck private evaluation records against local PDFs and emit a field-free audit."""

import argparse
import json
import subprocess
from collections import Counter
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from evaluation.vertify_pilot import (
    HISTORICAL_LARGE,
    HISTORICAL_SMALL,
    MODEL_PARTS,
    SMALL,
    check_fields,
    excerpt,
    seal,
)
from evaluation.vertify_pilot_gis import CONFIG, LOCK
from ingestion.registry import content_id
from validation.review_queue import Review, ReviewQueue


def load(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def verify_record(case, record, source, model):
    if (
        record["model_sha256"] != (seal(model) if isinstance(model, dict) else model)
        or record["source_sha256"] != sha256(source.encode()).hexdigest()
        or any(record[k] != case[k] for k in ("project_id", "page", "document_sha256"))
    ):
        raise ValueError("Unexpected model or source")
    fields = record["fields"]
    expected = check_fields(case, fields, source) if fields else "EXTRACTION_FAILED"
    if expected != record["status"]:
        raise ValueError("Check result mismatch")
    return expected


def evaluate(directory, baseline, constrained, queue):
    audit = []
    for case, first, second in zip(
        json.loads(CONFIG.read_bytes())["projects"], baseline, constrained, strict=True
    ):
        digest = case["document_sha256"]
        pdf = directory / (digest + ".pdf")
        if sha256(pdf.read_bytes()).hexdigest() != digest:
            raise ValueError("Changed PDF")
        text = subprocess.check_output(["pdftotext", "-layout", str(pdf), "-"], encoding="utf8")
        source = excerpt(text, case["page"], *case["lines"])
        pid = case["project_id"]
        result = dict(project_id=pid, source_sha256=first["source_sha256"])
        pair = (first["model_sha256"], second["model_sha256"])
        if pair not in {(seal(MODEL_PARTS), seal(SMALL)), (HISTORICAL_LARGE, HISTORICAL_SMALL)}:
            raise ValueError("Unrecognised model pair")
        for label, model, record in [
            ("baseline", pair[0], first),
            ("constrained", pair[1], second),
        ]:
            result[label] = verify_record(case, record, source, model)
            key = uuid5(NAMESPACE_URL, "pilot/" + pid + "/" + digest + "/" + seal(record))
            event = Review(
                review_id=key,
                document_id=content_id(digest),
                source_hash=digest,
                page_number=case["page"],
                field_name=case["scope"],
                original_value=None,
                error_code=result[label]
                if result[label] not in {"MASS_PASS", "LITERAL_ONLY"}
                else case["exclusion"],
                review_reason=case["exclusion"],
                model_id=record["model_sha256"],
            )
            queue.append(event, expected=0)
        audit.append(result)
    return audit


def public_summary(batches):
    observations = json.loads(LOCK.with_name("pilot_observations.json").read_bytes())
    keys = {
        k
        for p in observations["projects"]
        for k, state in p["titles"].items()
        if state != "NO_MATCH"
    }
    first = [k for b in batches for k in b["matched"]]
    retries = [r for b in batches for r in b.get("retry", [])]
    final = first + [k for b in retries for k in b["matched"]]
    if (
        sum(b["count"] for b in batches) != len(keys)
        or not set(final) <= keys
        or len(final) != len(set(final))
    ):
        raise ValueError("Unexpected title inventory")
    return dict(
        records=len(keys),
        first_pass=len(first),
        after_retry=len(final),
        unmatched=sorted(keys - set(final)),
        requests=[
            {k: b[k] for k in ("model", "input_sha256", "output_sha256", "count")}
            | dict(matches=len(b["matched"]))
            for b in batches + retries
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ["directory", "baseline", "constrained", "public", "queue", "output"]:
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    audit = evaluate(
        args.directory, load(args.baseline), load(args.constrained), ReviewQueue(args.queue)
    )
    report = dict(
        use="RESEARCH_ONLY",
        manifest_sha256=sha256(CONFIG.read_bytes()).hexdigest(),
        layers_sha256=sha256(LOCK.read_bytes()).hexdigest(),
        public_titles=public_summary(load(args.public)),
        summary={key: dict(Counter(p[key] for p in audit)) for key in ["baseline", "constrained"]},
        windows=audit,
    )
    with args.output.open("x") as stream:
        print(json.dumps(report, indent=2), file=stream)


if __name__ == "__main__":
    main()
