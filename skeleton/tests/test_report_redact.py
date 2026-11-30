"""Example tests for redact.py and text.py (task 1.1)."""

from __future__ import annotations

import json
import unicodedata

import pytest

from redrabbit.report.redact import CONTROL_REPLACEMENTS, INVISIBLE_FORMATS, PATTERNS, redact
from redrabbit.report.text import NumberLedger, h, pre

ZW = "\u200b"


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
        "file_url", "win_drive", "unc", "win_root", "posix_abs", "tilde", "email",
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
@pytest.mark.parametrize("pair", [("\u00ab", "\u00bb"), ("\u00bb", "\u00ab"), ("\u00bb", "\u00bb"),
                                  ("\u2039", "\u203a"), ("\u203a", "\u2039")], ids=_pair_id)
@pytest.mark.parametrize("path", SPACED_PATHS)
def test_a_guillemet_pair_may_hold_one_space_inside(space: str, pair: tuple[str, str], path: str) -> None:
    opening, closing = pair
    text = f"voir {opening}{space}{path}{space}{closing} ici"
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
_WHOLE_ALPHABET = st.one_of(
    hostile_text(max_size=200),
    st.text(max_size=60),
    st.lists(st.sampled_from(ALPHABET_FRAGMENTS), max_size=8).map(" ".join),
)


# Feature: report, Property 3: Redaction is idempotent and removes what it names
@settings(max_examples=100, deadline=None)
@given(s=_WHOLE_ALPHABET)
def test_property_redaction_is_idempotent_and_removes_what_it_names(s: str) -> None:
    """**Validates: Requirements 15.1, 15.2, 15.3, 15.4, 15.10**"""
    once = redact(s)
    assert redact(once) == once
    for pattern in _NAMED_PATTERNS:
        for value in (once, once.translate(INVISIBLE_FORMATS), once.translate(CONTROL_REPLACEMENTS),
                      once.translate(INVISIBLE_FORMATS).translate(CONTROL_REPLACEMENTS)):
            assert pattern.regex.search(value) is None, (pattern.name, s, once)
    assert re.search(r"(?i)https?://", once) is None
    assert re.search(r"(?i)javascript:", once) is None
    forms = (s, s.translate(INVISIBLE_FORMATS), s.translate(CONTROL_REPLACEMENTS),
             s.translate(INVISIBLE_FORMATS).translate(CONTROL_REPLACEMENTS))
    if all(p.regex.search(value) is None for value in forms for p in PATTERNS):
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


# Round 4: quoted families must survive as a whole until their first replacement.
@pytest.mark.parametrize("path", [
    r"\\?\C:\Users\Alice Person\secret.txt",
    r"\\.\C:\Users\Alice Person\secret.txt",
    "//?/C:/Users/Alice Person/secret.txt",
    "//./C:/Users/Alice Person/secret.txt",
    "https:///home/C:/Users/Alice Person/secret.txt",
    "/mnt/C:/Users/Alice Person/secret.txt",
    "~/C:/Users/Alice Person/secret.txt",
    r"C:\Users\Alice Person\foo file:///x",
    "~/a=/b/Alice Person/secret.txt",
    "file:/home/Alice Person/secret.txt",
    r"file:C:\Users\Alice Person\secret.txt",
])
def test_review_quoted_families_are_redacted_before_any_inner_path(path: str) -> None:
    value = '"' + path + '"'
    assert redact(value) == '"<path>"'
    assert h(value) == '&quot;&lt;path&gt;&quot;'


@pytest.mark.parametrize("value", [
    r"\\host/share/alice/secret.txt",
    "C:/Users/*/alice/secret.txt",
    r"C:\Users\*\alice\secret.txt",
    "C:/Users/alice?bob/secret.txt",
    "/\u200bhome/alice/secret.txt",
    "x\u200b/home/alice/secret.txt",
    "https://\u200b/home/alice/secret.txt",
    "/\u200b\x0chome/alice/secret.txt",
    "/\u2060\x0chome/alice/secret.txt",
    "https://\u200b/\x0chome/alice/secret.txt",
    "https:/\u200b//\u200b\x0chome/alice/secret.txt",
])
def test_review_path_boundaries_hide_the_complete_suffix(value: str) -> None:
    from html import unescape

    from redrabbit import maphtml
    from redrabbit.report import scan
    if not any(ch.isspace() for ch in value):
        assert "secret.txt" not in redact(value)
    assert "alice" not in h(value)
    assert any(v.construct in {"unc", "win_drive", "posix_abs"} for v in scan.violations({"x.json": json.dumps(unescape(maphtml.esc(value))).encode()}))
    assert scan.violations({"x.html": ("<p>" + h(value) + "</p>").encode()}) == []


def test_raw_format_boundaries_are_protected_before_normalization_deletes_them() -> None:
    from redrabbit.report.text import _normalise

    value = "x\u200b/home/alice/secret.txt"
    assert _normalise(value) == "x/home/alice/secret.txt"
    assert h(value) == "x&lt;path&gt;"


@pytest.mark.parametrize("scheme", ["https", "http", "HTTPS"])
@pytest.mark.parametrize("slashes", [3, 4])
@pytest.mark.parametrize("control", ["\t", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x1f", "\x85"])
def test_review_normalization_cannot_turn_a_defused_address_into_a_private_path(scheme: str, slashes: int, control: str) -> None:
    from redrabbit.report import scan

    value = scheme + ":" + "/" * slashes + control + "home/alice/private.json"
    rendered = h(value)
    assert "alice" not in rendered and "private.json" not in rendered
    assert scan.violations({"x.html": ("<p>" + rendered + "</p>").encode()}) == []


@pytest.mark.parametrize("value", [
    '"https:///\x0chome/Alice Person/private.json"',
    '"https://\x0cAlice Person/private.json"',
])
def test_review_quoted_http_controls_do_not_leave_a_private_suffix(value: str) -> None:
    assert "Person" not in h(value) and "private.json" not in h(value)


@pytest.mark.parametrize("value", [
    "https:/\u200b//\ufffdhome/alice/private.json",
    '"https:/\u200b//\ufffdhome/Alice Person/private.json"',
    '"https:/\u200b/\ufffdAlice Person/private.json"',
    '"https:/\u200b/\x0cAlice Person/private.json"',
    '"https:/\u200b//\x0chome/Alice Person/private.json"',
    '"https:/\u200b//\thome/Alice Person/private.json"',
])
def test_review_already_defused_private_paths_are_scanned_and_redacted(value: str) -> None:
    from redrabbit.report import scan

    assert any(v.construct == "posix_abs" for v in scan.violations({"x.json": json.dumps(value).encode()}))
    assert "private.json" not in redact(value)
    assert "private.json" not in h(value)


@pytest.mark.parametrize("value", [
    "https:///\x0chome/alice/private.json",
    '"https:///\x0chome/Alice Person/private.json"',
    '"https://\x0cAlice Person/private.json"',
    '"\\\\?\\C:\\Users\\Alice Person\\secret.txt"',
    '"\\\\.\\C:\\Users\\Alice Person\\secret.txt"',
    '"//?/C:/Users/Alice Person/secret.txt"',
    '"//./C:/Users/Alice Person/secret.txt"',
    '"https:///home/C:/Users/Alice Person/secret.txt"',
    '"/mnt/C:/Users/Alice Person/secret.txt"',
    '"~/C:/Users/Alice Person/secret.txt"',
])
def test_review_private_paths_are_hidden_in_every_built_output(value: str) -> None:
    from _report_site import drill_source, golden_drill_dict
    from redrabbit.report import build, scan
    from redrabbit.report.plan import SitePlan

    record = golden_drill_dict()
    record["criteria"][0]["text"] = value
    record["rabbits"][0]["claim"] = value
    record["answers"][0]["answer"]["reason"] = value
    source = drill_source(record, location=value, name=value)
    files = build.build_site(SitePlan(title=value, drills=(source,)))
    for name, data in files.files.items():
        assert b"private.json" not in data and b"secret.txt" not in data, name
        assert b"Person" not in data and b"alice" not in data, name
    assert scan.violations(files.files) == []


@pytest.mark.parametrize("format_char", [chr(code) for code in INVISIBLE_FORMATS if unicodedata.category(chr(code)) == "Cf"])
def test_every_invisible_format_character_before_a_slash_is_a_scanned_path_boundary(format_char: str) -> None:
    from redrabbit.report import scan

    value = "x" + format_char + "/home/alice/secret.txt"
    assert redact(value) == "x" + format_char + "<path>"
    assert any(v.construct == "posix_abs" for v in scan.violations({"x.json": json.dumps(value).encode()}))


def test_commonmark_code_padding_keeps_the_complete_path_quoted() -> None:
    assert redact("`` /home/Alice Person/private.txt ``") == "`` <path> ``"


@pytest.mark.parametrize("value", [r"\/host\share\alice\secret.txt", r"/\host/share/alice/secret.txt"])
def test_mixed_unc_leading_separators_hide_the_complete_path(value: str) -> None:
    assert redact(value) == "<path>"


# ---------------------------------------------------------------------------
# Round 6, finding 1: the Default_Ignorable_Code_Point table.
# ---------------------------------------------------------------------------

_KNOWN_MEMBERS = (
    [0x00AD, 0x034F, 0x061C, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFEFF, 0xFFA0]
    + list(range(0x180B, 0x1810))
    + list(range(0x200B, 0x2010))
    + list(range(0x202A, 0x202F))
    + list(range(0x2060, 0x2065))   # U+2065 is unassigned, not a format character
    + list(range(0x2066, 0x2070))
    + list(range(0xFE00, 0xFE10))
    + list(range(0x1D173, 0x1D17B))
    + list(range(0xE0000, 0xE1000))
)

_KNOWN_NON_MEMBERS = [0x20, 0x00A0, 0x41, 0x61, 0x30, 0x5F]


def test_default_ignorable_table_holds_the_documented_members() -> None:
    from redrabbit.report._di import DEFAULT_IGNORABLE

    for code in _KNOWN_MEMBERS:
        assert code in DEFAULT_IGNORABLE, hex(code)
    for code in _KNOWN_NON_MEMBERS:
        assert code not in DEFAULT_IGNORABLE, hex(code)
    # The eleven visible Prepended_Concatenation_Mark characters are kept out.
    for code in (0x0600, 0x0601, 0x0602, 0x0603, 0x0604, 0x0605, 0x06DD, 0x070F, 0x08E2, 0x110BD, 0x110CD):
        assert code not in DEFAULT_IGNORABLE, hex(code)


# Six families x the five invisible characters the review named. Each invisible character
# must neither hide a private pattern nor survive into the published text, and the scan must
# still name the pattern.
_DI_MATRIX_CHARS = ("\u034f", "\ufe0f", "\U000e0100", "\u3164", "\u200b")

_DI_MATRIX_CASES = (
    ("email", "zqx|@example.com", "<email>", "email"),
    ("win_drive", "C:|\\Users\\zqx\\drill.json", "<path>", "win_drive"),
    ("unc", "\\\\nas\\share\\|zqx\\drill.json", "<path>", "unc"),
    ("tilde", "~|\\zqx\\drill.json", "<path>", "tilde"),
    ("posix_abs", "/home/zq|x/drill.json", "<path>", "posix_abs"),
    ("credits_used", "5| credits used", "<credits>", "credits_used"),
)


@pytest.mark.parametrize("family,template,expected,construct", _DI_MATRIX_CASES)
@pytest.mark.parametrize("char", _DI_MATRIX_CHARS, ids=lambda c: format(ord(c), "X"))
def test_invisible_character_matrix_hides_every_family_and_is_scanned(family, template, expected, construct, char):
    from redrabbit.report import scan

    value = template.replace("|", char)
    assert redact(value) == expected, (family, value)
    assert scan.Violation("x.json", construct) in scan.violations({"x.json": json.dumps(value).encode()})
    # The character is dropped from the rendered text, not left as a hidden byte.
    assert char not in h(value)


# ---------------------------------------------------------------------------
# Round 6 findings 2, 3, 4, 5, 6, 7.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mark", ["\u3001", "\u3002", "\u2014", "\u2013", "\u2026", "\u2022", "\u2192",
                                  "\u00b7", "\u00a7", "\u00b0", "\u00bf", "\u00a1", "\u300a", "\uff1a", "\uff0c"])
@pytest.mark.parametrize("path", ["/home/zqx/x", "~/zqx/x"])
def test_unicode_punctuation_or_symbol_before_a_path_is_a_boundary(mark, path):
    value = "x" + mark + path
    assert redact(value) == "x" + mark + "<path>"
    assert "zqx" not in h(value)


@pytest.mark.parametrize("text,expected", [
    ("\u6253\u5f00/home/zqx/a.txt", "\u6253\u5f00<path>"),
    ("\u6587\u4ef6~/zqx/x", "\u6587\u4ef6<path>"),
    ("\u00e9~/zqx", "\u00e9<path>"),
])
def test_cjk_kana_hangul_or_accent_before_a_tilde_is_a_boundary(text, expected):
    assert redact(text) == expected


@pytest.mark.parametrize("text", ["a/home/zqx/x", "1/home/x", "x~/zqx"])
def test_ascii_alnum_before_a_path_stays_prose(text):
    assert redact(text) == text


@pytest.mark.parametrize("opening,closing", [("\u300c", "\u300d"), ("\u300e", "\u300f"), ("\uff02", "\uff02")])
def test_cjk_corner_brackets_and_fullwidth_quote_keep_a_spaced_path_whole(opening, closing):
    assert h(opening + "/home/Al ice/zqx" + closing) == opening + "&lt;path&gt;" + closing


@pytest.mark.parametrize("text", [
    r"C:\Users\John Zqxsmith\proj\test_a.py:12: AssertionError",
    r"(C:\Users\John Zqxsmith\proj\test_a.py)",
    r"[C:\Users\John Zqxsmith\proj\test_a.py]",
    "`C:\\Users\\John Zqxsmith\\proj\\test_a.py' ",
])
def test_a_space_inside_an_unquoted_backslash_path_is_hidden(text):
    assert "Zqxsmith" not in h(text)
    assert "Zqxsmith" not in redact(text)


@pytest.mark.parametrize("text", ["/home/`zqx`/notes.txt", r"C:\Users\**zqx**", "/home/`Alice Person`/private.txt"])
def test_a_backtick_or_strong_pair_inside_a_plain_path_is_literal(text):
    assert redact(text) == "<path>"
    assert "zqx" not in h(text) and "Person" not in h(text)


_WEAK_PUNCT_TESTS = (
    "https://example.com/#/settings",
    "'#/components/schemas/User'",
    "+/- 5%",
    "src/**/*.py",
    "'@/components/Foo.vue'",
    "C#/.NET",
    "F#/OCaml",
    "50%/50%",
    "why?/how",
)


@pytest.mark.parametrize("text", _WEAK_PUNCT_TESTS)
def test_a_weak_punctuation_fragment_or_word_stays_prose(text):
    out = redact(text)
    if text.startswith("https://"):
        # The URL is only defused, its fragment #/settings is not replaced by <path>.
        assert out == "https:/\u200b/example.com/#/settings"
    else:
        assert out == text


@pytest.mark.parametrize("punct", list(",;|&!*+#$%^?@-"))
def test_a_weak_punctuation_multisegment_path_is_still_hidden(punct):
    value = "x" + punct + "/home/zqx/private.json"
    assert redact(value) == "x" + punct + "<path>"
    assert "zqx" not in h(value)


@pytest.mark.parametrize("text", [
    "7,301 credits used", "7e3 credits used", "7.3k credits used", "7.3m credits used",
    "1,234,567 credits used",
])
def test_grouped_exponent_and_suffixed_credit_figures_are_hidden(text):
    assert redact(text) == "<credits>"


@pytest.mark.parametrize("text", [
    r"\Users\zqx\a.txt", r"\home\zqx\a.txt",
    "zqx@DESKTOP-ABC1", "ssh zqx@10.0.0.5", "zqx@localhost",
    "zqx@m\u00fcnchen.de", "zq\u00efx@example.com",
    r"1C:\Users\zqx", r"xC:\Users\zqx",
])
def test_review_leak_forms_are_now_hidden(text):
    assert "zqx" not in redact(text)
    assert "zqx" not in h(text)


@pytest.mark.parametrize("text", [
    "the users directory is shared",
    "following home at last light",
    "desktop-abc1 is a hostname, not a NetBIOS name",
    "a number like 1, 2, 3 is prose",
])
def test_ordinary_prose_is_not_over_redacted(text):
    assert redact(text) == text
