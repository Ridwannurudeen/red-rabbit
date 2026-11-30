"""The allowlist model of the Redaction and the Output_Scan (Requirement 15).

Nothing here uses a regular expression. A string is read as chunks (runs of non-white-space) and
atoms (runs of ``[A-Za-z0-9_]``), and every decision is a set lookup.

``Privacy`` is the Privacy_Record of one build: the Tracked_List, the Identifier_Set, the
Login_Name atoms and the Known_Private_Values. The record in force is held in a context variable,
so ``h``, ``pre`` and ``criterion`` need no extra argument. Outside ``using`` the record is empty:
only numbers, digests, Python and pytest words, the vendored wordlist and the Generator_Atoms pass.
"""

from __future__ import annotations

import builtins
import contextvars
import functools
import keyword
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
DIGEST_LENGTHS = (12, 40, 64)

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
_LOWER_BASE = frozenset(
    word.lower()
    for word in (*keyword.kwlist, *keyword.softkwlist, *dir(builtins), *PYTEST_WORDS)
) | WORDS | frozenset({"a", "i"})  # the two one-letter English words, which the 2-letter minimum of the list drops


def is_digest(atom: str) -> bool:
    """A Run_Id, a commit or a sha256: lower-case hexadecimal of exactly 12, 40 or 64 characters."""
    return len(atom) in DIGEST_LENGTHS and all(ch in HEX for ch in atom)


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


def clean_tracked(paths: Iterable[str]) -> frozenset[str]:
    """The usable tracked paths and their folders: relative, printable ASCII, no white space, no backslash, no drive."""
    kept: set[str] = set()
    for raw in paths:
        if not isinstance(raw, str) or not raw:
            continue
        path = raw
        if (
            path[0] in "/~"
            or "\\" in path
            or (len(path) > 1 and path[1] == ":" and path[0].isalpha())
            or not all(ch in PRINTABLE and ch != " " for ch in path)
        ):
            continue
        kept.add(path)
        # A folder that holds a tracked file is tracked too (a spec folder is shown as a path).
        parts = path.split("/")
        for end in range(1, len(parts)):
            kept.add("/".join(parts[:end]))
    return frozenset(kept)


def fold(text: str) -> str:
    """Lower case, ``\\`` as ``/``, and each run of ``/`` as one, so two spellings of a path compare equal."""
    return "/".join(part for part in text.lower().replace("\\", "/").split("/") if part)


@dataclass(frozen=True)
class Privacy:
    """The Privacy_Record of one build. Every field is data; nothing here reads a file or runs git."""

    tracked: frozenset[str] = frozenset()  # the Tracked_List, "/" separated
    identifiers: frozenset[str] = frozenset()  # the Identifier_Set (Python NAMEs of the tracked source and patches)
    logins: frozenset[str] = frozenset()  # the lower-case atoms of the Login_Names
    private_values: tuple[str, ...] = ()  # the Known_Private_Values, folded

    def __post_init__(self) -> None:
        object.__setattr__(self, "tracked", clean_tracked(self.tracked))
        object.__setattr__(self, "identifiers", frozenset(self.identifiers))
        object.__setattr__(self, "logins", frozenset(a.lower() for a in self.logins if a))
        object.__setattr__(self, "private_values", tuple(v for v in dict.fromkeys(self.private_values) if len(v) >= 4))

    # -- sets ---------------------------------------------------------------

    @functools.cached_property
    def tracked_atoms(self) -> frozenset[str]:
        found: set[str] = set()
        for path in self.tracked:
            found.update(split_atoms(path))
        return frozenset(found)

    def with_tracked(self, paths: Iterable[str]) -> "Privacy":
        return Privacy(self.tracked | clean_tracked(paths), self.identifiers, self.logins, self.private_values)

    def merged(self, other: "Privacy") -> "Privacy":
        return Privacy(
            self.tracked | other.tracked,
            self.identifiers | other.identifiers,
            self.logins | other.logins,
            self.private_values + other.private_values,
        )

    # -- rules --------------------------------------------------------------

    def is_login(self, atom: str) -> bool:
        return atom.lower() in self.logins

    def has_login(self, text: str) -> bool:
        return any(self.is_login(atom) for atom in split_atoms(text))

    def allowed(self, atom: str) -> bool:
        """Whether ``atom`` may pass the Redaction (Requirement 15.11 and 15.12)."""
        if self.is_login(atom):
            return False
        if all(ch in DIGITS for ch in atom):
            return True
        if is_digest(atom) or atom in self.identifiers:
            return True
        low = atom.lower()
        return low in _LOWER_BASE or low in generator.atoms()

    def scan_allowed(self, atom: str) -> bool:
        """``allowed``, and the pieces of a tracked path, which the Redaction passes as a whole."""
        if self.is_login(atom):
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


@functools.cache
def extra_characters() -> frozenset[str]:
    """The visible non-ASCII characters that the Site_Builder's own fixed strings hold, and U+FFFD."""
    return generator.characters() | frozenset(REPLACEMENT)
