import re
from typing import Literal
from unicodedata import normalize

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
    "ore": "tonnage_mt",
    "material": "tonnage_mt",
    "mreo": "mreo_ppm",
    "ndpr": "ndpr_ppm",
    "u": "u_ppm",
    "th": "th_ppm",
    "containedtreo": "contained_treo_kt",
    "containedmreo": "contained_mreo_kt",
}


def header_field(header: str, basis: str) -> FieldName | None:
    name = normalize("NFKC", header)
    compact = re.sub(r"[\s|()%]+", "", _UNIT.sub("", name)).casefold()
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
