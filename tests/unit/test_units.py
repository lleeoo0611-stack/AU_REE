from decimal import Decimal

import pytest

from schemas import load_config
from validation.units import UnitNormalizer


@pytest.fixture(scope="module")
def units():
    return UnitNormalizer(load_config().domain)


@pytest.mark.parametrize(
    ("quantity", "raw", "unit", "expected", "target"),
    [
        pytest.param("mass_grade", "1.2", "%", "12000", "ppm", id="T05"),
        pytest.param("ore_mass", "100000", "kt", "100", "Mt", id="T06"),
        ("ore_mass", "1000000", "t", "1", "Mt"),
        ("ore_mass", "10.000", "Mt", "10", "Mt"),
        ("contained_mass", "1", "Mt", "1000", "kt"),
        ("contained_mass", "100", "t", "0.1", "kt"),
        ("contained_mass", "132", "kt", "132", "kt"),
        ("mass_grade", "0.88", "wt%", "8800", "ppm"),
        ("mass_grade", "30", "g/t", "30", "ppm"),
        ("mass_grade", "0", "ppm", "0", "ppm"),
        ("length", "2000", "m", "2", "km"),
        ("area", "500", "ha", "5", "km2"),
        ("area", "20000", "m²", "0.02", "km2"),
        ("area", "2", "km²", "2", "km2"),
    ],
)
def test_normalization(units, quantity, raw, unit, expected, target):
    result = units.convert(quantity, raw, unit, source_basis="TREO", target_basis="TREO")
    assert result.normalized_value == Decimal(expected)
    assert result.normalized_unit == target
    assert (result.raw_value, result.raw_unit) == (raw, unit)


@pytest.mark.parametrize(
    "value", [None, True, 1.2, "-1", "", "NaN", "Infinity", "1,2", "1.2%", "1e10"]
)
def test_no_guesses(units, value):
    with pytest.raises(ValueError, match="UNIT_ERROR"):
        units.convert("ore_mass", value, "Mt")


def test_grade_basis_required(units):
    for source, target in [(None, None), ("Nd", "Nd2O3"), ("TREO", "MREO")]:
        with pytest.raises(ValueError, match="UNIT_ERROR"):
            units.convert("mass_grade", "1", "%", source_basis=source, target_basis=target)


def test_no_fallback(units):
    for quantity, unit in [("ore_mass", "MT"), ("length", "Mt"), ("unknown", "t")]:
        with pytest.raises(ValueError, match="UNIT_ERROR"):
            units.convert(quantity, "1", unit)
