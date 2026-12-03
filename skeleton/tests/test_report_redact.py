"""The allowlist by example (task 7.7, rewritten for group 7): characters and chunks, tracked and
untracked paths, URLs, e-mails, credit lines, atoms, tokens and idempotence; and ``text.h``,
``text.pre`` and ``text.criterion`` on top of it.

Each test passes its own Privacy_Record, so the open record of conftest plays no part here.
"""

from __future__ import annotations

import pytest

from redrabbit.report import allow, text
from redrabbit.report.allow import Privacy
from redrabbit.report.redact import redact

STRICT = Privacy()
REPO = Privacy(
    tracked=frozenset({"src/retry.py", "tests/test_retry.py", ".kiro/specs/retry/requirements.md"}),
    identifiers=frozenset({"max_attempts", "retry_with_backoff", "_fn"}),
    logins=frozenset({"zqxuser"}),
)


# ---------------------------------------------------------------------------
# Characters and chunks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [
        ("/\x0c", "<path>"),  # the form feed of the trunk failure: one chunk, a path chunk
        ("a\x0cb", "<redacted>"),
        ("x\x0c", "<redacted>"),
        ("tab\there", "<redacted>"),
        ("vt\x0bhere", "<redacted>"),
        ("lone\rcr", "<redacted>"),
        ("zero\u200bwidth", "<redacted>"),
        ("caf\u00e9", "<redacted>"),
        ("nb\u00a0sp", "<redacted>"),
        ("\ufffd", "<redacted>"),
        ("\x00", "<redacted>"),
        ("\x85", "<redacted>"),
        ("zqx@\u200bexample.com", "<email>"),
        ("C\u034f:\\Users\\zqx", "<path>"),
    ],
)
def test_a_chunk_with_a_character_outside_the_set_is_replaced_whole(value, expected):
    assert redact(value, STRICT) == expected


def test_the_four_symbols_space_and_line_breaks_pass():
    value = "a \u2014 b \u2192 the \u2713 end \u2717\nnext line\r\nthird"
    assert redact(value, STRICT) == value


def test_an_nbsp_inside_a_tracked_path_is_never_returned():
    assert redact("src/retry.py", REPO) == "src/retry.py"
    assert redact("src/re\u00a0try.py", REPO) == "<path>"
    assert redact("src/retry.py\u00a0", REPO) == "<path>"


def test_no_invisible_character_is_added():
    for value in ("https://x.example/a", "javascript:alert(1)", "file:///C:/x", "a b c"):
        assert "\u200b" not in redact(value, STRICT)


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "/", "//", "///", "/opt/x", "//opt/x", "///opt/x", "//host/share", "\\\\host\\share\\x",
        "C:\\Users\\zqx\\x", "C:/Users/zqx/x", "file:///C:/x", "~/x", "~zqx/x", "a/b", "and/or",
        "https://x.example/a", "http:////x", "https:///x", "ftp://h/x", "s3://b/x", "src/other.py",
        "a/src/other.py", "./src/other.py", "src//retry.py", "src/retry.py/../x",
    ],
)
def test_a_path_chunk_that_is_not_tracked_is_path(value):
    assert redact(value, REPO) == "<path>"


@pytest.mark.parametrize(
    "value",
    [
        "src/retry.py",
        "src\\retry.py",
        "./src/retry.py",
        "src/retry.py:12",
        "src/retry.py:12:3",
        "tests/test_retry.py::test_backoff",
        "a/src/retry.py",
        "b/src/retry.py",
        "src",
        ".kiro/specs/retry",
        "(src/retry.py)",
        "`src/retry.py`,",
        '"src/retry.py".',
    ],
)
def test_a_tracked_path_passes_whole(value):
    privacy = Privacy(tracked=REPO.tracked, identifiers=frozenset({"test_backoff"}))
    assert redact(value, privacy) == value


def test_a_suffix_after_a_tracked_path_is_judged_too():
    assert redact("src/retry.py:12:zqxsecret", REPO) == "<path>"
    assert redact("src/retry.py::x@y", REPO) == "<path>"


def test_a_login_atom_inside_a_tracked_path_is_path():
    privacy = Privacy(tracked=frozenset({"zqxuser/notes.md"}), logins=frozenset({"zqxuser"}))
    assert redact("zqxuser/notes.md", privacy) == "<path>"


def test_the_edge_characters_stay_and_are_not_judged():
    assert redact("(/opt/x)", STRICT) == "(<path>)"
    assert redact("see /opt/x, then", STRICT) == "see <path>, then"
    assert redact("<b>/opt/x</b>", STRICT) == "<<path>>"


# ---------------------------------------------------------------------------
# URLs and javascript:
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["https://a.b/c", "HTTP://a.b", "file://x", "https:///x", "http:////x"])
def test_no_url_survives(value):
    once = redact(value, STRICT)
    for construct in ("http://", "https://", "file://"):
        assert construct not in once.lower()


@pytest.mark.parametrize("value", ["javascript:alert(1)", "JavaScript:x", "JAVASCRIPT:x"])
def test_javascript_colon_is_redacted(value):
    assert "javascript:" not in redact(value, STRICT).lower()


# ---------------------------------------------------------------------------
# E-mail
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["a@b.co", "zqx@localhost", "x.y+z@host", "zqx@DESKTOP-ABC1", "1@2", "_@x", "%@x", "-@x"])
def test_an_address_chunk_is_email(value):
    assert redact(value, STRICT) == "<email>"


@pytest.mark.parametrize("value", ["@@ -1,2 +1,2 @@", "@decorator", "(@x)"])
def test_an_at_that_follows_no_address_character_is_no_address(value):
    assert "<email>" not in redact(value, Privacy(identifiers=frozenset({"decorator", "x"})))


# ---------------------------------------------------------------------------
# Credits
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [
        ("3 credits used", "<credits> credits used"),
        ("Credits (32.50 of 50 covered)", "Credits (<credits> of <credits> covered)"),
        ("7,301 credits", "<credits> credits"),
        ("credits\n42 left\nthen 9", "credits\n<credits> left\nthen 9"),
        ("before 5\ncredits\nafter 6", "before <credits>\ncredits\nafter <credits>"),
        ("<credits> 5", "<credits> 5"),  # the token is not a credit keyword
    ],
)
def test_digits_on_and_next_to_a_credit_line_are_credits(value, expected):
    assert redact(value, STRICT) == expected


# ---------------------------------------------------------------------------
# Atoms
# ---------------------------------------------------------------------------


def test_numbers_digests_words_and_identifiers_pass():
    value = "retry_with_backoff max_attempts _fn 42 0123456789ab the test passed"
    # A digest passes only as a value that the record tracks (Requirement 15.11), never by its form.
    assert redact(value, REPO.with_digests({"0123456789ab"})) == value
    assert redact(value, REPO) == value.replace("0123456789ab", "<redacted>")


def test_an_atom_is_never_split_at_underscore():
    assert redact("max_attempts zqx_secret", REPO) == "max_attempts <redacted>"


def test_a_login_atom_never_passes_not_even_as_a_number_or_identifier():
    privacy = Privacy(identifiers=frozenset({"zqxuser"}), logins=frozenset({"zqxuser", "12345"}))
    assert redact("zqxuser ZQXUSER 12345", privacy) == "<redacted> <redacted> <redacted>"


def test_the_generated_label_shapes_pass():
    # A generated label passes only as the exact label that a Provider of the build made (R01), never
    # as a letter followed by digits; and the T joint of an ISO time (Requirement 15.11).
    assert redact("R01", STRICT.with_labels({"R01"})) == "R01"
    assert redact("R01", STRICT.with_fixed({"r"})) == "<redacted>"
    assert redact("Q01", STRICT) == "<redacted>"
    assert redact("2026-01-01T00:00:00", STRICT) == "2026-01-01T00:00:00"
    assert redact("x01T00y", STRICT) == "<redacted>"


def test_an_unknown_word_is_redacted():
    assert redact("the zqxword here", STRICT) == "the <redacted> here"


# ---------------------------------------------------------------------------
# Idempotence and the tokens
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    ["<path>", "<redacted>", "<email>", "<credits>", "x <path> y", "(<path>)", "<<path>>", "<path>, <email>"],
)
def test_a_token_is_left_as_it_is(value):
    assert redact(value, STRICT) == value


@pytest.mark.parametrize(
    "value",
    ["/home/zqx and zqx@x.y", "3 credits\n4", "a\r\nb\rc", "/\x0c", "tests/test_retry.py::t:3", "`x` **y**"],
)
def test_a_second_pass_changes_nothing(value):
    once = redact(value, REPO)
    assert redact(once, REPO) == once


# ---------------------------------------------------------------------------
# text.h, text.pre and text.criterion on top of the Redaction
# ---------------------------------------------------------------------------


def test_h_and_pre_redact_then_escape():
    with allow.using(STRICT):
        assert text.h("<b>/opt/x</b> & zqxname") == "&lt;&lt;path&gt;&gt; &amp; &lt;redacted&gt;"
        assert text.pre("a\x0cb") == '<pre class="rr-pre">&lt;redacted&gt;</pre>'
        assert text.visible_text("/\x0c") == "<path>"


def test_criterion_keeps_strong_and_code_and_redacts_every_fragment():
    with allow.using(STRICT):
        assert text.criterion("**open** the `/opt/x` file") == "<strong>open</strong> the <code>&lt;path&gt;</code> file"
        assert "zqx" not in text.criterion("see `C:` **\\Users\\zqx**")
