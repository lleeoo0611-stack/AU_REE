"""Replay cross-state title evidence or acquire a candidate snapshot for comparison."""

import argparse
import json
import subprocess
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import httpx
from pydantic import TypeAdapter

from gis.national import Plan, compare, load_plan, validate_claims
from ingestion.intake import read_json
from ingestion.local_importer import read_pdf
from ingestion.national_documents import Grant
from ingestion.national_roster import NationalRoster, load_roster
from ingestion.regional_layers import capture
from ingestion.registry import Registry


def _page(data: bytes, page: int, mode: str) -> str:
    result = subprocess.run(
        ["pdftotext", "-f", str(page), "-l", str(page), mode, "-", "-"],
        input=data,
        capture_output=True,
        timeout=60,
        check=True,
    )
    return result.stdout.decode()


def evidence_pages(
    plan: Plan, roster: NationalRoster, registry: Registry, observations: Path | None
) -> dict[UUID, tuple[str, str]]:
    registered = {
        (pid, r.document.sha256): r.publication.rights
        for r, _, ids in registry.current_research()
        for pid in ids
        if r.publication.published_at.date() <= plan.as_of
    }
    grants = (
        TypeAdapter(dict[str, Grant]).validate_python(read_json(observations))
        if observations
        else {}
    )
    result = {}
    for c in plan.claims:
        digest = c.source_sha256
        rights = registered.get((c.project_id, digest))
        folder = registry.raw
        if rights is None and observations and digest in grants:
            # A cited but undated local copy can support historical research only.
            grant = grants[digest]
            if not any(
                (roster.sources[e.source].sha256, roster.sources[e.source].url)
                == (digest, grant.url)
                for e in roster.index[c.project_id].evidence
            ):
                raise ValueError("Unbound local observation")
            rights = grant.rights
            folder = observations.parent
        if rights is None:
            continue
        data = read_pdf(folder, digest + ".pdf", rights)
        if sha256(data).hexdigest() != digest:
            raise ValueError("Changed title evidence")
        result[c.project_id] = (_page(data, c.page, "-layout"), _page(data, c.holder_page, "-raw"))
    return result


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="au-ree national spatial", description=__doc__)
    parser.add_argument("--mode", choices=["offline", "live"], default="offline")
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--layers", type=Path)
    parser.add_argument(
        "--audit",
        action="store_true",
        help="Also screen eligible local reports by project and page",
    )
    parser.add_argument(
        "--audit-layout-cache",
        type=Path,
        help="Read existing Docling/OCR evidence during offline --audit only",
    )
    parser.add_argument("--observations", type=Path)
    args = parser.parse_args(argv)
    if args.audit_layout_cache and (
        not args.audit or args.mode != "offline" or not args.audit_layout_cache.is_dir()
    ):
        parser.error("An existing --audit-layout-cache requires offline --audit")
    plan = load_plan()
    roster = load_roster()
    validate_claims(plan, roster)
    args.output.mkdir(parents=True, exist_ok=True)
    if args.mode == "live" and args.audit:
        parser.error("The evidence audit is offline only")
    if args.mode == "live":
        day = datetime.now(UTC).date()
        with httpx.Client(timeout=100, follow_redirects=False) as client:
            assets = {
                k: capture(client, args.cache, asset, day) for k, asset in plan.assets.items()
            }
        path = args.output / "candidate_sources.json"
        with path.open("x") as f:
            f.write(
                plan.model_copy(update=dict(assets=assets, as_of=day)).model_dump_json(indent=2)
                + "\n"
            )
        print(json.dumps({"candidate_layers": len(assets), "published": False}))
        return
    if not args.root or not args.layers or not (args.root / "intake.sqlite").is_file():
        parser.error("Replay requires --layers and an existing --root research ledger")
    registry = Registry(args.root)
    evidence = evidence_pages(plan, roster, registry, args.observations)
    report = compare(plan, roster, args.cache, args.layers, evidence)
    if args.audit:
        from .research_audit import audit

        audit(registry, roster, report, args.output, layout_cache=args.audit_layout_cache)
    (args.output / "regional_observations.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    )
    print(
        json.dumps(
            {
                "projects": len(report["projects"]),
                "with_origin": sum(bool(r["nearest"]) for r in report["projects"]),
            }
        )
    )
