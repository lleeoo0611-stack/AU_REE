from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from ._base import StrictModel, Text
from .scalars import Signed


class Document(StrictModel):
    document_id: UUID
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    title: Text
    source_type: Literal["LOCAL_PDF", "LICENSED_PDF", "GOVERNMENT_REPORT", "GIS_LAYER"]
    source_url: str | None = None
    published_at: AwareDatetime
    local_path: Text
    license_status: Literal["VERIFIED", "RESTRICTED", "UNKNOWN"] = "UNKNOWN"
    external_llm_allowed: bool = False
    parse_status: Literal[
        "REGISTERED",
        "PARSE_PENDING",
        "PARSED",
        "EXTRACTED",
        "VALIDATED",
        "APPROVED",
        "DUPLICATE_CONTENT",
        "FAILED_PARSE",
        "FAILED_EXTRACTION",
        "FAILED_VALIDATION",
        "REVIEW_REQUIRED",
        "LICENSE_RESTRICTED",
    ] = "REGISTERED"

    @model_validator(mode="after")
    def check_permission(self) -> Self:
        if self.external_llm_allowed and self.license_status != "VERIFIED":
            raise ValueError("external processing requires verified rights")
        return self


class Evidence(StrictModel):
    evidence_id: UUID
    document_id: UUID
    page_number: int = Field(ge=1)
    table_id: str | None = None
    row_label: str | None = None
    column_header: str | None = None
    bounding_box: list[Signed] | None = Field(default=None, min_length=4, max_length=4)
    field_name: Text
    raw_value: Text
    raw_unit: str | None = None
    normalized_value: Signed | None = None
    normalized_unit: str | None = None
    extraction_method: Literal["DOCLING", "OCR", "LLM", "MANUAL", "DERIVED"]
    extraction_version: Text
    model_id: str | None = None
