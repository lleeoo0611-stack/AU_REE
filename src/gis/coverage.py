"""An observed nearest feature is usable only within an explicitly verified search scope."""

import json
from hashlib import sha256
from uuid import UUID

from contracts.snapshot import Coverage, FacilityKind, Snapshot


def attest(
    s: Snapshot, project_id: UUID, kind: FacilityKind, reviewer: str, basis: str
) -> Coverage:
    """Bind a human coverage assertion to source versions, origin, date and geometries."""
    sites = [i for i in s.infrastructure if i.infrastructure_type == kind]
    if not sites or project_id not in {p.project_id for p in s.projects}:
        raise ValueError("Invalid coverage scope")
    if (
        any(k.endswith(("_port", "_rail", "_grid")) for k in s.sources)
        or s.sources.get("coverage") == "CONTROL"
    ):
        raise ValueError("Pilot control windows cannot certify nearest distances")
    data = s.model_dump(
        mode="json",
        include={"as_of", "sources", "projects", "hosts", "deposits", "covers", "tenements"},
    )
    data["sites"] = [i.model_dump(mode="json") for i in sites]
    digest = sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return Coverage(
        project_id=project_id, kind=kind, reviewer=reviewer, basis=basis, input_hash=digest
    )


def verified(s: Snapshot) -> set[tuple[UUID, str]]:
    result: set[tuple[UUID, str]] = set()
    for c in s.coverage:
        key = (c.project_id, c.kind)
        if key in result or c != attest(s, c.project_id, c.kind, c.reviewer, c.basis):
            raise ValueError("Stale or duplicate coverage attestation")
        result.add(key)
    return result
