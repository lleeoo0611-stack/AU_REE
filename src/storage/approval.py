"""Local human decisions. Only the latest decision for the exact estimate may promote it."""

import json
import os
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, TypeAdapter

from contracts.snapshot import Snapshot
from schemas import EstimateSet, MineralResource
from schemas._base import StrictModel, Text
from validation.selection import Version

Choice = Literal["APPROVED", "REJECTED"]


class ReviewDecision(StrictModel):
    decision_id: UUID
    estimate_set_id: UUID
    resources: dict[UUID, list[UUID]]
    reviewer: Text
    reason: Text
    decision: Choice
    reviewed_at: AwareDatetime
    candidate_hash: Text
    rule_version: Text
    historical_only: bool


def rules() -> str:
    return (
        "v3.1/"
        + sha256(
            b"".join(
                Path("config", name).read_bytes()
                for name in ("ontology.yaml", "domain_invariants.yaml")
            )
        ).hexdigest()
    )


def approved_copy(candidate: Snapshot) -> Snapshot:
    """Only for gate validation and matching an existing review. Never persists a decision."""
    s = Snapshot.model_validate_json(candidate.model_dump_json())
    for v in s.versions:
        items: list[EstimateSet | MineralResource] = [v.estimate, *v.rows]
        for item in items:
            if item.validation_status not in ("VALIDATED", "APPROVED"):
                raise ValueError("VALIDATED_REQUIRED")
            item.validation_status = "APPROVED"
    return s


def fingerprint(s: Snapshot, v: Version) -> str:
    e = v.estimate
    ids = {i for r in v.rows for i in r.evidence_ids}
    hosts = [h for h in s.hosts if h.deposit_id == e.deposit_id]
    deposits = [d for d in s.deposits if d.deposit_id == e.deposit_id]
    ids.update(i for h in hosts for i in h.evidence_ids)
    ids.update(i for d in deposits for i in d.evidence_ids)
    data = dict(
        version=v.model_dump(mode="json"),
        historical=e.estimate_set_id in s.historical_only,
        missing={str(r.resource_id): s.missing.get(r.resource_id, {}) for r in v.rows},
        evidence=[x.model_dump(mode="json") for x in s.evidence if x.evidence_id in ids],
        deposits=[d.model_dump(mode="json") for d in deposits],
        hosts=[h.model_dump(mode="json") for h in hosts],
        publications=[
            str(x.occurrence_id)
            for x in s.events
            if x.document.document_id == e.document_id and x.document.published_at == e.published_at
        ],
    )
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _path(root: Path) -> Path:
    return root / "review" / "decisions.json"


def decisions(root: Path) -> list[ReviewDecision]:
    path = _path(root)
    return (
        TypeAdapter(list[ReviewDecision]).validate_json(path.read_bytes()) if path.exists() else []
    )


def record(
    root: Path, s: Snapshot, reviewer: str, reason: str, decision: Choice, targets: set[UUID]
) -> list[ReviewDecision]:
    log = decisions(root)
    batch = [
        ReviewDecision(
            decision_id=uuid4(),
            estimate_set_id=v.estimate.estimate_set_id,
            resources={r.resource_id: r.evidence_ids for r in v.rows},
            reviewer=reviewer,
            reason=reason,
            decision=decision,
            reviewed_at=datetime.now(UTC),
            candidate_hash=fingerprint(s, v),
            rule_version=rules(),
            historical_only=v.estimate.estimate_set_id in s.historical_only,
        )
        for v in s.versions
        if v.estimate.estimate_set_id in targets
    ]
    if not batch or len(batch) != len(targets):
        raise ValueError("Invalid review selection")
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(TypeAdapter(list[ReviewDecision]).dump_json(log + batch, indent=2))
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    return batch


def verify_decisions(
    s: Snapshot, items: list[ReviewDecision], *, current: bool = False
) -> list[ReviewDecision]:
    latest = {d.estimate_set_id: d for d in items}
    selected = []
    for v in s.versions:
        key = v.estimate.estimate_set_id
        d = latest.get(key)
        if (
            not d
            or d.decision != "APPROVED"
            or d.candidate_hash != fingerprint(s, v)
            or d.resources != {r.resource_id: r.evidence_ids for r in v.rows}
            or d.historical_only != (key in s.historical_only)
            or (current and d.rule_version != rules())
        ):
            raise ValueError("APPROVAL_REQUIRED")
        selected.append(d)
    return selected
