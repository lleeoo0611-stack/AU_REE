"""Regenerate v3.1 JSON Schema documents from the repository root."""

import json
from pathlib import Path
from typing import Any

from . import (
    Company,
    Deposit,
    Document,
    EstimateSet,
    Evidence,
    Infrastructure,
    MineralResource,
    Project,
    Tenement,
    load_config,
)
from ._base import StrictModel
from .ontology import Ontology

MODELS = {
    model.__name__: model
    for model in (
        Company,
        Project,
        Deposit,
        Tenement,
        Document,
        EstimateSet,
        MineralResource,
        Evidence,
        Infrastructure,
    )
}


def schema_for(model: type[StrictModel], ontology: Ontology) -> dict[str, Any]:
    name = model.__name__
    schema = model.model_json_schema()
    spec = ontology.entities[name]
    props = schema["properties"]
    if props.keys() != spec.fields.keys():
        raise ValueError(f"{name}: fields differ from ontology")
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = f"urn:au-ree:{ontology.version}:{name}"
    schema["x-primary-key"] = spec.primary_key
    for key, field in spec.fields.items():
        prop = props[key]
        if field.enum and prop.get("enum") != ontology.enums[field.enum]:
            raise ValueError(f"{name}.{key}: enum differs from ontology")
        if field.unit:
            prop["x-unit"] = field.unit
        if field.ref:
            prop["x-reference"] = field.ref
        if field.kinds:
            prop["x-crs"] = ontology.contract.geometry_crs
        if "default" in field.model_fields_set:
            prop["default"] = field.default
    return schema


def export(directory: Path = Path("schemas")) -> None:
    ontology = load_config().ontology
    directory.mkdir(parents=True, exist_ok=True)
    for name, model in MODELS.items():
        schema = schema_for(model, ontology)
        (directory / f"{name}.schema.json").write_text(
            json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    export()
