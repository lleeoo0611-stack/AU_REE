"""Canonical research keys. Never use a document locator to identify an estimate."""

import re
from collections.abc import Collection
from datetime import date
from unicodedata import normalize

from domain.basis import GradeBasis
from domain.headers import grade_analyte, source_units
from extraction.cell_candidates import normalize_cell
from extraction.logical_evidence import fingerprint
from extraction.native_scope import _MARKER, _QUANTITY, _cutoff, compact
from extraction.table_context import cutoff_column
from extraction.table_evidence import GridCell
from ingestion.reference_resolver import _DATE, _parse

# Only remove a leading document locator and the clauses already bound to typed
# fields. Keep residual words and mathematical signs, including oxide exclusions.
_TABLE = re.compile(
    r"^(?:table|tbl\.?)\s+(?:no\.?\s*)?(?:[a-z]?\d+(?:[.-]\d+)*[a-z]?|[ivxlcdm]+)\b\s*(?:[:.)]|[-–—]\s)?\s*"
)
_EFFECTIVE = re.compile(r"\b(?:as (?:at|of)|effective date)\s*[:=]?\s*(" + _DATE + r")\b")
_LIMIT = re.compile(_MARKER + r"\s*[:=]?\s*" + _QUANTITY + "|" + _QUANTITY + r"\s*" + _MARKER)
_CLASS = re.compile(r"(?:measured|indicated|inferred|probable|proved|proven|total|sub[ -]?total)")
_TYPE = re.compile(
    r"\b(?:mineral resources?(?: estimates?)?|mre|ore reserves?|exploration targets?)\b"
)


def canonical(text: str) -> str:
    # Fold full-width typography, but preserve superscripts, chemical formulae and signs.
    text = "".join(normalize("NFKC", c) if "！" <= c <= "～" else c for c in normalize("NFC", text))
    return compact(text.replace("−", "-").replace("’", "'"))


def numeral(raw: str) -> str:
    """Lexical equivalence only. No arithmetic, rescaling or guesses from magnitude."""
    value = normalize_cell(raw)
    if value.type != "numeric":
        raise ValueError("Non-numeric research value")
    text = value.value_text.replace(",", "").replace("−", "-").lower()
    mantissa, sep, exponent = text.partition("e")
    whole, _, fraction = mantissa.lstrip("+-").partition(".")
    sign = "-" if text.startswith("-") else ""
    return (
        sign
        + (whole.lstrip("0") or "0")
        + ("." + fraction.rstrip("0")).rstrip(".")
        + sep
        + exponent
    )


def measurement_key(basis: GradeBasis | None) -> str | None:
    if (
        not basis
        or not basis.usable
        or "UNKNOWN" in (basis.measurement, basis.material, basis.method)
    ):
        return None
    return fingerprint(
        basis.material,
        basis.sample,
        basis.method,
        basis.measurement,
        basis.cerium,
        basis.yttrium,
        basis.scandium,
        canonical(basis.definition) if basis.definition else None,
    )


def _label(text: str, aliases: Collection[str]) -> str:
    text = _TABLE.sub("", canonical(text))
    # Only the already assigned roster identity can replace a name in a caption.
    for alias in sorted(aliases, key=lambda s: (-len(s), s)):
        text = re.sub(
            r"(?<!\w)" + re.escape(canonical(alias)) + r"(?!\w)(?: project\b)?", " ", text
        )
    # A title-length separator is decorative only adjacent to the typed label.
    text = re.sub(r"\s+-\s+(?=" + _TYPE.pattern + r")", " ", text)
    text = _TYPE.sub(" ", text)
    return compact(re.sub(r"(?<!\d)[,:;.]|[,:;.](?!\d)|\s+[–—]\s+|\(\s*\)", " ", text))


def _limit(value: str, unit: str, basis: str) -> str:
    return fingerprint(
        numeral(value), "%" if unit == "wt%" else unit, canonical(basis).replace(" ", "")
    )


def conditions(
    labels: list[str],
    qualifiers: tuple[GridCell, ...],
    published: date,
    issues: list[str],
    *,
    aliases: Collection[str] = (),
) -> tuple[str | None, str | None, str | None]:
    """Use the existing local scope and citation parsers, never a publication year."""
    dates = set()
    invalid_date = False
    limits = set()
    conflict = False
    residual = []
    for label in labels:
        text = canonical(label)
        for marker in _EFFECTIVE.finditer(text):
            if day := _parse(marker[1]):
                dates.add(day)
                text = text.replace(marker[0], " ")
            else:
                invalid_date = True
        try:
            cutoff = _cutoff(text)
        except ValueError:
            conflict = True
        else:
            if cutoff:
                limits.add(_limit(str(cutoff[0]), cutoff[1], cutoff[2]))
                text = _LIMIT.sub(" ", text)
        meaning = _label(text, aliases)
        if meaning and not _CLASS.fullmatch(meaning):
            residual.append(meaning)
    for h, v in zip(qualifiers[::2], qualifiers[1::2], strict=True):
        if not cutoff_column(h.text):
            residual.append(fingerprint(canonical(h.text), canonical(v.text)))
            continue
        units = source_units(h.text, v.text)
        analyte = grade_analyte(h.text)
        if (
            normalize_cell(v.text).type != "numeric"
            or len(units) != 1
            or not units <= {"ppm", "%", "wt%"}
            or not analyte
        ):
            conflict = True
            residual.append(fingerprint(canonical(h.text), canonical(v.text)))
        else:
            # Preserve exclusions and inequalities, even when the lead analyte matches.
            basis = re.sub(_MARKER + r"|\bppm\b|(?:wt)?%|[():|]", " ", canonical(h.text))
            limits.add(_limit(v.text, units.pop(), basis))
    if invalid_date or len(dates) > 1 or any(x > published for x in dates):
        issues.append("EFFECTIVE_DATE_CONFLICT")
        dates.clear()
    if len(limits) > 1 or conflict:
        issues.append("CUTOFF_UNRESOLVED")
        residual.append(fingerprint("indeterminate", sorted(limits)))
        limits.clear()
    return (
        fingerprint(dates.pop().isoformat()) if dates else None,
        next(iter(limits), None),
        fingerprint(sorted(set(residual))) if residual else None,
    )


def reading_keys(
    category: str | None, role: str | None, values: tuple[str, str], units: list[str]
) -> dict[str, str]:
    """The category and aggregation level identify a detail, never an entire estimate."""
    slot = fingerprint(category, role)
    scale = fingerprint(units[0], "%" if units[1] == "wt%" else units[1])
    literal = fingerprint(slot, scale, *map(numeral, values))
    return dict(detail_key=slot, scale_key=scale, literal_signature=literal)
