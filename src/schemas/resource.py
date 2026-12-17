from datetime import date
from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, model_validator

from domain.checks import component_conflicts, mass_balance

from ._base import StrictModel, Text
from .scalars import Basket, EvidenceIDs, Grade, Nonnegative, Positive

Status = Literal["PENDING", "VALIDATED", "APPROVED", "REVIEW_REQUIRED", "REJECTED"]


class EstimateSet(StrictModel):
    estimate_set_id: UUID
    deposit_id: UUID
    document_id: UUID
    resource_domain_id: Text
    effective_date: date
    published_at: AwareDatetime
    cutoff_value: Nonnegative | None = None
    cutoff_unit: str | None = None
    cutoff_basis: str | None = None
    scenario_id: Text
    is_primary_scenario: bool | None = None
    supersedes_id: UUID | None = None
    estimate_status: Literal["ACTIVE", "PARTIALLY_SUPERSEDED", "SUPERSEDED", "WITHDRAWN"]
    validation_status: Status = "PENDING"

    @model_validator(mode="after")
    def check_link(self) -> Self:
        if self.supersedes_id == self.estimate_set_id:
            raise ValueError("estimate cannot supersede itself")
        return self


class MineralResource(StrictModel):
    resource_id: UUID
    estimate_set_id: UUID
    category: Literal[
        "MEASURED", "INDICATED", "INFERRED", "MEASURED_INDICATED", "TOTAL", "UNCLASSIFIED"
    ]
    row_type: Literal["DETAIL", "COMBINED_CATEGORY", "SUBTOTAL", "TOTAL"]
    is_total: bool
    tonnage_mt: Positive
    treo_ppm: Grade
    treo_no_ce_ppm: Grade | None = None
    mreo_ppm: Grade | None = None
    ndpr_ppm: Grade | None = None
    u_ppm: Grade | None = None
    th_ppm: Grade | None = None
    contained_treo_kt: Nonnegative | None = None
    contained_mreo_kt: Nonnegative | None = None
    oxide_basis: Text
    mreo_definition: Basket | None = None
    evidence_ids: EvidenceIDs
    validation_status: Status = "PENDING"

    @model_validator(mode="after")
    def check_category(self) -> Self:
        if self.is_total != (self.row_type == "TOTAL") or self.is_total != (
            self.category == "TOTAL"
        ):
            raise ValueError("INV-05: inconsistent total indicators")
        if self.row_type == "DETAIL" and self.category not in ("MEASURED", "INDICATED", "INFERRED"):
            raise ValueError("INV-05: detail requires a single resource class")
        if self.row_type == "COMBINED_CATEGORY" and self.category != "MEASURED_INDICATED":
            raise ValueError("INV-05: unexpected combined category")
        return self

    @model_validator(mode="after")
    def check_resource_values(self) -> Self:
        issues = component_conflicts(
            self.treo_ppm, without_cerium=self.treo_no_ce_ppm, magnetic=self.mreo_ppm
        )
        if issues:
            raise ValueError(issues[0])
        if self.contained_treo_kt is not None:
            result = mass_balance(self.tonnage_mt, self.treo_ppm, self.contained_treo_kt)
            if result.status != "PASS":
                raise ValueError(result.status)
        return self
