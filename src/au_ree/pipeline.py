"""Local, resumable PDF to validated candidate. Publication independently checks the PDF."""

import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import UUID

from pydantic import Field
from pypdf import PdfReader

from contracts.snapshot import Snapshot, validate
from extraction.docling_parser import DoclingParser, PaddleReader, include_images
from extraction.extract_resource import Job, read_pages, run_job
from extraction.llm_provider import Provider
from extraction.ocr_router import apply_ocr, reasons
from extraction.pipeline import approved_pdf, bind, save, store_layout, store_ocr
from extraction.workflow import Workflow
from ingestion.intake import LocalEntry, read_json
from ingestion.registry import Registry
from schemas import load_config
from schemas._base import StrictModel, Text
from storage.approval import approved_copy
from storage.repository import Repository
from validation.selection import Version
from validation.units import UnitNormalizer


class Recipe(StrictModel):
    entry: LocalEntry
    base: Snapshot
    jobs: list[Job] = Field(min_length=1)
    coverage: list[Text] = Field(min_length=1)
    historical_only: bool = False


def parse(
    registry: Registry, occurrence: UUID, run: Path, assets: Path | None
) -> Literal["REPLAY", "PARSED"]:
    receipt = registry.get(occurrence)
    digest = receipt.document.sha256
    target = run / digest
    if target.exists():
        read_pages(registry, receipt, run)
        return "REPLAY"
    if not assets:
        raise ValueError("Provide a verified layout cache or local --assets")
    data = approved_pdf(registry.raw, digest, receipt.publication.rights, digest)
    count = len(PdfReader(BytesIO(data), strict=True).pages)
    export = DoclingParser(assets).convert(data)
    pages = include_images(data, bind(export, digest, count))
    run.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=run) as temp:
        folder = Path(temp) / digest
        store_layout(folder, export, digest, count)
        words = {}
        if any(reasons(p) for p in pages):
            ocr = PaddleReader(assets)
            words = apply_ocr(pages, lambda n: ocr.read(data, n))
        store_ocr(folder, digest, words)
        read_pages(registry, receipt, Path(temp))
        folder.rename(target)
    return "PARSED"


def run_pipeline(
    repo: Repository,
    recipe_path: Path,
    directory: Path,
    run: Path,
    output: Path,
    assets: Path | None = None,
    fixtures: Path | None = None,
    *,
    mode: Literal["mock", "live"] = "mock",
    escalation: str | None = None,
    model: str | None = None,
) -> Snapshot:
    recipe = Recipe.model_validate_json(json.dumps(read_json(recipe_path)))
    registry = Registry(repo.root)
    entry = recipe.entry
    receipt = registry.register(
        directory, entry.filename, entry.publication, expected_sha256=entry.sha256
    )
    stage = parse(registry, receipt.occurrence_id, run, assets)
    s = recipe.base.model_copy(deep=True)
    if receipt not in s.events:
        s.events.append(receipt)
    cfg = load_config()
    if mode == "live" and fixtures:
        raise ValueError("Live mode forbids mock fixtures")
    if model:
        if mode != "live" or not model.strip() or model == "mock":
            raise ValueError("INVALID_LIVE_MODEL")
        cfg.llm.llm.routing.model = cfg.llm.llm.extraction.model = model
    if escalation:
        cfg.llm.llm.escalation.model = escalation
    if fixtures:
        cfg.llm.llm.offline.fixtures_path = str(fixtures)
    workflow = Workflow(Provider(cfg.llm.llm, mode=mode), UnitNormalizer(cfg.domain), repo.queue)
    ctx = recipe.jobs[0].context
    est = ctx.estimate.model_copy(deep=True)
    if ctx.table_type != "MINERAL_RESOURCE" or not any(
        p.project_name == ctx.project
        and p.project_id == h.project_id
        and h.deposit_id == est.deposit_id == d.deposit_id
        and d.deposit_name == ctx.deposit
        for p in s.projects
        for h in s.hosts
        for d in s.deposits
    ):
        raise ValueError("Unresolved project or deposit")
    est.validation_status = "VALIDATED"
    v = Version(estimate=est, table_type="MINERAL_RESOURCE", coverage=recipe.coverage, rows=[])
    for job in recipe.jobs:
        if job.occurrence_id != receipt.occurrence_id or job.context != ctx:
            raise ValueError("One registered publication and estimate per recipe")
        outcome = run_job(job, registry, run, workflow)
        if not outcome.result or outcome.status != "VALIDATED":
            raise ValueError(outcome.status)
        result = outcome.result
        v.rows.append(result.resource)
        s.evidence.extend(result.evidence)
        s.missing[result.resource.resource_id] = result.missing
    s.versions.append(v)
    if recipe.historical_only:
        s.historical_only.append(est.estimate_set_id)
    folder = run / receipt.document.sha256
    for name in ("layout", "ocr"):
        s.sources[f"{receipt.document.sha256}/{name}"] = sha256(
            (folder / f"{name}.json").read_bytes()
        ).hexdigest()
    validate(approved_copy(s), repo.root)
    output.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    if output.exists():
        if Snapshot.model_validate_json(output.read_bytes()).digest != s.digest:
            raise ValueError("Candidate changed, use a fresh output")
    else:
        save(output, s.model_dump(mode="json"))
    log = repo.root / "review" / "pipeline.jsonl"
    log.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    with log.open("a") as f:
        f.write(
            json.dumps(
                dict(
                    source=receipt.document.sha256,
                    recipe=sha256(recipe_path.read_bytes()).hexdigest(),
                    layout=stage,
                    mode=mode,
                    model=cfg.llm.llm.extraction.model if mode == "live" else "mock",
                    candidate=s.digest,
                    status="VALIDATED",
                )
            )
            + "\n"
        )
    return s
