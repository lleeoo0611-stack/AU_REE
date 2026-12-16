"""Explicit local loading only. Importing this module does not open config files."""

from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import yaml
from pydantic import ValidationError
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from ._base import Versioned
from .ontology import Ontology
from .policies import DomainConfig, LLMConfig


class ConfigError(ValueError):
    """An invalid configuration with a filename and a dotted location."""


@dataclass(frozen=True)
class Config:
    ontology: Ontology
    domain: DomainConfig
    llm: LLMConfig


def _read_node(loader: yaml.SafeLoader, node: Node, path: str, seen: set[Node]) -> object:
    """Check keys before mapping construction can silently overwrite duplicates."""
    # These contracts need no aliases. Avoid cyclic or repeated expansion.
    if node in seen:
        raise ValueError(f"{path}: YAML aliases are not supported")
    seen.add(node)
    if isinstance(node, MappingNode) and node.tag == "tag:yaml.org,2002:map":
        values: dict[str, object] = {}
        for key, child in node.value:
            if not isinstance(key, ScalarNode) or key.tag != "tag:yaml.org,2002:str":
                raise ValueError(f"{path}: expected a string key")
            name = key.value
            location = f"{path}.{name}"
            if name in values:
                raise ValueError(f"{location}: duplicate key at line {key.start_mark.line + 1}")
            values[name] = _read_node(loader, child, location, seen)
        return values
    if isinstance(node, SequenceNode) and node.tag == "tag:yaml.org,2002:seq":
        return [_read_node(loader, item, f"{path}.{i}", seen) for i, item in enumerate(node.value)]
    if isinstance(node, ScalarNode) and node.tag in {
        "tag:yaml.org,2002:str",
        "tag:yaml.org,2002:int",
        "tag:yaml.org,2002:bool",
        "tag:yaml.org,2002:null",
        "tag:yaml.org,2002:float",
    }:
        try:
            return loader.construct_object(node)
        except (ValueError, KeyError, yaml.YAMLError) as exc:
            raise ValueError(f"{path}: invalid scalar") from exc
    raise ValueError(f"{path}: unsupported YAML tag")


T = TypeVar("T", bound=Versioned)


def _load(file: Path, model: type[T]) -> T:
    try:
        loader = yaml.SafeLoader(file.read_text(encoding="utf-8"))
        try:
            node = loader.get_single_node()
            if node is None:
                raise ValueError("$: empty document")
            raw = _read_node(loader, node, "$", set())
        finally:
            loader.dispose()
        return model.model_validate(raw)
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        path = ".".join(map(str, error["loc"])) or "$"
        raise ConfigError(f"{file.name}: {path}: {error['msg']}") from exc
    except yaml.MarkedYAMLError as exc:
        location = f"line {exc.problem_mark.line + 1}" if exc.problem_mark else "parse error"
        raise ConfigError(f"{file.name}: $: {location}: {exc.problem}") from exc
    except (OSError, ValueError, RecursionError, yaml.YAMLError) as exc:
        raise ConfigError(f"{file.name}: $: {exc}") from exc


def load_config(config_dir: Path = Path("config")) -> Config:
    """Read the three v3.1 contracts from a directory, without environment overrides."""
    ontology = _load(config_dir / "ontology.yaml", Ontology)
    domain = _load(config_dir / "domain_invariants.yaml", DomainConfig)
    llm = _load(config_dir / "llm.yaml", LLMConfig)
    if llm.llm.policy.review_queue != domain.policy.review_queue:
        raise ConfigError("llm.yaml: llm.policy.review_queue: differs from domain policy")
    _check_domain_links(ontology, domain)
    return Config(ontology, domain, llm)


def _check_domain_links(ontology: Ontology, domain: DomainConfig) -> None:
    """Cross-check references from the rule file against the loaded ontology."""
    rules = domain.rules
    reason = rules["INV-10"].get("reasons_enum")
    if reason != "missing_reason" or reason not in ontology.enums:
        raise ConfigError(
            "domain_invariants.yaml: rules.INV-10.reasons_enum: unknown missing reasons"
        )

    if domain.policy.approved_status not in ontology.enums.get("validation_status", []):
        raise ConfigError("ontology.yaml: enums.validation_status: missing approved status")

    # Resolve field selectors, including list-valued selectors, before any
    # consumer uses them to access a resource or an evidence record.
    for rule_id, entity, selectors in (
        ("INV-02", "MineralResource", ("total_field", "subset_field")),
        ("INV-03", "MineralResource", ("when_present", "inclusive_upper_field")),
        ("INV-04", "MineralResource", ("factors", "reported")),
        ("INV-06", "MineralResource", ("deduplicate_before_join",)),
        ("INV-07", "MineralResource", ("numerator_grade", "denominator_grade", "weight")),
        ("INV-08", "MineralResource", ("weight",)),
        ("INV-11", "Document", ("document_fields",)),
        ("INV-11", "Evidence", ("evidence_fields", "table_location", "alternative_location")),
    ):
        for selector in selectors:
            value = rules[rule_id].get(selector)
            names = (
                value
                if selector in {"factors", "document_fields", "evidence_fields", "table_location"}
                else [value]
            )
            if (
                not isinstance(names, list)
                or not names
                or any(
                    not isinstance(name, str) or name not in ontology.entities[entity].fields
                    for name in names
                )
            ):
                raise ConfigError(
                    f"domain_invariants.yaml: rules.{rule_id}.{selector}: expected {entity} field references"
                )

    fields = ontology.entities["MineralResource"].fields
    evidence = fields.get("evidence_ids")
    path = "ontology.yaml: entities.MineralResource.fields.evidence_ids"
    if rules["INV-11"].get("field") != "evidence_ids":
        raise ConfigError("domain_invariants.yaml: rules.INV-11.field: expected evidence_ids")
    if evidence is None or evidence.type != "list" or evidence.ref != "Evidence.evidence_id":
        raise ConfigError(f"{path}.ref: expected a list of evidence references")
    if evidence.nullable or not evidence.min_length:
        raise ConfigError(f"{path}.min_length: INV-11 requires a non-null, nonempty list")
