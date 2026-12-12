"""Wire-encoding and reply-parsing pins (plan V01-V05, V08-V12, V14).

Evidence: protocol_table.tsv rows 2-11; Microcontroller.c_p.txt
run():504-559 (tag + "?\\n"), setMode:616-629 (M=M/M=A + "\\n"),
serialEvent:218-226 (?/\\r strip), :283-333 (space/``=`` split, map put).
Outbound framing is LF-only (E8); inbound delimiter is CRLF (E9).
"""

import pytest

from stratavac.protocol import (
    MODE_AUTOMATIC,
    MODE_MANUAL,
    PROBE_TAGS,
    Control,
    Sensor,
    encode_command,
    encode_query,
    is_handshake_reply,
    parse_reply_text,
)


# V01 / V02 -- queries encode LF-only, exact bytes.
@pytest.mark.parametrize(
    "tag", ["VAC1", "VAC2", "VAC3", "U", "SPB", "A"]
)
def test_encode_query_exact_lf_bytes(tag):
    assert encode_query(tag) == (tag + "?\n").encode()
    assert encode_query(tag).endswith(b"\n")
    assert not encode_query(tag).endswith(b"\r\n")
    assert b"\r" not in encode_query(tag)


@pytest.mark.parametrize(
    "tag,expected",
    [
        ("VAC1", b"VAC1?\n"),
        ("VAC2", b"VAC2?\n"),
        ("VAC3", b"VAC3?\n"),
        ("U", b"U?\n"),
        ("SPB", b"SPB?\n"),
        ("A", b"A?\n"),
    ],
)
def test_encode_query_literal_bytes(tag, expected):
    assert encode_query(tag) == expected


def test_encode_command_exact_lf_bytes():
    assert encode_command("M=M") == b"M=M\n"
    assert encode_command("SP1U=2.5") == b"SP1U=2.5\n"
    assert encode_command("U=1") == b"U=1\n"
    assert not encode_command("M=M").endswith(b"\r\n")


# V03 -- mode constants are the verified vendor literals + LF.
def test_mode_constants_exact_bytes():
    assert MODE_MANUAL == b"M=M\n"
    assert MODE_AUTOMATIC == b"M=A\n"


# PROBE_TAGS: the 11 vendor handshake/query tags, in vendor order (E7).
def test_probe_tags_exact_order():
    assert list(PROBE_TAGS) == [
        "VAC1", "VAC2", "VAC3", "U", "SPB", "A", "M", "A1", "A2", "A3", "A4",
    ]


def test_sensor_and_control_enums():
    # Sensor members are the three pressure query tags.
    assert Sensor.VAC1.value == "VAC1"
    assert Sensor.VAC2.value == "VAC2"
    assert Sensor.VAC3.value == "VAC3"
    # Control values pin the mode letters.
    assert int(Control.ONE) == 1
    assert int(Control.TWO) == 2


# V04 -- single TAG=val keeps the value a string at the parser layer.
def test_parse_single_token():
    assert parse_reply_text("VAC1=1.23\r\n") == {"VAC1": "1.23"}
    assert parse_reply_text("VAC1=2.3E-5\r\n") == {"VAC1": "2.3E-5"}


# V05 -- multi-token line split on single spaces.
def test_parse_multi_token():
    assert parse_reply_text("VAC1=1.23 VAC2=4.5 U=1\r\n") == {
        "VAC1": "1.23",
        "VAC2": "4.5",
        "U": "1",
    }


# V08 -- tokens without "=" are ignored, line still parses.
def test_parse_token_without_equals_ignored():
    assert parse_reply_text("HELLO VAC1=1.0\r\n") == {"VAC1": "1.0"}
    assert parse_reply_text("NOEQUALS HERE VAC3=7.5\r\n") == {"VAC3": "7.5"}
    assert parse_reply_text("\r\n") == {}
    assert parse_reply_text("") == {}


# V09 / D-QMARK -- vendor strips every "?" and "\\r" before parsing
# (serialEvent:218-226). Pin that rule exactly.
def test_parse_strips_question_marks_vendor_rule():
    assert parse_reply_text("VAC1=2.3E-5?") == {"VAC1": "2.3E-5"}
    assert parse_reply_text("VAC1?=1.25\r\n") == {"VAC1": "1.25"}
    assert parse_reply_text("?VAC1=1.25\r\n") == {"VAC1": "1.25"}


# V10 -- embedded \r stripped pre-parse (vendor replace("\r","")).
def test_parse_strips_carriage_returns():
    assert parse_reply_text("VAC1=3.0\r\r\n") == {"VAC1": "3.0"}


# V11 -- duplicate tag: last wins (HashMap.put).
def test_parse_duplicate_tag_last_wins():
    assert parse_reply_text("VAC1=1 VAC1=2\r\n") == {"VAC1": "2"}


# V12 -- unknown tags retained generically (VAC4 captured, never queried).
def test_parse_retains_unknown_tags():
    result = parse_reply_text("VAC4=9.9 SPB=42 A1=7\r\n")
    assert result == {"VAC4": "9.9", "SPB": "42", "A1": "7"}


# V14 / D-EQ -- value containing "=" splits once only (documented
# divergence from Java split("=")[1]).
def test_parse_value_containing_equals_splits_once():
    assert parse_reply_text("VAC1=a=b\r\n") == {"VAC1": "a=b"}


# Handshake predicate (V17/V18 semantics at the unit level): cleaned
# line must start with "<tag>=" for a probe tag.
@pytest.mark.parametrize("line", ["A=1", "M=M", "A3=x", "VAC1=1.0", "U=2", "SPB=9", "A4=z"])
def test_is_handshake_reply_true_for_probe_tags(line):
    assert is_handshake_reply(line) is True


@pytest.mark.parametrize("line", ["XX=1", "", "XVAC1=1", " VAC1=1"])
def test_is_handshake_reply_false_cases(line):
    assert is_handshake_reply(line) is False
