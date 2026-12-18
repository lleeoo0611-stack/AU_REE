"""Check pinned metadata only. Private audit traces never become fixtures or model inputs."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from extraction.logical_evidence import fingerprint
from ingestion.intake import read_json
from schemas._base import Text
from validation.grouped import CohortEntry, check_split

BASELINE = Path(__file__).with_name("semantic_baseline.json")


class Case(CohortEntry):
    # Use the canonical estimate version across all republications, even across issuers.
    estimate_versions: list[Text]


def independent(history, trial):
    if not history:
        raise ValueError("Missing development inventory")
    old, new = (
        [Case.model_validate_json(json.dumps(row)) for row in rows] for rows in (history, trial)
    )
    check_split(old, new)
    seen = {v.strip().casefold() for c in old for v in c.estimate_versions}
    if any(v.strip().casefold() in seen for c in new for v in c.estimate_versions):
        raise ValueError("Estimate version overlap")


def check_artifacts(lock):
    for name, expected in lock["files"].items():
        if sha256(BASELINE.with_name(name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Changed benchmark artifact: {name}")


def _covered(lock, trace):
    content = dict(trace)
    checksum = content.pop("checksum", None)
    ids = sorted(content["projects"])
    links = {d: v["project_ids"] for d, v in sorted(content["documents"].items())}
    if (
        checksum != fingerprint(content)
        or content["schema"] != "project-audit/1"
        or content["eligible_for_publication"] is not False
        or content["snapshot"] != lock["snapshot"]
        or fingerprint(content["schema"], ids, links, content["cached"], content["ocr"])
        != lock["snapshot"]
        or len(ids) != lock["research"]["projects"]
        or len(links) != lock["research"]["documents"]
        or any(
            v["best_level"] not in ("A", "B", "C", "D", None) for v in content["projects"].values()
        )
    ):
        raise ValueError("Incompatible audit snapshot")
    return {pid for pid, item in content["projects"].items() if item["best_level"] in ("A", "B")}


def compare(lock, reference, candidate, negative_projects=None):
    old, new = _covered(lock, reference), _covered(lock, candidate)
    if reference["checksum"] != lock["checksum"] or len(old) != lock["research"]["covered"]:
        raise ValueError("Unexpected reference")
    if negative_projects is not None and not negative_projects <= reference["projects"].keys():
        raise ValueError("Unknown negative control")
    return dict(
        gained=len(new - old),
        retained=len(old & new),
        lost=len(old - new),
        false_accepts=len(new & negative_projects) if negative_projects else None,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-review", type=Path)
    parser.add_argument("--compare", type=Path, nargs=2, metavar=("REFERENCE", "CANDIDATE"))
    parser.add_argument(
        "--negatives", type=Path, help="JSON array of independently labelled negative project IDs"
    )
    parser.add_argument("--split", type=Path, help="JSON with history and trial inventories")
    args = parser.parse_args()
    lock = read_json(BASELINE)
    check_artifacts(lock)
    if (
        args.case_review
        and sha256(args.case_review.read_bytes()).hexdigest() != lock["case_review_sha256"]
    ):
        raise ValueError("Changed case review")
    if args.split:
        parts = read_json(args.split)
        independent(parts["history"], parts["trial"])
    result = {"historical_only": lock["research"], "split_checked": bool(args.split)}
    if args.negatives and not args.compare:
        parser.error("--negatives requires --compare")
    if args.compare:
        negatives = set(read_json(args.negatives)) if args.negatives else None
        result["comparison"] = compare(lock, *(read_json(p) for p in args.compare), negatives)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
