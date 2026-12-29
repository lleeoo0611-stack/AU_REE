"""Interpret the issuer's grade definition without changing the printed basket."""

import re
from dataclasses import dataclass, replace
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
Method = Literal[
    "TOTAL_DIGESTION", "PARTIAL_DIGESTION", "SALT_EXTRACTION", "LEACH", "UNSPECIFIED", "UNKNOWN"
]
Measurement = Literal["TOTAL", "SOLUBLE", "EXCHANGEABLE", "EXTRACTABLE", "RECOVERED", "UNKNOWN"]
_PARTIAL = re.compile(r"\b(?:partial|incomplete|selective|weak[ -]acid)\s+digest\w*\b")
_TOTAL = re.compile(r"\b(?:full|complete|total)\s+digest\w*\b")
_SALT = re.compile(r"(?:\bammonium[ -](?:sulphate|sulfate|chloride|nitrate)\b|\(nh4\)2\s*so4\b)")
_SOLUBLE = re.compile(r"\b(?:soluble|solubility|dissolved)\b")
_EXCHANGE = re.compile(r"\b(?:exchangeable|ion[ -]exchange|desorb\w*)\b")
_EXTRACT = re.compile(r"\b(?:extract(?:able|ible|ed|ion)|leach\w*)\b")
_RECOVER = re.compile(r"\brecover\w*\b")
_ANALYTE = re.compile(r"\b(?:treo|total reo|total rare earth oxides?)\b")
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
    material: Sample
    method: Method
    measurement: Measurement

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


def _assay(text: str) -> tuple[Method, Measurement]:
    """A total-ore denominator does not imply total digestion."""
    if re.search(
        r"\b(?:un(?:known|specified|clear)|not (?:reported|specified))\b", text
    ) and re.search(r"\b(?:analytical method|assay|extraction|digestion)\b", text):
        return "UNKNOWN", "UNKNOWN"
    total = _TOTAL.search(text)
    partial = _PARTIAL.search(text)
    salt = _SALT.search(text)
    extract = _EXTRACT.search(text)
    soluble = _SOLUBLE.search(text)
    exchange = _EXCHANGE.search(text)
    recovered = _RECOVER.search(text)
    if total and (partial or salt or extract or soluble or exchange or recovered):
        return "UNKNOWN", "UNKNOWN"
    if recovered:
        return "UNSPECIFIED", "RECOVERED"
    if partial:
        return "PARTIAL_DIGESTION", "EXTRACTABLE"
    if total:
        return "TOTAL_DIGESTION", "TOTAL"
    method: Method = "UNSPECIFIED"
    if salt:
        method = "SALT_EXTRACTION"
    elif re.search(r"\bleach\w*", text):
        method = "LEACH"
    if exchange:
        return method, "EXCHANGEABLE"
    if soluble:
        return method, "SOLUBLE"
    if extract or salt or method == "LEACH":
        return method, "EXTRACTABLE"
    return "UNSPECIFIED", "TOTAL"


_CONDITIONAL_TOTAL = re.compile(r"(?<!\w)(?:σ\s*reo|sum\s+reo)\b")
_EXTRA_OXIDE = re.compile(
    r"\b(?:treo|total reo|total rare earth oxides?)\s*(?:\+|plus\b|incl(?:udes?|uding|\.)\s+)\s*(?:sc(?:2o3)?|scandium|y(?:2o3)?|yttrium)\b"
)


def _explicit_equivalence(note: str) -> bool:
    return bool(
        re.search(
            r"\b(?:total reo|total rare earth oxides?)\s*(?:\(treo\)|(?:=|means|is)\s*treo\b)"
            r"|\btreo\s*(?:=|means|is|is defined as|refers to|denotes)\s*total (?:reo|rare earth oxides?)\b",
            note,
        )
    )


def explicit_reo_basis(definition: str) -> GradeBasis | None:
    """An issuer may define REO as the total basket. Preserve the actual wording."""
    text = re.sub(r"^(?:\d+[.)]?|[*†‡]+)\s*", "", _fold(definition))
    # Only an explicit cross-reference may follow a complete definition.
    if re.search(_MINUS, text) or _assay(text)[1] != "TOTAL":
        return None
    text = re.split(r"(?<=\.) +see\b", text)[0]
    full = re.fullmatch(
        r"reo(?:\s*\((?:%|ppm|wt%|g/t)\))?\s+(?:includes?|comprises?)\s+"
        r"all (?:the )?lanthanide(?:s| elements| oxides) (?:plus|and) yttrium oxide\.?",
        text,
    )
    if not full and not re.fullmatch(
        r"reo\s*(?:=|means|is|denotes|is defined as)\s*(?:treo|total rare earth oxides?(?: \(treo\))?)\.?",
        text,
    ):
        return None
    basis = resolve_basis("TREO", (definition,))
    if not basis.usable:
        return None
    if full:
        basis = replace(basis, cerium="INCLUDED", yttrium="INCLUDED")
    return replace(basis, definition=definition)


def assay_note(text: str) -> bool:
    folded = _fold(text)
    return bool(_ANALYTE.search(folded) and _assay(folded) != ("UNSPECIFIED", "TOTAL"))


def _material(folded: str) -> Sample:
    options: list[Sample] = []
    if _FRACTION.search(folded):
        options.append("HEAVY_MINERAL_FRACTION")
    if re.search(r"\bconcentrat(?:e|es|ed)\b", folded):
        options.append("CONCENTRATE")
    if options:
        return options[0] if len(options) == 1 else "UNKNOWN"
    if _DENOM.search(folded) and not re.search(r"\bof (?:the )?(?:whole |total )?ore\b", folded):
        return "UNKNOWN"
    return "WHOLE_ORE"


def sample_basis(text: str) -> Sample:
    """Compatibility view for readers that used the combined sample code."""
    folded = _fold(text)
    material = _material(folded)
    _, measurement = _assay(folded)
    if measurement == "TOTAL":
        return material
    if material != "WHOLE_ORE" or measurement == "UNKNOWN":
        return "UNKNOWN"
    return "RECOVERED" if measurement == "RECOVERED" else "LEACHABLE"


_CUTOFF = re.compile(
    r"\(\s*(?:≥|>=?|≤|<=?)?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*ppm\s+treo\s*\+\s*sc2o3"
    r"\s+cut[ -]?off(?: grade)?\s*\)\.?$"
)


def is_separate_cutoff(caption: str, columns: tuple[str, ...]) -> bool:
    """Only a complete threshold clause with distinct, unambiguous grade columns.

    This never establishes whether the issuer includes Sc in the printed TREO.
    Do not apply to a footnote, a column label or unconstrained page text.
    """
    text = _fold(caption)
    clause = _CUTOFF.search(text)
    if not clause:
        return False
    title = text[: clause.start()].strip()
    if sample_basis(title) != "WHOLE_ORE" or _assay(title) != ("UNSPECIFIED", "TOTAL"):
        return False
    if not re.search(r"\b(?:mre|mineral resources?(?: estimate)?)$", title) or re.search(
        r"\b(?:treo|sc2o3|scandium)\b", title
    ):
        return False
    labels = [_fold(x) for x in columns]
    for analyte in ("treo", "sc2o3"):
        if sum(bool(re.fullmatch(analyte + r"\s*(?:\(ppm\)|ppm)", x)) for x in labels) != 1:
            return False
    return not any(_EXTRA_OXIDE.search(x) for x in labels)


def resolve_table_basis(
    header: str, columns: tuple[str, ...], captions: tuple[str, ...], notes: tuple[str, ...]
) -> GradeBasis:
    """Scope the caption only. Every independent note retains its veto."""
    if len(captions) == 1 and is_separate_cutoff(captions[0], columns):
        return resolve_basis(header, notes)
    return resolve_basis(header, notes + captions)


def resolve_basis(header: str, notes: tuple[str, ...] = ()) -> GradeBasis:
    """Bind a marked note exactly once. Unmarked definitions also veto contradictions."""
    folded = _fold(header)
    conditional = _CONDITIONAL_TOTAL.search(folded)
    leaf = header.split(" | ")[-1]
    number = NUMBERED_TOTAL.fullmatch(leaf)
    mark = GRADE_MARK.search(header)
    if number:
        relevant = [x for x in notes if re.match(rf"^\s*{number[1]}[.)]?\s+", x)]
    elif mark:
        relevant = [x for x in notes if (m := re.match(r"\s*([*†‡]+)", x)) and m[1] == mark[1]]
    else:
        relevant = [
            x
            for x in notes
            if _DEFINITION.search(_fold(x))
            or _DENOM.search(_fold(x))
            or assay_note(x)
            or _explicit_equivalence(_fold(x))
            or (conditional and _CONDITIONAL_TOTAL.search(_fold(x)))
            or _EXTRA_OXIDE.search(_fold(x))
        ]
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
                or _EXTRA_OXIDE.search(normalized)
                or re.search(_MINUS + r"(?:ce|sc|yttrium|y2o3)", normalized)
            )
        ):
            relevant.append(candidate)
    definition = relevant[0] if len(relevant) == 1 else None
    text = _fold(" ".join((header, *relevant)))
    note = _fold(definition or "")
    ce, y, sc = (_inclusion(text, k) for k in _COMPONENTS)
    sample = sample_basis(text)
    method, measurement = _assay(text)
    issues = []
    if conditional and not re.fullmatch(r"(?:σ\s*reo|sum\s+reo)\s*(?:=|means|is)\s*treo[.]?", note):
        issues.append("UNRESOLVED_FORMULA")
    if re.search(r"\btrey\b", folded):
        issues.append("UNRESOLVED_FORMULA")
    if _EXTRA_OXIDE.search(text):
        issues.append("EXTENDED_OXIDE_BASKET")
    if (
        re.search(r"\btotal\s+reo\b", _fold(header))
        and not re.search(r"\btreo\b", _fold(header))
        and not (definition and _explicit_equivalence(note))
    ):
        issues.append("UNRESOLVED_FORMULA")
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
    return GradeBasis(
        ce, y, sc, sample, definition, tuple(issues), _material(text), method, measurement
    )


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
