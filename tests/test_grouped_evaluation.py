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
