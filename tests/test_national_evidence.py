"""Reconcile public audit outputs without distributing response bodies or PDFs."""

import csv
import json
from collections import Counter
from pathlib import Path
from uuid import UUID

from pydantic import TypeAdapter

from ingestion.gemis import Search
from ingestion.national_documents import LEVELS, Request
from ingestion.national_roster import load_roster

PUBLIC = Path(__file__).parent / "evaluation"


def test_title_audit_accounts_for_all_frozen_search_results():
    with (PUBLIC / "sarig_links.csv").open() as f:
        rows = list(csv.DictReader(f))
    searches = json.loads((PUBLIC / "sarig_search.json").read_bytes())
    assert (
        sum(int(r["occurrences"]) for r in rows)
        == sum(v["total"] for v in searches.values())
        == 364
    )
    assert len({UUID(r["id"]) for r in rows}) == len(rows) == 352
    assert sum(int(r["labels"]) + int(r["invalid"]) > 0 for r in rows) == 163
    assert sum(int(r["labels"]) for r in rows) == 770
    assert sum(int(r["invalid"]) for r in rows) == 3
    assert sum(int(r["shared"]) > 0 for r in rows) == 35
    assert Counter(r["status"] for r in rows) == {"CONFIRMED": 2, "CANDIDATE": 350}
    for r in rows:
        if r["status"] == "CONFIRMED":
            assert r["shared"] != "0" and not r["reasons"] and r["requests"] == "1"
        else:
            assert r["reasons"] and r["requests"] == "0"
    search = Search.model_validate_json((PUBLIC / "gemis_search.json").read_bytes())
    assert search.records == 58 and search.term in load_roster().index[search.project_id].aliases


def test_screening_evidence_and_release_manifest_reconcile():
    roster = load_roster()
    sources = TypeAdapter(list[Request]).validate_json(
        (PUBLIC / "national_sources.json").read_bytes()
    )
    assert len({x.uid for x in sources}) == len({x.sha256 for x in sources}) == len(sources) == 9
    assert len({i for x in sources for i in x.project_ids}) == 8
    for row in sources:
        for pid in row.project_ids:
            assert pid not in roster.reserved
            assert any(
                (roster.sources[c.source].url, roster.sources[c.source].sha256)
                == (row.url, row.sha256)
                for c in roster.index[pid].evidence
            )
    with (PUBLIC / "national_gaps.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert [UUID(row["project_id"]) for row in rows] == list(roster.index)
    assert sum(int(r["documents"]) for r in rows) == 210
    assert sum(int(r["documents"]) > 0 and r["scope"] == "PROJECT" for r in rows) == 27
    assert sum(int(r["L1"]) > 0 for r in rows) == 6
    for r in rows:
        assert r["missing"] == "|".join(k for k in LEVELS if int(r[k]) == 0)
        assert int(r["documents"]) <= int(r["occurrences"])
        if UUID(r["project_id"]) in roster.reserved:
            assert r["reason"] == "RESERVED" and r["documents"] == "0"
