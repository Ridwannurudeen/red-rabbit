"""Both privacy boundaries must catch the reviewed inputs independently."""

import getpass

import pytest

from graveyard_shift.allow import Allow
from graveyard_shift.scrub import one_line, scrub
from graveyard_shift.verify import check_text


CASES = [
    ("a1b-c2d-e3f-g4h-i5j", "g4h"),
    ("server1:/home/mark/docs", "docs"),
    ("root=C:/Users/mark/docs", "docs"),
    ("# Graveyard Shift: ghp_a1b2c3d4e5f6g7h_8i9j0k1l2m3n4o5,", "a1b2c3"),
    ("-/etc/hosts", "hosts"),
    ("-/home/mark/docs", "docs"),
    ("_/home/mark/docs", "docs"),
    ("/home/[x]mark/docs", "docs"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\naB12\n-----END RSA PRIVATE KEY-----", "aB12"),
    ("Authorization: JWT\ncorrect valid blue", "correct"),
    ("Authorization: B\u0430sic\ncorrect valid blue", "correct"),
    ("Authorization: Ba[x]sic\ncorrect valid blue", "correct"),
    ("password value:\ncorrect valid blue", "correct"),
    ("Authorization:\n[text withheld]\nZz9", "Zz9"),
    ("private [x] key correct valid blue", "correct"),
    ("private  key correct valid blue", "correct"),
    ("pass[[x]a]word: correct valid blue", "correct"),
    ("tok[[x]a]en: Zz9", "Zz9"),
    ("pass[aaaaaaaaaaaaaaaaaaaaaaaaa]word: correct valid blue", "correct"),
    ("[Mark] Long", "Mark"),
    ("[]Mark Long", "Mark"),
    ("Mark\nLong", "Mark Long"),
    (r'{"\u{70}assword": "correct valid blue"}', "correct"),
    (r'{"\U00000070assword": "correct valid blue"}', "correct"),
    (r"\u0062earer correct valid blue", "correct"),
    ("Auth\u0585rization B\u0430sic Zz9", "Zz9"),
    ("P\u0251ssword\u30a0 correct valid blue", "correct"),
    ("P\u0251ssword\u2e40 correct valid blue", "correct"),
    ("sk-in12345to-as67890by", "12345"),
    ("qx-zv-bk-wj-fp-mn-tr-lx-qd-vz", "zv-bk"),
    ("ghp_12345_67890_12345_67890", "67890"),
    ("# Graveyard Shift: AKIAABCDEFGHIJKLMNOP,", "ABCDEFGHIJKLMNOP"),
    ("# Graveyard Shift: ghp_abcdefghijklmnopqrstuvwx,", "abcdefghijklmnopqrstuvwx"),
    ("# Graveyard Shift: xoxb-1234567890-abcdef,", "1234567890"),
    ('- token. ": Zz9"', "Zz9"),
    ('- r1 (AC-1) got past full. "sleeps" ', "sleeps"),
    ("../../../../etc/hosts", "hosts"),
    ("../../../home/mark/docs", "docs"),
    ("root=C:hosts", "hosts"),
    ("file:hosts", "hosts"),
    (r"prefix..\hosts", "hosts"),
    ("prefix../hosts", "hosts"),
    ("pre~docs", "docs"),
    ("call1234", "call1234"),
    ("call-call-call-calls", "call-call-call-calls"),
]


@pytest.mark.parametrize("text,gone", CASES)
def test_scrub_review_forms(text, gone, monkeypatch):
    allow = Allow(deny={"~sleeps"})
    # A final verifier refusal must not conceal a scrubber leak in this test.
    monkeypatch.setattr("graveyard_shift.scrub.check_text", lambda *args: [])
    for cleaned in (scrub(text, allow), one_line(text, 400, allow)):
        assert gone not in " ".join(cleaned.split())
        assert check_text(cleaned, allow) == []


@pytest.mark.parametrize("text,gone", CASES)
def test_verify_review_forms(text, gone):
    assert check_text(text, Allow(deny={"~sleeps"}))


def test_local_account_split_into_two_character_pieces():
    name = getpass.getuser()
    pieces = [name[i:i + 2] for i in range(0, len(name), 2)]
    text = "[x]".join(pieces) if len(pieces) > 1 else "[x]" + name
    assert check_text(text)
    for clean in (scrub, one_line):
        assert clean(text) == "[x]"


@pytest.mark.parametrize("label", [
    "AKIAABCDEFGHIJKLMNOP", "ghp_abcdefghijklmnopqrstuvwx", "xoxb-1234567890-abcdef",
    "ghp_a1b2c3d4e5f6g7h_8i9j0k1l2m3n4o5",
])
def test_verify_token_in_formatted_report_title(label):
    template = "# Graveyard Shift: {}, 2026-12-02 18:39 UTC\n## Totals\n"
    assert check_text(template.format("example")) == []
    assert check_text(template.format(label))


@pytest.mark.parametrize("bullet", [
    '- token. ": Zz9"',
    '- r1 (AC-1) got past full. "sleeps" ',
    '- r1 (AC-1) got past full. "token: Zz9"',
])
def test_verify_claim_in_formatted_report(bullet):
    report = "# Graveyard Shift: example, 2026-12-02 18:39 UTC\n## Got through (1)\n"
    allow = Allow(deny={"~sleeps"})
    assert check_text(report + '- r1 (AC-1) got past full. "returns"', allow) == []
    assert check_text(report + bullet, allow)


@pytest.mark.parametrize("bad", ['"', "\\", "\t", "\u2028", "\u2029", "{", "}", "@", "=", "#"])
def test_unsupported_character_withholds_one_whole_line(bad):
    text = "before\nleft" + bad + "right\nafter"
    first, mark, last = scrub(text).split("\n")
    assert (first, last) == ("before", "after")
    assert mark.startswith("[") and mark.endswith("]") and mark.count("[") == 1
    assert check_text(text)


def test_credential_block_ends_at_blank_line():
    text = "password: blue\n" + "garden\n" * 1500 + "orange\n\nsafe words"
    cleaned = scrub(text)
    assert all(value not in cleaned for value in ("blue", "garden", "orange"))
    assert "safe words" in cleaned
    assert check_text(text)


def test_pem_block_requires_matching_end():
    text = "-----BEGIN PRIVATE KEY-----\n-----END CERTIFICATE-----\norange\n-----END PRIVATE KEY-----\nsafe words"
    cleaned = scrub(text)
    assert "orange" not in cleaned and "CERTIFICATE" not in cleaned and "END" not in cleaned
    assert "safe words" in cleaned
    assert check_text(text)
