"""Conservative quality flags; OCR evidence stays separate from the original grid."""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from domain.basis import assay_note

from .table_parser import Box, Page


@dataclass(frozen=True)
class Word:
    text: str
    confidence: float
    box: Box

    def __post_init__(self) -> None:
        if not 0 <= self.confidence <= 1:
            raise ValueError("Invalid OCR confidence")


def assay_lines(words: Iterable[Word]) -> list[str]:
    """Keep same-line qualifiers split across OCR tokens, never join adjacent rows."""
    bands: list[list[Word]] = []
    for word in sorted(words, key=lambda w: w.box.top):
        if word.confidence < 0.6 or word.box.bottom <= word.box.top:
            continue
        if not bands or word.box.top >= min(w.box.bottom for w in bands[-1]):
            bands.append([])
        bands[-1].append(word)
    lines = [" ".join(w.text for w in sorted(band, key=lambda w: w.box.left)) for band in bands]
    return [line for line in lines if assay_note(line)]


_RESOURCE = re.compile(
    r"\b(?:mineral\s+resources?|ore\s+reserves?|MRE|TREO|MREO|tonnes?\s*\(Mt\)|JORC)\b", re.I
)
_TABLE = re.compile(r"^\s*table\s+\d+\b", re.I | re.M)
_GRADE = re.compile(r"\b(?:TREO|MREO|ppm|tonnage|tonnes?|Mt|grade)\b", re.I)


def reasons(page: Page) -> tuple[str, ...]:
    text = page.text
    flags = []
    size = sum(ch.isalnum() for ch in text)
    area = page.width * page.height
    largest = max(((b.bottom - b.top) * (b.right - b.left) for b in page.pictures), default=0)
    if size < 24 or (size < 100 and largest >= area * 0.4):
        flags.append("SCAN")
    if re.search(r"�|\(cid:\d+\)|[\ue000-\uf8ff]|[\x00-\x08]", text):
        flags.append("GARBLED")
    expected = _TABLE.search(text)
    resource = _RESOURCE.search(text)
    large = largest >= area * 0.06
    if large and (resource or expected):
        flags.append("IMAGE_TABLE")
    if (
        expected
        or (
            resource
            and re.search(r"\b(?:indicated|inferred)\b", text, re.I)
            and len(re.findall(r"\b\d+(?:\.\d+)?\b", text)) >= 8
        )
    ) and not page.tables:
        flags.append("MISSING_TABLE")
    for table in page.tables:
        body = [c for c in table.cells if not c.header]
        if not body or not any(c.text.strip() for c in body):
            flags.append("MISSING_TABLE")
        for col, h in enumerate(table.headers):
            if not _GRADE.search(h):
                continue
            values = [c.text.strip() for c in body if c.col == col and c.end_col == col + 1]
            if not any(re.search(r"\d", s) for s in values) or "" in values:
                flags.append("MISSING_NUMBERS")
    return tuple(dict.fromkeys(flags))


def apply_ocr(
    pages: tuple[Page, ...], recognize: Callable[[int], Iterable[Word]]
) -> dict[int, tuple[Word, ...]]:
    return {p.number: tuple(recognize(p.number)) for p in pages if reasons(p)}
