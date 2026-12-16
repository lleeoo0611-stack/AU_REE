"""Common domain wire types. Decimal values are strings on the JSON boundary."""

import re
from decimal import Decimal
from typing import Annotated, TypeVar
from uuid import UUID

from pydantic import AfterValidator, BeforeValidator, Field, PlainSerializer, WithJsonSchema

T = TypeVar("T")
NUMBER = r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?"


def _read_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal) and value.is_finite():
        return value
    if isinstance(value, str) and re.fullmatch("-?" + NUMBER, value):
        return Decimal(value)
    raise ValueError("expected a finite Decimal or fixed-point string")


def _unique(values: list[T]) -> list[T]:
    if len(set(values)) != len(values):
        raise ValueError("duplicate list entries")
    return values


def _wire(pattern: str) -> WithJsonSchema:
    return WithJsonSchema({"type": "string", "pattern": f"^{pattern}$"})


DecimalValue = Annotated[
    Decimal,
    Field(allow_inf_nan=False),
    BeforeValidator(_read_decimal),
    PlainSerializer(lambda d: format(d, "f"), return_type=str, when_used="json"),
]
Signed = Annotated[DecimalValue, _wire("-?" + NUMBER)]
Nonnegative = Annotated[DecimalValue, Field(ge=0), _wire(NUMBER)]
Positive = Annotated[DecimalValue, Field(gt=0), _wire(r"(?!0(?:\.0+)?$)" + NUMBER)]
Grade = Annotated[
    DecimalValue,
    Field(ge=0, le=1000000),
    _wire(r"(?:(?:0|[1-9][0-9]{0,5})(?:\.[0-9]+)?|1000000(?:\.0+)?)"),
]
EvidenceIDs = Annotated[
    list[UUID],
    Field(min_length=1, json_schema_extra={"uniqueItems": True}),
    AfterValidator(_unique),
]
Basket = Annotated[
    list[Annotated[str, Field(min_length=1)]],
    Field(min_length=1, json_schema_extra={"uniqueItems": True}),
    AfterValidator(_unique),
]
