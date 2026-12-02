"""Keep absolute paths, e-mail addresses, secrets and personal names out of posted text.

Every pattern here runs in time linear in the text: a match can only start where a run of the
relevant characters starts, and quantifiers that could give characters back are possessive.
Free text taken from a record is also cut to ``MAX_SCAN`` characters before any pattern runs.
"""

from __future__ import annotations

import re
import unicodedata

PATH_MARK = "[path]"
SECRET_MARK = "[secret]"
EMAIL_MARK = "[email]"
NAME_MARK = "[name]"
FALLBACK = "[text withheld: it still matched a path or secret pattern after scrubbing]"
MAX_SCAN = 4096  # characters of record text looked at; the rest is dropped unread

_SEG = r"[\w.~@+%=,-]++"  # one restrictive path segment; possessive, it never gives characters back
_SEG_SP = _SEG + r"(?: " + _SEG + r")*+"  # a restrictive segment that may hold single interior spaces
_REST = r"[^\s'\"`<>|)\]]*+"  # the rest of a path token
_PSEG = r"[^\s'\"`<>|)\]\\/]"  # one path-segment character: no whitespace, delimiter or separator
_SEP = r"[\\/]"
# A path body: interior segments (each may hold single spaces) that each end in a separator, then a
# final segment with no spaces. This keeps a spaced profile folder such as `Ada Lovelace\` together
# while not swallowing prose that follows the path (the final segment stops at the first space).
_BODY = r"(?:" + _PSEG + r"++(?: " + _PSEG + r"++)*+" + _SEP + r")*+" + _PSEG + r"*+"

# Absolute paths. Order matters: longer, more specific shapes first.
_PATH_PATTERNS = (
    re.compile(r"file:/+" + _REST, re.IGNORECASE),
    re.compile(r"[A-Za-z]:" + _SEP + _BODY),  # drive path; interior segments may hold spaces
    re.compile(r"(?<![\w:])\\\\" + _REST),
    # A root-anchored Windows path with no drive letter, such as \Users\ada\secrets\key.txt.
    re.compile(r"(?<![\w:/.])\\(?=" + _PSEG + r")" + _BODY),
    re.compile(r"(?<![\w:/.])//" + _REST),
    re.compile(r"%[A-Za-z_][A-Za-z0-9_]*+%[\\/]" + _REST),
    re.compile(r"(?<![\w.])~[\w.-]*+[\\/]" + _REST),  # ~/ and ~user/
    re.compile(r"\$(?:HOME|USERPROFILE)\b" + _REST),
    # Any absolute POSIX path, one segment (/data) or more (/data/x/y). Interior segments may hold a
    # space (/home/Ada Lovelace/x.py); the final segment does not, so trailing prose is left alone.
    re.compile(r"(?<![\w.:/\\)])/(?:" + _SEG_SP + r"/)*" + _SEG),
    # A scp/rsync-style remote path whose host ends in a digit or is a bracketed IPv6 address
    # (`server1:/home/x`, `[2001:db8::1]:/data`): the drive rule needs a letter before the `:`, and the
    # POSIX rule's lookbehind rejects `:`, so the absolute path after `host:` is replaced here.
    re.compile(r"(?<=[0-9\]]:)/(?:" + _SEG_SP + r"/)*" + _SEG),
)

_AT = "@\uff20\ufe6b"
_DOT = ".\u2024\u3002\ufe52\uff0e\uff61"
_LOCAL = r"[^\s" + _AT + r"<>()\[\]{},;:\"'`|\\/]"
_DOMAIN = r"[^\s" + _AT + _DOT + r"<>()\[\]{},;:\"'`|\\/]"
_EMAIL = re.compile(
    r"(?<!" + _LOCAL + r")" + _LOCAL + r"++[" + _AT + r"]" + _DOMAIN + r"++(?:[" + _DOT + r"]" + _DOMAIN + r"++)+"
)
_URL_CRED = re.compile(r"(?i)(://)[^\s/@:]*+:[^\s/@]*+@")

_SECRET_WORDS = r"(?:password|passwd|pwd|secret|token|api[_-]?key|apikey|auth|credential|private[_-]?key)"

# The credential run of an Authorization header stops in front of a token that starts another header
# or a key=value pair whose name holds a secret word (`X-Authorization:`, `Proxy-Authorization:`,
# `password:`), so that rule's own pattern removes that value. A token that merely ends in a colon
# (`<credential>: rejected`) is still swallowed. Linear: the first lookahead scans one token once,
# and the name check tiles that token in separator-ended pieces with no overlap.
_NOT_A_HEADER = (
    r"(?!(?:proxy-)?authorization\b)"
    r"(?!(?=[A-Za-z0-9+/._~-]*+\s*+[:=])(?:[A-Za-z0-9+/~]*+[-_.])*?(?:authorization|" + _SECRET_WORDS + r"))"
)
# Secrets. Each entry is (pattern, replacement).
_SECRET_PATTERNS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"), SECRET_MARK),
    (re.compile(r"-----BEGIN [A-Z ]*+-----"), SECRET_MARK),
    (re.compile(r"(?:AKIA|ASIA)[A-Z0-9]{16}"), SECRET_MARK),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{16,}+"), SECRET_MARK),
    (re.compile(r"github_pat_[A-Za-z0-9_]{16,}+"), SECRET_MARK),
    (re.compile(r"glpat-[A-Za-z0-9_]{16,}+"), SECRET_MARK),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}+"), SECRET_MARK),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{8,}+"), SECRET_MARK),
    # A JWT, or any base64url run that starts like encoded JSON. The dotted tail is optional, so a
    # failed match never rescans the run from a later start.
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}+(?:\.[A-Za-z0-9_-]{8,}+\.?[A-Za-z0-9_-]*+)?"), SECRET_MARK),
    (
        # An Authorization (or Proxy-Authorization) header: scheme and credential together, so a
        # Basic/Bearer/Digest credential is not left behind. The first word after the scheme is the
        # credential whatever its length; later words are taken from six characters up. Runs before
        # the bearer and key=value rules, which would otherwise stop at the first space and leave the
        # credential.
        re.compile(r"(?i)\b((?:proxy-)?authorization)\b\s*+[:=]\s*+(?!\[secret\])\S++(?:\s++" + _NOT_A_HEADER + r"[A-Za-z0-9+/._~=-]++)?+(?:\s++" + _NOT_A_HEADER + r"[A-Za-z0-9+/._~=-]{6,}+)*+"),
        r"\1: " + SECRET_MARK,
    ),
    (re.compile(r"(?i)\bbearer\s++[A-Za-z0-9._~+/=-]{6,}+"), "Bearer " + SECRET_MARK),
    (
        # key=value where the key holds a secret word. The key is the whole run of key characters,
        # tried once from its start.
        re.compile(
            r"(?i)(?<![A-Za-z0-9_.-])(?=[A-Za-z0-9_.-]*?" + _SECRET_WORDS + r")([A-Za-z0-9_.-]++)"
            r"\s*+[:=]\s*+(?!\[secret\])(\"[^\"]*+\"|'[^']*+'|[^\s,;]++)"
        ),
        r"\1=" + SECRET_MARK,
    ),
    (
        re.compile(
            r"(?<![A-Za-z0-9+/_=-])(?=[A-Za-z0-9+/_=-]*\d)(?=[A-Za-z0-9+/_=-]*[A-Za-z])[A-Za-z0-9+/_=-]{32,}+"
        ),
        SECRET_MARK,
    ),
)

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


def _one_pass(text: str) -> str:
    text = _CONTROL.sub("", text)
    # A URL credential is scrubbed before the path rules, so a scheme's trailing ``:/`` is not
    # misread as a drive path and the password is never handed to a path rule to split off.
    text = _URL_CRED.sub(r"\1" + SECRET_MARK + "@", text)
    for pat in _PATH_PATTERNS:
        text = pat.sub(PATH_MARK, text)
    text = _EMAIL.sub(EMAIL_MARK, text)
    for pat, repl in _SECRET_PATTERNS:
        text = pat.sub(repl, text)
    return text


def find_leaks(text: str) -> list[str]:
    """Return the kinds of leak found in text: ``path``, ``email`` or ``secret``. Empty if clean."""
    found: list[str] = []
    probe = text
    if any(p.search(probe) for p in _PATH_PATTERNS):
        found.append("path")
    if _EMAIL.search(probe):
        found.append("email")
    if _URL_CRED.search(probe) or any(p.search(probe) for p, _ in _SECRET_PATTERNS):
        found.append("secret")
    return found


def scrub(text: object) -> str:
    """Return text with paths, e-mail addresses and secrets replaced. Repeats until stable."""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    current = text
    for _ in range(8):
        nxt = _one_pass(current)
        if nxt == current:
            break
        current = nxt
    if find_leaks(current):
        return FALLBACK
    return current


# ---------------------------------------------------------------- personal names

_LEAD = "([{\"'\u201c\u2018\u00ab"
_TRAIL = ")]}\"'\u201d\u2019\u00bb.,;:!?"
_PARTICLES = frozenset(
    {"van", "von", "der", "den", "de", "da", "del", "della", "di", "du", "la", "le", "bin", "ibn", "al", "el", "ter", "ten"}
)
_CODE_WORDS = frozenset({"None", "True", "False", "Null", "NaN", "Infinity"})
_NAME_PREFIXES = ("Mc", "Mac", "O'", "O\u2019", "D'", "D\u2019", "De", "Di", "Da", "La", "Le", "Van", "Von")
_HONORIFICS = frozenset(
    {"dr", "mr", "mrs", "ms", "prof", "sir", "dame", "rev", "fr", "st", "lt", "sgt", "capt", "gen", "col", "hon"}
)


def _split_word(word: str) -> tuple[str, str, str]:
    """Leading punctuation, core and trailing punctuation of one word. A possessive 's joins the tail."""
    i, j = 0, len(word)
    while i < j and word[i] in _LEAD:
        i += 1
    while j > i and word[j - 1] in _TRAIL:
        j -= 1
    if word[i:j].endswith(("'s", "\u2019s")) and j - i > 2:
        j -= 2
    return word[:i], word[i:j], word[j:]


def _is_name_word(core: str) -> bool:
    """A capitalised word such as Ada, Lovelace, O'Brien, McDonald, or an all-caps name such as ADA
    or LOVELACE. Not a CamelCase code identifier."""
    if len(core) < 2 or not core[0].isupper() or core in _CODE_WORDS:
        return False
    if not all(c.isalpha() or c in "'\u2019-" for c in core):
        return False
    letters = [c for c in core if c.isalpha()]
    if letters and all(c.isupper() for c in letters):
        return True  # an all-caps word such as ADA or LOVELACE
    if not any(c.islower() for c in core):
        return False
    for k in range(1, len(core)):
        if core[k].isupper() and core[k - 1] not in "'\u2019-" and core[:k] not in _NAME_PREFIXES:
            return False  # ValueError, RetryPolicy: code, not a name
    return True


def _is_initial(core: str, tail: str) -> bool:
    return len(core) == 1 and core.isupper() and tail.startswith(".")


def scrub_names(words: list[str]) -> list[str]:
    """Replace each run of two or more name tokens with ``[name]``. A run may hold capitalised words,
    all-caps words, initials (``J.``), honorifics (``Dr.``), particles (``van``, ``de``) and a comma
    between two names (``Lovelace, Ada``). A run of that shape may be a person's full name. Linear."""
    out: list[str] = []
    i, n = 0, len(words)
    while i < n:
        parts, last, j = 0, -1, i
        while j < n:
            lead, core, tail = _split_word(words[j])
            if j > i and lead:
                break
            initial = _is_initial(core, tail)
            honorific = core.lower() in _HONORIFICS and tail in ("", ".")
            if initial or honorific or _is_name_word(core):
                parts, last = parts + 1, j
                j += 1
                # keep scanning past a clean word, a comma, or the dot of an initial or honorific
                if tail in ("", ",") or ((initial or honorific) and tail == "."):
                    continue
                break
            if parts and not lead and not tail and core.lower() in _PARTICLES:
                j += 1
                continue
            break
        if parts >= 2:
            out.append(_split_word(words[i])[0] + NAME_MARK + _split_word(words[last])[2])
            i = last + 1
        else:
            out.append(words[i])
            i += 1
    return out


# ---------------------------------------------------------------- one line of record text

def _window(text: str, bound: int = MAX_SCAN) -> tuple[str, bool]:
    """At most bound characters of text, and whether text was cut. A word the cut splits is dropped,
    so no half of a secret or path is left behind for the patterns to miss."""
    if len(text) <= bound:
        return text, False
    head = text[:bound]
    if not text[bound].isspace():
        k = len(head)
        while k > 0 and not head[k - 1].isspace():
            k -= 1
        if k > 0:
            head = head[:k]
    return head, True


def one_line(text: object, limit: int = 160) -> str:
    """Record text for the report: cut to ``MAX_SCAN`` characters before any pattern runs, scrubbed of
    paths, e-mail addresses and secrets, personal-name runs replaced, whitespace collapsed to single
    spaces, then cut to limit characters."""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    head, was_cut = _window(text)
    head = unicodedata.normalize("NFC", head)
    clean = " ".join(scrub_names(scrub(head).split()))
    if was_cut or len(clean) > limit:
        clean = clean[: max(0, limit - 3)].rstrip() + "..."
    if find_leaks(clean):
        return FALLBACK
    return clean


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def safe_id(value: object, fallback: str = "[id]") -> str:
    """Return value when it is a short plain identifier, else the fallback."""
    if isinstance(value, str) and _ID.fullmatch(value) and not find_leaks(value):
        return value
    return fallback
