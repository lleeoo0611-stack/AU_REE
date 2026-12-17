"""Public, offline checks of the research report, with no access to private documents."""

import json
from hashlib import sha256

from evaluation.vertify_table_semantics import LAYOUT, MANIFEST, retained
from evaluation.vertify_table_transfer import evaluate


def test_reading_retention_counts_values_and_multiplicity_once():
    correct = [1, 2, "MEASURED", "x", "y"]
    wrong = [1, 2, "TOTAL", "x", "y"]
    manifest = {"projects": [{"reference": [correct], "document_sha256": "file"}]}
    assert retained(manifest, {"file": [correct, wrong]}, {"file": [wrong]}) == 0
    assert retained(manifest, {"file": [correct] * 2}, {"file": [correct] * 2}) == 1


def test_strict_semantic_regression_from_fingerprints():
    payload = json.loads(LAYOUT.with_name("semantic_metrics.json").read_bytes())
    manifest = json.loads(MANIFEST.read_bytes())
    previous = json.loads(MANIFEST.with_name("table_transfer_metrics.json").read_bytes())
    structural = json.loads(LAYOUT.read_bytes())
    assert payload["manifest_sha256"] == sha256(MANIFEST.read_bytes()).hexdigest()
    assert payload["layout_sha256"] == sha256(LAYOUT.read_bytes()).hexdigest()
    assert payload["use"] == "RESEARCH_ONLY" and not payload["published"]
    predictions = payload["predictions"]
    assert evaluate(manifest, predictions) == payload["scores"]
    assert retained(manifest, previous["predictions"], predictions) == payload["retained"] == 51
    overall = payload["scores"]["all"]
    for metric in ("precision", "recall", "f1"):
        assert overall["overall"][metric] >= 0.95
    assert overall["reference_rows"] == 161 and overall["pages_hit"] == 13
    assert payload["scores"]["CONTROL"]["predictions"] == 0
    assert set(payload["documents"]) == set(structural["documents"])
    for issuer, counts in payload["documents"].items():
        assert sum(counts["status"].values()) == structural["documents"][issuer]["candidates"]
        assert counts["unmatched"] == structural["documents"][issuer]["unmatched"]
        assert sum(counts["extra_disposition"].values()) == counts["unmatched"]
    assert (
        sum(d["status"].get("READING", 0) for d in payload["documents"].values())
        == overall["predictions"]
    )
    assert sum(d["pages"] for d in payload["validation"].values()) == 372
    assert len(payload["validation"]) == 5


def test_text_run_reconciles_all_existing_issues_and_validation_probes():
    payload = json.loads(LAYOUT.with_name("semantic_metrics.json").read_bytes())
    baseline = json.loads(LAYOUT.with_name("table_metrics.json").read_bytes())
    text = payload["pilot"]
    assert text["mode"] == "TEXT_ONLY" and text["published"] == 0
    assert text["documents"] == baseline["documents"]
    assert text["resource_rows_sha256"] == baseline["files"]["resource_rows.json"]
    assert sum(text["status"].values()) == text["candidates"]
    assert all(text["reasons"][code] == count for code, count in baseline["issues"].items())
    assert sum(row["probe_count"] for row in payload["validation"].values()) == 14
    assert sum(row["probe_hits"] for row in payload["validation"].values()) == 14
