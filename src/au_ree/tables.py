"""Offline multi-document table discovery for a private coverage ledger."""

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import asdict
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from typing import Any, Literal
from uuid import uuid5

from pydantic import TypeAdapter
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from contracts.snapshot import config
from extraction.disclosures import Disclosure, disclosures
from extraction.document_layout import LayoutReader, LayoutResult
from extraction.image_evidence import ImageCheck, check_images
from extraction.native_resources import scan
from extraction.pipeline import approved_pdf
from extraction.resource_tables import TableRow, locate
from extraction.table_regions import recover
from extraction.table_semantics import Decision, interpret
from ingestion.coverage_planner import ROSTER, baseline, scanner
from ingestion.documents import Event, poppler
from ingestion.intake import read_json
from ingestion.local_importer import Rights
from ingestion.pilot import Candidate
from ingestion.registry import Registry, content_id
from validation.review_queue import Review, ReviewQueue
from validation.units import UnitNormalizer

from .coverage import read_catalog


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


def _inputs(
    report: dict[str, Any], rights: Path, registry: Registry, catalog: Path
) -> dict[str, list[Event]]:
    if (
        report["use"] != "RESEARCH_ONLY"
        or report["inputs"]["catalog"] != sha256(catalog.read_bytes()).hexdigest()
        or report["inputs"]["roster"] != sha256(ROSTER.read_bytes()).hexdigest()
        or report["inputs"]["grants"] != sha256(rights.read_bytes()).hexdigest()
    ):
        raise ValueError("Changed coverage inputs")
    grants = TypeAdapter(dict[str, Rights]).validate_python(read_json(rights))
    cutoff = date.fromisoformat(report["as_of"])
    entries = read_catalog(catalog)
    listings = {item.uid: item for item in entries}
    if len(entries) != len(listings):
        raise ValueError("Duplicate catalog entry")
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
        item = listings.get(event.uid)
        if (
            not source
            or event.uid != pub.provider + "/" + pub.event_key
            or receipt.document.sha256 != event.sha256
            or pub.rights != grants[event.uid]
            or registry.history(pub.provider, pub.event_key)[-1] != receipt
            or pub.source_url != source["url"]
            or not source["published_at"]
            or pub.published_at != datetime.fromisoformat(source["published_at"])
            or not item
            or item.date != pub.published_at
            or item.source != pub.source_url
            or item.headline != pub.title
            or item.sha256 not in {None, event.sha256}
            or item.day > cutoff
        ):
            raise ValueError("Source, version or date mismatch")
        groups[event.sha256].append(event)
    if Counter(e.status for e in events) != report["summary"]["event_status"] or not groups:
        raise ValueError("Empty or incomplete coverage set")
    return groups


def context_flags(heading: str, prefix: str) -> tuple[str, ...]:
    """Conservative diagnostics after discovery. Do not repair a label or choose a period."""
    flags = []
    if re.search(r"\b(?:peers?|comparison|comparative|benchmarks?|producers?)\b", heading, re.I):
        flags.append("COMPARISON_SCOPE")
    # A combined category counts once. A separate total/subtotal label is ambiguous.
    classes = re.findall(
        r"\b(?:measured\s*(?:and|&|\+)\s*indicated|m\s*\+\s*i|measured|indicated|inferred|sub[ -]?total|total)\b",
        prefix,
        re.I,
    )
    if len(classes) != 1:
        flags.append("AMBIGUOUS_CATEGORY")
    return tuple(flags)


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


def _source(registry: Registry, digest: str, events: list[Event]) -> bytes:
    first = events[0].occurrence_id
    if first is None:
        raise PermissionError("Unregistered source")
    return approved_pdf(registry.raw, digest, registry.get(first).publication.rights, digest)


def _text(data: bytes, events: list[Event]) -> list[str]:
    pages = poppler(data)
    if any(len(pages) != event.pages for event in events):
        raise ValueError("Page count mismatch")
    return pages


def _document(
    data: bytes, digest: str, events: list[Event], units: UnitNormalizer, queue: ReviewQueue
) -> tuple[list[str], list[TableRow], dict[int, str], list[dict[str, Any]]]:
    pages = _text(data, events)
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


def _annotations(
    digest: str,
    pages: list[str],
    rows: list[TableRow],
    native: dict[int, str],
    lead: Callable[[int], str | None],
    queue: ReviewQueue,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    found = []

    for row in rows:
        raw = pages[row.page - 1].splitlines()[row.line - 1]
        ok = corroborates(raw, native.get(row.page, ""))
        header = pages[row.header_page - 1].splitlines()[row.header_start - 1 : row.header_end]
        prefix = raw[: min(cell.start for cell in row.cells.values())]
        flags = context_flags(" ".join(header), prefix)
        project = lead(row.page)
        issues = row.issues + flags + (() if ok else ("ROW_NOT_CORROBORATED",))
        if project is None:
            issues += ("PROJECT_UNRESOLVED",)
        for code in issues:
            _flag(queue, digest, row.page, row.line, code, raw)
        record = dict(**asdict(row), corroborated=ok, context_flags=flags, project_lead=project)
        found.append(record)
    extra = additional_leads(pages, rows)
    for note in extra:
        n = note["page"]
        note["project_lead"] = lead(n)
        raw = pages[n - 1].splitlines()[note["line"] - 1]
        if note["project_lead"] is None:
            _flag(queue, digest, n, note["line"], "PROJECT_UNRESOLVED", raw)
        if note["status"] not in {"MASS_PASS", "LITERAL_ONLY"}:
            _flag(queue, digest, n, note["line"], note["status"], raw)

    return found, extra


def _project_stats(
    roster: list[Candidate], project_docs: dict[str, set[str]], evidence: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    leads: dict[str, list[dict[str, Any]]] = defaultdict(list)
    alternate: Counter[str] = Counter()
    for digest, doc in evidence.items():
        for row in doc["rows"]:
            if row["project_lead"]:
                leads[row["project_lead"]].append(dict(row, sha256=digest))
        alternate.update(x["project_lead"] for x in doc["additional"] if x["project_lead"])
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
                context_alerts=sum(bool(r["context_flags"]) for r in hits),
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

    return projects


def _metrics(
    report_path: Path,
    report: dict[str, Any],
    documents: list[dict[str, Any]],
    evidence: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    rows_flat = [r for d in evidence.values() for r in d["rows"]]
    return dict(
        use="RESEARCH_ONLY",
        published=0,
        as_of=report["as_of"],
        coverage_sha256=sha256(report_path.read_bytes()).hexdigest(),
        documents=len(documents),
        events=sum(d["events"] for d in documents),
        skipped={k: v for k, v in report["summary"]["event_status"].items() if k != "REGISTERED"},
        with_rows=sum(bool(d["rows"]) for d in documents),
        additional=Counter(x["kind"] for d in evidence.values() for x in d["additional"]),
        status=Counter(r["status"] for r in rows_flat),
        fields=Counter(k for r in rows_flat for k in r["cells"]),
        issues=Counter(k for r in rows_flat for k in r["issues"]),
        context_flags=Counter(k for r in rows_flat for k in r["context_flags"]),
        corroborated_mass_project_leads=sum(
            r["corroborated"]
            and r["status"] == "MASS_PASS"
            and not r["summary"]
            and not r["context_flags"]
            and bool(r["project_lead"])
            for r in rows_flat
        ),
        rejected=Counter(e["reason"] for d in evidence.values() for e in d["rejected"]),
        corroborated=sum(d["corroborated"] for d in documents),
        corroborated_mass_details=sum(
            r["corroborated"] and r["status"] == "MASS_PASS" and not r["summary"] for r in rows_flat
        ),
        without_unique_project=sum(not r["project_lead"] for r in rows_flat),
    )


def _project_lookup(
    symbols: set[str],
    pages: list[str],
    match: Callable[[str, list[str]], dict[str, dict[str, int]]],
) -> Callable[[int], str | None]:
    """Match a page once, only for a single publisher and a unique project mention."""
    seen: dict[int, str | None] = {}

    def lead(n: int) -> str | None:
        if len(symbols) != 1:
            return None
        if n not in seen:
            hits = match(next(iter(symbols)), [pages[n - 1]])
            seen[n] = next(iter(hits)) if len(hits) == 1 else None
        return seen[n]

    return lead


def record_semantic_issues(queue: ReviewQueue, digest: str, rows: list[Decision]) -> None:
    """Known out-of-scope rows stay in the audit file. Queue only unresolved evidence."""
    doc = content_id(digest)
    for row in rows:
        for code in row.reasons:
            if row.status == "EXCLUDED" and code == row.context.kind:
                continue
            key = f"semantics:{row.candidate_id}:{code}"
            queue.append(
                Review(
                    review_id=uuid5(doc, key),
                    document_id=doc,
                    source_hash=digest,
                    page_number=row.page,
                    field_name="table_semantics",
                    original_value=None,
                    error_code=code,
                    review_reason=key,
                ),
                expected=0,
            )


def record_image_issues(queue: ReviewQueue, rows: list[Decision], checks: list[ImageCheck]) -> None:
    for check in checks:
        if check.status == "LITERALS_MATCH":
            continue
        doc = content_id(check.pdf_sha256)
        candidate = rows[check.candidate_index].candidate_id
        key = f"image:{candidate}:{check.witness_index}:{check.tsv_sha256}"
        queue.append(
            Review(
                review_id=uuid5(doc, key),
                document_id=doc,
                source_hash=check.pdf_sha256,
                page_number=check.page,
                field_name="image_evidence",
                original_value=None,
                error_code=check.status,
                review_reason=f"{key}: {check.ore.status}, {check.treo.status}",
            ),
            expected=0,
        )


def analyze(
    root: Path,
    report_path: Path,
    rights: Path,
    output: Path | None,
    catalog: Path,
    *,
    layout: LayoutReader | None = None,
    native_semantics: bool = False,
    image_check: bool = False,
    prepare: Literal["layout", "ocr"] | None = None,
) -> None:
    """Read only registered occurrences and issue research diagnostics. Never publish."""
    if image_check and (not layout or prepare):
        raise ValueError("Image checks require a full layout replay")
    if native_semantics and (layout or prepare):
        raise ValueError("Choose a single evidence source")
    if output is not None and output.exists():
        raise FileExistsError(output)
    if not (root / "intake.sqlite").is_file():
        raise ValueError("Coverage ledger missing")
    if not which("pdftotext"):
        raise RuntimeError("Table discovery requires local Poppler pdftotext")
    registry = Registry(root)
    report = read_json(report_path)
    if not isinstance(report, dict):
        raise ValueError("Expected coverage report")
    groups = _inputs(report, rights, registry, catalog)
    if prepare:
        if not layout or output is not None:
            raise ValueError("Preparation is cache-only")
        for digest, events in sorted(groups.items()):
            data = _source(registry, digest, events)
            pages = _text(data, events)
            rows = locate(pages, UnitNormalizer(config().domain)).rows
            layout.analyze(data, digest, pages, rows, stage=prepare)
        print(json.dumps(dict(prepared=prepare, documents=len(groups), published=0)))
        return
    if output is None:
        raise ValueError("Missing research output")
    roster, _ = baseline()
    match = scanner(roster)
    queue = ReviewQueue(root / "review/review_queue.json")
    units = UnitNormalizer(config().domain)
    project_docs: dict[str, set[str]] = defaultdict(set)
    documents = []
    recovered: dict[str, Any] = {}
    grades: dict[str, list[Disclosure]] = {}
    semantic: dict[str, list[Decision]] = {}
    images: dict[str, list[ImageCheck]] = {}
    evidence: dict[str, dict[str, Any]] = {}
    for digest, events in sorted(groups.items()):
        data = _source(registry, digest, events)
        pages, rows, native, rejected = _document(data, digest, events, units, queue)
        if layout is not None or native_semantics:
            if layout is not None:
                result = layout.analyze(data, digest, pages, rows)
                words = layout.candidate_words(result)
            else:
                result = LayoutResult({}, recover(digest, pages, rows, {}, {}, {}))
                words = {}
            recovered[digest] = asdict(result)
            semantic[digest] = interpret(result.recovery, pages, units, ocr=words, native=rows)
            grades[digest] = disclosures(result.recovery, semantic[digest], units, rows)
            record_semantic_issues(queue, digest, semantic[digest])
            for grade in grades[digest]:
                for code in grade.reasons:
                    if code == "OUTSIDE_DETAIL_SCOPE":
                        continue
                    doc = content_id(digest)
                    key = f"disclosure:{grade.candidate_id}:{code}"
                    queue.append(
                        Review(
                            review_id=uuid5(doc, key),
                            document_id=doc,
                            source_hash=digest,
                            page_number=grade.page,
                            field_name="resource_disclosure",
                            original_value=grade.reported_raw,
                            error_code=code,
                            review_reason=key,
                        ),
                        expected=0,
                    )
            if image_check:
                images[digest] = check_images(data, result.recovery, words)
                record_image_issues(queue, semantic[digest], images[digest])
            for issue in result.recovery.issues:
                code = issue.code
                key = f"layout:{issue.page}:{issue.ref}:{issue.row}:{code}"
                doc = content_id(digest)
                queue.append(
                    Review(
                        review_id=uuid5(doc, key),
                        document_id=doc,
                        source_hash=digest,
                        page_number=issue.page,
                        field_name="table_region",
                        original_value=None,
                        error_code=code,
                        review_reason=key,
                    ),
                    expected=0,
                )
        symbols = {e.uid.split("/")[1] for e in events}
        ids = {pid for symbol in symbols for pid in match(symbol, pages)}
        for pid in ids:
            project_docs[pid].add(digest)
        found, extra = _annotations(
            digest, pages, rows, native, _project_lookup(symbols, pages, match), queue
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
                context_alerts=sum(bool(r["context_flags"]) for r in found),
                rejected=len(rejected),
                additional=len(extra),
            )
        )
    projects = _project_stats(roster, project_docs, evidence)
    metrics = _metrics(report_path, report, documents, evidence)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as folder:
        path = Path(folder)
        _write_csv(path / "table_projects.csv", projects)
        _write_csv(path / "table_documents.csv", documents)
        (path / "resource_rows.json").write_text(
            json.dumps(evidence, default=str, sort_keys=True) + "\n"
        )
        if layout is not None or native_semantics:
            (path / "layout_candidates.json").write_text(
                json.dumps(recovered, sort_keys=True, allow_nan=False) + "\n"
            )
            (path / "semantic_rows.json").write_text(
                json.dumps(
                    {k: [asdict(d) for d in rows] for k, rows in semantic.items()},
                    sort_keys=True,
                    allow_nan=False,
                    default=str,
                )
                + "\n"
            )
            (path / "disclosures.json").write_text(
                json.dumps(
                    {k: [asdict(d) for d in values] for k, values in grades.items()},
                    default=str,
                    sort_keys=True,
                    allow_nan=False,
                )
                + "\n"
            )
            metrics["evidence_levels"] = Counter(
                d.level for values in grades.values() for d in values
            )
            decisions = [d for rows in semantic.values() for d in rows]
            metrics["semantics"] = dict(
                mode="TEXT_ONLY" if native_semantics else "HYBRID",
                candidates=len(decisions),
                status=Counter(d.status for d in decisions),
                context=Counter(d.context.kind for d in decisions),
                reasons=Counter(reason for d in decisions for reason in d.reasons),
                published=0,
            )
            metrics["layout"] = dict(
                selected_pages=sum(len(d["pages"]) for d in recovered.values()),
                candidates=sum(len(d["recovery"]["candidates"]) for d in recovered.values()),
                verified_spans=sum(d["recovery"]["verified_spans"] for d in recovered.values()),
                issues=Counter(
                    i["code"] for d in recovered.values() for i in d["recovery"]["issues"]
                ),
            )
        if image_check:
            (path / "image_evidence.json").write_text(
                json.dumps(
                    {k: [asdict(c) for c in checks] for k, checks in images.items()},
                    sort_keys=True,
                    allow_nan=False,
                )
                + "\n"
            )
            metrics["images"] = dict(
                status=Counter(c.status for checks in images.values() for c in checks), published=0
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
    parser = argparse.ArgumentParser(prog="au-ree tables", description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--output", type=Path)
    operation.add_argument(
        "--prepare", choices=["layout", "ocr"], help="Prepare only this part of the page cache"
    )
    for key in ("root", "report", "rights", "catalog"):
        parser.add_argument("--" + key, required=True, type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--native-semantics",
        action="store_true",
        help="Apply research semantics to the text layer only, without loading document models",
    )
    source.add_argument(
        "--layout-cache", type=Path, help="Opt in to structural recovery from a private page cache"
    )
    parser.add_argument(
        "--layout-assets",
        type=Path,
        help="Fill missing pages locally with verified Docling/Paddle weights",
    )
    parser.add_argument(
        "--image-check",
        action="store_true",
        help="Check Paddle cells against a new local Poppler/Tesseract render",
    )
    args = parser.parse_args(argv)
    if args.image_check and (not args.layout_cache or args.prepare):
        parser.error("--image-check requires --layout-cache and --output")
    if args.prepare and not args.layout_assets:
        parser.error("--prepare requires --layout-assets")
    if args.layout_assets and not args.layout_cache:
        parser.error("--layout-assets requires --layout-cache")
    layout = LayoutReader(args.layout_cache, args.layout_assets) if args.layout_cache else None
    analyze(
        args.root,
        args.report,
        args.rights,
        args.output,
        args.catalog,
        layout=layout,
        prepare=args.prepare,
        native_semantics=args.native_semantics,
        image_check=args.image_check,
    )
