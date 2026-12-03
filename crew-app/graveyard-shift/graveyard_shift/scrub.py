"""Rewrite untrusted record text using a character and word allowlist.

Only LF separates lines. A credential cue withholds its entire block. Square
brackets belong to generated marks, never to words copied from the input.
"""

from __future__ import annotations

import re
import unicodedata

from .allow import Allow, default_allow
from .verify import check_text
from .words import BUILTINS, MAX_DIGITS, PIECES, SHORT3, is_word

PATH_MARK = "[path]"
SECRET_MARK = "[secret]"
NAME_MARK = "[name]"
X_MARK = "[x]"
FALLBACK = "[text withheld: it did not pass the privacy check]"
MAX_SCAN = 4096  # maximum size of a line copied from the record
MAX_TOTAL = 65_536  # total input budget for lines considered for copying
MAX_LINES = 600  # retained lines; discarded credential continuations do not count
MAX_SHORT = 2  # letter fragments of one or two characters allowed inside one word, as in r1 or sc-rabbit
MAX_NUMBERS = 3
MAX_MIXED = 2  # runs that mix letters and digits (r1, py312) in one word
MAX_SEGMENTS = 6

_PUNCT = "'(),.;:"
_BAD_CHAR = re.compile(r"[^a-zA-Z0-9 .,:;()/'_\[\]-]")
_SEPS = re.compile(r"[-_.']+")
_ID_CODE = re.compile(r"[A-Za-z]{1,3}-[0-9]{1,4}")
_DRIVE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[/\\]")
_SEGMENT = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
_PEM_BEGIN = re.compile(r"-----BEGIN ([A-Z0-9][A-Z0-9 -]*?)-----")
_PERSONAL_NUMBER = re.compile(
    r"(?<![0-9])(?:\(?[0-9]{3}\)?[ .-]*[0-9]{3}[ .-]*[0-9]{4}|[0-9](?:[ -]?[0-9]){12,18})(?![0-9])"
)

# ---------------------------------------------------------------- credential cues

_STRONG = re.compile(
    r"authoriz|bearer|digest|cookie|passw|passphrase|pwd|secret|api[-_ ]?key|private[-_ ]?key"
    r"|credential|-----begin|\bpass\s*[:=]"
)
_URL_CREDENTIAL = re.compile(r"://[^\s/]*@")
_WEAK = ("token", "auth", "key", "session", "sig", "response", "nonce", "opaque", "sid")
_RUN = re.compile(r"[a-z0-9_.-]+")
_QUOTES = "\"' \t\\"
_CONFUSABLE = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u0501": "d", "\u04bb": "h",
    "\u04cf": "l", "\u051b": "q", "\u051d": "w", "\u0475": "v", "\u043a": "k", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u0432": "b", "\u0433": "r",
    "\u03b1": "a", "\u03b5": "e", "\u03bf": "o", "\u03c1": "p", "\u03bd": "v", "\u03b9": "i",
    "\u03ba": "k", "\u03c4": "t", "\u03c5": "u", "\u03c7": "x", "\u03b2": "b", "\u03b7": "n",
    "\u03c9": "w", "\u03bc": "u", "\u0131": "i", "\u017f": "s", "\u00df": "ss",
})


def _has_cue(line: str) -> bool:
    if line.isascii():
        folded = line.lower()
    else:
        # Unordered combining marks need no canonical reordering for this view:
        # every non-ASCII mark is discarded after folding.
        folded = "".join(unicodedata.normalize("NFKD", ch) for ch in line).casefold().translate(_CONFUSABLE)
    folded = " ".join(folded.encode("ascii", "ignore").decode("ascii").split())
    views = [folded]
    if "[" in folded or "]" in folded:
        # Check both the bracket contents and the text surrounding them. A depth
        # counter handles arbitrarily nested insertions in a single pass.
        depth = 0
        outside = []
        for ch in folded:
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth = max(0, depth - 1)
            elif not depth:
                outside.append(ch)
        views.extend((folded.replace("[", "").replace("]", ""), " ".join("".join(outside).split())))
    for view in views:
        if _STRONG.search(view) or _URL_CREDENTIAL.search(view) or view.startswith((":", "=")):
            return True
        if view in _WEAK:
            return True
        if not any(w in view for w in _WEAK):
            continue
        for run in _RUN.finditer(view):
            if any(w in run.group() for w in _WEAK):
                j = run.end()
                while j < len(view) and view[j] in _QUOTES:
                    j += 1
                if j < len(view) and view[j] in ":=":
                    return True
    return "BEGIN" in line


# ---------------------------------------------------------------- one word

def _is_mixed(text: str) -> bool:
    return any(c.isdigit() for c in text) and any(c.isalpha() for c in text)


def _core_ok(core: str, allow: Allow) -> bool:
    """True when core (one word without surrounding punctuation) is wholly allowed."""
    if len(core) >= 20 or (len(core) >= 8 and _is_mixed(core)) or not core.isascii():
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
    if "../" in word or _DRIVE.search(word):
        return PATH_MARK
    if len(word) >= 20 or (len(word) >= 8 and _is_mixed(word)):
        return X_MARK
    if word.startswith("./"):
        rest = _word(word[2:], allow)
        return rest if "[" in rest else "./" + rest
    lead, core, trail = _split_punct(word)
    if core.startswith("/"):
        return PATH_MARK
    if not core:
        return word
    if "/" in core:
        # Only a plain relative path or a slash phrase is kept: every segment starts and ends with a letter
        # or digit and is allowed. A path that starts after another character (-/etc, server1:/home) is a path.
        segments = core.split("/")
        if any(s.lower() in {"home", "users"} for s in segments[:-1]):
            return PATH_MARK
        if len(segments) <= MAX_SEGMENTS and all(_SEGMENT.fullmatch(s) for s in segments) and (
            core in allow.paths or all(_core_ok(s, allow) for s in segments)
        ):
            return word
        return lead + PATH_MARK + trail
    return word if _core_ok(core, allow) else lead + X_MARK + trail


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


def scrub_names(words: list[str]) -> None:
    """Replace each run of two or more name tokens with ``[name]``. A run may hold capitalised words,
    all-caps words, initials (``J.``), honorifics (``Dr.``), particles (``van``, ``de``) and a comma
    between two names (``Lovelace, Ada``). A run of that shape may be a person's full name. Linear."""
    i, n = 0, len(words)
    while i < n:
        parts, last, j = 0, -1, i
        while j < n:
            lead, core, tail = _split_word(words[j])
            if j > i and lead and not (lead == "(" and tail.startswith(")")):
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
            tail = _split_word(words[last])[2].removeprefix("'s")
            if last > i and words[last].startswith("("):
                tail = tail.removeprefix(")")
            words[i] = _split_word(words[i])[0] + NAME_MARK + tail
            words[i + 1:last + 1] = [""] * (last - i)
            i = last + 1
        else:
            i += 1


# ---------------------------------------------------------------- lines and text

def _clean_lines(text: str, allow: Allow, bound: int) -> tuple[list[str], bool]:
    """Withhold complete lines and blocks before allowing any word into the result."""
    words: list[str] = []
    ends: list[int] = []
    blocked = clipped = False
    pem_end = None
    remaining = bound
    pos = 0
    while pos < len(text):
        end = text.find("\n", pos)
        if end == -1:
            end = len(text)
        raw = text[pos:end]
        pos = end + 1
        if raw.isascii():
            line = raw
        elif len(raw) <= MAX_SCAN:
            line = unicodedata.normalize("NFKC", raw)
        else:
            # Whole-string normalization can reorder an unbounded run of combining
            # marks. Only ASCII cues and block delimiters matter on an oversized line.
            line = "".join(unicodedata.normalize("NFKC", ch) for ch in raw)
        delimiter = (line.removesuffix("\r") if end < len(text) else line).strip(" \t")
        if pem_end is not None:
            if delimiter == pem_end:
                blocked = False
                pem_end = None
            continue
        begin = _PEM_BEGIN.search(line)
        if begin:
            pem_end = "-----END " + begin[1] + "-----"
        if blocked:
            if not line.strip(" "):
                blocked = False
            continue
        if len(ends) >= MAX_LINES or remaining <= 0:
            words.append(X_MARK)
            ends.append(len(words))
            clipped = True
            break
        if _has_cue(line):
            blocked = True
            words.append(SECRET_MARK)
        elif len(raw) > min(MAX_SCAN, remaining):
            words.append(X_MARK)
            clipped = True
        elif _BAD_CHAR.search(line) or _PERSONAL_NUMBER.search(line):
            words.append(X_MARK)
        else:
            words.extend(X_MARK if "[" in word or "]" in word else word for word in line.split())
        ends.append(len(words))
        if not blocked:
            remaining -= min(len(raw), MAX_SCAN) + 1

    # Name runs may cross a newline. Keep word slots until lines are reassembled.
    scrub_names(words)
    out = []
    start = 0
    for end in ends:
        clean = []
        for word in words[start:end]:
            if not word:
                continue
            if "[" not in word:  # Every bracket remaining here was generated by this scrubber.
                word = _word(word, allow)
            if word != X_MARK or not clean or clean[-1] != X_MARK:
                clean.append(word)
        out.append(" ".join(clean))
        start = end
    return out, clipped


def scrub(text: object, allow: Allow | None = None) -> str:
    """Rewrite free text, preserving LF line boundaries and withholding credential blocks."""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    allow = allow or default_allow()
    lines, _ = _clean_lines(text, allow, MAX_TOTAL)
    result = "\n".join(lines).rstrip("\n")
    return FALLBACK if check_text(result, allow) else result


def _cut(text: str, size: int) -> str:
    """Keep complete verified words and generated marks within the character limit."""
    head = text[:size]
    if size < len(text) and text[size] != " " and not head.endswith(" "):
        head = head.rpartition(" ")[0]
    return head.rstrip()


def one_line(text: object, limit: int = 160, allow: Allow | None = None) -> str:
    """Rewrite record text, join the retained lines with spaces and cut to the report limit."""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    allow = allow or default_allow()
    lines, was_cut = _clean_lines(text, allow, MAX_SCAN)
    clean = " ".join(line for line in lines if line)
    if was_cut or len(clean) > limit:
        clean = _cut(clean, max(0, limit - 3)) + "..."
    if check_text(clean, allow, True):
        return FALLBACK
    return clean


def find_leaks(text: str, allow: Allow | None = None) -> list[str]:
    """Return the kinds of problem the independent verifier finds in text. Empty if clean."""
    return check_text(text, allow or default_allow())


_ID_GRAMMAR = re.compile(r"[A-Za-z][A-Za-z0-9]{0,11}(?:[-.][A-Za-z0-9]{1,12}){0,4}")
_RABBIT_ID = re.compile(r"[a-z]{2}-rabbit-[0-9]{1,4}")
MAX_ID = 40


def safe_id(value: object, fallback: str = "[id]", allow: Allow | None = None) -> str:
    """Return value when it matches the id grammar and every part is a word, a number or a short
    fragment, and it is not a cue or a denied atom; else the fallback."""
    if not isinstance(value, str) or len(value) > MAX_ID or not _ID_GRAMMAR.fullmatch(value):
        return fallback
    allow = allow or default_allow()
    if _has_cue(value):
        return fallback
    if _RABBIT_ID.fullmatch(value):
        if any(path in value for path in allow.private):
            return fallback
        return fallback if any(allow.denied_claim(s) for s in (value, *value.split("-"))) else value
    if not _core_ok(value, allow):
        return fallback
    return value
