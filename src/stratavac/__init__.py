"""Community StrataVac serial driver (not affiliated with DigiVac).

Reimplemented from StrataCapture reverse-engineering artifacts and
the original DigiHash Python driver. Core modules import cleanly
without pyserial; the serial dependency is loaded lazily by
:class:`SerialTransport`.
"""

from . import errors
from .device import PollSnapshot, StrataVac
from .errors import (
    DeviceTimeoutError,
    HandshakeError,
    MutationNotAllowedError,
    PortNotFoundError,
    ProtocolError,
    StrataVacError,
    TransportError,
    UnsupportedUnitError,
)
from .pressure import Pressure, PressureUnit, UnitCode
from .protocol import Control, Sensor
from .transport import PortInfo, SerialTransport, Transport, find_stratavac_port

# Compatibility aliases (DigiHash-era names).
PressureUnits = PressureUnit
StrataUnits = UnitCode
Slot = Sensor

__all__ = [
    "StrataVac",
    "Pressure",
    "PressureUnit",
    "UnitCode",
    "Sensor",
    "Control",
    "PollSnapshot",
    "SerialTransport",
    "Transport",
    "find_stratavac_port",
    "PortInfo",
    "errors",
    "StrataVacError",
    "PortNotFoundError",
    "TransportError",
    "DeviceTimeoutError",
    "HandshakeError",
    "ProtocolError",
    "UnsupportedUnitError",
    "MutationNotAllowedError",
    "PressureUnits",
    "StrataUnits",
    "Slot",
]
