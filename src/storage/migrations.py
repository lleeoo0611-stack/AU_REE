"""AU_REE schema revisions are independent of the GeoPackage user_version."""

import sqlite3

CURRENT = 2


def revision(db: sqlite3.Connection) -> int:
    if db.execute("PRAGMA application_id").fetchone()[0] != 0x47504B47:
        raise ValueError("Invalid GeoPackage schema")
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "schema_migrations" not in names:
        if {
            "snapshot_metadata",
            "project_features",
            "resource_evidence",
        } <= names and "review_decisions" not in names:
            return 1
        raise ValueError("Unknown legacy schema")
    if [r[0] for r in db.execute("SELECT version FROM schema_migrations")] != [CURRENT]:
        raise ValueError("Unsupported database schema revision")
    return CURRENT
