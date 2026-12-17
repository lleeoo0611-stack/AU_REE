import re
from typing import Literal
from unicodedata import normalize

from .basis import GRADE_MARK, NUMBERED_TOTAL, oxide_path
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
    return _THOUSAND.sub("kt ", _MILLION.sub("Mt ", name))


def source_units(header: str, text: str = "") -> set[str]:
    """Recognise scale words on the header only. Keep its original spelling in evidence."""
    return set(_UNIT.findall(_canonical(header) + " " + text))


def header_field(header: str, basis: str) -> FieldName | None:
    name = _canonical(header)
    compact = re.sub(r"[\s|()%]+", "", _UNIT.sub("", name)).casefold()
    if compact in {"treo", "mreo"} and source_units(header) & {"t", "kt", "Mt"}:
        return "contained_treo_kt" if compact == "treo" else "contained_mreo_kt"
    if compact in _NAMES:
        return _NAMES[compact]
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


def grid_field(header: str, basis: str) -> FieldName | None:
    """Candidate only. A marked grade still needs the matching local definition."""
    if (path := oxide_path(header)) is not None:
        oxide, denominator = path
        if denominator != "WHOLE_ORE":
            return None
        return header_field(oxide, basis)
    if NUMBERED_TOTAL.fullmatch(header):
        return "treo_ppm"
    text = re.sub(r"\bgrades?\b", "", GRADE_MARK.sub("", header), flags=re.I)
    text = re.sub(r"^ore\s*\|\s*(?=tonnes?\b|tonnage\b)", "", text, flags=re.I)
    return header_field(text, basis)
