# Contributing to stratavac

stratavac is a hardware driver built from reverse-engineering evidence.
New behavior is accepted when its wire format, failure modes, and
evidence can be reviewed and reproduced — ideally without hardware,
and always with an honest statement of what was actually tested.

## Development

```bash
git clone https://github.com/thelabcorner/stratavac.git
cd stratavac
pip install -e ".[dev]"
python -m pytest
python tools/build_banner.py   # regenerate assets/stratavac-hero.svg
```

From a checkout without installing, set `PYTHONPATH=src` first
(PowerShell: `$env:PYTHONPATH = "src"`). The suite uses a scripted
fake transport and does not require a device or `pyserial`. The live
hardware example is separate:

```bash
python examples/live_read_only.py --port COM3
```

## Quality bar

1. Every wire byte needs a named source: a vendor class/method from
   the `javap` evidence, a row of the protocol table, or an explicit
   UNVERIFIED marker carried over from the predecessor driver. Do not
   invent protocol bytes, and do not promote an item to CONFIRMED
   without hardware evidence.
2. Add a regression test before broadening the implemented surface.
   A passing mock test proves the client logic, not device behavior —
   say which one you actually verified.
3. Keep mutations gated. `connect()` stays read-only; anything that
   changes device state requires `allow_mutation=True` and raises
   before writing otherwise.
4. Preserve failing fixtures and captures. Do not rewrite or discard
   red evidence to improve pass counts — the predecessor driver's
   bugs are documented as controls in
   [docs/protocol.md](docs/protocol.md).
5. No vendor binaries, extracted classes, decompiler dumps, or
   screenshots in the repository — ever. Protocol facts with
   citations belong in `docs/protocol.md`; raw analysis output does
   not ship. See `.gitignore`.
6. Avoid new dependencies when the standard library suffices
   (`tools/build_banner.py` is the standing example).

## Most wanted: hardware captures

No frame in this repository was recorded from a physical gauge. The
highest-value contributions, in order:

1. LF-vs-CRLF acceptance: does the gauge answer `VAC1?\n` as readily
   as the CRLF the predecessor driver sent?
2. `RANGE` / `ERROR` replies at vacuum extremes, captured raw.
3. The `A?` handshake reply on one-, two-, and three-sensor
   controllers (the A1/A2/A3 semantics are inferred, not proven).
4. Independent confirmation or refutation of each UNVERIFIED setter
   against the StrataVac manual or firmware.

Record port, OS, baud/settings, firmware hints, and the raw bytes in
both directions. Read-mostly probes first; flag anything that writes
to the device.

## Pull requests

Keep each change scoped. Describe the evidence for any protocol
change, what was tested (mock, live device, or neither), and the
known limitations. The project is pre-1.0 and does not promise API
stability.

## Issues

Use GitHub Issues for bugs and capture reports. For anything that
could change device state, state plainly whether you ran it on
hardware.
