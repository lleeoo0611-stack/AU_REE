"""Cheap first pass over *every* page. No project, target or evaluation metadata."""

import re
from collections import defaultdict

from .evaluation import resource_text
from .ocr_router import reasons
from .table_parser import Page

_SECTION = re.compile(r"\bsection\s*[34]\b[\s.:–-]*(?:estimation|reporting of ore)", re.I)
_PAIR = re.compile(
    r"\bTREO\b.{0,140}\b(?:tonnes?|mt|kt)\b|\b(?:tonnes?|mt|kt)\b.{0,140}\bTREO\b", re.I | re.S
)
_GARBLED = re.compile(r"�|\(cid:\d+\)|[\ue000-\uf8ff]|[\x00-\x08]")


def route(pages: list[str]) -> dict[int, tuple[str, ...]]:
    flags: dict[int, list[str]] = defaultdict(list)
    for n, text in enumerate(pages, 1):
        if resource_text(text):
            flags[n].append("RESOURCE")
        if _SECTION.search(text):
            flags[n].append("SECTION")
        if _PAIR.search(text):
            flags[n].append("GRADE_TONNAGE")
        if any(code != "ADJACENT" for code in flags.get(n, ())):
            for adjacent in (n - 1, n + 1):
                if 1 <= adjacent <= len(pages) and "ADJACENT" not in flags.get(adjacent, ()):
                    flags[adjacent].append("ADJACENT")
        if len("".join(text.split())) < 80:
            flags[n].append("LOW_TEXT")
        if _GARBLED.search(text):
            flags[n].append("GARBLED")
    return {n: tuple(flags[n]) for n in sorted(flags)}


def ocr_triggers(page: Page, signals: tuple[str, ...], grade: str | None) -> tuple[str, ...]:
    """One render per suspect page. Multiple regions on that page are still inspected."""
    codes = list(reasons(page))
    if grade == "poor":
        codes.append("LOW_GRADE")
    if "GARBLED" in signals:
        codes.append("GARBLED")
    if "GRADE_TONNAGE" in signals and not any(
        any(re.search(r"\btreo\b", h, re.I) for h in t.headers) for t in page.tables
    ):
        codes.append("MISSING_GRID")
    return tuple(dict.fromkeys(codes))


_CLASS = re.compile(r"\b(?:measured|indicated|inferred)\b", re.I)
_OXIDE = re.compile(r"\b(?:TRE[OY]|MREO|REO|total rare earth oxides?)\b", re.I)
_MASS = re.compile(r"(?:\b(?:mass|tonnes?|tonnage|Mt|kt)\b|\d\s*Mt\b)", re.I)
_CAPTION = re.compile(
    r"\btable\s*(?:\d+[a-z]?|[a-z]\b).{0,90}\b(?:mineral resources?|MRE|resource estimates?)\b",
    re.I,
)
_CONTINUED = re.compile(r"\b(?:continued|cont[’']?d)\b", re.I)
_FIGURE = re.compile(r"(?<!\w)\d[\d,]*(?:\.\d+)?")


def priority_pages(pages: list[str]) -> dict[int, tuple[str, ...]]:
    """Research screen on the full Poppler text. Routing does not authorize a join."""
    selected: dict[int, tuple[str, ...]] = {}
    for n, text in enumerate(pages, 1):
        lines = text.splitlines()
        table_row = any(
            _CLASS.search(line)
            and re.search(r"\S(?: {2,}|\t)\S", line)
            and len(_FIGURE.findall(line)) >= 2
            for line in lines
        )
        caption = _CAPTION.search(text)
        oxide = _OXIDE.search(text)
        damaged = _GARBLED.search(text) or len("".join(text.split())) < 80
        if table_row and oxide:
            selected[n] = ("CLASSIFIED_ROW",)
        elif (
            oxide
            and any(len({m.casefold() for m in _CLASS.findall(line)}) >= 2 for line in lines)
            and any(
                _OXIDE.search(line)
                and _MASS.search(line)
                and len(_FIGURE.findall(line)) >= 2
                and re.search(r"\S\s{2,}\S", line)
                for line in lines
            )
        ):
            selected[n] = ("CLASS_MATRIX",)
        elif caption and oxide and _CLASS.search(text) and _MASS.search(text):
            selected[n] = ("RESOURCE_GRID",)
        elif caption and damaged:
            selected[n] = ("IMAGE_CANDIDATE",)
        elif n > 1 and table_row and _CONTINUED.search(text) and n - 1 in selected:
            selected[n] = ("CONTINUATION",)
        elif (
            n > 1
            and damaged
            and _CAPTION.search(pages[n - 2])
            and re.search(
                r"\b(?:continues?|continued|see)\s+on\s+(?:the\s+)?next\s+page\b",
                pages[n - 2],
                re.I,
            )
        ):
            selected[n] = ("IMAGE_CANDIDATE",)
    return selected


_SOFT = {"LOW_GRADE", "IMAGE_TABLE", "MISSING_TABLE", "MISSING_GRID", "MISSING_NUMBERS"}


def focused_ocr(
    codes: tuple[str, ...], signals: tuple[str, ...], priority: bool, *, selective: bool = False
) -> tuple[str, ...]:
    """Suppress isolated layout warnings. Scans, damage and explicit conflicts always win."""
    flags = set(codes)
    if selective:
        # A different grid on the page can be unresolved, or a diagram may
        # accompany an intact table. Require a visual gap or a concrete conflict.
        structural = {"UNRESOLVED_TABLE", "UNRESOLVED_GRID_ROW", "MISSING_HEADER_CONTEXT"}
        if not flags - structural - {"LOW_GRADE"} or not flags - {"IMAGE_TABLE", "LOW_GRADE"}:
            return ()
    if flags - _SOFT:
        return codes
    if priority and flags - {"LOW_GRADE"}:
        return codes
    if "IMAGE_TABLE" in flags and (
        "RESOURCE" in signals or "MISSING_GRID" in flags or "MISSING_TABLE" in flags
    ):
        return codes
    if "GRADE_TONNAGE" in signals and flags & {"MISSING_NUMBERS", "MISSING_TABLE"}:
        return codes
    return ()
