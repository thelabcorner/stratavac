"""Typed pressure values and unit handling.

The StrataCapture vendor application performs *no* numeric unit
conversion: the device returns a reading already expressed in the
selected unit, and Java code (``ReadoutDisplay`` /
``ProcessTrackerCompact$LiveDataListener``) only maps the ``U`` index
to a display label. The pascal factors below are therefore purely
host-side physical conversions carried over from the original DigiHash
driver (``STRATAVAC.py:42-97``); the vendor never converts.

Error provenance: vendor ``serialEvent`` replaces any value containing
``ERROR`` or ``RANGE`` with ``"---"`` (c_p.txt:312-324). This driver
deliberately keeps the original token in :attr:`Pressure.raw` with
``value is None`` and ``out_of_range=True`` so callers can distinguish
``ERROR`` from ``RANGE``/``---`` instead of collapsing them.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, IntEnum, auto

__all__ = [
    "PressureUnit",
    "UnitCode",
    "Pressure",
    "to_pascal_factor",
]


class PressureUnit(Enum):
    """Physical pressure units for host-side conversion only.

    The vendor performs NO conversion; these members exist so callers
    can convert a device reading (already expressed in its selected
    unit) between physical units on the host.
    """

    TORR = auto()
    MTORR = auto()
    PASCAL = auto()
    KPA = auto()
    ATM = auto()
    MBAR = auto()
    BAR = auto()

    @classmethod
    def to_pascal_factor(cls, unit: "PressureUnit") -> float:
        """Return the factor converting ``unit`` values to pascals.

        Carried from the DigiHash driver (``STRATAVAC.py:52-69``).
        Host-side physical conversion only -- the vendor performs NO
        conversion on device values.
        """
        factors = {
            cls.TORR: 133.3223684,
            cls.MTORR: 0.1333223684,
            cls.PASCAL: 1.0,
            cls.KPA: 1000.0,
            cls.ATM: 101325.0,
            cls.MBAR: 100.0,
            cls.BAR: 100000.0,
        }
        try:
            return factors[unit]
        except KeyError as exc:
            raise ValueError(f"No conversion factor to Pa found for {unit}.") from exc


def to_pascal_factor(unit: PressureUnit) -> float:
    """Module-level alias for :meth:`PressureUnit.to_pascal_factor`."""
    return PressureUnit.to_pascal_factor(unit)


class UnitCode(IntEnum):
    """Device unit index reported in the ``U=<int>`` reply key.

    Label order ``[Torr, mBar, KPa, mTorr]`` is proven in three vendor
    label arrays (``ReadoutDisplay`` lambda, ``LiveDataListener``,
    ``StaticVariables.UNITS``). Whether the firmware ever returns
    code 3, and whether returned values are already converted to the
    labelled unit, is INFERRED -- Java performs zero conversion.
    Code 3 (``mTorr``) semantics are UNVERIFIED: vendor label only.
    """

    TORR = 0
    MBAR = 1
    KPA = 2
    MTORR = 3

    @property
    def label(self) -> str:
        """Vendor display label for this code."""
        return ["Torr", "mBar", "KPa", "mTorr"][int(self)]

    @property
    def pressure_unit(self) -> PressureUnit:
        """The :class:`PressureUnit` member of the same name."""
        return {
            UnitCode.TORR: PressureUnit.TORR,
            UnitCode.MBAR: PressureUnit.MBAR,
            UnitCode.KPA: PressureUnit.KPA,
            UnitCode.MTORR: PressureUnit.MTORR,
        }[self]


@dataclass
class Pressure:
    """A single pressure reading.

    ``value`` is ``None`` for marker tokens (``ERROR``/``RANGE``/
    ``---``); in that case ``out_of_range`` is True and ``raw`` keeps
    the original token so the marker provenance is not lost.
    """

    value: float | None
    unit: PressureUnit
    raw: str | None = None
    out_of_range: bool = False

    @classmethod
    def from_token(cls, token: str, unit: PressureUnit) -> "Pressure":
        """Build a Pressure from a raw reply token string.

        The token is stripped. If it contains ``ERROR`` or ``RANGE``
        (case-insensitive substring, mirroring the vendor check) or is
        exactly ``"---"``, the result has ``value=None``,
        ``out_of_range=True`` and ``raw`` set to the stripped token.
        Otherwise the token is parsed with ``float()`` (scientific
        notation supported) and ``ValueError`` propagates on garbage.
        """
        text = token.strip() if isinstance(token, str) else str(token).strip()
        upper = text.upper()
        if "ERROR" in upper or "RANGE" in upper or text == "---":
            return cls(value=None, unit=unit, raw=text, out_of_range=True)
        return cls(value=float(text), unit=unit, raw=None, out_of_range=False)

    def convert_to(self, target: PressureUnit) -> "Pressure":
        """Convert to ``target`` unit via pascal factors (host-side only).

        A marker reading (``value is None``) converts to a marker
        reading in the target unit, preserving ``raw``/``out_of_range``.
        """
        if self.value is None:
            return Pressure(
                value=None, unit=target, raw=self.raw, out_of_range=self.out_of_range
            )
        value_in_pa = self.value * PressureUnit.to_pascal_factor(self.unit)
        converted = value_in_pa / PressureUnit.to_pascal_factor(target)
        return Pressure(value=converted, unit=target, raw=self.raw, out_of_range=False)

    def __str__(self) -> str:
        if self.value is None:
            marker = "ERROR" if (self.raw and "ERROR" in self.raw.upper()) else "RANGE"
            return f"{marker} {self.unit.name}"
        return f"{self.value} {self.unit.name}"
