"""Validate the schema language and its references, not individual mining records."""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Self, get_args
from uuid import UUID

from pydantic import BeforeValidator, Field, NonNegativeInt, model_validator

from ._base import Enabled, Name, StrictModel, Text, Versioned

Kind = Literal[
    "uuid", "str", "bool", "int", "decimal", "date", "datetime", "geometry", "enum", "list"
]

# The v3.1 graph topology is fixed; fields and enum members come from the YAML.
ENDPOINTS = {
    "OWNS": ("Company", "Project"),
    "HOSTS": ("Project", "Deposit"),
    "COVERS": ("Project", "Tenement"),
    "HAS_ESTIMATE": ("Deposit", "EstimateSet"),
    "CONTAINS": ("EstimateSet", "MineralResource"),
    "SUPERSEDES": ("EstimateSet", "EstimateSet"),
    "REPORTED_IN": ("EstimateSet", "Document"),
    "SUPPORTED_BY": ("MineralResource", "Evidence"),
    "LOCATED_IN": ("Evidence", "Document"),
    "NEAR_INFRA": ("Project", "Infrastructure"),
    "LOCATED_WITHIN": ("Deposit", "Tenement"),
}
ENTITY_NAMES = {name for pair in ENDPOINTS.values() for name in pair}


class Contract(StrictModel):
    extra_fields: Literal["forbid"]
    required_by_default: Enabled
    nullable_means: Literal["OPTIONAL_DEFAULT_NULL"]
    decimal_wire_format: Literal["FINITE_DECIMAL_STRING"]
    datetime: Literal["ISO8601_WITH_OFFSET"]
    date: Literal["ISO8601_DATE"]
    geometry_wire_format: Literal["GEOJSON_GEOMETRY_OBJECT"]
    geometry_crs: Literal["EPSG:7844"]
    coordinate_order: list[Name]
    primary_key: Literal["STABLE_UUID"]
    id_policy: Literal["REUSE_REGISTERED_UUID_ON_REPLAY"]
    scalar_types: list[Kind]
    reference_format: Literal["Entity.field"]

    @model_validator(mode="after")
    def check_types(self) -> Self:
        kinds = set(self.scalar_types)
        if kinds != set(get_args(Kind)) or len(kinds) != len(self.scalar_types):
            raise ValueError("scalar_types must contain each supported type once")
        if self.coordinate_order != ["longitude", "latitude"]:
            raise ValueError("coordinate_order must be longitude, latitude")
        return self


def _decimal(value: object) -> Decimal:
    if not isinstance(value, str):
        raise ValueError("expected a decimal string")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("invalid decimal string") from exc
    if not result.is_finite():
        raise ValueError("expected a finite decimal")
    return result


WireDecimal = Annotated[Decimal, BeforeValidator(_decimal)]


class FieldSpec(StrictModel):
    type: Kind
    nullable: bool = False
    default: object = None
    enum: Name | None = None
    items: Kind | None = None
    ref: Text | None = None
    min: int | WireDecimal | None = None
    max: int | WireDecimal | None = None
    exclusive_min: WireDecimal | None = None
    min_length: NonNegativeInt | None = None
    max_length: NonNegativeInt | None = None
    unique: bool = False
    pattern: Text | None = None
    unit: Text | None = None
    kinds: (
        list[Literal["Point", "LineString", "MultiLineString", "Polygon", "MultiPolygon"]] | None
    ) = None

    def _check_shape(self, path: str) -> None:
        for attribute, kind in (("enum", "enum"), ("items", "list"), ("kinds", "geometry")):
            if (self.type == kind) != bool(getattr(self, attribute)):
                raise ValueError(f"{path}.{attribute}: required only for {kind}")
        if self.items in ("list", "geometry", "enum"):
            raise ValueError(f"{path}.items: expected a primitive element type")
        if self.ref and (self.items or self.type) != "uuid":
            raise ValueError(f"{path}.ref: foreign keys must use UUIDs")
        if self.unique and self.type != "list":
            raise ValueError(f"{path}.unique: only valid on lists")
        if self.min_length is not None or self.max_length is not None:
            if self.type not in ("str", "list"):
                raise ValueError(f"{path}.min_length: expected str or list")
            if self.max_length is not None and (self.min_length or 0) > self.max_length:
                raise ValueError(f"{path}.max_length: smaller than min_length")
        if self.pattern is not None:
            if self.type != "str":
                raise ValueError(f"{path}.pattern: expected str")
            try:
                re.compile(self.pattern)
            except re.error as exc:
                raise ValueError(f"{path}.pattern: invalid regular expression") from exc
        for key in ("min", "max", "exclusive_min"):
            bound = getattr(self, key)
            if bound is not None and not (
                (self.type == "decimal" and isinstance(bound, Decimal))
                or (self.type == "int" and type(bound) is int)
            ):
                raise ValueError(f"{path}.{key}: bound does not match {self.type}")
        if self.min is not None and self.exclusive_min is not None:
            raise ValueError(f"{path}.exclusive_min: conflicts with min")
        if self.max is not None and (
            (self.min is not None and self.min > self.max)
            or (self.exclusive_min is not None and self.exclusive_min >= self.max)
        ):
            raise ValueError(f"{path}.max: empty interval")

    def _valid_scalar(self, kind: Kind, value: object) -> bool:
        if kind == "bool":
            return type(value) is bool
        if kind == "int":
            return type(value) is int
        if not isinstance(value, str):
            return False
        if kind == "str":
            return self.pattern is None or re.search(self.pattern, value) is not None
        if kind == "uuid":
            UUID(value)
        elif kind == "date":
            date.fromisoformat(value)
        elif kind == "datetime":
            return datetime.fromisoformat(value).utcoffset() is not None
        elif kind == "decimal":
            _decimal(value)
        else:
            return False
        return True

    def _valid_default(self, enums: dict[str, list[str]]) -> bool:
        value = self.default
        if value is None:
            return self.nullable
        if self.nullable:  # v3.1 specifies OPTIONAL_DEFAULT_NULL.
            return False
        if self.enum is not None:
            return value in enums[self.enum]
        if isinstance(value, str | list) and (
            len(value) < (self.min_length or 0)
            or (self.max_length is not None and len(value) > self.max_length)
        ):
            return False
        if self.items is not None:
            return (
                isinstance(value, list)
                and all(self._valid_scalar(self.items, item) for item in value)
                and (not self.unique or len(set(value)) == len(value))
            )
        if not self._valid_scalar(self.type, value):
            return False
        if self.type in ("decimal", "int"):
            number = Decimal(str(value))
            return (
                (self.min is None or number >= self.min)
                and (self.exclusive_min is None or number > self.exclusive_min)
                and (self.max is None or number <= self.max)
            )
        return True

    def check(self, path: str, enums: dict[str, list[str]], keys: set[str]) -> None:
        self._check_shape(path)
        if self.enum is not None and self.enum not in enums:
            raise ValueError(f"{path}.enum: unknown enumeration {self.enum}")
        if self.ref is not None and self.ref not in keys:
            raise ValueError(f"{path}.ref: expected Entity.primary_key")
        if "default" in self.model_fields_set:
            try:
                valid = self._valid_default(enums)
            except ValueError as exc:
                raise ValueError(f"{path}.default: {exc}") from exc
            if not valid:
                raise ValueError(f"{path}.default: invalid for this field")


class EntitySpec(StrictModel):
    table: Name
    primary_key: Name
    fields: dict[Name, FieldSpec] = Field(min_length=1)


class RelationSpec(StrictModel):
    source: Name
    target: Name
    table: Name | None = None
    derived_from: Text | None = None
    fields: dict[Name, FieldSpec] = Field(default_factory=dict)


class Ontology(Versioned):
    scope: list[Name]
    contract: Contract
    enums: dict[Name, list[Name]]
    entities: dict[Name, EntitySpec]
    relations: dict[Name, RelationSpec]

    @model_validator(mode="after")
    def check_links(self) -> Self:
        if set(self.scope) != {"WA", "SA"} or len(self.scope) != 2:
            raise ValueError("scope: expected WA and SA")
        for name, choices in self.enums.items():
            if not choices or len(choices) != len(set(choices)):
                raise ValueError(f"enums.{name}: empty or duplicate values")
        if set(self.enums.get("state", [])) != set(self.scope):
            raise ValueError("enums.state: must match scope")
        if diff := self.entities.keys() ^ ENTITY_NAMES:
            raise ValueError(f"entities.{min(diff)}: missing or unexpected entity")
        if diff := self.relations.keys() ^ ENDPOINTS.keys():
            raise ValueError(f"relations.{min(diff)}: missing or unexpected relation")

        keys = {f"{name}.{spec.primary_key}" for name, spec in self.entities.items()}
        foreign = self._check_entities(keys)
        self._check_relations(keys, foreign)
        self._check_initial_states()
        return self

    def _check_entities(self, keys: set[str]) -> dict[str, str]:
        tables: set[str] = set()
        foreign: dict[str, str] = {}
        for name, entity in self.entities.items():
            path = f"entities.{name}"
            if entity.table.casefold() in tables:
                raise ValueError(f"{path}.table: duplicate entity table")
            tables.add(entity.table.casefold())
            pk = entity.fields.get(entity.primary_key)
            if not pk or pk.type != "uuid" or pk.ref:
                raise ValueError(f"{path}.primary_key: expected a local UUID field")
            pk_path = f"{path}.fields.{entity.primary_key}"
            if pk.nullable:
                raise ValueError(f"{pk_path}.nullable: primary key cannot be nullable")
            if "default" in pk.model_fields_set:
                raise ValueError(f"{pk_path}.default: primary key cannot have a default")
            for field, spec in entity.fields.items():
                spec.check(f"{path}.fields.{field}", self.enums, keys)
                if spec.ref:
                    foreign[f"{name}.{field}"] = spec.ref.split(".")[0]

        return foreign

    def _check_relations(self, keys: set[str], foreign: dict[str, str]) -> None:
        for name, relation in self.relations.items():
            path = f"relations.{name}"
            source, target = ENDPOINTS[name]
            if relation.source != source:
                raise ValueError(f"{path}.source: expected {source}")
            if relation.target != target:
                raise ValueError(f"{path}.target: expected {target}")
            for field, spec in relation.fields.items():
                spec.check(f"{path}.fields.{field}", self.enums, keys)
            link = relation.derived_from
            if link is None:
                if not relation.table or name == "SUPPORTED_BY":
                    raise ValueError(f"{path}.derived_from: missing reference")
            elif link not in foreign or {link.split(".")[0], foreign[link]} != {source, target}:
                raise ValueError(
                    f"{path}.derived_from: expected a foreign key linking both endpoints"
                )

    def _check_initial_states(self) -> None:
        for entity, field, default in (
            ("Document", "external_llm_allowed", False),
            ("Document", "license_status", "UNKNOWN"),
            ("EstimateSet", "validation_status", "PENDING"),
            ("MineralResource", "validation_status", "PENDING"),
        ):
            spec = self.entities[entity].fields.get(field)
            if spec is None or type(spec.default) is not type(default) or spec.default != default:
                raise ValueError(f"entities.{entity}.fields.{field}.default: unsafe initial state")
