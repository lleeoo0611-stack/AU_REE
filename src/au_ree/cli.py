"""Single CLI for scoped ingestion, offline processing, machine verification and publication."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from uuid import UUID


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["semantic"]:
        from .semantic_audit import main as semantic

        return semantic(argv[1:])
    if argv[:1] == ["national"]:
        from .national import main as national

        return national(argv[1:])
    if argv[:2] == ["gis", "sarig"]:
        from ingestion.sarig import main as sarig

        return sarig(argv[2:])
    if argv[:1] == ["table-compare"]:
        from .table_compare import main as compare

        return compare(argv[1:])
    if argv[:1] == ["tables"]:
        from .tables import main as tables

        return tables(argv[1:])
    if argv[:1] == ["coverage"]:
        from .coverage import main as coverage

        return coverage(argv[1:])
    # Local document workers do not need the GIS or publication backends.
    from contracts.snapshot import Snapshot, validate
    from extraction import extract_resource
    from gis import pilot
    from gis.coverage import verified
    from ingestion import intake
    from ingestion.registry import Registry
    from storage.approval import approved_copy
    from storage.repository import Repository

    from .pipeline import parse, run_pipeline

    if argv[:1] == ["ingest"]:
        return intake.main(argv[1:])
    if argv[:1] == ["extract"]:
        return extract_resource.main(argv[1:])
    if argv[:2] == ["gis", "sync"]:
        return pilot.main(argv[2:])
    parser = argparse.ArgumentParser(
        prog="au-ree",
        description=__doc__,
        epilog="Additional commands: national, coverage, tables, table-compare, semantic, ingest, extract, gis sync, gis sarig (each accepts --help)",
    )
    commands = parser.add_subparsers(dest="cmd", required=True)
    for cmd in (
        "parse",
        "validate",
        "review",
        "batch",
        "publish",
        "pipeline",
        "migrate",
        "audit",
        "versions",
        "graph",
    ):
        p = commands.add_parser(cmd)
        p.add_argument("--root", type=Path, default=Path("data"))
        if cmd in {"validate", "publish", "review"}:
            p.add_argument("--candidate", type=Path, required=True)
        if cmd == "publish":
            p.add_argument("--run", type=Path)
        if cmd == "batch":
            for field in ("manifest", "directory", "run", "output"):
                p.add_argument("--" + field, type=Path, required=True)
            for field in ("assets", "fixtures", "gis-root", "schedules"):
                p.add_argument("--" + field, type=Path)
            p.add_argument("--mode", choices=("mock", "live"), default="mock")
            p.add_argument("--model")
            p.add_argument("--escalation-model")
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
    if a.cmd == "batch":
        from .batch import run_batch

        report = run_batch(
            repo,
            a.manifest,
            a.directory,
            a.run,
            a.output,
            mode=a.mode,
            assets=a.assets,
            fixtures=a.fixtures,
            gis_root=a.gis_root,
            schedules=a.schedules,
            escalation=a.escalation_model,
            model=a.model,
        )
        print(json.dumps(report, ensure_ascii=False))
        if any(item["status"] == "QUARANTINED" for item in report["results"]):
            raise SystemExit(1)
        return
    if a.cmd == "pipeline":
        s = run_pipeline(repo, a.recipe, a.directory, a.run, a.output, a.assets, a.fixtures)
        result = {"status": "VALIDATED", "candidate_hash": s.digest}
    elif a.cmd == "parse":
        result = parse(Registry(a.root), a.occurrence, a.run, a.assets)
    elif a.cmd == "migrate":
        result = {"migrated": repo.migrate()}
    elif a.cmd == "versions":
        from validation.selection import explain_selection

        current = repo.load()
        result = dict(
            snapshot_id=current.snapshot_id,
            as_of=current.as_of,
            versions=explain_selection(current.versions, current.as_of, current.historical_only),
        )
    elif a.cmd == "audit":
        audit = repo.audit(frozenset(a.known_failure))
        result = {**asdict(audit), "coverage": audit.coverage}
    elif a.cmd == "graph":
        result = {"counts": repo.rebuild().counts}
    elif a.cmd == "publish":
        result = {
            "counts": repo.publish_verified(
                a.candidate.read_bytes(), a.run or a.root / "layout"
            ).counts
        }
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
                history=[d for d in repo.prior_decisions() if d.estimate_set_id in keys],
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
