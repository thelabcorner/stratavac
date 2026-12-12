"""StrataVac device driver (read-first, mutation-gated).

Connect sequence mirrors the vendor probe (``Microcontroller.probePort``
/ ``establishConnection``): open at 115200 8N1, optionally send the
evidenced manual-mode literal, then send ``A?\\n`` and accept any reply
line starting with ``"<probe-tag>="`` as a handshake. Cyclic polling
queries ``VAC1/VAC2/VAC3/U/SPB`` in vendor ``run()`` order.

Safety model: constructing/connecting never mutates device state on
its own. Sending ``M=M``/``M=A`` or any setter requires
``allow_mutation=True``; otherwise :class:`MutationNotAllowedError` is
raised *before* any byte is written. The legacy DigiHash driver sent
``M=M`` unconditionally inside ``connect()`` (STRATAVAC.py:238) -- this
reimplementation deliberately does not.

UNVERIFIED setters: the vendor Java contains no ``U=``, ``SPB=``,
``SP1U/SP1L/SP2U/SP2L``, ``T=``, or ``P=/I=/D=`` sends
(``protocol_table.tsv`` rows 19-20; 94-class constant-pool search).
Those encodings below are carried from the user's own DigiHash driver
and are marked UNVERIFIED at each method. No protocol bytes have been
fabricated as vendor fact.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable

from .errors import (
    DeviceTimeoutError,
    HandshakeError,
    MutationNotAllowedError,
    ProtocolError,
    TransportError,
    UnsupportedUnitError,
)
from .pressure import Pressure, UnitCode
from .protocol import (
    MODE_AUTOMATIC,
    MODE_MANUAL,
    POLL_TAGS,
    Control,
    Sensor,
    encode_command,
    encode_query,
    is_handshake_reply,
    parse_reply_text,
)
from .transport import SerialTransport, Transport, find_stratavac_port

logger = logging.getLogger(__name__)

__all__ = ["StrataVac", "PollSnapshot"]


@dataclass
class PollSnapshot:
    """One full ``POLL_TAGS`` query cycle.

    ``pressures`` holds the parsed VAC1/VAC2/VAC3 readings, ``unit``
    the ``U`` code from this cycle (if any), ``bleed_setpoint_raw``
    the raw ``SPB`` token string (the vendor queries ``SPB`` every
    cycle but never consumes it -- semantics unknown), and ``replies``
    the merged ``{tag: raw-token}`` map from this cycle.
    """

    pressures: dict[Sensor, Pressure]
    unit: UnitCode | None
    bleed_setpoint_raw: str | None
    replies: dict[str, str]


def _clock_callable(clock: object) -> Callable[[], float]:
    """Normalize an injected clock (callable or monotonic() object)."""
    if callable(clock):
        return clock  # type: ignore[return-value]
    monotonic = getattr(clock, "monotonic", None)
    if callable(monotonic):
        return monotonic
    now = getattr(clock, "now", None)
    if callable(now):
        return now
    raise TypeError("clock must be callable or expose monotonic()/now()")


def _transport_is_open(transport: object) -> bool:
    value = getattr(transport, "is_open", None)
    if value is None:
        return False
    if callable(value):
        try:
            value = value()
        except Exception:
            return False
    return bool(value)


def _sensor_tag(sensor: Sensor | str) -> str:
    if isinstance(sensor, Sensor):
        return sensor.value
    return str(sensor)


def _parse_unit_token(token: str) -> UnitCode:
    """Parse a ``U`` reply token strictly (vendor uses valueOf(trim()))."""
    try:
        value = int(token.strip())
    except (ValueError, AttributeError) as exc:
        raise ProtocolError(f"Invalid unit token from device: {token!r}") from exc
    try:
        return UnitCode(value)
    except ValueError as exc:
        raise UnsupportedUnitError(
            f"Device reported unsupported unit code {value} (expected 0..3)."
        ) from exc


_UNVERIFIED_DOC = (
    "UNVERIFIED: no StrataCapture vendor evidence (protocol_table.tsv "
    "rows 19-20, 94-class CP search); encoding carried from DigiHash "
    "STRATAVAC.py {lines}; LF terminator assumed by analogy. Requires "
    "allow_mutation=True; raises MutationNotAllowedError before any "
    "write otherwise."
)


class StrataVac:
    """Driver for a DigiVac-class StrataVac gauge over serial.

    Args:
        port: Serial device name (e.g. ``"COM7"``). When ``None`` and
            no ``transport`` is injected, the port is discovered with
            :func:`find_stratavac_port`.
        transport: Injected byte transport (tests); takes precedence
            over ``port``-based construction.
        enumerator: Port enumerator passed to
            :func:`find_stratavac_port` for auto-discovery.
        baud_rate: Serial baud rate (vendor: 115200).
        query_timeout: Per-transaction reply deadline in seconds.
        handshake_timeout: Handshake deadline in seconds.
        poll_interval: Sleep between empty polls.
        read_only: Recorded intent flag (default True). Mutation
            gating itself is controlled by ``allow_mutation``.
        allow_mutation: Opt-in required for mode sends and setters.
        clock: Monotonic clock callable (or object with
            ``monotonic()``); defaults to ``time.monotonic``.
        sleep: Sleep callable; defaults to ``time.sleep``. If a fake
            clock exposing ``sleep`` is injected without an explicit
            sleep, the clock's sleep is used so virtual time advances.
    """

    def __init__(
        self,
        port: str | None = None,
        *,
        transport: Transport | None = None,
        enumerator: Callable[[], object] | None = None,
        baud_rate: int = 115200,
        query_timeout: float = 1.5,
        handshake_timeout: float = 1.2,
        poll_interval: float = 0.02,
        read_only: bool = True,
        allow_mutation: bool = False,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._port = port
        self._transport: Transport | None = transport
        self._enumerator = enumerator
        self.baud_rate = baud_rate
        self.query_timeout = query_timeout
        self.handshake_timeout = handshake_timeout
        self.poll_interval = poll_interval
        self.read_only = read_only
        self.allow_mutation = allow_mutation
        self._clock = _clock_callable(clock)
        # If the caller injected a fake-clock object (with its own
        # sleep) but left sleep at the real default, advance virtual
        # time through the fake instead of hanging on real sleeps.
        if sleep is time.sleep:
            clock_sleep = getattr(clock, "sleep", None)
            if callable(clock_sleep) and clock is not time.monotonic:
                sleep = clock_sleep
        self._sleep = sleep

        self._lock = threading.RLock()
        self._connected = False
        self._units_cache: UnitCode | None = None
        self._last_reply: dict[str, str] = {}
        self._handshake_tags: tuple[str, ...] = ()

    # -- properties -----------------------------------------------------

    @property
    def port(self) -> str | None:
        """Configured/resolved port name, if known."""
        if self._port is not None:
            return self._port
        return getattr(self._transport, "port", None)

    @property
    def transport(self) -> Transport | None:
        """The active transport, if any."""
        return self._transport

    @property
    def is_connected(self) -> bool:
        """Whether connect() has opened a transport (and it is open)."""
        return self._connected and (
            self._transport is None or _transport_is_open(self._transport)
        )

    @property
    def last_reply(self) -> dict[str, str]:
        """Copy of the most recently merged reply tags seen."""
        return dict(self._last_reply)

    @property
    def handshake_tags(self) -> tuple[str, ...]:
        """Reply tags that satisfied the handshake (empty until then)."""
        return self._handshake_tags

    # -- connection lifecycle ------------------------------------------

    def connect(self, *, handshake: bool = True, manual_mode: bool = False) -> "StrataVac":
        """Open the transport and (optionally) identify the device.

        Order: mutation gate for ``manual_mode`` (checked before any
        IO) -> open -> optional evidenced ``M=M`` send -> ``A?``
        handshake -> best-effort ``U?`` unit fetch (failure logged at
        debug only). Idempotent-ish: calling connect() on an already
        open device returns ``self`` without further IO.
        """
        if manual_mode and not self.allow_mutation:
            raise MutationNotAllowedError(
                "connect(manual_mode=True) sends M=M\\n and requires "
                "allow_mutation=True; no IO was performed."
            )
        if self._connected:
            return self
        if self._transport is not None and _transport_is_open(self._transport):
            # Transport already open (e.g. opened by the embedding app).
            self._connected = True
            return self

        if self._transport is None:
            port = self._port
            if port is None:
                port = find_stratavac_port(self._enumerator)
                self._port = port
            self._transport = SerialTransport(port, baud_rate=self.baud_rate)

        # Mark connected before handshake so _transact's open-check
        # passes; rolled back on any failure below.
        self._transport.open()
        self._connected = True
        try:
            if manual_mode:
                self._set_mode(MODE_MANUAL, "M")
            if handshake:
                self._handshake()
                try:
                    self._fetch_units()
                except Exception as exc:  # best-effort cache warm-up only
                    logger.debug("Initial unit fetch failed (non-fatal): %s", exc)
        except Exception:
            self.disconnect()
            raise
        return self

    def disconnect(self) -> None:
        """Close the transport. Idempotent."""
        transport = self._transport
        was_connected = self._connected
        self._connected = False
        if transport is None:
            return
        if not was_connected and not _transport_is_open(transport):
            return
        try:
            transport.close()
        except Exception:
            logger.debug("Error closing transport", exc_info=True)

    def close(self) -> None:
        """Alias for :meth:`disconnect`."""
        self.disconnect()

    def __enter__(self) -> "StrataVac":
        return self.connect()

    def __exit__(self, *exc_info: object) -> None:
        self.disconnect()

    # -- low-level transaction ------------------------------------------

    def _require_open_transport(self) -> Transport:
        if self._transport is None:
            raise TransportError("Not connected: no transport. Call connect() first.")
        if not self._connected and not _transport_is_open(self._transport):
            raise TransportError("Transport is not open. Call connect() first.")
        if not _transport_is_open(self._transport) and not hasattr(
            self._transport, "is_open"
        ):
            # Minimal transports without an is_open attribute are
            # trusted once connect() opened them (handled above via
            # _connected); reaching here with _connected False and no
            # attribute means connect() was never called.
            if not self._connected:
                raise TransportError("Transport is not open. Call connect() first.")
        return self._transport

    def _handshake(self) -> None:
        transport = self._require_open_transport()
        deadline = self._clock() + self.handshake_timeout
        logger.debug("TX %r", encode_query("A"))
        transport.write(encode_query("A"))
        buffer = ""
        while True:
            data = transport.read(4096, deadline)
            if data:
                buffer += data.decode("utf-8", errors="replace")
                complete, _, tail = buffer.rpartition("\n")
                lines = complete.splitlines() if complete else []
                buffer = tail
                for line in lines:
                    if is_handshake_reply(line):
                        parsed = parse_reply_text(line)
                        self._handshake_tags = tuple(parsed.keys())
                        self._last_reply.update(parsed)
                        logger.debug("Handshake reply: %r", line)
                        return
            else:
                # Stream paused: an unterminated tail is the final line.
                tail = buffer.strip()
                if tail and is_handshake_reply(tail):
                    parsed = parse_reply_text(tail)
                    self._handshake_tags = tuple(parsed.keys())
                    self._last_reply.update(parsed)
                    logger.debug("Handshake reply: %r", tail)
                    return
                if self._clock() >= deadline:
                    break
                self._sleep(self.poll_interval)
                continue
            if self._clock() >= deadline:
                break
        raise HandshakeError(
            "No handshake reply (line starting with a probe tag + '=') "
            f"received within {self.handshake_timeout:.3g}s."
        )

    def _fetch_units(self) -> UnitCode:
        token = self.query("U")
        self._units_cache = _parse_unit_token(token)
        return self._units_cache

    def _transact(
        self,
        command: bytes,
        expect_tag: str | None,
        timeout: float | None = None,
    ) -> dict[str, str]:
        """Write ``command`` and collect reply tags until ``expect_tag``.

        Polls the transport until the deadline. Only LF-terminated
        lines are parsed as complete (so fragmented chunks cannot
        truncate a value); an unterminated tail is parsed once the
        stream pauses (empty read) or at the deadline. Returns the
        fresh tag map for this transaction. Raises
        :class:`DeviceTimeoutError` on deadline.
        """
        effective_timeout = self.query_timeout if timeout is None else timeout
        with self._lock:
            transport = self._require_open_transport()
            deadline = self._clock() + effective_timeout
            logger.debug("TX %r", command)
            transport.write(command)
            fresh: dict[str, str] = {}
            buffer = ""

            def _accept_tail() -> dict[str, str] | None:
                """Parse the unterminated tail as a final line, if usable."""
                tail = buffer.strip()
                if not tail:
                    return None
                parsed = parse_reply_text(tail)
                if not parsed:
                    return None
                merged = {**fresh, **parsed}
                if expect_tag is None or expect_tag in merged:
                    self._last_reply.update(parsed)
                    logger.debug("RX tail %r -> %r", tail, parsed)
                    return merged
                return None

            while True:
                data = transport.read(4096, deadline)
                if data:
                    text = data.decode("utf-8", errors="replace")
                    logger.debug("RX chunk %r", text)
                    buffer += text
                    if "\n" in buffer:
                        complete, _, tail = buffer.rpartition("\n")
                        for line in complete.splitlines():
                            parsed = parse_reply_text(line)
                            if parsed:
                                fresh.update(parsed)
                                self._last_reply.update(parsed)
                                logger.debug("RX line %r -> %r", line, parsed)
                        buffer = tail
                        if expect_tag is not None and expect_tag in fresh:
                            return dict(fresh)
                        if expect_tag is None and fresh:
                            return dict(fresh)
                else:
                    accepted = _accept_tail()
                    if accepted is not None:
                        return accepted
                    if self._clock() >= deadline:
                        break
                    self._sleep(self.poll_interval)
                    continue
                if self._clock() >= deadline:
                    accepted = _accept_tail()
                    if accepted is not None:
                        return accepted
                    break
            raise DeviceTimeoutError(
                f"Timed out after {effective_timeout:.3g}s waiting for "
                f"reply tag {expect_tag!r} to command {command!r}."
            )

    # -- queries ----------------------------------------------------------

    def query(self, tag: str) -> str:
        """Query ``tag?`` and return the raw value token for ``tag``."""
        result = self._transact(encode_query(tag), tag)
        return result[tag]

    def get_pressure(self, sensor: Sensor | str) -> Pressure:
        """Read one pressure sensor as a typed :class:`Pressure`.

        ``ERROR``/``RANGE``/``---`` tokens yield a Pressure with
        ``value=None`` (no exception); the unit comes from the cached
        ``UnitCode`` or a fresh ``U?`` query.
        """
        tag = _sensor_tag(sensor)
        # Query the sensor first: a dead device must surface as a
        # timeout on the sensor query itself, not on a unit pre-fetch.
        token = self.query(tag)
        unit_code = self._units_cache if self._units_cache is not None else self.get_units()
        return Pressure.from_token(token, unit_code.pressure_unit)

    def get_units(self, refresh: bool = False) -> UnitCode:
        """Return the current unit code, querying the device on cache miss.

        Strict parsing mirrors the vendor ``Integer.valueOf(U.trim())``:
        a non-integer token raises :class:`ProtocolError`; an integer
        outside 0..3 raises :class:`UnsupportedUnitError`.
        """
        if self._units_cache is not None and not refresh:
            return self._units_cache
        return self._fetch_units()

    def poll_all(self) -> PollSnapshot:
        """Run one vendor-order query cycle (VAC1, VAC2, VAC3, U, SPB).

        Each tag is queried in order; ``U`` updates the unit cache and
        ``SPB`` is kept raw. Pressure objects are built once the
        cycle's unit is known.
        """
        replies: dict[str, str] = {}
        raw_vac: dict[Sensor, str] = {}
        unit_code: UnitCode | None = self._units_cache
        bleed_raw: str | None = None

        for tag in POLL_TAGS:
            fresh = self._transact(encode_query(tag), tag)
            replies.update(fresh)
            if tag == "U":
                unit_code = _parse_unit_token(fresh["U"])
                self._units_cache = unit_code
            elif tag == "SPB":
                bleed_raw = fresh.get("SPB")
            elif tag in Sensor.__members__:
                raw_vac[Sensor(tag)] = fresh[tag]

        if unit_code is None:
            raise ProtocolError("Poll cycle completed without a unit code.")
        pressures = {
            sensor: Pressure.from_token(token, unit_code.pressure_unit)
            for sensor, token in raw_vac.items()
        }
        return PollSnapshot(
            pressures=pressures,
            unit=unit_code,
            bleed_setpoint_raw=bleed_raw,
            replies=replies,
        )

    def get_bleed_setpoint_raw(self) -> str:
        """Return the raw ``SPB?`` reply token.

        ``SPB`` is an evidenced vendor query tag (polled every cycle)
        whose value the vendor parses but never consumes; its meaning
        (e.g. bleed setpoint) is UNVERIFIED. Returned verbatim.
        """
        return self.query("SPB")

    def get_mode(self) -> str:
        """Return the raw ``M`` reply token via an ``M?`` query.

        UNVERIFIED query construction: the vendor evidences the ``M=``
        reply key (a probe/handshake tag) and the ``M=M``/``M=A``
        command literals, but never constructs an ``M?`` query. The
        ``M?`` form is carried from the DigiHash driver
        (``STRATAVAC.py:348-364``, field-observed there) and is not
        vendor-evidenced. Returns the token after ``M=`` (e.g.
        ``"M"`` or ``"A"``) verbatim.
        """
        return self.query("M")

    # -- mutations (gated) ------------------------------------------------

    def _require_mutation(self, action: str) -> None:
        if not self.allow_mutation:
            raise MutationNotAllowedError(
                f"{action} would change device state and requires "
                "allow_mutation=True; no bytes were written."
            )

    def _set_mode(self, command: bytes, expect_tag: str = "M") -> None:
        self._transact(command, expect_tag)

    def enter_manual_mode(self) -> None:
        """Send the evidenced ``M=M\\n`` manual-mode literal.

        Gated: requires ``allow_mutation=True`` (checked before any
        write). The ``M=M`` bytes are vendor-proved (c_p.txt:627);
        firmware effect is named only by the vendor's
        ``PRESSURE_TURN_OFF_STREAM`` label.
        """
        self._require_mutation("enter_manual_mode()")
        self._set_mode(MODE_MANUAL, "M")

    def enter_automatic_mode(self) -> None:
        """Send ``M=A\\n`` (bytes exist in vendor; reachability UNVERIFIED).

        UNVERIFIED-reachability: ``M=A\\n`` is present-but-unreachable
        in the StrataCapture build (its only caller always requests
        manual mode). Sending is nevertheless gated behind
        ``allow_mutation=True``; firmware acceptance is unknown.
        """
        self._require_mutation("enter_automatic_mode()")
        self._set_mode(MODE_AUTOMATIC, "M")

    def set_units(self, unit: UnitCode | int) -> None:
        """Set the device unit code and update the cache.

        UNVERIFIED: no StrataCapture vendor evidence (protocol_table.tsv
        rows 19-20, 94-class CP search); encoding carried from DigiHash
        STRATAVAC.py lines 421-426; LF terminator assumed by analogy.
        Requires allow_mutation=True; raises MutationNotAllowedError
        before any write otherwise.
        """
        self._require_mutation("set_units()")
        code = int(unit)
        result = self._transact(encode_command(f"U={code}"), "U")
        token = result.get("U")
        if token is not None:
            try:
                self._units_cache = _parse_unit_token(token)
                return
            except ProtocolError:
                logger.debug("Unparsable U echo %r; caching requested code", token)
        try:
            self._units_cache = UnitCode(code)
        except ValueError:
            logger.debug("Requested unit code %r not cacheable", code)

    def set_bleed_setpoint(self, value: float) -> None:
        """Write ``SPB=<value>`` (raw SPB semantics UNVERIFIED).

        UNVERIFIED: no StrataCapture vendor evidence (protocol_table.tsv
        rows 19-20, 94-class CP search); encoding carried from DigiHash
        STRATAVAC.py lines 460-462; LF terminator assumed by analogy.
        Requires allow_mutation=True; raises MutationNotAllowedError
        before any write otherwise.
        """
        self._require_mutation("set_bleed_setpoint()")
        self._transact(encode_command(f"SPB={value}"), "SPB")

    def set_upper_setpoint(self, control: Control | int, value: float) -> None:
        """Write ``SP<control>U=<value>``.

        UNVERIFIED: no StrataCapture vendor evidence (protocol_table.tsv
        rows 19-20, 94-class CP search); encoding carried from DigiHash
        STRATAVAC.py lines 472-478; LF terminator assumed by analogy.
        Requires allow_mutation=True; raises MutationNotAllowedError
        before any write otherwise.
        """
        self._require_mutation("set_upper_setpoint()")
        tag = f"SP{int(control)}U"
        self._transact(encode_command(f"{tag}={value}"), tag)

    def set_lower_setpoint(self, control: Control | int, value: float) -> None:
        """Write ``SP<control>L=<value>``.

        UNVERIFIED: no StrataCapture vendor evidence (protocol_table.tsv
        rows 19-20, 94-class CP search); encoding carried from DigiHash
        STRATAVAC.py lines 480-486; LF terminator assumed by analogy.
        Requires allow_mutation=True; raises MutationNotAllowedError
        before any write otherwise.
        """
        self._require_mutation("set_lower_setpoint()")
        tag = f"SP{int(control)}L"
        self._transact(encode_command(f"{tag}={value}"), tag)

    def set_data_rate(self, rate: float) -> None:
        """Write ``T=<rate>``.

        UNVERIFIED: no StrataCapture vendor evidence (protocol_table.tsv
        rows 19-20, 94-class CP search); encoding carried from DigiHash
        STRATAVAC.py lines 368-374; LF terminator assumed by analogy.
        Requires allow_mutation=True; raises MutationNotAllowedError
        before any write otherwise.
        """
        self._require_mutation("set_data_rate()")
        self._transact(encode_command(f"T={rate}"), "T")

    def set_bleed_valve_p(self, value: float) -> None:
        """Write ``P=<value>``.

        UNVERIFIED: no StrataCapture vendor evidence (protocol_table.tsv
        rows 19-20, 94-class CP search); encoding carried from DigiHash
        STRATAVAC.py lines 436-438; LF terminator assumed by analogy.
        Requires allow_mutation=True; raises MutationNotAllowedError
        before any write otherwise.
        """
        self._require_mutation("set_bleed_valve_p()")
        self._transact(encode_command(f"P={value}"), "P")

    def set_bleed_valve_i(self, value: float) -> None:
        """Write ``I=<value>``.

        UNVERIFIED: no StrataCapture vendor evidence (protocol_table.tsv
        rows 19-20, 94-class CP search); encoding carried from DigiHash
        STRATAVAC.py lines 444-446; LF terminator assumed by analogy.
        Requires allow_mutation=True; raises MutationNotAllowedError
        before any write otherwise.
        """
        self._require_mutation("set_bleed_valve_i()")
        self._transact(encode_command(f"I={value}"), "I")

    def set_bleed_valve_d(self, value: float) -> None:
        """Write ``D=<value>``.

        UNVERIFIED: no StrataCapture vendor evidence (protocol_table.tsv
        rows 19-20, 94-class CP search); encoding carried from DigiHash
        STRATAVAC.py lines 452-454; LF terminator assumed by analogy.
        Requires allow_mutation=True; raises MutationNotAllowedError
        before any write otherwise.
        """
        self._require_mutation("set_bleed_valve_d()")
        self._transact(encode_command(f"D={value}"), "D")
