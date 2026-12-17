from uuid import UUID

import pytest

from validation.grouped import LAYERS, CohortEntry, check_split, folds, six_layers


def entry(i, **kw):
    data = dict(
        project_id=UUID(int=i),
        issuer=f"ZZ{i}",
        project=f"Project {i}",
        document_sha256=f"{i:064x}",
        family=f"publication {i}",
    )
    return CohortEntry(**(data | kw))


def test_components_connect_transitive_reprints_aliases_and_issuers():
    cases = [
        entry(1),
        entry(2, issuer="ZZ1"),
        entry(3, family="publication 2"),
        entry(4, aliases=["PROJECT 3"]),
        entry(5),
        entry(6),
    ]
    allocation = folds(cases, 3)
    assert allocation == folds(list(reversed(cases)), 3)
    assert len(set(allocation.values())) == 3
    assert len({allocation[c.document_sha256] for c in cases[:4]}) == 1
    with pytest.raises(ValueError, match="overlap"):
        check_split(cases[:2], cases[2:])
    with pytest.raises(ValueError):
        folds(cases, 4)


def test_split_never_leaks_version_or_document():
    a = entry(1)
    for k in ("issuer", "project_id", "project", "family", "document_sha256"):
        with pytest.raises(ValueError):
            check_split([a], [entry(2, **{k: getattr(a, k)})])


def test_six_layers_do_not_turn_unlabelled_stages_into_success():
    expected = dict(
        page=["1"], table=["1/1"], structure=["r1c1"], cell=["1:10"], semantic=["total"]
    )
    predicted = dict(
        page=["1", "2"], table=[], structure=["r1c1", "r1c1"], cell=["1:11"], semantic=["total"]
    )
    got = six_layers(expected, predicted)
    assert tuple(got) == LAYERS
    assert got["page"]["precision"] == 0.5 and got["table"]["recall"] == 0
    assert got["structure"]["fp"] == got["cell"]["fp"] == got["cell"]["fn"] == 1
    assert got["semantic"]["tp"] == 1 and got["publication"] is None
    with pytest.raises(ValueError):
        six_layers(expected | {"publication": []}, predicted)
    with pytest.raises(ValueError):
        six_layers({"oops": []}, {"oops": []})


def test_archived_groups_are_complete_and_count_missed_tables():
    from hashlib import sha256

    from evaluation.vertify_disclosures import GENERALIZATION, SET, groups, panels, summarize
    from ingestion.intake import read_json

    new = read_json(SET)
    history = panels(read_json(GENERALIZATION))["projects"]
    check_split(groups(history), groups(new["projects"]))
    for source, cases, filename, label in [
        (GENERALIZATION, history, "disclosure_metrics.json", "DEVELOPMENT"),
        (SET, new["projects"], "grouped_metrics.json", "UNSEEN_RESEARCH"),
    ]:
        report = read_json(SET.with_name(filename))
        assert report["manifest_sha256"] == sha256(source.read_bytes()).hexdigest()
        expected_reader = (
            new["reader"]
            if source == SET
            else read_json(SET.with_name("grouped_regression.json"))["reader"]
        )
        assert report["reader"] == expected_reader and report["use"] == label
        documents = report["documents"]
        assert {k: d["fold"] for k, d in documents.items()} == folds(groups(cases), 3)
        assert all(report[k] == v for k, v in summarize(documents).items())
        assert report["published"] == 0 and report["pooled"]["layers"]["publication"] is None
        for case in cases:
            d = documents[case["document_sha256"]]
            assert d["reference"] == len(case["reference"])
            assert d["engines"]["hybrid"] == d["layers"]["cell"]
            assert all(e["tp"] + e["fn"] == 2 * d["reference"] for e in d["engines"].values())
    counts = report["pooled"]["layers"]
    assert counts["page"]["fn"] == 0 and counts["table"]["fn"] == 1
    assert counts["cell"]["fn"] == 6 and counts["cell"]["precision"] is None


def test_repaired_rows_do_not_change_independent_results():
    from copy import deepcopy
    from hashlib import sha256

    from evaluation.vertify_disclosures import SET, summarize, validate_trial
    from ingestion.intake import read_json

    manifest = read_json(SET)
    wrong = deepcopy(manifest)
    wrong["reader"] = "0" * 64
    with pytest.raises(ValueError, match="Unfrozen"):
        validate_trial(wrong)
    report = read_json(SET.with_name("grouped_regression.json"))
    previous = read_json(SET.with_name("grouped_metrics.json"))
    assert report["use"] == "DEVELOPMENT" and report["reader"] != previous["reader"]
    assert report["manifest_sha256"] == sha256(SET.read_bytes()).hexdigest()
    docs = report["documents"]
    assert {k: d["fold"] for k, d in docs.items()} == validate_trial(manifest, development=True)
    assert all(report[k] == v for k, v in summarize(docs).items())
    assert all(d["reference"] == previous["documents"][k]["reference"] for k, d in docs.items())
    assert report["pooled"]["exact"] == report["pooled"]["reference"] == 3
    assert report["pooled"]["layers"]["cell"]["fp"] == 0 and report["published"] == 0


def test_layout_fingerprints_connect_across_unrelated_companies():
    template = "a" * 64
    a = entry(1, template_sha256=template)
    b = entry(2, template_sha256=template)
    c = entry(3, issuer="ZZ2", template_sha256="b" * 64)
    d = entry(4, template_sha256="c" * 64)
    with pytest.raises(ValueError, match="overlap"):
        check_split([a], [b, c])
    with pytest.raises(ValueError, match="Incomplete template"):
        check_split([a], [entry(9)])
    check_split([a], [d])
    result = folds([a, b, c, d], 2)
    assert result[a.document_sha256] == result[b.document_sha256] == result[c.document_sha256]
    assert result[d.document_sha256] != result[a.document_sha256]


def test_engine_gains_keep_regressions_and_duplicates_visible():
    from validation.grouped import reader_delta
    from validation.transfer import Reading

    a = Reading("1" * 64, 1, 5, "MEASURED", "a" * 64, "b" * 64)
    b = Reading("1" * 64, 1, 6, "INFERRED", "c" * 64, "d" * 64)
    wrong = Reading("1" * 64, 1, 5, "MEASURED", "a" * 64, "c" * 64)
    assert reader_delta([a, b], [a, wrong], [b, b]) == dict(
        gained=1, lost=1, extra_added=1, extra_removed=1
    )
    assert reader_delta([], [], [b]) == dict(gained=0, lost=0, extra_added=1, extra_removed=0)
    assert reader_delta([a], [a], [a]) == dict(gained=0, lost=0, extra_added=0, extra_removed=0)


def test_reader_comparison_distinguishes_exact_rows_from_stronger_evidence():
    from evaluation.vertify_disclosures import reader_counts
    from validation.transfer import Reading

    a = Reading("1" * 64, 1, 5, "MEASURED", "a" * 64, "b" * 64)
    b = Reading("1" * 64, 1, 7, "INFERRED", "c" * 64, "d" * 64)
    result = reader_counts([a, b], [a, a, b], ["B", "B", "C"])
    assert (result["exact"], result["proposed"], result["reference"]) == (2, 3, 2)
    assert result["exact_ab"] == 1
    assert result["complete"] == 0
    assert reader_counts([a, b], [b, a], ["B", "A"])["complete"] == 1
    with pytest.raises(ValueError):
        reader_counts([a], [a], [])


def test_reader_controls_are_not_successful_positive_documents():
    from evaluation.vertify_disclosures import reader_counts
    from validation.transfer import Reading

    a = Reading("1" * 64, 1, 5, "MEASURED", "a" * 64, "b" * 64)
    empty = reader_counts([], [], [])
    false_alarm = reader_counts([], [a], ["A"])
    assert empty["positive"] == empty["complete"] == empty["alarm"] == 0
    assert false_alarm["positive"] == false_alarm["exact_ab"] == 0
    assert false_alarm["alarm"] == 1
    assert reader_counts([a], [], [])["positive"] == 1


def test_pooled_reader_counts_keep_all_documents_and_false_alarms():
    from evaluation.vertify_disclosures import reader_totals

    docs = {
        "a": {"reader_counts": {"layout": {"reference": 5, "exact": 3, "alarm": 0}}},
        "b": {"reader_counts": {"layout": {"reference": 0, "exact": 0, "alarm": 1}}},
    }
    assert reader_totals(docs) == {"layout": {"reference": 5, "exact": 3, "alarm": 1}}
