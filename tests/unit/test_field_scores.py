from dataclasses import replace
from decimal import Decimal

import pytest

from validation.field_scores import Fact, score

F = Fact(
    "project",
    "doc_sha",
    "domain",
    "scenario",
    2,
    "table",
    "Indicated",
    "treo_ppm",
    Decimal("1200"),
    "ppm",
)


@pytest.mark.parametrize(
    "field", ["project", "digest", "scope", "scenario", "category", "unit", "field", "table"]
)
def test_wrong_identity_is_false_positive_and_false_negative(field):
    result = score([F], [replace(F, **{field: "other"})])
    assert (result["tp"], result["fp"], result["fn"]) == (0, 1, 1)
    assert result["f1"] == 0


def test_multiset_and_rejection_counts():
    result = score([F, replace(F, value=Decimal(500))], [F, F])
    assert result["tp"] == result["fp"] == result["fn"] == 1
    assert result["recall"] == result["precision"] == result["f1"] == 0.5
    assert score([F], [])["fn"] == 1
    assert score([F], [])["precision"] is None
    assert score([], [])["recall"] is None
