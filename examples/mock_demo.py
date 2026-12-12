#!/usr/bin/env python3
"""Hardware-free demo of the stratavac driver.

``FakeTransport`` implements the driver's transport contract
(``open`` / ``close`` / ``write`` / ``read`` / ``is_open``) with scripted
replies, so the full connect/handshake/poll sequence runs with no
StrataVac hardware and no ``pyserial`` installed.

Run from the repository root:

    Windows:  $env:PYTHONPATH = "src"; python examples\\mock_demo.py
    POSIX:    PYTHONPATH=src python examples/mock_demo.py
"""

from __future__ import annotations

from stratavac import Sensor, StrataVac

# Scripted device replies, keyed by the command prefix they answer.
_SCRIPTED_REPLIES: tuple[tuple[bytes, bytes], ...] = (
    (b"A?", b"A=1\r\n"),
    (b"U?", b"U=0\r\n"),
    (b"VAC1?", b"VAC1=1.23E-3\r\n"),
    (b"VAC2?", b"VAC2=4.56E-3\r\n"),
    (b"VAC3?", b"VAC3=7.89E-4\r\n"),
    (b"SPB?", b"SPB=0.00E+0\r\n"),
)


def _reply_for(command: bytes) -> bytes:
    """Return the scripted reply line for an outbound command."""
    text = command.strip().upper()
    for prefix, reply in _SCRIPTED_REPLIES:
        if text.startswith(prefix):
            return reply
    return b""


class FakeTransport:
    """In-memory transport: queues a scripted reply per write.

    Reads return the queued bytes as a stream (up to ``max_bytes`` at a
    time), mirroring a real serial endpoint; the ``deadline`` argument is
    accepted per the transport contract and ignored because scripted
    replies are available immediately.
    """

    def __init__(self) -> None:
        self._rx = bytearray()
        self._open = False
        self.sent: list[bytes] = []

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def write(self, data: bytes) -> None:
        if isinstance(data, str):
            data = data.encode("ascii")
        self.sent.append(bytes(data))
        self._rx.extend(_reply_for(bytes(data)))

    def read(self, max_bytes: int = 4096, deadline: float | None = None) -> bytes:
        chunk = bytes(self._rx[:max_bytes])
        del self._rx[: len(chunk)]
        return chunk


def _format_pressure(pressure) -> str:
    if pressure.out_of_range:
        return f"out of range (raw token {pressure.raw!r})"
    return f"{pressure.value} {pressure.unit.name}"


def main() -> int:
    transport = FakeTransport()
    device = StrataVac(transport=transport)  # read-only by default
    device.connect()
    try:
        units = device.get_units()
        print(f"Units: {units.name} ({units.label})")

        vac1 = device.get_pressure(Sensor.VAC1)
        print(f"{Sensor.VAC1.value}: {_format_pressure(vac1)}")

        snapshot = device.poll_all()
        print("Poll all:")
        for sensor, pressure in snapshot.pressures.items():
            print(f"  {sensor.value}: {_format_pressure(pressure)}")
        unit_name = snapshot.unit.name if snapshot.unit is not None else "unknown"
        print(f"  Unit (poll cycle): {unit_name}")

        print(f"SPB raw: {device.get_bleed_setpoint_raw()}")
    finally:
        device.disconnect()

    sent = ", ".join(
        command.decode("ascii", errors="replace").strip() for command in transport.sent
    )
    print(f"Commands sent: {sent}")
    print("(read-only connect: A? handshake + queries only, no M=M)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
