"""R6.8: the claim scrubber is an allowlist (P5).

Every leak form that three review rounds found against the earlier pattern-based scrubber is a test
here. The imports below exist in both the old and the new scrub module, so these tests can be run
against the old code to show that they fail there.
"""

from __future__ import annotations

from time import perf_counter

import pytest
from hypothesis import given, settings, strategies as st

from graveyard_shift.scrub import FALLBACK, find_leaks, one_line, safe_id, scrub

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
    out = scrub(f"before\n{fragment} after")
    assert secret not in out
    assert not find_leaks(out)
    assert "before" in out


def test_plain_text_is_kept():
    text = "Sleeps after a successful call. AC-1 retry_call returns the value (src/app/core.py)."
    assert scrub(text) == text


def test_fallback_text_is_itself_clean():
    assert find_leaks(FALLBACK) == []
    assert find_leaks(scrub(FALLBACK)) == []


def test_control_and_bidi_characters_never_reach_the_output():
    out = scrub("a\x00b\x1bc\u202ed")
    assert all(32 <= ord(c) < 127 for c in out)


def test_output_is_printable_ascii_only():
    out = scrub("caf\u00e9 \u4e2d\u6587 ok \U0001f600 fine")
    assert all(c == "\n" or 32 <= ord(c) < 127 for c in out)
    assert "ok" not in out and "fine" not in out


def test_one_line_collapses_cuts_and_stays_clean():
    out = one_line("x\n\n  y " + "word " * 400, 50)
    assert "\n" not in out and len(out) <= 50 and out.endswith("...")
    assert not find_leaks(one_line("see C:\\Users\\bob\\a and " + "w " * 200, 60))


def test_safe_id():
    assert safe_id("b-rabbit-1") == "[id]"
    assert safe_id("r1") == "r1"
    assert safe_id("C:\\x") == "[id]"
    assert safe_id("a b") == "[id]"
    assert safe_id(None, "[none]") == "[none]"
    assert safe_id("x" * 80) == "[id]"


def test_single_component_root_paths_are_scrubbed_and_relative_ones_kept():
    assert scrub("cache in /data is lost") == "cache in [path] is lost"
    assert scrub("see (/opt) and '/srv'").count("[path]") == 2
    kept = "and/or 1/2 km/h src/app/core.py ./data AC-1"
    assert scrub(kept) == kept


@pytest.mark.parametrize(
    "text,gone",
    [
        (r"Reads \Users\ada\secrets\key.txt", "secrets"),
        (r"Fails under C:\Users\Ada Lovelace\Documents\proj", "Documents"),
        ("saves to /home/Ada Lovelace/x.py", "Lovelace"),
        ("uses -/home/ada/x", "ada"),
        ("path ~ada/notes.txt", "notes"),
    ],
)
def test_rooted_and_spaced_profile_paths_are_scrubbed(text, gone):
    out = scrub(text)
    assert gone not in out and find_leaks(out) == [], (text, out)
    assert "[" in out


# ---------------------------------------------------------------- round 3: the five leaking forms

NIGHT1_FORMS = [
    ("Authorization: Basic tokenAAAA: x", "tokenAAAA"),
    ("Authorization: Basic secretXyZ9: rejected", "secretXyZ9"),
    ("Authorization: Bearer abc.token.Zq9x: rejected", "abc.token.Zq9x"),
    ("Authorization: Basic Zm9v-pwd-Qk1: denied", "Zm9v-pwd-Qk1"),
    ("Authorization: Bearer authXYZ123=", "authXYZ123"),
]


@pytest.mark.parametrize("text,value", NIGHT1_FORMS)
def test_night1_leak_forms_leave_no_value(text, value):
    for clean in (scrub, one_line):
        out = clean(text)
        assert value not in out, (text, out)
        assert find_leaks(out) == []


def test_night1_leak_forms_together_with_the_ten_round1_cases():
    ten = [
        "Authorization: Basic AAAAbbbbCCCC1111 X-Authorization: Basic ZZZZyyyy",
        "Authorization: Basic AAAAbbbbCCCC1111 X-Authorization: Basic Zz9",
        "Authorization: Basic AAAAbbbbCCCC1111 password: ZZZZyyyy",
        "Authorization: Basic AAAAbbbbCCCC1111 password: Zz9",
        "Authorization: Basic AAAAbbbbCCCC1111 X-Api-Key=Zz9",
        "Authorization: Basic AAAAbbbbCCCC1111 secret : Zz9",
        "Authorization: Basic AAAAbbbbCCCC1111 Proxy-Authorization: Basic Zz9",
        "Authorization: AAAAbbbbCCCC1111 X-Authorization: Basic Zz9",
        "Authorization: Basic AAAAtokenBBBB1111: rejected",
        "Authorization: Basic AAAAbbbbCCCC1111\nX-Authorization: Basic Zz9\n",
    ]
    text = "\n".join(ten + [t for t, _ in NIGHT1_FORMS])
    out = scrub(text)
    for value in ("AAAAbbbbCCCC1111", "ZZZZyyyy", "Zz9", "AAAAtokenBBBB1111", *[v for _, v in NIGHT1_FORMS]):
        assert value not in out, (value, out)
    assert find_leaks(out) == []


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
        ("Authorization: Basic AAAAbbbbCCCC1111 Authorization: Basic ZZZZyyyyXXXX2222", ["AAAAbbbbCCCC1111", "ZZZZyyyyXXXX2222"]),
        ("AUTHORIZATION: Basic AAAAbbbbCCCC1111 PROXY-AUTHORIZATION: Basic ZZZZyyyyXXXX2222", ["AAAAbbbbCCCC1111", "ZZZZyyyyXXXX2222"]),
    ],
)
def test_a_header_name_after_a_credential_does_not_hide_the_next_value(text, values):
    out = scrub(text)
    for value in values:
        assert value not in out, out
    assert find_leaks(out) == []


@pytest.mark.parametrize("tail", [": rejected", " : rejected", ":rejected"])
def test_a_credential_followed_by_a_colon_does_not_survive(tail):
    out = scrub(f"Authorization: Basic AAAAbbbbCCCC1111{tail}")
    assert "AAAAbbbbCCCC1111" not in out and find_leaks(out) == []


# ---------------------------------------------------------------- look-alike header names

LOOKALIKES = [
    "\u0410uthorization",  # Cyrillic capital A
    "Auth\u043erization",  # Cyrillic o
    "Authoriz\u0430tion",  # Cyrillic a
    "X-\u0410uthorization",
    "Auth\u0585rization",  # Armenian o, not in any look-alike table
    "\uff21\uff55\uff54\uff48\uff4f\uff52\uff49\uff5a\uff41\uff54\uff49\uff4f\uff4e",  # fullwidth Authorization
    "\uff21uthorization",
    "Autho\u200brization",  # zero-width space inside
    "Authorization\uff1a",  # fullwidth colon is checked below as a tail
]


@pytest.mark.parametrize("name", LOOKALIKES)
@pytest.mark.parametrize("value", ["Zz9", "ZZZZyyyy", "AAAAbbbbCCCC1111"])
def test_lookalike_header_names_do_not_hide_the_value(name, value):
    for text in (f"{name}: Basic {value}", f"Sent {name} : Bearer {value}", f"x {name}=Basic {value}"):
        for clean in (scrub, one_line):
            out = clean(text)
            assert value not in out, (text, out)
            assert find_leaks(out) == []


@pytest.mark.parametrize("name", ["\u0420\u0430ssword", "p\u0430ssword", "\uff50\uff41\uff53\uff53\uff57\uff4f\uff52\uff44", "T\u043eken"])
def test_lookalike_secret_key_names_do_not_hide_the_value(name):
    out = scrub(f"before {name}: Zz9")
    assert "Zz9" not in out and find_leaks(out) == []


# ---------------------------------------------------------------- Digest and dictionary-word secrets

@pytest.mark.parametrize(
    "text, value",
    [
        ('Digest username="ada", realm="x", nonce="abc", response="6629fae49393a05397450978507c4ef1"', "6629fae49393a05397450978507c4ef1"),
        ('Digest response="Zz9"', "Zz9"),
        ("Authorization: Digest response=Zz9", "Zz9"),
        ('Sends Digest username="bob" response="ab"', "ab"),
        ('digest nonce="n1" response="Q9"', "Q9"),
    ],
)
def test_digest_response_values_do_not_survive(text, value):
    out = scrub(text)
    assert value not in out, (text, out)
    assert "[secret]" in out and find_leaks(out) == []


@pytest.mark.parametrize(
    "text, words",
    [
        ("password: correct horse battery staple", ["correct", "horse", "battery", "staple"]),
        ("the password is orange", ["orange"]),
        ("Authorization: Basic orange", ["orange"]),
        ("Authorization: Bearer sunflower", ["sunflower"]),
        ("api key purple elephant", ["purple", "elephant"]),
        ("my passphrase tractor mountain", ["tractor", "mountain"]),
        ("token = horse", ["horse"]),
        ("secret is window", ["window"]),
        ("Cookie: session=garden", ["garden"]),
    ],
)
def test_dictionary_word_secrets_are_dropped_with_their_line_tail(text, words):
    out = scrub("opening words\n" + text)
    for word in words:
        assert word not in out, (text, out)
    assert "[secret]" in out and "opening words" in out
    assert find_leaks(out) == []


def test_a_cue_drops_following_lines_until_eof():
    out = scrub("password: horse\nSleeps after a call")
    assert out == "[secret]"


# ---------------------------------------------------------------- the allowlist itself

def test_a_word_that_is_not_listed_is_withheld():
    out = one_line("Retries qzxwvbnm after zxcvbnmasdf fails")
    assert "qzxwvbnm" not in out and "zxcvbnmasdf" not in out
    assert "Retries" in out and "fails" in out and "[x]" in out


def test_an_allowlisted_name_from_the_repository_is_kept():
    from graveyard_shift.allow import Allow

    allow = Allow(names={"qzxwvbnm"})
    assert "qzxwvbnm" in one_line("Retries qzxwvbnm after", 160, allow)


def test_a_denied_atom_wins_over_an_ordinary_word():
    from graveyard_shift.allow import Allow

    allow = Allow(deny={"garden"}, private={"/work/garden"})
    out = one_line("Retries in the garden after a call", 160, allow)
    assert "garden" not in out
    assert "garden" not in scrub("A garden path", allow)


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
    assert name not in out and ("[name]" in out or "[x]" in out)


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


@pytest.mark.parametrize(
    "text",
    [
        "Mails ad\u00e4@example.com on failure",
        "Mails ada@ex\u00e4mple.com on failure",
        "Mails ada\u0308@example.com",
        "Mails ada\u200d@example.com",
        "Mails \u0915\u0943\u0937\u094d\u0923@example.com",
        "Mails ada@\u05d3\u05b8\u05bc\u05d5\u05b4\u05d3.com",
        "Mails ada\uff20example.com on failure",
        "Mails ada@example\u3002com on failure",
        "Mails ada@example\ufe52com on failure",
        "Mails ada@example.com on failure",
    ],
)
def test_email_addresses_never_survive(text):
    for clean in (scrub, one_line):
        out = clean(text)
        assert "ada" not in out.lower() and "@" not in out and "\uff20" not in out, (text, out)
        assert find_leaks(out) == []


def test_url_credentials_and_remote_host_paths_are_removed():
    for text, gone in [
        ("redis://:s3cretpass@cache:6379", "s3cretpass"),
        ("https://ada:hunter2@localhost:8080/x", "hunter2"),
        ("mongodb://admin:Pa55word@mongo:27017", "Pa55word"),
        ("Backs up to server1:/home/ada/backup nightly", "ada"),
        ("rsync to 10.0.0.5:/home/ada/data", "ada"),
        ("scp to [2001:db8::1]:/home/ada/x", "ada"),
    ]:
        out = scrub(text)
        assert gone not in out, (text, out)
        assert find_leaks(out) == [], (text, out)


def test_gitlab_token_is_removed():
    out = scrub("Uses glpat-abcdefghijklmnopqrst")
    assert "glpat" not in out and find_leaks(out) == []


def test_a_lone_surrogate_is_dropped_not_crashing():
    lone = chr(0xD800)  # built at runtime so no imperfect source literal
    out = scrub("Writes " + lone + " cache")
    assert lone not in out and "cache" not in out and find_leaks(out) == []


# ---------------------------------------------------------------- properties and speed

@settings(max_examples=100, deadline=None)
@given(st.text(max_size=60), st.text(max_size=60))
def test_property_a_full_name_never_survives_record_text(before, after):
    out = one_line(f"{before} Ada Lovelace {after}")
    assert "Lovelace" not in out or "Lovelace" in before + after


_fragments = st.sampled_from([f for f, _ in HOSTILE] + [t for t, _ in NIGHT1_FORMS])
_filler = st.text(max_size=40)


@settings(max_examples=150, deadline=None)
@given(st.lists(st.one_of(_fragments, _filler), max_size=8).map(" ".join))
def test_property_scrubbed_text_has_no_leak_even_when_scrubbed_again(text):
    out = scrub(text)
    assert find_leaks(out) == []
    assert find_leaks(scrub(out)) == []


@settings(max_examples=100, deadline=None)
@given(st.text())
def test_property_any_text_is_clean_after_scrub(text):
    out = scrub(text)
    assert find_leaks(out) == []
    assert all(c == "\n" or 32 <= ord(c) < 127 for c in out)


@pytest.mark.parametrize(
    "unit",
    [
        "auth-", "token ", "a:", "Authorization: Basic AAAAbbbbCCCC1111 ", "authauth", "x-password ",
        "\u0410uthorization: ", "\u0301", "\u0315\u0300", "/a", "./", "../", "a=", "word ", "Ada ", "[x] ",
        "\uff21", "\u0430", ":", "=", "'", "\\", "@", "a@b.", "://", "BEGIN ",
    ],
)
def test_hostile_input_of_100k_characters_finishes_fast(unit):
    text = (unit * (100_000 // len(unit) + 1))[:100_000]
    for clean in (scrub, one_line):
        start = perf_counter()
        out = clean(text)
        elapsed = perf_counter() - start
        assert elapsed < 5, (unit, elapsed)
        assert find_leaks(out) == []


def test_hostile_input_with_many_short_lines_finishes_fast():
    text = "a: b\n" * 20_000
    start = perf_counter()
    scrub(text)
    assert perf_counter() - start < 5


def test_one_line_normalizes_only_its_bounded_window():
    text = "a" + "\u0315" * 99_990 + "\u0300" * 99_990
    start = perf_counter()
    out = one_line(text)
    assert perf_counter() - start < 1
    assert out.endswith("...") and out != FALLBACK


# ---------------------------------------------------------------- round 4: the review's five blockers

LINE_BREAKS = ["\n", "\r", "\r\n", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]
BREAK_NAMES = ["lf", "cr", "crlf", "vt", "ff", "fs", "gs", "rs", "nel", "ls", "ps"]


def _clean_all(text, allow=None):
    outs = [scrub(text, allow), one_line(text, 400, allow)]
    return outs


@pytest.mark.parametrize("brk", LINE_BREAKS, ids=BREAK_NAMES)
@pytest.mark.parametrize(
    "head, tail, values",
    [
        ("Authorization:", " Basic Zz9", ["Zz9"]),
        ("Authorization: Basic", "Ab12345Cd67890", ["Ab12345Cd67890"]),
        ("Authorization: Bearer", " correct valid blue", ["correct", "valid", "blue"]),
        ("password:", "correct valid blue", ["correct", "valid", "blue"]),
        ("api key", "purple elephant", ["purple", "elephant"]),
        ("-----BEGIN RSA PRIVATE KEY-----", "MIIabc", ["MIIabc"]),
        ("token", ": Zz9", ["Zz9"]),
        ("token ", "= Zz9", ["Zz9"]),
        ("Proxy-Authorization:", "\tZz9", ["Zz9"]),
    ],
)
def test_every_line_break_splits_neither_a_cue_nor_its_value(brk, head, tail, values):
    if head.startswith("-----BEGIN"):
        tail += "\n-----END RSA PRIVATE KEY-----"
    text = f"Opening words\n{head}{brk}{tail}\n\nSleeps after a call"
    for out in _clean_all(text):
        for value in values:
            assert value not in out, (text, out)
        assert find_leaks(out) == []
        assert "Opening words" in out and "Sleeps after a call" in out


def test_a_folded_header_over_three_lines_leaves_no_value():
    text = "Authorization:\n Basic\n  AAAAbbbbCCCC1111\n\nSleeps after a call"
    out = scrub(text)
    assert "AAAAbbbbCCCC1111" not in out and "Sleeps after a call" in out


def test_a_cue_with_a_value_resumes_after_a_blank_line():
    assert scrub("password: horse\nhidden\n\nSleeps after a call") == "[secret]\nSleeps after a call"


@pytest.mark.parametrize("brk", LINE_BREAKS, ids=BREAK_NAMES)
def test_only_lf_separates_input_lines(brk):
    out = scrub(f"Sleeps after{brk}Returns the value")
    if brk == "\n":
        assert out == "Sleeps after\nReturns the value"
    elif brk == "\r\n":
        assert "Sleeps" not in out and out.endswith("\nReturns the value")
    else:
        assert "Sleeps" not in out and "Returns" not in out


SENTINEL_FORMS = [
    ("Auth[x]orization: Basic Zz9", "Zz9"),
    ("Auth[secret]orization: Basic Zz9", "Zz9"),
    ("Auth[path]orization: Basic Zz9", "Zz9"),
    ("Auth[foo]orization: Basic Zz9", "Zz9"),
    ("Au[x]th[x]or[x]iz[x]ation: Basic Zz9", "Zz9"),
    ("pass[x]word: correct valid blue", "correct"),
    ("pass[email]word: correct valid blue", "valid"),
    ("p[x]a[x]s[x]s[x]w[x]o[x]r[x]d = correct valid blue", "blue"),
    ("bear[x]er correct valid blue", "valid"),
    ("tok[x]en: Zz9", "Zz9"),
    ("[x]password: correct valid blue", "correct"),
    ("Cook[x]ie: session=garden", "garden"),
    ("[Authorization]: Basic Zz9", "Zz9"),
    ("[[Auth]]orization: Basic Zz9", "Zz9"),
]


@pytest.mark.parametrize("text, value", SENTINEL_FORMS)
def test_a_mark_sentinel_in_the_input_never_splits_a_cue(text, value):
    for out in _clean_all("before " + text):
        assert value not in out, (text, out)
        assert find_leaks(out) == []


def test_a_mark_sentinel_in_the_input_never_splits_a_path_or_token_or_name():
    from graveyard_shift.allow import Allow

    allow = Allow(deny={"zorbaxq"}, private={"/work/zorbaxq"})
    forms = [
        ("see /home/[x]zorbaxq/docs now", "docs"),
        ("see /home/zo[x]rb[x]ax[x]q/docs now", "docs"),
        ("zo[x]rb[x]ax[x]q wrote it", "rb"),
        ("z[x]o[x]r[x]b[x]a[x]x[x]q wrote it", "rb"),
        ("key AK[x]IA[x]ABCD[x]EFGH[x]IJKL[x]MNOP", "ABCD"),
        ("key AKIA[x]ABCDEFGHIJKLMNOP", "ABCDEFGH"),
        ("see /home/[path]mark/docs", "docs"),
    ]
    for text, gone in forms:
        for out in _clean_all(text, allow):
            assert gone not in out, (text, out)
            assert "zorbaxq" not in out
            assert find_leaks(out, allow) == []


@pytest.mark.parametrize("mark", ["[x]", "[path]", "[secret]", "[email]", "[name]"])
def test_a_bracketed_input_word_is_withheld(mark):
    for word in (mark, f"({mark})", f"good{mark}day"):
        out = scrub(f"before\nsee {word} here")
        assert "before" in out and "good" not in out and "day" not in out
        if mark not in ("[x]", "[secret]"):
            assert mark not in out
        assert find_leaks(out) == []
    glued = scrub(f"see ab{mark}cd here")
    assert find_leaks(glued) == [] and f"ab{mark}cd" not in glued


LOOKALIKE_FORMS = [
    ("A\u057dthorization:Basic Zz9", "Zz9"),
    ("\u00e1uthorization:Basic Zz9", "Zz9"),
    ("b\u00e9arer correct valid", "valid"),
    ("P\u0251ssword\u00a0: correct valid blue", "correct"),
    ("Auth\u0585rization\u2236 Basic Zz9", "Zz9"),
    ("Auth\u0585rization\ufe55 Basic Zz9", "Zz9"),
    ("Auth\u0585rization\u003a\u2009Basic Zz9", "Zz9"),
    ("p\u00e4ssword=correct valid blue", "valid"),
    ("pa\u00dfword\uff1dcorrect valid blue", "correct"),
    ("T\u00f6ken\uff1a Zz9", "Zz9"),
    ('{"\\u0041uthorization": "Basic Zz9"}', "Zz9"),
    ('{\\"token\\": Zz9}', "Zz9"),
    ('{\\"password\\": \\"correct valid blue\\"}', "valid"),
    ('{"p\\x61ssword":"correct valid blue"}', "valid"),
    ("Authoriz\\u0061tion: Basic Zz9", "Zz9"),
    ("\\u0070assword: correct valid blue", "valid"),
    ("Auth\u0585rization\u00a0Basic Zz9", "Zz9"),
]


@pytest.mark.parametrize("text, value", LOOKALIKE_FORMS)
def test_lookalike_and_escaped_cues_leave_no_value(text, value):
    for out in _clean_all("before " + text + " after"):
        assert value not in out, (text, out)
        assert find_leaks(out) == []


@pytest.mark.parametrize("token", ["Ab12345Cd67890", "a1B2c3D4e5F6", "Zz9Yy8Xx7Ww6", "x1y2z3a4b5c6d7"])
def test_a_lone_long_mixed_token_becomes_a_mark(token):
    for out in _clean_all(f"Sleeps after {token} call"):
        assert token not in out and "[x]" in out, out
        assert find_leaks(out) == []


@pytest.mark.parametrize("text", ["AC-12", "r1 and r2", "py312 builds", "version 3.12.1"])
def test_ordinary_short_mixed_ids_are_kept(text):
    assert one_line(text) == text


@pytest.mark.parametrize("text", ["sc-rabbit-1", "retry_call2"])
def test_long_mixed_ids_are_removed_from_claims(text):
    assert one_line(text) == "[x]"


PREFIXED_PATHS = [
    "-/etc/hosts", "-/home/zorbaxq/docs", "_/home/zorbaxq/docs", "=/home/zorbaxq/docs", ":/home/zorbaxq/docs",
    "a/home/zorbaxq/docs", "server1:/home/zorbaxq/docs", "root=C:/Users/zorbaxq/docs", "x-/usr/local/bin/tool",
    "dir_/var/log/syslog", "--out=/srv/data/files", "1:/etc/hosts", "..:/etc/hosts",
    "root=\\\\fileserver\\share\\f.txt", "a-C:\\Users\\zorbaxq\\docs", "_~/zorbaxq/docs", "x$HOME/zorbaxq/docs",
]


@pytest.mark.parametrize("path", PREFIXED_PATHS)
def test_a_path_start_after_any_character_is_a_path(path):
    from graveyard_shift.allow import Allow

    allow = Allow(deny={"zorbaxq"}, private={"/work/zorbaxq"})
    for out in _clean_all(f"see {path} now", allow):
        for part in ("etc", "hosts", "zorbaxq", "docs", "fileserver", "syslog", "tool", "data"):
            assert part not in out, (path, out)
        assert "[" in out and find_leaks(out, allow) == []


def test_relative_paths_and_slash_phrases_are_still_kept():
    kept = "and/or 1/2 km/h src/app/core.py ./data AC-1"
    assert scrub(kept) == kept


def test_one_line_cuts_a_line_that_is_one_long_unbroken_run():
    out = one_line("Sleeps " + "a" * 5000 + " after")
    assert find_leaks(out) == []


def test_scrub_and_one_line_finish_fast_at_the_report_size_limit():
    from graveyard_shift.runner import MAX_REPORT_CHARS

    for unit in ("- ", '. "', "a: ", "x\n", "Authorization:\n", "\u2028", "[x]", "token\n:", "/a/", "-/"):
        text = (unit * (MAX_REPORT_CHARS // len(unit) + 1))[:MAX_REPORT_CHARS]
        for clean in (scrub, one_line):
            start = perf_counter()
            out = clean(text)
            assert perf_counter() - start < 2, (unit, clean.__name__)
            assert find_leaks(out) == []


def test_a_denylist_of_many_atoms_stays_fast():
    from graveyard_shift.allow import Allow

    atoms = {f"zq{n:06d}x" for n in range(20_000)}
    start = perf_counter()
    allow = Allow(deny=atoms)
    for _ in range(4000):
        allow.denied("successful")
        allow.denied_claim("Retries")
    assert perf_counter() - start < 2
    assert allow.denied("a zq000123x here") and not allow.denied("successful")


def test_five_rabbits_of_800_words_with_many_worktree_paths_parse_fast():
    from graveyard_shift.records import parse_record

    words = ("Sleeps after a successful call and returns the value " * 100).split()[:800]
    claim = " ".join(words)
    rabbits = [{"rabbit_id": f"r{n}", "promise_id": "AC-1", "patch_id": f"p{n}", "claim": claim, "status": "planted"} for n in range(5)]
    answers = [{"rabbit_id": f"r{n}", "gate": "examples", "answer": {"verdict": "ESCAPED"}} for n in range(5)]
    paths = ["/tmp/" + "/".join(f"zq{p:03d}{s:03d}x" for s in range(55)) for p in range(200)]
    raw = {"base_commit": "cd155f6d023c" + "0" * 28, "started_at": "2026-12-02T18:39:08+00:00",
           "rabbits": rabbits, "answers": answers, "worktree_paths": paths}
    start = perf_counter()
    view = parse_record(raw)
    assert perf_counter() - start < 2
    assert len(view.rabbits) == 5 and all(r.claim for r in view.rabbits)


_CUE_STARTS = ["Authorization:", "password:", "token:", "Bearer", "api key", "secret =", "Cookie:", "pass[x]word:",
               "Auth[secret]orization:", "\u00e1uthorization:", "{\\\"token\\\":", "X-Api-Key=", "Digest response="]


@settings(max_examples=150, deadline=None)
@given(
    cue=st.sampled_from(_CUE_STARTS),
    brk=st.sampled_from(LINE_BREAKS),
    pad=st.sampled_from(["", " ", "  ", "\t"]),
    tail=st.sampled_from(["", " Basic", " Bearer", " \"", " [x]"]),
)
def test_property_a_value_after_a_cue_never_survives_any_line_break(cue, brk, pad, tail):
    text = f"Sleeps after a call\n{cue}{tail}{brk}{pad}Qq7Zz9{brk}{pad}Qq7Yy8 done"
    for out in _clean_all(text):
        assert "Qq7Zz9" not in out, (text, out)
        assert find_leaks(out) == []
    assert "Sleeps after a call" in scrub(text)


_JUNK = ["[x]", "[", "]", "[path]", "\n", "\u2028", "\r", ":", "=", "\u2236", "\\u0041", "\\\"", "Zz9", "password", "token",
         "Authorization", "/home/", "-/", "_/", "a", "1", "x"]


@settings(max_examples=200, deadline=None)
@given(st.lists(st.sampled_from(_JUNK), max_size=30).map("".join))
def test_property_sentinels_breaks_and_escapes_never_leave_a_leak(text):
    out = scrub(text)
    assert find_leaks(out) == []
    assert find_leaks(scrub(out)) == []
    assert find_leaks(one_line(text)) == []
