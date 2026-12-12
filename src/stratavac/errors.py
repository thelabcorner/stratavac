"""Exception hierarchy for the stratavac driver.

Every error raised by the driver on a device/transport failure derives
from :class:`StrataVacError` so callers can catch one base type.
"""

from __future__ import annotations

__all__ = [
    "StrataVacError",
    "PortNotFoundError",
    "TransportError",
    "DeviceTimeoutError",
    "HandshakeError",
    "ProtocolError",
    "UnsupportedUnitError",
    "MutationNotAllowedError",
]


class StrataVacError(Exception):
    """Base class for all stratavac driver errors."""


class PortNotFoundError(StrataVacError):
    """No serial port matching the StrataVac discovery filter was found."""


class TransportError(StrataVacError):
    """The underlying byte transport failed (open/write/read/close)."""


class DeviceTimeoutError(StrataVacError):
    """The device did not reply with the expected tag before the deadline."""


class HandshakeError(StrataVacError):
    """The device did not produce a recognised handshake reply in time."""


class ProtocolError(StrataVacError):
    """A device reply could not be interpreted (bad/missing value)."""


class UnsupportedUnitError(ProtocolError):
    """The device reported a unit code outside the evidenced 0..3 range."""


class MutationNotAllowedError(StrataVacError):
    """A state-changing command was attempted without mutation opt-in.

    Raised *before* any byte is written when ``allow_mutation`` is False.
    """
