"""Repository policy checks, independent of credentialed services."""

import re
import subprocess
from pathlib import Path

import pytest

# Schedule numbers belong in issues and evidence, never durable paths.
NUMBERED = re.compile(
    r"(?:week[._ -]*\d|(?:^|[._ -])(?:w|phase|sprint|milestone)[._ -]*\d|(?:^|[._ -])v\d+(?:[._-]\d+)*(?:[._-]|$)|^第\d+[週周]|(?:verify|vertify|test|run|prepare)_t\d+\.)",
    re.I,
)
ROOT_DOCS = {"README.md", "PLAN.md", "AGENTS.md"}


def allowed(path: str) -> bool:
    f = Path(path)
    if any(NUMBERED.search(p) for p in f.parts):
        return False
    if f.suffix.lower() == ".md":
        return path in ROOT_DOCS or path == "docs/validation.md"
    return True


@pytest.mark.parametrize(
    "name",
    [
        "verify_week5.py",
        "tests/vertify_week6.py",
        "scripts/run_w7.py",
        "docs/WEEK6.5.md",
        "src/checkWeek2.py",
        "tests/verify_t04.py",
        "REPORT.md",
        "docs/new_report.md",
        "tests/sprint_2/run.py",
        "docs/review_v2.md",
    ],
)
def test_reject_scheduled_or_scattered_paths(name):
    assert not allowed(name)


@pytest.mark.parametrize("task", ["resource_fields", "publication_gate", "treo_headers"])
def test_vertify_entry_points(task):
    script = Path(f"tests/evaluation/vertify_{task}.py")
    assert allowed(str(script))
    assert script.is_file()


def test_repository_layout_and_relative_links():
    files = subprocess.check_output(["git", "ls-files", "-z"], text=True).split("\0")
    bad = [name for name in files if name and not allowed(name)]
    assert not bad
    for name in files:
        if not name.endswith(".md"):
            continue
        doc = Path(name)
        for ref in re.findall(r"\]\(([^)\s]+)\)", doc.read_text()):
            if not ref.startswith(("#", "https://", "http://", "mailto:")):
                assert (doc.parent / ref.split("#")[0]).exists(), (name, ref)
