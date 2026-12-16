"""Automatic publication requires independent native PDF text and a complete layout replay."""

import re
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader

from contracts.snapshot import Snapshot, config
from ingestion.registry import Registry
from validation.selection import Version
from validation.units import UnitNormalizer

from .discovery import discover
from .extract_resource import read_pages
from .llm_mapper import Context, _category, from_table, validate_row
from .llm_provider import Candidate, Provider
from .pipeline import approved_pdf
from .source_rows import literal_values
from .table_parser import rebuild


def compact(text: str) -> str:
    return " ".join(text.casefold().split())


def contains(text: str, term: str) -> bool:
    return bool(re.search(r"(?<!\w)" + re.escape(compact(term)) + r"(?!\w)", text))


def corroborate(s: Snapshot, v: Version, root: Path, run: Path) -> None:
    """Reconstruct all numeric fields without asking the model to check itself."""
    est = v.estimate
    (event,) = [
        e
        for e in s.events
        if e.document.document_id == est.document_id
        and e.publication.published_at == est.published_at
    ]
    Provider(config().llm.llm, mode="live").authorize(event)
    if (
        not v.rows
        or not est.is_primary_scenario
        or est.estimate_status != "ACTIVE"
        or est.effective_date > est.published_at.date()
        or v.tonnage_increments_mt
        or not any(row.row_type in {"DETAIL", "COMBINED_CATEGORY"} for row in v.rows)
    ):
        raise ValueError("INCOMPLETE_ESTIMATE")
    (deposit,) = [d for d in s.deposits if d.deposit_id == est.deposit_id]
    (host,) = [h for h in s.hosts if h.deposit_id == est.deposit_id]
    (project,) = [p for p in s.projects if p.project_id == host.project_id]
    owners = {
        o.company_id
        for o in s.owns
        if o.project_id == host.project_id and o.active(est.effective_date)
    }
    issuer = s.sources.get(f"issuer/{est.estimate_set_id}")
    issuers = [c for c in s.companies if c.company_id in owners and str(c.company_id) == issuer]
    if sum(other.estimate.document_id == est.document_id for other in s.versions) != 1:
        raise ValueError("SOURCE_ALREADY_ASSIGNED")
    ctx = Context(
        project=project.project_name,
        deposit=deposit.deposit_name,
        estimate=est,
        table_type="MINERAL_RESOURCE",
        oxide_basis=v.rows[0].oxide_basis,
        mreo_definition=v.rows[0].mreo_definition,
        same_sample_basis=True,
    )
    registry = Registry(root)
    digest = event.document.sha256
    for name in ("layout", "ocr"):
        if (
            s.sources.get(f"{digest}/{name}")
            != sha256((run / digest / f"{name}.json").read_bytes()).hexdigest()
        ):
            raise ValueError("LAYOUT_DIGEST_MISMATCH")
    pages, words = read_pages(registry, event, run)
    jobs = discover(event, ctx, pages, words)
    pdf = PdfReader(
        BytesIO(approved_pdf(registry.raw, digest, event.publication.rights, digest)), strict=True
    )
    tables = {(t.page, t.ref): t for group in rebuild(pages) for t in group}
    proofs = {p.evidence_id: p for p in s.evidence}
    units = UnitNormalizer(config().domain)
    texts = {n: compact(pdf.pages[n - 1].extract_text()) for n in {job.page_number for job in jobs}}
    title = texts[jobs[0].page_number]
    date = est.effective_date
    if (
        not contains(title, ctx.project)
        or not contains(title, ctx.deposit)
        or not any(contains(title, c.company_name) for c in issuers)
        or not any(
            contains(title, d)
            for d in [date.isoformat(), f"{date.day} {date:%B %Y}", date.strftime("%d/%m/%Y")]
        )
        or not re.search(r"\bmineral resources?\b", title)
        or any(
            re.search(r"\b(?:ore reserves?|exploration target)\b", text) for text in texts.values()
        )
        or (ctx.cutoff is not None and not contains(title, ctx.cutoff))
        or (ctx.cutoff is None and re.search(r"\bcut[ -]?off\b", title))
    ):
        raise ValueError("PDF_SCOPE_UNCONFIRMED")
    for job, row in zip(jobs, v.rows, strict=True):
        if job.table_id == "OCR" or row.contained_treo_kt is None:
            raise ValueError("INDEPENDENT_CHECK_UNAVAILABLE")
        table = tables[job.page_number, job.table_id]
        record = from_table(table, job.row, ctx, digest)
        fields = literal_values(record.cells, ctx.oxide_basis)
        header = " ".join(f.header for f in fields)
        line = " ".join([record.label, *(f.value for f in fields)])
        text = texts[job.page_number]
        if not re.search(r"(?<!\w)" + re.escape(compact(line)) + r"(?![\w.,%])", text) or not (
            contains(text, header) or contains(title, header)
        ):
            raise ValueError("PDF_ROW_MISMATCH")
        models = {proofs[key].model_id for key in row.evidence_ids}
        (model,) = models
        if not model or model == "mock" or _category(record.label) != row.category:
            raise ValueError("UNVERIFIED_EXTRACTION")
        literal = Candidate(
            project=ctx.project,
            deposit=ctx.deposit,
            scenario=est.scenario_id,
            cutoff=ctx.cutoff,
            table_type=ctx.table_type,
            category=row.category,
            values=fields,
        )
        check = validate_row(record, literal, units, model=model)
        expected = check.resource.model_copy(
            update=dict(validation_status="APPROVED", evidence_ids=row.evidence_ids)
        )
        if (
            row != expected
            or check.mass_status != "PASS"
            or check.missing != s.missing.get(row.resource_id)
            or {e.evidence_id: e for e in check.evidence}
            != {i: proofs[i] for i in row.evidence_ids}
        ):
            raise ValueError("INDEPENDENT_CHECK_FAILED")
