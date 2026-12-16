"""Private SQL codecs. Round-trip normalized rows, never a second copy of the snapshot."""

import json
import sqlite3
import struct
from collections import defaultdict
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid5

from shapely import from_wkb, to_wkb
from shapely.geometry import mapping

from contracts.tables import Row
from contracts.tables import Tables as Tables
from gis.crs import STORAGE, normalize
from gis.spatial_analyzer import DISTANCES, features

from .approval import ReviewDecision, verify_decisions
from .migrations import CURRENT, revision
from .snapshot import NUMERIC, Snapshot, config

HEADER = b"GP\x00\x01" + struct.pack("<i", STORAGE)
BINDINGS = {"owns": "company_projects", "hosts": "project_deposits", "covers": "project_tenements"}
SPATIAL = ("infrastructure_distances", "spatial_features", "project_features")


def insert(db: sqlite3.Connection, table: str, row: Row) -> None:
    # Keys come exclusively from strict domain models and internal projections.
    names = ",".join(f'"{name}"' for name in row)
    placeholders = ",".join("?" for _ in row)
    values = []
    for k, v in row.items():
        if k == "geometry" and v is not None:
            v = HEADER + to_wkb(normalize(v, STORAGE), byte_order=1)
        elif isinstance(v, list | dict):
            v = json.dumps(v)
        values.append(v)
    db.execute(f'INSERT INTO "{table}" ({names}) VALUES ({placeholders})', values)


def rows(db: sqlite3.Connection, table: str) -> list[Row]:
    return [dict(row) for row in db.execute(f'SELECT * FROM "{table}" ORDER BY fid')]


def checksum(db: sqlite3.Connection) -> str:
    h = sha256()
    for (table,) in db.execute("SELECT table_name FROM gpkg_contents ORDER BY table_name"):
        if not table.isidentifier():
            raise ValueError("Invalid table name")
        for row in rows(db, table):
            if table == "snapshot_metadata":
                row.pop("content_hash")
            h.update(json.dumps([table, row], default=bytes.hex, separators=(",", ":")).encode())
    return h.hexdigest()


def write(db: sqlite3.Connection, s: Snapshot, reviews: list[ReviewDecision]) -> Tables:
    insert(db, "schema_migrations", dict(version=CURRENT))
    for item in reviews:
        insert(
            db,
            "review_decisions",
            dict(
                decision_id=str(item.decision_id),
                estimate_set_id=str(item.estimate_set_id),
                payload=item.model_dump_json(),
            ),
        )
    data = s.model_dump(mode="json")
    insert(
        db,
        "snapshot_metadata",
        dict(
            snapshot_id=str(s.snapshot_id),
            as_of=data["as_of"],
            source_hash=s.digest,
            coverage=data["coverage"],
            historical_only=data["historical_only"],
            sources=data["sources"],
            overlays=data["overlays"],
            content_hash="",
        ),
    )
    seen = set()
    for event in data["events"]:
        doc = event.pop("document")
        if doc["document_id"] not in seen:
            insert(db, "documents", doc)
            seen.add(doc["document_id"])
        insert(db, "publication_events", event | dict(document_id=doc["document_id"]))
    for key in ("companies", "projects", "evidence", "tenements", "infrastructure", "deposits"):
        for row in data[key]:
            for eid in row.pop("evidence_ids", []):
                insert(db, "deposit_evidence", dict(deposit_id=row["deposit_id"], evidence_id=eid))
            insert(db, key, row)
    for attr, table in BINDINGS.items():
        for row in data[attr]:
            for eid in row.pop("evidence_ids", []):
                insert(db, "host_evidence", row | dict(evidence_id=eid))
            insert(db, table, row)
    revisions = {
        v["estimate"]["supersedes_id"]: v["estimate"]["published_at"] for v in data["versions"]
    }
    for version in data["versions"]:
        e = version["estimate"]
        insert(db, "estimate_sets", e)
        insert(
            db,
            "version_periods",
            dict(
                estimate_set_id=e["estimate_set_id"],
                coverage=version["coverage"],
                tonnage_increments_mt=version["tonnage_increments_mt"],
                valid_from=e["published_at"],
                valid_to=revisions.get(e["estimate_set_id"]),
            ),
        )
        for r in version["rows"]:
            rid = r["resource_id"]
            for eid in r.pop("evidence_ids"):
                insert(db, "resource_evidence", dict(resource_id=rid, evidence_id=eid))
            insert(db, "mineral_resources", r)
            missing = data["missing"].get(rid, {})
            for field in sorted(NUMERIC):
                if r[field] is None:
                    insert(
                        db,
                        "missing_reasons",
                        dict(
                            resource_id=rid,
                            field_name=field,
                            reason=missing.get(field, "UNKNOWN"),
                            explicit=field in missing,
                        ),
                    )
    spatial = features(s)
    facility_fields = {
        str(i.infrastructure_id): DISTANCES[i.infrastructure_type] for i in s.infrastructure
    }
    partial = {
        (d["project_id"], facility_fields[d["infrastructure_id"]])
        for d in spatial["infrastructure_distances"]
        if not d["eligible_for_mcda"]
    }
    for table, records in spatial.items():
        for row in records:
            insert(db, table, row)
            if table == "project_features":
                for field, value in row.items():
                    if value is None:
                        insert(
                            db,
                            "missing_reasons",
                            dict(
                                project_id=row["project_id"],
                                field_name=field,
                                reason="NOT_COMPARABLE"
                                if (row["project_id"], field) in partial
                                else "SOURCE_UNAVAILABLE",
                                explicit=True,
                            ),
                        )
    db.execute("UPDATE snapshot_metadata SET content_hash=?", (checksum(db),))
    return spatial


def read(db: sqlite3.Connection) -> tuple[Snapshot, Tables]:
    if (
        db.execute("PRAGMA foreign_key_check").fetchone()
        or db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
    ):
        raise ValueError("Database integrity failure")
    version = revision(db)
    (meta,) = rows(db, "snapshot_metadata")
    if checksum(db) != meta["content_hash"]:
        raise ValueError("Snapshot checksum mismatch")

    def records(table: str) -> list[Row]:
        result = rows(db, table)
        for row in result:
            del row["fid"]
        return result

    data: Row = dict(
        as_of=meta["as_of"],
        coverage=json.loads(meta.get("coverage", "[]")),
        historical_only=json.loads(meta.get("historical_only", "[]")),
        sources=json.loads(meta["sources"]),
        overlays=json.loads(meta["overlays"]),
    )
    for entity in config().ontology.entities.values():
        table = entity.table
        data[table] = records(table)
        for row in data[table]:
            for k, v in row.items():
                kind = entity.fields[k].type
                if v is None:
                    continue
                if kind == "list":
                    row[k] = json.loads(v)
                elif kind == "bool":
                    row[k] = bool(v)
                elif kind == "geometry":
                    if not v.startswith(HEADER):
                        raise ValueError("Invalid geometry header")
                    row[k] = mapping(from_wkb(v[len(HEADER) :]))
    for attr, table in BINDINGS.items():
        data[attr] = records(table)
    for key, link, keys in (
        ("deposits", "deposit_evidence", ["deposit_id"]),
        ("hosts", "host_evidence", ["project_id", "deposit_id"]),
        ("mineral_resources", "resource_evidence", ["resource_id"]),
    ):
        links: dict[tuple[str, ...], list[str]] = defaultdict(list)
        for row in records(link):
            links[tuple(row[k] for k in keys)].append(row["evidence_id"])
        for row in data[key]:
            row["evidence_ids"] = links[tuple(row[k] for k in keys)]
    by_document = {d["document_id"]: d for d in data.pop("documents")}
    data["events"] = records("publication_events")
    for row in data["events"]:
        pub = json.loads(row["publication"])
        doc = by_document[row.pop("document_id")]
        row["publication"] = pub
        row["document"] = (
            doc
            | {k: pub[k] for k in ("title", "published_at", "source_url", "source_type")}
            | {k: pub["rights"][k] for k in ("license_status", "external_llm_allowed")}
        )
    reasons: dict[str, dict[str, str]] = defaultdict(dict)
    for row in records("missing_reasons"):
        if row["resource_id"] and row["explicit"]:
            reasons[row["resource_id"]][row["field_name"]] = row["reason"]
    data["missing"] = reasons
    periods = {r["estimate_set_id"]: r for r in records("version_periods")}
    grouped: dict[str, list[Row]] = defaultdict(list)
    for row in data.pop("mineral_resources"):
        grouped[row["estimate_set_id"]].append(row)
    data["versions"] = []
    for e in data.pop("estimate_sets"):
        eid = e["estimate_set_id"]
        period = periods[eid]
        data["versions"].append(
            dict(
                estimate=e,
                table_type="MINERAL_RESOURCE",
                rows=grouped[eid],
                coverage=json.loads(period["coverage"]),
                tonnage_increments_mt=json.loads(period["tonnage_increments_mt"]),
            )
        )
    s = Snapshot.model_validate_json(json.dumps(data))
    digest = s.legacy_digest if version == 1 else s.digest
    if (
        digest != meta["source_hash"]
        or str(uuid5(NAMESPACE_URL, "ree:v3.1:" + digest)) != meta["snapshot_id"]
    ):
        raise ValueError("Source replay mismatch")
    spatial = {table: records(table) for table in SPATIAL}
    if version == 1:
        for row in spatial["infrastructure_distances"]:
            row.update(coverage_status="PARTIAL", eligible_for_mcda=0)
        for row in spatial["project_features"]:
            for k in row:
                if k.startswith("dist_"):
                    row[k] = None
    else:
        verify_decisions(
            s,
            [
                ReviewDecision.model_validate_json(row["payload"])
                for row in records("review_decisions")
            ],
        )
    return s, spatial
