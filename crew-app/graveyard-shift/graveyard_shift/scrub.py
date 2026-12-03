"""Turn record text into a claim that is safe to post: an allowlist, not a list of bad patterns.

``claim`` is the only free-text field of a report. Text goes through these steps:

1. The text is cut to ``MAX_SCAN`` characters (``one_line``) or ``MAX_SCAN`` characters per line and
   ``MAX_TOTAL`` in all (``scrub``) before anything else runs. Every Unicode line break splits lines.
2. A line is cut at the first credential cue (``authorization``, ``bearer``, ``digest``, ``cookie``,
   a secret key name such as ``password``, ``BEGIN``, or a URL with credentials) and everything from
   there to the end of the line is dropped. A cue with no value after it on its line (a folded header,
   ``password:``) also drops the next line, and a line that starts with ``:`` or ``=`` is dropped whole.
   The cue is looked for in a folded copy of the line (NFKD without accents, Cyrillic and Greek
   look-alikes mapped to Latin, other non-ASCII characters removed). It is looked for three times: with
   the whole-word marks blanked, with every bracketed piece deleted and with only the brackets deleted,
   so a mark sentinel such as ``[x]`` put inside a cue cannot split it. A word that holds a non-ASCII
   character or a backslash escape and is next to a separator (``:``, ``=``, or a look-alike of them) is
   a cue as well. There are no look-aheads.
3. Square brackets that are not a whole-word mark are deleted from a word, so a sentinel can never split a
   name, a token or a path. A whole-word mark that was already in the text is kept.
4. Runs of two or more capitalised words become ``[name]``.
5. Each remaining word is kept only when it is printable ASCII and is a number, a builtin, a word of
   the vendored wordlist, a tracked path or a name from the configured repository. A denied atom (the
   user name, a folder name of a private path) is withheld even when it is an ordinary word. Anything
   else, such as a long run that mixes letters and digits, becomes ``[x]``, and an absolute path, or a
   path that starts after another character (``-/etc``, ``server1:/home``), becomes ``[path]``.

Every step is linear in the text. The independent check of the result is in ``verify.py``.
"""

from __future__ import annotations

import re
import unicodedata

from .allow import Allow, default_allow
from .verify import check_text
from .words import BUILTINS, MAX_DIGITS, PIECES, SHORT3, is_word

PATH_MARK = "[path]"
SECRET_MARK = "[secret]"
EMAIL_MARK = "[email]"
NAME_MARK = "[name]"
X_MARK = "[x]"
FALLBACK = "[text withheld: it did not pass the privacy check]"
MAX_SCAN = 4096  # characters of record text looked at; the rest is dropped unread
MAX_TOTAL = 65_536  # characters looked at in all by scrub; the rest is dropped unread
MAX_LINES = 600  # lines looked at; the rest is dropped unread
MAX_CHUNK = 64  # a longer unbroken run of non-space characters is never a word
MAX_CORE = 48
MAX_SHORT = 2  # letter fragments of one or two characters allowed inside one word, as in r1 or sc-rabbit
MAX_NUMBERS = 3
MAX_MIXED = 2  # runs that mix letters and digits (r1, py312) in one word
MIXED_LONG = 10  # a run of this many characters that mixes letters and digits is never a word
MAX_SEGMENTS = 6

_MARKS = frozenset({PATH_MARK, SECRET_MARK, EMAIL_MARK, NAME_MARK, X_MARK})
_PUNCT = "\"'`()<>{},.;:!?*"  # punctuation around a word; square brackets are handled apart
_EDGE = _PUNCT
# A mark is a whole-word mark only at the start, after a space or one of _EDGE, and before the same.
_MARK_WORD = re.compile(
    r"(?<![^\s" + re.escape(_EDGE) + r"])\[(?:path|secret|email|name|x)\](?![^\s" + re.escape(_EDGE) + r"])"
)
_BRACKETED = re.compile(r"\[[^\[\]]{0,24}\]")
_SEPS = re.compile(r"[-_.']+")
_ID_CODE = re.compile(r"[A-Za-z]{1,3}-[0-9]{1,4}")
_NUMBER = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,3}){0,2}")
_DRIVE = re.compile(r"[A-Za-z]:")
_BLANKS = re.compile(r"[\x00-\x20\x7f]+")
_SEGMENT = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._+-]*[A-Za-z0-9])?")

# ---------------------------------------------------------------- credential cues

_STRONG = re.compile(
    r"authoriz|bearer|digest|cookie|passw|passphrase|pwd|secret|api[-_ ]?key|private[-_ ]?key"
    r"|credential|-----begin"
)
_URL_CREDENTIAL = re.compile(r"://[^\s/]*@")
_WEAK = ("token", "auth", "key", "session", "sig", "response", "nonce", "opaque", "sid")
_RUN = re.compile(r"[a-z0-9_.-]+")
_QUOTES = "\"' \t\\"
_SPACELESS = re.compile(r"\S+")
# A backslash escape in text: \uXXXX, \xNN, an octal \NNN, or an escaped quote (JSON and string literals).
_ESCAPE = re.compile(r"\\(?:u[0-9A-Fa-f]{4}|x[0-9A-Fa-f]{2}|[0-7]{3}|[\"'])")
_SCHEME_AT = re.compile(r"(?:basic|bearer|digest|negotiate|ntlm)\b", re.I)
_TOKENS = re.compile(r"[a-z0-9]+")
# Words that name a credential or its scheme. A cue line whose remaining words are all in this set holds no
# value, so the value is on the next line.
_VOCAB = frozenset(
    """authorization authorisation proxy x basic bearer digest negotiate ntlm token api key apikey private public
    secret password passwd passphrase pass pwd cookie set begin end rsa dsa ec openssh pgp encrypted certificate
    credential credentials auth session sid sig signature response nonce opaque id hmac sha sha1 sha256 aws4
    hawk oauth mutual scram vapid dpop hoba gnap is are was the a an my your our to of and or for with
    secret""".split()
)
_CONFUSABLE = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u0501": "d", "\u04bb": "h",
    "\u04cf": "l", "\u051b": "q", "\u051d": "w", "\u0475": "v", "\u043a": "k", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u0432": "b", "\u0433": "r",
    "\u03b1": "a", "\u03b5": "e", "\u03bf": "o", "\u03c1": "p", "\u03bd": "v", "\u03b9": "i",
    "\u03ba": "k", "\u03c4": "t", "\u03c5": "u", "\u03c7": "x", "\u03b2": "b", "\u03b7": "n",
    "\u03c9": "w", "\u03bc": "u", "\u0131": "i", "\u017f": "s", "\u00df": "ss",
})


def _is_sep(ch: str) -> bool:
    """True for ``:`` and ``=`` and for any non-ASCII character that is one of them in disguise
    (fullwidth, small form, ratio) or is a symbol or punctuation mark."""
    if ch in ":=":
        return True
    if ch.isascii():
        return False
    return unicodedata.normalize("NFKC", ch) in (":", "=") or unicodedata.category(ch) in ("Po", "Sm", "Sk", "Lm")


def _fold(line: str, drop: frozenset | None = None) -> tuple[str, str, list[int]]:
    """A lowercase and a case-kept ASCII copy of line, and for each kept character its index in line.

    Non-ASCII characters are decomposed (NFKD, so full-width letters become Latin and accents are
    stripped) and look-alike letters are mapped; whatever is still not printable ASCII is dropped, so a
    zero-width character or a control character inside a word cannot split a cue. Characters whose index
    is in ``drop`` are skipped.
    """
    if drop is None and line.isascii():
        if line.isprintable():
            return line.lower(), line, list(range(len(line)))
    low: list[str] = []
    kept: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(line):
        if drop is not None and i in drop:
            continue
        if ord(ch) < 128:
            if 32 <= ord(ch) < 127:
                low.append(ch.lower())
                kept.append(ch)
                index.append(i)
            continue
        for part in unicodedata.normalize("NFKD", ch):
            if unicodedata.combining(part):
                continue
            for c in part.lower().translate(_CONFUSABLE):
                if 32 <= ord(c) < 127:
                    low.append(c)
                    kept.append(c)
                    index.append(i)
    return "".join(low), "".join(kept), index


def _hits(line: str, drop: frozenset | None) -> int | None:
    """Index in line of the earliest cue found in the folded view of line, or None."""
    low, kept, index = _fold(line, drop)
    hits: list[int] = []
    m = _STRONG.search(low)
    if m:
        hits.append(m.start())
    k = kept.find("BEGIN")
    if k >= 0:
        hits.append(k)
    m = _URL_CREDENTIAL.search(low)
    if m:
        hits.append(m.start())
    for run in _RUN.finditer(low):
        text = run.group()
        if not any(w in text for w in _WEAK):
            continue
        j = run.end()
        while j < len(low) and low[j] in _QUOTES:
            j += 1
        if j < len(low) and low[j] in ":=":
            hits.append(run.start())
            break
    return index[min(hits)] if hits else None


def _odd_word_hit(line: str) -> int | None:
    """Start of the first word that holds a non-ASCII character or a backslash escape and is next to a
    separator, or to a scheme word such as ``Basic``. Such a word may be a header or key name written
    with look-alike letters or escapes. Words are found by scanning, never by backtracking."""
    n = len(line)
    for word in _SPACELESS.finditer(line):
        text = word.group()
        if text.isascii() and "\\" not in text:
            continue
        if not text.isascii() or _ESCAPE.search(text):
            if any(_is_sep(ch) for ch in text if not ch.isascii() or ch in ":="):
                return word.start()
            k = word.end()
            while k < n and line[k].isspace():
                k += 1
            if k < n and _is_sep(line[k]):
                return word.start()
            if k < n and _SCHEME_AT.match(line, k):
                return word.start()
    return None


def _cue_index(line: str) -> int | None:
    """Index in line of the earliest credential cue, or None."""
    stripped = line.lstrip()
    if stripped and _is_sep(stripped[0]):  # a value line whose key was on the line before
        return len(line) - len(stripped)
    blanked = _MARK_WORD.sub(lambda m: " " * len(m.group()), line) if "[" in line else line
    found: list[int] = []
    h = _hits(blanked, None)
    if h is not None:
        found.append(h)
    if "[" in blanked or "]" in blanked:
        # Our own marks are not cues; any other bracket is removed in two ways, so it cannot split a cue.
        pieces = frozenset(i for m in _BRACKETED.finditer(blanked) for i in range(m.start(), m.end()))
        for drop in (pieces, frozenset(i for i, ch in enumerate(blanked) if ch in "[]")):
            h = _hits(blanked, drop)
            if h is not None:
                found.append(h)
    h = _odd_word_hit(blanked)
    if h is not None:
        found.append(h)
    return min(found) if found else None


def _value_less(tail: str) -> bool:
    """True when the cue line has no value after the cue word: every other word of the tail names a
    credential or its scheme. The value is then on the next line."""
    parts = tail.split(None, 1)
    rest = parts[1] if len(parts) > 1 else ""
    return all(t in _VOCAB for t in _TOKENS.findall(rest.lower()))


# ---------------------------------------------------------------- one word

def _is_mixed(text: str) -> bool:
    return any(c.isdigit() for c in text) and any(c.isalpha() for c in text)


def _core_ok(core: str, allow: Allow) -> bool:
    """True when core (one word without surrounding punctuation) is wholly allowed."""
    if len(core) > MAX_CORE or not core.isascii():
        return False
    if allow.denied_claim(core):
        return False
    if core in allow.names or core in allow.paths or core in BUILTINS:
        return True
    if _ID_CODE.fullmatch(core):
        return True
    shorts = numbers = mixed = 0
    for part in _SEPS.split(core):
        if not part:
            continue
        if not part.isalnum() or allow.denied_claim(part):
            return False
        if part in allow.names or part in BUILTINS:
            continue
        if _is_mixed(part):
            mixed += 1
            if len(part) >= MIXED_LONG:
                return False  # a long run of letters and digits is a token, never a word
        for piece in PIECES.findall(part):
            low = piece.lower()
            if allow.denied_claim(low):
                return False
            if piece.isdigit():
                if len(piece) > MAX_DIGITS:
                    return False
                numbers += 1
            elif low in allow.words or low in SHORT3 or is_word(low):
                continue
            elif len(piece) <= 2:
                shorts += 1
            else:
                return False
        if "".join(PIECES.findall(part)) != part:
            return False
    return shorts <= MAX_SHORT and numbers <= MAX_NUMBERS and mixed <= MAX_MIXED


def _split_punct(word: str) -> tuple[str, str, str]:
    i, j = 0, len(word)
    while i < j and word[i] in _PUNCT:
        i += 1
    while j > i and word[j - 1] in _PUNCT:
        j -= 1
    return word[:i], word[i:j], word[j:]


def _word(word: str, allow: Allow) -> str:
    """The text that replaces one space-free word that holds no square bracket."""
    if len(word) > MAX_CHUNK or not word.isascii():
        return X_MARK
    for rel in ("../", "./"):  # a relative path keeps its prefix; the rest is judged as a path
        if word.startswith(rel) and len(word) > len(rel):
            rest = _word(word[len(rel):], allow)
            return rest if "[" in rest else rel + rest
    lead, core, trail = _split_punct(word)
    if not core or (len(core) <= 3 and all(ch in "/-+=&|" for ch in core)):
        return word
    if core in allow.paths:
        return word
    if (
        "\\" in core or core[0] in "/~$%" or _DRIVE.match(core) or core.lower().startswith("file:")
        or "://" in core
    ):
        return lead + PATH_MARK + trail
    if "@" in core[1:]:
        return lead + EMAIL_MARK + trail
    if core[0] == "@":
        core_ok = _core_ok(core[1:], allow) if len(core) > 1 else False
        return word if core_ok else lead + X_MARK + trail
    if "/" in core:
        # Only a plain relative path or a slash phrase is kept: every segment starts and ends with a letter
        # or digit and is allowed. A path that starts after another character (-/etc, server1:/home) is a path.
        segments = core.split("/")
        if len(segments) <= MAX_SEGMENTS and all(_SEGMENT.fullmatch(s) and _core_ok(s, allow) for s in segments):
            return word
        return lead + PATH_MARK + trail
    return word if _core_ok(core, allow) else lead + X_MARK + trail


def _chunk(word: str, allow: Allow) -> str:
    """One space-free word of the line. A whole-word mark that is already in the text is kept; any other
    square bracket is deleted, so a sentinel can never split a cue, a name or a token."""
    if "[" in word or "]" in word:
        lead, core, trail = _split_punct(word)
        if core in _MARKS:
            return word
        word = word.replace("[", "").replace("]", "")
        if not word:
            return ""
    return _word(word, allow)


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


# ---------------------------------------------------------------- lines and text

def _clean_line(line: str, allow: Allow) -> tuple[str, bool]:
    """The cleaned text of one line, and whether a credential cue ended the line with no value after it."""
    cut = _cue_index(line)
    value_less = False
    if cut is not None:
        value_less = _value_less(line[cut:])
        line = line[:cut]
    words = [w for w in _BLANKS.split(line) if w]
    out: list[str] = []
    for word in (_chunk(w, allow) for w in scrub_names(words)):
        if not word or (word == X_MARK and out and out[-1] == X_MARK):
            continue
        out.append(word)
    text = " ".join(out)
    if text and _is_sep(text[0]):  # deleting a bracket left a value line behind: drop it, as a value line is dropped
        return SECRET_MARK, True
    if cut is None:
        return text, False
    return (text + " " + SECRET_MARK if text else SECRET_MARK), value_less


_FIXED_LINES = frozenset({
    FALLBACK, "[text withheld]", "[report withheld: it did not pass the privacy check]",
})


def _continues(line: str) -> bool:
    """True when a line dropped after a cue holds only credential or scheme words, so the value may be on
    the line after it."""
    return all(t in _VOCAB for t in _TOKENS.findall(line.lower()))


def _clean_lines(lines: list[str], flags: list[bool], allow: Allow, keep_blank: bool) -> list[str]:
    """Clean each line. A cue with no value drops the next non-blank line, and again after a dropped line
    that holds only credential or scheme words. ``flags`` marks the lines that were cut short."""
    out: list[str] = []
    pending = False
    for line, was_cut in zip(lines, flags):
        if not line.strip():
            if keep_blank:
                out.append("")
            continue
        if line.strip() in _FIXED_LINES:  # the fixed notices of this app are kept as they are
            out.append(line.strip())
            pending = False
            continue
        if pending:
            pending = _continues(line) and not was_cut
            continue
        text, pending = _clean_line(line, allow)
        if was_cut:
            text = (text + " " + X_MARK).strip()
        if text or keep_blank is False:
            out.append(text)
    return out


def _window(text: str, bound: int = MAX_SCAN) -> tuple[str, bool]:
    """At most bound characters of text, and whether text was cut. A word the cut splits is dropped,
    so no half of a secret or path is left behind."""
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


def scrub(text: object, allow: Allow | None = None) -> str:
    """Return text rewritten by the allowlist rules. Lines are kept (every Unicode line break ends a
    line); every line passes the check in ``verify.py``."""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    allow = allow or default_allow()
    lines: list[str] = []
    flags: list[bool] = []
    budget = MAX_TOTAL
    more = False
    for raw in text.splitlines():
        if len(lines) >= MAX_LINES or budget <= 0:
            more = True
            break
        head, was_cut = _window(raw)
        budget -= len(head) + 1
        lines.append(head)
        flags.append(was_cut)
    out = _clean_lines(lines, flags, allow, True)
    if more:
        out.append(X_MARK)
    while out and not out[-1]:
        out.pop()  # a trailing blank line would not survive a second pass
    result = "\n".join(out)
    if check_text(result, allow):
        return FALLBACK
    return result


def _cut(text: str, size: int) -> str:
    """The first size characters of text, without a half mark: a cut inside a bracket drops the bracket."""
    head = text[:size]
    k = head.rfind("[")
    if k > head.rfind("]"):
        head = head[:k]
    return head.rstrip()


def one_line(text: object, limit: int = 160, allow: Allow | None = None) -> str:
    """Record text for the report: cut to ``MAX_SCAN`` characters before anything else runs, rewritten
    by the allowlist rules line by line, joined with single spaces, then cut to limit characters."""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    allow = allow or default_allow()
    head, was_cut = _window(text)
    lines = head.splitlines()[:MAX_LINES]
    clean = " ".join(c for c in _clean_lines(lines, [False] * len(lines), allow, False) if c)
    if was_cut or len(clean) > limit:
        clean = _cut(clean, max(0, limit - 3)) + "..."
    if check_text(clean, allow, True):
        return FALLBACK
    return clean


def find_leaks(text: str, allow: Allow | None = None) -> list[str]:
    """Return the kinds of problem the independent verifier finds in text. Empty if clean."""
    return check_text(text, allow or default_allow())


_ID_GRAMMAR = re.compile(r"[A-Za-z][A-Za-z0-9]{0,11}(?:[-.][A-Za-z0-9]{1,12}){0,4}")
MAX_ID = 40


def safe_id(value: object, fallback: str = "[id]", allow: Allow | None = None) -> str:
    """Return value when it matches the id grammar and every part is a word, a number or a short
    fragment, and it is not a cue or a denied atom; else the fallback."""
    if not isinstance(value, str) or len(value) > MAX_ID or not _ID_GRAMMAR.fullmatch(value):
        return fallback
    allow = allow or default_allow()
    if _cue_index(value) is not None or not _core_ok(value, allow):
        return fallback
    return value
