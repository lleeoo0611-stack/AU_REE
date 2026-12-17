"""Local model agreement on one preselected detail per source, never a reference score."""

import argparse
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from pydantic import TypeAdapter

from contracts.snapshot import config
from evaluation.vertify_jorc_retrieval import MODEL_PARTS, SMALL, ask, load_model
from extraction.pipeline import approved_pdf
from extraction.resource_tables import locate
from ingestion.documents import poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from validation.units import UnitNormalizer

FOLDER = Path(__file__).parent


def check_one(model, pages, count):
    rows = locate(pages, UnitNormalizer(config().domain)).rows
    if len(rows) != count:
        raise ValueError("Table discovery changed")
    row = next((r for r in rows if not r.summary), None)
    if not row:
        return dict(status="SUMMARY_ONLY")
    header = pages[row.header_page - 1].splitlines()[row.header_start - 1 : row.header_end]
    line = pages[row.page - 1].splitlines()[row.line - 1]
    source = "\n".join([*header, line])
    task = dict(
        fields=["ore_tonnage", "treo_grade"],
        target=(
            "Read the last line. Copy the ore tonnage and full TREO grade exactly as printed. "
            "Exclude contained metal, TREO minus CeO2 and percentages of TREO. Do not convert."
        ),
    )
    result = ask(model, task, [], source)
    return dict(
        status=row.status,
        page=row.page,
        line=row.line,
        source_sha256=sha256(source.encode()).hexdigest(),
        tonnage_agrees=result.get("ore_tonnage") == row.cells["tonnage"].raw,
        grade_agrees=result.get("treo_grade") == row.cells["treo"].raw,
        incomplete=not (result.get("ore_tonnage") and result.get("treo_grade")),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("directory", "rights", "models", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument(
        "--live", required=True, action="store_true", help="Explicitly allow local inference"
    )
    parser.add_argument("--large", action="store_true")
    args = parser.parse_args(argv)
    if args.output.exists():
        raise FileExistsError(args.output)
    metrics = read_json(FOLDER / "table_metrics.json")
    source = FOLDER / "table_documents.csv"
    if sha256(source.read_bytes()).hexdigest() != metrics["files"][source.name]:
        raise ValueError("Unexpected source selection")
    with source.open() as f:
        docs = [row for row in csv.DictReader(f) if int(row["rows"])]
    if len({d["sha256"] for d in docs}) != len(docs) or len(docs) != metrics["with_rows"]:
        raise ValueError("Incomplete source selection")
    provenance = read_json(FOLDER / "document_metrics.json")
    index = FOLDER / "document_sources.csv"
    if (
        sha256(index.read_bytes()).hexdigest() != provenance["files"][index.name]
        or sha256(args.rights.read_bytes()).hexdigest() != provenance["inputs"]["grants"]
    ):
        raise ValueError("Changed source or permissions manifest")
    grants = TypeAdapter(dict[str, Rights]).validate_python(read_json(args.rights))
    permitted = {}
    with index.open() as f:
        for entry in csv.DictReader(f):
            if entry["status"] == "REGISTERED" and entry["source"] in grants:
                grant = grants[entry["source"]]
                grant.require_local()
                permitted[entry["sha256"]] = grant
    if any(d["sha256"] not in permitted for d in docs):
        raise PermissionError("Incomplete local grants")
    parts = MODEL_PARTS if args.large else SMALL
    model = load_model(args.models, parts)
    checks = {}
    for doc in docs:
        key = doc["sha256"]
        data = approved_pdf(args.directory, key, permitted[key], key)
        pages = poppler(data)
        if len(pages) != int(doc["pages"]):
            raise ValueError("Incomplete page coverage")
        checks[key] = check_one(model, pages, int(doc["rows"]))
    called = [v for v in checks.values() if v["status"] != "SUMMARY_ONLY"]
    summary = dict(
        documents=len(checks),
        calls=len(called),
        incomplete=sum(v["incomplete"] for v in called),
        both=sum(v["tonnage_agrees"] and v["grade_agrees"] for v in called),
        tonnage=sum(v["tonnage_agrees"] for v in called),
        grade=sum(v["grade_agrees"] for v in called),
        parser_status=Counter(v["status"] for v in checks.values()),
    )
    result = dict(
        use="RESEARCH_ONLY",
        weights=parts,
        selection_sha256=metrics["files"][source.name],
        checks=checks,
        summary=summary,
    )
    with args.output.open("x") as f:
        f.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
