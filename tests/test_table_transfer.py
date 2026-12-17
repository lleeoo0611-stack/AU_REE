from dataclasses import replace
from uuid import UUID

import pytest

from validation.transfer import Identity, Reading, assess, guard, signature


def sample(n, **changes):
    return Identity(
        **(
            dict(
                project_id=UUID(int=n),
                issuer="XYZ" + str(n),
                project=f"Mine {n}",
                document_sha256=str(n) * 64,
            )
            | changes
        )
    )


def row(case, n=1, grade="490", unit="ppm", ore="1.20", category="MEASURED"):
    return Reading(
        case.document_sha256,
        1,
        n,
        category,
        signature(ore, "Mt", ore, "Mt"),
        signature(grade, unit, grade, "ppm"),
    )


@pytest.mark.parametrize(
    "change",
    [
        {"project_id": UUID(int=1)},
        {"project": "Mine-1 Project"},
        {"issuer": "XYZ1"},
        {"document_sha256": "1" * 64},
        {"aliases": ["Mine 1"]},
    ],
)
def test_prohibit_training_or_republication_overlap(change):
    with pytest.raises(ValueError):
        guard([sample(2, **change)], [sample(1)])


def test_prevent_duplicate_cases_and_empty_transfer():
    for trials in ([], [sample(1), sample(1)]):
        with pytest.raises(ValueError):
            guard(trials, [sample(2)])


def test_missed_pages_extras_wrong_units_and_duplicates():
    a, b, c = sample(1), sample(2), sample(3)
    expected = [row(a), row(a, 2), row(b)]
    predicted = [row(a), row(a, 2, unit="%"), row(c)]
    r = assess([a, b, c], expected, predicted)
    assert r["overall"]["tp"] == 3 and r["overall"]["fp"] == 3 and r["overall"]["fn"] == 3
    assert r["fields"]["treo"]["tp"] == 1
    assert r["rows_exact"] == 1 and r["pages_hit"] == 1 and r["pages_reference"] == 2
    assert r["per_project"][b.issuer]["precision"] is None
    assert r["per_project"][c.issuer]["recall"] is None
    assert r["per_project"][c.issuer]["fp"] == 2
    assert r["macro_f1"] == 0.375
    assert r["leave_one_out_f1"][b.issuer] == 0.6
    assert len(r["leave_one_out_f1"]) == 3
    with pytest.raises(ValueError):
        assess([a], [row(a), row(a)], [])
    with pytest.raises(ValueError):
        assess([a], [row(a)], [row(b)])
    assert assess([a], [row(a)], [row(a), row(a)])["overall"]["fp"] == 2


def test_only_same_version_page_class_and_exact_source_scale_match():
    a = sample(1)
    for proposed in (row(a, category="INDICATED"), row(a, n=2), replace(row(a), page=2)):
        summary = assess([a], [row(a)], [proposed])["overall"]
        assert summary["tp"] == 0 and summary["fp"] == 2 and summary["fn"] == 2
    assert signature("1.20", "Mt", "1.2", "Mt") == signature("1.20", "Mt", "1.200", "Mt")
    assert signature("1.2", "Mt", "1.2", "Mt") != signature("1.20", "Mt", "1.2", "Mt")
    assert signature("1.20", "Mt", "1.2", "Mt") != signature("1.20", "Mt", "1200", "Mt")
    assert assess([a], [row(a)], [])["overall"]["f1"] == 0
    assert assess([a], [], [])["overall"]["f1"] is None


def test_fingerprints_require_the_correct_binary_and_location():
    from validation.transfer import bind_reading

    a = sample(1)
    value = row(a)
    first = bind_reading(b"first", value)
    assert first.key == value.key
    assert first.tonnage != value.tonnage
    assert first != bind_reading(b"second", value)
    assert first.treo != bind_reading(b"first", replace(value, line=2)).treo
    assert first == bind_reading(b"first", value)


def test_invalid_fingerprints_and_positions_are_rejected():
    a = sample(1)
    for invalid in (dict(line=0), dict(page=True), dict(category="BAD"), dict(tonnage="abc")):
        with pytest.raises(ValueError):
            assess([a], [], [replace(row(a), **invalid)])
    for invalid_value in ("NaN", "-1", "Infinity"):
        with pytest.raises(ValueError):
            signature("1", "Mt", invalid_value, "Mt")


def test_sealed_replay_checks_split_and_complete_denominators():
    import json

    from evaluation import vertify_table_transfer as vt

    manifest = json.loads(vt.MANIFEST.read_bytes())
    assert set(manifest["reader"]) == vt.DEPENDENCIES
    cases = vt.validate_set(manifest)
    assert len(cases) == 7
    assert sum(item["pages"] for item in manifest["projects"]) == 1000
    assert sum(len(item["reference"]) for item in manifest["projects"]) == 161
    blank = {c.document_sha256: [] for c in cases}
    scores = vt.evaluate(manifest, blank)
    assert scores["all"]["overall"]["fn"] == 322
    assert scores["JORC"]["overall"]["fn"] == 274
    assert scores["NI43-101"]["overall"]["fn"] == 48
    assert scores["CONTROL"]["overall"]["fn"] == 0
    assert scores["all"]["eligible_projects"] == 5
    with pytest.raises(ValueError):
        vt.evaluate(manifest, {})
    manifest["projects"][0]["issuer"] = "AR3"
    with pytest.raises(ValueError):
        vt.validate_set(manifest)


def test_blind_reader_and_layout_binding():
    from evaluation import vertify_table_transfer as vt

    pages = [
        "Table 2 Mineral Resource Estimate\nClassification      Mt         TREO ppm\nIndicated          1.21           490"
    ]
    assert vt.predict(b"different", pages)
    assert vt.predict(b"different", pages) != vt.predict(b"same", pages)
    with pytest.raises(ValueError):
        vt.check_reader({"reader": {}})


def test_public_fingerprints_recompute_every_metric_without_pdfs():
    import json
    from hashlib import sha256

    from evaluation import vertify_table_transfer as vt

    source = vt.MANIFEST.read_bytes()
    manifest = json.loads(source)
    metrics = json.loads(vt.MANIFEST.with_name("table_transfer_metrics.json").read_bytes())
    assert metrics["use"] == manifest["use"] == "RESEARCH_ONLY"
    assert metrics["manifest_sha256"] == sha256(source).hexdigest()
    assert set(metrics["scores"]) == {"all", *vt.COHORTS}
    assert vt.evaluate(manifest, metrics["predictions"]) == metrics["scores"]


def test_regression_counts_presence_only_inside_bound_window_with_the_right_raw_units():
    from evaluation.vertify_pilot import seal
    from evaluation.vertify_table_transfer import window_hits

    expected = {"tonnage_mt": "10", "treo_pct": "0.120"}
    task = dict(
        page=3, lines=[8, 10], fields=list(expected), reference=seal(expected), project_id="a"
    )
    primary = dict(
        page=3,
        line=8,
        status="LITERAL_ONLY",
        project_lead=None,
        cells={"tonnage": dict(raw="10", raw_unit="Mt"), "treo": dict(raw="0.120", raw_unit="%")},
    )
    extra = dict(
        page=3, line=9, kind="PANEL", status="MASS_CONFLICT", fields=expected, project_lead="a"
    )
    result = window_hits(task, dict(rows=[primary], additional=[extra]))
    assert result["candidates"] == 2
    assert result["matches"] == {"PRIMARY": 1, "PANEL": 1}
    assert result["project_lead_matches"] == 1
    assert result["alerts"] == ["MASS_CONFLICT"]
    primary["cells"]["treo"]["raw_unit"] = "ppm"
    assert (
        window_hits(
            task, dict(rows=[primary], additional=[dict(extra, line=11), dict(extra, page=4)])
        )["matches"]
        == {}
    )


def test_pilot_regression_has_the_right_frozen_evidence_and_all_preexisting_windows():
    import json
    from hashlib import sha256
    from pathlib import Path

    root = Path("tests/evaluation")
    pilot = Path("config/pilot_evidence.json").read_bytes()
    tasks = {
        t["project_id"] for t in json.loads(pilot)["projects"] if t["scope"] == "RESOURCE_WINDOW"
    }
    metrics = json.loads((root / "table_metrics.json").read_bytes())
    result = json.loads((root / "table_regression.json").read_bytes())
    assert result["use"] == "RESEARCH_ONLY"
    assert result["resource_rows_sha256"] == metrics["files"]["resource_rows.json"]
    assert result["evidence_sha256"] == sha256(pilot).hexdigest()
    assert set(result["projects"]) == tasks
    assert result["windows"] == len(tasks)
    rows = result["projects"].values()
    assert result["with_matches"] == sum(bool(r["matches"]) for r in rows)
    assert result["with_project_lead"] == sum(bool(r["project_lead_matches"]) for r in rows)
    assert all(
        r["project_lead_matches"] <= sum(r["matches"].values()) <= r["candidates"] for r in rows
    )
