"""Research-only project coverage, citation queue and multi-document intake."""

import argparse
import csv
import json
from collections import Counter
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from pydantic import TypeAdapter

from ingestion.coverage_planner import (
    EVIDENCE,
    FIELDS,
    GIS,
    METRICS,
    ROSTER,
    baseline,
    plan,
    scanner,
)
from ingestion.documents import Event, Listing, acquire, native, poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from ingestion.reference_resolver import Citation
from ingestion.registry import Registry


def read_catalog(path: Path) -> list[Listing]:
    """Accept normalized listings or raw MarkitDigital LISTED / DOWNLOADED rows."""
    rows = TypeAdapter(list[dict[str, Any]]).validate_python(read_json(path))
    if not rows:
        raise ValueError("Empty announcement catalog")
    result = []
    for row in rows:
        if "status" in row and (
            (row["status"] == "DOWNLOADED" and not row.get("sha256"))
            or row.pop("status") not in {"LISTED", "DOWNLOADED"}
            or "provider" in row
        ):
            raise ValueError("Resolve collection failures before importing listing")
        result.append(Listing.model_validate_json(json.dumps(row)))
    return result


def summarize(events: list[Event], links: list[Citation]) -> dict[str, Any]:
    scanned = {e.sha256: e.pages for e in events if e.status in {"REGISTERED", "OBSERVED_ONLY"}}
    by_id = {e.uid: e for e in events}
    return dict(
        event_status=dict(Counter(e.status for e in events)),
        registered_pdfs=len({e.sha256 for e in events if e.occurrence_id}),
        unique_pdfs=len({e.sha256 for e in events if e.sha256}),
        searchable_pdfs=len(scanned),
        project_pdfs=len({e.sha256 for e in events if e.mentions}),
        pages=sum(scanned.values()),
        citations=dict(Counter(r.status for r in links)),
        unresolved_issuer_days=len(
            {(r.source.split("/")[1], r.cited_on) for r in links if not r.candidates}
        ),
        followed_events=sum(e.depth > 0 and e.status == "REGISTERED" for e in events),
        available_candidates=len(
            {
                r.candidates[0]
                for r in links
                if len(r.candidates) == 1
                and r.candidates[0] in by_id
                and by_id[r.candidates[0]].status == "REGISTERED"
            }
        ),
    )


def export(folder: Path, report: dict[str, Any]) -> None:
    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder.parent) as tmp:
        target = Path(tmp)
        with (target / "coverage.csv").open("w", encoding="utf-8", newline="") as out:
            columns = [
                "project",
                "issuer",
                "state",
                "scope",
                "exclusion",
                "registered",
                "documents",
                "including_baseline",
                "priority",
            ]
            writer = csv.DictWriter(
                out, fieldnames=["project_id", *columns, *FIELDS], lineterminator="\n"
            )
            writer.writeheader()
            for pid, row in report["projects"].items():
                writer.writerow(
                    {"project_id": pid, **{c: row[c] for c in columns}, **row["fields"]}
                )
        # Outstanding dates are work items, not evidence that an announcement exists.
        missing = Counter(
            (r["source"].split("/")[1], r["cited_on"])
            for r in report["references"]
            if r["status"] == "UNRESOLVED"
        )
        with (target / "reference_search.csv").open("w", encoding="utf-8", newline="") as out:
            queue = csv.writer(out, lineterminator="\n")
            queue.writerow(["issuer", "cited_on", "mentions"])
            for (issuer, day), count in sorted(missing.items()):
                queue.writerow([issuer, day, count])
        (target / "report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        target.rename(folder)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "catalog", "directory", "rights", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    parser.add_argument("--depth", type=int, default=1)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--poppler", action="store_true")
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("Use a fresh output directory")
    if args.as_of < date.fromisoformat(json.loads(EVIDENCE.read_bytes())["as_of"]):
        parser.error("Cutoff predates pilot evidence")
    roster, prior = baseline()
    items = read_catalog(args.catalog)
    if {i.symbol for i in items} - {p.issuer for p in roster}:
        parser.error("Unknown pilot issuer")
    grants = TypeAdapter(dict[str, Rights]).validate_python(read_json(args.rights))
    if args.poppler:
        from shutil import which

        if not which("pdftotext"):
            parser.error("--poppler requires pdftotext")
    events, links = acquire(
        Registry(args.root),
        args.directory,
        items,
        grants,
        args.as_of,
        depth=args.depth,
        live=args.live,
        limit=args.limit,
        reader=poppler if args.poppler else native,
        inspect_pages=scanner(roster),
    )
    matrix = plan(roster, prior, events)
    summary = summarize(events, links)
    report = dict(
        use="RESEARCH_ONLY",
        as_of=args.as_of.isoformat(),
        depth=args.depth,
        limit=args.limit,
        parser="pdftotext" if args.poppler else "pypdf",
        inputs={
            k: sha256(path.read_bytes()).hexdigest()
            for k, path in {
                "catalog": args.catalog,
                "grants": args.rights,
                "roster": ROSTER,
                "evidence": EVIDENCE,
                "metrics": METRICS,
                "gis": GIS,
            }.items()
        },
        summary=summary,
        sources={
            i.uid: dict(
                url=i.source,
                published_at=i.date.isoformat() if i.date else None,
                observed_on=i.observed_on.isoformat() if i.observed_on else None,
            )
            for i in items
            if i.day <= args.as_of
        },
        projects=matrix,
        events=[e.model_dump(mode="json") for e in events],
        references=[ref.model_dump(mode="json") for ref in links],
    )
    export(args.output, report)
    print(json.dumps(summary))
    if any(e.status not in ("REGISTERED", "OCR_REQUIRED", "OBSERVED_ONLY") for e in events):
        raise SystemExit(1)
