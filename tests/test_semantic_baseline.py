"""Locked historical counts and synthetic controls. No PDF or key is required."""

import json
from hashlib import sha256
from uuid import UUID

import pytest

from evaluation.vertify_semantic_baseline import (
    BASELINE,
    check_artifacts,
    compare,
    independent,
)
from extraction.logical_evidence import fingerprint


def test_original_results_are_pinned_without_replaying_the_documents(tmp_path):
    manifest = json.loads(BASELINE.read_text())
    check_artifacts(manifest)
    assert manifest["research"] == {"projects": 39, "documents": 169, "covered": 6}
    assert manifest["development"] == {"exact": 185, "reference": 185}
    assert manifest["opened_trial"] == {"exact": 0, "reference": 5, "unscored_images": 10}
    manifest["files"]["reader_trial.json"] = "0" * 64
    with pytest.raises(ValueError, match="artifact"):
        check_artifacts(manifest)


def _trace(*levels):
    keys = [str(UUID(int=i + 1)) for i in range(len(levels))]
    digest = sha256(b"synthetic").hexdigest()
    audit = dict(
        schema="project-audit/1",
        reader_sha256="c" * 64,
        eligible_for_publication=False,
        cached=[],
        ocr=False,
        projects={k: {"best_level": v} for k, v in zip(keys, levels, strict=True)},
        documents={digest: {"project_ids": keys}},
        snapshot=fingerprint("project-audit/1", keys, {digest: keys}, [], False),
    )
    return dict(audit, checksum=fingerprint(audit))


def test_replacements_false_accepts_and_missing_annotations_are_distinct():
    before, after = _trace("A", "B", "D", None), _trace("B", "C", "A", None)
    lock = dict(
        checksum=before["checksum"],
        snapshot=before["snapshot"],
        research=dict(projects=4, documents=1, covered=2),
    )
    assert compare(lock, before, after) == dict(gained=1, retained=1, lost=1, false_accepts=None)
    assert compare(lock, before, after, {str(UUID(int=3))})["false_accepts"] == 1
    with pytest.raises(ValueError):
        compare(lock, before, after, {"unknown"})
    with pytest.raises(ValueError):
        compare(lock, after, before)
    with pytest.raises(ValueError):
        compare(lock, before, _trace("A", "B"))
    after["projects"][str(UUID(int=1))]["best_level"] = "D"
    with pytest.raises(ValueError):
        compare(lock, before, after)


def entry(index):
    return dict(
        project_id=str(UUID(int=index)),
        issuer=f"ZZ{index}",
        project=f"Example {index}",
        family=f"Edition {index}",
        document_sha256=f"{index:064x}",
        estimate_versions=[f"scope-{index}"],
    )


@pytest.mark.parametrize(
    "key", ["issuer", "project_id", "project", "family", "document_sha256", "estimate_versions"]
)
def test_trial_blocks_reprints_other_issuers_and_shared_estimate_versions(key):
    dev, new = entry(1), entry(2)
    independent([dev], [new])
    with pytest.raises(ValueError):
        independent([dev], [{**new, key: dev[key]}])
    with pytest.raises(ValueError):
        independent([dev], [{**new, "aliases": [dev["project"]]}])
    with pytest.raises(ValueError):
        independent([], [new])
