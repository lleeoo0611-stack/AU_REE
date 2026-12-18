"""INV-01: preserve source text and normalize a single unambiguous value."""

import re
from dataclasses import dataclass
from decimal import Decimal, localcontext

from pydantic import Field, TypeAdapter

from domain.checks import component_conflicts
from schemas._base import StrictModel, Text
from schemas.ontology import WireDecimal
from schemas.policies import DomainConfig


class _Conversion(StrictModel):
    target: Text
    factors: dict[Text, WireDecimal] = Field(min_length=1)


@dataclass(frozen=True)
class Measurement:
    raw_value: str
    raw_unit: str
    normalized_value: Decimal
    normalized_unit: str


class UnitNormalizer:
    def __init__(self, domain: DomainConfig) -> None:
        self._units = TypeAdapter(dict[str, _Conversion]).validate_python(
            domain.rules["INV-01"]["conversions"]
        )
        for name, spec in self._units.items():
            if spec.factors.get(spec.target) != 1 or any(f <= 0 for f in spec.factors.values()):
                raise ValueError(f"UNIT_ERROR: invalid conversion factors for {name}")

    def resource_field(self, name: str, raw: str, unit: str) -> Measurement:
        kind = (
            "ore_mass"
            if name == "tonnage_mt"
            else "contained_mass"
            if name.startswith("contained")
            else "mass_grade"
        )
        return self.convert(kind, raw, unit, source_basis=name, target_basis=name)

    def component_issues(
        self, total: Decimal, role: str, text: str, unit: str | None
    ) -> tuple[str, ...]:
        """Screen a printed grade. This never supplies an absent basket definition."""
        if not unit:
            return ("UNRESOLVED_COMPONENT",)
        try:
            raw = text.strip().removesuffix(unit).strip()
            value = self.resource_field(role, raw, unit).normalized_value
        except ValueError:
            return ("UNRESOLVED_COMPONENT",)
        return component_conflicts(
            total,
            without_cerium=value if role == "treo_no_ce_ppm" else None,
            magnetic=value if role == "mreo_ppm" else None,
        )

    def convert(
        self,
        quantity: str,
        raw_value: str,
        raw_unit: str,
        *,
        source_basis: str | None = None,
        target_basis: str | None = None,
    ) -> Measurement:
        """Only change units. Never infer a missing analyte or convert an element to an oxide."""
        if quantity == "mass_grade" and (not source_basis or not source_basis.strip()):
            raise ValueError("UNIT_ERROR: mass grade requires an explicit basis")
        if source_basis != target_basis:
            raise ValueError("UNIT_ERROR: different analyte or basis")
        if not isinstance(raw_value, str) or not re.fullmatch(
            r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", raw_value.strip()
        ):
            raise ValueError("UNIT_ERROR: expected nonnegative fixed-point text")
        if not isinstance(raw_unit, str):
            raise ValueError("UNIT_ERROR: unit required")
        unit = raw_unit.strip().replace("²", "2")
        try:
            spec = self._units[quantity]
            factor = spec.factors[unit]
        except KeyError as exc:
            raise ValueError(f"UNIT_ERROR: unsupported {quantity} unit {raw_unit!r}") from exc
        number = Decimal(raw_value.replace(",", ""))
        with localcontext() as ctx:
            ctx.prec = len(number.as_tuple().digits) + len(factor.as_tuple().digits)
            normalized = number * factor
        return Measurement(raw_value, raw_unit, normalized, spec.target)
