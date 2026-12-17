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
from validation.units import UnitNormalizer

TRIAL = Path(__file__).with_name("reader_trial.json")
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


def validate(design, *, replay=True):
    if replay and design["reader"] != frozen_reader():
        raise ValueError("Replay with the frozen reader")
    cases = design["projects"]
    selection = dict(
        use=design["use"],
        scope=design["scope"],
        projects=[{k: p[k] for k in SELECTION} for p in cases],
    )
    if design["use"] != "INDEPENDENT_PAGE_TRIAL" or (
        sha256(json.dumps(selection).encode()).hexdigest() != design["preregistration"]
    ):
        raise ValueError("Changed selection or scoring scope")
    if len({c["cohort"] for c in cases}) != len(cases):
        raise ValueError("One report per trial cohort expected")
    history = panels(read_json(GENERALIZATION))["projects"] + read_json(SET)["projects"]
    check_split(groups(history), groups(cases))
    # Reuse the pilot and archive collision checks. Only the page list is needed here.
    projects = []
    for c in cases:
        positive = bool(c["signatures"])
        if positive != (c["target_page"] is not None):
            raise ValueError("Inconsistent target page")
        projects.append(dict(c, reference=[[c["target_page"]]] if positive else []))
    validate_set(dict(use="RESEARCH_ONLY", projects=projects))
    roster = load_roster()
    excluded = {identity(v) for p in roster.projects for v in (p.name, p.family, *p.aliases)}
    for c in cases:
        if (
            c["issuer"] in {p.issuer for p in roster.projects}
            or c["project_id"] in {str(p.project_id) for p in roster.projects}
            or any(identity(v) in excluded for v in (c["project"], c["family"], *c["aliases"]))
            or any(
                c["url"] == s.url or c["document_sha256"] == s.sha256
                for s in roster.sources.values()
            )
        ):
            raise ValueError("National roster overlap")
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


def stamp(value):
    return sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def compare(digest, signatures, proposals):
    """Score only preregistered lines in positives. All lines count in a control."""
    scored = Counter(
        stamp(row) for row in proposals if not signatures or stamp([digest, *row[:2]]) in signatures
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
    proposals = prediction(data, digest, decisions)
    # Join the opaque reference keys only after discovery and interpretation.
    target = case["target_page"]
    anchors = set()
    blocked = Counter()
    for decision, grade in zip(decisions, grades, strict=True):
        key = stamp([digest, decision.page, decision.line])
        if key in case["signatures"]:
            if decision.page != target:
                raise ValueError("Reference outside target page")
            anchors.add(key)
            if decision.status != "READING":
                blocked.update(grade.reasons)

    return dict(
        pages=len(pages),
        selected=len(result.pages),
        ocr=sum(t.word_hash is not None for t in result.pages.values()),
        failed=sum("LAYOUT_FAILED" in t.ocr_reasons for t in result.pages.values()),
        target_hit=target in result.pages if target is not None else None,
        anchored=len(anchors),
        unresolved_reasons=dict(blocked),
        **compare(digest, case["signatures"], proposals),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mode", choices=["live"], required=True)
    cli.add_argument("--local-rights-confirmed", action="store_true", required=True)
    cli.add_argument("--directory", type=Path, required=True)
    cli.add_argument("--assets", type=Path, required=True)
    cli.add_argument("--ocr", action="store_true")
    args = cli.parse_args()
    trial = read_json(TRIAL)
    validate(trial)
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
        counts[case["cohort"]] = evaluate(case, approved_pdf(args.directory, d, rights, d), reader)
    print(json.dumps(counts, sort_keys=True))
