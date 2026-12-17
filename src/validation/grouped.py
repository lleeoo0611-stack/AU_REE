"""Deterministic group separation and stage-specific, occurrence-sensitive evaluation."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence

from pydantic import Field

from schemas._base import Text

from .field_scores import score
from .transfer import Identity, Reading, _names

LAYERS = ("page", "table", "structure", "cell", "semantic", "publication")


class CohortEntry(Identity):
    family: Text
    template_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


def _components(cases: Sequence[CohortEntry]) -> list[list[str]]:
    """Connected components, including transitive links between reports."""
    owners: dict[tuple[str, str], str] = {}
    parent = {c.document_sha256: c.document_sha256 for c in cases}
    if not cases or len(parent) != len(cases):
        raise ValueError("Empty cohort or repeated PDF")

    if any(c.template_sha256 for c in cases) and not all(c.template_sha256 for c in cases):
        raise ValueError("Incomplete template inventory")

    def find(x: str) -> str:
        while x != parent[x]:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for case in cases:
        digest = case.document_sha256
        keys = [
            ("id", str(case.project_id)),
            ("issuer", case.issuer),
            ("family", case.family.strip().casefold()),
            *(("name", n) for n in _names(case)),
        ]
        if case.template_sha256:
            keys.append(("template", case.template_sha256))
        for key in keys:
            if not key[1]:
                raise ValueError("Missing identity")
            other = owners.setdefault(key, digest)
            parent[find(other)] = find(digest)
    groups: dict[str, list[str]] = defaultdict(list)
    for digest in sorted(parent):
        groups[find(digest)].append(digest)
    return sorted(groups.values(), key=lambda g: (-len(g), g))


def check_split(history: Sequence[CohortEntry], trial: Sequence[CohortEntry]) -> None:
    previous = {c.document_sha256 for c in history}
    if not trial:
        raise ValueError("Empty trial")
    for group in _components([*history, *trial]):
        if previous.intersection(group) and set(group) - previous:
            raise ValueError("Evaluation overlap")


def folds(cases: Sequence[CohortEntry], count: int) -> dict[str, int]:
    groups = _components(cases)
    if not 2 <= count <= len(groups):
        raise ValueError("Insufficient independent groups")
    sizes = [0] * count
    result = {}
    for group in groups:
        target = min(range(count), key=sizes.__getitem__)
        sizes[target] += len(group)
        result.update(dict.fromkeys(group, target))
    return result


def six_layers(
    reference: Mapping[str, list[str]], predicted: Mapping[str, list[str]]
) -> dict[str, dict[str, int | float | None] | None]:
    """Missing annotation is distinct from an explicitly labelled negative."""
    if reference.keys() != predicted.keys() or set(reference) - set(LAYERS):
        raise ValueError("Incomplete layer inventory")
    return {
        layer: score(reference[layer], predicted[layer]) if layer in reference else None
        for layer in LAYERS
    }


def reader_delta(
    reference: Sequence[Reading], before: Sequence[Reading], after: Sequence[Reading]
) -> dict[str, int]:
    """Compare complete rows at the same occurrence, preserving duplicate proposals."""
    target = Counter(reference)
    old, new = Counter(before), Counter(after)
    kept_old, kept_new = target & old, target & new
    extra_old, extra_new = old - target, new - target
    return dict(
        gained=(kept_new - kept_old).total(),
        lost=(kept_old - kept_new).total(),
        extra_added=(extra_new - extra_old).total(),
        extra_removed=(extra_old - extra_new).total(),
    )
