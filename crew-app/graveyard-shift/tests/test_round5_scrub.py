"""Regression cases for the scrubber before the independent verifier runs."""

import pytest

from graveyard_shift.allow import Allow
from graveyard_shift.scrub import one_line, safe_id, scrub


@pytest.fixture(params=[scrub, one_line])
def clean(request, monkeypatch):
    monkeypatch.setattr("graveyard_shift.scrub.check_text", lambda *args: [])
    return request.param


@pytest.mark.parametrize("label,headers", [
    ("RSA PRIVATE KEY", ["Proc-Type: 4,ENCRYPTED", "DEK-Info: AES-128-CBC,ABCD"]),
    ("PGP PRIVATE KEY BLOCK", ["Version: demo", "Comment: example"]),
])
@pytest.mark.parametrize("eol,closed", [
    ("\n", True), ("\r\n", True), ("\n", False),
], ids=["lf", "crlf", "unterminated"])
def test_armor_owns_every_line_until_its_end(clean, label, headers, eol, closed):
    lines = [f"-----BEGIN {label}-----", *headers, "", "Zz9Q", "", "orange"]
    if closed:
        lines += [f"-----END {label}-----", "safe words"]
    else:
        lines.append("safe words")
    expected = "[secret]"
    if closed:
        expected += ("\n" if clean is scrub else " ") + "safe words"
    assert clean(eol.join(lines)) == expected


@pytest.mark.parametrize("prefix", ["\t", "log: "])
def test_armor_after_prefix(clean, prefix):
    text = prefix + "-----BEGIN PGP MESSAGE-----\nVersion: example\n\nsafe words\n-----END PGP MESSAGE-----"
    assert clean(text) == "[secret]"


@pytest.mark.parametrize("text,private", [
    ("Mark (Long)", ("Mark", "Long")),
    ("home/mark/docs", ("mark", "docs")),
    ("555-867-5309", ("555", "867", "5309")),
    ("4012 8888 8888 1881", ("4012", "8888", "1881")),
    ("pass: correct valid blue", ("correct", "valid", "blue")),
])
def test_personal_data_and_credentials(clean, text, private):
    result = clean(text)
    assert all(part not in result for part in private)


def test_prose_can_end_in_a_colon(clean):
    assert clean("line: safe words") == "line: safe words"


@pytest.mark.parametrize("value", ["sc-rabbit-1", "ct-rabbit-2"])
def test_typed_rabbit_id(value):
    assert safe_id(value, allow=Allow()) == value
    assert safe_id(value, allow=Allow(private={value})) == "[id]"
    for atom in (value, *value.split("-")[:2]):
        assert safe_id(value, allow=Allow(deny=["~" + atom])) == "[id]"
