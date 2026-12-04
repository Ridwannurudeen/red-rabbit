"""The allowlist model of the Redaction and the Output_Scan (Requirement 15).

Nothing here uses a regular expression. A string is read as chunks (runs of non-white-space) and
atoms (runs of ``[A-Za-z0-9_]``), and every decision is a set lookup.

``Privacy`` is the Privacy_Record of one build: the Tracked_List, the Identifier_Set, the
Login_Name atoms, the Known_Private_Values, the digests that the build tracks and the labels that
it generates. The record in force is held in a context variable, so ``h``, ``pre`` and
``criterion`` need no extra argument. Outside ``using`` the record is empty: only numbers, Python
and pytest words, the vendored wordlist and the Generator_Atoms pass.
"""

from __future__ import annotations

import builtins
import contextvars
import dataclasses
import functools
import keyword
from collections import deque
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from redrabbit.report import generator
from redrabbit.report._words import WORDS
from redrabbit.report.generator import ATOM_CHARS, TOKEN_ATOMS

REDACTED_TOKEN = "<redacted>"
PATH_TOKEN = "<path>"
EMAIL_TOKEN = "<email>"
CREDITS_TOKEN = "<credits>"
TOKENS = (REDACTED_TOKEN, PATH_TOKEN, EMAIL_TOKEN, CREDITS_TOKEN)

SYMBOLS = "\u2014\u2192\u2713\u2717"  # — → ✓ ✗
WHITESPACE = frozenset(" \t\n\r\x0b\x0c")
PRINTABLE = frozenset(chr(code) for code in range(0x20, 0x7F))
TEXT_CHARS = PRINTABLE | frozenset(SYMBOLS)
REPLACEMENT = "\ufffd"  # what ``maphtml.esc`` makes of a control character: the one extra character a Page may hold
PATH_CHARS = "/\\~"
DIGITS = frozenset("0123456789")
HEX = frozenset("0123456789abcdef")
_HEX_ANY_CASE = frozenset("0123456789abcdefABCDEF")
DIGEST_LENGTHS = (12, 40, 64)
HEX_TOKEN_MIN = 12  # the shortest digest that a page shows (a Run_Id, a commit prefix)
# The labels that a Provider generates from a fixed letter and a position. Each one is admitted by
# value, for the build that generates it (``Privacy.labels``). No other atom of a letter and digits
# passes as a label: ``s1234567`` or ``k4410921`` is judged like any other atom.
LABEL_PREFIXES = frozenset({"R"})  # the Rule rows of the guard page: "R%02d" of a Rule position

PYTEST_WORDS = frozenset(
    """
    pytest fixture fixtures mark parametrize raises skip skipif xfail xpass xfailed xpassed passed failed
    skipped error errors warning warnings deselected collected items item session starts rootdir configfile
    plugins platform cachedir hypothesis given settings strategies assume example seed max_examples deadline
    falsifying tmp_path tmpdir tmp_path_factory monkeypatch capsys capfd caplog request conftest test tests
    failures short summary info assertion approx importorskip fail param usefixtures filterwarnings timeout
    stdout stderr stdin returncode exitcode nodeid lineno traceback conftest.py unittest mock patch
    """.split()
)
# The names of Python code: keywords, ``builtins`` names and pytest words (lower case).
_CODE_WORDS = frozenset(
    word.lower()
    for word in (*keyword.kwlist, *keyword.softkwlist, *dir(builtins), *PYTEST_WORDS)
)
_LOWER_BASE = _CODE_WORDS | WORDS | frozenset({"a", "i"})  # the two one-letter English words, which the 2-letter minimum of the list drops


def is_digest(value: object) -> bool:
    """Whether ``value`` has the form of a digest that a build can track: lower-case hexadecimal of
    exactly 12, 40 or 64 characters (a Run_Id or a commit prefix, a commit, a sha256).

    The form admits nothing by itself: a digest passes only when the Privacy_Record holds that
    exact value (``Privacy.digests``).
    """
    return isinstance(value, str) and len(value) in DIGEST_LENGTHS and all(ch in HEX for ch in value)


def hex_token(atom: str) -> bool:
    """Whether ``atom`` reads as a hexadecimal token: at least 12 hexadecimal characters, in either
    letter case (a commit, a hash, a key or an access token). All-digit and all-letter values are
    ambiguous too, so they also pass only as digests that the Privacy_Record holds."""
    return len(atom) >= HEX_TOKEN_MIN and all(ch in _HEX_ANY_CASE for ch in atom)


def commit_digests(commit: object) -> frozenset[str]:
    """A commit id that a record holds and the 12-character prefix of it that a page shows."""
    if isinstance(commit, str) and len(commit) in (40, 64) and all(ch in HEX for ch in commit):
        return frozenset({commit, commit[:12]})
    return frozenset()


def is_label(label: object) -> bool:
    """Whether ``label`` has the form of a generated label: a letter of ``LABEL_PREFIXES`` and the
    ``%02d`` digits of a position (``R01``, ``R12``, ``R100``; not ``R1`` or ``R007``)."""
    if not isinstance(label, str) or len(label) < 3 or label[0] not in LABEL_PREFIXES:
        return False
    digits = label[1:]
    return digits.isascii() and digits.isdigit() and (
        (len(digits) == 2 and digits != "00") or (len(digits) > 2 and digits[0] != "0")
    )


def _iso_joint(atom: str) -> bool:
    """The day and the hour of an ISO 8601 time joined by ``T`` (``01T00`` of ``2026-01-01T00:00``)."""
    day, joint, hour = atom.partition("T")
    return bool(joint) and day.isascii() and day.isdigit() and hour.isascii() and hour.isdigit()


def atom_spans(text: str) -> Iterator[tuple[int, int, bool]]:
    """(start, end, wrapped) of each atom of ``text``.

    ``wrapped`` is true for the name of a fixed token written as ``<name>`` (``<path>``,
    ``<redacted>``, ``<email>``, ``<credits>``), which is the Redaction's own output.
    """
    start = -1
    for index, ch in enumerate(text):
        if ch in ATOM_CHARS:
            if start < 0:
                start = index
        elif start >= 0:
            yield start, index, _wrapped(text, start, index)
            start = -1
    if start >= 0:
        yield start, len(text), _wrapped(text, start, len(text))


def _wrapped(text: str, start: int, end: int) -> bool:
    return (
        start > 0
        and end < len(text)
        and text[start - 1] == "<"
        and text[end] == ">"
        and text[start:end] in TOKEN_ATOMS
    )


def split_atoms(text: str) -> list[str]:
    """The atoms of ``text``, without the names of wrapped tokens."""
    return [text[a:b] for a, b, wrapped in atom_spans(text) if not wrapped]


CREDIT = "credit"


def _credit_lower(text: str) -> str:
    # These three letters also matched the original case-insensitive spelling of "credits".
    if not text.isascii():
        text = text.replace("\u0130", "i").replace("\u0131", "i").replace("\u017f", "s")
    return text.lower()


def credit_word(line: str) -> bool:
    """Whether an atom of ``line`` holds the letters ``credit`` in any letter case (``credits``,
    ``credits_used``, ``creditsUsed``, ``remainingCredits``). The token ``<credits>`` is the
    Redaction's own output and does not count (Requirement 15.3)."""
    return CREDIT in _credit_lower(line.replace(CREDITS_TOKEN, " "))


def multiline_plan_lines(lines: list[str]) -> Iterator[int]:
    """Lines inside a closed numeric credit plan, including figures beyond the label's neighbours."""
    if len(lines) < 3:
        return
    text = _credit_lower("\n".join(lines))
    start = first_line = 0
    while (close := text.find(")", start)) >= 0:
        section = text[start:close]
        last_line = first_line + section.count("\n")
        if last_line > first_line and "credits" in section:
            parts = section.split("(")
            for index in range(1, len(parts)):
                before = parts[index - 1]
                first_line += before.count("\n")
                if not before.rstrip().endswith("credits"):
                    continue
                fields = parts[index].split(None, 2)
                if len(fields) != 3 or fields[1] != "of" or not fields[2][0].isdecimal():
                    continue
                whole, dot, fraction = fields[0].partition(".")
                if whole.isdecimal() and (not dot or fraction.isdecimal()):
                    yield from range(first_line, last_line + 1)
                    break
        start = close + 1
        first_line = last_line


_HOST_CHARS = ATOM_CHARS | frozenset(".-")
# The characters, besides an atom character, that the local part of an e-mail address may end with
# (RFC 5322: the atext symbols, the dot and the closing quote of a quoted local part). ``/``, ``\``
# and ``~`` are path characters: a chunk that holds one is judged as a path before this rule.
_LOCAL_END = frozenset("!#$%&'*+-=?^`{|}.\"")


def _dotted(host: str) -> bool:
    """Whether ``host`` holds a ``.`` before an atom character: two or more labels, as a domain has."""
    return any(ch == "." and index + 1 < len(host) and host[index + 1] in ATOM_CHARS for index, ch in enumerate(host))


def has_address(chunk: str) -> bool:
    """Whether ``chunk`` holds an e-mail address (Requirement 15.2). One pass, no ``re``.

    An ``@`` is the ``@`` of an address when an atom character stands anywhere before it in the
    chunk, or when the character right before it is one that a local part may end with
    (``"mark"@``, ``support'@``, ``x!@``). An ``@`` with neither (at the start of the chunk, after
    ``(``, ``<`` or another ``@``) has no local part. The name that follows such an ``@`` is a domain
    when it is dotted (``@example.com``, ``@10.0.0.5``), and then the chunk is an address even when
    its atoms are source identifiers. A name of one label after it (``@decorator``, ``@media``) is
    read as atoms.
    """
    size = len(chunk)
    seen_atom = False
    for index, ch in enumerate(chunk):
        if ch in ATOM_CHARS:
            seen_atom = True
            continue
        if ch != "@":
            continue
        if seen_atom or (index > 0 and chunk[index - 1] in _LOCAL_END):
            return True
        end = index + 1
        while end < size and chunk[end] in _HOST_CHARS:
            end += 1
        host = chunk[index + 1:end]
        if _dotted(host):
            return True
    return False


MAX_TRACKED_DEPTH = 64  # bound parent expansion, including when a Privacy record is reconstructed


def clean_tracked(paths: Iterable[str]) -> frozenset[str]:
    """The usable tracked paths and their folders: relative, printable ASCII, no white space, no backslash,
    no drive, no ``@`` (a path may never carry an address past the e-mail rule), no ``~`` and at most
    ``MAX_TRACKED_DEPTH`` components, so expanding parent folders has a fixed cost bound."""
    kept: set[str] = set()
    for raw in paths:
        if not isinstance(raw, str) or not raw:
            continue
        path = raw
        if (
            path[0] in "/~"
            or "\\" in path
            or "@" in path
            or "~" in path
            or path.count("/") >= MAX_TRACKED_DEPTH
            or (len(path) > 1 and path[1] == ":" and path[0].isalpha())
            or not all(ch in PRINTABLE and ch != " " for ch in path)
        ):
            continue
        kept.add(path)
        # A folder that holds a tracked file is tracked too (a spec folder is shown as a path).
        parent, separator, _ = path.rpartition("/")
        while separator and parent not in kept:
            kept.add(parent)
            parent, separator, _ = parent.rpartition("/")
    return frozenset(kept)


def fold(text: str) -> str:
    """Lower case, ``\\`` as ``/``, and each run of ``/`` as one, so two spellings of a path compare equal."""
    return "/".join(part for part in text.lower().replace("\\", "/").split("/") if part)


MAX_VALUE_CHARS = 256  # a Known_Private_Value is matched by its first 256 characters
MAX_MATCHER_STATES = 1_000_000  # the most states that the matcher of one Privacy_Record holds


class PrivateValueMatcher:
    """Whether any Known_Private_Value occurs in a folded text (Requirement 15.14).

    One Aho-Corasick automaton over all values: it is built once per Privacy_Record, in time linear
    in the total length of the values, and reads a text in one pass, in time linear in the text,
    however many values there are. No ``re``.

    Two bounds keep it linear in memory as well. A value is matched by its first
    ``MAX_VALUE_CHARS`` characters: the start of a private path is private, so a longer match
    window could only find fewer texts. A record whose values need more than
    ``MAX_MATCHER_STATES`` states cannot be checked, and then every text counts as holding a value
    (fail closed: the Output_Scan reports ``private value`` and the command writes nothing).
    """

    def __init__(self, values: Iterable[str]) -> None:
        goto: list[dict[str, int]] = [{}]
        accept = [False]
        self.saturated = False
        for value in values:
            state = 0
            for ch in value[:MAX_VALUE_CHARS]:
                following = goto[state].get(ch)
                if following is None:
                    if len(goto) >= MAX_MATCHER_STATES:
                        self.saturated = True
                        break
                    following = len(goto)
                    goto.append({})
                    accept.append(False)
                    goto[state][ch] = following
                state = following
            if self.saturated:
                break
            if state:
                accept[state] = True
        fail = [0] * len(goto)
        queue = deque(goto[0].values())
        while queue:
            state = queue.popleft()
            for ch, child in goto[state].items():
                queue.append(child)
                back = fail[state]
                while back and ch not in goto[back]:
                    back = fail[back]
                target = goto[back].get(ch, 0)
                fail[child] = target if target != child else 0
                if accept[fail[child]]:
                    accept[child] = True
        self._goto = goto
        self._fail = fail
        self._accept = accept
        self._empty = len(goto) == 1

    def any_in(self, folded: str) -> bool:
        """Whether a value occurs in ``folded`` (a text that ``fold`` made)."""
        if self.saturated:
            return True
        if self._empty:
            return False
        goto, fail, accept = self._goto, self._fail, self._accept
        state = 0
        for ch in folded:
            while True:
                following = goto[state].get(ch)
                if following is not None:
                    state = following
                    break
                if not state:
                    break
                state = fail[state]
            if accept[state]:
                return True
        return False


@dataclass(frozen=True)
class Privacy:
    """The Privacy_Record of one build. Every field is data; nothing here reads a file or runs git."""

    tracked: frozenset[str] = frozenset()  # the Tracked_List, "/" separated
    identifiers: frozenset[str] = frozenset()  # the Identifier_Set (Python NAMEs of the tracked source and patches)
    logins: frozenset[str] = frozenset()  # the lower-case atoms of the Login_Names
    private_values: tuple[str, ...] = ()  # the Known_Private_Values, folded
    fixed_atoms: frozenset[str] = frozenset()  # Generator_Atoms of the providers of the build (lower case)
    fixed_characters: frozenset[str] = frozenset()  # visible non-ASCII characters of those providers
    # The digests that the build tracks: each commit id of a record and its 12-character prefix, the
    # sha256 and the Run_Id of each Source_Record, and the sha256 of each generated file.
    digests: frozenset[str] = frozenset()
    labels: frozenset[str] = frozenset()  # the exact labels that the Providers of the build generate (R01)
    # Word atoms (lower case) of text that is already public in the repository (``publicsrc``): committed specs,
    # exhibit folders and the pinned cachetools context, and the ids of their diff ``index`` lines.
    public_atoms: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "tracked", clean_tracked(self.tracked))
        object.__setattr__(self, "identifiers", frozenset(self.identifiers))
        object.__setattr__(self, "logins", frozenset(a.lower() for a in self.logins if a))
        object.__setattr__(self, "private_values", tuple(v for v in dict.fromkeys(self.private_values) if len(v) >= 4))
        object.__setattr__(self, "fixed_atoms", frozenset(a.lower() for a in self.fixed_atoms))
        object.__setattr__(self, "fixed_characters", frozenset(self.fixed_characters))
        object.__setattr__(self, "digests", frozenset(d for d in self.digests if is_digest(d)))
        object.__setattr__(self, "labels", frozenset(label for label in self.labels if is_label(label)))
        object.__setattr__(self, "public_atoms", frozenset(a.lower() for a in self.public_atoms if a))

    # -- sets ---------------------------------------------------------------

    @functools.cached_property
    def tracked_atoms(self) -> frozenset[str]:
        found: set[str] = set()
        for path in self.tracked:
            found.update(split_atoms(path))
        return frozenset(found)

    @functools.cached_property
    def private_matcher(self) -> PrivateValueMatcher:
        """The automaton of the Known_Private_Values, built once for this record."""
        return PrivateValueMatcher(self.private_values)

    def with_tracked(self, paths: Iterable[str]) -> "Privacy":
        return dataclasses.replace(self, tracked=self.tracked | clean_tracked(paths))

    def with_fixed(self, atoms: Iterable[str], characters: Iterable[str] = ()) -> "Privacy":
        """This record and the fixed strings of the providers of the build (one more allowed class)."""
        return dataclasses.replace(
            self,
            fixed_atoms=self.fixed_atoms | frozenset(atoms),
            fixed_characters=self.fixed_characters | frozenset(characters),
        )

    def with_digests(self, values: Iterable[str]) -> "Privacy":
        """This record and the digests ``values`` (each one of the form of ``is_digest``)."""
        return dataclasses.replace(self, digests=self.digests | frozenset(values))

    def with_labels(self, labels: Iterable[str]) -> "Privacy":
        """This record and the generated labels ``labels`` (each one of the form of ``is_label``)."""
        return dataclasses.replace(self, labels=self.labels | frozenset(labels))

    def merged(self, other: "Privacy") -> "Privacy":
        return dataclasses.replace(
            self,
            tracked=self.tracked | other.tracked,
            identifiers=self.identifiers | other.identifiers,
            logins=self.logins | other.logins,
            private_values=self.private_values + other.private_values,
            fixed_atoms=self.fixed_atoms | other.fixed_atoms,
            fixed_characters=self.fixed_characters | other.fixed_characters,
            digests=self.digests | other.digests,
            labels=self.labels | other.labels,
            public_atoms=self.public_atoms | other.public_atoms,
        )

    # -- rules --------------------------------------------------------------

    def is_login(self, atom: str) -> bool:
        return atom.lower() in self.logins

    def has_login(self, text: str) -> bool:
        return any(self.is_login(atom) for atom in split_atoms(text))

    def allowed(self, atom: str) -> bool:
        """Whether ``atom`` may pass the Redaction (Requirement 15.11 and 15.12).

        In this order: never an atom of a Login_Name; a digest that this record holds; never
        any other hexadecimal token (``hex_token``), whatever list holds it; a label that a Provider of
        the build generated; a number; a NAME of the Identifier_Set; the ISO ``T`` joint; a Python, pytest,
        wordlist, Generator_Atom or Public_Source_Atom word.
        """
        if self.is_login(atom):
            return False
        if atom in self.digests:
            return True
        if hex_token(atom):
            return False
        if all(ch in DIGITS for ch in atom):
            return True
        if atom in self.labels or atom in self.identifiers:
            return True
        if _iso_joint(atom):
            return True
        low = atom.lower()
        return low in _LOWER_BASE or low in generator.atoms() or low in self.fixed_atoms or low in self.public_atoms

    def scan_allowed(self, atom: str) -> bool:
        """``allowed``, and the pieces of a tracked path, which the Redaction passes as a whole."""
        if self.is_login(atom) or (hex_token(atom) and atom not in self.digests):
            return False
        return self.allowed(atom) or atom in self.tracked_atoms


EMPTY = Privacy()
_ACTIVE: contextvars.ContextVar[Privacy] = contextvars.ContextVar("redrabbit_report_privacy", default=EMPTY)


def current() -> Privacy:
    """The Privacy_Record in force (empty outside ``using``)."""
    return _ACTIVE.get()


@contextmanager
def using(privacy: Privacy) -> Iterator[Privacy]:
    """Make ``privacy`` the record of ``redact``, ``h``, ``pre`` and ``criterion`` inside the block."""
    token = _ACTIVE.set(privacy)
    try:
        yield privacy
    finally:
        _ACTIVE.reset(token)


def _strings_of(method: object) -> list[str]:
    """The strings that the optional Provider method ``method`` returns (none when it has no such method)."""
    if not callable(method):
        return []
    return [value for value in method() if isinstance(value, str)]


def of_providers(providers: Iterable[object]) -> Privacy:
    """What the Providers of a build add to its Privacy_Record (Requirement 15.11 and 15.13).

    The Generator_Atoms and the visible non-ASCII characters of the package of each Provider (read
    with ``ast`` by ``generator.provider_strings``); the labels that it generates (its optional
    ``labels()``); the digests of each of its Source_Records (``sources()``); and each commit id of
    its records that its pages show, with its 12-character prefix (its optional ``commits()``). A
    label or a digest of another form is dropped, so no word passes this way.
    """
    providers = tuple(providers)
    atoms, characters = generator.provider_strings(providers)
    labels: set[str] = set()
    digests: set[str] = set()
    for provider in providers:
        labels.update(_strings_of(getattr(provider, "labels", None)))
        for commit in _strings_of(getattr(provider, "commits", None)):
            digests |= commit_digests(commit)
        sources = getattr(provider, "sources", None)
        for info in (sources() if callable(sources) else ()):
            digests.update(v for v in (getattr(info, "sha256", None), getattr(info, "run_id", None)) if isinstance(v, str))
    return Privacy(fixed_atoms=atoms, fixed_characters=characters, labels=frozenset(labels), digests=frozenset(digests))


@functools.cache
def extra_characters() -> frozenset[str]:
    """The visible non-ASCII characters that the Site_Builder's own fixed strings hold, and U+FFFD."""
    return generator.characters() | frozenset(REPLACEMENT)
