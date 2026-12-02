"""R6.8: the scrubber (P5)."""

from __future__ import annotations

from time import perf_counter

import pytest
from hypothesis import given, settings, strategies as st

from graveyard_shift.scrub import FALLBACK, NAME_MARK, find_leaks, one_line, safe_id, scrub

# (fragment, text that must not survive scrubbing)
HOSTILE = [
    ("C:\\Users\\bob\\proj\\a.py", "bob"),
    ("d:/work/alice/secret.txt", "alice"),
    ("\\\\fileserver\\share\\dir\\f.txt", "fileserver"),
    ("file:///home/carol/x.py", "carol"),
    ("/home/alice/proj/a.py", "alice"),
    ("/Users/dave/Library/x", "dave"),
    ("/tmp/rr-xyz/run", "rr-xyz"),
    ("/opt/data/store/db", "store"),
    ("~/work/erin/notes.md", "erin"),
    ("%USERPROFILE%\\frank\\x", "frank"),
    ("$HOME/grace/x", "grace"),
    ("AKIAABCDEFGHIJKLMNOP", "AKIAABCDEFGHIJKLMNOP"),
    ("ghp_abcdefghijklmnopqrstuvwx", "ghp_abcdefghijklmnopqrstuvwx"),
    ("github_pat_abcdefghijklmnopqrstuv", "github_pat_abcdefghijklmnopqrstuv"),
    ("sk-abcdefghijklmnopqrstuv", "sk-abcdefghijklmnopqrstuv"),
    ("xoxb-1234567890-abcdef", "xoxb-1234567890"),
    ("password=hunter2", "hunter2"),
    ("API_KEY: 'abc def'", "abc def"),
    ("token = zzTop99", "zzTop99"),
    ("Authorization: Bearer abc.def-123456", "abc.def-123456"),
    ("https://user:pw0rd@host.example/x", "pw0rd"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----", "MIIabc"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.sig", "eyJhbGciOiJIUzI1NiJ9"),
    ("bob@example.com", "bob@"),
    ("a1b2c3d4e5f6a7b8c9d0a1b2c3d4e5f6a7b8c9d0", "a1b2c3d4e5f6a7b8"),
    ("/data", "/data"),
    ("/workspace/build.log", "workspace"),
    ("'/scratch'", "/scratch"),
    ("\\Users\\ada\\secrets\\key.txt", "secrets"),
    ("Authorization: Basic YWxhZGRpbjpvcGVuc2VzYW1l", "YWxhZGRpbjpvcGVuc2VzYW1l"),
]


@pytest.mark.parametrize("fragment,secret", HOSTILE)
def test_each_hostile_fragment_is_removed(fragment, secret):
    out = scrub(f"before {fragment} after")
    assert secret not in out
    assert not find_leaks(out)
    assert "before" in out and "after" in out


def test_plain_text_is_kept():
    text = "Sleeps after a successful call. AC-1 / retry_call returns the value (src/app/core.py)."
    assert scrub(text) == text


def test_fallback_text_is_itself_clean():
    assert find_leaks(FALLBACK) == []
    assert scrub(FALLBACK) == FALLBACK


def test_control_and_bidi_characters_are_removed():
    assert scrub("a\x00b\x1bc\u202ed") == "abcd"


def test_one_line_collapses_cuts_and_stays_clean():
    out = one_line("x\n\n  y\t" + "z" * 400, 50)
    assert "\n" not in out and len(out) <= 50 and out.endswith("...")
    assert not find_leaks(one_line("see C:\\Users\\bob\\a and " + "w " * 200, 60))


def test_safe_id():
    assert safe_id("b-rabbit-1") == "b-rabbit-1"
    assert safe_id("C:\\x") == "[id]"
    assert safe_id("a b") == "[id]"
    assert safe_id(None, "[none]") == "[none]"
    assert safe_id("x" * 80) == "[id]"


def test_single_component_root_paths_are_scrubbed_and_relative_ones_kept():
    assert scrub("cache in /data is lost") == "cache in [path] is lost"
    assert scrub("see (/opt) and \"/srv\"") == "see ([path]) and \"[path]\""
    kept = "and/or 1/2 km/h src/app/core.py ./data ../data AC-1 / x"
    assert scrub(kept) == kept


def test_rooted_and_spaced_profile_paths_are_scrubbed():
    # CROSSCHECK blocker B: a drive-less rooted Windows path, a profile path whose user folder holds a
    # space, and a POSIX profile path with a space must all be fully replaced.
    for text, gone in [
        (r"Reads \Users\ada\secrets\key.txt", "secrets"),
        (r"Fails under C:\Users\Ada Lovelace\Documents\proj", "Documents"),
        ("saves to /home/Ada Lovelace/x.py", "Lovelace"),
        ("uses -/home/ada/x", "ada"),
        ("path ~ada/notes.txt", "notes"),
    ]:
        out = scrub(text)
        assert gone not in out and find_leaks(out) == [], (text, out)
        assert "[path]" in out


def test_basic_auth_credential_does_not_survive():
    out = scrub("Sends Authorization: Basic YWxhZGRpbjpvcGVuc2VzYW1l")
    assert "YWxhZGRpbjpvcGVuc2VzYW1l" not in out
    assert "[secret]" in out and find_leaks(out) == []


@pytest.mark.parametrize(
    "text,name",
    [
        ("Reported by Ada Lovelace.", "Lovelace"),
        ("Ada Lovelace found it", "Lovelace"),
        ("As Ludwig van Beethoven said", "Beethoven"),
        ("J. R. R. Tolkien wrote it", "Tolkien"),
        ("Grace Hopper's moth", "Hopper"),
        ("Charles O'Brien and Mary McDonald", "McDonald"),
        ("(Alan Turing)", "Turing"),
        ("ADA LOVELACE wrote it", "LOVELACE"),
        ("Lovelace, Ada found it", "Lovelace"),
        ("Reported by Dr. Lovelace", "Lovelace"),
        ("Jose\u0301 Garci\u0301a found it", "Garci"),
    ],
)
def test_full_names_are_removed_from_record_text(text, name):
    out = one_line(text)
    assert name not in out and NAME_MARK in out


@pytest.mark.parametrize(
    "text",
    [
        "Sleeps after a successful call.",
        "Returns None instead of raising.",
        "Raises TypeError when the list is empty.",
        "Uses ValueError RetryPolicy wrongly.",
        "Delay is not capped. Retries a non-retryable error.",
    ],
)
def test_ordinary_claims_keep_their_words(text):
    assert one_line(text) == text


@settings(max_examples=100, deadline=None)
@given(st.text(max_size=60), st.text(max_size=60))
def test_property_a_full_name_never_survives_record_text(before, after):
    out = one_line(f"{before} Ada Lovelace {after}")
    assert "Lovelace" not in out or "Lovelace" in before + after


_fragments = st.sampled_from([f for f, _ in HOSTILE])
_filler = st.text(max_size=40)


@settings(max_examples=150, deadline=None)
@given(st.lists(st.one_of(_fragments, _filler), max_size=8).map(" ".join))
def test_property_scrubbed_text_has_no_leak_and_is_stable(text):
    out = scrub(text)
    assert find_leaks(out) == []
    assert scrub(out) == out


@settings(max_examples=100, deadline=None)
@given(st.lists(st.tuples(_fragments, _filler), min_size=1, max_size=5))
def test_property_no_hostile_secret_survives_any_surroundings(parts):
    text = "".join(pre + " " + frag + " " for frag, pre in parts)
    out = scrub(text)
    secrets = dict(HOSTILE)
    for frag, _ in parts:
        if out != FALLBACK:
            assert secrets[frag] not in out or secrets[frag] in "".join(pre for _, pre in parts)


@settings(max_examples=100, deadline=None)
@given(st.text())
def test_property_any_text_is_clean_after_scrub(text):
    assert find_leaks(scrub(text)) == []


# ---------------------------------------------------------------- RECHECK blockers E, F, H

def test_url_credentials_with_dotless_hosts_are_scrubbed():
    for text, gone in [
        ("redis://:s3cretpass@cache:6379", "s3cretpass"),
        ("https://ada:hunter2@localhost:8080/x", "hunter2"),
        ("https://ada:hunter2@db/x", "hunter2"),
        ("mongodb://admin:Pa55word@mongo:27017", "Pa55word"),
        ("amqp://guest:g3stpw@rabbitmq", "g3stpw"),
    ]:
        out = scrub(text)
        assert gone not in out, (text, out)
        assert find_leaks(out) == [], (text, out)


def test_remote_host_paths_are_scrubbed():
    for text in [
        "Backs up to server1:/home/ada/backup nightly",
        "rsync to 10.0.0.5:/home/ada/data",
        "scp file 192.168.1.10:/Users/ada/x",
        "scp to [2001:db8::1]:/home/ada/x",
    ]:
        out = scrub(text)
        assert "ada" not in out, (text, out)
        assert "[path]" in out, (text, out)
        assert find_leaks(out) == [], (text, out)


def test_non_ascii_email_addresses_are_scrubbed():
    for text, gone, expected in [
        ("Mails ad\u00e4@example.com on failure", "ad\u00e4", "Mails [email] on failure"),
        ("Mails ada@ex\u00e4mple.com on failure", "ex\u00e4mple", "Mails [email] on failure"),
        ("Mails jose.garc\u00eda@example.com", "garc\u00eda", "Mails [email]"),
        ("Mails ada\u0308@example.com", "ada", "Mails [email]"),
        ("Mails jose.garci\u0301a@example.com", "jose", "Mails [email]"),
        ("Mails ada\u1ab0@example.com", "ada", "Mails [email]"),
        ("Mails ada@exa\u1ab0mple.com", "exa", "Mails [email]"),
        ("Mails ada\u00ad@example.com", "ada", "Mails [email]"),
        ("Mails ada\u200d@example.com", "ada", "Mails [email]"),
        ("Mails \u0915\u0943\u0937\u094d\u0923@example.com", "\u0915", "Mails [email]"),
        ("Mails \u05d3\u05b8\u05bc\u05d5\u05b4\u05d3@example.com", "\u05d3", "Mails [email]"),
        ("Mails \u0645\u064f\u062d\u064e\u0645\u064e\u0651\u062f@example.com", "\u0645", "Mails [email]"),
        ("Mails ada@ex\u00adample.com", "ada", "Mails [email]"),
        ("Mails ada@ex\u200dample.com", "ada", "Mails [email]"),
        ("Mails ada@\u0915\u0943\u0937\u094d\u0923.com", "ada", "Mails [email]"),
        ("Mails ada@\u05d3\u05b8\u05bc\u05d5\u05b4\u05d3.com", "ada", "Mails [email]"),
        ("Mails ada@\u0645\u064f\u062d\u064e\u0645\u064e\u0651\u062f.com", "ada", "Mails [email]"),
    ]:
        for clean in (scrub, one_line):
            out = clean(text)
            assert gone not in out, (text, out)
            assert out == expected, (text, out)
            assert out != FALLBACK and find_leaks(out) == [], (text, out)


def test_email_rule_keeps_decorators_and_dotless_addresses():
    text = "use @decorator and a@b and x\uff20y and user@localhost here"
    assert scrub(text) == text
    assert one_line(text) == text


@pytest.mark.parametrize("address", [
    "ada\uff20example.com",
    "\uff41\uff44\uff41\uff20\uff45\uff58\uff41\uff4d\uff50\uff4c\uff45\uff0e\uff43\uff4f\uff4d",
    "ada@example\u3002com",
    "ada@example\uff61com",
    "ada\ufe6bexample.com",
    "ada@example\ufe52com",
    "ada\ufe6bexample\ufe52com",
    "ada@example\u2024com",
])
def test_full_width_email_addresses_are_scrubbed(address):
    assert find_leaks(address) == ["email"]
    for clean in (scrub, one_line):
        assert clean("Mails " + address + " on failure") == "Mails [email] on failure"


@pytest.mark.parametrize("source", ["scrub", "get_night", "one_line"])
def test_combining_mark_block_is_scrubbed_in_under_one_second(tmp_path, source):
    from graveyard_shift.runner import MAX_REPORT_CHARS, get_night

    text = ("/home/ada/x " + "\u0315" * 99_990 + "\u0300" * 99_990).ljust(MAX_REPORT_CHARS)
    assert len(text) == 200_000
    if source == "get_night":
        night_id = "20261125T020000Z"
        night = tmp_path / "nights" / night_id
        night.mkdir(parents=True)
        (night / "report.md").write_text(text, encoding="utf-8")
        start = perf_counter()
        out = get_night(tmp_path, night_id)
    else:
        start = perf_counter()
        out = (scrub if source == "scrub" else one_line)(text)
    elapsed = perf_counter() - start
    assert elapsed < 1, f"{source} took {elapsed:.6f}s"
    assert "ada" not in out and "[path]" in out
    assert out != FALLBACK and find_leaks(out) == []


def test_one_line_normalizes_only_its_bounded_window():
    text = "a" + "\u0315" * 99_990 + "\u0300" * 99_990
    start = perf_counter()
    out = one_line(text)
    assert perf_counter() - start < 1
    assert out.endswith("...") and out != FALLBACK


def test_gitlab_token_is_scrubbed():
    out = scrub("Uses glpat-abcdefghijklmnopqrst")
    assert "glpat" not in out and "[secret]" in out and find_leaks(out) == []


def test_a_lone_surrogate_is_dropped_not_crashing():
    lone = chr(0xD800)  # a lone surrogate, built at runtime so no imperfect source literal
    out = scrub("Writes " + lone + " cache")
    assert lone not in out and "cache" in out and find_leaks(out) == []


def test_two_authorization_headers_in_a_row_both_lose_their_credential():
    # The first header's credential run used to swallow the second header's name, which left
    # ": Basic <credential>" behind (found by the property test above on a re-run).
    header = "Authorization: Basic YWxhZGRpbjpvcGVuc2VzYW1l"
    out = scrub(f"{header} {header} ")
    assert "YWxhZGRpbjpvcGVuc2VzYW1l" not in out


@pytest.mark.parametrize("tail", [": rejected", " : rejected", ":rejected"])
def test_a_credential_followed_by_a_colon_does_not_survive(tail):
    out = scrub(f"Authorization: Basic AAAAbbbbCCCC1111{tail}")
    assert "AAAAbbbbCCCC1111" not in out and find_leaks(out) == []


@pytest.mark.parametrize(
    "text",
    [
        "Authorization: Basic AAAAbbbbCCCC1111 Authorization: Basic ZZZZyyyyXXXX2222",
        "Authorization: Basic AAAAbbbbCCCC1111\nProxy-Authorization: Basic ZZZZyyyyXXXX2222\n",
        "Authorization: Basic AAAAbbbbCCCC1111 authorization=Basic ZZZZyyyyXXXX2222",
        "AUTHORIZATION: Basic AAAAbbbbCCCC1111 PROXY-AUTHORIZATION: Basic ZZZZyyyyXXXX2222",
    ],
)
def test_two_headers_in_a_row_lose_both_credentials(text):
    out = scrub(text)
    assert "AAAAbbbbCCCC1111" not in out and "ZZZZyyyyXXXX2222" not in out
    assert find_leaks(out) == []


@pytest.mark.parametrize("tail", [": rejected", " : rejected"])
def test_find_leaks_flags_a_surviving_credential(tail):
    assert find_leaks(f"Authorization: Basic AAAAbbbbCCCC1111{tail}") == ["secret"]
    assert find_leaks("Authorization: [secret] ok") == []


@pytest.mark.parametrize(
    "text, values",
    [
        ("Authorization: Basic AAAAbbbbCCCC1111 X-Authorization: Basic ZZZZyyyy", ["AAAAbbbbCCCC1111", "ZZZZyyyy"]),
        ("Authorization: Basic AAAAbbbbCCCC1111 X-Authorization: Basic Zz9", ["AAAAbbbbCCCC1111", "Zz9"]),
        ("Authorization: Basic AAAAbbbbCCCC1111 password: ZZZZyyyy", ["AAAAbbbbCCCC1111", "ZZZZyyyy"]),
        ("Authorization: Basic AAAAbbbbCCCC1111 password: Zz9", ["AAAAbbbbCCCC1111", "Zz9"]),
        ("Authorization: Basic AAAAbbbbCCCC1111 X-Api-Key=Zz9", ["AAAAbbbbCCCC1111", "Zz9"]),
        ("Authorization: Basic AAAAbbbbCCCC1111 secret : Zz9", ["AAAAbbbbCCCC1111", "Zz9"]),
        ("Authorization: Basic AAAAbbbbCCCC1111 Proxy-Authorization: Basic Zz9", ["AAAAbbbbCCCC1111", "Zz9"]),
        ("Authorization: AAAAbbbbCCCC1111 X-Authorization: Basic Zz9", ["AAAAbbbbCCCC1111", "Zz9"]),
        ("Authorization: Basic AAAAtokenBBBB1111: rejected", ["AAAAtokenBBBB1111"]),
        ("Authorization: Basic AAAAbbbbCCCC1111\nX-Authorization: Basic Zz9\n", ["AAAAbbbbCCCC1111", "Zz9"]),
    ],
)
def test_a_header_name_after_a_credential_does_not_hide_the_next_value(text, values):
    out = scrub(text)
    for value in values:
        assert value not in out
    assert find_leaks(out) == []


def test_header_like_hostile_input_of_100k_characters_finishes_fast():
    for unit in ("auth-", "token ", "a:", "Authorization: Basic AAAAbbbbCCCC1111 ", "authauth", "x-password "):
        text = (unit * (100_000 // len(unit) + 1))[:100_000]
        start = perf_counter()
        scrub(text)
        one_line(text)
        assert perf_counter() - start < 5
