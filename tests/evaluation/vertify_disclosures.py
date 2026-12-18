"""Bound, local evidence trials. Release only counts and document-level hashes."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from contracts.snapshot import config
from evaluation.vertify_australian_transfer import DEPENDENCIES, GENERALIZATION, ROOT, panels
from evaluation.vertify_table_semantics import prediction
from evaluation.vertify_table_transfer import identity, validate_set
from extraction.disclosures import evaluate_rows
from extraction.document_layout import LayoutReader
from extraction.pipeline import approved_pdf, save
from extraction.resource_tables import locate
from extraction.table_regions import recover
from ingestion.documents import poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from validation.grouped import CohortEntry, check_split, folds, reader_delta, six_layers
from validation.transfer import Reading, assess
from validation.units import UnitNormalizer

SET = GENERALIZATION.with_name("grouped_set.json")


def frozen_reader():
    paths = DEPENDENCIES | {
        "src/domain/basis.py",
        "src/domain/headers.py",
        "src/extraction/visual_screen.py",
        "src/extraction/logical_evidence.py",
        "tests/evaluation/vertify_reader_trial.py",
        "src/au_ree/row_audit.py",
        "src/au_ree/document_audit.py",
        "src/au_ree/audit_diagnostics.py",
        "src/extraction/native_resources.py",
        "src/resolution/row_projects.py",
        "src/extraction/disclosures.py",
        "src/extraction/llm_mapper.py",
        "src/extraction/source_rows.py",
        "src/validation/transfer.py",
        "src/validation/field_scores.py",
        "src/validation/grouped.py",
        "tests/evaluation/vertify_table_transfer.py",
        "tests/evaluation/vertify_australian_transfer.py",
        "tests/evaluation/vertify_table_semantics.py",
        "tests/evaluation/vertify_disclosures.py",
        "uv.lock",
    }
    return sha256(
        json.dumps(
            {k: sha256((ROOT / k).read_bytes()).hexdigest() for k in sorted(paths)}, sort_keys=True
        ).encode()
    ).hexdigest()


def groups(items, templates=None):
    return [
        CohortEntry(
            **identity(p).model_dump(),
            family=p.get("family", p["project"]),
            template_sha256=templates[p["document_sha256"]] if templates is not None else None,
        )
        for p in items
    ]


def validate_trial(dataset, *, development=False):
    past = panels(read_json(GENERALIZATION))
    if dataset["use"] != "UNSEEN_RESEARCH" or (
        not development and dataset["reader"] != frozen_reader()
    ):
        raise ValueError("Unfrozen trial")
    new = dataset["projects"]
    templates = dataset.get("template_index")
    if templates is not None and (
        not isinstance(templates, dict)
        or not all(templates.values())
        or set(templates) != {r["document_sha256"] for r in past["projects"] + new}
    ):
        raise ValueError("Incomplete template inventory")
    trial = groups(new, templates)
    check_split(groups(past["projects"], templates), trial)
    for p in new:
        if p["cohort"] not in {"JORC", "CONTROL"} or not p["family"]:
            raise ValueError("Unknown disclosure scope")
        validate_set(dict(past, projects=past["projects"] + [p]))
        if {a[0] for a in p["reference"]} != {a[0] for a in p["table_anchors"]}:
            raise ValueError("Missing table reference")
    return folds(trial, 3)


def _labels(rows, pages, tables, structure):
    return dict(
        page=sorted(set(map(str, pages))),
        table=[f"{p}/{line}" for p, line in tables],
        structure=[f"{p}/{line}" for p, line in structure],
        cell=[
            f"{p}/{line}/{category}/{k}/{value}"
            for p, line, category, *fields in rows
            for k, value in enumerate(fields)
        ],
        semantic=[f"{p}/{line}/{category}" for p, line, category, *_ in rows],
    )


def measure(case, result, rows, grades):
    digest = case["document_sha256"]
    expected = case["reference"]
    result_score = assess(
        [identity(case)],
        [Reading(digest, *r) for r in expected],
        [Reading(digest, *r) for r in rows],
    )
    line_hits = []
    first = {}
    for c in result.recovery.candidates:
        for v in c.evidence:
            if v.engine == "DOCLING":
                key = (c.page, v.ref)
                first[key] = min(first.get(key, float("inf")), c.line or float("inf"))
                line_hits.append((c.page, c.line))
    refs = _labels(
        expected, [r[0] for r in expected], case.get("table_anchors", []), [r[:2] for r in expected]
    )
    labels = _labels(rows, result.pages, [(p, n) for (p, _), n in first.items()], line_hits)
    if "table_anchors" not in case:
        for entry in (refs, labels):
            entry.pop("table")
    metrics = six_layers(refs, labels)
    if metrics["cell"] != result_score["overall"]:
        raise ValueError("Inconsistent field count")
    return dict(
        pages=case["pages"],
        layout=len(result.pages),
        ocr=sum(bool(v.ocr_reasons) for v in result.pages.values()),
        candidates=len(result.recovery.candidates),
        exact=result_score["rows_exact"],
        rows=len(rows),
        reference=len(expected),
        layers=metrics,
        levels=dict(Counter(g.level for g in grades)),
        grid=dict(Counter(g.grid_status for g in grades)),
        contained=dict(Counter(g.mass_status for g in grades)),
        reported_rows=sum(bool(g.reports) for g in grades),
    )


def pool(items):
    scores = {}
    for layer in next(iter(items))["layers"]:
        values = [d["layers"][layer] for d in items]
        if any(v is None for v in values):
            scores[layer] = None
            continue
        tp, fp, fn = [sum(v[k] for v in values) for k in ("tp", "fp", "fn")]
        scores[layer] = dict(
            tp=tp,
            fp=fp,
            fn=fn,
            precision=tp / (tp + fp) if tp + fp else None,
            recall=tp / (tp + fn) if tp + fn else None,
            f1=2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
        )
    return dict(
        layers=scores,
        **{
            k: sum(d[k] for d in items)
            for k in (
                "pages",
                "layout",
                "ocr",
                "candidates",
                "exact",
                "rows",
                "reference",
                "reported_rows",
            )
        },
        **{
            k: dict(sum((Counter(d[k]) for d in items), Counter()))
            for k in ("levels", "grid", "contained")
        },
    )


def reader_counts(reference, proposed, levels):
    """Whole-row matches and the subset with A/B evidence are distinct measurements."""
    truth = Counter(reference)
    strong = Counter(r for r, level in zip(proposed, levels, strict=True) if level in {"A", "B"})
    exact = (truth & Counter(proposed)).total()
    return dict(
        reference=len(reference),
        proposed=len(proposed),
        exact=exact,
        exact_ab=(truth & strong).total(),
        positive=int(bool(reference)),
        complete=int(bool(reference) and len(reference) == exact == len(proposed)),
        alarm=int(not reference and bool(proposed)),
    )


def reader_totals(documents):
    """Pool disjoint documents without averaging percentages or treating controls as hits."""
    totals = defaultdict(Counter)
    for doc in documents.values():
        for name, counts in doc["reader_counts"].items():
            totals[name].update(counts)
    return {name: dict(counts) for name, counts in totals.items()}


def execute(args):
    source = GENERALIZATION if args.regression else SET
    dataset = read_json(source)
    if args.regression:
        cases = panels(dataset)["projects"]
        allocation = folds(groups(cases), 3)
    else:
        allocation = validate_trial(dataset, development=args.recheck)
        cases = dataset["projects"]
    reader = LayoutReader(args.cache, args.assets)
    units = UnitNormalizer(config().domain)
    rights = Rights(
        license_status="RESTRICTED",
        acquire=args.local_rights_confirmed,
        retain=args.local_rights_confirmed,
        basis="Local validation only",
    )
    documents = {}
    for case in cases:
        digest = case["document_sha256"]
        data = approved_pdf(args.directory, digest, rights, digest)
        pages = poppler(data)
        if (
            len(pages) != case["pages"]
            or sha256("\f".join(pages).encode()).hexdigest() != case["layout_sha256"]
        ):
            raise ValueError("Source pages changed")
        native = locate(pages, units).rows
        result = reader.analyze(data, digest, pages, native, stage=args.stage)
        if args.stage != "all":
            continue
        words = reader.candidate_words(result)
        # Ablate only inputs. Keep identical ground truth and count abstentions.
        layouts = {k: v for k in result.pages if (v := reader.cache.page(digest, k).page)}
        options = {
            "text": recover(digest, pages, native, {}, {}, {}),
            "layout": recover(digest, pages, native, layouts, {}, {}),
            "hybrid": result.recovery,
        }
        engines = {}
        variants = {}
        counts = {}
        reference = [Reading(digest, *r) for r in case["reference"]]
        target_pages = {r.page for r in reference}
        for name, inventory in options.items():
            decisions, checks = evaluate_rows(
                inventory, pages, units, native, words if name == "hybrid" else {}
            )
            grades = [g for g, d in zip(checks, decisions, strict=True) if d.status == "READING"]
            pred = prediction(data, digest, decisions)
            if name == "hybrid":
                doc = measure(case, result, pred, grades)
                if args.diagnostics:
                    args.diagnostics.mkdir(parents=True, exist_ok=True)
                    save(
                        args.diagnostics / (digest + ".json"),
                        json.loads(json.dumps([asdict(d) for d in checks], default=str)),
                    )
            variants[name] = [Reading(digest, *r) for r in pred]
            engines[name] = assess([identity(case)], reference, variants[name])["overall"]
            counts[name] = reader_counts(reference, variants[name], [g.level for g in grades])
        changes = {
            "layout": reader_delta(reference, variants["text"], variants["layout"]),
            "ocr": reader_delta(reference, variants["layout"], variants["hybrid"]),
        }
        documents[digest] = dict(
            doc,
            fold=allocation[digest],
            issuer=case["issuer"],
            cohort=case["cohort"],
            engines=engines,
            reader_counts=counts,
            ocr_reference_pages=sum(
                bool(trace.ocr_reasons) and page in target_pages
                for page, trace in result.pages.items()
            ),
            row_changes=changes,
        )
    if args.stage == "all":
        report = summarize(documents)
        report.update(
            reader=frozen_reader(),
            template_isolated=not args.regression and dataset.get("template_index") is not None,
            published=0,
            use="DEVELOPMENT" if args.regression or args.recheck else "UNSEEN_RESEARCH",
            manifest_sha256=sha256(source.read_bytes()).hexdigest(),
        )
        save(args.output, report)
        print(json.dumps(report["pooled"]))


def summarize(documents):
    by_fold = defaultdict(list)
    for d in documents.values():
        by_fold[str(d["fold"])].append(d)
    changes = {}
    if any("reader_counts" in d for d in documents.values()):
        changes["reader_counts"] = reader_totals(documents)
        changes["ocr_reference_pages"] = sum(d["ocr_reference_pages"] for d in documents.values())
    if any("row_changes" in d for d in documents.values()):
        changes["row_changes"] = {
            engine: {
                metric: sum(d["row_changes"][engine][metric] for d in documents.values())
                for metric in ("gained", "lost", "extra_added", "extra_removed")
            }
            for engine in ("layout", "ocr")
        }
    return dict(
        **changes,
        documents=documents,
        pooled=pool(list(documents.values())),
        groups={key: pool(items) for key, items in sorted(by_fold.items())},
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode", choices=["live"], required=True)
    p.add_argument("--local-rights-confirmed", action="store_true", required=True)
    scope = p.add_mutually_exclusive_group()
    scope.add_argument(
        "--regression", action="store_true", help="Replay the original 13 development documents"
    )
    scope.add_argument(
        "--recheck", action="store_true", help="Replay opened groups as development data only"
    )
    p.add_argument("--stage", choices=["layout", "ocr", "all"], default="all")
    for name in ("directory", "cache", "output", "assets", "diagnostics"):
        p.add_argument("--" + name, type=Path, required=name in ("directory", "cache"))
    a = p.parse_args()
    if a.stage == "all" and (not a.output or a.output.exists()):
        p.error("Supply a new output path")
    execute(a)
