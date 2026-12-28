"""Lossless cell views for the local pointer reader. No conversion or imputation."""

import re
from dataclasses import dataclass
from typing import Literal

from .table_context import row_class
from .table_evidence import GridCell

# Parse suffixes before any compatibility folding (¹ must never turn into a digit).
_NOTE = re.compile(r"[*†‡⁰¹²³⁴⁵⁶⁷⁸⁹]+$")
_VALUE = re.compile(
    r"([+−-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)"
    r"(?:[Ee][+-]?[0-9]+)?)\s*(Mt|kt|t|ppm|wt%|%|g/t)?",
    re.I,
)


@dataclass(frozen=True)
class CellText:
    original: str
    value_text: str
    unit: str | None
    footnote: str | None
    type: Literal["numeric", "text", "empty"]


def normalize_cell(original: str) -> CellText:
    text = original.strip()
    note = _NOTE.search(text)
    mark = note.group() if note else None
    if note:
        text = text[: note.start()].rstrip()
    if match := _VALUE.fullmatch(text):
        return CellText(original, match[1], match[2], mark, "numeric")
    return CellText(original, text, None, mark, "text" if text else "empty")


def alias(cell: GridCell) -> str:
    return f"R{cell.row + 1}C{cell.col + 1}"


@dataclass(frozen=True)
class Candidates:
    categories: tuple[str, ...]
    domains: tuple[str, ...]
    numbers: tuple[str, ...]


def candidates(cells: tuple[GridCell, ...]) -> Candidates:
    categories, domains, numbers = [], [], []
    for cell in cells:
        view = normalize_cell(cell.text)
        if view.type == "numeric":
            numbers.append(alias(cell))
            continue
        category, role = row_class(view.value_text)
        if role == "DETAIL" and category:
            categories.append(alias(cell))
        elif (
            (not cell.header or cell.row_section)
            and not role
            and any(ch.isalpha() for ch in view.value_text)
        ):
            domains.append(alias(cell))
    return Candidates(tuple(categories), tuple(domains), tuple(numbers))
