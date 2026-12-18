"""Offline replay of an opened, scoped document trial. No model files or PDFs are written."""

import argparse
import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path

from contracts.snapshot import config
from evaluation.vertify_disclosures import GENERALIZATION, SET, frozen_reader, groups, panels
from evaluation.vertify_table_semantics import prediction
from evaluation.vertify_table_transfer import validate_set
from extraction.disclosures import evaluate_rows
from extraction.docling_parser import DoclingParser, PaddleReader
from extraction.document_layout import PriorityReader, transient_page
from extraction.pipeline import approved_pdf
from extraction.resource_tables import locate
from ingestion.documents import poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from ingestion.national_roster import identity, load_roster
from validation.grouped import check_split
from validation.transfer import signature
from validation.units import UnitNormalizer

TRIAL = Path(__file__).with_name("reader_trial.json")
AU_TRIAL = TRIAL.with_name("australian_reader_trial.json")
SELECTION = (
    "issuer",
    "project",
    "jurisdiction",
    "cohort",
    "url",
    "family",
    "aliases",
    "project_id",
    "document_sha256",
)


def _check_roster(case, roster, *, australian):
    names = {identity(v) for v in (case["project"], case["family"], *case["aliases"])}
    for p in roster.projects:
        same_id = case["project_id"] == str(p.project_id)
        if (
            australian
            and p.project_id in roster.reserved
            and same_id
            and (p.issuer is None or case["issuer"] == p.issuer)
            and case["jurisdiction"] == f"AU-{p.state}"
            and (case["project"], case["family"], case["aliases"]) == (p.name, p.family, p.aliases)
        ):
            # An exact prospective identity can be opened for evaluation only.
            # Always check all other projects and the source archive as well.
            continue
        if (
            same_id
            or case["issuer"] == p.issuer
            or names.intersection(identity(v) for v in (p.name, p.family, *p.aliases))
        ):
            raise ValueError("National roster overlap")
    if any(
        case["url"] == src.url or case["document_sha256"] == src.sha256
        for src in roster.sources.values()
    ):
        raise ValueError("National source overlap")


def reference_digest(design):
    """Bind the selected reader and both sets of references, including logical image rows."""
    payload = {k: v for k, v in design.items() if k != "reference_sha256"}
    return sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest()


def validate(design, *, replay=True):
    if replay and design["reader"] != frozen_reader():
        raise ValueError("Replay with the frozen reader")
    cases = design["projects"]
    selection = dict(
        use=design["use"],
        scope=design["scope"],
        projects=[{k: p[k] for k in SELECTION} for p in cases],
    )
    australian = design["use"] == "AUSTRALIAN_TRANSFER"
    if design["use"] not in {"AUSTRALIAN_TRANSFER", "INDEPENDENT_PAGE_TRIAL"} or (
        sha256(json.dumps(selection).encode()).hexdigest() != design["preregistration"]
    ):
        raise ValueError("Changed selection or scoring scope")
    if ("reference_sha256" in design or any("image_signatures" in p for p in cases)) and (
        design.get("reference_sha256") != reference_digest(design)
    ):
        raise ValueError("Changed or missing reference lock")
    previous = []
    if australian:
        if (
            {p["cohort"] for p in cases} != {"JORC", "CONTROL"}
            or not all(p["jurisdiction"].startswith("AU-") for p in cases)
            or len({identity(p["family"]) for p in cases}) != len(cases)
        ):
            raise ValueError("Invalid Australian trial groups")
        previous = read_json(TRIAL)["projects"]
    elif len({c["cohort"] for c in cases}) != len(cases):
        raise ValueError("One report per trial cohort expected")
    history = panels(read_json(GENERALIZATION))["projects"] + read_json(SET)["projects"]
    check_split(groups(history + previous), groups(cases))
    roster = load_roster()
    for c in cases:
        _check_roster(c, roster, australian=australian)
        images = c["image_only_rows"] if australian else 0
        if (
            type(images) is not int
            or images < 0
            or (images and c["signatures"])
            or bool(c["signatures"] or images) != (c["target_page"] is not None)
        ):
            raise ValueError("Invalid reference coverage")
        visual = c.get("image_signatures", {})
        if not isinstance(visual, dict) or (
            "image_signatures" in c
            and (
                len(visual) != images
                or any(
                    not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v)
                    for v in (*visual, *visual.values())
                )
            )
        ):
            raise ValueError("Invalid image references")
        sig = c["signatures"]
        if (
            (c["target_page"] is None) != (c["cohort"] == "CONTROL")
            or any(
                not re.fullmatch("[0-9a-f]{64}", v)
                for v in (c["layout_sha256"], *sig, *sig.values())
            )
            or len(set(sig.values())) != len(sig)
        ):
            raise ValueError("Invalid reference signatures")

    # The older trial includes all three cohorts required by the archive validator.
    # Archival cases are only used for collision checks, never for scoring.
    projects = [
        dict(c, reference=[[c["target_page"]]] if c["target_page"] is not None else [])
        for c in previous + cases
    ]
    validate_set(dict(use="RESEARCH_ONLY", projects=projects))


def new_design(path):
    """Allow new, locked Australian trials without repurposing either opened panel."""
    trial = read_json(path)
    if trial.get("use") != "AUSTRALIAN_TRANSFER" or trial.get(
        "reference_sha256"
    ) != reference_digest(trial):
        raise ValueError("A new Australian trial needs a reference lock")
    validate(trial)
    check_split(groups(read_json(AU_TRIAL)["projects"]), groups(trial["projects"]))
    if len({p["issuer"] for p in trial["projects"]}) != len(trial["projects"]):
        raise ValueError("An issuer cannot overwrite a prior trial result")
    return trial


def load_design(panel):
    """The original run keeps its own reader lock even after it becomes regression data."""
    if panel == "original":
        trial = read_json(TRIAL)
        validate(trial)
        return trial
    if panel not in {"australian", "regression"}:
        raise ValueError("Unknown trial panel")
    current = read_json(AU_TRIAL)
    validate(current)
    if panel == "australian":
        return current
    previous = read_json(TRIAL)
    validate(previous, replay=False)
    return previous


def stamp(value):
    return sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def image_proposals(digest, decisions):
    """Logical slots and value signatures, scored separately from printed line numbers."""

    def value(m):
        return signature(m.raw_value, m.raw_unit, str(m.normalized_value), m.normalized_unit)

    for d in decisions:
        if d.status != "READING" or d.line is not None:
            continue
        a = d.anchor
        if (
            not a
            or not (a.kind == "IMAGE_TABLE" or (a.kind == "TABLE_CELL" and a.corroborated))
            or a.sha256 != digest
            or a.page != d.page
            or d.publishable
        ):
            raise ValueError("Unbound image proposal")
        slot = stamp([digest, a.page, a.kind, a.ref, a.row, a.columns])
        yield (
            slot,
            stamp(
                [slot, "TREO", d.context.category, d.context.row_type, value(d.ore), value(d.treo)]
            ),
        )


def image_scores(digest, decisions, reference, target):
    """A count alone provides no truth signatures. Do not score it as a success."""
    observed = Counter(image_proposals(digest, [d for d in decisions if d.page == target]))
    truth = Counter(reference.items())
    hit = (truth & observed).total()
    return dict(
        expected=truth.total(),
        exact=hit,
        extra=observed.total() - hit if truth else 0,
        missed=truth.total() - hit,
    )


def compare(digest, signatures, proposals, *, basis_aware=False, image_only=False):
    """Score only preregistered lines in positives. All lines count in a control."""
    # The current prediction contract exports only TREO. Never infer the
    # proposal's analyte from a reference, even if both numbers coincide.
    scored = Counter(
        stamp(["TREO", *row]) if basis_aware else stamp(row)
        for row in proposals
        if not image_only and (not signatures or stamp([digest, *row[:2]]) in signatures)
    )
    expected = Counter(signatures.values())
    hits = (expected & scored).total()
    return dict(
        expected=expected.total(),
        exact=hits,
        extra=scored.total() - hits,
        missed=expected.total() - hits,
        unscored=len(proposals) - scored.total(),
    )


def summarize_trial(results):
    """Keep count-only tables separate from exact rows and whole control documents."""
    controls = [r for r in results if r["target_hit"] is None]
    counts = Counter()
    for r in results:
        for key in ("expected", "exact", "extra", "missed", "unscored", "image_only_rows"):
            counts[key] += r[key]
    tp = counts["exact"]
    proposed = tp + counts["extra"]
    return dict(
        **counts,
        image_scores={
            key: sum(r.get("image_scores", {}).get(key, 0) for r in results)
            for key in ("expected", "exact", "extra", "missed")
        },
        target_pages=len(results) - len(controls),
        target_hits=sum(r["target_hit"] is True for r in results),
        precision=tp / proposed if proposed else None,
        recall=tp / counts["expected"] if counts["expected"] else None,
        controls=len(controls),
        control_alert_rate=sum(r["extra"] > 0 for r in controls) / len(controls)
        if controls
        else None,
    )


def evaluate(case, data, reader):
    digest = sha256(data).hexdigest()
    if digest != case["document_sha256"]:
        raise ValueError("Changed PDF")
    pages = poppler(data)
    if (
        len(pages) != case["pages"]
        or sha256("\f".join(pages).encode()).hexdigest() != case["layout_sha256"]
    ):
        raise ValueError("Changed text layout")
    units = UnitNormalizer(config().domain)
    native = locate(pages, units).rows
    result = reader.analyze(data, digest, pages, native)
    decisions, grades = evaluate_rows(
        result.recovery, pages, units, native, reader.candidate_words(result)
    )
    proposals = prediction(data, digest, [d for d in decisions if d.line is not None])
    # Join the opaque reference keys only after discovery and interpretation.
    target = case["target_page"]
    images = case.get("image_only_rows", 0)
    visual = list(image_proposals(digest, decisions))
    if target is None:
        # Every reading on a control is an alert, including image-only hits.
        proposals.extend([[None, slot, bound] for slot, bound in visual])
    anchors = set()
    blocked = Counter()
    for decision, grade in zip(decisions, grades, strict=True):
        key = stamp([digest, decision.page, decision.line])
        if images and decision.page == target and decision.status != "READING":
            blocked.update(grade.reasons)
        if key in case["signatures"]:
            if decision.page != target:
                raise ValueError("Reference outside target page")
            anchors.add(key)
            if decision.status != "READING":
                blocked.update(grade.reasons)

    target_issues = Counter(
        issue.code for issue in result.recovery.issues if target and issue.page == target
    )
    if target is not None and target not in result.pages:
        target_issues.update(["TARGET_NOT_SELECTED"])
    return dict(
        pages=len(pages),
        selected=len(result.pages),
        ocr=sum(t.word_hash is not None for t in result.pages.values()),
        failed=sum("LAYOUT_FAILED" in t.ocr_reasons for t in result.pages.values()),
        target_hit=target in result.pages if target is not None else None,
        anchored=len(anchors),
        unresolved_reasons=dict(blocked),
        target_issues=dict(target_issues),
        image_only_rows=images,
        image_readings=len(visual),
        image_scores=image_scores(digest, decisions, case.get("image_signatures", {}), target),
        target_readings=sum(row[0] == target for row in proposals),
        **compare(
            digest,
            case["signatures"],
            proposals,
            basis_aware="image_only_rows" in case,
            image_only=bool(images),
        ),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mode", choices=["live"], required=True)
    cli.add_argument("--local-rights-confirmed", action="store_true", required=True)
    cli.add_argument("--directory", type=Path, required=True)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--ocr", action="store_true")
    group = cli.add_mutually_exclusive_group()
    group.add_argument(
        "--australian",
        dest="panel",
        action="store_const",
        const="australian",
        help="Replay the Australian assay trial",
    )
    group.add_argument(
        "--opened-regression",
        dest="panel",
        action="store_const",
        const="regression",
        help="Recheck the earlier opened trial with the Australian reader",
    )
    group.add_argument("--design", type=Path, help="New locked independent Australian trial")
    cli.set_defaults(panel="original")
    args = cli.parse_args()
    if args.design:
        trial = new_design(args.design)
        args.panel = "independent"
    else:
        trial = load_design(args.panel)
    rights = Rights(
        license_status="RESTRICTED",
        acquire=args.local_rights_confirmed,
        retain=args.local_rights_confirmed,
        basis="Local evaluation only",
    )
    parser = DoclingParser(args.assets, threads=1)
    paddle = PaddleReader(args.assets) if args.ocr else None
    reader = PriorityReader(
        lambda data, n: transient_page(parser, data, n),
        (lambda data, n: tuple(paddle.read(data, n))) if paddle else None,
    )
    counts = {}
    for case in trial["projects"]:
        d = case["document_sha256"]
        key = case["issuer"] if args.panel != "original" else case["cohort"]
        counts[key] = evaluate(case, approved_pdf(args.directory, d, rights, d), reader)
    if args.panel != "original":
        counts = dict(
            panel=args.panel,
            reader=frozen_reader(),
            reports=counts,
            summary=summarize_trial(list(counts.values())),
        )
    print(json.dumps(counts, sort_keys=True))
