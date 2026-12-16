"""GeoPackage 1.3 core, with named v3.1 attributes. Identifiers come from the validated ontology."""

import sqlite3

from pyproj import CRS

from .snapshot import Snapshot, config

CORE = """
CREATE TABLE gpkg_spatial_ref_sys (
 srs_name TEXT NOT NULL,srs_id INTEGER PRIMARY KEY,organization TEXT NOT NULL,
 organization_coordsys_id INTEGER NOT NULL,definition TEXT NOT NULL,description TEXT);
CREATE TABLE gpkg_contents (
 table_name TEXT NOT NULL PRIMARY KEY,data_type TEXT NOT NULL,identifier TEXT UNIQUE,
 description TEXT DEFAULT '',last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 min_x DOUBLE,min_y DOUBLE,max_x DOUBLE,max_y DOUBLE,srs_id INTEGER REFERENCES gpkg_spatial_ref_sys);
CREATE TABLE gpkg_geometry_columns (
 table_name TEXT NOT NULL UNIQUE REFERENCES gpkg_contents(table_name),column_name TEXT NOT NULL,
 geometry_type_name TEXT NOT NULL,srs_id INTEGER NOT NULL REFERENCES gpkg_spatial_ref_sys,
 z TINYINT NOT NULL,m TINYINT NOT NULL,PRIMARY KEY(table_name,column_name));
"""

# Supplemental tables keep list references relational and preserve the publication grain.
EXTRA = {
    "schema_migrations": "version INTEGER NOT NULL UNIQUE",
    "review_decisions": """decision_id TEXT NOT NULL UNIQUE,estimate_set_id TEXT NOT NULL UNIQUE REFERENCES estimate_sets(estimate_set_id),payload TEXT NOT NULL""",
    "snapshot_metadata": """snapshot_id TEXT NOT NULL UNIQUE,as_of TEXT NOT NULL,source_hash TEXT NOT NULL,
 coverage TEXT NOT NULL,historical_only TEXT NOT NULL,sources TEXT NOT NULL,overlays TEXT NOT NULL,content_hash TEXT NOT NULL""",
    "publication_events": """occurrence_id TEXT NOT NULL UNIQUE,document_id TEXT NOT NULL REFERENCES documents(document_id),
 registered_at TEXT NOT NULL, revision INTEGER NOT NULL,publication TEXT NOT NULL""",
    "version_periods": """estimate_set_id TEXT NOT NULL UNIQUE REFERENCES estimate_sets(estimate_set_id),
 coverage TEXT NOT NULL,tonnage_increments_mt TEXT NOT NULL,valid_from TEXT NOT NULL,valid_to TEXT""",
    "resource_evidence": """resource_id TEXT NOT NULL REFERENCES mineral_resources(resource_id),
 evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),UNIQUE(resource_id,evidence_id)""",
    "deposit_evidence": """deposit_id TEXT NOT NULL REFERENCES deposits(deposit_id),
 evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),UNIQUE(deposit_id,evidence_id)""",
    "host_evidence": """project_id TEXT NOT NULL,deposit_id TEXT NOT NULL,evidence_id TEXT NOT NULL REFERENCES evidence(evidence_id),
 FOREIGN KEY(project_id,deposit_id) REFERENCES project_deposits(project_id,deposit_id),
 UNIQUE(project_id,deposit_id,evidence_id)""",
    "missing_reasons": """resource_id TEXT REFERENCES mineral_resources(resource_id),project_id TEXT REFERENCES projects(project_id),
 field_name TEXT NOT NULL,reason TEXT NOT NULL,explicit INTEGER NOT NULL,
 CHECK ((resource_id IS NULL) != (project_id IS NULL)), UNIQUE(resource_id,field_name),UNIQUE(project_id,field_name)""",
    "project_features": """project_id TEXT NOT NULL UNIQUE REFERENCES projects(project_id),tenement_area_km2 TEXT,
 dist_port_km TEXT,dist_railway_km TEXT,dist_grid_km TEXT,dist_water_km TEXT,protected_overlap_pct TEXT,
 native_title_overlap_pct TEXT,application_overlap_pct TEXT,determination_overlap_pct TEXT,agreement_overlap_pct TEXT""",
}


def initialize(db: sqlite3.Connection, snapshot: Snapshot) -> None:
    db.execute("PRAGMA application_id=0x47504B47")
    db.execute("PRAGMA user_version=10300")
    for sql in CORE.strip().split(";"):
        if sql.strip():
            db.execute(sql)
    for code, title in (
        (-1, "Undefined Cartesian"),
        (0, "Undefined geographic"),
        (4326, "WGS 84"),
        (7844, "GDA2020"),
    ):
        wkt = CRS.from_epsg(code).to_wkt("WKT1_GDAL") if code > 0 else "undefined"
        db.execute(
            "INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,NULL)",
            (title, code, "EPSG" if code > 0 else "NONE", code, wkt),
        )

    def table(name: str, cols: str, geo: str | None = None) -> None:
        db.execute(f'CREATE TABLE "{name}" (fid INTEGER PRIMARY KEY AUTOINCREMENT,{cols})')
        db.execute(
            "INSERT INTO gpkg_contents(table_name,data_type,identifier,srs_id) VALUES (?,?,?,?)",
            (name, "features" if geo else "attributes", name, 7844 if geo else None),
        )
        if geo:
            db.execute(
                "INSERT INTO gpkg_geometry_columns VALUES (?,'geometry',?,7844,0,0)",
                (name, geo),
            )

    ontology = config().ontology
    entities = ontology.entities
    for spec in entities.values():
        cols = []
        # Empty generic layers otherwise lose their CRS in QGIS.
        geometry_type = None
        if "geometry" in spec.fields:
            kinds = {
                item.geometry.type.upper()
                for item in getattr(snapshot, spec.table)
                if item.geometry
            }
            default = "POLYGON" if spec.table == "tenements" else "POINT"
            geometry_type = next(iter(kinds), default) if len(kinds) <= 1 else "GEOMETRY"
        for key, field in spec.fields.items():
            if key == "evidence_ids":
                continue
            kind = {"geometry": geometry_type, "int": "INTEGER", "bool": "BOOLEAN"}.get(
                field.type, "TEXT"
            )
            decl = f'"{key}" {kind}'
            if not field.nullable:
                decl += " NOT NULL"
            if key in (spec.primary_key, "sha256"):
                decl += " UNIQUE"
            if field.ref:
                target, pk = field.ref.split(".")
                decl += f' REFERENCES "{entities[target].table}"("{pk}")'
            if key == "validation_status":
                decl += " CHECK(validation_status='APPROVED')"
            cols.append(decl)
        table(spec.table, ",".join(cols), geometry_type)
    for relation in ontology.relations.values():
        if not relation.table or relation.derived_from:
            continue
        cols = []
        keys = []
        for name in (relation.source, relation.target):
            target_spec = entities[name]
            key = target_spec.primary_key
            keys.append(key)
            cols.append(f'"{key}" TEXT NOT NULL REFERENCES "{target_spec.table}"("{key}")')
        for key, field in relation.fields.items():
            if key != "evidence_ids":
                decl = f'"{key}" TEXT' + ("" if field.nullable else " NOT NULL")
                if key == "snapshot_id":
                    decl += " REFERENCES snapshot_metadata(snapshot_id)"
                cols.append(decl)
        if relation.table == "infrastructure_distances":
            cols.extend(
                [
                    "origin_id TEXT NOT NULL",
                    "coverage_status TEXT NOT NULL",
                    "eligible_for_mcda INTEGER NOT NULL CHECK(eligible_for_mcda IN (0,1))",
                ]
            )
        if "valid_from" in relation.fields:
            keys.append("valid_from")
        cols.append(f"UNIQUE({','.join(keys)})")
        table(relation.table, ",".join(cols))
        if "valid_from" in relation.fields:
            # SQL UNIQUE treats null dates as distinct.
            db.execute(f"""CREATE UNIQUE INDEX "idx_start_{relation.table}"
                        ON "{relation.table}" ({keys[0]}, {keys[1]}) WHERE valid_from IS NULL""")
    for name, decl in EXTRA.items():
        table(name, decl)
    for name, index_fields in (
        ("estimate_sets", "deposit_id,published_at"),
        ("mineral_resources", "estimate_set_id"),
        ("evidence", "document_id,page_number"),
        ("projects", "state"),
        ("infrastructure", "infrastructure_type"),
        ("tenements", "jurisdiction,official_tenement_number"),
        ("resource_evidence", "evidence_id"),
    ):
        db.execute(f'CREATE INDEX "idx_{name}" ON "{name}" ({index_fields})')
