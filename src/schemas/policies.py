"""Validate declarative safeguards without evaluating any domain operations."""

from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from ._base import Disabled, Enabled, Name, StrictModel, Text, Versioned


class DomainPolicy(StrictModel):
    approved_status: Literal["APPROVED"]
    on_failure: Literal["REVIEW_REQUIRED"]
    on_unknown: Literal["REVIEW_REQUIRED"]
    review_queue: Literal["data/review/review_queue.json"]
    write_failed_to_geopackage: Disabled
    reject_non_finite: Enabled
    preserve_original_evidence: Enabled
    prohibit_silent_imputation: Enabled


# Check the operation bound to each ID and the non-negotiable safety switches.
# Operation-specific data (unit factors, categories, etc.) stays in the YAML.
OPERATIONS = {
    "INV-01": "NORMALIZE_UNITS",
    "INV-02": "CHECK_TREO_HEADERS",
    "INV-03": "CHECK_MREO_SUBSET",
    "INV-04": "CHECK_CONTAINED_TREO",
    "INV-05": "CHECK_RESOURCE_PARTITION",
    "INV-06": "SELECT_AS_OF_ESTIMATES",
    "INV-07": "CONTAINED_WEIGHTED_MREO_RATIO",
    "INV-08": "HIGH_CONFIDENCE_TONNAGE_RATIO",
    "INV-09": "SPATIAL_MEASUREMENT",
    "INV-10": "PRESERVE_MISSING",
    "INV-11": "REQUIRE_SOURCE_EVIDENCE",
}

SAFEGUARDS: dict[str, dict[str, object]] = {
    "INV-01": {"require_matching_analyte_and_basis": True},
    "INV-02": {"allow_fixed_column_index": False, "swap_requires_header_evidence": True},
    "INV-03": {"inclusive_upper_field": "treo_ppm", "when_present": "mreo_ppm"},
    "INV-04": {
        "inclusive": True,
        "compare_before_rounding": True,
        "denominator": "REPORTED_VALUE",
        "accept_derived_as_reported": False,
        "on_extraction_failure": "REVIEW_REQUIRED",
    },
    "INV-05": {"require_complete_disjoint_categories_for_total_check": True},
    "INV-06": {
        "required_validation_status": "APPROVED",
        "require_primary_scenario": True,
        "require_disjoint_coverage": True,
        "require_effective_and_published_by_cutoff": True,
        "apply_supersession_as_of_cutoff": True,
        "table_type": "MINERAL_RESOURCE",
        "exclude_is_total": True,
    },
    "INV-07": {"require_same_coverage": True, "require_compatible_oxide_baskets": True},
    "INV-08": {"on_incomplete_or_zero": "INSUFFICIENT_DATA"},
    "INV-09": {"storage": "EPSG:7844", "equal_area": "EPSG:9473"},
    "INV-10": {"fill_zero": False, "require_reason": True},
    "INV-11": {
        "minimum_count": 1,
        "require_resolved_references": True,
        "require_per_critical_field": True,
    },
}


class DomainConfig(Versioned):
    ontology: Literal["ontology.yaml"]
    policy: DomainPolicy
    rules: dict[str, dict[Name, object]]
    examples: dict[Name, dict[Name, object]]

    @model_validator(mode="after")
    def check_rules(self) -> Self:
        if diff := OPERATIONS.keys() ^ self.rules.keys():
            raise ValueError(f"rules.{min(diff)}: missing or unexpected rule")
        for key, rule in self.rules.items():
            required = {"operation": OPERATIONS[key], **SAFEGUARDS[key]}
            for attribute, expected in required.items():
                actual = rule.get(attribute)
                if type(actual) is not type(expected) or actual != expected:
                    raise ValueError(f"rules.{key}.{attribute}: expected {expected!r}")
        limit = self.rules["INV-04"].get("absolute_relative_error_max")
        try:
            valid = isinstance(limit, str) and Decimal(limit) == Decimal("0.02")
        except InvalidOperation:
            valid = False
        if not valid:
            raise ValueError("rules.INV-04.absolute_relative_error_max: expected decimal 0.02")
        return self


class Offline(StrictModel):
    provider: Literal["mock"]
    fixtures_path: Text
    on_fixture_missing: Literal["ERROR"]
    allow_network: Disabled
    allow_live_fallback: Disabled


class Model(StrictModel):
    provider: Text
    model: Text


class Routing(Model):
    on_low_confidence: Literal["KEEP_PAGE"]
    on_unclassified: Literal["KEEP_PAGE"]


class Extraction(Model):
    structured_outputs: Enabled
    preserve_raw_values: Enabled
    require_source_locations: Enabled


class Escalation(StrictModel):
    enabled: bool
    provider: Text
    model: Text | None
    max_attempts: Annotated[int, Field(ge=0, le=1)]
    triggers: list[Name] = Field(min_length=1)
    on_unavailable: Literal["REVIEW_REQUIRED"]
    on_exhausted: Literal["REVIEW_REQUIRED"]
    revalidate_all: Enabled
    preserve_failed_attempts: Enabled


class Security(StrictModel):
    require_explicit_live_mode: Enabled
    require_verified_license: Enabled
    require_external_llm_permission: Enabled
    deny_when_unknown: Enabled
    api_key_env: Name
    log_raw_document: Disabled
    log_credentials: Disabled


class FailurePolicy(StrictModel):
    on_permission_denied: Literal["LICENSE_RESTRICTED"]
    on_missing_evidence: Literal["REVIEW_REQUIRED"]
    on_layout_failure: Literal["REPARSE_OR_OCR"]
    on_source_not_reported: Literal["KEEP_NULL_WITH_REASON"]
    on_other_validation_failure: Literal["REVIEW_REQUIRED"]
    review_queue: Text
    retry_scope: Literal["PER_RECORD_ACROSS_RESTARTS"]


class LLMSettings(StrictModel):
    mode: Literal["mock"]
    offline: Offline
    routing: Routing
    extraction: Extraction
    escalation: Escalation
    security: Security
    policy: FailurePolicy


class LLMConfig(Versioned):
    llm: LLMSettings
