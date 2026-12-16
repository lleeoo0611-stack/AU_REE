"""W2.5. Reproducible, field-scoped manual reference set, never approved estimates."""

from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID, uuid5

from pydantic import AwareDatetime, Field, model_validator

from schemas import Evidence, MineralResource
from schemas._base import StrictModel, Text
from schemas.scalars import Nonnegative
from validation.units import UnitNormalizer

from .pilot import Pilot, Source, Split
from .registry import content_id

Digest = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class Sample(StrictModel):
    key: str = Field(pattern="^[A-Za-z0-9_-]+$")
    issuer: Text
    project_ids: list[UUID] = Field(min_length=1)
    title: Text
    published_at: AwareDatetime | None
    url: Source
    sha256: Digest | None
    split: Split
    status: Literal["ANNOTATED", "EXCLUDED", "CANDIDATE"]
    note: Text


class Corpus(StrictModel):
    documents: list[Sample]

    def check_split(self, pilot: Pilot) -> None:
        projects = {p.project_id: p for p in pilot.candidates}
        counts: Counter[Split] = Counter()
        keys: set[str] = set()
        urls: set[str] = set()
        hashes: set[str] = set()
        for d in self.documents:
            if d.key in keys or d.url in urls or (d.sha256 and d.sha256 in hashes):
                raise ValueError("Duplicate document reference")
            keys.add(d.key)
            urls.add(d.url)
            if d.sha256:
                hashes.add(d.sha256)
            for pid in d.project_ids:
                p = projects.get(pid)
                if not p or p.split != d.split or p.issuer != d.issuer:
                    raise ValueError("Unknown or overlapping project")
            if d.split == "development":
                if d.status == "CANDIDATE" or not d.sha256 or not d.published_at:
                    raise ValueError("Missing development evidence")
            elif d.status != "CANDIDATE":
                raise ValueError("Development material in unseen split")
            if d.status != "EXCLUDED":
                counts[d.split] += 1
        if (
            counts["development"] != 5
            or counts["validation"] != 5
            or not 5 <= counts["holdout"] <= 10
        ):
            raise ValueError("Invalid split sizes")


class Row(StrictModel):
    label: Literal["Measured", "Indicated", "Inferred", "Total", "TOTAL", "Sub-total"]
    tonnes: Text
    treo: Text
    contained: Text | None
    missing_reason: Literal["NOT_REPORTED"] | None
    tonnage_mt: Nonnegative
    treo_ppm: Nonnegative
    contained_treo_kt: Nonnegative | None
    treo_no_ce_ppm: Nonnegative | None
    mreo_pct_of_treo: Nonnegative | None = Field(le=100)

    @model_validator(mode="after")
    def absence(self) -> Self:
        if (self.contained is None) != (self.missing_reason is not None) or (
            self.contained is None
        ) != (self.contained_treo_kt is None):
            raise ValueError("Unexplained absence")
        return self


class Table(StrictModel):
    project_id: UUID
    deposit_scope: Text
    scenario: Text
    estimate_label: Text
    table: Text
    page: int = Field(ge=1)
    cutoff: Text | None
    footnote: Text
    mass_header: Literal["Tonnes", "Material", "M Tonnes"]
    grade_unit: Literal["%", "ppm"]
    rows: list[Row] = Field(min_length=1)


class Gold(StrictModel):
    sha256: Digest
    jorc: Text
    tables: list[Table] = Field(min_length=1)


def read_gold(item: Sample, folder: Path) -> Gold:
    if item.status != "ANNOTATED":
        raise ValueError("Only annotated development files may be replayed")
    gold = Gold.model_validate_json((folder / f"{item.key}.gold.json").read_bytes())
    if gold.sha256 != item.sha256 or {t.project_id for t in gold.tables} != set(item.project_ids):
        raise ValueError("Annotation/source conflict")
    return gold


def check_gold(
    corpus: Corpus, folder: Path, units: UnitNormalizer
) -> Iterator[tuple[MineralResource, list[Evidence]]]:
    seen: set[UUID] = set()
    for item in corpus.documents:
        if item.status != "ANNOTATED":
            continue
        gold = read_gold(item, folder)
        doc = content_id(gold.sha256)
        for table in gold.tables:
            estimate = uuid5(doc, f"{table.page}/{table.table}/{table.scenario}")
            for row in table.rows:
                resource_id = uuid5(estimate, row.label)
                if resource_id in seen:
                    raise ValueError("Duplicate gold row")
                seen.add(resource_id)
                values = [
                    ("tonnage_mt", "ore_mass", table.mass_header, row.tonnes, "Mt", row.tonnage_mt),
                    ("treo_ppm", "mass_grade", "TREO", row.treo, table.grade_unit, row.treo_ppm),
                    (
                        "contained_treo_kt",
                        "contained_mass",
                        "TREO t",
                        row.contained,
                        "t",
                        row.contained_treo_kt,
                    ),
                ]
                if row.treo_no_ce_ppm is not None:
                    values.append(
                        (
                            "treo_no_ce_ppm",
                            "mass_grade",
                            "TREO - CeO2",
                            str(row.treo_no_ce_ppm),
                            "ppm",
                            row.treo_no_ce_ppm,
                        )
                    )
                proof = []
                for field, quantity, header, raw, unit, expected in values:
                    if raw is None:
                        continue
                    result = units.convert(
                        quantity, raw, unit, source_basis=header, target_basis=header
                    )
                    if result.normalized_value != expected:
                        raise ValueError(f"{field}: normalized value differs")
                    proof.append(
                        Evidence(
                            evidence_id=uuid5(resource_id, field),
                            document_id=doc,
                            page_number=table.page,
                            table_id=table.table,
                            row_label=row.label,
                            column_header=header,
                            field_name=field,
                            raw_value=raw,
                            raw_unit=unit,
                            normalized_value=expected,
                            normalized_unit=result.normalized_unit,
                            extraction_method="MANUAL",
                            extraction_version="W2.5",
                        )
                    )
                if row.mreo_pct_of_treo is not None:
                    proof.append(
                        Evidence(
                            evidence_id=uuid5(resource_id, "mreo_pct_of_treo"),
                            document_id=doc,
                            page_number=table.page,
                            table_id=table.table,
                            row_label=row.label,
                            column_header="MREO",
                            field_name="mreo_pct_of_treo",
                            raw_value=str(row.mreo_pct_of_treo),
                            raw_unit="%TREO",
                            normalized_value=row.mreo_pct_of_treo / 100,
                            normalized_unit="fraction",
                            extraction_method="MANUAL",
                            extraction_version="W2.5",
                        )
                    )
                total = row.label.upper() == "TOTAL"
                subtotal = row.label == "Sub-total"
                resource = MineralResource.model_validate(
                    dict(
                        resource_id=resource_id,
                        estimate_set_id=estimate,
                        category="MEASURED_INDICATED" if subtotal else row.label.upper(),
                        row_type="TOTAL" if total else "SUBTOTAL" if subtotal else "DETAIL",
                        is_total=total,
                        tonnage_mt=row.tonnage_mt,
                        treo_ppm=row.treo_ppm,
                        contained_treo_kt=row.contained_treo_kt,
                        treo_no_ce_ppm=row.treo_no_ce_ppm,
                        oxide_basis="TREO",
                        evidence_ids=[e.evidence_id for e in proof],
                    )
                )
                yield resource, proof
