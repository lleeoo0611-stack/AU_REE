import re
from typing import Literal
from unicodedata import normalize

from .basis import (
    GRADE_MARK,
    NUMBERED_TOTAL,
    GradeBasis,
    is_separate_cutoff,
    oxide_path,
    resolve_basis,
)
from .checks import treo_columns

FieldName = Literal[
    "tonnage_mt",
    "treo_ppm",
    "treo_no_ce_ppm",
    "mreo_ppm",
    "ndpr_ppm",
    "u_ppm",
    "th_ppm",
    "contained_treo_kt",
    "contained_mreo_kt",
]
_UNIT = re.compile(r"(?<![a-zA-Z])(?:ppm|wt%|%|g/t|Mt|kt|t)(?![a-zA-Z])")
_NAMES: dict[str, FieldName] = {
    "tonnes": "tonnage_mt",
    "tonnage": "tonnage_mt",
    "mass": "tonnage_mt",
    "ore": "tonnage_mt",
    "oretonnes": "tonnage_mt",
    "oretonnage": "tonnage_mt",
    "material": "tonnage_mt",
    "mreo": "mreo_ppm",
    "ndpr": "ndpr_ppm",
    "u": "u_ppm",
    "th": "th_ppm",
    "containedtreo": "contained_treo_kt",
    "treocontained": "contained_treo_kt",
    "treocontent": "contained_treo_kt",
    "containedmreo": "contained_mreo_kt",
}


_MILLION = re.compile(r"(?<!\w)(?:M|(?i:million))[\s|]+(?=(?i:tonnes)\b)")
_THOUSAND = re.compile(r"(?<!\w)['‘’]000[\s|]+(?=(?i:tonnes)\b)")


def _canonical(header: str) -> str:
    name = re.sub(r"%(?=[a-zA-Z])", "% ", normalize("NFKC", header))
    name = re.sub(r"\btonnes?\s*\(million\)", "Tonnes Mt", name, flags=re.I)
    if re.fullmatch(r"\s*(?:contained\s+)?treo(?:\s+content)?[\s|(]*tonnes?\)?\s*", name, re.I):
        name = re.sub(r"\btonnes?\b", "t", name, flags=re.I)
    name = re.sub(
        r"\b((?:oxide|metal) content|contained material)\s*\(tonnes?\)", r"\1 (t)", name, flags=re.I
    )
    return _THOUSAND.sub("kt ", _MILLION.sub("Mt ", name))


def source_units(header: str, text: str = "") -> set[str]:
    """Recognise scale words on the header only. Keep its original spelling in evidence."""
    return set(_UNIT.findall(_canonical(header) + " " + text))


def _layered_role(name: str) -> FieldName | None:
    """Resolve the parent, analyte and scale together. Never discard arbitrary qualifiers."""
    units = set(_UNIT.findall(name))
    if len(units) != 1:
        return None
    path = " ".join(re.sub(r"[|()\[\]]", " ", _UNIT.sub("", name)).casefold().split())
    if units <= {"ppm", "%", "g/t", "wt%"} and re.fullmatch(
        r"(?:(?:oxide (?:total )?)?grades? (?:treo|total reo|total rare earth oxides?)|"
        r"(?:treo|total rare earth oxides?) grades?|total rare earth oxides?)",
        path,
    ):
        return "treo_ppm"
    if units <= {"t", "kt", "Mt"} and re.fullmatch(
        r"(?:contained (?:material|metal|oxides?)|(?:oxide|metal) content) (?:treo|total reo|total rare earth oxides?)",
        path,
    ):
        return "contained_treo_kt"
    return None


def header_field(header: str, basis: str) -> FieldName | None:
    name = _canonical(header)
    if len(source_units(header)) > 1:
        return None
    if role := _layered_role(name):
        return role
    compact = re.sub(r"[\s|()%]+", "", _UNIT.sub("", name)).casefold()
    if compact in {"treo", "mreo"} and source_units(header) & {"t", "kt", "Mt"}:
        return "contained_treo_kt" if compact == "treo" else "contained_mreo_kt"
    if compact in _NAMES:
        role = _NAMES[compact]
        if role.endswith("_kt") and source_units(header) & {"ppm", "%", "wt%", "g/t"}:
            return None
        return role
    if compact == "treo+y2o3" and re.sub(r"\s", "", basis).casefold() == compact:
        return "treo_ppm"
    if "treo" not in compact or "/" in compact:
        return None
    if re.fullmatch(r"treo(?:-|−|excluding|ex-?)ce(?:o2)?", compact):
        return "treo_no_ce_ppm"
    try:
        treo_columns([compact])
    except ValueError:
        return None
    return "treo_ppm"


_TOTAL_LABEL = re.compile(
    r"(?<!\w)(?:Σ\s*REO|sum\s+reo|trey|treo|total reo|total rare earth oxides?)\b", re.I
)


def grade_analyte(header: str) -> str | None:
    """The printed analyte is a lead. Only a resolved definition permits normalization."""
    match = _TOTAL_LABEL.search(normalize("NFKC", header))
    return match[0] if match else None


def inventory_issue(header: str, numeric: bool) -> str | None:
    """An unidentified data column can conceal an additional grade or amount."""
    if numeric and re.fullmatch(r"[\s()|]*(?:Mt|kt|t|ppm|wt%|%)?[\s()|]*", header):
        return "INCOMPLETE_COLUMN_INVENTORY"
    if re.search(r"\b(?:contained|metal content)\b", header, re.I) or (
        "treo" in header.casefold() and source_units(header) & {"Mt", "kt", "t"}
    ):
        return "UNRESOLVED_CONTAINED_HEADER"
    return None


def grid_field(header: str, basis: str) -> FieldName | None:
    """Candidate only. A marked grade still needs the matching local definition."""
    if re.fullmatch(
        r"(?:σ\s*reo|sum\s+reo)", _UNIT.sub("", header).strip(" |()").casefold()
    ) and source_units(header) in ({"ppm"}, {"%"}, {"g/t"}, {"wt%"}):
        return "treo_ppm"
    if (path := oxide_path(header)) is not None:
        oxide, denominator = path
        if denominator != "WHOLE_ORE":
            return None
        return header_field(oxide, basis)
    if NUMBERED_TOTAL.fullmatch(header):
        return "treo_ppm"
    if len(source_units(header)) > 1:
        # Retain a single conflicting literal for diagnostics. No grade is
        # normalized until the unit validator finds exactly one scale.
        return "treo_ppm" if re.fullmatch(r"TREO[\s()%]*", _UNIT.sub("", header), re.I) else None
    if role := _layered_role(_canonical(header)):
        return role
    if re.search(r"\bgrades?\b", header, re.I) and source_units(header) & {"t", "kt", "Mt"}:
        return None
    text = re.sub(r"\bgrades?\b", "", GRADE_MARK.sub("", header), flags=re.I)
    text = re.sub(r"^ore\s*\|\s*(?=tonnes?\b|tonnage\b)", "", text, flags=re.I)
    return header_field(text, basis)


GRADE_FIELDS = {
    "treo",
    "treo_no_ce",
    "mreo",
    "ndpr",
    "nd2o3",
    "pr6o11",
    "dy2o3",
    "tb4o7",
    "th",
    "u",
}


def measurement_label(text: str) -> str:
    """Normalize explicit mass scales in the research view, never a bare quantity."""
    text = re.sub(
        r"\bthousands?\s+(?:of\s+)?(?:metric\s+)?tonnes?\b", "Tonnes kt", text, flags=re.I
    )
    text = re.sub(r"\bmillions?\s+(?:of\s+)?(?:metric\s+)?tonnes?\b", "Tonnes Mt", text, flags=re.I)
    return re.sub(r"\bmetric\s+tonnes?\b", "Tonnes t", text, flags=re.I)


def declared_units(text: str, field: str) -> set[str]:
    """Read a field-specific unit declaration, not amounts in surrounding prose."""
    result: set[str] = set()
    for clause in re.split(r"[,;\n]|(?<=\.)\s+|\band\b", text, flags=re.I):
        if re.search(
            r"\b(?:contained|recovery|ratio|cut[ -]?off|waste|price|cost)\b|[$/](?!t\b)",
            clause,
            re.I,
        ):
            continue
        if field == "mass":
            # An explicit scale in a resource title is a label. A prose amount
            # (e.g. "resources of 25 million tonnes") is not a unit declaration.
            title = re.fullmatch(
                r"(?:.*\bresources?\s*)?[(\s]*((?:thousand|million) (?:metric )?tonnes?)\s*\)?",
                clause.strip(),
                re.I,
            )
            if title:
                result.update(source_units(measurement_label(title[1])))
        name = (
            r"(?:ore\s+)?(?:tonnes?|tonnages?|mass)"
            if field == "mass"
            else rf"{field}(?:\s+grades?)?"
        )
        declaration = re.search(
            rf"\b{name}\s*(?:(?:are|is)\s+)?(?:(?:reported|expressed|given|shown)\s+)?(?:in\s+|[(:=]\s*|(?=\w|%))(.+)$",
            clause,
            re.I,
        )
        if not declaration:
            continue
        raw = declaration[1].strip(" .()")
        if field == "mass" and re.fullmatch("tonnes?", raw, re.I):
            result.add("t")
        else:
            label = measurement_label(raw)
            if re.sub(r"[\s()]+", "", _UNIT.sub("", label)).casefold() not in {"", "tonnes"}:
                continue
            result.update(source_units(label))
    return result


def research_column(header: str) -> tuple[str, str] | None:
    """Match only whole analytes; enrichment, ratios and oxide sums are different bases."""
    name = _canonical(header)
    if role := _layered_role(name):
        return role.rsplit("_", 1)[0], next(iter(source_units(header)))
    text = normalize("NFKC", header).replace("−", "-").replace("–", "-")
    text = re.sub(r"[*†‡]+", "", text).replace("|", " ")
    text = re.sub(r"\b(?:(?i:millions?)|M)\b(?=[() ]*(?i:tonnes)\b)", "Mt", text)
    text = re.sub(r"\b(?i:tonnes|tonnage)\s*\(\s*(?:[mM]|(?i:millions?))\s*\)", "Tonnes Mt", text)
    text = re.sub(r"[‘’']000\s*(?=(?i:tonnes))", "kt ", text)
    text = re.sub(r"%(?=[A-Za-z])", "% ", text)
    if ratio := re.fullmatch(r"(mreo|ndpr)\s*%\s*(?:of\s+)?treo", text.strip(), re.I):
        return ratio[1].lower() + "_share_pct", "% TREO"
    if re.fullmatch(r"(?:contained\s+)?treo\s*\(?tonnes?\)?", text.strip(), re.I):
        return "contained_treo", "t"
    units = set(_UNIT.findall(text))
    if len(units) != 1:
        return None
    unit = units.pop()
    name = re.sub(r"[\s()\[\]]", "", _UNIT.sub("", text)).casefold()
    if unit in {"t", "kt", "Mt"}:
        if name in {"treo", "containedtreo", "treocontained", "treocontent"}:
            return "contained_treo", unit
        if name in {"tonnes", "tonnage", "mass", "ore", "oretonnes", "material", "tonne", ""}:
            return "tonnage", unit
        return None
    if name in {"treo-ce", "treo-ceo2", "treoexceo2", "treoexcludingceo2"}:
        return "treo_no_ce", unit
    if name in {"rareearthstreo", "totaltreo", "treototal", "treograde", "gradetreo"}:
        name = "treo"
    if name in GRADE_FIELDS:
        return name, unit
    return None


PERIOD_PARENT = re.compile(
    r"(?P<period>(?:current|previous|prior|historical)(?: (?:year|period|estimate))?|(?:FY\s*)?(?:19|20)\d{2})"
    r"(?: (?:mineral )?resources?(?: estimate)?)?",
    re.I,
)


def column_period(header: str) -> str | None:
    parent, separator, _ = header.partition(" | ")
    match = PERIOD_PARENT.fullmatch(parent.strip())
    return match["period"] if separator and match else None


def native_basis(text: str, columns: tuple[str, ...], captions: tuple[str, ...]) -> GradeBasis:
    """Scope only a uniquely corroborated caption and complete printed header."""
    lines = [" ".join(line.split()) for line in text.splitlines()]
    key = " ".join(" ".join(columns).split())
    if not key or lines.count(key) != 1:
        return resolve_basis("TREO", tuple(lines))
    header = lines.index(key)
    if len(captions) == 1 and is_separate_cutoff(captions[0], columns):
        caption = " ".join(captions[0].split())
        if lines.count(caption) == 1 and lines.index(caption) < header:
            lines[lines.index(caption)] = ""
    # A neighbouring, fully identified minus-Ce column is not a basket definition.
    # Keep the rest of the printed line and every other occurrence as vetoes.
    roles = [grid_field(label, "TREO") for label in columns]
    if roles.count("treo_ppm") == roles.count("treo_no_ce_ppm") == 1:
        lines[header] = " ".join(
            label for label, role in zip(columns, roles, strict=True) if role != "treo_no_ce_ppm"
        )
    return resolve_basis("TREO", tuple(lines))
