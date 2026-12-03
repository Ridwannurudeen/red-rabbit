"""Redaction of Private_Text: local paths, e-mail addresses, credit figures.

``redact`` is a pure function of its argument. It runs before escaping.
The patterns are applied in the order of ``PATTERNS``. There is no allowlist
of system paths. ``scan.py`` reads ``PATTERNS`` too, so the scan looks for
exactly what the redaction replaces.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

ZWSP = "\u200b"

PATH_TOKEN = "<path>"
EMAIL_TOKEN = "<email>"
CREDITS_TOKEN = "<credits>"


@dataclass(frozen=True)
class Pattern:
    name: str
    regex: re.Pattern[str]
    replacement: str


def _p(name: str, pattern: str, replacement: str) -> Pattern:
    return Pattern(name, re.compile(pattern), replacement)


# A path inside a pair of matching quotation marks may hold spaces. Each form is
# (opening mark, body, closing lookahead) as regular expressions; the marks stay outside the match.
_DOUBLE_MARKS = "\u201c\u201d\u201e\u201f"  # “ ” „ ‟
_SINGLE_OPENINGS = "\u2018\u201a\u201b"  # ‘ ‚ ‛ (the closing ’ is also the apostrophe of a name)
_DOUBLE_GUILLEMETS = "\u00ab\u00bb"  # « »
_SINGLE_GUILLEMETS = "\u2039\u203a"  # ‹ ›
_TYPOGRAPHIC_MARKS = _DOUBLE_MARKS + _SINGLE_OPENINGS + "\u2019" + _DOUBLE_GUILLEMETS + _SINGLE_GUILLEMETS
_APOSTROPHE_CLOSE = r"(?![\w\\/])"  # a closing ' or ’ that no word character or slash follows
_INNER_SPACE = "[ \u00a0\u202f]"  # French typography sets a space inside « … » and ‹ … ›


def _until(stop: str, *, lazy: bool = False) -> str:
    """A body that runs to the first character of ``stop`` (a double quote, ``<>|`` and a line end too)."""
    return '[^"' + stop + r"<>|\r\n]*" + ("?" if lazy else "")


def _guillemets(opening: str, closing: str, stop: str) -> tuple[tuple[str, str, str], ...]:
    """A guillemet pair, with or without one space inside each mark."""
    body, close = _until(stop, lazy=True), _INNER_SPACE + "?" + closing
    return ((opening, body, close), (opening + _INNER_SPACE, body, close))


_QUOTE_FORMS: tuple[tuple[str, str, str], ...] = (
    ('"', r'[^"<>|\r\n]*', '"'),
    ("'", r"""[^"<>|\r\n]*?""", "'" + _APOSTROPHE_CLOSE),
    ("`", r"[^`<>|\r\n]*", "`"),
    # Double marks: “…” „…“ „…” ”…” ‟…”. The body ends at the first double mark, which must close.
    ("\u201c", _until(_DOUBLE_MARKS), "\u201d"),
    ("\u201e", _until(_DOUBLE_MARKS), "\u201c"),
    ("\u201e", _until(_DOUBLE_MARKS), "\u201d"),
    ("\u201d", _until(_DOUBLE_MARKS), "\u201d"),
    ("\u201f", _until(_DOUBLE_MARKS), "\u201d"),
    # Single marks closed by ’: ‘…’ ‚…’ ’…’ ‛…’, with the apostrophe rule of the straight quote.
    ("\u2018", _until(_SINGLE_OPENINGS, lazy=True), "\u2019" + _APOSTROPHE_CLOSE),
    ("\u201a", _until(_SINGLE_OPENINGS, lazy=True), "\u2019" + _APOSTROPHE_CLOSE),
    ("\u2019", _until(_SINGLE_OPENINGS, lazy=True), "\u2019" + _APOSTROPHE_CLOSE),
    ("\u201b", _until(_SINGLE_OPENINGS, lazy=True), "\u2019" + _APOSTROPHE_CLOSE),
    # ‚…‘: the body ends at the first ‘.
    ("\u201a", _until(_SINGLE_OPENINGS), "\u2018"),
    # Guillemets: «…» »…« »…» ‹…› ›…‹. The body ends at the first guillemet of its kind.
    *_guillemets("\u00ab", "\u00bb", _DOUBLE_GUILLEMETS),
    *_guillemets("\u00bb", "\u00ab", _DOUBLE_GUILLEMETS),
    *_guillemets("\u00bb", "\u00bb", _DOUBLE_GUILLEMETS),
    *_guillemets("\u2039", "\u203a", _SINGLE_GUILLEMETS),
    *_guillemets("\u203a", "\u2039", _SINGLE_GUILLEMETS),
)


def _quoted(start: str) -> str:
    """Alternatives for a path of `start` inside a matching pair of quotation marks, spaces allowed.

    A double quote, a backtick and a typographic double mark close at the first matching mark.
    A straight single quote and ’ may hold apostrophes: each closes at the first mark that no
    word or slash character follows. A guillemet may have one space inside it.
    """
    return "|".join(f"(?<={opening}){start}{body}(?={closing})" for opening, body, closing in _QUOTE_FORMS)


# The characters that end an unquoted path: white space, the quotes, the backtick, and
# the characters that a path of this site's records does not hold. A typographic mark does
# not end an unquoted path, so a name that holds one stays inside the token.
_PATH_CHAR = r"[^\s\"'`<>|]"

# A `/` that starts a line, or follows white space, a quote (straight or typographic), a
# backtick, a bracket of any kind, `=` or `:`, opens a POSIX path (Requirement 15.1).
# After `<` it does so unless it closes an HTML tag (`</b>`, `</ns:tag >`).
_POSIX_BOUNDARY = (
    r"[\s\"'`()\[\]{}>=:"
    "\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f\u2039\u203a\u00ab\u00bb"
    "]"
)
_CLOSING_TAG = r"/[A-Za-z][A-Za-z0-9:._-]*\s*>"
_POSIX_LEAD = r"(?:^|(?<=" + _POSIX_BOUNDARY + r")|(?<=<)(?!" + _CLOSING_TAG + r"))"
# A "/<number> credits used" is the denominator of a credit ratio, not a path.
_POSIX_START = r"/(?!(?i:\d+(?:\.\d+)?\s+credits?\s+used))"
# The first segment holds one character at least, and does not start with a typographic mark:
# a `/` right before a closing mark (`“/”`) is prose, not the root folder.
_POSIX_SEGMENT = r"[^\s/\"'`<>|\u200b" + _TYPOGRAPHIC_MARKS + r"][^\s/\"'`<>|\u200b]*"

_FILE_START = r"file:/{2,3}"
_DRIVE_START = r"[A-Za-z]:[\\/]"
_UNC_START = r"\\\\[^\s\\/\"'`<>|]+\\"
_TILDE_START = r"~[A-Za-z0-9._-]*[\\/]"

# Find the last viable domain dot with a fixed two-letter suffix, then consume
# the remaining letters outside the lookahead. No unbounded quantifiers overlap.
_EMAIL_DOMAIN = r"(?=([A-Za-z0-9.-]+\.[A-Za-z]{2}))\1[A-Za-z]*"
_EMAIL_DOMAIN_RE = re.compile(_EMAIL_DOMAIN)
_EMAIL_LOCAL_RE = re.compile(r"[A-Za-z0-9._%+-]+")


def _redact_email(text: str) -> str:
    # Consume a failed local run once, but allow a new match immediately after
    # a successful address even when its first character follows a TLD letter.
    parts: list[str] = []
    copied = position = 0
    while local := _EMAIL_LOCAL_RE.search(text, position):
        position = local.end()
        if position == len(text) or text[position] != "@":
            continue
        domain = _EMAIL_DOMAIN_RE.match(text, position + 1)
        if domain is None:
            position += 1
            continue
        parts.extend((text[copied:local.start()], EMAIL_TOKEN))
        copied = position = domain.end()
    parts.append(text[copied:])
    return "".join(parts)


PATTERNS: tuple[Pattern, ...] = (
    _p("file_url", r"(?i)" + _quoted(_FILE_START) + "|" + _FILE_START + _PATH_CHAR + "*", PATH_TOKEN),
    _p(
        "win_drive",
        _quoted(_DRIVE_START) + r"|(?<![A-Za-z0-9])" + _DRIVE_START + r"[^\s\"'`<>|*?]*",
        PATH_TOKEN,
    ),
    _p("unc", _quoted(_UNC_START) + "|" + _UNC_START + _PATH_CHAR + "*", PATH_TOKEN),
    _p(
        "posix_abs",
        r"(?m)"
        + _quoted(_POSIX_START + r"(?=[^\s/\"'`\u200b" + _TYPOGRAPHIC_MARKS + "])")
        + "|"
        + _POSIX_LEAD
        + _POSIX_START
        + _POSIX_SEGMENT
        + "(?:/"
        + _PATH_CHAR
        + "*)?",
        PATH_TOKEN,
    ),
    _p("tilde", _quoted(_TILDE_START) + r"|(?<![\w])" + _TILDE_START + _PATH_CHAR + "*", PATH_TOKEN),
    _p(
        "email",
        r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]++@" + _EMAIL_DOMAIN,
        EMAIL_TOKEN,
    ),
    _p("credits_plan", r"(?i)credits\s*\(\s*\d+(?:\.\d+)?\s+of\s+\d++(?:\.\d++)?[^)]*\)", CREDITS_TOKEN),
    _p(
        "credits_ratio_used",
        r"(?i)(?<!\d)\d+(?:\.\d+)?\s*/\s*\d+(?:\.\d+)?\s+credits?\s+used",
        CREDITS_TOKEN,
    ),
    _p("credits_used", r"(?i)(?<!\d)\d+(?:\.\d+)?\s+credits?\s+used", CREDITS_TOKEN),
    _p(
        "credits_of",
        r"(?i)(?<!\d)\d+(?:\.\d+)?\s+of\s+\d+(?:\.\d+)?\s+credits?",
        CREDITS_TOKEN,
    ),
    _p("credits_colon", r"(?i)credits?\s*:\s*\d+(?:\.\d+)?", CREDITS_TOKEN),
    _p("url", r"(?i)(https?:)//", "\\1/" + ZWSP + "/"),
    _p("js", r"(?i)javascript:", "javascript" + ZWSP + ":"),
)


def redact(text: str) -> str:
    """Replace Private_Text in `text` by fixed tokens.

    The patterns run in order, and the whole run repeats until the text stops
    changing. A token or a defused scheme can change what a later boundary reads
    (`3 credits used~/x` gives `<credits>~/x`, where `~/x` now follows a
    non-word character, and `a@b.co/x` gives `<email>/x`, where `/x` now follows
    `>`), so one run is not always a fixed point. Repeating makes
    `redact(redact(s)) == redact(s)` hold by construction. The loop ends because
    each private replacement removes characters (a slash, a backslash, an `@` or
    a digit) that the fixed tokens do not hold, and each scheme defusing breaks
    one raw scheme.
    """
    while True:
        previous = text
        for pattern in PATTERNS:
            if pattern.name == "email":
                text = _redact_email(text)
            else:
                text = pattern.regex.sub(pattern.replacement, text)
        if text == previous:
            return text
