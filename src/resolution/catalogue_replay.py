"""Replay fingerprinted CKAN windows and compare active SA titles with historical reports."""

import json
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID

from shapely.geometry import shape

from ingestion.national_roster import CONFIG, NationalRoster
from ingestion.sarig import Record, load_page

from .catalogue import ClaimIndex, Lease, normalize


@dataclass
class Entry:
    record: Record
    origins: dict[str, str] = field(default_factory=dict)


def catalogue_snapshot(cache: Path, searches: dict[str, Any]) -> dict[str, Entry]:
    records: dict[str, Entry] = {}
    if not searches:
        raise ValueError("Empty search manifest")
    for term, manifest in searches.items():
        expected: int | None = 0
        seen: set[str] = set()
        for page in manifest["pages"]:
            digest = page["sha256"]
            rows, window = load_page(cache, digest)
            if (
                not window
                or window.term != term
                or window.count != manifest["total"]
                or window.start != expected
                or window.start != page["start"]
                or len(rows) != page["records"]
            ):
                raise ValueError("Inconsistent search window")
            expected = window.next_start
            for r in rows:
                current = records.setdefault(r.id, Entry(r))
                if current.record != r:
                    raise ValueError("One catalogue ID has conflicting records")
                if r.id in seen:
                    raise ValueError("Duplicate record within one search")
                current.origins[term] = digest
                seen.add(r.id)
        if (
            expected is not None
            or len(seen) != manifest["unique"]
            or len(seen) != manifest["total"]
        ):
            raise ValueError("Incomplete catalogue replay")
    return records


def load_leases(path: Path, digest: str, labels: set[str]) -> list[Lease]:
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("Changed SA layer")
    doc = json.loads(data)
    if doc["crs"]["properties"]["name"] != "urn:ogc:def:crs:EPSG::7844" or not doc[
        "numberMatched"
    ] == doc["numberReturned"] == len(doc["features"]):
        raise ValueError("Expected complete GDA2020 title layer")
    out = []
    for feature in doc["features"]:
        props = feature["properties"]
        label = normalize(props["tenement_label"])
        if not label or label not in labels:
            continue
        if props["tenement_status"] != "Active" or props["tenement_type"] != label.split()[0]:
            raise ValueError("Unexpected title type or inactive lease")
        holder, start, end = (
            ("licencees", "tenement_start_date", "tenement_expiry_date")
            if label.startswith("EL ")
            else ("tenement_holders", "registration_grant_date", "expiry_date")
        )
        geom = shape(feature["geometry"])
        a, b = (date.fromisoformat(props[k].removesuffix("Z")) for k in (start, end))
        if (
            a > b
            or geom.geom_type not in {"Polygon", "MultiPolygon"}
            or geom.is_empty
            or not geom.is_valid
        ):
            raise ValueError("Invalid title interval or polygon")
        out.append(Lease(label, props[holder] or "", a, b, geom))
    return out


def sa_index(roster: NationalRoster, layers: Path, pins: dict[str, Any]) -> ClaimIndex:
    claims: dict[UUID, dict[str, str]] = {}
    for item in json.loads((CONFIG / "pilot_evidence.json").read_bytes())["projects"]:
        if item["jurisdiction"] != "SA":
            continue
        pid = UUID(item["project_id"])
        if pid in claims or roster.index[pid].name != item["project"]:
            raise ValueError("Invalid project claim")
        claim = item["claim"]
        claims[pid] = {}
        for raw in claim["ids"]:
            label = normalize(raw)
            if not label or label in claims[pid]:
                raise ValueError("Invalid title in project schedule")
            claims[pid][label] = claim["basis"]
    wanted = {k for claim in claims.values() for k in claim}
    leases = [
        lease
        for k in ("sa", "saML")
        for lease in load_leases(layers / f"{k}.json", pins[k]["sha256"], wanted)
    ]
    return ClaimIndex(roster.projects, claims, leases)
