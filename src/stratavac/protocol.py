"""Pure wire-protocol constants, encoding, and reply parsing.

This module performs no I/O and imports no serial library, so it can be
tested without hardware or pyserial installed.

Evidence (StrataCapture reverse engineering; all citations refer to
``analysis/stratacapture/java/`` artifacts):

* Serial parameters 115200 8N1 -- ``javap/...Microcontroller.c_p.txt:638-642``
  ``setComPortParameters(115200, 8, 1, 0)`` (jSerialComm ``NO_PARITY=0``,
  ``ONE_STOP_BIT=1``).
* Port filter ``"USB Serial Port"`` -- ``Microcontroller.c_p.txt:169-170``.
* Queries are ``tag + "?\\n"`` with an LF terminator only --
  ``Microcontroller.run()`` (``c_p.txt:504-559``) and ``A?\\n`` at
  ``c_p.txt:598``; no ``\\r`` is ever appended to a vendor send.
* Mode literals ``M=M\\n`` / ``M=A\\n`` -- ``setMode`` (``c_p.txt:623/627``);
  only ``M=M`` is reachable in the vendor build (see :data:`MODE_AUTOMATIC`).
* Inbound framing delimiter is ``\\r\\n`` (``c_p.txt:362-363``); replies are
  decoded UTF-8 with ``?`` and ``\\r`` stripped before parsing
  (``serialEvent`` ``c_p.txt:218-226``), then split on single spaces and
  on the first ``=`` (``c_p.txt:279-334``).

Items without vendor evidence are marked UNVERIFIED in the device layer;
this module deliberately contains no fabricated setter bytes.
"""

from __future__ import annotations

from enum import Enum, IntEnum

__all__ = [
    "BAUD_RATE",
    "SERIAL_DATA_BITS",
    "SERIAL_STOP_BITS",
    "SERIAL_PARITY",
    "PORT_DESCRIPTION_FILTER",
    "PROBE_TAGS",
    "POLL_TAGS",
    "Sensor",
    "Control",
    "encode_query",
    "encode_command",
    "MODE_MANUAL",
    "MODE_AUTOMATIC",
    "parse_reply_text",
    "is_handshake_reply",
]

#: Baud rate from ``setComPortParameters(115200, 8, 1, 0)`` (c_p.txt:638).
BAUD_RATE = 115200
#: Data bits passed to ``setComPortParameters`` (c_p.txt:639).
SERIAL_DATA_BITS = 8
#: Stop bits: jSerialComm ``ONE_STOP_BIT`` == 1 (c_p.txt:640).
SERIAL_STOP_BITS = 1
#: Parity: jSerialComm ``NO_PARITY`` == 0 (c_p.txt:641).
SERIAL_PARITY = 0

#: Descriptive-name substring the vendor keeps when enumerating ports
#: (Microcontroller.c_p.txt:169). This is a heuristic, not a VID/PID match.
PORT_DESCRIPTION_FILTER = "USB Serial Port"

#: ``VAC_VALUE_PROBE_TAGS[0..10]`` in vendor order (StaticVariables
#: ``<clinit>``): the tags accepted as a handshake reply prefix.
PROBE_TAGS = ("VAC1", "VAC2", "VAC3", "U", "SPB", "A", "M", "A1", "A2", "A3", "A4")

#: Tags queried each vendor ``run()`` cycle, in order (tags[0..4]).
POLL_TAGS = ("VAC1", "VAC2", "VAC3", "U", "SPB")


class Sensor(str, Enum):
    """The three pressure sensors the vendor queries every cycle.

    ``VAC4`` is deliberately excluded: in the vendor build it is
    consumer-only (a ``Tag`` enum entry read by one chart listener,
    never queried and never displayed/filed). The generic reply parser
    still captures ``VAC4=`` keys if a device ever emits them.
    """

    VAC1 = "VAC1"
    VAC2 = "VAC2"
    VAC3 = "VAC3"


class Control(IntEnum):
    """Throttle/bleed control selector used by (unverified) setpoints."""

    ONE = 1
    TWO = 2


def encode_query(tag: str) -> bytes:
    """Encode a query: ``tag + "?\\n"`` in ASCII (LF terminator only)."""
    return f"{tag}?\n".encode("ascii")


def encode_command(text: str) -> bytes:
    """Encode a raw command string with an LF terminator in ASCII."""
    return f"{text}\n".encode("ascii")


#: Manual/stream-off mode literal ``M=M\\n`` (setMode false branch,
#: c_p.txt:627; the only mode send reachable in the vendor build).
MODE_MANUAL = b"M=M\n"

#: Automatic mode literal ``M=A\\n`` (setMode true branch, c_p.txt:623).
#: Present-but-unreachable in the vendor build: its sole caller always
#: passes ``false``. Firmware acceptance is UNVERIFIED; the device layer
#: gates sending this behind explicit mutation opt-in.
MODE_AUTOMATIC = b"M=A\n"


def parse_reply_text(text: str) -> dict[str, str]:
    """Parse one reply line into a ``{tag: value}`` dict.

    Mirrors the vendor ``serialEvent`` parser: every ``?`` and ``\\r``
    character is removed first (newline characters are removed as
    well, so a raw CRLF-terminated line parses cleanly; the vendor
    message delimiter never delivers a newline to its parser), the
    remainder is split on single
    spaces, and each non-empty token containing ``=`` is split on the
    *first* ``=`` (a deliberate, documented divergence from the vendor's
    regex ``split("=")``, which would truncate values containing ``=``).
    Tokens without ``=`` are ignored. Values are kept verbatim as
    strings -- including ``ERROR``/``RANGE`` markers, which the caller
    (see ``Pressure.from_token``) interprets; unlike the vendor, this
    parser does not collapse them to ``"---"``.
    """
    cleaned = text.replace("?", "").replace("\r", "").replace("\n", "")
    result: dict[str, str] = {}
    for token in cleaned.split(" "):
        if not token or "=" not in token:
            continue
        key, value = token.split("=", 1)
        result[key] = value
    return result


def is_handshake_reply(text: str, tags: tuple[str, ...] = PROBE_TAGS) -> bool:
    """True iff ``text`` starts with ``"<probe-tag>="``.

    ``?`` and ``\\r`` are removed first (vendor ``serialEvent``). The
    cleaned text must start *at position 0* with a probe tag followed
    by ``=``; a leading space disqualifies the line, matching the
    vendor's un-trimmed ``startsWith`` check (c_p.txt:227-278).

    Note: the SHARED API spec draft mentioned ``lstrip`` here; that was
    not implemented because the vendor performs no trimming and the
    sibling protocol tests pin the no-trim behaviour.
    """
    cleaned = text.replace("?", "").replace("\r", "").replace("\n", "")
    return any(cleaned.startswith(f"{tag}=") for tag in tags)
