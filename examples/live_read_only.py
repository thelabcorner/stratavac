#!/usr/bin/env python3
"""Live, read-only example against a real StrataVac gauge.

Requires ``pyserial`` (installed with the ``stratavac`` package) and a
StrataVac gauge connected over USB serial. This example never mutates
device state: ``connect()`` performs only the ``A?`` handshake (plus a
best-effort ``U?`` units query) in the driver's read-only default mode,
and no setter or mode method is called.

Usage:

    python examples\\live_read_only.py --port COM3
    python examples\\live_read_only.py --port /dev/ttyUSB0
"""

from __future__ import annotations

import argparse
import sys

from stratavac import StrataVac, StrataVacError


def _format_pressure(pressure) -> str:
    if pressure.out_of_range:
        return f"out of range (raw token {pressure.raw!r})"
    return f"{pressure.value} {pressure.unit.name}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read VAC1-VAC3 pressures from a StrataVac gauge (read-only)."
    )
    parser.add_argument(
        "--port",
        required=True,
        help="Serial port device, e.g. COM3 or /dev/ttyUSB0.",
    )
    parser.add_argument(
        "--baud-rate",
        type=int,
        default=115200,
        help="Serial baud rate (vendor default: 115200).",
    )
    args = parser.parse_args()

    try:
        with StrataVac(port=args.port, baud_rate=args.baud_rate) as device:
            snapshot = device.poll_all()
            for sensor, pressure in snapshot.pressures.items():
                print(f"{sensor.value}: {_format_pressure(pressure)}")
            unit_name = snapshot.unit.name if snapshot.unit is not None else "unknown"
            print(f"Unit: {unit_name}")
            print(f"SPB raw: {snapshot.bleed_setpoint_raw}")
    except StrataVacError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
