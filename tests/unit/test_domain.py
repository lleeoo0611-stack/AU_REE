import json
from decimal import Decimal
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from schemas import MineralResource, load_config
from schemas.export import MODELS, schema_for

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = json.loads((ROOT / "tests/fixtures/domain/examples.json").read_text())
ONTOLOGY = load_config(ROOT / "config").ontology


def test_model_inventory():
    assert MODELS.keys() == EXAMPLES.keys() == ONTOLOGY.entities.keys()


@pytest.mark.parametrize("name", EXAMPLES)
def test_contract_and_wire_roundtrip(name):
    model = MODELS[name]
    schema = schema_for(model, ONTOLOGY)
    assert schema == json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    record = model.model_validate_json(json.dumps(EXAMPLES[name]))
    validator.validate(EXAMPLES[name])
    validator.validate(record.model_dump(mode="json"))
    assert model.model_validate_json(record.model_dump_json()) == record
    fields = ONTOLOGY.entities[name].fields
    assert fields.keys() == model.model_fields.keys() == schema["properties"].keys()
    for key, spec in fields.items():
        required = not spec.nullable and "default" not in spec.model_fields_set
        assert model.model_fields[key].is_required() == required
        assert (key in schema["required"]) == required
        prop = schema["properties"][key]
        assert ("anyOf" in prop and {"type": "null"} in prop["anyOf"]) == spec.nullable
        if spec.enum:
            assert prop["enum"] == ONTOLOGY.enums[spec.enum]
        if spec.unit:
            assert prop["x-unit"] == spec.unit
        if "default" in spec.model_fields_set:
            assert getattr(record, key) == spec.default
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps({**EXAMPLES[name], "unexpected": 1}))


@pytest.mark.parametrize(
    ("name", "changes"),
    [
        ("Document", {"sha256": "bad"}),
        ("Document", {"external_llm_allowed": True}),
        ("Document", {"published_at": "2025-04-03T01:00:00"}),
        ("Company", {"company_id": "bad"}),
        ("Project", {"state": "NT"}),
        ("Project", {"geometry": {"type": "Point", "coordinates": [-30, 121]}}),
        ("Project", {"geometry": {"type": "LineString", "coordinates": [[1, 2], [2, 3]]}}),
        (
            "Tenement",
            {"geometry": {"type": "Polygon", "coordinates": [[[1, 1], [2, 1], [2, 2], [1, 2]]]}},
        ),
        ("Tenement", {"valid_from": "2025-10-01", "valid_to": "2025-09-01"}),
        ("EstimateSet", {"supersedes_id": EXAMPLES["EstimateSet"]["estimate_set_id"]}),
        ("Evidence", {"page_number": 0}),
        ("Evidence", {"bounding_box": ["0", "1"]}),
        ("MineralResource", {"tonnage_mt": "0"}),
        ("MineralResource", {"treo_ppm": 123}),
        ("MineralResource", {"treo_ppm": "-0.1"}),
        ("MineralResource", {"mreo_ppm": "NaN"}),
        ("MineralResource", {"treo_ppm": "1000001"}),
        ("MineralResource", {"category": "PROBABLE"}),
        ("MineralResource", {"evidence_ids": []}),
        ("MineralResource", {"evidence_ids": EXAMPLES["MineralResource"]["evidence_ids"] * 2}),
        ("MineralResource", {"row_type": "TOTAL"}),
        ("MineralResource", {"category": "TOTAL"}),
        ("MineralResource", {"is_total": True}),
        ("MineralResource", {"mreo_definition": ["Nd", "Nd"]}),
    ],
)
def test_invalid_records(name, changes):
    with pytest.raises(ValidationError):
        MODELS[name].model_validate_json(json.dumps({**EXAMPLES[name], **changes}))


def test_resource_retains_precision_and_nulls():
    row = MineralResource.model_validate_json(json.dumps(EXAMPLES["MineralResource"]))
    assert row.tonnage_mt == Decimal("100.00")
    assert row.model_dump(mode="json")["tonnage_mt"] == "100.00"
    assert row.u_ppm is row.th_ppm is None
