# StrataVac serial protocol

This document describes the USB-serial wire protocol spoken between the
vendor "StrataCapture" application and DigiVac StrataVac vacuum gauges, as
evidenced by static analysis of the vendor software, and how the
`stratavac` Python library implements it. It is a summary written for
interoperability: raw analysis dumps are **not** reproduced here; every
claim cites the named analysis artefact it was traced to (see
[Sources & method](#sources--method)).

Status labels used in every table row:

- **CONFIRMED** — literal or instruction proved in vendor `javap` bytecode.
  This proves what the vendor software sends/parses, not live firmware
  behaviour (no capture exists; see Limitations).
- **INFERRED** — follows from the shape of vendor parser/consumer code;
  no direct byte-level evidence.
- **UNVERIFIED** — no evidence in the analysed vendor build. Items in
  this class must never be presented as protocol facts; in this library
  they are gated behind explicit opt-in (see [UNVERIFIED items](#unverified-items-old-driver-only)).

## Overview

The vendor application enumerates serial ports, probes each candidate, switches the gauge to manual/stream-off mode, then cyclically polls three pressure channels plus the unit setting and a bleed-setpoint tag over a LF-terminated ASCII protocol, one `TAG=value` reply per line. This library mirrors the confirmed bytes but is **read-only by default**: `connect()` performs the `A?` handshake (plus a best-effort `U?` units query) and never sends `M=M`. Mutating commands require explicit opt-in.

## Transport

| Property | Value | Status | Evidence |
|---|---|---|---|
| Baud rate / framing | 115200 baud, 8 data bits, 1 stop bit, no parity (8N1) | CONFIRMED | `Microcontroller.c_p.txt:638-642`: `setComPortParameters(115200, 8, 1, 0)` in `probePort` (E1) |
| Port candidate filter | Descriptive port name contains `USB Serial Port` | CONFIRMED | `Microcontroller.c_p.txt:169` in `getPortList` (E2) |
| Serial timeouts / flow control / DTR / RTS | Never set by vendor code | CONFIRMED (absence) | Zero hits for `setComPortTimeouts`/`setFlowControl`/`setDTR`/`setRTS` across all 94 vendor classes (E21) |

Notes:

- In vendor code the only serial-parameter call is the single `setComPortParameters(115200,8,1,0)` above. Effective library timeouts are therefore jSerialComm defaults — INFERRED, not re-derived. Application-level waits are bytecode literals (see Polling cycle).
- `StaticVariables.PRESSURE_BAUD_RATE=115200` corroborates the rate but
  is never read by `Microcontroller`; cite the `probePort` call (E1).
- Calling the `USB Serial Port` match "the FTDI port" is an OS-level inference (that is the Windows FTDI VCP descriptive name) — INFERRED (E2/T12). This library prefers an explicit `port=` argument and treats discovery matching as a heuristic, never as positive identification: the `A?` handshake is the identity check.
- Timeout values in this library (`handshake_timeout`, `query_timeout`)
  are host-side parameters; the vendor protocol defines none beyond the
  literals cited below.

## Wire format

- **Outbound:** every command is ASCII terminated by LF (`\n`) only; no
  `\r` is ever appended to a vendor send. CONFIRMED — all send literals
  end `\n` and contain no `0x0D` byte (`?\n`, `A?\n`, `M=A\n`, `M=M\n`;
  `Microcontroller.c_p.txt`, string constants; E8). Vendor sends go
  through `sendStringtoDevice` (`c_p:602-614`).
- **Inbound:** replies are delimited by CRLF (`\r\n`). CONFIRMED —
  `getMessageDelimiter` `Microcontroller.c_p.txt:362-363` returns
  `"\r\n"`, `delimiterIndicatesEndOfMessage` is true (`c_p:366-369`; E9).

## Commands (outbound)

Queries are built as `tag + "?\n"` in the vendor `run()` loop
(`Microcontroller.c_p.txt:500-559`, tags from `StaticVariables` `c_p:137-182`; E6/E7).

| Wire bytes | Meaning | Status | Evidence |
|---|---|---|---|
| `A?\n` | Handshake / device probe | CONFIRMED | `Microcontroller.c_p.txt:598` in `directProbePort` (`c_p:593-600`), also sent by `probePort` (`c_p:654-656`; E5) |
| `VAC1?\n` | Query pressure channel 1 | CONFIRMED | `run()` tag build, `c_p:500-559`; tag `VAC1` in `StaticVariables.c_p.txt:137-182` (E6/E7) |
| `VAC2?\n` | Query pressure channel 2 | CONFIRMED | Same as `VAC1?\n` (E6/E7) |
| `VAC3?\n` | Query pressure channel 3 | CONFIRMED | Same as `VAC1?\n` (E6/E7) |
| `U?\n` | Query unit setting | CONFIRMED | Same as `VAC1?\n`; tag `U` (E6/E7) |
| `SPB?\n` | Query bleed-setpoint tag | CONFIRMED query; semantics UNVERIFIED | Same build (`tags[4]="SPB"`); parsed generically, never consumed by any vendor UI code (E15/T8) |
| `M=M\n` | Manual mode / turn stream off (vendor label) | CONFIRMED bytes; device effect INFERRED | `Microcontroller.c_p.txt:627` in `setMode(false)` (`c_p:616-629`), sole call site `probePort` `c_p:651-653`; label `PRESSURE_TURN_OFF_STREAM="M=M"` in `StaticVariables` (E3/T4) |
| `M=A\n` | Automatic mode (vendor label) | UNVERIFIED (usable) | Literal exists at `Microcontroller.c_p.txt:623` in `setMode(true)`, but the only call site passes `false`; unreachable in this build, firmware acceptance unknown (E4/T4) |

In this library `M=M\n` is sent only by the explicitly gated
`enter_manual_mode()` (requires `allow_mutation=True`); `connect()` never
sends it. `M=A\n` is not presented as a usable confirmed command.

## Replies (inbound)

Each reply line is one or more `TAG=value` tokens (see Parser rules).

| Reply | Meaning | Status | Evidence |
|---|---|---|---|
| `VAC1=<v>` / `VAC2=<v>` / `VAC3=<v>` | Pressure reading for the channel, as a string that may be numeric/scientific | CONFIRMED | Generic parser (`c_p:325-333`) plus consumers reading `Tag.VAC1/2/3` (`ReadoutDisplay.c_p.txt:274-302`; E12/E13) |
| `U=<int>` | Index into the unit label array `[Torr, mBar, KPa, mTorr]` | CONFIRMED label mapping; device-side semantics INFERRED | `ReadoutDisplay.c_p.txt:232-252` and `:303-318`; `StaticVariables.UNITS` `c_p:184-202` (E14/T7) |
| `SPB=<v>` | Bleed-setpoint tag value | CONFIRMED parse; purpose UNVERIFIED | Queried every cycle, generically parsed, no consumer reads the key (E15/T8) |
| `A=<v>`, `A1=<v>`, `A2=<v>`, `A3=<v>`, `A4=<v>`, `M=<v>` | Handshake / channel-count tags kept in the generic reply map | CONFIRMED parse; value semantics INFERRED | Handshake prefix rule (below); `DeviceReply.getNumberOfReadings` `DeviceReply.c_p.txt:30-78` (E11/E17/T3) |

### `ERROR` / `RANGE` values

- **Vendor behaviour (CONFIRMED):** if a token's value *contains*
  `ERROR` or `RANGE`, the vendor parser replaces the whole value with
  `---` before storing it (`Microcontroller.c_p.txt:312-324`; constants
  `DVCUP_ERROR`/`DVCUP_RANGE`/`NULL_VALUE` in `StaticVariables`; E12).
  `ERROR` and `RANGE` are indistinguishable after this collapse.
- **This library (deliberate divergence):** the raw device string is
  preserved and surfaced as a distinct range/error state on the returned
  `Pressure`, never collapsed to `---` and never silently converted to
  `None`. A non-numeric, non-`RANGE`/`ERROR` value is a protocol error,
  not a reading.

## Parser rules (vendor)

`Microcontroller.serialEvent` (`c_p:208-334`; E10/E12):

1. Decode received bytes as UTF-8 (`c_p:208-226`).
2. Strip every `?` character, then every `\r` character
   (`replace("?","")` `c_p:218-220`; `replace("\r","")` `c_p:223-225`).
3. Split the line on a single space (`0x20`; String #70 → Utf8 #322 in
   `Microcontroller` constant pool, `c_p:283-285`).
4. For each token containing `=`, split into key/value (`c_p:302-307`)
   and store `key -> value` in the reply map (`c_p:325-333`).

This library follows these rules with two documented tightenings: tokens
are split on the **first** `=` (the vendor regex `split("=")` silently
truncates values containing `=`), and malformed tokens/empty values raise
a typed protocol error instead of the vendor's unguarded indexing
(E12/T11). Replies are read as CRLF-delimited lines; decoding uses UTF-8
with replacement so one stray byte cannot erase an otherwise valid reply.

## Handshake & sensor count

- **Handshake rule (CONFIRMED):** while not yet handshaken, a reply line
  is accepted iff it *starts with* any probe tag followed by `=` —
  `VAC_VALUE_PROBE_TAGS[i] + "="` for `VAC1,VAC2,VAC3,U,SPB,A,M,A1,A2,A3,A4`
  (`Microcontroller.c_p.txt:227-278`; E7/E11). A match sets
  `handshake=true`; otherwise the thread is killed.
- **Sensor count (CONFIRMED mapping, INFERRED semantics):**
  `DeviceReply.getNumberOfReadings` (`DeviceReply.c_p.txt:30-78`; E17)
  returns 4 if key `A3` is present, 3 for `A2`, 2 for `A1`, 1 for `M` or
  `A`, otherwise the number of keys in the reply map. Tag index 10
  (`A4`) is never tested by the method — a reply carrying only `A4=`
  falls through to the map size. What the `A` values *mean* (analog
  channel? auto-range? count?) has no evidence beyond the tag names (T3).
- This library's `connect()` (read-only default) sends `A?\n` and
  accepts a probe-tag reply as positive identification, then issues a
  best-effort `U?\n` to learn the unit label. It does not send `M=M`;
  the vendor probe sequence (`M=M\n` then `A?\n`, `c_p:651-656`) is
  documented here for traceability, not mirrored by default.

## Polling cycle

Vendor `run()` loop (`Microcontroller.c_p.txt:466-570`; E19): sleep `period * 1000` ms, then send the five queries of `tags[0..4]` in order (`VAC1?`, `VAC2?`, `VAC3?`, `U?`, `SPB?`), then aggregate one reply. `sendCommand` (`c_p:674-705`) waits for data by polling every 20 ms with a 500 ms cap per command. The effective default period is **not** a protocol constant: the `Microcontroller` constructor falls back to `"0"` (`c_p:98-103`) while the GUI layer falls back to `"5"` seconds (T5), so no vendor default period is claimed here.

This library's `poll_all()` runs one vendor-order cycle — `VAC1?`,
`VAC2?`, `VAC3?`, `U?`, `SPB?` sent in that order, one transaction per
tag — and returns a snapshot holding the three `Pressure` objects, the
cycle's unit code, and the raw `SPB` token. (The vendor bursts all five
queries then aggregates; per-tag transactions are a documented
host-side deviation, and the vendor cycle above remains the reference
behaviour.)

## Units

- The label order `[Torr, mBar, KPa, mTorr]` for indices `0..3` is
  CONFIRMED in three hardcoded vendor arrays (`ReadoutDisplay` and
  `LiveDataListener` consumers; `StaticVariables.UNITS`; E14).
- Vendor Java performs **no numeric conversion**: it labels the returned
  number with the array entry. That the device returns values already
  expressed in the selected unit is INFERRED from this absence (E14).
  Any unit conversion offered by client code is host-side arithmetic,
  not protocol behaviour.
- Index 3 (`mTorr`): the *label* is CONFIRMED; whether firmware ever
  returns `U=3` is UNVERIFIED (T7). This library's `UnitCode` mirrors
  all four labels (`TORR=0, MBAR=1, KPA=2, MTORR=3`) and bounds-checks
  the index instead of reproducing the vendor's unguarded array access,
  which crashes on indices > 3 or a missing/`---` unit value (T7).

## VAC4

`VAC4` exists only as a consumer-side tag: declared in
`StaticVariables$Tag` and read by one chart listener
(`ProcessTrackerCompact$LiveDataListener`); it is **not** in
`VAC_VALUE_PROBE_TAGS`, is never queried, displayed, or filed (E16).
Whether firmware ever emits `VAC4=` unsolicited is UNVERIFIED (T2).
This library does not query `VAC4` and exposes no `VAC4` sensor.

## UNVERIFIED items (old-driver only)

The following strings appear in the author's earlier DigiHash driver
(`STRATAVAC.py`) but have **zero hits** in `constant_pool_utf8_all_vendor.tsv`
(7,812 constant-pool rows across all 94 analysed vendor classes) and no
send site in the vendor instruction scan — every vendor send is confined
to `Microcontroller` with the confirmed literals above (E22/T6). They
are hypotheses from the Python side: neither confirmed nor refuted as
firmware capabilities, and value formatting/semantics have never been
exercised. In this library they are gated (`allow_mutation`) and marked
UNVERIFIED wherever exposed; absence here is evidence about the vendor
*software*, not proof the firmware rejects them.

| Item | Origin | Status |
|---|---|---|
| `SP1U?` / `SP1L?` queries and `SP1U=` / `SP1L=` setters | Old driver throttle-setpoint API | UNVERIFIED |
| `SP2U?` / `SP2L?` queries and `SP2U=` / `SP2L=` setters | Old driver throttle-setpoint API | UNVERIFIED |
| `T?` / `T=` data-rate get/set | Old driver | UNVERIFIED (`T` absent from vendor constant pool) |
| `P?`/`I?`/`D?` queries and `P=`/`I=`/`D=` bleed (PID) setters | Old driver | UNVERIFIED |
| `SPB=` setpoint setter (the `SPB?` query above is CONFIRMED) | Old driver | UNVERIFIED |
| `U=<v>` unit setter (the `U?` query above is CONFIRMED) | Old driver | UNVERIFIED |
| `M?` mode query | Old driver `get_mode(refresh=True)` | UNVERIFIED (vendor never sends `M?`; `M=` is only a handshake-tag key) |
| `V?` version query, `SPAB?` query | Old driver demo/API | UNVERIFIED — likewise absent from all 94 vendor classes |

## Native executables

Neither vendor executable contains gauge protocol code; both are Java
launchers. `Stratavac.exe` 0.9.12 is a 32-bit launch4j launcher
(`native-pe\Stratavac-exe\program.txt`: PE32, 167 functions;
`strings.tsv`: `Launch4j`, `bin\javaw.exe`; `imports.tsv`: `CreateProcessA`,
no serial APIs), and `StrataCapture.exe` 0.9.25 is a 64-bit
installer/launcher stub (`native-pe\StrataCapture-exe\program.txt`: PE64,
1,227 functions; `imports.tsv`: `MsiGetComponentPathW`,
`GetPrivateProfileStringW` reading `StrataCapture.ini`, whose
`Main Class` is `com.accustrata.stratavac.main.StratavacReadoutSoftware`);
both simply resolve a JRE/classpath and start the same Java application
(E23). They are cited here once and excluded from this repository.

## Discrepancies vs the old DigiHash driver

Where the author's earlier `STRATAVAC.py` disagrees with the vendor
bytecode evidence, the vendor evidence wins in this library:

| Area | Old driver (`STRATAVAC.py`) | Vendor evidence | This library |
|---|---|---|---|
| Port discovery | Substring `FT231X` in port description (L212) | Contains `USB Serial Port` (`c_p:169`; E2) | Explicit port preferred; discovery matches the vendor string first (documented FTDI/FT231X fallback), handshake confirms identity |
| Outbound terminator | `f"{cmd}\r\n"` CRLF on every send (L260) | LF only, no `\r` (E8) | LF (`\n`) |
| Inbound framing | `readline()` + strip, prefix match on whole line (L244-297) | CRLF delimiter; multi-token space-split parser (E9/E12) | CRLF-delimited lines, vendor token parser |
| `connect()` / mode | Sends `U?`, then `set_mode_manual()` (`M=M`) unconditionally, failure ignored (L226-242) | Probe sends `M=M\n`+`A?\n` but startup is gated on the handshake prefix rule (E3/E11) | `A?` handshake only by default; `M=M` gated opt-in, never on connect |
| Channels | `Slot.VAC1/VAC2` only (L33-35) | `VAC1,VAC2,VAC3` polled every cycle (E7) | `Sensor.VAC1/VAC2/VAC3` |
| `ERROR` handling | Only `RANGE` handled; `ERROR` falls through to a swallowed `ValueError` → `None` (L376-406) | Value containing `ERROR` or `RANGE` → `---` (E12) | Raw string preserved; distinct range/error state, typed errors instead of `None` |
| `set_units` cache bug | `_current_units` assigned the raw reply string `"1"`, corrupting later `get_pressure` calls into permanent `None` (L421-426) | No `U=` setter exists vendor-side (E22) | `U=` setter kept only gated + UNVERIFIED, with the cache bug fixed; units are a typed `UnitCode` (`get_units(refresh=True)` re-queries) |
| Stale caches | `get_units()` returns cache only; mode cached indefinitely; caches survive `disconnect()`; `_current_sp1U/L` never populated (L201-202, L348-364, L413-426) | Vendor aggregates fresh replies per cycle (E12/E19) | Private typed unit cache only, no public `_current_*` fields; `get_units(refresh=True)` re-queries instead of serving a stale cache forever; `_current_sp1U/L` dropped (use the query methods) |
| Unit coverage | Indices 0–2 only; a `U=3` device crashes `connect()` (L11-24, L234) | Label index 3 `mTorr` exists (E14) | `MTORR=3` tolerated, label-only |
| Error surface | Broad `except Exception → None` across I/O, parse, and logic errors (L244-327) | n/a (vendor tolerates broadly; E12/T11) | Typed exceptions distinguishing timeout, transport, and protocol errors |

## Sources & method

Evidence was gathered by static analysis only; no vendor binary was
executed and no hardware was attached. Named artefacts (under
`analysis\stratacapture\` in the analysis tree; none shipped here):

- `java\protocol_table.tsv` — per-command evidence summary (cites
  constant-pool Utf8 indices; see E1 note in the inventory on
  String-index vs Utf8-index citation forms).
- `java\javap\com.accustrata.stratavac.syscom.Microcontroller.c_p.txt` —
  `javap -c -p` bytecode for the serial layer; key lines cited above:
  port filter `:169`, delimiter `:362-363`, handshake probe `:598`,
  mode literals `:623`/`:627`, serial parameters `:638-642`.
- `java\javap\...utils.StaticVariables.c_p.txt` (+ `$Tag`) — probe-tag
  array, unit labels, error/range/null constants.
- `java\javap\...syscom.DeviceReply.c_p.txt` —
  `getNumberOfReadings` mapping (`:30-78`).
- `correlation\REPORT.md` — cross-check of correlation verdicts against
  strings/constant-pool evidence.
- `native-pe\Stratavac-exe\program.txt` and
  `native-pe\StrataCapture-exe\program.txt` (with sibling
  `imports.tsv`/`strings.tsv`) — launcher identification (E23).

**Why `javap` is the authority for Java evidence:** Ghidra 12.1.4
(verified at `W:\Toolchains\Ghidra\current`, a junction to
`W:\Toolchains\Ghidra\12.1.4`) could not import the whole vendor JAR
("No load spec found…" in the Ghidra JAR-import log), although a
per-class Java import existed. The `javap -c -p` dumps plus a raw
constant-pool re-parse (which independently confirmed the exact wire
bytes for ` `, `\r\n`, `?\n`, `A?\n`, `M=A\n`, `M=M\n`) are therefore the
authoritative Java sources, and every CONFIRMED row above traces to
them by class and line.

## Limitations

- **No live capture exists.** Reply shapes (single-tag vs bundled
  multi-token lines, token order/multiplicity) are INFERRED from the
  vendor parser, which tolerates all of them; example lines in tests are
  synthetic parser fixtures, not wire facts (T1).
- **Firmware acceptance of gated items is unknown.** UNVERIFIED setters
  may work, be ignored, or be rejected; first hardware exercise of any
  setter must be deliberate, read-back-verified, and logged.
- **Unknown semantics:** purpose of `SPB` (T8), meaning of `A`/`A1`–`A4`
  values (T3), whether firmware returns `U=3` (T7) or ever emits
  `VAC4=` (T2), and the effective vendor polling period (T5).
- **Port descriptive names are OS-dependent** (Windows `USB Serial Port`
  vs Linux FTDI descriptions; T12). Explicit `port=` always wins over
  discovery heuristics.
- **Timeouts are host parameters**, not protocol constants: the vendor sets no serial timeouts (E21) and its application waits are the literals cited under Polling cycle; dead vendor constants (`RESPONSEWAIT=2000`, `RESPONSEDELAY=200`, …) are write-only and are never cited as effective values (E20/T10).
