"""Cross-check document and spatial coverage without upgrading leads into estimates."""

import csv
import json
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID

from extraction.document_layout import LayoutReader
from extraction.native_resources import Observation, scan
from ingestion.coverage_planner import FIELDS, GIS
from ingestion.documents import poppler
from ingestion.local_importer import Rights, read_pdf
from ingestion.national_documents import gaps
from ingestion.national_roster import RESERVE, NationalRoster
from ingestion.reference_resolver import Citation
from ingestion.registry import Receipt, Registry
from resolution.row_projects import matches

from .row_audit import audit_rows


def research_sources(
    registry: Registry | Path, roster: NationalRoster
) -> dict[str, tuple[Rights, set[UUID]]]:
    """A digest can have several traces and events. Read it once, after checking all links."""
    result: dict[str, tuple[Rights, set[UUID]]] = {}
    for receipt, ids in research_receipts(registry, roster):
        result.setdefault(receipt.document.sha256, (receipt.publication.rights, set()))[1].update(
            ids
        )
    return result


def research_receipts(
    registry: Registry | Path,
    roster: NationalRoster,
    *,
    citations: dict[str, set[str]] | None = None,
) -> Iterator[tuple[Receipt, list[UUID]]]:
    """Use the same eligibility checks for document audits and event-level counts."""
    hashes, urls = roster.protected_sources
    allowed = roster.index.keys() - set(roster.reserved)
    entries = (
        Registry.research_snapshot(registry)
        if isinstance(registry, Path)
        else registry.current_research()
    )
    events = {}
    leads: dict[str, set[str]] = defaultdict(set)
    for receipt, trace, ids in entries:
        if not ids:
            continue
        pub = receipt.publication
        digest = receipt.document.sha256
        if (
            not set(ids) <= allowed
            or pub.published_at.date() > roster.as_of
            or digest in hashes
            or pub.source_url in urls
        ):
            raise ValueError("Ineligible research source")
        pub.rights.require_local()
        if citations is not None:
            uid = f"{pub.provider}/{pub.event_key}"
            events[uid] = digest
            leads[digest].update(_cited_events(trace, uid))
        yield receipt, ids
    if citations is not None:
        for digest, targets in leads.items():
            citations[digest] = {events[t] for t in targets if t in events and events[t] != digest}


def _cited_events(trace: str, uid: str) -> set[str]:
    """Legacy traces may lack request metadata. A citation supplies leads only."""
    try:
        references = json.loads(trace)["request"]["references"]
        items = [Citation.model_validate_json(json.dumps(item)) for item in references]
    except (ValueError, TypeError, KeyError):
        return set()
    return {target for item in items if item.source == uid for target in item.candidates}


def page_signals(
    pages: list[str],
    linked: set[UUID],
    roster: NationalRoster,
    *,
    observations: list[Observation] | None = None,
) -> list[dict[str, Any]]:
    """Backward-compatible page screen. Row attribution is independently audited."""
    by_page: dict[int, list[Observation]] = defaultdict(list)
    for item in observations or []:
        by_page[item.page].append(item)
    result = []
    names = {p.project_id: p.names for p in roster.projects}
    for number, text in enumerate(pages, 1):
        if not all(FIELDS[k].search(text) for k in ("category", "tonnage", "treo")):
            continue
        found = matches(text, names)
        project = None
        if len(found) > 1:
            status = "AMBIGUOUS_PROJECT"
        elif not found & linked:
            status = "NO_UNIQUE_LINK"
        else:
            project = str(next(iter(found)))
            rows = scan(text) if observations is None else by_page[number]
            flags = {row.status() for row in rows}
            if flags - {"LITERAL_ONLY", "MASS_PASS"}:
                status = "CONFLICT"
            elif flags == {"MASS_PASS"}:
                status = "MASS_PASS"
            elif flags:
                status = "LITERAL_ONLY"
            else:
                status = "MENTION_ONLY"
        result.append(dict(page=number, project_id=project, status=status))
    return result


def audit(
    registry: Registry,
    roster: NationalRoster,
    report: dict[str, Any],
    folder: Path,
    *,
    layout_cache: Path | None = None,
) -> None:
    sources = research_sources(registry, roster)
    names = {p.project_id: p.names for p in roster.projects}
    reader = LayoutReader(layout_cache) if layout_cache else None
    evidence = []
    levels: Counter[str] = Counter()
    by_project: dict[str, Counter[str]] = defaultdict(Counter)
    unassigned: Counter[str] = Counter()
    details: list[dict[str, Any]] = []
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for digest, (rights, ids) in sorted(sources.items()):
        data = read_pdf(registry.raw, digest + ".pdf", rights)
        if sha256(data).hexdigest() != digest:
            raise ValueError("Changed input")
        pages = poppler(data)
        observations = scan("\f".join(pages))
        signals = page_signals(pages, ids, roster, observations=observations)
        review = audit_rows(
            pages, digest, names, ids, data=data, layout=reader, observations=observations
        )
        for item in review.rows:
            levels[item.level] += 1
            if item.project_id is not None:
                by_project[item.project_id][item.level] += 1
            else:
                unassigned[item.level] += 1
        evidence.append(dict(sha256=digest, **asdict(review)))
        for s in signals:
            if s["project_id"]:
                counts[s["project_id"]][s["status"]] += 1
        details.append(
            dict(sha256=digest, projects=sorted(map(str, ids)), pages=len(pages), signals=signals)
        )
    spatial = {row["project_id"]: row for row in report["projects"]}
    rows = []
    for gap in gaps(registry, roster):
        key = str(gap.project_id)
        obs = spatial[key]
        c = counts[key]
        if gap.reserved and (gap.documents or obs["nearest"] or c):
            raise ValueError("Reserved evidence leak")
        rows.append(
            dict(
                project_id=key,
                name=gap.name,
                state=gap.state,
                scope=gap.scope,
                reserved=int(gap.reserved),
                documents=gap.documents,
                headline_L1=gap.counts["L1"],
                discovery_gap=gap.reason or "",
                candidate_pages=sum(c.values()),
                mention_only=c["MENTION_ONLY"],
                literal_only=c["LITERAL_ONLY"],
                mass_checked=c["MASS_PASS"],
                conflict=c["CONFLICT"],
                in_term=sum(x == "IN_TERM" for x in obs["titles"].values()),
                origin=obs["origin"] or "",
                spatial_gap=obs["missing_reason"] or "",
                area_gap=obs["area_missing_reason"] or "",
            )
        )
    with (folder / "cross_state_gaps.csv").open("w", encoding="utf-8", newline="") as f:
        output = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        output.writeheader()
        output.writerows(rows)
    row_report = dict(
        use="RESEARCH_ONLY",
        eligible_for_mcda=False,
        layout="CACHE_ONLY" if reader else "NATIVE",
        levels=levels,
        by_project=by_project,
        unassigned=unassigned,
        documents=evidence,
    )
    (folder / "row_evidence.json").write_text(
        json.dumps(row_report, sort_keys=True, indent=2) + "\n"
    )
    (folder / "document_signals.json").write_text(json.dumps(details, indent=2) + "\n")
    prior = json.loads(GIS.read_bytes())["projects"]
    inputs = dict(report["controls"])
    for path in (GIS, RESERVE, folder / "cross_state_gaps.csv"):
        inputs[path.name] = sha256(path.read_bytes()).hexdigest()
    summary = dict(
        inputs=inputs,
        documents_scanned=len(details),
        document_signals_sha256=sha256((folder / "document_signals.json").read_bytes()).hexdigest(),
        observations_sha256=sha256(json.dumps(report, sort_keys=True).encode()).hexdigest(),
        pages=sum(d["pages"] for d in details),
        signals=Counter(s["status"] for d in details for s in d["signals"]),
        title_status=Counter(
            status
            for obs in spatial.values()
            if obs["source"] != "PILOT"
            for status in obs["titles"].values()
        ),
        pilot_nearest_agree=sum(
            bool(p["nearest"]) and spatial[p["project_id"]]["nearest"] == p["nearest"]
            for p in prior
        ),
        eligible_for_mcda=False,
    )
    (folder / "research_controls.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n"
    )
    print(
        json.dumps(
            {
                k: summary[k]
                for k in ("documents_scanned", "pages", "signals", "pilot_nearest_agree")
            }
        )
    )
