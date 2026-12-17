"""Offline multi-document table discovery for a private coverage ledger."""

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid5
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from contracts.snapshot import config
from extraction.native_resources import scan
from extraction.pipeline import approved_pdf
from extraction.resource_tables import TableRow, locate
from ingestion.coverage_planner import ROSTER, baseline, scanner
from ingestion.documents import Event, poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from ingestion.registry import Registry, content_id
from validation.review_queue import Review, ReviewQueue
from validation.units import UnitNormalizer


def native_pages(data: bytes, selected: set[int]) -> dict[int, str]:
    reader = PdfReader(BytesIO(data), strict=True)
    return {n: reader.pages[n - 1].extract_text() for n in sorted(selected)}


def corroborates(row: str, native: str) -> bool:
    """A unique contiguous row in a second parser checks literals, not their meaning."""
    literal = " ".join(row.split()).casefold()
    if not literal:
        return False
    page = " ".join(native.split()).casefold()
    return len(re.findall(r"(?<!\S)" + re.escape(literal) + r"(?!\S)", page)) == 1


def _inputs(report: dict[str, Any], rights: Path, registry: Registry) -> dict[str, list[Event]]:
    if (
        report["use"] != "RESEARCH_ONLY"
        or report["inputs"]["roster"] != sha256(ROSTER.read_bytes()).hexdigest()
        or report["inputs"]["grants"] != sha256(rights.read_bytes()).hexdigest()
    ):
        raise ValueError("Changed coverage inputs")
    grants = TypeAdapter(dict[str, Rights]).validate_python(read_json(rights))
    cutoff = date.fromisoformat(report["as_of"])
    groups: dict[str, list[Event]] = defaultdict(list)
    seen = set()
    events = TypeAdapter(list[Event]).validate_json(json.dumps(report["events"]))
    for event in events:
        if event.uid in seen:
            raise ValueError("Duplicate coverage event")
        seen.add(event.uid)
        if event.status != "REGISTERED":
            continue
        if not event.occurrence_id or not event.sha256 or event.uid not in grants:
            raise PermissionError("No permitted release")
        receipt = registry.get(event.occurrence_id)
        pub = receipt.publication
        grants[event.uid].require_local()
        source = report["sources"].get(event.uid)
        if (
            not source
            or event.uid != pub.provider + "/" + pub.event_key
            or receipt.document.sha256 != event.sha256
            or pub.rights != grants[event.uid]
            or registry.history(pub.provider, pub.event_key)[-1] != receipt
            or pub.source_url != source["url"]
            or not source["published_at"]
            or pub.published_at != datetime.fromisoformat(source["published_at"])
            or pub.published_at.astimezone(ZoneInfo("Australia/Sydney")).date() > cutoff
        ):
            raise ValueError("Source, version or date mismatch")
        groups[event.sha256].append(event)
    if Counter(e.status for e in events) != report["summary"]["event_status"] or not groups:
        raise ValueError("Empty or incomplete coverage set")
    return groups


def _flag(queue: ReviewQueue, digest: str, page: int, line: int, code: str, raw: str) -> None:
    doc = content_id(digest)
    queue.append(
        Review(
            review_id=uuid5(doc, f"resource-table:{page}:{line}:{code}"),
            document_id=doc,
            source_hash=digest,
            page_number=page,
            field_name="resource_table",
            original_value=raw,
            error_code=code,
            review_reason=f"Native table line {line}: {code}",
        ),
        expected=0,
    )


def _document(
    data: bytes, digest: str, events: list[Event], units: UnitNormalizer, queue: ReviewQueue
) -> tuple[list[str], list[TableRow], dict[int, str], list[dict[str, Any]]]:
    pages = poppler(data)
    if any(len(pages) != event.pages for event in events):
        raise ValueError("Page count mismatch")
    discovery = locate(pages, units)
    try:
        native = native_pages(data, {row.page for row in discovery.rows}) if discovery.rows else {}
    except (PyPdfError, ValueError, IndexError, KeyError):
        # Do not convert a failed second parse into corroboration.
        native = {}
    for err in discovery.rejected:
        _flag(
            queue,
            digest,
            err.page,
            err.line,
            err.reason,
            pages[err.page - 1].splitlines()[err.line - 1],
        )
    return pages, discovery.rows, native, [asdict(e) for e in discovery.rejected]


def additional_leads(pages: list[str], rows: list[TableRow]) -> list[dict[str, Any]]:
    """Preserve alternate layouts without using them to override rejected values."""
    covered = {(row.page, row.line) for row in rows}
    leads = []
    for obs in scan("\f".join(pages)):
        if (obs.page, obs.line) in covered:
            continue
        kind = (
            "PANEL"
            if obs.group
            else "COMBINED_OXIDE"
            if "treo_y_ppm" in obs.fields
            else "PROSE"
            if not obs.headers
            else "PERIOD"
            if obs.scope == "Global MRE"
            else "OTHER_LAYOUT"
        )
        leads.append(dict(**asdict(obs), kind=kind, status=obs.status()))
    return leads


def _write_csv(path: Path, records: list[dict[str, Any]]) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def analyze(root: Path, report_path: Path, rights: Path, output: Path) -> None:
    """Read only registered occurrences and issue research diagnostics. Never publish."""
    if output.exists():
        raise FileExistsError(output)
    if not (root / "intake.sqlite").is_file():
        raise ValueError("Coverage ledger missing")
    if not which("pdftotext"):
        raise RuntimeError("Table discovery requires local Poppler pdftotext")
    registry = Registry(root)
    report = read_json(report_path)
    if not isinstance(report, dict):
        raise ValueError("Expected coverage report")
    groups = _inputs(report, rights, registry)
    roster, _ = baseline()
    match = scanner(roster)
    queue = ReviewQueue(root / "review/review_queue.json")
    units = UnitNormalizer(config().domain)
    project_docs: dict[str, set[str]] = defaultdict(set)
    leads: dict[str, list[dict[str, Any]]] = defaultdict(list)
    alternate: Counter[str] = Counter()
    documents = []
    evidence: dict[str, dict[str, Any]] = {}
    for digest, events in sorted(groups.items()):
        first = events[0].occurrence_id
        assert first
        data = approved_pdf(registry.raw, digest, registry.get(first).publication.rights, digest)
        pages, rows, native, rejected = _document(data, digest, events, units, queue)
        symbols = {e.uid.split("/")[1] for e in events}
        ids = {pid for symbol in symbols for pid in match(symbol, pages)}
        for pid in ids:
            project_docs[pid].add(digest)
        found = []
        for row in rows:
            raw = pages[row.page - 1].splitlines()[row.line - 1]
            ok = corroborates(raw, native.get(row.page, ""))
            issues = row.issues + (() if ok else ("ROW_NOT_CORROBORATED",))
            for code in issues:
                _flag(queue, digest, row.page, row.line, code, raw)
            mentions = {pid for s in symbols for pid in match(s, [pages[row.page - 1]])}
            lead = next(iter(mentions)) if len(mentions) == len(symbols) == 1 else None
            record = dict(**asdict(row), corroborated=ok, project_lead=lead)
            found.append(record)
            if lead:
                leads[lead].append(dict(record, sha256=digest))
        extra = additional_leads(pages, rows)
        for note in extra:
            n = note["page"]
            matches = {pid for s in symbols for pid in match(s, [pages[n - 1]])}
            note["project_lead"] = (
                next(iter(matches)) if len(matches) == len(symbols) == 1 else None
            )
            if note["project_lead"]:
                alternate[note["project_lead"]] += 1
            if note["status"] not in {"MASS_PASS", "LITERAL_ONLY"}:
                _flag(
                    queue,
                    digest,
                    n,
                    note["line"],
                    note["status"],
                    pages[n - 1].splitlines()[note["line"] - 1],
                )
        evidence[digest] = dict(
            events=[e.uid for e in events], rows=found, rejected=rejected, additional=extra
        )
        documents.append(
            dict(
                sha256=digest,
                events=len(events),
                pages=len(pages),
                candidate_pages=len({r.page for r in rows}),
                rows=len(rows),
                summaries=sum(r.summary for r in rows),
                corroborated=sum(r["corroborated"] for r in found),
                mass_pass=sum(r.status == "MASS_PASS" for r in rows),
                conflicts=sum(bool(r.issues) for r in rows),
                rejected=len(rejected),
                additional=len(extra),
            )
        )
    projects = []
    for project in roster:
        pid = str(project.project_id)
        hits = leads[pid]
        projects.append(
            dict(
                project_id=pid,
                project=project.project_name,
                issuer=project.issuer,
                documents=len(project_docs[pid]),
                documents_with_rows=len({r["sha256"] for r in hits}),
                rows=len(hits),
                additional=alternate[pid],
                corroborated=sum(r["corroborated"] for r in hits),
                mass_pass=sum(r["status"] == "MASS_PASS" for r in hits),
                **{
                    field: sum(field in r["cells"] for r in hits)
                    for field in (
                        "treo_no_ce",
                        "mreo",
                        "mreo_share_pct",
                        "ndpr",
                        "ndpr_share_pct",
                        "u",
                        "th",
                    )
                },
            )
        )
    rows_flat = [r for d in evidence.values() for r in d["rows"]]
    metrics = dict(
        use="RESEARCH_ONLY",
        published=0,
        as_of=report["as_of"],
        coverage_sha256=sha256(report_path.read_bytes()).hexdigest(),
        documents=len(groups),
        events=sum(map(len, groups.values())),
        skipped={k: v for k, v in report["summary"]["event_status"].items() if k != "REGISTERED"},
        with_rows=sum(bool(d["rows"]) for d in documents),
        additional=Counter(x["kind"] for d in evidence.values() for x in d["additional"]),
        status=Counter(r["status"] for r in rows_flat),
        fields=Counter(k for r in rows_flat for k in r["cells"]),
        issues=Counter(k for r in rows_flat for k in r["issues"]),
        rejected=Counter(e["reason"] for d in evidence.values() for e in d["rejected"]),
        corroborated=sum(d["corroborated"] for d in documents),
        corroborated_mass_details=sum(
            r["corroborated"] and r["status"] == "MASS_PASS" and not r["summary"] for r in rows_flat
        ),
        without_unique_project=sum(not r["project_lead"] for r in rows_flat),
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as folder:
        path = Path(folder)
        _write_csv(path / "table_projects.csv", projects)
        _write_csv(path / "table_documents.csv", documents)
        (path / "resource_rows.json").write_text(
            json.dumps(evidence, default=str, sort_keys=True) + "\n"
        )
        metrics["files"] = {
            p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(path.iterdir())
        }
        (path / "table_metrics.json").write_text(
            json.dumps(metrics, indent=2, sort_keys=True) + "\n"
        )
        path.rename(output)
    print(json.dumps(metrics, sort_keys=True))


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "report", "rights", "output"):
        parser.add_argument("--" + key, required=True, type=Path)
    args = parser.parse_args(argv)
    analyze(args.root, args.report, args.rights, args.output)
