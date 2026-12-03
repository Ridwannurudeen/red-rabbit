"""Example tests for redact.py and text.py (task 1.1)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from redrabbit.report.redact import PATTERNS, _redact_email, redact
from redrabbit.report.text import NumberLedger, h, pre

ZW = "\u200b"


@pytest.mark.parametrize(
    "fragment, expected_fragment",
    [("a.-", "a.-"), ("a.-@", "a.-@"), ("a.-@b.-", "a.-@b.-"), ("9", "9"),
     ("a@b.co1z@d.co", "<email><email>"), ("credits-plan", "")],
)
def test_long_email_like_text_is_scrubbed_in_under_a_second(fragment: str, expected_fragment: str) -> None:
    script = r"""
import sys
import re
from time import perf_counter
from redrabbit.report.redact import redact
fragment = sys.argv[1]
count = 200_000 // len(fragment)
text = fragment * count
if fragment == "credits-plan":
    text = "credits(1 of " + "9" * 200_000
expected = (re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "<email>", text)
            if fragment == "a@b.co1z@d.co" else text if fragment == "credits-plan" else sys.argv[2] * count)
started = perf_counter()
assert redact(text) == expected
print(perf_counter() - started)
"""
    result = subprocess.run(
        [sys.executable, "-c", script, fragment, expected_fragment],
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
    )
    assert float(result.stdout) < 1.0, result.stdout


@pytest.mark.parametrize(
    "text, expected",
    [
        (r"C:\Users\alice\AppData\Local\Temp\x", "<path>"),
        ("C:/Users/alice/x", "<path>"),
        (r"\\host\share\dir\f.txt", "<path>"),
        ("file:///C:/x", "<path>"),
        ("/opt/alice/project", "<path>"),
        ("/usr/bin/env", "<path>"),
        ("/home/x/y", "<path>"),
        ("/Users/x", "<path>"),
        ("~/x", "<path>"),
        ("~bob/x", "<path>"),
        ("mail alice@example.com now", "mail <email> now"),
        ("Credits (32.50 of 50 covered in plan)", "<credits>"),
        ("CREDITS  (1 OF 2)", "<credits>"),
        ("CREDITS (1 of 2)", "<credits>"),
        ("0.49/4000 credits used", "<credits>"),
        ("3 Credits Used", "<credits>"),
        ("see /opt/alice/project here", "see <path> here"),
        ("path=/usr/bin/env", "path=<path>"),
    ],
)
def test_private_text_is_replaced(text: str, expected: str) -> None:
    assert redact(text) == expected


def test_urls_and_javascript_are_defused() -> None:
    assert redact("https://a.b/c") == f"https:/{ZW}/a.b/c"
    assert redact("HTTP://a.b") == f"HTTP:/{ZW}/a.b"
    assert redact("javascript:alert(1)") == f"javascript{ZW}:alert(1)"


def test_defused_url_is_not_read_as_a_path() -> None:
    once = redact("go https://a.b/c/d now")
    assert "<path>" not in once
    assert once == f"go https:/{ZW}/a.b/c/d now"
    assert redact(once) == once


@pytest.mark.parametrize(
    "text",
    [
        "the http protocol",
        "nohttp and xhttps words",
        "xa:\\b is not a drive",
        "credits",
        "Credits are earned",
        "plain text with no path or address",
        "a/b and 1/2 and and/or",
        "",
    ],
)
def test_negatives_stay_unchanged(text: str) -> None:
    assert redact(text) == text


def test_drive_pattern_needs_no_letter_before_it() -> None:
    drive = next(p for p in PATTERNS if p.name == "win_drive")
    assert drive.regex.search("xa:/b") is None
    assert drive.regex.search("a:/b") is not None


def test_pattern_order_and_names() -> None:
    assert [p.name for p in PATTERNS] == [
        "file_url", "win_drive", "unc", "posix_abs", "tilde", "email",
        "credits_plan", "credits_ratio_used", "credits_used", "credits_of",
        "credits_colon", "url", "js",
    ]


def test_redact_is_idempotent_on_examples() -> None:
    for text in ("file:///C:/x", "/usr/bin/env", "a@b.co", "3 credits used",
                 "https://a.b/c", "javascript:x", r"\\h\s\f"):
        once = redact(text)
        assert redact(once) == once


def test_h_redacts_then_escapes() -> None:
    assert h("<b> /usr/bin/env") == "&lt;b&gt; &lt;path&gt;"
    assert h("a & b") == "a &amp; b"
    assert h("x <script>") == "x &lt;script&gt;"


def test_pre_wraps_escaped_text() -> None:
    assert pre("a<b") == '<pre class="rr-pre">a&lt;b</pre>'
    assert pre("x", "c") == '<pre class="c">x</pre>'


def test_number_ledger_records_counts() -> None:
    ledger = NumberLedger()
    assert ledger.count(3, "rows") == "3"
    assert ledger.count(0, "cols") == "0"
    assert ledger.entries() == ((3, "rows"), (0, "cols"))


# ---------------------------------------------------------------------------
# Review fixes: idempotence across patterns, credit ratios, quoted paths
# ---------------------------------------------------------------------------


def test_credit_figure_followed_by_a_tilde_path_is_idempotent() -> None:
    once = redact("3 credits used~/x")
    assert once == "<credits><path>"
    assert redact(once) == once


@pytest.mark.parametrize(
    "text",
    [
        "0.49 /4000 credits used",
        "0.49 / 4000 credits used",
        "0.49/ 4000 CREDITS  USED",
        "0.49\t/4000\tCredits\tUsed",
        "0.49\n/4000 credits used",
        "1 /2 credit used",
    ],
)
def test_credit_ratio_with_space_before_the_slash_is_one_token(text: str) -> None:
    assert redact(text) == "<credits>"
    assert redact(redact(text)) == redact(text)


def test_credit_ratio_keeps_the_surrounding_text() -> None:
    assert redact("used 0.49 /4000 credits used today") == "used <credits> today"


def test_number_before_a_real_path_is_still_a_path() -> None:
    assert redact("3 /opt/alice/x") == "3 <path>"
    assert redact("3 /4000/x credits used") == "3 <path> credits used"


@pytest.mark.parametrize("quote", ['"', "'"])
@pytest.mark.parametrize(
    "path",
    [
        r"C:\Users\Jane Person\notes.txt",
        "C:/Users/Jane Person/notes.txt",
        r"c:\Documents and Settings\Jane Person\My Documents\a b.txt",
        "/Users/Jane Person/notes.txt",
        "/home/Jane Person/Desktop/a b.txt",
        "/Users/Jane Person",
        r"\\host\share\Jane Person\notes.txt",
        "~/Jane Person/notes.txt",
    ],
)
def test_quoted_path_with_spaces_is_one_token(quote: str, path: str) -> None:
    text = f"open {quote}{path}{quote} now"
    once = redact(text)
    assert once == f"open {quote}<path>{quote} now"
    assert "Person" not in once and "notes" not in once
    assert redact(once) == once


def test_two_quoted_paths_in_one_text_stay_separate() -> None:
    text = r'copy "C:\Users\Jane Person\a b.txt" to ' + "'/home/Jane Person/c d.txt' ok"
    assert redact(text) == "copy \"<path>\" to '<path>' ok"


def test_single_quoted_path_may_hold_an_apostrophe() -> None:
    assert redact("open 'C:\\Users\\O'Brien\\notes.txt' now") == "open '<path>' now"
    assert redact("open '/Users/O'Brien/a b.txt' now") == "open '<path>' now"


def test_unclosed_quote_still_redacts_the_unquoted_part() -> None:
    once = redact('open "C:\\Users\\Jane Person\\notes.txt')
    assert "Users" not in once and once.startswith('open "<path>')
    assert redact(once) == once


def test_quoted_text_that_is_not_a_path_is_unchanged() -> None:
    for text in ('say "a/b" and "1/2"', "say 'and/or' now", 'a "/ " b', "'/'", '"/"', "`/`", "--base-url '/'"):
        assert redact(text) == text


def test_a_letter_before_a_drive_like_text_is_not_read_by_the_drive_matcher() -> None:
    # Task 1.1 negative: only the win_drive matcher must not read an embedded drive.
    drive = next(p for p in PATTERNS if p.name == "win_drive")
    for text in ("xa:/b", "xa:\\b", "x1:/b", "see xa:/b here"):
        assert drive.regex.search(text) is None


@pytest.mark.parametrize(
    "text, expected",
    [
        ("xa:/b", "xa:<path>"),
        ("cwd:/tmp", "cwd:<path>"),
        ("source:/home", "source:<path>"),
        ("work:/Reports", "work:<path>"),
        ("see xa:/b here", "see xa:<path> here"),
        ("cwd:/home/alice", "cwd:<path>"),
        ("error:/usr/bin/env", "error:<path>"),
        (" :/opt/x", " :<path>"),
        ("(/opt/x", "(<path>"),
    ],
)
def test_posix_path_after_a_colon_needs_one_segment(text: str, expected: str) -> None:
    posix = next(p for p in PATTERNS if p.name == "posix_abs")
    assert posix.regex.search(text) is not None
    assert redact(text) == expected
    assert redact(expected) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Credits (Acknowledgements)",
        "Credits (see below)",
        "credits (1 of)",
        "Credits ()",
        "Credits (x of 2)",
    ],
)
def test_credits_without_a_numeric_plan_form_stay_text(text: str) -> None:
    assert redact(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "Credits (1 of 2)",
        "CREDITS  (1 OF 2)",
        "credits(1 of 2)",
        "Credits (  32.50 of 50 covered in plan)",
        "Credits\t(\n1\tof\n2.5 left)",
    ],
)
def test_credits_numeric_plan_forms_are_redacted(text: str) -> None:
    assert redact(text) == "<credits>"


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): every bracket, every quote and the backtick open a path
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("<b>/opt/x", "<b><path>"),  # free-form claim with markup: the path after '>' is read
        ("`/opt/x`", "`<path>`"),  # an inline code span: the path right after the backtick
        ("run `/home/alice/x` now", "run `<path>` now"),
        ("f(a)/home/alice", "f(a)<path>"),
        ("[a]/home/alice", "[a]<path>"),
        ("{a}/home/alice", "{a}<path>"),
        ("a>/home/alice", "a><path>"),
        ("a</home/alice/x", "a<<path>"),
        ("</home/alice>", "<<path>>"),
        ("<b>/opt/x</b>", "<b><path></b>"),
        ("`C:\\Users\\alice\\x`", "`<path>`"),
        ("`~/x` and `\\\\host\\share\\x`", "`<path>` and `<path>`"),
    ],
)
def test_a_bracket_a_quote_or_a_backtick_before_a_slash_opens_a_path(text: str, expected: str) -> None:
    assert any(p.regex.search(text) for p in PATTERNS if p.name not in ("url", "js")), text
    assert redact(text) == expected
    assert redact(expected) == expected


@pytest.mark.parametrize(
    "path",
    [r"C:\Users\Jane Person\notes.txt", "/home/Jane Person/a b.txt", "~/Jane Person/x", r"\\host\share\Jane Person"],
)
def test_a_path_with_spaces_inside_backticks_is_one_token(path: str) -> None:
    once = redact(f"open `{path}` now")
    assert once == "open `<path>` now"
    assert "Person" not in once and redact(once) == once


@pytest.mark.parametrize("text", ["<b>x</b>", "</div>", "a</ns:tag> b", "x </p >", "<br/>", "<br />", "1 failed <b>x</b>"])
def test_an_html_closing_tag_is_not_read_as_a_path(text: str) -> None:
    assert redact(text) == text


def test_the_new_delimiters_keep_the_credit_ratio_the_url_defusing_and_the_drive_rule() -> None:
    assert redact("(0.49/4000 credits used)") == "(<credits>)"
    assert redact("<a>https://a.b/c") == f"<a>https:/{ZW}/a.b/c"
    assert redact("`https://a.b/c`") == f"`https:/{ZW}/a.b/c`"
    drive = next(p for p in PATTERNS if p.name == "win_drive")
    assert drive.regex.search("`xa:/b`") is None  # a letter before the drive still blocks the matcher
    assert redact("`xa:/b`") == "`xa:<path>`"
    for text in ("a/b and 1/2 and and/or", "say (a)b and [x]y", "a < b > c", "`code`"):
        assert redact(text) == text


def test_redaction_has_no_pass_limit() -> None:
    import inspect

    from redrabbit.report import redact as module

    source = inspect.getsource(module)
    assert "_MAX_PASSES" not in source
    assert "RuntimeError" not in source


# ---------------------------------------------------------------------------
# Final fix: a path inside a matching pair of typographic quotation marks is one token
# ---------------------------------------------------------------------------

# The matching pairs that the typography of the languages in use writes with the marks that
# Requirement 15.1 names (opening, closing).
TYPOGRAPHIC_PAIRS = [
    ("\u201c", "\u201d"),  # “…” English
    ("\u201e", "\u201c"),  # „…“ German
    ("\u201e", "\u201d"),  # „…” Polish, Hungarian
    ("\u201d", "\u201d"),  # ”…” Swedish, Finnish
    ("\u201f", "\u201d"),  # ‟…”
    ("\u2018", "\u2019"),  # ‘…’ English
    ("\u201a", "\u2018"),  # ‚…‘ German
    ("\u201a", "\u2019"),  # ‚…’ Polish
    ("\u2019", "\u2019"),  # ’…’ Swedish
    ("\u201b", "\u2019"),  # ‛…’
    ("\u00ab", "\u00bb"),  # «…» French
    ("\u00bb", "\u00ab"),  # »…« German
    ("\u00bb", "\u00bb"),  # »…» Swedish
    ("\u2039", "\u203a"),  # ‹…› French
    ("\u203a", "\u2039"),  # ›…‹ German
]
SPACED_PATHS = [
    "/home/Jane Person/private.txt",  # posix_abs
    r"C:\Users\Jane Person\private.txt",  # win_drive
    "C:/Users/Jane Person/private.txt",  # win_drive
    r"\\host\share\Jane Person\private.txt",  # unc
    "~/Jane Person/private.txt",  # tilde
    "~jane/Jane Person/private.txt",  # tilde
    "file:///C:/Users/Jane Person/private.txt",  # file_url
]


def _pair_id(pair: tuple[str, str]) -> str:
    return pair[0].encode("unicode_escape").decode() + "-" + pair[1].encode("unicode_escape").decode()


@pytest.mark.parametrize("pair", TYPOGRAPHIC_PAIRS, ids=_pair_id)
@pytest.mark.parametrize("path", SPACED_PATHS)
def test_a_spaced_path_inside_a_typographic_pair_is_one_token(pair: tuple[str, str], path: str) -> None:
    opening, closing = pair
    once = redact(f"open {opening}{path}{closing} now")
    assert once == f"open {opening}<path>{closing} now"
    assert "Person" not in once and "private" not in once
    assert redact(once) == once


def test_the_two_reported_leaks_are_closed() -> None:
    assert redact("open \u201c/home/Jane Person/private.txt\u201d now") == "open \u201c<path>\u201d now"
    assert redact("open \u2018C:\\Users\\Jane Person\\private.txt\u2019 now") == "open \u2018<path>\u2019 now"


@pytest.mark.parametrize("space", [" ", "\u00a0", "\u202f"])
@pytest.mark.parametrize("pair", [("\u00ab", "\u00bb"), ("\u2039", "\u203a")], ids=_pair_id)
def test_a_guillemet_pair_may_hold_one_space_inside(space: str, pair: tuple[str, str]) -> None:
    opening, closing = pair
    text = f"voir {opening}{space}C:\\Users\\Jean Dupont\\notes.txt{space}{closing} ici"
    assert redact(text) == f"voir {opening}{space}<path>{space}{closing} ici"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("\u201c/home/a b\u201d and \u201c/home/c d\u201d", "\u201c<path>\u201d and \u201c<path>\u201d"),
        ("\u2018/home/a b\u2019 and \u2018/home/c d\u2019", "\u2018<path>\u2019 and \u2018<path>\u2019"),
        ("\u201e/home/a b\u201d und \u201cc\u201d", "\u201e<path>\u201d und \u201cc\u201d"),
        ("\u00ab/home/a b\u00bb et \u00ab/home/c d\u00bb", "\u00ab<path>\u00bb et \u00ab<path>\u00bb"),
        ("\u201c/home/a b\u201d \u2018~/c d\u2019", "\u201c<path>\u201d \u2018<path>\u2019"),
    ],
)
def test_adjacent_quoted_paths_stay_separate(text: str, expected: str) -> None:
    assert redact(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("open \u2018/Users/O\u2019Brien/a b.txt\u2019 now", "open \u2018<path>\u2019 now"),
        ("open \u2018C:\\Users\\O'Brien\\a b.txt\u2019 now", "open \u2018<path>\u2019 now"),
        ("open \u2019/home/Jane\u2019s notes/x\u2019 now", "open \u2019<path>\u2019 now"),
    ],
)
def test_an_apostrophe_inside_a_single_typographic_pair_does_not_close_it(text: str, expected: str) -> None:
    assert redact(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "say \u201chello world\u201d now",
        "say \u201cand/or\u201d now",
        "say \u201c/\u201d now",
        "say \u2018/\u2019 now",
        "say \u00ab / \u00bb now",
        "say \u201ca / b\u201d now",
        "it\u2019s \u2018fine\u2019, \u00abbonjour\u00bb, \u201ehallo\u201c",
        "don\u2019t \u201cquote\u201d me",
    ],
)
def test_ordinary_quoted_prose_stays_unchanged(text: str) -> None:
    assert redact(text) == text


def test_the_typographic_pairs_keep_the_other_rules() -> None:
    drive = next(p for p in PATTERNS if p.name == "win_drive")
    assert drive.regex.search("\u201cxa:/b\u201d") is None  # a letter before the drive still blocks it
    # One segment after a colon is a path (Requirement 15.1). The path does not start right after
    # the opening mark, so the unquoted rule reads it, and that rule ends a path at white space only.
    for text, head, secret in (("\u201cxa:/b\u201d", "\u201cxa:<path>", "/b"), ("\u201ccwd:/tmp\u201d", "\u201ccwd:<path>", "tmp")):
        once = redact(text)
        assert once.startswith(head) and secret not in once and redact(once) == once
    assert redact("\u201chttps://a.b/c d\u201d") == f"\u201chttps:/{ZW}/a.b/c d\u201d"
    assert redact("\u201c3 credits used\u201d") == "\u201c<credits>\u201d"
    assert redact("\u201c0.49/4000 credits used\u201d") == "\u201c<credits>\u201d"
    assert redact("\u201ca@b.co\u201d") == "\u201c<email>\u201d"
    unclosed = redact("open \u201c/home/Jane Person/private.txt now")  # no closing mark: the unquoted rule
    assert unclosed.startswith("open \u201c<path>") and "Jane" not in unclosed and redact(unclosed) == unclosed


def test_h_shows_the_quotation_marks_and_one_path_token() -> None:
    assert h("open \u201c/home/Jane Person/private.txt\u201d now") == "open \u201c&lt;path&gt;\u201d now"
    assert h("open \u2018C:\\Users\\Jane Person\\private.txt\u2019 now") == "open \u2018&lt;path&gt;\u2019 now"

# ---------------------------------------------------------------------------
# Property 3
# ---------------------------------------------------------------------------

import re  # noqa: E402

from hypothesis import given, settings, strategies as st  # noqa: E402

from _report_strategies import (  # noqa: E402
    ALPHABET_FRAGMENTS,
    PATH_FRAGMENTS,
    PRIVATE_FRAGMENTS,
    hostile_text,
)

_NAMED_PATTERNS = tuple(
    p for p in PATTERNS if p.name not in ("url", "js")
)
_PLAIN_TEXT = st.text("abcxyz ,.", max_size=12)
_EMAIL_TEXT = st.text("abcXYZ019._%+-@ !", max_size=100)
_WHOLE_ALPHABET = st.one_of(
    hostile_text(max_size=200),
    st.text(max_size=60),
    st.lists(st.sampled_from(ALPHABET_FRAGMENTS), max_size=8).map(" ".join),
)


@settings(max_examples=200, deadline=None)
@given(text=_EMAIL_TEXT)
def test_email_scrub_preserves_the_existing_replacement(text: str) -> None:
    expected = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "<email>", text)
    assert _redact_email(text) == expected


@settings(max_examples=200, deadline=None)
@given(text=st.lists(st.sampled_from(
    ["0", "99", "1.2", " ", "/", "credits", "used", "of", "x", "1", "2", "\t"],
), max_size=12).map("".join))
def test_credit_patterns_preserve_the_existing_replacement(text: str) -> None:
    for pattern in PATTERNS:
        if pattern.name in ("credits_plan", "credits_ratio_used", "credits_used", "credits_of"):
            original = re.compile(pattern.regex.pattern.replace(r"(?<!\d)", "", 1).replace("++", "+"))
            assert pattern.regex.sub(pattern.replacement, text) == original.sub(pattern.replacement, text)


@pytest.mark.parametrize(
    "text", ["a@b.co1z@d.co", "a@b.co-x@y.zz", "a@b.co_x@y.zz",
             "a@b.co+x@y.zz", "a@b.co@x@y.zz", "a@b.co@d.co"],
)
def test_adjacent_emails_keep_the_existing_replacement(text: str) -> None:
    expected = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "<email>", text)
    assert _redact_email(text) == expected
    assert redact(text) == expected


# Feature: report, Property 3: Redaction is idempotent and removes what it names
@settings(max_examples=100, deadline=None)
@given(s=_WHOLE_ALPHABET)
def test_property_redaction_is_idempotent_and_removes_what_it_names(s: str) -> None:
    """**Validates: Requirements 15.1, 15.2, 15.3, 15.4, 15.10**"""
    once = redact(s)
    assert redact(once) == once
    for pattern in _NAMED_PATTERNS:
        assert pattern.regex.search(once) is None, (pattern.name, s, once)
    assert re.search(r"(?i)https?://", once) is None
    assert re.search(r"(?i)javascript:", once) is None
    if all(p.regex.search(s) is None for p in PATTERNS):
        assert once == s


# Feature: report, Property 3: Redaction is idempotent and removes what it names
@settings(max_examples=100, deadline=None)
@given(
    before=_PLAIN_TEXT,
    after=_PLAIN_TEXT,
    kind=st.sampled_from(["path", "email", "credits"]),
    data=st.data(),
)
def test_property_inserted_private_text_becomes_its_token(
    before: str, after: str, kind: str, data: st.DataObject
) -> None:
    """**Validates: Requirements 15.1, 15.2, 15.3, 15.4, 15.10**"""
    if kind == "path":
        fragment = data.draw(st.sampled_from([f for f in PATH_FRAGMENTS if f != "C:"]))
        token = "<path>"
    elif kind == "email":
        fragment = data.draw(st.sampled_from(["a@b.co", "alice@example.com"]))
        token = "<email>"
    else:
        fragment = data.draw(
            st.sampled_from([f for f in PRIVATE_FRAGMENTS if "@" not in f])
        )
        token = "<credits>"
    text = f"{before} {fragment} {after}"
    assert redact(text) == f"{before} {token} {after}"

_NAME_WORD = st.text("abcdefghijklmnopqrstuvwxyzJP", min_size=1, max_size=6)
_FAMILY_PREFIXES = ("/home/", "C:\\Users\\", "\\\\host\\share\\", "~/", "file:///C:/Users/")


@st.composite
def _spaced_name(draw) -> str:
    """Words joined by spaces; an apostrophe only inside a word, where a letter follows it."""
    words = draw(st.lists(_NAME_WORD, min_size=2, max_size=4))
    if draw(st.booleans()):
        k = draw(st.integers(0, len(words) - 1))
        words[k] = words[k][:1] + draw(st.sampled_from(["'", "\u2019"])) + "x" + words[k][1:]
    return " ".join(words)


# Feature: report, Property 3: Redaction is idempotent and removes what it names
@settings(max_examples=100, deadline=None)
@given(
    before=_PLAIN_TEXT,
    after=_PLAIN_TEXT,
    pair=st.sampled_from(TYPOGRAPHIC_PAIRS),
    prefix=st.sampled_from(_FAMILY_PREFIXES),
    name=_spaced_name(),
)
def test_property_a_typographic_pair_keeps_its_marks_around_one_path_token(before, after, pair, prefix, name):
    """**Validates: Requirements 15.1, 15.4**"""
    opening, closing = pair
    text = f"{before} {opening}{prefix}{name}{closing} {after}"
    once = redact(text)
    assert once == f"{before} {opening}<path>{closing} {after}", (text, once)
    assert redact(once) == once
