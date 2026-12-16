"""Prepare a local, project-wide historical reference table for review. Never approve automatically."""

import argparse
from datetime import date, datetime
from pathlib import Path
from uuid import uuid5

from pydantic import TypeAdapter

from contracts.snapshot import Hosts, Snapshot, validate
from extraction.pipeline import save
from ingestion.golden import Corpus, check_gold, read_gold
from ingestion.local_importer import Rights
from ingestion.registry import Publication, Registry
from schemas import Deposit, EstimateSet, Evidence, load_config
from storage.approval import approved_copy
from storage.repository import Repository
from validation.selection import Version
from validation.units import UnitNormalizer


def prepare(
    root: Path,
    directory: Path,
    rights: Path,
    key: str,
    page: int,
    table: str,
    effective: date,
    as_of: datetime,
) -> Snapshot:
    folder = Path("tests/fixtures/golden")
    corpus = Corpus.model_validate_json((folder / "split.json").read_bytes())
    (item,) = [
        x
        for x in corpus.documents
        if x.key == key and x.split == "development" and x.status == "ANNOTATED"
    ]
    if not item.published_at or not item.sha256 or effective > item.published_at.date():
        raise ValueError("Unverified publication date or hash")
    (t,) = [x for x in read_gold(item, folder).tables if x.page == page and x.table == table]
    if t.cutoff is not None or not t.deposit_scope.endswith("/ all deposits"):
        raise ValueError("Only project aggregate tables without a single published cutoff")
    repo = Repository(root)
    s = repo.load()
    if as_of < s.as_of:
        raise ValueError("Cutoff regression")
    s.as_of = as_of
    (project,) = [p for p in s.projects if p.project_id == t.project_id]
    permissions = TypeAdapter(dict[str, Rights]).validate_json(rights.read_bytes())
    event = Registry(root).register(
        directory,
        key + ".pdf",
        Publication(
            provider="issuer",
            event_key=key,
            title=item.title,
            source_url=item.url,
            published_at=item.published_at,
            rights=permissions[key],
        ),
        expected_sha256=item.sha256,
    )
    doc = event.document.document_id
    estimate_id = uuid5(doc, f"{t.page}/{t.table}/{t.scenario}")
    deposit_id = uuid5(project.project_id, t.deposit_scope)
    if any(v.estimate.estimate_set_id == estimate_id for v in s.versions):
        raise ValueError("Estimate already present")
    ref = Evidence(
        evidence_id=uuid5(estimate_id, "scope"),
        document_id=doc,
        page_number=page,
        table_id=t.table,
        row_label="TOTAL",
        column_header="Category",
        field_name="deposit_scope",
        raw_value=project.project_name,
        extraction_method="MANUAL",
        extraction_version="W6.5",
    )
    s.evidence.append(ref)
    s.deposits.append(
        Deposit(
            deposit_id=deposit_id,
            deposit_name=t.deposit_scope,
            geology_type="UNKNOWN",
            classification_status="UNKNOWN",
            extraction_mechanism="UNKNOWN",
            evidence_ids=[ref.evidence_id],
        )
    )
    s.hosts.append(
        Hosts(project_id=t.project_id, deposit_id=deposit_id, evidence_ids=[ref.evidence_id])
    )
    if event not in s.events:
        s.events.append(event)
    estimate = EstimateSet(
        estimate_set_id=estimate_id,
        deposit_id=deposit_id,
        document_id=doc,
        resource_domain_id=t.deposit_scope,
        effective_date=effective,
        published_at=item.published_at,
        scenario_id=t.scenario,
        is_primary_scenario=True,
        estimate_status="ACTIVE",
        validation_status="VALIDATED",
    )
    v = Version(
        estimate=estimate, table_type="MINERAL_RESOURCE", coverage=[t.deposit_scope], rows=[]
    )
    for row, proof in check_gold(
        Corpus(documents=[item]), folder, UnitNormalizer(load_config().domain)
    ):
        if row.estimate_set_id != estimate_id:
            continue
        if {e.field_name for e in proof} != {"tonnage_mt", "treo_ppm", "contained_treo_kt"}:
            raise ValueError("Outside selected three-field review scope")
        row.validation_status = "VALIDATED"
        v.rows.append(row)
        s.evidence.extend(proof)
    if len(v.rows) != len(t.rows):
        raise ValueError("Partial table")
    s.versions.append(v)
    s.historical_only.append(estimate_id)
    validate(approved_copy(s), root)
    return s


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["live"], required=True)
    for name, kind in (
        ("directory", Path),
        ("rights", Path),
        ("root", Path),
        ("output", Path),
        ("key", str),
        ("page", int),
        ("table", str),
        ("effective", date.fromisoformat),
        ("as-of", datetime.fromisoformat),
    ):
        parser.add_argument("--" + name, type=kind, required=True)
    a = parser.parse_args()
    result = prepare(a.root, a.directory, a.rights, a.key, a.page, a.table, a.effective, a.as_of)
    a.output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    save(a.output, result.model_dump(mode="json"))
    print(result.digest)
