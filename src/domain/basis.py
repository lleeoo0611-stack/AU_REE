"""Interpret the issuer's grade definition without changing the printed basket."""

import re
from dataclasses import dataclass
from typing import Literal
from unicodedata import normalize

Inclusion = Literal["INCLUDED", "EXCLUDED", "UNSPECIFIED", "CONFLICT"]
Sample = Literal[
    "WHOLE_ORE",
    "TREO_SHARE",
    "HEAVY_MINERAL_FRACTION",
    "CONCENTRATE",
    "LEACHABLE",
    "RECOVERED",
    "UNKNOWN",
]
GRADE_MARK = re.compile(r"(?<=\bTREO)\s*([*†‡]+)(?=\s|$|\()", re.I)
NUMBERED_TOTAL = re.compile(
    r"(?:total\s+REO\s+)?TREO\s+(\d{1,2})\s+(?:total\s+)?\((?:ppm|%|wt%|g/t)\)", re.I
)
_MINUS = r"(?:\b(?:excl\w*|without|minus|less|except(?:ing)?|net of|not including|(?:does|do|did) not include|omits?|excluding)\b|[-−–])\s*(?:the\s+)?"
_COMPONENTS = (r"ce(?:o2)?|cerium", r"y(?:2o3)?|yttrium", r"sc(?:2o3)?|scandium")
_FRACTION = re.compile(r"\b(?:hm|thm|heavy[ -]minerals?(?: fraction)?)\b")
_DENOM = re.compile(r"(?:%|\b(?:percent(?:age)?s?|proportion|fraction))\s+of\b")
_DEFINITION = re.compile(
    r"\btreo\b.{0,60}(?:\btotal rare earth oxide|\b(?:include\w*|excl\w*|means|defined|less|except|without|does not|minus|net of|as a|in concentrate)\b|=)|\b(?:recover\w*|leach\w*)\s+treo\b",
    re.I,
)


@dataclass(frozen=True)
class GradeBasis:
    cerium: Inclusion
    yttrium: Inclusion
    scandium: Inclusion
    sample: Sample
    definition: str | None
    issues: tuple[str, ...]

    @property
    def usable(self) -> bool:
        return not self.issues


def _fold(text: str) -> str:
    return " ".join(normalize("NFKC", text).casefold().split())


def _inclusion(text: str, component: str) -> Inclusion:
    name = rf"(?:{component})\b"
    negative = bool(
        re.search(_MINUS + name, text)
        or re.search(rf"\b{name}\s+(?:(?:is|was)\s+)?(?:excluded|not included|removed)\b", text)
    )
    positive = bool(re.search(r"(?<!not )(?:\binclud\w*|\bplus|[+=])\s*" + name, text))
    if negative and positive:
        return "CONFLICT"
    if negative:
        return "EXCLUDED"
    if positive:
        return "INCLUDED"
    return "UNSPECIFIED"


def sample_basis(text: str) -> Sample:
    folded = _fold(text)
    options: list[Sample] = []
    if _FRACTION.search(folded):
        options.append("HEAVY_MINERAL_FRACTION")
    if re.search(r"\bconcentrat(?:e|es|ed)\b", folded):
        options.append("CONCENTRATE")
    if re.search(r"\bleach\w*", folded):
        options.append("LEACHABLE")
    if re.search(r"\brecover\w*", folded):
        options.append("RECOVERED")
    if options:
        return options[0] if len(options) == 1 else "UNKNOWN"
    if _DENOM.search(folded) and not re.search(r"\bof (?:the )?(?:whole |total )?ore\b", folded):
        return "UNKNOWN"
    return "WHOLE_ORE"


def resolve_basis(header: str, notes: tuple[str, ...] = ()) -> GradeBasis:
    """Bind a marked note exactly once. Unmarked definitions also veto contradictions."""
    leaf = header.split(" | ")[-1]
    number = NUMBERED_TOTAL.fullmatch(leaf)
    mark = GRADE_MARK.search(header)
    if number:
        relevant = [x for x in notes if re.match(rf"^\s*{number[1]}[.)]?\s+", x)]
    elif mark:
        relevant = [x for x in notes if (m := re.match(r"\s*([*†‡]+)", x)) and m[1] == mark[1]]
    else:
        relevant = [x for x in notes if _DEFINITION.search(_fold(x)) or _DENOM.search(_fold(x))]
    for candidate in notes:
        normalized = _fold(candidate)
        # A separate numbered definition can describe a cut-off, e.g. TREO minus Ce.
        # Unmarked contradictions still veto a positive definition.
        if (number or mark) and re.match(r"^(?:\d+[.)]?|[*†‡]+)\s+", normalized):
            continue
        if (
            candidate not in relevant
            and "treo" in normalized
            and (
                sample_basis(normalized) != "WHOLE_ORE"
                or re.search(_MINUS + r"(?:ce|sc|yttrium|y2o3)", normalized)
            )
        ):
            relevant.append(candidate)
    definition = relevant[0] if len(relevant) == 1 else None
    text = _fold(" ".join((header, *relevant)))
    note = _fold(definition or "")
    ce, y, sc = (_inclusion(text, k) for k in _COMPONENTS)
    sample = sample_basis(text)
    issues = []
    if (number or mark) and not definition or len(relevant) > 1:
        issues.append("AMBIGUOUS_DEFINITION")
    if number and not (
        re.match(r"^\d+[.)]?\s+total reo\s*\(treo\)\s*=", note) and ce == "INCLUDED"
    ):
        issues.append("UNRESOLVED_FORMULA")
    if mark and not (
        re.search(r"\btreo\b", note)
        and (ce == "INCLUDED" or re.search(r"\btotal rare earth oxides?\b", note))
        and not re.search(r"\+\s*y(?:2o3)?\b", note)
    ):
        issues.append("UNRESOLVED_MARKER")
    if any(x in {"CONFLICT", "EXCLUDED"} for x in (ce, y, sc)) or re.search(
        r"\b(?:excl\w*|without|minus|less|except|net of|not include\w*|contained)\b", note
    ):
        issues.append("OXIDE_BASKET_CONFLICT")
    if sample != "WHOLE_ORE":
        issues.append("MEASUREMENT_BASIS_CONFLICT")
    return GradeBasis(ce, y, sc, sample, definition, tuple(issues))


# Parse the complete path. A final "ppm" on its own says nothing about the sample.
_IN_SITU = re.compile(
    r"(?:in[ -]situ|whole[ -]ore)(?: grades?)?(?:\s*[-–]\s*(?:magnetic )?rare earth oxides?)?",
    re.I,
)
_OXIDES = {
    v.casefold(): v
    for v in (
        "TREO",
        "MREO",
        "NdPr",
        "La2O3",
        "CeO2",
        "Pr6O11",
        "Nd2O3",
        "Sm2O3",
        "Eu2O3",
        "Gd2O3",
        "Tb4O7",
        "Dy2O3",
        "Ho2O3",
        "Er2O3",
        "Tm2O3",
        "Yb2O3",
        "Lu2O3",
        "Y2O3",
        "Sc2O3",
    )
}


def oxide_path(header: str) -> tuple[str, Sample] | None:
    """Only explicit analyte / scale paths. Basket shares retain their denominator."""
    parts = [_fold(x) for x in header.split("|")]
    if len(parts) == 3 and _IN_SITU.fullmatch(parts[0]):
        parts = parts[1:]
    if len(parts) != 2 or not (oxide := _OXIDES.get(parts[0])):
        return None
    scale = parts[1]
    if re.fullmatch(r"%\s*(?:of\s+)?treo", scale):
        return oxide, "TREO_SHARE"
    if re.fullmatch(r"%\s*(?:of\s+)?(?:thm|hm|heavy minerals?)", scale):
        return oxide, "HEAVY_MINERAL_FRACTION"
    if scale in {"ppm", "g/t", "%", "wt%"}:
        return oxide, "WHOLE_ORE"
    return None
