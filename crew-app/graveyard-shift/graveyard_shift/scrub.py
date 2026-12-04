"""Rewrite untrusted record text using a character and word allowlist.

Only LF separates lines. A credential cue withholds its entire block. Square
brackets belong to generated marks, never to words copied from the input.
"""

from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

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

# The kinds of a mark of ``scrub_traced`` and ``one_line_traced``. Each names the decision, never the text.
KIND_PATH = "path"  # one word or its core became [path]
KIND_WORD = "word"  # one word or its core became [x]
KIND_NAME = "name"  # a run of name words became [name]
KIND_LINE = "line"  # a whole line became [x]
KIND_BLOCK = "block"  # a credential line and what it withholds became [secret]
KIND_TAIL = "tail"  # the rest of the text became [x] because the budget was used up
KIND_TRUNCATION = "truncation"  # the claim was cut to its limit
KIND_REFUSAL = "refusal"  # the verifier refused the whole output
_SEVERITY = {KIND_WORD: 0, KIND_PATH: 0, KIND_NAME: 0, KIND_LINE: 1, KIND_BLOCK: 2, KIND_TAIL: 3}


class Change(NamedTuple):
    """One mark: half-open ranges in code points of the original text and of the output (None for a refusal)."""

    kind: str
    source_start: int
    source_end: int
    output_start: int | None
    output_end: int | None


class Traced(NamedTuple):
    output: str
    changes: list[Change]
    refused: bool
    findings: list[str]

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


def _whole(marks: list | None, kind: str, word: str, token: str) -> str:
    if marks is not None:
        marks.append((kind, 0, len(word), 0, len(token)))
    return token


def _edges(marks: list | None, kind: str, word: str, lead: str, trail: str, token: str) -> str:
    if marks is not None:
        marks.append((kind, len(lead), len(word) - len(trail), len(lead), len(lead) + len(token)))
    return lead + token + trail


def _word(word: str, allow: Allow, marks: list | None = None) -> str:
    """The text that replaces one space-free word that holds no square bracket.

    ``marks`` (optional) receives one (kind, source start, source end, output start, output end) for each
    replacement, relative to the word; it never changes the result."""
    if "../" in word or _DRIVE.search(word):
        return _whole(marks, KIND_PATH, word, PATH_MARK)
    if len(word) >= 20 or (len(word) >= 8 and _is_mixed(word)):
        return _whole(marks, KIND_WORD, word, X_MARK)
    if word.startswith("./"):
        inner: list | None = None if marks is None else []
        rest = _word(word[2:], allow, inner)
        if inner:
            # A mark makes the rest hold "[", so "./" is dropped from the output. The dropped prefix is a mark of
            # its own with an empty output range; the marks of the rest keep to the text that they replace.
            marks.append((inner[0][0], 0, 2, 0, 0))
            marks.extend((kind, a + 2, b + 2, c, d) for kind, a, b, c, d in inner)
        return rest if "[" in rest else "./" + rest
    lead, core, trail = _split_punct(word)
    if core.startswith("/"):
        return _whole(marks, KIND_PATH, word, PATH_MARK)
    if not core:
        return word
    if "/" in core:
        # Only a plain relative path or a slash phrase is kept: every segment starts and ends with a letter
        # or digit and is allowed. A path that starts after another character (-/etc, server1:/home) is a path.
        segments = core.split("/")
        if any(s.lower() in {"home", "users"} for s in segments[:-1]):
            return _whole(marks, KIND_PATH, word, PATH_MARK)
        if len(segments) <= MAX_SEGMENTS and all(_SEGMENT.fullmatch(s) for s in segments) and (
            core in allow.paths or all(_core_ok(s, allow) for s in segments)
        ):
            return word
        return _edges(marks, KIND_PATH, word, lead, trail, PATH_MARK)
    return word if _core_ok(core, allow) else _edges(marks, KIND_WORD, word, lead, trail, X_MARK)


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


def scrub_names(words: list[str], notes: list | None = None) -> None:
    """Replace each run of two or more name tokens with ``[name]``. A run may hold capitalised words,
    all-caps words, initials (``J.``), honorifics (``Dr.``), particles (``van``, ``de``) and a comma
    between two names (``Lovelace, Ada``). A run of that shape may be a person's full name. Linear.

    ``notes`` (optional) receives (first slot, last slot, length of the kept lead of the first word, length of
    the text of the last word that the mark took in) for each run; it never changes the result."""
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
            if notes is not None:
                notes.append((i, last, len(_split_word(words[i])[0]), len(words[last]) - len(tail)))
            words[i] = _split_word(words[i])[0] + NAME_MARK + tail
            words[i + 1:last + 1] = [""] * (last - i)
            i = last + 1
        else:
            i += 1


# ---------------------------------------------------------------- lines and text

class _Trace:
    """The provenance of the word slots of one ``_clean_lines`` run, and the marks it makes.

    ``origins[slot]`` is (map, base, first, last): the slot holds characters ``first:last`` of its line;
    ``map`` is None when the line is ASCII (character k is original offset ``base + k``) or a list of the
    original (start, end) of each character of the normalized line. ``kinds[slot]`` is None for a copied word
    and otherwise says what a generated word is. ``marks`` and ``pieces`` are filled by ``_assemble_traced``.
    """

    __slots__ = ("origins", "kinds", "marks", "pieces")

    def __init__(self) -> None:
        self.origins: list[tuple] = []
        self.kinds: list[tuple | None] = []
        self.marks: list[list] = []  # [kind, source start, source end, line, output start, output end]
        self.pieces: list[list] = []  # [line, output start, output end, source start, source end]

    def add(self, origin: tuple, kind: tuple | None = None) -> None:
        self.origins.append(origin)
        self.kinds.append(kind)


def _fixed(start: int, end: int) -> tuple:
    return (None, start, 0, end - start)


def _char_map(raw: str, line: str, base: int) -> list[tuple[int, int]]:
    """For each character of ``line``, the NFKC form of ``raw``, the original range that it came from.

    The raw line is cut before each character that is not a combining mark, and each piece is normalized alone.
    When the pieces do not join to the whole-line form (a composition across pieces), every character maps to the
    whole line, which is a wide range and never a wrong one."""
    cut = [0] + [k for k in range(1, len(raw)) if not unicodedata.combining(raw[k])] + [len(raw)]
    found: list[tuple[int, int]] = []
    parts: list[str] = []
    for a, b in zip(cut, cut[1:]):
        piece = unicodedata.normalize("NFKC", raw[a:b])
        parts.append(piece)
        found.extend([(base + a, base + b)] * len(piece))
    if "".join(parts) != line:
        return [(base, base + len(raw))] * len(line)
    return found


def _raw(origin: tuple, start: int, end: int) -> tuple[int, int]:
    """The original range of characters ``start:end`` of the word that ``origin`` describes."""
    table, base, first, _ = origin
    if table is None:
        return base + first + start, base + first + end
    covered = table[first + start:first + end] or [table[min(first + start, len(table) - 1)]]
    return min(a for a, _ in covered), max(b for _, b in covered)


def _add_words(words: list[str], trace: _Trace, raw: str, line: str, first: int) -> None:
    """``words.extend(...)`` of ``_clean_lines`` for one line, with the origin of each word."""
    table = None if raw.isascii() else _char_map(raw, line, first)
    i, size = 0, len(line)
    while i < size:
        if line[i].isspace():
            i += 1
            continue
        j = i
        while j < size and not line[j].isspace():
            j += 1
        word = line[i:j]
        origin = (table, first, i, j)
        if "[" in word or "]" in word:
            words.append(X_MARK)
            # A typed "[x]" is rewritten to the same "[x]": that is no change, so it gets no mark.
            lo, hi = _raw(origin, 0, j - i)
            trace.add(origin, (KIND_WORD, raw[lo - first:hi - first] == X_MARK))
        else:
            words.append(word)
            trace.add(origin)
        i = j


def _clean_lines(text: str, allow: Allow, bound: int, trace: _Trace | None = None) -> tuple[list[str], bool]:
    """Withhold complete lines and blocks before allowing any word into the result.

    ``trace`` (optional) is filled with the marks of the run; it never changes the result."""
    words: list[str] = []
    ends: list[int] = []
    blocked = clipped = False
    pem_end = None
    block: list[int] | None = None  # [first, last] original offsets of the credential block being withheld
    remaining = bound
    pos = 0
    while pos < len(text):
        first = pos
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
            if block is not None:
                block[1] = end
            if delimiter == pem_end:
                blocked = False
                pem_end = None
            continue
        begin = _PEM_BEGIN.search(line)
        if begin:
            pem_end = "-----END " + begin[1] + "-----"
        if blocked:
            if block is not None:
                block[1] = end
            if not line.strip(" "):
                blocked = False
            continue
        if len(ends) >= MAX_LINES or remaining <= 0:
            words.append(X_MARK)
            if trace is not None:
                trace.add(_fixed(first, len(text)), (KIND_TAIL,))
            ends.append(len(words))
            clipped = True
            break
        if _has_cue(line):
            blocked = True
            words.append(SECRET_MARK)
            if trace is not None:
                block = [first, end]
                trace.add(_fixed(first, end), (KIND_BLOCK, block))
        elif len(raw) > min(MAX_SCAN, remaining):
            words.append(X_MARK)
            clipped = True
            if trace is not None:
                trace.add(_fixed(first, end), (KIND_LINE,))
        elif _BAD_CHAR.search(line) or _PERSONAL_NUMBER.search(line):
            words.append(X_MARK)
            if trace is not None:
                trace.add(_fixed(first, end), (KIND_LINE,))
        elif trace is not None:
            _add_words(words, trace, raw, line, first)
        else:
            words.extend(X_MARK if "[" in word or "]" in word else word for word in line.split())
        ends.append(len(words))
        if not blocked:
            remaining -= min(len(raw), MAX_SCAN) + 1

    # Name runs may cross a newline. Keep word slots until lines are reassembled.
    notes: list | None = None if trace is None else []
    scrub_names(words, notes)
    if trace is not None:
        return _assemble_traced(words, ends, allow, trace, notes), clipped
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


def _assemble_traced(words: list[str], ends: list[int], allow: Allow, trace: _Trace, notes: list) -> list[str]:
    """The reassembly of ``_clean_lines`` with the marks of each word. Same decisions, same lines."""
    named = {first: (last, lead, stop) for first, last, lead, stop in notes}
    out: list[str] = []
    start = 0
    for line_no, end in enumerate(ends):
        clean: list[str] = []
        mark_of: list[list | None] = []  # the mark that owns the output of clean[k] (None for a typed "[x]")
        sealed: list[bool] = []  # a typed "[x]" came after that mark: a later word must not widen it over the marker
        size = 0
        for slot in range(start, end):
            word = words[slot]
            if not word:
                continue
            origin, kind = trace.origins[slot], trace.kinds[slot]
            found: list[tuple] = []  # (kind, source start, source end, output start, output end)
            if slot in named:
                last, lead, stop = named[slot]
                lo = _raw(origin, lead, lead + 1)[0]
                hi = _raw(trace.origins[last], stop - 1, stop)[1]
                found.append((KIND_NAME, lo, hi, lead, lead + len(NAME_MARK)))
                final = trace.origins[last]  # the kept tail of the last word is part of what the piece stands for
                whole = (_raw(origin, 0, 1)[0], _raw(final, 0, final[3] - final[2])[1])
            elif "[" in word:
                if kind[0] == KIND_BLOCK:
                    lo, hi = kind[1]
                else:
                    lo, hi = _raw(origin, 0, origin[3] - origin[2])
                if not (len(kind) > 1 and kind[1] is True):  # a typed "[x]" is no change
                    found.append((kind[0], lo, hi, 0, len(word)))
                whole = (lo, hi)
            else:
                local: list[tuple] = []
                whole = _raw(origin, 0, origin[3] - origin[2])
                word = _word(word, allow, local)
                for what, a, b, c, d in local:
                    found.append((what, *_raw(origin, a, b), c, d))
            if word == X_MARK and clean and clean[-1] == X_MARK:
                previous = mark_of[-1]
                if not found:  # a typed "[x]" joins the token: it is no change and no highlight covers it
                    sealed[-1] = previous is not None
                else:
                    if previous is None or sealed[-1]:
                        # The token is a typed "[x]", or a typed "[x]" follows its mark. This word has a mark of
                        # its own, but it contributed no output: an empty range at the end of the token, so the
                        # typed marker is never highlighted.
                        before = trace.pieces[-1]
                        shown = (before[2], before[2])
                        previous = [found[0][0], found[0][1], found[-1][2], line_no, *shown]
                        trace.marks.append(previous)
                        mark_of[-1], sealed[-1] = previous, False
                    else:
                        previous[2] = max(previous[2], found[-1][2])
                    for item in found:
                        if _SEVERITY[item[0]] > _SEVERITY[previous[0]]:
                            previous[0] = item[0]
                trace.pieces[-1][4] = max(trace.pieces[-1][4], whole[1])
                continue
            offset = size + (1 if clean else 0)
            clean.append(word)
            size = offset + len(word)
            for what, a, b, c, d in found:
                trace.marks.append([what, a, b, line_no, offset + c, offset + d])
            trace.pieces.append([line_no, offset, offset + len(word), whole[0], whole[1]])
            mark_of.append(trace.marks[-1] if found else None)
            sealed.append(False)
        out.append(" ".join(clean))
        start = end
    return out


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


# ---------------------------------------------------------------- traced entry points

def _refused(text: str, findings: list[str]) -> Traced:
    return Traced(FALLBACK, [Change(KIND_REFUSAL, 0, len(text), None, None)], True, findings)


def scrub_traced(text: str, allow: Allow | None = None) -> Traced:
    """``scrub(text, allow)`` with its marks. ``output`` is what ``scrub`` returns; on a refusal of the verifier it
    is ``FALLBACK``, the only change is one ``refusal`` over the whole text, and ``findings`` are the verifier's
    problem kinds. A change holds a kind and ranges (code points of ``text`` and of ``output``), never text."""
    allow = allow or default_allow()
    trace = _Trace()
    lines, _ = _clean_lines(text, allow, MAX_TOTAL, trace)
    result = "\n".join(lines).rstrip("\n")
    findings = check_text(result, allow)
    if findings:
        return _refused(text, findings)
    starts: list[int] = []
    total = 0
    for line in lines:
        starts.append(total)
        total += len(line) + 1
    changes = [Change(k, a, b, starts[n] + c, starts[n] + d) for k, a, b, n, c, d in trace.marks]
    return Traced(result, changes, False, [])


def one_line_traced(text: str, limit: int = 160, allow: Allow | None = None) -> Traced:
    """``one_line(text, limit, allow)`` with its marks, as ``scrub_traced``. A cut adds one ``truncation`` change
    over the original text that did not fit (an empty range at the end when only a clipped tail was cut)."""
    allow = allow or default_allow()
    trace = _Trace()
    lines, was_cut = _clean_lines(text, allow, MAX_SCAN, trace)
    clean = " ".join(line for line in lines if line)
    starts: dict[int, int] = {}
    total = 0
    for n, line in enumerate(lines):
        if line:
            starts[n] = total
            total += len(line) + 1
    changes = [Change(k, a, b, starts[n] + c, starts[n] + d) for k, a, b, n, c, d in trace.marks]
    if was_cut or len(clean) > limit:
        kept = _cut(clean, max(0, limit - 3))
        size = len(kept)
        dropped = [p for p in trace.pieces if starts[p[0]] + p[2] > size]
        if dropped:
            lo, hi = min(p[3] for p in dropped), max(p[4] for p in dropped)
        else:
            lo = hi = len(text)
        changes = [c for c in changes if c.output_end <= size and c.source_end <= lo]
        changes.append(Change(KIND_TRUNCATION, lo, hi, size, size + 3))
        clean = kept + "..."
    findings = check_text(clean, allow, True)
    if findings:
        return _refused(text, findings)
    return Traced(clean, changes, False, [])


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
