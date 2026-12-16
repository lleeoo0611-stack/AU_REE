import json
from hashlib import sha256

import pytest

from evaluation.summarize_retrieval import totals
from evaluation.vertify_holdout import MANIFEST, check_split, window


def test_holdout_cannot_share_projects_issuers_or_documents():
    cases = json.loads(MANIFEST.read_bytes())["projects"]
    check_split(cases)
    for key in ("project", "project_id", "document_sha256", "issuer"):
        with pytest.raises(ValueError, match="Overlap"):
            check_split([*cases[:-1], dict(cases[-1], **{key: cases[0][key]})])
    with pytest.raises(ValueError, match="Overlap"):
        check_split([dict(cases[0], project="Koppamurra Project")])


def test_window_requires_unique_scope_and_ignores_other_tables():
    text = "Table 4 Mineral Resources\nClass    Tonnes Mt    TREO %\nIndicated    123    2.0"
    other = text.replace("Table 4", "Table 5")
    assert window(text + "\f" + other, "Indicated") is None
    assert window(text + "\f" + other, "Table 5 Indicated")[:2] == (2, 3)
    assert window(text.replace("Mineral Resources", "Ore Reserves"), "Indicated") is None


def test_holdout_includes_every_miss_and_never_promotes():
    cases = json.loads(MANIFEST.read_bytes())["projects"]
    metrics = json.loads(MANIFEST.with_name("holdout_metrics.json").read_bytes())
    assert metrics["use"] == "RESEARCH_ONLY" and metrics["published"] == 0
    assert metrics["baseline"] == sha256(MANIFEST.read_bytes()).hexdigest()
    for key in ("frozen", "exploratory"):
        results = metrics[key]["results"]
        for case, result in zip(cases, results, strict=True):
            assert result["project_id"] == case["project_id"]
            assert result["document_sha256"] == case["document_sha256"]
            assert result["expected"] == len(case["fields"])
            assert not {"fields", "source", "reference"} & result.keys()
        assert totals(results) == metrics[key]["summary"]
