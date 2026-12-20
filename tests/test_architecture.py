"""Check explicit project imports at module and package granularity."""

import ast
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

import pytest


def module_graph(src: Path) -> dict[str, set[str]]:
    files = {
        ".".join(p.relative_to(src).with_suffix("").parts).removesuffix(".__init__"): p
        for p in src.rglob("*.py")
    }
    graph: dict[str, set[str]] = {name: set() for name in files}
    for owner, path in files.items():
        package = owner if path.name == "__init__.py" else owner.rpartition(".")[0]
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if isinstance(node, ast.Import):
                graph[owner].update(alias.name for alias in node.names if alias.name in files)
            elif isinstance(node, ast.ImportFrom):
                base = resolve_name("." * node.level + (node.module or ""), package)
                for alias in node.names:
                    child = f"{base}.{alias.name}"
                    if child in files:
                        graph[owner].add(child)
                    elif base in files:
                        graph[owner].add(base)
            elif isinstance(node, ast.Call) and node.args:
                func = node.func
                name = getattr(func, "id", None) or getattr(func, "attr", None)
                arg = node.args[0]
                if (
                    name in {"import_module", "__import__"}
                    and isinstance(arg, ast.Constant)
                    and isinstance(arg.value, str)
                    and arg.value in files
                ):
                    graph[owner].add(arg.value)
    return graph


def package_graph(modules: dict[str, set[str]]) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {}
    for module, imports in modules.items():
        owner = module.partition(".")[0]
        deps = graph.setdefault(owner, set())
        deps.update(target.partition(".")[0] for target in imports)
        deps.discard(owner)
    return graph


def test_module_graph_is_acyclic():
    assert list(TopologicalSorter(module_graph(Path("src"))).static_order())


def test_package_graph_is_acyclic():
    assert list(TopologicalSorter(package_graph(module_graph(Path("src")))).static_order())


def test_cycle_within_package_is_detected(tmp_path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from .a import run")
    (pkg / "a.py").write_text("def run():\n    from . import b")
    (pkg / "b.py").write_text("import pkg.a")
    modules = module_graph(tmp_path)
    assert modules == {"pkg": {"pkg.a"}, "pkg.a": {"pkg.b"}, "pkg.b": {"pkg.a"}}
    with pytest.raises(CycleError):
        list(TopologicalSorter(modules).static_order())
    assert package_graph(modules) == {"pkg": set()}


def test_provider_registration_has_no_implicit_fallback():
    from gis.providers import provider

    assert provider("SA").layer == "sa"
    assert provider("WA").layer == "wa"
    with pytest.raises(ValueError, match="Unsupported jurisdiction"):
        provider("NT")


def test_runtime_requirements_match_imports():
    """Check both eager and lazy adapters. Keep tooling in dependency-groups."""
    import re
    import sys
    import tomllib

    root = Path("src")
    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    groups = [project["dependencies"], *project["optional-dependencies"].values()]
    direct = {re.split(r"[\[<>=!~; ]", spec)[0].lower() for group in groups for spec in group}
    imports = set()
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                imports.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                imports.add(node.module.split(".")[0])
            elif (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == "import_module"
                and node.args
                and isinstance(node.args[0], ast.Constant)
            ):
                imports.add(node.args[0].value.split(".")[0])
    external = imports - sys.stdlib_module_names - {p.name for p in root.iterdir()}
    distributions = {"yaml": "pyyaml", "llama_cpp": "llama-cpp-python"}
    assert direct == {distributions.get(name, name) for name in external}
