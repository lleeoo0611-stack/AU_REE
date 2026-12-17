"""Strict multiset scoring. A mismatched value consumes no reference occurrence."""

from collections import Counter
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Fact:
    project: str
    digest: str
    scope: str
    scenario: str
    page: int
    table: str
    category: str
    field: str
    value: Decimal
    unit: str


def score(
    expected: Sequence[Hashable], predicted: Sequence[Hashable]
) -> dict[str, int | float | None]:
    tp = (Counter(expected) & Counter(predicted)).total()
    fp = len(predicted) - tp
    fn = len(expected) - tp
    return dict(
        tp=tp,
        fp=fp,
        fn=fn,
        precision=tp / (tp + fp) if tp + fp else None,
        recall=tp / (tp + fn) if tp + fn else None,
        f1=2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None,
    )
