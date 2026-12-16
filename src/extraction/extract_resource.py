"""Single-source layout replay. No database promotion, external mode only by explicit CLI opt-in."""

import argparse
import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid5

from pydantic import Field, PositiveInt, ValidationError
from pypdf import PdfReader

from ingestion.intake import read_json
from ingestion.registry import Receipt, Registry
from schemas import load_config
from schemas._base import StrictModel, Text
from validation.review_queue import Review, ReviewQueue
from validation.units import UnitNormalizer

from .llm_mapper import Context, Record, from_table
from .llm_provider import Candidate, Provider
from .ocr_router import Word
from .pipeline import approved_pdf, load_layout, load_ocr, save
from .source_rows import ocr_rows
from .table_parser import Page, rebuild
from .workflow import Outcome, Workflow


class Job(StrictModel):
    occurrence_id: UUID
    context: Context
    page_number: PositiveInt
    table_id: Text
    row: int = Field(ge=0)


class Correction(StrictModel):
    reason: Text
    candidate: Candidate


def read_pages(
    registry: Registry, receipt: Receipt, run: Path
) -> tuple[tuple[Page, ...], dict[int, tuple[Word, ...]]]:
    digest = receipt.document.sha256
    data = approved_pdf(registry.raw, digest, receipt.publication.rights, digest)
    pages = load_layout(run / digest, digest, len(PdfReader(BytesIO(data), strict=True).pages))
    return pages, load_ocr(run / digest, digest)


def route_pages(
    runner: Workflow, receipt: Receipt, pages: tuple[Page, ...], ocr: dict[int, tuple[Word, ...]]
) -> dict[int, str]:
    """Optional document-wide Stage 1. Fail closed on rights; retain uncertain content."""
    try:
        runner.provider.authorize(receipt)
    except PermissionError:
        return {p.number: "LICENSE_RESTRICTED" for p in pages}
    statuses = {}
    for page in pages:
        text = "\n".join([page.text, *(w.text for w in ocr.get(page.number, ()))])
        if not text.strip():
            status = "REPARSE_OR_OCR"
        else:
            try:
                status = "KEEP" if runner.provider.route(receipt, text).keep else "SKIPPED"
            except ValidationError:
                status = "KEEP"
            except FileNotFoundError:
                raise
            except Exception:
                if runner.provider.mode == "mock":
                    raise
                status = "PROVIDER_ERROR"
        statuses[page.number] = status
        if status in ("REPARSE_OR_OCR", "PROVIDER_ERROR"):
            runner.queue.append(
                Review(
                    review_id=uuid5(receipt.occurrence_id, f"route/{page.number}/{status}"),
                    document_id=receipt.document.document_id,
                    occurrence_id=receipt.occurrence_id,
                    source_hash=receipt.document.sha256,
                    page_number=page.number,
                    field_name="page",
                    original_value=None,
                    error_code=status,
                    review_reason="Page routing failed",
                ),
                expected=0,
            )
    return statuses


def run_job(
    job: Job, registry: Registry, run: Path, runner: Workflow, correction: Correction | None = None
) -> Outcome:
    receipt = registry.get(job.occurrence_id)
    doc = receipt.document
    try:
        if (
            job.context.estimate.document_id != doc.document_id
            or job.context.estimate.published_at != doc.published_at
        ):
            raise ValueError("SOURCE_CONFLICT")
        pages, ocr = read_pages(registry, receipt, run)
        words = ocr.get(job.page_number, ())
        page = pages[job.page_number - 1]
        if job.table_id == "OCR":
            (row,) = [r for r in ocr_rows(words) if r.index == job.row]
            record = Record(
                sha256=doc.sha256,
                context=job.context,
                page_number=page.number,
                table_id=job.table_id,
                row=job.row,
                label=row.label,
                cells=row.cells,
            )
        else:
            (table,) = [
                t
                for group in rebuild(pages)
                for t in group
                if t.page == page.number and t.ref == job.table_id
            ]
            record = from_table(table, job.row, job.context, doc.sha256)
            record.notes.extend(
                b.text for b in page.blocks if b.label == "footnote" and b.text not in record.notes
            )
    except (ValueError, KeyError, IndexError, OSError) as exc:
        digest = sha256(job.model_dump_json().encode()).hexdigest()
        code = (
            "LICENSE_RESTRICTED"
            if isinstance(exc, PermissionError)
            else "SOURCE_CONFLICT"
            if str(exc) == "SOURCE_CONFLICT"
            else "REPARSE_OR_OCR"
        )
        runner.queue.append(
            Review(
                review_id=uuid5(doc.document_id, digest),
                document_id=doc.document_id,
                occurrence_id=receipt.occurrence_id,
                source_hash=digest,
                page_number=job.page_number,
                field_name="source",
                original_value=None,
                error_code=code,
                review_reason="Unable to bind source",
            ),
            expected=0,
        )
        return Outcome(status="REVIEW_REQUIRED")
    if correction:
        result = runner.reimport(receipt, record, correction.candidate, correction.reason)
        return Outcome(status="VALIDATED" if result else "REVIEW_REQUIRED", result=result)
    return runner.process(receipt, record, "\n".join([page.text, *(w.text for w in words)]))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    for arg in ("registry", "run", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--job", type=Path)
    target.add_argument("--route-document", type=UUID, metavar="OCCURRENCE_ID")
    parser.add_argument("--mode", choices=["mock", "live"], default="mock")
    parser.add_argument("--correction", type=Path)
    parser.add_argument("--fixtures", type=Path)
    parser.add_argument("--escalation-model")
    args = parser.parse_args(argv)
    if args.mode == "live" and (args.fixtures or args.correction):
        parser.error("Fixtures and corrections run locally")
    if args.output.exists():
        parser.error("Use a fresh private output path")
    cfg = load_config()
    settings = cfg.llm.llm
    if args.fixtures:
        settings.offline.fixtures_path = str(args.fixtures)
    if args.escalation_model:
        settings.escalation.model = args.escalation_model
    runner = Workflow(
        Provider(settings, mode=args.mode),
        UnitNormalizer(cfg.domain),
        ReviewQueue(Path(settings.policy.review_queue)),
    )
    registry = Registry(args.registry)
    if args.route_document:
        if args.correction:
            parser.error("A correction requires a job")
        receipt = registry.get(args.route_document)
        pages, ocr = read_pages(registry, receipt, args.run)
        statuses = route_pages(runner, receipt, pages, ocr)
        args.output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        save(args.output, dict(mode=args.mode, document=receipt.document.sha256, pages=statuses))
        return
    job = Job.model_validate_json(json.dumps(read_json(args.job)))
    edit = (
        Correction.model_validate_json(json.dumps(read_json(args.correction)))
        if args.correction
        else None
    )
    outcome = run_job(job, registry, args.run, runner, edit)
    args.output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    save(
        args.output,
        dict(
            mode="manual" if edit else args.mode,
            job=job.model_dump(mode="json"),
            **outcome.model_dump(mode="json"),
        ),
    )
    print(outcome.status)


if __name__ == "__main__":
    main()
