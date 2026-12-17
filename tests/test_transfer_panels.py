"""Exercise split isolation and strict scoring without accessing raw documents."""

from copy import deepcopy
from hashlib import sha256

import pytest

from evaluation.vertify_australian_transfer import (
    GENERALIZATION,
    MANIFEST,
    PRIOR,
    check_reader,
    panels,
    score_panels,
)
from ingestion.intake import read_json


def test_panels_disallow_prior_identity_or_changed_archive():
    frozen = read_json(GENERALIZATION)
    manifest = panels(frozen)
    assert len(manifest["projects"]) == 13
    for key in ("issuer", "project_id", "project", "document_sha256", "aliases"):
        for origin in (PRIOR, MANIFEST):
            copy = deepcopy(frozen)
            earlier = read_json(origin)["projects"][0]
            copy["projects"][0][key] = [earlier["project"]] if key == "aliases" else earlier[key]
            with pytest.raises(ValueError):
                panels(copy)
    copy = deepcopy(frozen)
    copy["archives"][PRIOR.name] = "0" * 64
    with pytest.raises(ValueError, match="archive"):
        panels(copy)
    copy = deepcopy(frozen)
    copy["reader"].clear()
    with pytest.raises(ValueError, match="reader"):
        check_reader(copy)


def test_every_document_including_controls_and_abstentions_is_scored():
    manifest = panels(read_json(GENERALIZATION))
    empty = {p["document_sha256"]: [] for p in manifest["projects"]}
    all_missed = score_panels(manifest, empty)
    assert all_missed["legacy"]["overall"]["fn"] == 322
    assert all_missed["regression"]["overall"]["fn"] == 32
    control = next(p for p in manifest["projects"] if p["panel"] == "fresh" and not p["reference"])
    key = control["document_sha256"]
    empty[key] = [[1, 1, "TOTAL", "9" * 64, "7" * 64]]
    assert score_panels(manifest, empty)["fresh"]["overall"]["fp"] == 2
    empty[key][0][0] = control["pages"] + 1
    with pytest.raises(ValueError, match="outside"):
        score_panels(manifest, empty)
    del empty[key]
    with pytest.raises(ValueError, match="Incomplete"):
        score_panels(manifest, empty)


def test_sealed_panel_results_recompute_with_no_cross_panel_pooling():
    source = read_json(GENERALIZATION)
    manifest = panels(source)
    metrics = read_json(GENERALIZATION.with_name("generalization_metrics.json"))
    assert metrics["manifest_sha256"] == sha256(GENERALIZATION.read_bytes()).hexdigest()
    assert metrics["use"] == "RESEARCH_ONLY" and metrics["published"] == 0
    result = score_panels(manifest, metrics["predictions"])
    assert result == metrics["scores"]
    assert set(result) == {"legacy", "regression", "fresh"}
    for panel, count in [("legacy", 161), ("regression", 16)]:
        assert result[panel]["rows_exact"] == result[panel]["reference_rows"] == count
        assert result[panel]["overall"]["fp"] == 0
    assert metrics["documents"].keys() == {p["issuer"] for p in manifest["projects"]}
    for p in manifest["projects"]:
        doc = metrics["documents"][p["issuer"]]
        assert 0 <= doc["ocr_pages"] <= doc["layout_pages"] <= doc["pages"] == p["pages"]
        assert sum(doc["status"].values()) == sum(doc["kinds"].values()) == doc["candidates"]
        assert doc["status"].get("READING", 0) == len(metrics["predictions"][p["document_sha256"]])


def test_development_replay_cannot_replace_or_relabel_independent_results():
    from evaluation.vertify_australian_transfer import regression_report

    source = read_json(GENERALIZATION)
    historical = GENERALIZATION.with_name("generalization_metrics.json")
    baseline = read_json(historical)
    metrics = read_json(GENERALIZATION.with_name("table_regression_metrics.json"))
    assert metrics["use"] == "REGRESSION_ONLY" and metrics["published"] == 0
    assert metrics["baseline_sha256"] == sha256(historical.read_bytes()).hexdigest()
    assert metrics["reader"] != source["reader"]
    assert baseline["scores"]["fresh"]["rows_exact"] == 1
    assert baseline["scores"]["fresh"]["reference_rows"] == 5
    predictions = baseline["predictions"] | metrics["changed_predictions"]
    assert set(predictions) == set(baseline["predictions"])
    replay = regression_report(panels(source), metrics["documents"], predictions)
    assert replay["reader"].keys() == metrics["reader"].keys()
    # Preserve historical snapshots even if a future reader changes.
    assert replay | {"reader": metrics["reader"]} == metrics
    assert metrics["scores"]["rows_exact"] == metrics["scores"]["reference_rows"] == 182
    assert metrics["scores"]["overall"]["fp"] == 0
    for p in panels(source)["projects"]:
        doc = metrics["documents"][p["issuer"]]
        assert len(predictions[p["document_sha256"]]) == doc["status"].get("READING", 0)
    with pytest.raises(ValueError, match="Incomplete"):
        regression_report(panels(source), metrics["documents"], {})
