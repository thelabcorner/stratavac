"""Typed-pressure pins (plan V04/V06/V07/V13/V15, marker contract).

Evidence: serialEvent:312-324 (ERROR/RANGE substring -> "---"),
StaticVariables.constants (DVCUP_ERROR/DVCUP_RANGE/NULL_VALUE),
UNITS[4] label order (E14). Per the binding spec the new driver must
keep ERROR provenance instead of collapsing it to "---": ``from_token``
marks ERROR/RANGE/--- with ``value is None``, ``out_of_range=True`` and
the original token preserved in ``raw``.
"""

import pytest

from stratavac.pressure import Pressure, PressureUnit, UnitCode

try:  # module-level helper, if the sibling exposes one
    from stratavac.pressure import to_pascal_factor as _factor_fn
except Exception:
    _factor_fn = None


def _factor(unit):
    """Extract the Pa-per-unit factor however the sibling exposes it."""
    if _factor_fn is not None:
        return float(_factor_fn(unit))
    attr = getattr(unit, "to_pascal_factor", None)
    if attr is not None:
        return float(attr() if callable(attr) else attr)
    return float(unit.value)


# --- from_token: numeric values -------------------------------------------
def test_from_token_plain_numeric():
    p = Pressure.from_token("1.23", PressureUnit.TORR)
    assert p.value == pytest.approx(1.23)
    assert p.unit == PressureUnit.TORR
    assert p.out_of_range is False


def test_from_token_scientific_notation():
    p = Pressure.from_token("2.3E-5", PressureUnit.TORR)
    assert p.value == pytest.approx(2.3e-5)
    assert p.out_of_range is False


def test_from_token_negative_and_zero():
    assert Pressure.from_token("0", PressureUnit.PASCAL).value == 0.0
    assert Pressure.from_token("-1.5", PressureUnit.PASCAL).value == pytest.approx(-1.5)


# --- from_token: markers (provenance preserved, never a float crash) -------
@pytest.mark.parametrize("token", ["RANGE", "ERROR", "---"])
def test_from_token_markers_value_none_out_of_range(token):
    p = Pressure.from_token(token, PressureUnit.TORR)
    assert p.value is None
    assert p.out_of_range is True
    assert p.raw == token


def test_from_token_error_provenance_not_collapsed():
    # Old driver collapsed ERROR -> None indistinguishable from RANGE/---.
    # The new type must keep the original token so callers can tell.
    p = Pressure.from_token("ERROR", PressureUnit.TORR)
    assert p.raw == "ERROR"
    assert p.value is None
    assert p.out_of_range is True


def test_from_token_substring_marker_is_out_of_range():
    # Vendor rule is substring-based (serialEvent contains ERROR/RANGE);
    # a token embedding the marker must not be float-parsed either.
    for token in ("xxERRORyy", "OUTOFRANGE"):
        p = Pressure.from_token(token, PressureUnit.TORR)
        assert p.value is None, token
        assert p.out_of_range is True, token
        assert p.raw == token


# --- conversion -------------------------------------------------------------
def test_pascal_factors_pinned():
    assert _factor(PressureUnit.TORR) == pytest.approx(133.3223684)
    assert _factor(PressureUnit.MTORR) == pytest.approx(0.1333223684)
    assert _factor(PressureUnit.PASCAL) == pytest.approx(1.0)
    assert _factor(PressureUnit.KPA) == pytest.approx(1000.0)
    assert _factor(PressureUnit.ATM) == pytest.approx(101325.0)
    assert _factor(PressureUnit.MBAR) == pytest.approx(100.0)
    assert _factor(PressureUnit.BAR) == pytest.approx(100000.0)


def test_convert_torr_to_mtorr():
    p = Pressure.from_token("1.0", PressureUnit.TORR)
    converted = p.convert_to(PressureUnit.MTORR)
    assert converted.value == pytest.approx(1000.0, rel=1e-9)
    assert converted.unit == PressureUnit.MTORR


def test_convert_mbar_to_pascal():
    p = Pressure.from_token("1.0", PressureUnit.MBAR)
    converted = p.convert_to(PressureUnit.PASCAL)
    assert converted.value == pytest.approx(100.0)
    assert converted.unit == PressureUnit.PASCAL


def test_convert_preserves_marker():
    p = Pressure.from_token("RANGE", PressureUnit.TORR)
    converted = p.convert_to(PressureUnit.MTORR)
    assert converted.value is None
    assert converted.out_of_range is True


# --- UnitCode (V15): indices 0..3 incl. mTorr regression pin ----------------
def test_unitcode_values_and_labels():
    assert int(UnitCode.TORR) == 0
    assert int(UnitCode.MBAR) == 1
    assert int(UnitCode.KPA) == 2
    assert int(UnitCode.MTORR) == 3
    labels = [UnitCode.TORR.label, UnitCode.MBAR.label, UnitCode.KPA.label, UnitCode.MTORR.label]
    assert labels == ["Torr", "mBar", "KPa", "mTorr"]


def test_unitcode_maps_to_pressure_unit():
    # The pressure-unit counterpart of each code (if exposed) must agree.
    expected = {
        UnitCode.TORR: PressureUnit.TORR,
        UnitCode.MBAR: PressureUnit.MBAR,
        UnitCode.KPA: PressureUnit.KPA,
        UnitCode.MTORR: PressureUnit.MTORR,
    }
    for code, unit in expected.items():
        mapped = getattr(code, "pressure_unit", None)
        if mapped is not None:
            assert mapped == unit
