"""No package-level cycles across application layers."""

import ast
from graphlib import TopologicalSorter
from pathlib import Path

import pytest


def test_package_graph_is_acyclic():
    src = Path("src")
    packages = {p.name for p in src.iterdir() if p.is_dir()}
    deps = TopologicalSorter()
    for file in src.glob("*/*.py"):
        owner = file.parent.name
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                dep = node.module.split(".")[0]
                if dep in packages and dep != owner:
                    deps.add(owner, dep)
    assert list(deps.static_order())


def test_provider_registration_has_no_implicit_fallback():
    from gis.providers import provider

    assert provider("SA").layer == "sa"
    assert provider("WA").layer == "wa"
    with pytest.raises(ValueError, match="Unsupported jurisdiction"):
        provider("NT")
