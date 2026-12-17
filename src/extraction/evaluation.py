"""Paired page-level retrieval and optional position checks. No model or gold lookup at inference."""

import re
from collections.abc import Iterable
from typing import Self, TypedDict

from pydantic import PositiveInt, model_validator

from ingestion.golden import Digest
from schemas._base import StrictModel, Text

from .ocr_router import Word, reasons
from .table_parser import Page


class Probe(StrictModel):
    x: float
    y: float
    raw: Text


class Labels(StrictModel):
    sha256: Digest
    page_count: PositiveInt
    key_pages: list[PositiveInt]

    @model_validator(mode="after")
    def valid_pages(self) -> Self:
        if len(set(self.key_pages)) != len(self.key_pages) or any(
            n > self.page_count for n in self.key_pages
        ):
            raise ValueError("Invalid reference pages")
        return self


class Counts(TypedDict):
    tp: list[int]
    fp: list[int]
    fn: list[int]


class Pair(TypedDict):
    baseline: Counts
    hybrid: Counts


_RESOURCE = re.compile(
    r"\b(?:mineral\s+resources?|ore\s+reserves?|MRE|resource\s+(?:estimate|classification)|(?:inferred|indicated|measured)\s+(?:mineral\s+)?resources?)\b",
    re.I,
)
_AMOUNT = re.compile(
    r"\b(?:[\d,.]+\s*(?:Mt|kt|million\s+tonnes?|ppm)\b|cut[ -]?off\b|tonnes?\b|grade[ -]tonnage\b|(?:indicated|inferred)\b)",
    re.I,
)
_ESTIMATE = re.compile(r"\b(?:inferred|indicated|measured)\b", re.I)
_GRADE = re.compile(r"\b(?:TREO|MREO|ppm)\b", re.I)


def key_page(page: Page, words: tuple[Word, ...] = ()) -> bool:
    """High-recall candidate screen. Never use the reference labels or fixed page numbers."""
    source = " ".join([page.text, *(w.text for w in words if w.confidence >= 0.6)])
    return (
        page.section in (3, 4)
        or any(t.section in (3, 4) for t in page.tables)
        or resource_text(source)
    )


def resource_text(source: str) -> bool:
    """Same high-recall text signals before or after conversion."""
    text = " ".join(source.split())
    return bool(
        (
            _RESOURCE.search(text)
            and (_AMOUNT.search(text) or re.search(r"\d\s*%|resource estimate|\bMRE\b", text, re.I))
        )
        or (_ESTIMATE.search(text) and _GRADE.search(text) and re.search(r"\d", text))
    )


def compare(labels: Labels, pages: tuple[Page, ...], ocr: dict[int, tuple[Word, ...]]) -> Pair:
    if [p.number for p in pages] != list(range(1, labels.page_count + 1)) or set(ocr) != {
        p.number for p in pages if reasons(p)
    }:
        raise ValueError("Evaluation incomplete: check layout coverage and OCR routes")
    gold = set(labels.key_pages)

    def count(words: dict[int, tuple[Word, ...]]) -> Counts:
        predicted = {p.number for p in pages if key_page(p, words.get(p.number, ()))}
        return Counts(
            tp=sorted(predicted & gold), fp=sorted(predicted - gold), fn=sorted(gold - predicted)
        )

    return Pair(baseline=count({}), hybrid=count(ocr))


def metrics(counts: Iterable[Counts]) -> dict[str, float | int | None]:
    tp = fn = fp = 0
    for c in counts:
        tp += len(c["tp"])
        fp += len(c["fp"])
        fn += len(c["fn"])
    return dict(
        tp=tp,
        fp=fp,
        fn=fn,
        recall=tp / (tp + fn) if tp + fn else None,
        precision=tp / (tp + fp) if tp + fp else None,
        passed=tp + fn > 0 and 100 * tp >= 99 * (tp + fn),
    )


def probe_hits(page: Page, words: tuple[Word, ...], targets: list[Probe]) -> int:
    """A hit requires exact raw numeric text at the annotated PDF point window."""
    items = [(c.text, c.box) for t in page.tables for c in t.cells if c.box]
    items.extend((w.text, w.box) for w in words if w.confidence >= 0.6)
    return sum(
        any(
            text.strip() == p.raw
            and abs((b.left + b.right) / 2 - p.x) <= 10
            and abs((b.top + b.bottom) / 2 - p.y) <= 6
            for text, b in items
        )
        for p in targets
    )
