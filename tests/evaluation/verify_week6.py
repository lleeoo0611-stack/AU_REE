"""Local W2 development replay. Never approve gold rows or modify the production repository."""

import argparse
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid5

from pydantic import TypeAdapter

from ingestion.golden import Corpus, check_gold, read_gold
from ingestion.local_importer import Rights
from ingestion.registry import Publication, Registry
from schemas import EstimateSet, load_config
from storage.repository import Repository
from storage.snapshot import Snapshot, verify_row
from validation.selection import Version
from validation.units import UnitNormalizer


def verify(directory: Path, rights: Path, root: Path) -> None:
    auth = TypeAdapter(dict[str, Rights]).validate_json(rights.read_bytes())
    folder = Path("tests/fixtures/golden")
    corpus = Corpus.model_validate_json((folder / "split.json").read_bytes())
    units = UnitNormalizer(load_config().domain)
    registry = Registry(root)
    tables = {}
    for item in corpus.documents:
        if item.status != "ANNOTATED":
            continue
        if item.split != "development" or not item.published_at:
            raise ValueError("Requires dated development annotation")
        event = registry.register(
            directory,
            item.key + ".pdf",
            Publication(
                provider="local",
                event_key=item.key,
                title=item.title,
                source_url=item.url,
                published_at=item.published_at,
                rights=auth[item.key],
            ),
            expected_sha256=item.sha256,
        )
        for t in read_gold(item, folder).tables:
            key = uuid5(event.document.document_id, f"{t.page}/{t.table}/{t.scenario}")
            tables[key] = (event, t)
    at = max(e.publication.published_at for e, _ in tables.values())
    repo = Repository(root)
    repo.publish(Snapshot(as_of=at))
    expected = set()
    counts = Counter()
    for row, proof in check_gold(corpus, folder, units):
        event, t = tables[row.estimate_set_id]
        doc = event.document
        verify_row(row, doc.document_id, {e.evidence_id: e for e in proof}, units)
        # A pending envelope uses publication day only as a test cutoff. It cannot be promoted.
        estimate = EstimateSet(
            estimate_set_id=row.estimate_set_id,
            deposit_id=uuid5(t.project_id, t.deposit_scope),
            document_id=doc.document_id,
            resource_domain_id=t.deposit_scope,
            effective_date=doc.published_at.date(),
            published_at=doc.published_at,
            scenario_id=t.scenario,
            estimate_status="ACTIVE",
        )
        batch = Snapshot(
            as_of=at,
            events=[event],
            versions=[
                Version(
                    estimate=estimate,
                    coverage=[t.deposit_scope],
                    table_type="MINERAL_RESOURCE",
                    rows=[row],
                )
            ],
            evidence=proof,
        )
        if row.validation_status != "PENDING":
            raise ValueError("Unexpected gold approval")
        try:
            repo.publish(batch)
        except ValueError as exc:
            if str(exc) != "UNAPPROVED_ESTIMATE":
                raise
        else:
            raise RuntimeError("Pending resource admitted")
        expected.add(row.resource_id)
        counts[event.occurrence_id] += 1
    report = repo.audit(frozenset(expected))
    if not counts or report.admitted_failures or report.resources:
        raise RuntimeError("KPI-07 gate failed")
    print(len(counts), "documents,", len(expected), "pending rows,", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["live"], required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--rights", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        verify(args.directory, args.rights, Path(tmp))
