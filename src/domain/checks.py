"""INV-02 to INV-04. No inference of unreported grade or contained values."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, localcontext
from unicodedata import normalize

MASS_LIMIT = Decimal("0.02")


def treo_columns(headers: Iterable[str]) -> dict[str, str]:
    """Map flattened header paths back to the actual column labels, never offsets."""
    result: dict[str, str] = {}
    for original in headers:
        if re.fullmatch(r"(?i:(?:contained[\s|]+)?treo)[\s|(]+(?:Mt|kt|t)\)?", original.strip()):
            continue
        label = normalize("NFKC", original).casefold()
        label = re.sub(r"[\s|()%]+|\bppm\b", "", label).replace("−", "-")
        if "treo" not in label:
            continue
        if label in {"treo", "treototal", "totaltreo"}:
            key = "treo_ppm"
        elif re.fullmatch(r"treo(?:-|excluding|ex-?)ce(?:o2)?", label):
            key = "treo_no_ce_ppm"
        elif label in {"mreo/treo", "ndpr/treo"}:
            continue
        else:
            raise ValueError(f"HEADER_MAPPING_ERROR: ambiguous {original!r}")
        if key in result:
            raise ValueError(f"HEADER_MAPPING_ERROR: duplicate {key}")
        result[key] = original
    if "treo_ppm" not in result:
        raise ValueError("HEADER_MAPPING_ERROR: missing total TREO")
    return result


def check_cerium(total: Decimal, subset: Decimal | None, *, epsilon: Decimal = Decimal(0)) -> None:
    """Epsilon must come from documented source precision. Inversion alone is not proof of a swap."""
    if any(not d.is_finite() or d < 0 for d in (total, subset, epsilon) if d is not None):
        raise ValueError("invalid grade or precision")
    if subset is not None and subset - total > epsilon:
        raise ValueError("TREO_SEMANTIC_CONFLICT")


@dataclass(frozen=True)
class MassCheck:
    calculated_kt: Decimal
    relative_error: Decimal | None
    status: str


def mass_balance(
    tonnage_mt: Decimal,
    treo_ppm: Decimal,
    reported_kt: Decimal | None,
    *,
    report_increment_kt: Decimal | None = None,
    missing_reason: str = "NOT_REPORTED",
) -> MassCheck:
    """Compare against an independent reported value, never the calculated one."""
    values = [v for v in (tonnage_mt, treo_ppm, reported_kt, report_increment_kt) if v is not None]
    if any(not v.is_finite() or v < 0 for v in values) or not tonnage_mt:
        raise ValueError("invalid mass balance inputs")
    with localcontext() as ctx:
        ctx.prec = max(34, sum(len(v.as_tuple().digits) for v in values) + 6)
        calculated = tonnage_mt * treo_ppm / 1000
        if reported_kt is None:
            state = "NOT_REPORTED" if missing_reason == "NOT_REPORTED" else "REVIEW_REQUIRED"
            return MassCheck(calculated, None, state)
        if reported_kt == 0:
            return MassCheck(calculated, None, "ZERO_DENOMINATOR_REVIEW")
        diff = abs(calculated - reported_kt)
        if diff <= reported_kt * MASS_LIMIT:
            state = "PASS"
        elif report_increment_kt is not None and 2 * diff <= report_increment_kt:
            state = "ROUNDING_REVIEW"
        else:
            state = "MASS_BALANCE_ERROR"
        return MassCheck(calculated, diff / reported_kt, state)


def component_conflicts(
    total: Decimal, *, without_cerium: Decimal | None = None, magnetic: Decimal | None = None
) -> tuple[str, ...]:
    """INV-02/03 on compatible, already-normalized grades. Missing is never zero."""
    issues = []
    try:
        check_cerium(total, without_cerium)
    except ValueError as exc:
        issues.append(str(exc))
    if magnetic is not None and magnetic > total:
        issues.append("MREO_EXCEEDS_TREO")
    return tuple(issues)
