"""Recompute metrics only from public source-bound fingerprints, without opening any PDF."""

from copy import deepcopy
from hashlib import sha256

import pytest

from evaluation.vertify_australian_transfer import (
    MANIFEST,
    REPORT,
    check,
    check_reader,
    score_trial,
)
from ingestion.intake import read_json


def test_fresh_australian_panel_has_disjoint_projects():
    manifest = read_json(MANIFEST)
    cases = check(manifest)
    assert len(cases) == 4 and len({p.project_id for p in cases}) == 4
    assert {p["jurisdiction"] for p in manifest["projects"]} == {"AU-WA", "AU-VIC", "AU-QLD"}
    assert sum(bool(p["reference"]) for p in manifest["projects"]) == 2


def test_do_not_reuse_prior_transfer_or_pilot():
    from evaluation.vertify_table_transfer import MANIFEST as prior

    m = read_json(MANIFEST)
    for field in ("issuer", "document_sha256", "project", "project_id"):
        bad = deepcopy(m)
        bad["projects"][0][field] = read_json(prior)["projects"][0][field]
        with pytest.raises(ValueError):
            check(bad)
    m["reader"].clear()
    with pytest.raises(ValueError, match="reader"):
        check_reader(m)


def test_all_documents_and_misses_count():
    manifest = read_json(MANIFEST)
    expected = {p["document_sha256"]: p["reference"] for p in manifest["projects"]}
    result = score_trial(manifest, expected)
    assert result["pooled"]["overall"]["recall"] == 1
    assert result["initial"]["eligible_projects"] == 1
    assert result["supplement"]["eligible_projects"] == 1
    missing = {k: [] for k in expected}
    assert score_trial(manifest, missing)["pooled"]["overall"]["fn"] == 32
    missing.popitem()
    with pytest.raises(ValueError):
        score_trial(manifest, missing)


def test_reproduce_complete_offline_report():
    manifest = read_json(MANIFEST)
    result = read_json(REPORT)
    assert result["manifest_sha256"] == sha256(MANIFEST.read_bytes()).hexdigest()
    diagnostics = [d["reference_diagnostics"] for d in result["documents"].values()]
    assert sum(t["pages"] for t in diagnostics) == 5
    assert sum(t["routed"] for t in diagnostics) == 5
    assert sum(t["with_tables"] for t in diagnostics) == 5
    assert sum(t["ocr"] for t in diagnostics) == 1
    assert sum(t["issues"].get("UNRESOLVED_TABLE", 0) for t in diagnostics) == 4
    assert sum(d["reference_positions_seen"] for d in result["documents"].values()) == 1
    for d in result["documents"].values():
        assert sum(d["status"].values()) == sum(d["kinds"].values()) == d["candidates"]
        assert 0 <= d["ocr_pages"] <= d["layout_pages"] <= d["pages"]
    assert result["scores"] == score_trial(manifest, result["predictions"])
    assert result["published"] == 0
    assert result["use"] == "RESEARCH_ONLY"
    assert {p["issuer"] for p in manifest["projects"]} == result["documents"].keys()
    assert sum(d["pages"] for d in result["documents"].values()) == sum(
        p["pages"] for p in manifest["projects"]
    )
