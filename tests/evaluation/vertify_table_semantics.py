"""Local development regression only. Only salted predictions and aggregate counts may leave."""

import argparse
import json
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from contracts.snapshot import config
from evaluation.verify_layout import FIXTURES, references
from evaluation.vertify_table_transfer import MANIFEST, check_reader, evaluate, validate_set
from extraction.document_layout import LayoutReader
from extraction.pipeline import approved_pdf, load_layout, load_ocr, save
from extraction.resource_tables import locate
from extraction.table_regions import recover
from extraction.table_semantics import interpret
from ingestion.documents import poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from validation.transfer import Reading, bind_reading, signature
from validation.units import UnitNormalizer

LAYOUT = MANIFEST.with_name("layout_metrics.json")


def retained(manifest, prior, current):
    count = 0
    for case in manifest["projects"]:
        doc = case["document_sha256"]
        gold, old, new = (
            Counter(map(tuple, rows)) for rows in (case["reference"], prior[doc], current[doc])
        )
        count += (gold & old & new).total()
    return count


def prediction(data, digest, decisions):
    def token(measure):
        return signature(
            measure.raw_value,
            measure.raw_unit,
            str(measure.normalized_value),
            measure.normalized_unit,
        )

    salt = sha256(b"AU_REE:table-transfer\x00" + data).digest()
    rows = []
    for d in decisions:
        if d.publishable:
            raise ValueError("Unexpected publication")
        if d.status != "READING":
            continue
        label = "SUBTOTAL" if d.context.row_type == "SUBTOTAL" else d.context.category
        row = Reading(digest, d.page, d.line, label, token(d.ore), token(d.treo))
        bound = bind_reading(salt, row)
        rows.append([row.page, row.line, label, bound.tonnage, bound.treo])
    return rows


def classify(args, manifest, baseline, units):
    reader = LayoutReader(args.cache)
    rights = Rights(
        basis="Local regression only",
        license_status="RESTRICTED",
        acquire=args.local_rights_confirmed,
        retain=args.local_rights_confirmed,
    )
    proposed = {}
    records = {}
    for case in manifest["projects"]:
        digest = case["document_sha256"]
        data = approved_pdf(args.directory, digest, rights, digest)
        pages = poppler(data)
        if (
            len(pages) != case["pages"]
            or sha256("\f".join(pages).encode()).hexdigest() != case["layout_sha256"]
        ):
            raise ValueError("Unexpected input layout")
        native = locate(pages, units).rows
        result = reader.analyze(data, digest, pages, native)
        old = baseline["documents"][case["issuer"]]
        actual = sha256(
            json.dumps(asdict(result), sort_keys=True, allow_nan=False).encode()
        ).hexdigest()
        if actual != old["evidence_sha256"]:
            raise ValueError("Structural evidence differs from the prior run")
        decisions = interpret(
            result.recovery, pages, units, ocr=reader.candidate_words(result), native=native
        )
        if len(decisions) != old["candidates"] or len({d.candidate_id for d in decisions}) != len(
            decisions
        ):
            raise ValueError("Candidate identity or coverage changed")
        proposed[digest] = prediction(data, digest, decisions)
        records[case["issuer"]] = list(zip(result.recovery.candidates, decisions, strict=True))
    return proposed, records


def audit(records, labels, baseline):
    summaries = {}
    for issuer, pairs in records.items():
        remaining = Counter((s["page"], s["line"], s["tonnage"], s["treo"]) for s in labels[issuer])
        extra = Counter()
        decisions = []
        for c, d in pairs:
            decisions.append(d)
            key = (c.page, c.line, c.tonnage, c.treo)
            if remaining[key]:
                remaining[key] -= 1
            else:
                extra[(d.status + "/" + d.context.kind)] += 1
        if remaining.total() or extra.total() != baseline["documents"][issuer]["unmatched"]:
            raise ValueError("Unaccounted baseline proposal")
        encoded = json.dumps(
            [asdict(d) for d in decisions], sort_keys=True, default=str, allow_nan=False
        )
        summaries[issuer] = dict(
            status=Counter(d.status for d in decisions),
            row_types=Counter(d.context.row_type for d in decisions if d.status == "READING"),
            scenarios=Counter(d.context.scenario for d in decisions if d.status == "READING"),
            unmatched=extra.total(),
            extra_disposition=extra,
            decisions_sha256=sha256(encoded.encode()).hexdigest(),
        )
    return summaries


def validation(args, units):
    """Separate diagnostics on existing Australian layout/OCR outputs, without row-level gold."""
    grants = read_json(args.validation_rights)
    probes = read_json(FIXTURES / "layout" / "probes.json")
    result = {}
    for name, gold in references().items():
        digest = gold.sha256
        data = approved_pdf(
            args.validation_directory, name, Rights.model_validate(grants[name]), digest
        )
        pages = poppler(data)
        if len(pages) != gold.page_count:
            raise ValueError("Incomplete validation document")
        folder = args.validation_run / digest
        layouts = load_layout(folder, digest, len(pages))
        words = load_ocr(folder, digest)
        native = locate(pages, units).rows
        r = recover(digest, pages, native, {p.number: p for p in layouts}, words, {})
        rows = interpret(r, pages, units, ocr=words, native=native)
        # Count only OCR cells bound to a candidate and its units, not all page words.
        targets = [
            (int(n), point) for n, points in probes.get(name, {}).items() for point in points
        ]
        cells = [
            (w.page, token)
            for c, d in zip(r.candidates, rows, strict=True)
            if d.ore and d.treo
            for w in c.evidence
            if w.engine == "OCR"
            for token in (w.ore, w.grade)
        ]
        hits = sum(
            any(
                page == n
                and tok.raw == point["raw"]
                and tok.box
                and abs((tok.box.left + tok.box.right) / 2 - point["x"]) <= 10
                and abs((tok.box.top + tok.box.bottom) / 2 - point["y"]) <= 6
                for page, tok in cells
            )
            for n, point in targets
        )
        result[name] = dict(
            pages=len(pages),
            probe_count=len(targets),
            probe_hits=hits,
            status=Counter(d.status for d in rows),
            issues=Counter(reason for d in rows for reason in d.reasons),
            ocr_stacked_units=sum(
                sum(c.source == "OCR_UNIT" for c in d.context.evidence) == 2
                and d.ore is not None
                and d.treo is not None
                for d in rows
            ),
        )
    return result


def pilot(folder):
    """Check that the text-only run preserved the entire legacy corpus and its failures."""
    old = read_json(LAYOUT.with_name("table_metrics.json"))
    metrics = read_json(folder / "table_metrics.json")
    for key in ("coverage_sha256", "documents", "events", "issues", "published"):
        if old[key] != metrics[key]:
            raise ValueError("Pilot corpus changed")
    for name in (*old["files"], "layout_candidates.json", "semantic_rows.json"):
        digest = sha256((folder / name).read_bytes()).hexdigest()
        if metrics["files"][name] != digest or old["files"].get(name, digest) != digest:
            raise ValueError("Pilot evidence or baseline changed")
    rows = read_json(folder / "semantic_rows.json")
    source = read_json(folder / "resource_rows.json")
    summary = metrics["semantics"]
    if (
        summary["mode"] != "TEXT_ONLY"
        or rows.keys() != source.keys()
        or len(rows) != old["documents"]
    ):
        raise ValueError("Unexpected pilot run")
    counts = Counter()
    for doc, items in rows.items():
        by_line = {(r["page"], r["line"]): r for r in source[doc]["rows"]}
        for item in items:
            counts[item["status"]] += 1
            if item["publishable"]:
                raise ValueError("Unexpected publication")
            row = by_line.pop((item["page"], item["line"]), None)
            if (
                row
                and row["issues"]
                and (item["status"] == "READING" or not set(row["issues"]) <= set(item["reasons"]))
            ):
                raise ValueError("Dropped an existing numerical rejection")
        if by_line:
            raise ValueError("Lost native candidate")
    if counts != summary["status"] or counts.total() != summary["candidates"]:
        raise ValueError("Incorrect pilot counts")
    return dict(
        **summary,
        documents=len(rows),
        with_readings=sum(any(d["status"] == "READING" for d in ds) for ds in rows.values()),
        resource_rows_sha256=metrics["files"]["resource_rows.json"],
        semantics_sha256=metrics["files"]["semantic_rows.json"],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["live"], required=True)
    parser.add_argument("--local-rights-confirmed", action="store_true", required=True)
    for name in (
        "directory",
        "cache",
        "annotations",
        "output",
        "validation-directory",
        "validation-rights",
        "validation-run",
        "native-output",
    ):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    manifest = read_json(MANIFEST)
    validate_set(manifest)
    check_reader(manifest)
    baseline = read_json(LAYOUT)
    legacy = read_json(MANIFEST.with_name("table_transfer_metrics.json"))
    fingerprint = sha256(MANIFEST.read_bytes()).hexdigest()
    if any(x["manifest_sha256"] != fingerprint for x in (baseline, legacy)):
        raise ValueError("Changed reference corpus")
    units = UnitNormalizer(config().domain)
    predictions, records = classify(args, manifest, baseline, units)
    scores = evaluate(manifest, predictions)
    if sha256(args.annotations.read_bytes()).hexdigest() != manifest["annotations_sha256"]:
        raise ValueError("Unexpected annotations")
    documents = audit(records, read_json(args.annotations), baseline)
    kept = retained(manifest, legacy["predictions"], predictions)
    report = dict(
        use="RESEARCH_ONLY",
        published=0,
        manifest_sha256=fingerprint,
        layout_sha256=sha256(LAYOUT.read_bytes()).hexdigest(),
        retained=kept,
        documents=documents,
        validation=validation(args, units),
        pilot=pilot(args.native_output),
        scores=scores,
        predictions=predictions,
    )
    save(args.output, report)
    combined = scores["all"]
    print(
        json.dumps(dict(overall=combined["overall"], exact=combined["rows_exact"], retained=kept))
    )
    if (
        kept != legacy["scores"]["all"]["rows_exact"]
        or scores["CONTROL"]["predictions"]
        or combined["pages_hit"] != combined["pages_reference"]
        or any((combined["overall"][k] or 0) < 0.95 for k in ("precision", "recall", "f1"))
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
