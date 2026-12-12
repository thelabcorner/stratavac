"""CLI smoke tests with StrataVac monkeypatched (no hardware, no serial).

The fake device returns *real* Pressure objects inside a snapshot stub
so CLI formatting exercises the shipped types, not lookalikes.
"""

import json
from types import SimpleNamespace

import pytest

import stratavac.cli as cli
from stratavac.pressure import Pressure, PressureUnit, UnitCode

try:
    from stratavac import Sensor
except ImportError:  # pragma: no cover - layout fallback
    from stratavac.protocol import Sensor


class FakeStrataVac:
    instances = []

    def __init__(self, port=None, *args, **kwargs):
        self.port = port
        self.kwargs = kwargs
        self.connected = False
        self.polled = False
        FakeStrataVac.instances.append(self)

    def connect(self, *args, **kwargs):
        self.connected = True

    def close(self):
        self.connected = False

    def disconnect(self):
        self.connected = False

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def poll_all(self):
        self.polled = True
        pressures = {
            Sensor.VAC1: Pressure.from_token("1.0", PressureUnit.TORR),
            Sensor.VAC2: Pressure.from_token("2.0", PressureUnit.TORR),
            Sensor.VAC3: Pressure.from_token("3.0", PressureUnit.TORR),
        }
        return SimpleNamespace(
            pressures=pressures,
            unit=UnitCode.TORR,
            bleed_setpoint_raw="42",
            replies={"VAC1": "1.0", "VAC2": "2.0", "VAC3": "3.0", "U": "0", "SPB": "42"},
        )


@pytest.fixture()
def fake_device(monkeypatch):
    FakeStrataVac.instances.clear()
    monkeypatch.setattr(cli, "StrataVac", FakeStrataVac)
    return FakeStrataVac


def test_cli_read_json_output(fake_device, capsys):
    rc = cli.main(["read", "--port", "COM99", "--json"])
    assert rc in (0, None)
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed  # non-empty JSON document
    assert FakeStrataVac.instances[0].port == "COM99"
    assert FakeStrataVac.instances[0].polled is True


def test_cli_read_text_output(fake_device, capsys):
    rc = cli.main(["read", "--port", "COM99"])
    assert rc in (0, None)
    out = capsys.readouterr().out
    assert out.strip()
    assert FakeStrataVac.instances[0].port == "COM99"
