import json
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from schemas import MineralResource, load_config
from validation.checks import check_cerium, mass_balance, treo_columns
from validation.metrics import resource_metrics

BASE = json.loads((Path(__file__).parents[1] / "fixtures/domain/examples.json").read_text())[
    "MineralResource"
]
CASES = load_config().domain.examples


def row(**changes):
    return MineralResource.model_validate_json(
        json.dumps(
            {**BASE, "resource_id": str(uuid4()), "validation_status": "APPROVED", **changes}
        )
    )


@pytest.mark.parametrize("case", ["T07", "T08", "T09"])
def test_mass_examples(case):
    x = CASES[case]
    outcome = mass_balance(D(x["tonnage_mt"]), D(x["treo_ppm"]), D(x.get("reported_kt", "120")))
    assert outcome.calculated_kt == D(x.get("expected_kt", outcome.calculated_kt))
    assert outcome.status == ("MASS_BALANCE_ERROR" if case == "T09" else "PASS")


@pytest.mark.parametrize(
    ("value", "status"), [(None, "NOT_REPORTED"), (D(0), "ZERO_DENOMINATOR_REVIEW")]
)
def test_no_false_pass(value, status):
    result = mass_balance(D("100"), D("1200"), value)
    assert result.relative_error is None
    assert result.status == status


def test_rounding_and_source_semantics():
    assert mass_balance(D(10), D(1450), D(15), report_increment_kt=D(1)).status == "ROUNDING_REVIEW"
    assert (
        mass_balance(D(10), D(1450), None, missing_reason="EXTRACTION_FAILED").status
        == "REVIEW_REQUIRED"
    )
    with pytest.raises(ValueError):
        mass_balance(D("NaN"), D(1), None)


@pytest.mark.parametrize(
    "header", ["TREO - CeO₂", "TREO | Excluding CeO2", "TREO (ex-Ce)", "TREO-CeO2 (ppm)"]
)
def test_t04_semantic_columns(header):
    for names in ([header, "TREO | Total | ppm", "MREO"], ["MREO", "% TREO", header]):
        mapped = treo_columns(names)
        assert mapped["treo_no_ce_ppm"] == header
        assert mapped["treo_ppm"] == names[1]


@pytest.mark.parametrize(
    "headers", [["TREO", "TREO"], ["TREO-CeO2"], ["TREO recovery"], ["TREO | ?", "TREO"]]
)
def test_unresolved_headers(headers):
    with pytest.raises(ValueError, match="HEADER_MAPPING_ERROR"):
        treo_columns(headers)


def test_cerium_precision():
    check_cerium(D(200), D(200))
    check_cerium(D(200), D("200.5"), epsilon=D("0.5"))
    with pytest.raises(ValueError, match="TREO_SEMANTIC_CONFLICT"):
        check_cerium(D(200), D(201))


def test_t10_reject_invalid_and_never_approve_failed_mass():
    with pytest.raises(ValidationError, match="MREO_EXCEEDS_TREO"):
        row(mreo_ppm="1300")
    with pytest.raises(ValidationError, match="MASS_BALANCE_ERROR"):
        row(contained_treo_kt="100")
    with pytest.raises(ValidationError, match="TREO_SEMANTIC_CONFLICT"):
        row(treo_no_ce_ppm="1201")


def test_t15_weight_by_content():
    x = CASES["T15"]
    rows = [
        row(**values, category=category, mreo_definition=["Nd2O3", "Pr6O11"])
        for category, values in zip(["INDICATED", "INFERRED"], x["rows"], strict=True)
    ]
    metrics = resource_metrics(rows)
    assert metrics.mreo_ratio == D(x["expected_fraction"])
    assert metrics.contained_mreo_kt == 24
    assert metrics.mi_ratio is None  # Measured is not disclosed.
    assert resource_metrics(rows, complete_partition=True).mi_ratio == D("0.90")


def test_mixed_baskets_or_partial_coverage():
    a = row(mreo_ppm="200", mreo_definition=["Nd2O3"])
    partial = resource_metrics([a, row(category="INFERRED")])
    assert partial.mreo_ratio is partial.contained_mreo_kt is None
    assert partial.mreo_coverage == D("0.5")
    b = row(category="INFERRED", mreo_ppm="110", mreo_definition=["Pr6O11"])
    with pytest.raises(ValueError, match="NOT_COMPARABLE"):
        resource_metrics([a, b])


def test_merged_categories_and_zero_denominator():
    combined = row(
        category="MEASURED_INDICATED",
        row_type="COMBINED_CATEGORY",
        treo_ppm="0",
        mreo_ppm="0",
        mreo_definition=["Nd2O3"],
    )
    inferred = row(category="INFERRED", treo_ppm="0", mreo_ppm="0", mreo_definition=["Nd2O3"])
    result = resource_metrics([combined, inferred], complete_partition=True)
    assert result.mreo_ratio is None
    assert result.mi_ratio == D("0.5")


@pytest.mark.parametrize(
    "changes",
    [
        {"category": "TOTAL", "row_type": "TOTAL", "is_total": True},
        {"category": "UNCLASSIFIED", "row_type": "SUBTOTAL"},
        {"category": "MEASURED_INDICATED", "row_type": "COMBINED_CATEGORY"},
        {"validation_status": "PENDING"},
        {"estimate_set_id": str(uuid4())},
        {},
    ],
)
def test_avoid_overlap(changes):
    with pytest.raises(ValueError):
        resource_metrics([row(), row(**changes)])


def test_t15_separate_preselected_domains():
    from schemas import EstimateSet

    spec = json.loads((Path(__file__).parents[1] / "fixtures/domain/examples.json").read_text())[
        "EstimateSet"
    ]

    def estimate(domain):
        return EstimateSet.model_validate_json(
            json.dumps(
                {
                    **spec,
                    "estimate_set_id": str(uuid4()),
                    "resource_domain_id": domain,
                    "is_primary_scenario": True,
                    "validation_status": "APPROVED",
                }
            )
        )

    a, b = estimate("A"), estimate("B")
    rows = [
        row(**values, estimate_set_id=str(e.estimate_set_id), mreo_definition=["Nd2O3"])
        for e, values in zip([a, b], CASES["T15"]["rows"], strict=True)
    ]
    assert resource_metrics(rows, selected_sets=[a, b]).mreo_ratio == D("0.24")
    with pytest.raises(ValueError, match="ESTIMATE_CONFLICT"):
        resource_metrics(rows, selected_sets=[a, b.model_copy(update={"resource_domain_id": "A"})])
    with pytest.raises(ValueError, match="ESTIMATE_CONFLICT"):
        resource_metrics(
            rows, selected_sets=[a, b.model_copy(update={"is_primary_scenario": False})]
        )
