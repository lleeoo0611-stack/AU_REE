"""Local-only evaluation. Keep frozen results separate from post-hoc model diagnostics."""

import argparse
import json
import re
from hashlib import sha256
from pathlib import Path

from evaluation.vertify_jorc_retrieval import ask, load_model, source_text
from evaluation.vertify_pilot import MODEL_PARTS, seal

MANIFEST = Path(__file__).with_name("jorc_holdout.json")


def normalized(name):
    return re.sub(r"[^a-z0-9]", "", name.casefold()).removesuffix("project")


def check_split(cases):
    root = MANIFEST.parents[2]
    pilot_path = root / "config/pilot_evidence.json"
    history_path = MANIFEST.with_name("jorc_regression.json")

    pilot = json.loads(pilot_path.read_bytes())["projects"]
    history = json.loads(history_path.read_bytes())["projects"]
    golden = json.loads((root / "tests/fixtures/golden/split.json").read_bytes())["documents"]
    roster = json.loads((root / "config/pilot.json").read_bytes())["candidates"]
    if not cases:
        raise ValueError("Empty holdout")
    ids = {p["project_id"] for p in pilot + history + roster}
    ids.update(key for doc in golden for key in doc["project_ids"])
    issuers = {p["issuer"].casefold() for p in pilot + golden + roster}
    names = {normalized(n) for p in roster for n in [p["project_name"], *p.get("aliases", [])]}
    hashes = {p["document_sha256"] for p in pilot + history} | {d["sha256"] for d in golden}
    for case in cases:
        for seen, value in (
            (ids, case["project_id"]),
            (issuers, case["issuer"].casefold()),
            (names, normalized(case["project"])),
            (hashes, case["document_sha256"]),
        ):
            if not value or value in seen:
                raise ValueError("Overlap with another project, issuer or document")
            seen.add(value)
        if case["scope"] != "RESOURCE_WINDOW" or not case["fields"]:
            raise ValueError("Expected numeric tasks")


def window(text, target):
    """Exploratory path. A unique row under a resource caption, without parser answers."""
    match = re.fullmatch(r"(?:(Table \d+) )?(Measured|Indicated|Inferred|Total)", target, re.I)
    if not match:
        return None
    table, category = match.groups()
    hits = []
    for page, body in enumerate(text.split("\f"), 1):
        lines = body.splitlines()
        start = None
        for i, line in enumerate(lines):
            if re.search(r"\b(?:ore reserves?|exploration target|table \d+)\b", line, re.I):
                start = None
            if re.search(r"\bmineral resources?\b", line, re.I) and (
                not table or re.search(r"\b" + table + r"\b", line, re.I)
            ):
                start = i
            if start is None or not re.match(r"^\s*" + category + r"\s+\d", line, re.I):
                continue
            headers = []
            for header in lines[start:i]:
                if re.search(r"\d\s{2,}[\d,]+", header):
                    break
                if header.strip():
                    headers.append(header)
            if not any(re.search(r"\bTREO\b", h, re.I) for h in headers):
                continue
            source = "\n".join([*headers, line])
            if len(source) <= 1800:
                hits.append((page, i + 1, source))
    return hits[0] if len(hits) == 1 else None


def predict(folder, cases):
    model = load_model(folder / "models", MODEL_PARTS)
    with (folder / "exploratory.jsonl").open("x") as stream:
        for case in cases:
            text = source_text(folder / "pdfs", case["document_sha256"])
            hit = window(text, case["target"])
            fields = (
                ask(model, {"target": case["target"], "fields": case["fields"]}, [], hit[2])
                if hit
                else {}
            )
            print(
                json.dumps(dict(project_id=case["project_id"], window=seal(hit), values=fields)),
                file=stream,
                flush=True,
            )


def evaluate(folder, cases):
    from evaluation.summarize_retrieval import audit, totals
    from validation.review_queue import ReviewQueue

    refs = json.loads((folder / "holdout_references.json").read_bytes())
    frozen = audit(
        MANIFEST,
        folder / "holdout",
        folder / "pdfs",
        refs,
        ReviewQueue(folder / "review_queue.json"),
    )
    path = folder / "exploratory.jsonl"
    results = []
    for case, line in zip(cases, path.read_bytes().splitlines(), strict=True):
        record = json.loads(line)
        pid = case["project_id"]
        digest = case["document_sha256"]
        hit = window(source_text(folder / "pdfs", digest), case["target"])
        if record["project_id"] != pid or record["window"] != seal(hit):
            raise ValueError("Changed task or input")
        located = bool(
            hit and hit[0] == case["page"] and case["lines"][0] <= hit[1] <= case["lines"][1]
        )
        values = {k: v for k, v in record["values"].items() if v}
        ref = refs[pid]
        results.append(
            dict(
                project_id=pid,
                document_sha256=digest,
                located=located,
                attempts=int(bool(hit)),
                expected=len(ref),
                predicted=len(values),
                matched=sum(located and values.get(k) == v for k, v in ref.items()),
                exact=located and ref == values,
            )
        )
    return dict(
        use="RESEARCH_ONLY",
        published=0,
        baseline=sha256(MANIFEST.read_bytes()).hexdigest(),
        frozen=frozen,
        exploratory=dict(
            model=seal(MODEL_PARTS),
            predictions=sha256(path.read_bytes()).hexdigest(),
            summary=totals(results),
            results=results,
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--local-rights-confirmed", required=True, action="store_true")
    parser.add_argument("--mode", required=True, choices=["live", "score"])
    args = parser.parse_args()
    cases = json.loads(MANIFEST.read_bytes())["projects"]
    check_split(cases)
    if args.mode == "live":
        predict(args.directory, cases)
    else:
        print(json.dumps(evaluate(args.directory, cases), indent=2))
