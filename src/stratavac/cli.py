"""Command-line interface (read-only).

Subcommands:

* ``stratavac ports`` -- list enumerated serial ports.
* ``stratavac read --port PORT [--json]`` -- handshake and run one
  poll cycle, printing human-readable lines or JSON.

No state-changing commands are exposed; the CLI always constructs the
device read-only.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from .device import StrataVac
from .errors import StrataVacError
from .protocol import Sensor

__all__ = ["main"]


def _pressure_for(snapshot: object, sensor: Sensor):
    """Look up a sensor pressure tolerating Sensor- or str-keyed maps."""
    pressures = getattr(snapshot, "pressures", {}) or {}
    if sensor in pressures:
        return pressures[sensor]
    return pressures.get(sensor.value)


def _cmd_ports(args: argparse.Namespace) -> int:
    try:
        from serial.tools.list_ports import comports
    except ImportError:
        print(
            "error: pyserial is required to list ports; install it with "
            "'pip install pyserial'.",
            file=sys.stderr,
        )
        return 2
    for port in comports():
        description = getattr(port, "description", None) or ""
        device = getattr(port, "device", "")
        if description:
            print(f"{device}: {description}")
        else:
            print(f"{device}")
    return 0


def _cmd_read(args: argparse.Namespace) -> int:
    device = StrataVac(args.port, read_only=True)
    try:
        device.connect(handshake=True)
        snapshot = device.poll_all()
    except StrataVacError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # surface unexpected failures as CLI errors
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            device.disconnect()
        except Exception:
            pass

    sensors = (Sensor.VAC1, Sensor.VAC2, Sensor.VAC3)
    unit = getattr(snapshot, "unit", None)
    unit_name = unit.name if unit is not None else None
    spb = getattr(snapshot, "bleed_setpoint_raw", None)

    if args.json:
        payload: dict[str, object] = {}
        for sensor in sensors:
            pressure = _pressure_for(snapshot, sensor)
            if pressure is None:
                payload[sensor.value.lower()] = {
                    "value": None,
                    "unit": None,
                    "raw": None,
                }
            else:
                payload[sensor.value.lower()] = {
                    "value": pressure.value,
                    "unit": pressure.unit.name if pressure.unit is not None else None,
                    "raw": pressure.raw,
                }
        payload["unit"] = unit_name
        payload["spb"] = spb
        print(json.dumps(payload, indent=2))
    else:
        for sensor in sensors:
            pressure = _pressure_for(snapshot, sensor)
            label = sensor.value
            if pressure is None:
                print(f"{label}: unavailable")
            else:
                print(f"{label}: {pressure}")
        print(f"Unit: {unit_name if unit_name is not None else 'unknown'}")
        if spb is not None:
            print(f"SPB: {spb}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``stratavac`` console script."""
    parser = argparse.ArgumentParser(
        prog="stratavac",
        description=(
            "Read-only StrataVac gauge tool (community reimplementation; "
            "not affiliated with DigiVac)."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("ports", help="List enumerated serial ports.")

    read_parser = subparsers.add_parser(
        "read", help="Handshake and poll VAC1/VAC2/VAC3/U/SPB once."
    )
    read_parser.add_argument(
        "--port",
        required=True,
        help="Serial port device, e.g. COM7 or /dev/ttyUSB0.",
    )
    read_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON instead of human-readable lines.",
    )

    args = parser.parse_args(argv)
    if args.command == "ports":
        return _cmd_ports(args)
    if args.command == "read":
        return _cmd_read(args)
    parser.print_help(file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
