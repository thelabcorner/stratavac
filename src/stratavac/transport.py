"""Byte transport abstraction and (lazy) pyserial implementation.

The ``serial`` package is imported lazily, only inside
:meth:`SerialTransport.open` and the default port enumerator, so the
core package -- including this module -- imports cleanly on machines
without pyserial installed. Tests inject a fake transport instead.

Evidence: vendor port filter is descriptive-name-contains
``"USB Serial Port"`` (``Microcontroller.c_p.txt:169-170``) and serial
parameters are ``setComPortParameters(115200, 8, 1, 0)``
(``c_p.txt:638-642``). The FTDI/FT231X fallback in
:func:`find_stratavac_port` is a documented convenience carried from
the original DigiHash driver (``STRATAVAC.py:205-214``, which matched
``'FT231X' in description``); the vendor performs no such matching.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Protocol, runtime_checkable

from .errors import PortNotFoundError, TransportError
from .protocol import BAUD_RATE, PORT_DESCRIPTION_FILTER

logger = logging.getLogger(__name__)

__all__ = [
    "Transport",
    "PortInfo",
    "find_stratavac_port",
    "SerialTransport",
]


@runtime_checkable
class Transport(Protocol):
    """Minimal byte-transport contract the device layer depends on."""

    def open(self) -> None:
        """Open the underlying endpoint."""
        ...

    def close(self) -> None:
        """Close the underlying endpoint."""
        ...

    def write(self, data: bytes) -> None:
        """Write ``data`` bytes to the device."""
        ...

    def read(self, max_bytes: int, deadline: float) -> bytes:
        """Read up to ``max_bytes`` bytes, waiting no later than ``deadline``.

        ``deadline`` is an absolute value on the caller's monotonic
        clock. Implementations may return fewer bytes (including
        ``b\"\"``) when nothing is available yet.
        """
        ...

    @property
    def is_open(self) -> bool:
        """Whether the endpoint is currently open."""
        ...


@dataclass
class PortInfo:
    """One enumerated serial port."""

    device: str
    description: str = ""


def _entry_device_description(entry: object) -> tuple[str, str]:
    """Extract ``(device, description)`` from an enumerator entry.

    Accepts :class:`PortInfo`, pyserial port objects (``device`` /
    ``description`` attributes), plain dicts, and ``(device,
    description)`` sequences. ``None`` descriptions become ``""``.
    """
    if isinstance(entry, PortInfo):
        return entry.device, entry.description or ""
    if isinstance(entry, dict):
        return str(entry.get("device", "")), str(entry.get("description") or "")
    device = getattr(entry, "device", None)
    if device is not None:
        return str(device), str(getattr(entry, "description", None) or "")
    if isinstance(entry, (tuple, list)) and entry:
        description = str(entry[1]) if len(entry) > 1 and entry[1] else ""
        return str(entry[0]), description
    return str(entry), ""


def _default_enumerator() -> list[object]:
    """Enumerate ports via pyserial, imported lazily."""
    try:
        from serial.tools.list_ports import comports
    except ImportError as exc:
        raise PortNotFoundError(
            "pyserial is required to enumerate serial ports; "
            "install it with 'pip install pyserial'."
        ) from exc
    return list(comports())


def find_stratavac_port(
    enumerator: Callable[[], Iterable[object]] | Iterable[object] | None = None,
) -> str:
    """Return the device string of the first StrataVac-looking port.

    The preferred match is the vendor filter: the first enumerated
    port whose description contains :data:`PORT_DESCRIPTION_FILTER`
    (``"USB Serial Port"``, ``Microcontroller.c_p.txt:169``). As a
    documented fallback (carried from the DigiHash driver's FTDI
    matching, ``STRATAVAC.py:212``), the first port whose description
    contains ``"FTDI"`` or ``"FT231X"`` is returned when no vendor
    match exists.

    ``enumerator`` is an optional zero-argument callable returning
    ``PortInfo``-like entries (or such an iterable directly). When
    omitted, pyserial's ``comports()`` is used (imported lazily).

    Raises :class:`PortNotFoundError` when nothing matches (or when
    pyserial is unavailable for the default enumeration).
    """
    entries: Iterable[object]
    if enumerator is None:
        entries = _default_enumerator()
    elif callable(enumerator):
        entries = enumerator()
    else:
        entries = enumerator

    ports = [_entry_device_description(entry) for entry in entries]

    for device, description in ports:
        if device and PORT_DESCRIPTION_FILTER in description:
            logger.debug("Selected port %s (%s)", device, description)
            return device

    for device, description in ports:
        if device and ("FTDI" in description or "FT231X" in description):
            logger.debug(
                "Selected port %s (%s) via FTDI fallback", device, description
            )
            return device

    raise PortNotFoundError(
        "No StrataVac serial port found (no description containing "
        f"{PORT_DESCRIPTION_FILTER!r} or an FTDI/FT231X fallback)."
    )


# jSerialComm values are mapped to pyserial constants generically:
# data bits 5/6/7/8 -> FIVEBITS/SIXBITS/SEVENBITS/EIGHTBITS,
# parity 0=NONE,1=EVEN,2=ODD,3=MARK,4=SPACE,
# stop bits 1=ONE,1.5=ONE_POINT_FIVE,2=TWO. The numeric/letter
# fallbacks equal the real pyserial constant values, so a minimal
# fake ``serial`` module without the constants still works.
_DATA_BITS_CONSTANTS = {5: "FIVEBITS", 6: "SIXBITS", 7: "SEVENBITS", 8: "EIGHTBITS"}
_PARITY_CONSTANTS = {
    0: ("PARITY_NONE", "N"),
    1: ("PARITY_EVEN", "E"),
    2: ("PARITY_ODD", "O"),
    3: ("PARITY_MARK", "M"),
    4: ("PARITY_SPACE", "S"),
}
_STOP_BITS_CONSTANTS = {
    1: ("STOPBITS_ONE", 1),
    1.5: ("STOPBITS_ONE_POINT_FIVE", 1.5),
    2: ("STOPBITS_TWO", 2),
}


class SerialTransport:
    """pyserial-backed transport. ``serial`` is imported lazily in open().

    Serial parameters default to the vendor's
    ``setComPortParameters(115200, 8, 1, 0)``: 115200 baud, 8 data
    bits, 1 stop bit, no parity (``SERIAL_PARITY=0`` is jSerialComm
    ``NO_PARITY``; ``SERIAL_STOP_BITS=1`` is ``ONE_STOP_BIT``).
    """

    def __init__(
        self,
        port: str,
        baud_rate: int = BAUD_RATE,
        data_bits: int = 8,
        stop_bits: float = 1,
        parity: int = 0,
        read_timeout: float = 0.05,
    ) -> None:
        self.port = port
        self.baud_rate = baud_rate
        self.data_bits = data_bits
        self.stop_bits = stop_bits
        self.parity = parity
        self.read_timeout = read_timeout
        self._ser = None

    @property
    def is_open(self) -> bool:
        ser = self._ser
        return bool(ser is not None and getattr(ser, "is_open", True))

    def open(self) -> None:
        """Open the port, importing pyserial lazily.

        Raises :class:`TransportError` if pyserial is not installed or
        the port cannot be opened.
        """
        if self.is_open:
            return
        try:
            import serial
        except ImportError as exc:
            raise TransportError(
                "pyserial is required for SerialTransport; install it "
                "with 'pip install pyserial' (or 'pip install stratavac')."
            ) from exc

        data_bits_name = _DATA_BITS_CONSTANTS.get(self.data_bits, "EIGHTBITS")
        bytesize = getattr(serial, data_bits_name, self.data_bits)
        parity_name, parity_fallback = _PARITY_CONSTANTS.get(
            self.parity, ("PARITY_NONE", "N")
        )
        parity = getattr(serial, parity_name, parity_fallback)
        stop_name, stop_fallback = _STOP_BITS_CONSTANTS.get(
            self.stop_bits, ("STOPBITS_ONE", 1)
        )
        stopbits = getattr(serial, stop_name, stop_fallback)

        try:
            self._ser = serial.Serial(
                port=self.port,
                baudrate=self.baud_rate,
                bytesize=bytesize,
                stopbits=stopbits,
                parity=parity,
                timeout=self.read_timeout,
            )
        except Exception as exc:
            raise TransportError(
                f"Failed to open serial port {self.port!r}: {exc}"
            ) from exc

    def close(self) -> None:
        """Close the port. Idempotent."""
        ser, self._ser = self._ser, None
        if ser is None:
            return
        try:
            ser.close()
        except Exception:  # closing must never mask the caller's flow
            logger.debug("Error while closing serial port", exc_info=True)

    def write(self, data: bytes) -> None:
        """Write ``data`` to the open port."""
        if self._ser is None:
            raise TransportError("SerialTransport is not open; call open() first.")
        try:
            self._ser.write(data)
            flush = getattr(self._ser, "flush", None)
            if callable(flush):
                flush()
        except Exception as exc:
            raise TransportError(f"Failed to write to {self.port!r}: {exc}") from exc

    def read(self, max_bytes: int, deadline: float) -> bytes:
        """Read up to ``max_bytes`` bytes, bounded by ``deadline``.

        ``deadline`` is an absolute ``time.monotonic()`` value. Returns
        whatever is available (possibly ``b\"\"``) within the remaining
        time, capped by ``read_timeout`` per underlying read.
        """
        if self._ser is None:
            raise TransportError("SerialTransport is not open; call open() first.")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return b""
        try:
            self._ser.timeout = min(self.read_timeout, remaining)
        except Exception:
            pass
        try:
            data = self._ser.read(max_bytes)
        except Exception as exc:
            raise TransportError(f"Failed to read from {self.port!r}: {exc}") from exc
        if data is None:
            return b""
        if isinstance(data, str):
            return data.encode("utf-8", errors="replace")
        return bytes(data)

    def __enter__(self) -> "SerialTransport":
        self.open()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
