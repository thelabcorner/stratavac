"""Hardware-free test doubles for the stratavac driver.

Replay semantics (deliberately simple, and the contract every test
scripts against):

* ``ReplayTransport(script, chunk_size=None)`` takes an ordered script of
  ``(expected_write, response)`` pairs. ``expected_write`` is ``bytes``
  or ``None`` (any write accepted); ``response`` is ``bytes`` or ``None``
  (nothing queued).
* ``write(data)`` pops the next script entry (*in order*), asserts
  ``data == expected_write`` when that is not ``None``, appends ``data``
  to ``.writes``, queues ``response`` bytes for reading, and returns
  ``len(data)``. Writing past the end of the script raises
  ``AssertionError`` -- a missing script entry is a test bug, not a
  silent pass. (Use ``expected_write=None`` as an explicit wildcard.)
* ``read(max_bytes, deadline=...)`` serves queued bytes in
  ``chunk_size``-byte slices (or up to ``max_bytes`` when ``chunk_size``
  is ``None``), keeping any remainder for the next call. It returns
  ``b""`` when nothing is queued, mimicking a poll that timed out with
  no data. The driver owns the deadline; the fake never blocks and
  never advances the clock (the fake clock advances only via
  ``FakeClock.sleep``, called by the driver's own poll loop).
* ``assert_exhausted()`` fails unless every script entry was consumed
  *and* every queued response byte was read -- catching both missing
  and superfluous writes/reads.
* ``open()``/``close()`` toggle ``is_open`` and count calls in
  ``open_calls``/``close_calls`` so safety tests can prove "no IO
  happened" (zero opens *and* zero writes), not merely "no writes".

``FakeClock`` is callable (``clock()``), exposes ``monotonic()`` and
``sleep(seconds)``; ``sleep`` advances virtual time and records every
duration in ``.sleeps``. Both shapes are supported because drivers
differ in whether they treat an injected clock as a callable or as an
object with ``monotonic``.

``DeadTransport`` accepts writes (recording them) but ``read`` always
returns ``b""`` -- for timeout paths without scripting every poll.

``GarbageTransport(payload)`` serves a fixed byte payload regardless of
writes -- for echo/garbage/handshake-failure cases where request
matching is not the point.

Nothing here opens a real serial port or imports ``serial``.
"""

from __future__ import annotations

from collections import deque
from typing import Callable, Iterable, List, Optional, Tuple

try:  # Prefer the real PortInfo so enumerator tests exercise the shipped type.
    from stratavac.transport import PortInfo
except Exception:  # pragma: no cover - src not present yet / layout differs
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class PortInfo:  # type: ignore[no-redef]
        device: str
        description: str


class FakeClock:
    """Deterministic monotonic clock advanced only by ``sleep()``."""

    def __init__(self, start: float = 0.0) -> None:
        self._now = float(start)
        self.sleeps: List[float] = []

    def __call__(self) -> float:
        return self._now

    def monotonic(self) -> float:
        return self._now

    # Some drivers accept a .now()/.time() shaped clock; alias both.
    def now(self) -> float:
        return self._now

    def time(self) -> float:
        return self._now

    def sleep(self, seconds: float) -> None:
        seconds = float(seconds)
        if seconds < 0:
            raise ValueError("FakeClock.sleep: negative duration")
        self.sleeps.append(seconds)
        self._now += seconds

    def advance(self, seconds: float) -> None:
        self._now += float(seconds)

    @property
    def total_slept(self) -> float:
        return sum(self.sleeps)


_ScriptEntry = Tuple[Optional[bytes], Optional[bytes]]


class ReplayTransport:
    """Scripted request/response transport; see module docstring."""

    def __init__(
        self,
        script: Iterable[_ScriptEntry] = (),
        *,
        chunk_size: Optional[int] = None,
    ) -> None:
        self._script: deque[_ScriptEntry] = deque(script)
        self._queue = bytearray()
        self.chunk_size = chunk_size
        self.writes: List[bytes] = []
        self.open_calls = 0
        self.close_calls = 0
        self._is_open = False

    # -- Transport protocol -------------------------------------------------
    def open(self) -> None:
        self.open_calls += 1
        self._is_open = True

    def close(self) -> None:
        self.close_calls += 1
        self._is_open = False

    @property
    def is_open(self) -> bool:
        return self._is_open

    def write(self, data: bytes) -> int:
        data = bytes(data)
        if not self._script:
            raise AssertionError(
                f"ReplayTransport: unexpected write {data!r} "
                f"(script exhausted after {len(self.writes)} writes)"
            )
        expected, response = self._script.popleft()
        if expected is not None and data != expected:
            raise AssertionError(
                f"ReplayTransport: write #{len(self.writes) + 1} mismatch: "
                f"expected {expected!r}, got {data!r}"
            )
        self.writes.append(data)
        if response:
            self._queue.extend(response)
        return len(data)

    def read(self, max_bytes: int = 4096, deadline=None, **_kw) -> bytes:
        # Accept deadline/timeout/timeout_s spellings; the fake never blocks.
        if not self._queue:
            return b""
        limit = int(max_bytes) if max_bytes else len(self._queue)
        if self.chunk_size is not None:
            limit = min(limit, self.chunk_size)
        n = min(limit, len(self._queue))
        out = bytes(self._queue[:n])
        del self._queue[:n]
        return out

    # -- Test assertions -----------------------------------------------------
    def assert_exhausted(self) -> None:
        problems = []
        if self._script:
            problems.append(
                f"{len(self._script)} scripted pair(s) never consumed: "
                f"{[e[0] for e in self._script]!r}"
            )
        if self._queue:
            problems.append(
                f"{len(self._queue)} queued response byte(s) never read: "
                f"{bytes(self._queue)!r}"
            )
        if problems:
            raise AssertionError("ReplayTransport not exhausted: " + "; ".join(problems))

    # Convenience for tests that clear the write log mid-scenario
    # (e.g. after connect(), before exercising a gated setter).
    def clear_writes(self) -> None:
        self.writes.clear()


class DeadTransport:
    """Writes are recorded and discarded; reads always time out (b"")."""

    def __init__(self) -> None:
        self.writes: List[bytes] = []
        self.open_calls = 0
        self.close_calls = 0
        self._is_open = False

    def open(self) -> None:
        self.open_calls += 1
        self._is_open = True

    def close(self) -> None:
        self.close_calls += 1
        self._is_open = False

    @property
    def is_open(self) -> bool:
        return self._is_open

    def write(self, data: bytes) -> int:
        data = bytes(data)
        self.writes.append(data)
        return len(data)

    def read(self, max_bytes: int = 4096, deadline=None, **_kw) -> bytes:
        return b""

    def clear_writes(self) -> None:
        self.writes.clear()


class GarbageTransport:
    """Serves a fixed payload regardless of writes (echo/noise cases)."""

    def __init__(self, payload: bytes = b"") -> None:
        self._queue = bytearray(payload)
        self.writes: List[bytes] = []
        self.open_calls = 0
        self.close_calls = 0
        self._is_open = False

    def open(self) -> None:
        self.open_calls += 1
        self._is_open = True

    def close(self) -> None:
        self.close_calls += 1
        self._is_open = False

    @property
    def is_open(self) -> bool:
        return self._is_open

    def write(self, data: bytes) -> int:
        data = bytes(data)
        self.writes.append(data)
        return len(data)

    def read(self, max_bytes: int = 4096, deadline=None, **_kw) -> bytes:
        if not self._queue:
            return b""
        n = min(int(max_bytes) if max_bytes else len(self._queue), len(self._queue))
        out = bytes(self._queue[:n])
        del self._queue[:n]
        return out


def make_enumerator(
    entries: Iterable[Tuple[str, str]],
) -> Callable[[], List[PortInfo]]:
    """Return an enumerator callable yielding PortInfo(device, description).

    ``entries`` is an iterable of ``(device, description)`` tuples (or
    ready-made ``PortInfo`` objects), in enumeration order.
    """
    ports: List[PortInfo] = [
        e if isinstance(e, PortInfo) else PortInfo(device=e[0], description=e[1])
        for e in entries
    ]

    def enumerator() -> List[PortInfo]:
        return list(ports)

    return enumerator


# Named enumerator scenarios (also usable directly as fixtures).
def usb_serial_enumerator() -> Callable[[], List[PortInfo]]:
    """One vendor-matching FTDI-style port."""
    return make_enumerator([("COM7", "USB Serial Port (COM7)")])


def mixed_enumerator() -> Callable[[], List[PortInfo]]:
    """Decoys first, one 'USB Serial Port' match in the middle."""
    return make_enumerator(
        [
            ("COM3", "Bluetooth Serial Port"),
            ("COM7", "USB Serial Port (COM7)"),
            ("COM9", "FT231X USB UART"),
        ]
    )


def ftdi_only_enumerator() -> Callable[[], List[PortInfo]]:
    """FTDI-ish descriptions only -- must NOT match the vendor filter."""
    return make_enumerator([("COM9", "FT231X USB UART"), ("COM4", "FTDI USB Serial")])


def empty_enumerator() -> Callable[[], List[PortInfo]]:
    return make_enumerator([])
