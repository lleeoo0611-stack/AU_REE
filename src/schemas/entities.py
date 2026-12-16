"""Typed v3.1 records. Use model_validate_json for the canonical wire format."""

from datetime import date
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from ._base import StrictModel, Text
from .scalars import EvidenceIDs, Nonnegative
from .spatial import Area, Geometry, Location

State = Literal["WA", "SA"]


class Company(StrictModel):
    company_id: UUID
    company_name: Text
    asx_ticker: str | None = None
    aliases: list[str] = Field(default_factory=list)


class Project(StrictModel):
    project_id: UUID
    project_name: Text
    state: State
    development_stage: Literal[
        "EXPLORATION",
        "RESOURCE_DEFINITION",
        "SCOPING",
        "PFS",
        "DFS",
        "DEVELOPMENT",
        "PRODUCTION",
        "UNKNOWN",
    ]
    aliases: list[str] = Field(default_factory=list)
    geometry: Location | None = None
    geometry_source: str | None = None


class Deposit(StrictModel):
    deposit_id: UUID
    deposit_name: Text
    geology_type: Literal[
        "IONIC_ADSORPTION",
        "CLAY_HOSTED_UNCONFIRMED",
        "CARBONATITE",
        "ALKALINE_INTRUSION",
        "MINERAL_SANDS",
        "OTHER",
        "UNKNOWN",
    ]
    extraction_mechanism: Literal["ION_EXCHANGE", "OTHER", "UNKNOWN"]
    classification_status: Literal["VERIFIED", "PROVISIONAL", "UNKNOWN"]
    geometry: Location | None = None
    evidence_ids: EvidenceIDs

    @model_validator(mode="after")
    def adsorption_requires_evidence(self) -> Self:
        if self.geology_type == "IONIC_ADSORPTION" and (
            self.extraction_mechanism != "ION_EXCHANGE" or self.classification_status != "VERIFIED"
        ):
            raise ValueError("ionic adsorption requires verified ion exchange")
        return self


class Tenement(StrictModel):
    tenement_id: UUID
    jurisdiction: State
    official_tenement_number: Text
    tenement_type: Text
    tenement_status: Text
    valid_from: date | None = None
    valid_to: date | None = None
    area_km2: Nonnegative | None = None
    geometry: Area
    source_layer_version: Text

    @model_validator(mode="after")
    def check_period(self) -> Self:
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            raise ValueError("valid_to precedes valid_from")
        return self


class Infrastructure(StrictModel):
    infrastructure_id: UUID
    infrastructure_name: Text
    infrastructure_type: Literal["PORT", "RAILWAY", "TRANSMISSION_GRID", "WATER_SOURCE"]
    geometry: Geometry
    operational_status: str | None = None
    source_layer: Text
    source_version: Text
