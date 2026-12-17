"""Manifest-driven, isolated publication units. No manual approval or network fallback."""

import json
import re
from dataclasses import asdict
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal, TypeVar
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import Field, ValidationError

from contracts.snapshot import Snapshot, validate
from extraction.discovery import RowFailures, discover
from extraction.extract_resource import read_pages
from extraction.llm_mapper import Context
from extraction.llm_provider import Provider
from extraction.native_scope import NativeIndex, compact, contains
from extraction.pipeline import save
from extraction.publication_readings import bound_evidence
from ingestion.intake import LocalEntry, read_json
from ingestion.registry import Receipt, Registry
from schemas import EstimateSet, load_config
from schemas._base import StrictModel, Text
from schemas.scalars import Basket, Nonnegative
from storage.pilot import replay
from storage.repository import Repository
from validation.review_queue import Review
from validation.units import UnitNormalizer

from .pipeline import Recipe, parse, run_pipeline


class Source(StrictModel):
    entry: LocalEntry
    company_id: UUID
    project_id: UUID | None = None
    deposit_id: UUID | None = None
    effective_date: date
    resource_domain_id: Text
    scenario_id: Text
    is_primary_scenario: bool
    oxide_basis: Text
    coverage: list[Text] | None = Field(default=None, min_length=1)
    cutoff_value: Nonnegative | None = None
    cutoff_unit: Text | None = None
    cutoff_basis: Text | None = None
    supersedes_id: UUID | None = None
    mreo_definition: Basket | None = None
    same_sample_basis: bool = False
    historical_only: bool = False


class Manifest(StrictModel):
    base: Snapshot | None = None
    # Parse each source independently so a bad entry cannot cancel other companies.
    documents: list[object] = Field(min_length=1)


T = TypeVar("T", bound=StrictModel)


def extend_catalog(current: Snapshot, catalog: Snapshot) -> Snapshot:
    """Append new entities and their evidence without replacing formal versions or GIS."""
    if current.as_of != catalog.as_of:
        raise ValueError("CATALOG_CUTOFF_MISMATCH")

    def append(items: list[T], additions: list[T], *keys: str) -> None:
        def identity(value: T) -> tuple[object, ...]:
            return tuple(getattr(value, k) for k in keys)

        existing = {identity(value): value for value in items}
        for item in additions:
            key = identity(item)
            if key not in existing:
                existing[key] = item
                items.append(item)
            elif existing[key] != item:
                raise ValueError("CATALOG_CONFLICT")

    s = current.model_copy(deep=True)
    append(s.companies, catalog.companies, "company_id")
    append(s.projects, catalog.projects, "project_id")
    append(s.deposits, catalog.deposits, "deposit_id")
    append(s.owns, catalog.owns, "company_id", "project_id", "valid_from")
    append(s.hosts, catalog.hosts, "project_id", "deposit_id")
    append(s.events, catalog.events, "occurrence_id")
    append(s.evidence, catalog.evidence, "evidence_id")
    return s


def spatial_base(base: Snapshot, gis: Snapshot) -> Snapshot:
    if base.as_of != gis.as_of:
        raise ValueError("GIS_CUTOFF_MISMATCH")
    s = base.model_copy(deep=True)
    catalog = {p.project_id: p for p in s.projects}
    for p in gis.projects:
        if p.project_id in catalog:
            old = catalog[p.project_id]
            if (old.state, old.project_name) != (p.state, p.project_name):
                raise ValueError("GIS_PROJECT_CONFLICT")
        else:
            s.projects.append(p)
    if any(t.project_id not in {p.project_id for p in gis.projects} for t in s.covers):
        raise ValueError("GIS_SCOPE_REGRESSION")
    s.tenements = gis.tenements
    s.infrastructure = gis.infrastructure
    s.covers = gis.covers
    s.sources.update(gis.sources)
    s.coverage = []
    return s


def resolve(base: Snapshot, source: Source, receipt: Receipt) -> Context:
    doc = receipt.document
    if not source.is_primary_scenario:
        raise ValueError("NON_PRIMARY_SCENARIO")
    if source.effective_date > doc.published_at.date() or doc.published_at > base.as_of:
        raise ValueError("SOURCE_DATE_CONFLICT")
    owned = {
        o.project_id
        for o in base.owns
        if o.company_id == source.company_id and o.active(source.effective_date)
    }
    pairs = [
        (p, d)
        for p in base.projects
        if p.project_id in owned and source.project_id in (None, p.project_id)
        for h in base.hosts
        if h.project_id == p.project_id
        for d in base.deposits
        if h.deposit_id == d.deposit_id and source.deposit_id in (None, d.deposit_id)
    ]
    if len(pairs) != 1 or not any(c.company_id == source.company_id for c in base.companies):
        raise ValueError("UNRESOLVED_SCOPE")
    project, deposit = pairs[0]
    identity = json.dumps([str(deposit.deposit_id), source.resource_domain_id, source.scenario_id])
    estimate = EstimateSet(
        estimate_set_id=uuid5(doc.document_id, identity),
        deposit_id=deposit.deposit_id,
        document_id=doc.document_id,
        resource_domain_id=source.resource_domain_id,
        effective_date=source.effective_date,
        published_at=doc.published_at,
        scenario_id=source.scenario_id,
        is_primary_scenario=source.is_primary_scenario,
        estimate_status="ACTIVE",
        supersedes_id=source.supersedes_id,
        cutoff_value=source.cutoff_value,
        cutoff_unit=source.cutoff_unit,
        cutoff_basis=source.cutoff_basis,
    )
    context = Context(
        project=project.project_name,
        deposit=deposit.deposit_name,
        estimate=estimate,
        table_type="MINERAL_RESOURCE",
        oxide_basis=source.oxide_basis,
        mreo_definition=source.mreo_definition,
        same_sample_basis=source.same_sample_basis,
    )
    _ = context.cutoff
    return context


def run_batch(
    repo: Repository,
    manifest: Path,
    directory: Path,
    run: Path,
    output: Path,
    *,
    mode: Literal["mock", "live"] = "mock",
    assets: Path | None = None,
    fixtures: Path | None = None,
    gis_root: Path | None = None,
    schedules: Path | None = None,
    escalation: str | None = None,
    model: str | None = None,
) -> dict[str, list[dict[str, object]]]:
    if mode == "mock" and model:
        raise ValueError("Select live mode for model overrides")
    if mode == "live" and fixtures:
        raise ValueError("Live mode forbids mock fixtures")
    if bool(gis_root) != bool(schedules):
        raise ValueError("Supply both GIS root and schedules")
    batch = Manifest.model_validate_json(json.dumps(read_json(manifest)))
    base = batch.base
    if repo.path.exists():
        current = repo.load()
        base = extend_catalog(current, base) if base else current
    if base is None:
        raise ValueError("Initial catalog required")
    if gis_root and schedules:
        base = spatial_base(base, replay(gis_root, schedules))
    validate(base, repo.root)
    registry = Registry(repo.root)
    provider = Provider(load_config().llm.llm, mode=mode)
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    results: list[dict[str, object]] = []
    completed: set[str] = set()
    for index, raw in enumerate(batch.documents):
        key = sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()
        item: dict[str, object] = dict(index=index, input_hash=key)
        results.append(item)
        receipt = None
        try:
            source = Source.model_validate_json(json.dumps(raw))
            item["company_id"] = str(source.company_id)
            entry = source.entry
            receipt = registry.register(
                directory, entry.filename, entry.publication, expected_sha256=entry.sha256
            )
            item["occurrence_id"] = str(receipt.occurrence_id)
            receipt.publication.rights.require_local()
            ctx = resolve(base, source, receipt)
            eid = ctx.estimate.estimate_set_id
            item["estimate_id"] = str(eid)
            digest = receipt.document.sha256
            binding = f"batch/{eid}"
            if key in completed:
                item["status"] = "DUPLICATE"
                continue
            if any(v.estimate.estimate_set_id == eid for v in base.versions):
                if base.sources.get(binding) != key:
                    raise ValueError("ESTIMATE_CONFLICT")
                item["status"] = "DUPLICATE"
                continue
            parse(registry, receipt.occurrence_id, run, assets)
            native = NativeIndex.read(registry, receipt)
            item.update(native_pages=len(native.pages), native_candidates=len(native.rows))
            layout = read_pages(registry, receipt, run)
            jobs = discover(
                receipt,
                ctx,
                *layout,
                native_index=native if mode == "live" else None,
                catalog=base,
            )
            if mode == "live" and not any(
                c.company_id == source.company_id
                and contains(compact(native.pages[jobs[0].page_number]), c.company_name)
                for c in base.companies
            ):
                raise ValueError("PDF_SCOPE_UNCONFIRMED")
            item["jobs"] = len(jobs)
            if mode == "live":
                pairs = bound_evidence(
                    digest, native, *layout, jobs, UnitNormalizer(load_config().domain)
                )
                record = dict(
                    document_sha256=digest,
                    estimate_set_id=str(eid),
                    rows=[asdict(g) for _, g in pairs],
                )
                encoded = json.dumps(record, default=str, allow_nan=False, sort_keys=True)
                proof = output / (sha256(encoded.encode()).hexdigest() + ".disclosures.json")
                if not proof.exists():
                    save(proof, json.loads(encoded))
                elif read_json(proof) != json.loads(encoded):
                    raise ValueError("DISCLOSURE_CONFLICT")
                item.update(disclosures=str(proof), levels=[g.level for _, g in pairs])
                if any(g.level == "D" for _, g in pairs):
                    raise ValueError("SEMANTIC_DISCLOSURE_CONFLICT")
                if any(g.mass_status == "NOT_REPORTED" for _, g in pairs):
                    if any(
                        g.level not in {"A", "B"} and g.reasons != ("OUTSIDE_DETAIL_SCOPE",)
                        for _, g in pairs
                    ):
                        raise ValueError("SEMANTIC_DISCLOSURE_CONFLICT")
                    item["status"] = "RESEARCH_ONLY"
                    completed.add(key)
                    continue
            provider.authorize(receipt)
            seed = base.model_copy(deep=True)
            seed.coverage = []
            seed.sources[binding] = key
            seed.sources[f"issuer/{eid}"] = str(source.company_id)
            recipe = Recipe(
                entry=entry.model_copy(update={"sha256": digest}),
                base=seed,
                jobs=jobs,
                coverage=source.coverage or [source.resource_domain_id],
                historical_only=source.historical_only,
            )
            settings = json.dumps([mode, model, escalation])
            folder = output / sha256((settings + recipe.model_dump_json()).encode()).hexdigest()
            folder.mkdir(mode=0o700, exist_ok=True)
            path = folder / "recipe.json"
            if not path.exists():
                save(path, recipe.model_dump(mode="json"))
            elif Recipe.model_validate_json(path.read_bytes()) != recipe:
                raise ValueError("RECIPE_CONFLICT")
            item["recipe"] = str(path)
            replay_dir = fixtures / digest if fixtures else None
            candidate = run_pipeline(
                repo,
                path,
                directory,
                run,
                folder / "candidate.json",
                assets,
                replay_dir,
                mode=mode,
                escalation=escalation,
                model=model,
            )
            item["candidate_hash"] = candidate.digest
            if mode == "live":
                graph = repo.publish_verified(candidate, run)
                item["graph_counts"] = list(graph.counts)
                base = repo.load()
                item.update(status="PUBLISHED", snapshot_id=str(base.snapshot_id))
            else:
                item["status"] = "VALIDATED"
            completed.add(key)
        except Exception as exc:
            # Do not leak provider payloads, source text, credentials or validation inputs.
            code = str(exc).split(":")[0]
            if isinstance(exc, ValidationError):
                code = "INVALID_INPUT"
            elif not re.fullmatch("[A-Z][A-Z0-9_]{1,64}", code):
                code = type(exc).__name__
            item.update(status="QUARANTINED", reason=code)
            if isinstance(exc, RowFailures):
                item["row_failures"] = [
                    dict(page=j.page_number, table=j.table_id, row=j.row, reason=reason)
                    for j, reason in exc.failures
                ]
            repo.queue.append(
                Review(
                    review_id=uuid5(NAMESPACE_URL, "batch/" + key + "/" + code),
                    document_id=receipt.document.document_id
                    if receipt
                    else uuid5(NAMESPACE_URL, key),
                    occurrence_id=receipt.occurrence_id if receipt else None,
                    source_hash=key,
                    page_number=None,
                    field_name="batch",
                    original_value=None,
                    error_code=code,
                    review_reason="Batch source isolated",
                ),
                expected=0,
            )
    report = {"results": results}
    with NamedTemporaryFile(mode="w", dir=output, delete=False) as f:
        json.dump(report, f, indent=2)
    Path(f.name).replace(output / "results.json")
    return report
