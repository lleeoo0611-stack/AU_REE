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
