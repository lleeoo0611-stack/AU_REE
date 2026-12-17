"""Replay a frozen full-document reader locally. Never provide target rows to discovery."""

import argparse
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from contracts.snapshot import config
from extraction.pipeline import approved_pdf
from extraction.resource_tables import locate
from ingestion.documents import poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from validation.transfer import Identity, Reading, assess, bind_reading, guard, signature
from validation.units import UnitNormalizer

MANIFEST = Path(__file__).with_name("table_transfer_set.json")
ROOT = MANIFEST.parents[2]
COHORTS = ("JORC", "NI43-101", "CONTROL")
DEPENDENCIES = {
    "src/extraction/resource_tables.py",
    "src/validation/units.py",
    "src/domain/checks.py",
    "src/ingestion/documents.py",
    "config/domain_invariants.yaml",
}


def check_reader(manifest):
    if manifest["reader"] != {
        path: sha256((ROOT / path).read_bytes()).hexdigest() for path in DEPENDENCIES
    }:
        raise ValueError("Replay with the frozen reader and rules")


def identity(item):
    return Identity.model_validate_json(
        json.dumps({k: item[k] for k in Identity.model_fields if k in item})
    )


def validate_set(manifest):
    trials = manifest["projects"]
    if manifest["use"] != "RESEARCH_ONLY" or {p["cohort"] for p in trials} != set(COHORTS):
        raise ValueError("Unexpected evaluation set")
    pilot = read_json(ROOT / "config/pilot_evidence.json")["projects"]
    roster = {p["project_id"]: p for p in read_json(ROOT / "config/pilot.json")["candidates"]}
    if roster.keys() != {p["project_id"] for p in pilot}:
        raise ValueError("Incomplete pilot manifest")
    history = [identity(p | {"aliases": roster[p["project_id"]].get("aliases", [])}) for p in pilot]
    history += [identity(p) for p in read_json(MANIFEST.with_name("jorc_holdout.json"))["projects"]]
    cases = [identity(item) for item in trials]
    guard(cases, history)
    # Additional publications from these and related projects are in separate indexes.
    prior = read_json(ROOT / "tests/fixtures/golden/split.json")["documents"]
    regression = read_json(MANIFEST.with_name("jorc_regression.json"))["projects"]
    ids = {pid for p in prior for pid in p["project_ids"]} | {p["project_id"] for p in regression}
    issuers = {p["issuer"] for p in prior}
    hashes = {p["sha256"] for p in prior} | {p["document_sha256"] for p in regression}
    hashes.update(s["sha256"] for p in pilot for s in p.get("support", []))
    with MANIFEST.with_name("document_sources.csv").open() as stream:
        for source in csv.DictReader(stream):
            hashes.add(source["sha256"])
            issuers.add(source["source"].split("/")[1])
    for case, item in zip(cases, trials, strict=True):
        if str(case.project_id) in ids or case.issuer in issuers or case.document_sha256 in hashes:
            raise ValueError("Earlier evaluation or coverage overlap")
        if (item["cohort"] == "CONTROL") == bool(item["reference"]) or any(
            not 1 <= row[0] <= item["pages"] for row in item["reference"]
        ):
            raise ValueError("Invalid reference coverage")
    return cases


def predict(data, pages):
    # No case, issuer, target, reference position or field value is available here.
    discovery = locate(pages, UnitNormalizer(config().domain))
    digest = sha256(data).hexdigest()
    salt = sha256(b"AU_REE:table-transfer\x00" + data).digest()

    def token(cell):
        return signature(cell.raw, cell.raw_unit, str(cell.value), cell.unit)

    predictions = []
    for row in discovery.rows:
        literal = Reading(
            digest,
            row.page,
            row.line,
            row.category,
            token(row.cells["tonnage"]),
            token(row.cells["treo"]),
        )
        bound = bind_reading(salt, literal)
        predictions.append([row.page, row.line, row.category, bound.tonnage, bound.treo])
    return predictions


def evaluate(manifest, predictions):
    cases = validate_set(manifest)
    metadata = {p["document_sha256"]: p for p in manifest["projects"]}
    if predictions.keys() != metadata.keys():
        raise ValueError("Missing or extra document")
    result = {}
    for cohort in ("all", *COHORTS):
        group = [
            c for c in cases if cohort == "all" or metadata[c.document_sha256]["cohort"] == cohort
        ]
        keys = [c.document_sha256 for c in group]
        truth = [Reading(d, *r) for d in keys for r in metadata[d]["reference"]]
        proposed = [Reading(d, *r) for d in keys for r in predictions[d]]
        if any(r.page > metadata[r.document_sha256]["pages"] for r in proposed):
            raise ValueError("Proposal outside source document")
        result[cohort] = assess(group, truth, proposed)
    return result


def replay(directory, manifest, rights):
    check_reader(manifest)
    validate_set(manifest)
    predictions = {}
    for item in manifest["projects"]:
        digest = item["document_sha256"]
        data = approved_pdf(directory, digest, rights, digest)
        pages = poppler(data)
        layout = sha256("\f".join(pages).encode()).hexdigest()
        if layout != item["layout_sha256"] or len(pages) != item["pages"]:
            raise ValueError("Unexpected layout or incomplete page coverage")
        predictions[digest] = predict(data, pages)
    return predictions


def window_hits(task, doc):
    """Count proposals containing every sealed literal in a prior window. Select no answer."""
    from evaluation.vertify_pilot import seal

    matches = Counter()
    alerts = set()
    leads = candidates = 0
    first, last = task["lines"]
    for row in doc["rows"] + doc["additional"]:
        if row["page"] != task["page"] or not first <= row["line"] <= last:
            continue
        candidates += 1
        alerts.update(row.get("context_flags", []))
        if row["status"] not in ("MASS_PASS", "LITERAL_ONLY"):
            alerts.add(row["status"])
        fields = dict(row.get("fields", {}))
        for name, cell in row.get("cells", {}).items():
            field = "contained" if name == "contained_treo" else name
            unit = cell["raw_unit"].lower().replace("%", "pct")
            fields[field + "_" + unit] = cell["raw"]
        if (
            set(task["fields"]) <= fields.keys()
            and seal({k: fields[k] for k in task["fields"]}) == task["reference"]
        ):
            matches[row.get("kind", "PRIMARY")] += 1
            leads += row["project_lead"] == task["project_id"]
    return dict(
        candidates=candidates,
        matches=dict(matches),
        project_lead_matches=leads,
        alerts=sorted(alerts),
    )


def regression(rows):
    metrics = read_json(MANIFEST.with_name("table_metrics.json"))
    registry = read_json(MANIFEST.with_name("document_metrics.json"))
    pilot = ROOT / "config/pilot_evidence.json"
    digest = sha256(rows.read_bytes()).hexdigest()
    if (
        digest != metrics["files"]["resource_rows.json"]
        or sha256(pilot.read_bytes()).hexdigest() != registry["inputs"]["evidence"]
    ):
        raise ValueError("Pilot or table evidence mismatch")
    docs = read_json(rows)
    projects = {}
    for task in read_json(pilot)["projects"]:
        if task["scope"] != "RESOURCE_WINDOW":
            continue
        doc = docs.get(task["document_sha256"], dict(rows=[], additional=[]))
        projects[task["project_id"]] = window_hits(task, doc)
    return dict(
        use="RESEARCH_ONLY",
        resource_rows_sha256=digest,
        evidence_sha256=registry["inputs"]["evidence"],
        projects=projects,
        windows=len(projects),
        with_matches=sum(bool(r["matches"]) for r in projects.values()),
        with_project_lead=sum(r["project_lead_matches"] > 0 for r in projects.values()),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--directory", type=Path)
    sources.add_argument("--pilot-rows", type=Path)
    parser.add_argument("--local-rights-confirmed", required=True, action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.pilot_rows:
        result = regression(args.pilot_rows)
        with args.output.open("x") as stream:
            stream.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(result["with_matches"], "/", result["windows"])
        return
    manifest = read_json(MANIFEST)
    rights = Rights(
        basis="Local research replay only",
        license_status="RESTRICTED",
        acquire=args.local_rights_confirmed,
        retain=args.local_rights_confirmed,
    )
    predicted = replay(args.directory, manifest, rights)
    result = dict(
        use="RESEARCH_ONLY",
        manifest_sha256=sha256(MANIFEST.read_bytes()).hexdigest(),
        predictions=predicted,
        scores=evaluate(manifest, predicted),
    )
    with args.output.open("x") as stream:
        stream.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result["scores"]["all"], indent=2))


if __name__ == "__main__":
    main()
