"""Single CLI for scoped ingestion, offline processing, human decisions and publication."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

from contracts.snapshot import Snapshot, validate
from extraction import extract_resource
from gis import pilot
from gis.coverage import verified
from ingestion import intake
from ingestion.registry import Registry
from storage.approval import approved_copy, decisions
from storage.repository import Repository

from .pipeline import parse, run_pipeline


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["ingest"]:
        return intake.main(argv[1:])
    if argv[:1] == ["extract"]:
        return extract_resource.main(argv[1:])
    if argv[:2] == ["gis", "sync"]:
        return pilot.main(argv[2:])
    parser = argparse.ArgumentParser(
        prog="au-ree",
        description=__doc__,
        epilog="Additional commands: ingest, extract, gis sync (each accepts --help)",
    )
    commands = parser.add_subparsers(dest="cmd", required=True)
    for cmd in (
        "parse",
        "validate",
        "review",
        "approve",
        "reject",
        "publish",
        "pipeline",
        "migrate",
        "audit",
        "graph",
    ):
        p = commands.add_parser(cmd)
        p.add_argument("--root", type=Path, default=Path("data"))
        if cmd in {"validate", "publish", "approve", "reject", "review"}:
            p.add_argument("--candidate", type=Path, required=True)
        if cmd in {"approve", "reject"}:
            for field in ("reviewer", "reason", "expected-hash"):
                p.add_argument("--" + field, required=True)
            p.add_argument("--estimate-id", type=UUID, action="append")
        if cmd == "audit":
            p.add_argument("--known-failure", type=UUID, action="append", default=[])
        if cmd == "graph":
            p.add_argument("operation", choices=["rebuild"])
        if cmd in {"pipeline", "parse"}:
            p.add_argument("--run", type=Path, required=True)
            p.add_argument("--assets", type=Path)
        if cmd == "parse":
            p.add_argument("--occurrence", type=UUID, required=True)
        if cmd == "pipeline":
            p.add_argument("operation", choices=["run"])
            p.add_argument("--offline", action="store_true", required=True)
            p.add_argument("--fixtures", type=Path)
            for field in ("recipe", "directory", "output"):
                p.add_argument("--" + field, type=Path, required=True)
    a = parser.parse_args(argv)
    repo = Repository(a.root)
    result: object
    if a.cmd == "pipeline":
        s = run_pipeline(repo, a.recipe, a.directory, a.run, a.output, a.assets, a.fixtures)
        result = {"status": "VALIDATED", "candidate_hash": s.digest}
    elif a.cmd == "parse":
        result = parse(Registry(a.root), a.occurrence, a.run, a.assets)
    elif a.cmd == "migrate":
        result = {"migrated": repo.migrate()}
    elif a.cmd == "audit":
        audit = repo.audit(frozenset(a.known_failure))
        result = {**asdict(audit), "coverage": audit.coverage}
    elif a.cmd == "graph":
        result = {"counts": repo.rebuild().counts}
    elif a.cmd == "publish":
        result = {"counts": repo.publish_reviewed(a.candidate.read_bytes()).counts}
    else:
        s = Snapshot.model_validate_json(a.candidate.read_bytes())
        if a.cmd == "validate":
            validate(approved_copy(s), a.root)
            verified(s)
            result = {"valid": True, "candidate_hash": s.digest}
        elif a.cmd == "review":
            keys = {v.estimate.estimate_set_id for v in s.versions}
            result = dict(
                candidate_hash=s.digest,
                versions=s.versions,
                evidence=s.evidence,
                historical_only=s.historical_only,
                history=[d for d in decisions(a.root) if d.estimate_set_id in keys],
            )
        else:
            result = repo.decide(
                s,
                expected_hash=a.expected_hash,
                reviewer=a.reviewer,
                reason=a.reason,
                decision="APPROVED" if a.cmd == "approve" else "REJECTED",
                estimate_ids=set(a.estimate_id) if a.estimate_id else None,
            )
    print(
        json.dumps(
            result,
            default=lambda obj: (
                obj.model_dump(mode="json") if hasattr(obj, "model_dump") else str(obj)
            ),
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(str(exc))
