"""National discovery and opt-in local document measurement. No publication."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from pydantic import TypeAdapter

from ingestion.gemis import Search, discover
from ingestion.intake import read_json
from ingestion.national_documents import LEVELS, Grant, Request, Result, collect, gaps
from ingestion.national_roster import ROSTER, NationalRoster, load_roster
from ingestion.reference_resolver import Citation
from ingestion.registry import Registry
from resolution.catalogue import Link, resolve
from resolution.catalogue_replay import Entry, catalogue_snapshot, sa_index

from .coverage import verified_events


def _write(path: Path, data: object) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=str, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _mapping(path: Path) -> dict[str, Any]:
    return TypeAdapter(dict[str, Any]).validate_python(read_json(path))


def requests_for(entry: Entry, link: Link) -> list[Request]:
    """A catalogue licence is a precondition. Fetch still needs an exact URL grant."""
    record = entry.record
    if (
        record.id != link.record_id
        or link.status != "CONFIRMED"
        or not record.publication_date
        or record.license != "https://creativecommons.org/licenses/by/4.0/"
    ):
        return []
    day = datetime.strptime(record.publication_date, "%d/%m/%Y").replace(
        tzinfo=ZoneInfo("Australia/Adelaide")
    )
    items: dict[str, Request] = {}
    for asset in record.resources:
        if asset.format.upper() != "PDF":
            continue
        item = Request(
            provider="SARIG",
            key=f"{record.id}/{asset.id}",
            title=record.title,
            url=str(httpx.URL(asset.url)),
            project_ids=link.projects,
            relation="CATALOGUE",
            catalogue_pages=sorted(entry.origins.values()),
            date_precision="DAY",
            published_at=day,
        )
        if items.setdefault(item.uid, item) != item:
            raise ValueError("Conflicting asset URLs")
    return list(items.values())


def assess(args: argparse.Namespace, roster: NationalRoster) -> None:
    searches = _mapping(args.index)
    pins = _mapping(args.pins)
    index = sa_index(roster, args.layers, pins)
    entries = catalogue_snapshot(args.cache, searches)
    manifest: list[dict[str, Any]] = []
    rows = []
    checks = []
    for key, entry in sorted(entries.items()):
        link = resolve(index, entry.record, " ".join(sorted(entry.origins)))
        requests = requests_for(entry, link)
        manifest.extend(r.model_dump(mode="json") for r in requests)
        checks.append(
            dict(**asdict(link), origins=entry.origins, resources=[r.uid for r in requests])
        )
        rows.append(
            dict(
                id=key,
                occurrences=len(entry.origins),
                labels=len(link.labels),
                invalid=len(link.invalid),
                shared=len(link.checks),
                status=link.status,
                reasons="|".join(link.reasons),
                requests=len(requests),
            )
        )
    _write(args.output / "requests.json", manifest)
    _write(args.output / "links.json", checks)
    with (args.output / "catalogue.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "id",
                "occurrences",
                "labels",
                "invalid",
                "shared",
                "status",
                "reasons",
                "requests",
            ],
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(rows)
    summary = dict(
        use="RESEARCH_ONLY",
        roster=sha256(ROSTER.read_bytes()).hexdigest(),
        index=sha256(args.index.read_bytes()).hexdigest(),
        layers={k: pins[k]["sha256"] for k in ("sa", "saML")},
        appearances=sum(len(v.origins) for v in entries.values()),
        unique=len(entries),
        with_titles=sum(bool(v.record.tenements) for v in entries.values()),
        decisions=Counter(r["status"] for r in rows),
        requests=len(manifest),
    )
    _write(args.output / "summary.json", summary)
    print(json.dumps(summary))


def coverage_sources(
    args: argparse.Namespace, registry: Registry
) -> tuple[list[Request], dict[str, Grant]]:
    report = _mapping(args.report)
    groups = verified_events(report, args.rights, registry, args.catalog)
    grants = {}
    items = []
    links: dict[str, list[Citation]] = defaultdict(list)
    for c in TypeAdapter(list[Citation]).validate_json(json.dumps(report["references"])):
        links[c.source].append(c)
    for events in groups.values():
        for e in events:
            if e.occurrence_id is None:
                raise ValueError("Missing registered occurrence")
            pub = registry.get(e.occurrence_id).publication
            r = Request.model_validate(
                dict(
                    provider=pub.provider,
                    key=pub.event_key,
                    title=pub.title,
                    url=pub.source_url,
                    sha256=e.sha256,
                    published_at=pub.published_at,
                    project_ids=sorted(UUID(k) for k in e.mentions),
                    relation="MENTION",
                    references=links.pop(e.uid, []),
                    revision_of=pub.revision_of,
                    revision_reason=pub.revision_reason,
                )
            )
            grants[e.uid] = Grant(url=pub.source_url, rights=pub.rights)
            items.append(r)
    if links:
        raise ValueError("Dangling citation source")
    return items, grants


def report_gaps(
    folder: Path, registry: Registry, roster: NationalRoster, results: list[Result]
) -> None:
    rows = gaps(registry, roster)
    _write(folder / "results.json", [r.model_dump(mode="json") for r in results])
    with (folder / "gaps.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "project_id",
                "name",
                "state",
                "scope",
                "reserved",
                "documents",
                "occurrences",
                "unlinked_evidence",
                *LEVELS,
                "UNKNOWN",
                "missing",
                "reason",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row.project_id,
                    row.name,
                    row.state,
                    row.scope,
                    int(row.reserved),
                    row.documents,
                    row.occurrences,
                    row.unlinked_evidence,
                    *(row.counts[k] for k in (*LEVELS, "UNKNOWN")),
                    "|".join(row.missing),
                    row.reason,
                ]
            )
    current = registry.current_research()
    summary = dict(
        use="RESEARCH_ONLY",
        roster=sha256(ROSTER.read_bytes()).hexdigest(),
        batch=Counter(r.status for r in results),
        linked=sum(bool(r.documents) for r in rows),
        documents=len({r.document.sha256 for r, _, _ in current}),
        occurrences=len({r.occurrence_id for r, _, _ in current}),
        references=len(
            {
                (r.occurrence_id, c["page"], c["context_sha256"], c["cited_on"])
                for r, t, _ in current
                for c in json.loads(t)["request"]["references"]
            }
        ),
    )
    _write(folder / "summary.json", summary)
    print(json.dumps(summary))


def main(argv: list[str]) -> None:
    if argv[:1] == ["audit-tables"]:
        from .document_audit import main as audit_tables

        return audit_tables(argv[1:])
    if argv[:1] == ["spatial"]:
        from .regional import main as spatial

        return spatial(argv[1:])
    parser = argparse.ArgumentParser(
        prog="au-ree national",
        description=__doc__,
        epilog="See also national spatial --help and national audit-tables --help",
    )
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("roster")
    sarig = commands.add_parser("sarig", help="Replay pinned CKAN pages against WFS layers")
    sarig.add_argument("--cache", type=Path, required=True)
    sarig.add_argument("--layers", type=Path, required=True)
    sarig.add_argument("--index", type=Path, default=Path("tests/evaluation/sarig_search.json"))
    sarig.add_argument("--pins", type=Path, default=Path("tests/evaluation/pilot_layers.json"))
    gemis = commands.add_parser("gemis", help="Discover NT DSpace metadata without following links")
    gemis.add_argument("--cache", type=Path, required=True)
    gemis.add_argument("--mode", choices=("offline", "live"), default="offline")
    gemis.add_argument("--project", type=UUID, required=True)
    gemis.add_argument("--term", required=True)
    gemis.add_argument("--index", type=Path)
    link = commands.add_parser("link", help="Index an existing private coverage ledger")
    for flag in ("--report", "--rights", "--catalog"):
        link.add_argument(flag, type=Path, required=True)
    acquire = commands.add_parser("collect", help="Fetch only explicitly permitted resources")
    for flag in ("--directory", "--manifest", "--grants"):
        acquire.add_argument(flag, type=Path, required=True)
    acquire.add_argument("--mode", choices=("offline", "live"), default="offline")
    releases = commands.add_parser("releases", help="Reconcile issuer snapshots and local PDFs")
    for flag in ("--directory", "--cache", "--grants"):
        releases.add_argument(flag, type=Path, required=True)
    releases.add_argument(
        "--manifest", type=Path, default=Path("tests/evaluation/issuer_releases.json")
    )
    for p in (acquire, link, releases):
        p.add_argument("--root", type=Path, required=True)
    for p in (acquire, link, sarig, gemis, releases):
        p.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    roster = load_roster()
    if args.operation == "roster":
        print(
            json.dumps(
                dict(
                    states={
                        s: sum(p.state == s for p in roster.projects) for s in roster.authorities
                    },
                    scopes=Counter(p.scope for p in roster.projects),
                    reserved=len(roster.reserved),
                    sources=len(roster.sources),
                )
            )
        )
        return
    args.output.mkdir(mode=0o700, exist_ok=True, parents=True)
    if args.operation == "gemis":
        if args.mode == "offline":
            if not args.index:
                parser.error("Replay requires --index")
            pins = Search.model_validate_json(json.dumps(read_json(args.index)))
            leads, search = discover(args.cache, roster, args.project, args.term, pins=pins)
        else:
            if args.index:
                parser.error("Live discovery cannot accept a pinned index")
            with httpx.Client(timeout=60, follow_redirects=False) as client:
                leads, search = discover(args.cache, roster, args.project, args.term, client=client)
        _write(args.output / "gemis_search.json", search.model_dump(mode="json"))
        _write(args.output / "leads.json", [r.model_dump(mode="json") for r in leads])
        print(json.dumps(Counter(r.reason for r in leads)))
        return
    if args.operation == "sarig":
        return assess(args, roster)
    registry = Registry(args.root)
    if args.operation == "releases":
        from ingestion.issuer_releases import Release
        from ingestion.issuer_releases import releases as reconcile

        release_pins = TypeAdapter(list[Release]).validate_json(
            json.dumps(read_json(args.manifest))
        )
        grants = TypeAdapter(dict[str, Grant]).validate_python(read_json(args.grants))
        items = reconcile(release_pins, roster, registry, args.cache, args.directory, grants)
        results = collect(registry, items, grants, args.directory, roster)
    elif args.operation == "link":
        items, grants = coverage_sources(args, registry)
        results = collect(registry, items, grants, registry.raw, roster)
    else:
        items = TypeAdapter(list[Request]).validate_json(json.dumps(read_json(args.manifest)))
        grants = TypeAdapter(dict[str, Grant]).validate_python(read_json(args.grants))
        if args.mode == "live":
            with httpx.Client(timeout=90, follow_redirects=False) as client:
                results = collect(registry, items, grants, args.directory, roster, client=client)
        else:
            results = collect(registry, items, grants, args.directory, roster)
    report_gaps(args.output, registry, roster, results)
