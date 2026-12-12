"""Device-level pins over ReplayTransport (plan V01-V03, V06-V08, V13,
V15-V28 semantics, mapped to the binding API spec).

Connect-script convention (binding spec): ``connect()`` sends ONLY the
``A?\\n`` handshake plus a best-effort read-only ``U?\\n`` -- never
``M=M`` unless ``manual_mode=True`` *and* ``allow_mutation=True``.
Every script therefore starts ``[(b"A?\\n", <hs>), (b"U?\\n", b"U=0\\r\\n")]``.
"""

import inspect

import pytest

try:
    from stratavac import Sensor, StrataVac, UnitCode
except ImportError:  # pragma: no cover - layout fallback
    from stratavac.protocol import Sensor
    from stratavac.pressure import UnitCode
    from stratavac.driver import StrataVac

from stratavac.errors import (
    DeviceTimeoutError,
    HandshakeError,
    MutationNotAllowedError,
    UnsupportedUnitError,
)
from stratavac.pressure import PressureUnit

from fakes import DeadTransport, FakeClock, ReplayTransport, make_enumerator

HS = (b"A?\n", b"A=1\r\n")
U0 = (b"U?\n", b"U=0\r\n")


def make_device(transport, clock=None, **kw):
    clock = clock or FakeClock()
    kw.setdefault("enumerator", make_enumerator([("COM7", "USB Serial Port (COM7)")]))
    return StrataVac(transport=transport, clock=clock, sleep=clock.sleep, **kw), clock


def connected(script_tail, *, chunk_size=None, clock=None, **kw):
    """Device already connect()ed against [HS, U0] + script_tail."""
    transport = ReplayTransport([HS, U0, *script_tail], chunk_size=chunk_size)
    device, clock = make_device(transport, clock=clock, **kw)
    device.connect()
    return device, transport, clock


def _is_torr(unit) -> bool:
    if unit == PressureUnit.TORR:
        return True
    return isinstance(unit, int) and not isinstance(unit, bool) and int(unit) == 0


def _pressure_for(snapshot_pressures, sensor):
    for key in (sensor, sensor.value, str(sensor)):
        try:
            if key in snapshot_pressures:
                return snapshot_pressures[key]
        except Exception:
            pass
    # Last resort: match by stringified key.
    for k, v in snapshot_pressures.items():
        if str(k).endswith(sensor.value) or sensor.value in str(k):
            return v
    raise AssertionError(f"no pressure for {sensor!r} in {snapshot_pressures!r}")


def _setter_kwargs(method, numeric=2.5, unit=None):
    """Build plausible kwargs for an unverified setter from its signature.

    The binding spec names the setters but not their exact parameters;
    adapting by parameter *name* keeps the wire-byte assertions exact
    without hard-coding a guessed signature.
    """
    params = [p for p in inspect.signature(method).parameters.values() if p.name != "self"]
    kwargs = {}
    for p in params:
        ann = str(p.annotation)
        if p.name in ("slot", "channel", "index", "sensor_id", "number", "n", "control"):
            kwargs[p.name] = 1
        elif p.name in ("sensor", "which"):
            kwargs[p.name] = Sensor.VAC1 if "Sensor" in ann else 1
        elif p.name in ("unit", "units", "code", "unit_code"):
            kwargs[p.name] = unit if unit is not None else UnitCode.MBAR
        elif p.name in ("value", "setpoint", "amount", "x", "v", "rate"):
            kwargs[p.name] = numeric
    return kwargs


def _call_setter(device, name, numeric=2.5, unit=None):
    method = getattr(device, name)
    kwargs = _setter_kwargs(method, numeric=numeric, unit=unit)
    if kwargs:
        return method(**kwargs)
    return method(numeric)


# ---------------------------------------------------------------------------
# Happy paths: exact writes, typed values (V01/V02/V04/V13)
# ---------------------------------------------------------------------------
def test_get_pressure_happy_path_exact_writes():
    device, transport, _ = connected([(b"VAC1?\n", b"VAC1=2.3E-5\r\n")])
    p = device.get_pressure(Sensor.VAC1)
    assert p.value == pytest.approx(2.3e-5)
    assert _is_torr(p.unit)
    assert transport.writes == [b"A?\n", b"U?\n", b"VAC1?\n"]
    transport.assert_exhausted()


@pytest.mark.parametrize(
    "sensor,tag,raw,expected",
    [
        (Sensor.VAC2, b"VAC2?\n", b"VAC2=4.5\r\n", 4.5),
        (Sensor.VAC3, b"VAC3?\n", b"VAC3=1.33e2\r\n", 133.0),
    ],
)
def test_get_pressure_vac2_vac3(sensor, tag, raw, expected):
    device, transport, _ = connected([(tag, raw)])
    p = device.get_pressure(sensor)
    assert p.value == pytest.approx(expected)
    assert _is_torr(p.unit)
    assert transport.writes[-1] == tag
    transport.assert_exhausted()


def test_get_bleed_setpoint_raw_returns_str():
    device, transport, _ = connected([(b"SPB?\n", b"SPB=123.4\r\n")])
    value = device.get_bleed_setpoint_raw()
    assert value == "123.4"
    assert transport.writes[-1] == b"SPB?\n"
    transport.assert_exhausted()


# ---------------------------------------------------------------------------
# Markers through the device: no exception, value None (V06/V07; fixes
# the old driver's float("ERROR") -> None ambiguity, plan §6.1)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("raw", [b"VAC1=ERROR\r\n", b"VAC1=RANGE\r\n", b"VAC1=---\r\n"])
def test_get_pressure_marker_replies_value_none(raw):
    device, transport, _ = connected([(b"VAC1?\n", raw)])
    p = device.get_pressure(Sensor.VAC1)  # must not raise
    assert p.value is None
    assert p.out_of_range is True
    transport.assert_exhausted()


def test_garbage_lines_before_valid_reply_tolerated():
    device, transport, _ = connected([(b"VAC1?\n", b"NOISE\r\nVAC1=1.0\r\n")])
    p = device.get_pressure(Sensor.VAC1)
    assert p.value == pytest.approx(1.0)
    transport.assert_exhausted()


def test_chunk_split_response_still_parsed():
    # V23: response served 3 bytes at a time (splits token and CRLF).
    device, transport, _ = connected(
        [(b"VAC1?\n", b"VAC1=1.25\r\n")], chunk_size=3
    )
    p = device.get_pressure(Sensor.VAC1)
    assert p.value == pytest.approx(1.25)
    transport.assert_exhausted()


# ---------------------------------------------------------------------------
# Timeouts (V19/V21): FakeClock makes them instant and deterministic
# ---------------------------------------------------------------------------
def test_query_timeout_dead_transport():
    clock = FakeClock()
    transport = DeadTransport()
    device, _ = make_device(transport, clock=clock)
    device.connect(handshake=False)
    with pytest.raises(DeviceTimeoutError):
        device.get_pressure(Sensor.VAC1)
    # Prompt return under the fake clock: a bounded number of polls,
    # no real-time hang (this test completing at all proves it).
    assert clock.monotonic() < 60
    assert transport.writes == [b"VAC1?\n"]


def test_query_timeout_no_reply_scripted():
    device, transport, _ = connected([(b"VAC1?\n", None)])
    with pytest.raises(DeviceTimeoutError):
        device.get_pressure(Sensor.VAC1)


def test_handshake_timeout_dead_transport():
    clock = FakeClock()
    transport = DeadTransport()
    device, _ = make_device(transport, clock=clock)
    with pytest.raises(HandshakeError):
        device.connect()
    assert clock.monotonic() < 60


@pytest.mark.parametrize(
    "hs_reply", [b"M=M\r\n", b"A3=x\r\n", b"VAC2=1.0\r\n", b"U=1\r\n"]
)
def test_handshake_accepts_any_probe_tag(hs_reply):
    transport = ReplayTransport([(b"A?\n", hs_reply), U0])
    device, _ = make_device(transport)
    device.connect()  # must not raise
    assert transport.writes == [b"A?\n", b"U?\n"]
    transport.assert_exhausted()


# ---------------------------------------------------------------------------
# Units (V15/V16): OOB raises defined error; caching + refresh
# ---------------------------------------------------------------------------
def test_get_units_out_of_range_raises():
    device, transport, _ = connected([(b"U?\n", b"U=9\r\n")])
    with pytest.raises(UnsupportedUnitError):
        device.get_units(refresh=True)


def test_get_units_caches_and_refresh_requeries():
    # connect()'s best-effort U? already cached TORR (U=0); the tail
    # script below is consumed only by the explicit refresh.
    device, transport, _ = connected([(b"U?\n", b"U=2\r\n")])
    transport.clear_writes()
    first = device.get_units()
    second = device.get_units()
    assert first == second == UnitCode.TORR  # cached at connect, no re-query
    assert transport.writes == []
    assert device.get_units(refresh=True) == UnitCode.KPA
    assert transport.writes == [b"U?\n"]
    transport.assert_exhausted()


# ---------------------------------------------------------------------------
# poll_all: exact write order after connect (V01/V02 sequencing)
# ---------------------------------------------------------------------------
def test_poll_all_exact_write_order_and_snapshot():
    tail = [
        (b"VAC1?\n", b"VAC1=1.0\r\n"),
        (b"VAC2?\n", b"VAC2=2.0\r\n"),
        (b"VAC3?\n", b"VAC3=3.0\r\n"),
        (b"U?\n", b"U=1\r\n"),
        (b"SPB?\n", b"SPB=42\r\n"),
    ]
    device, transport, _ = connected(tail)
    snap = device.poll_all()
    assert transport.writes == [
        b"A?\n", b"U?\n",  # connect handshake + best-effort units
        b"VAC1?\n", b"VAC2?\n", b"VAC3?\n", b"U?\n", b"SPB?\n",
    ]
    assert _pressure_for(snap.pressures, Sensor.VAC1).value == pytest.approx(1.0)
    assert _pressure_for(snap.pressures, Sensor.VAC2).value == pytest.approx(2.0)
    assert _pressure_for(snap.pressures, Sensor.VAC3).value == pytest.approx(3.0)
    assert snap.unit == UnitCode.MBAR
    assert snap.bleed_setpoint_raw == "42"
    # Raw replies map retained (string values per parser layer).
    assert snap.replies["VAC1"] == "1.0"
    assert snap.replies["SPB"] == "42"
    transport.assert_exhausted()


# ---------------------------------------------------------------------------
# Safety (V26): read-only connect writes no mode/setpoint bytes
# ---------------------------------------------------------------------------
def test_read_only_connect_and_queries_write_no_mode_bytes():
    device, transport, _ = connected([(b"VAC1?\n", b"VAC1=1.0\r\n")])
    device.get_pressure(Sensor.VAC1)
    assert set(transport.writes) <= {b"A?\n", b"U?\n", b"VAC1?\n"}
    assert b"M=M\n" not in transport.writes
    assert b"M=A\n" not in transport.writes
    assert all(not w.startswith(b"M=") for w in transport.writes)
    assert all(not w.startswith(b"SP") for w in transport.writes)


def test_manual_mode_connect_without_allow_mutation_refused_before_io():
    transport = ReplayTransport([])
    device, _ = make_device(transport)
    with pytest.raises(MutationNotAllowedError):
        device.connect(manual_mode=True)
    assert transport.writes == []
    assert transport.open_calls == 0
    assert transport.is_open is False


def test_enter_manual_mode_gated_when_not_allowed():
    device, transport, _ = connected([])
    transport.clear_writes()
    with pytest.raises(MutationNotAllowedError):
        device.enter_manual_mode()
    assert transport.writes == []


def test_enter_manual_mode_allowed_sends_verified_bytes():
    device, transport, _ = connected(
        [(b"M=M\n", b"M=M\r\n")], allow_mutation=True
    )
    transport.clear_writes()
    device.enter_manual_mode()
    assert transport.writes == [b"M=M\n"]


def test_enter_automatic_mode_allowed_sends_verified_bytes():
    device, transport, _ = connected(
        [(b"M=A\n", b"M=A\r\n")], allow_mutation=True
    )
    transport.clear_writes()
    device.enter_automatic_mode()
    assert transport.writes == [b"M=A\n"]


# ---------------------------------------------------------------------------
# Unverified setters (V28): gated by default; opt-in encoding is the
# OLD DRIVER's strings only -- synthetic replies, no device evidence.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "setter",
    [
        "set_units",
        "set_bleed_setpoint",
        "set_upper_setpoint",
        "set_lower_setpoint",
        "set_data_rate",
        "set_bleed_valve_p",
        "set_bleed_valve_i",
        "set_bleed_valve_d",
    ],
)
def test_unverified_setters_gated_without_allow_mutation(setter):
    device, transport, _ = connected([])
    transport.clear_writes()
    with pytest.raises(MutationNotAllowedError):
        _call_setter(device, setter)
    assert transport.writes == []


def test_set_upper_setpoint_allowed_encoding_unverified():
    """UNVERIFIED: b"SP1U=2.5\\n" is the old DigiHash driver's encoding
    (STRATAVAC.py:421-466); the vendor Java ships zero SP1U hits
    (protocol_table rows 19-20, ABSENT). The scripted reply here is
    synthetic and exercises only client-side code -- it is NOT a
    captured device reply and must never be cited as protocol fact."""
    device, transport, _ = connected(
        [(b"SP1U=2.5\n", b"SP1U=2.5\r\n")], allow_mutation=True
    )
    transport.clear_writes()
    _call_setter(device, "set_upper_setpoint", numeric=2.5)
    assert transport.writes == [b"SP1U=2.5\n"]


def test_set_units_allowed_encoding_unverified():
    """UNVERIFIED: b"U=1\\n" is the old driver's set-units encoding;
    vendor Java only queries U? (rows 8/15). Synthetic reply only."""
    device, transport, _ = connected(
        [(b"U=1\n", b"U=1\r\n")], allow_mutation=True
    )
    transport.clear_writes()
    _call_setter(device, "set_units", unit=UnitCode.MBAR)
    assert transport.writes == [b"U=1\n"]


def test_disconnect_closes_transport():
    device, transport, _ = connected([])
    device.disconnect()
    assert transport.is_open is False
