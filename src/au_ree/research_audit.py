"""Cross-check document and spatial coverage without upgrading leads into estimates."""

import csv
import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID

from extraction.native_resources import scan
from ingestion.coverage_planner import FIELDS, GIS
from ingestion.documents import poppler
from ingestion.local_importer import Rights, read_pdf
from ingestion.national_documents import gaps
from ingestion.national_roster import RESERVE, NationalRoster, words
from ingestion.registry import Registry


def research_sources(
    registry: Registry, roster: NationalRoster
) -> dict[str, tuple[Rights, set[UUID]]]:
    """A digest can have several traces and events. Read it once, after checking all links."""
    hashes, urls = roster.protected_sources
    allowed = roster.index.keys() - set(roster.reserved)
    result: dict[str, tuple[Rights, set[UUID]]] = {}
    for receipt, _, ids in registry.current_research():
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
        result.setdefault(digest, (pub.rights, set()))[1].update(ids)
    return result


def page_signals(
    pages: list[str], linked: set[UUID], roster: NationalRoster
) -> list[dict[str, Any]]:
    """Keep ambiguous pages out of all project totals. This screen has no publication path."""
    result = []
    names = {p.project_id: p.names for p in roster.projects}
    for number, text in enumerate(pages, 1):
        if not all(FIELDS[k].search(text) for k in ("category", "tonnage", "treo")):
            continue
        body = f" {words(text)} "
        found = {
            pid for pid, aliases in names.items() if any(f" {name} " in body for name in aliases)
        }
        project = None
        if len(found) > 1:
            status = "AMBIGUOUS_PROJECT"
        elif not found & linked:
            status = "NO_UNIQUE_LINK"
        else:
            project = str(next(iter(found)))
            rows = scan(text)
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


def audit(registry: Registry, roster: NationalRoster, report: dict[str, Any], folder: Path) -> None:
    sources = research_sources(registry, roster)
    details: list[dict[str, Any]] = []
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for digest, (rights, ids) in sorted(sources.items()):
        data = read_pdf(registry.raw, digest + ".pdf", rights)
        if sha256(data).hexdigest() != digest:
            raise ValueError("Changed input")
        pages = poppler(data)
        signals = page_signals(pages, ids, roster)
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
