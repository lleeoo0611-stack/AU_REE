"""W1.1 configuration checks only. Never write to the repository's config directory."""

from decimal import Decimal
from pathlib import Path
from shutil import copytree

import pytest
import yaml

from schemas import ConfigError, load_config

CONFIG = Path(__file__).resolve().parents[2] / "config"
ONTOLOGY = "ontology.yaml"
DOMAIN = "domain_invariants.yaml"
LLM = "llm.yaml"


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    return copytree(CONFIG, tmp_path / "config")


def test_checked_in_ontology() -> None:
    config = load_config(CONFIG)
    ontology = config.ontology
    assert ontology.version == config.domain.version == config.llm.version == "3.1"
    assert len(ontology.entities) == 9
    assert len(ontology.relations) == 11
    assert ontology.enums["state"] == ["WA", "SA"]
    assert ontology.entities["Document"].fields["external_llm_allowed"].default is False
    assert ontology.entities["Project"].fields["aliases"].default == []
    resource = ontology.entities["MineralResource"]
    assert resource.fields["treo_ppm"].max == Decimal("1000000")
    assert resource.fields["treo_no_ce_ppm"].nullable
    assert resource.fields["evidence_ids"].ref == "Evidence.evidence_id"
    assert ontology.relations["SUPPORTED_BY"].derived_from == "MineralResource.evidence_ids"


def test_checked_in_policy() -> None:
    config = load_config(CONFIG)
    domain = config.domain
    assert set(domain.rules) == {f"INV-{i:02}" for i in range(1, 12)}
    assert domain.rules["INV-04"]["absolute_relative_error_max"] == "0.02"
    assert domain.rules["INV-04"]["inclusive"] is True
    assert domain.policy.write_failed_to_geopackage is False
    assert domain.policy.approved_status == "APPROVED"
    llm = config.llm.llm
    assert llm.mode == llm.offline.provider == "mock"
    assert not llm.offline.allow_network
    assert not llm.offline.allow_live_fallback
    assert llm.security.require_external_llm_permission
    assert llm.escalation.model is None
    assert llm.escalation.max_attempts == 1
    assert llm.escalation.on_unavailable == "REVIEW_REQUIRED"


@pytest.mark.parametrize("filename", [ONTOLOGY, DOMAIN, LLM])
def test_rejects_version_drift(config_dir: Path, filename: str) -> None:
    reject_change(config_dir, filename, "version", "3.2")


DELETE = object()


def reject_change(config_dir: Path, filename: str, key: str, value: object) -> None:
    path = config_dir / filename
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    *parents, leaf = key.split(".")
    parent = data
    for part in parents:
        parent = parent[part]
    if value is DELETE:
        del parent[leaf]
    else:
        parent[leaf] = value
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(config_dir)
    message = str(exc.value)
    assert filename in message
    assert key in message


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("entities", DELETE),
        ("entities.Infrastructure", DELETE),
        ("entities.Project.fields.geometry.kinds", ["Triangle"]),
        ("enums.validation_status", ["PENDING", "REJECTED"]),
        ("relations.NEAR_INFRA", DELETE),
        ("entities.MineralResource.fields.evidence_ids.min_length", 0),
        ("entities.Document.fields.license_status.default", "VERIFIED"),
        ("entities.Evidence.fields.page_number.min", "1"),
        ("entities.Company.fields.aliases.items", DELETE),
        ("entities.MineralResource.fields.treo_ppm.min", 1),
        ("entities.MineralResource.fields.treo_ppm.max", "Infinity"),
        ("entities.MineralResource.fields.treo_ppm.default", "1000000.0001"),
        ("contract.primary_key", "RANDOM"),
        ("contract.scalar_types", ["uuid", "made_up"]),
        ("enums.state", ["WA", "WA"]),
        ("entities.Project.table", "COMPANIES"),
        ("entities.Project.primary_key", "project_name"),
        ("entities.Project.fields.project_id.nullable", True),
        ("entities.Project.fields.project_id.default", None),
        ("entities.Project.fields.state.enum", "other"),
        ("entities.Project.fields.state.default", "NSW"),
        ("entities.Project.fields.aliases.items", "unknown"),
        ("entities.Project.fields.aliases.default", [5]),
        ("entities.Project.fields.project_name.type", "number"),
        ("entities.Company.fields.company_name.nullable", "false"),
        ("entities.Document.fields.external_llm_allowed.default", 1),
        ("entities.Document.fields.external_llm_allowed.default", True),
        ("entities.Evidence.fields.bounding_box.max_length", 3),
        ("entities.MineralResource.fields.treo_ppm.max", "-1"),
        ("entities.MineralResource.fields.treo_ppm.min", "NaN"),
        ("entities.MineralResource.fields.tonnage_mt.default", "0"),
        ("entities.MineralResource.fields.evidence_ids.ref", "Evidence.raw_value"),
        ("entities.MineralResource.fields.estimate_set_id.ref", "EstimateSet.missing"),
        ("relations.OWNS.target", "Missing"),
        ("relations.OWNS.source", "Deposit"),
        ("relations.HOSTS.fields.evidence_ids.ref", "Missing.id"),
        ("relations.COVERS.fields.match_status.enum", "missing"),
        ("relations.HAS_ESTIMATE.derived_from", "EstimateSet.document_id"),
        ("relations.SUPPORTED_BY.derived_from", "MineralResource.unknown"),
        ("relations.SUPERSEDES.derived_from", "EstimateSet.estimate_set_id"),
        ("relations.CONTAINS.derived_from", DELETE),
    ],
)
def test_invalid_ontology(config_dir: Path, key: str, value: object) -> None:
    reject_change(config_dir, ONTOLOGY, key, value)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("policy.write_failed_to_geopackage", True),
        ("policy.approved_status", "PENDING"),
        ("policy.on_failure", "APPROVED"),
        ("rules.INV-01", DELETE),
        ("rules.INV-10.reasons_enum", "undefined"),
        ("rules.INV-04.factors", ["tonnage_mt", "nonexistent_grade"]),
        ("rules.INV-07.numerator_grade", "wrong_field"),
        ("rules.INV-11.document_fields", ["document_id", "bad_hash"]),
        ("rules.INV-11.evidence_fields", DELETE),
        ("rules.INV-04.absolute_relative_error_max", "NaN"),
        ("rules.INV-03.operation", "OTHER"),
        ("rules.INV-04.absolute_relative_error_max", "0.03"),
        ("rules.INV-04.inclusive", False),
        ("rules.INV-04.inclusive", 1),
        ("rules.INV-06.required_validation_status", "PENDING"),
        ("rules.INV-10.fill_zero", True),
        ("rules.INV-11.require_resolved_references", False),
    ],
)
def test_invalid_domain_policy(config_dir: Path, key: str, value: object) -> None:
    reject_change(config_dir, DOMAIN, key, value)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("llm.mode", "live"),
        ("llm.offline.provider", "openai"),
        ("llm.security.require_explicit_live_mode", False),
        ("llm.escalation.revalidate_all", False),
        ("llm.offline", DELETE),
        ("llm.offline.allow_live_fallback", True),
        ("llm.offline.allow_network", 0),
        ("llm.offline.on_fixture_missing", "LIVE"),
        ("llm.security.require_external_llm_permission", False),
        ("llm.security.require_verified_license", False),
        ("llm.security.deny_when_unknown", False),
        ("llm.security.log_credentials", True),
        ("llm.escalation.max_attempts", 2),
        ("llm.escalation.max_attempts", True),
        ("llm.escalation.on_unavailable", "USE_PRIMARY"),
        ("llm.escalation.on_exhausted", "RETRY"),
        ("llm.policy.on_missing_evidence", "APPROVED"),
        ("llm.policy.review_queue", "elsewhere.json"),
    ],
)
def test_invalid_llm_policy(config_dir: Path, key: str, value: object) -> None:
    reject_change(config_dir, LLM, key, value)


@pytest.mark.parametrize("bad_value", ["false\n    allow_network: true", "!!python/tuple []"])
def test_unsafe_yaml_has_location(config_dir: Path, bad_value: str) -> None:
    path = config_dir / LLM
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace("allow_network: false", f"allow_network: {bad_value}"), encoding="utf-8"
    )
    with pytest.raises(ConfigError, match=r"llm\.yaml.*llm\.offline\.allow_network"):
        load_config(config_dir)


def test_missing_file(config_dir: Path) -> None:
    (config_dir / DOMAIN).rename(config_dir / "renamed.yaml")
    with pytest.raises(ConfigError, match=r"domain_invariants\.yaml"):
        load_config(config_dir)


@pytest.mark.parametrize(
    "content", ["", "[]", "version: [", "a: &self [*self]", "---\nx: 1\n---\nx: 2"]
)
def test_rejects_malformed_documents(config_dir: Path, content: str) -> None:
    (config_dir / ONTOLOGY).write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError, match=r"ontology\.yaml: \$"):
        load_config(config_dir)


def test_valid_overrides_remain_data_driven(config_dir: Path) -> None:
    path = config_dir / LLM
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["llm"]["escalation"]["model"] = "test-only"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert load_config(config_dir).llm.llm.escalation.model == "test-only"
