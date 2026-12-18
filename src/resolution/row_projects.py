"""Conservative, local project attribution. A document link is only an eligibility check."""

import re
from dataclasses import dataclass
from uuid import UUID

from extraction.table_context import Context
from ingestion.national_roster import words

_SECTION = re.compile(r"^(?:[0-9.]+\s+)?(?:project\s*[:–-]\s*.+|.{1,60}\s+project)$", re.I)
_TITLE = re.compile(
    r"\b(?:table\s+(?:\d+[a-z]?|[a-z])|rare[ -]earth (?:oxide )?resources?|mineral resources?|resource estimate|ore reserves?|exploration target)\b",
    re.I,
)
_COMPARISON = re.compile(r"\b(?:peers?|benchmarks?|comparison|comparative)\b", re.I)


@dataclass(frozen=True)
class Assignment:
    project_id: str | None
    source: str


def matches(text: str, names: dict[UUID, set[str]]) -> set[UUID]:
    body = f" {words(text)} "
    return {pid for pid, aliases in names.items() if any(f" {name} " in body for name in aliases)}


def _mentions(text: str, names: dict[UUID, set[str]]) -> set[UUID]:
    """Only suppress a short alias when that occurrence is inside a longer name."""
    found: set[UUID] = set()
    for segment in re.split(r"[,;:\n/&]", text):
        body = f" {words(segment)} "
        spans = []
        for pid, aliases in names.items():
            for alias in aliases:
                target = f" {alias} "
                start = body.find(target)
                while start >= 0:
                    spans.append((start, start + len(target), pid))
                    start = body.find(target, start + 1)
        found.update(
            pid
            for left, right, pid in spans
            if not any(a <= left and right <= b and (a, b) != (left, right) for a, b, _ in spans)
        )
    return found


_PARENT = re.compile(
    r"(?P<deposit>[\w-]+(?: [\w-]+){0,4} deposit) is (?:part of|within) (?:the )?"
    r"(?P<project>[\w-]+(?: [\w-]+){0,5}) project[.]?",
    re.I,
)


def _deposit_parents(
    pages: list[str], page: int, line: int | None, titles: list[str], names: dict[UUID, set[str]]
) -> set[UUID]:
    """A bounded explicit statement can link a deposit caption across a page break."""
    if not line or not titles or not any("deposit" in t.casefold() for t in titles):
        return set()
    top = pages[page - 1].splitlines()[: line - 1]
    prior = pages[page - 2].splitlines()[-16:] if page > 1 else []
    found: set[UUID] = set()
    for text in (prior + top)[-24:]:
        text = text.strip()
        if m := _PARENT.fullmatch(text):
            name = words(m["project"])
            if any(f" {words(m['deposit'])} " in f" {words(t)} " for t in titles):
                found.update(pid for pid, aliases in names.items() if name in aliases)
        elif (
            _SECTION.fullmatch(text)
            or re.match(r"^(?:table|figure)\s+\w+\b", text, re.I)
            and not any(words(text) == words(t) for t in titles)
        ):
            found.clear()
    return found


def assign_project(
    pages: list[str],
    names: dict[UUID, set[str]],
    linked: set[UUID],
    page: int,
    line: int | None,
    context: Context | None,
    scope: str = "",
) -> Assignment:
    """Conflicting positive evidence always vetoes a match. Never carry page names forward."""
    lines = pages[page - 1].splitlines()
    current = lines[line - 1] if line is not None else ""
    local: dict[str, list[str]] = {"ROW": [current], "TABLE": [], "SECTION": [], "CONTINUATION": []}
    if context:
        if context.kind in {"PEER_COMPARISON", "AMBIGUOUS_COMPARISON"}:
            return Assignment(None, "COMPARISON_SCOPE")
        for c in context.evidence:
            if c.source == "PROJECT_CELL" and not _mentions(c.text, names):
                return Assignment(None, "UNKNOWN_PROJECT_CELL")
            if c.source in {"SCOPE", "ROW_PREFIX", "PROJECT_CELL"}:
                local["ROW"].append(c.text)
            elif c.source in {
                "CAPTION",
                "HEADER_BAND",
                "TEXT_HEADING",
                "OCR_TITLE",
                "NATIVE_HEADER",
                "PARENT_CAPTION",
            }:
                label = (
                    "CONTINUATION"
                    if c.source in {"PARENT_CAPTION", "NATIVE_HEADER"}
                    and context.header_page != page
                    else "TABLE"
                )
                local[label].append(c.text)
    else:
        local["TABLE"].append(scope)
    # Stop at the nearest caption. Never take another table's project as a section.
    if line is not None:
        for i in range(line - 2, max(-1, line - 26), -1):
            text = lines[i].strip()
            if _TITLE.search(text):
                local["TABLE"].append(text)
                break
        captions = 0
        for text in reversed(lines[max(0, line - 26) : line - 1]):
            heading = text.strip()
            if re.match(r"^table\s+(?:\d+[a-z]?|[a-z])\b", heading, re.I):
                captions += 1
            if captions > 1 or re.match(r"^figure\s+(?:\d+|[a-z])\b", heading, re.I):
                break
            if re.fullmatch(
                r"(?:peer|project|industry)\s+(?:comparison|benchmark)s?", heading, re.I
            ):
                return Assignment(None, "COMPARISON_SCOPE")
            if _SECTION.fullmatch(heading):
                local["SECTION"].append(text)
                break
    # The extractor has already verified the continuation and its parent header.
    if context and context.header_page == page - 1 and context.header_page > 0:
        for clue in context.evidence:
            if clue.source == "NATIVE_HEADER" and clue.row:
                before = pages[page - 2].splitlines()[: clue.row - 1]
                for text in reversed(before[-24:]):
                    if _TITLE.search(text):
                        break
                    if _SECTION.fullmatch(text.strip()):
                        local["CONTINUATION"].append(text)
                        break
    if any(_COMPARISON.search(t) for t in local["TABLE"]):
        return Assignment(None, "COMPARISON_SCOPE")
    # A multi-word alias must occur within one clue, never across distinct headings.
    evidence = {
        key: {pid for clue in values for pid in _mentions(clue, names)}
        for key, values in local.items()
    }
    if context and context.kind == "MINERAL_RESOURCE":
        evidence["DEPOSIT_STATEMENT"] = _deposit_parents(pages, page, line, local["TABLE"], names)
    found = set().union(*evidence.values())
    if len(found) > 1:
        return Assignment(None, "PROJECT_CONFLICT")
    if found:
        source = next(k for k, v in evidence.items() if v)
    else:
        found = matches(pages[page - 1], names)
        if len(found) > 1:
            return Assignment(None, "AMBIGUOUS_PROJECT")
        source = "PAGE_ONLY"
    if not found or not found <= linked:
        return Assignment(None, "NO_UNIQUE_LINK")
    return Assignment(str(next(iter(found))), source)
