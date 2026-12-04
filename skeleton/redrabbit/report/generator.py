"""The Generator_Atoms: the words of the Site_Builder's own fixed strings (Requirement 15.11).

The Site_Builder writes headings, labels, legends, CSS and file names of its own. Those strings
are not record text, so their atoms form one allowed class. They are read once per process, with
``ast``, from the string constants of the modules that build the pages. Docstrings are skipped:
they describe the code and are never written to a page. No regular expression is used.
"""

from __future__ import annotations

import ast
import functools
import sys
import unicodedata
from collections.abc import Iterable
from pathlib import Path

from redrabbit.report.sources import read_text_file

ATOM_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")

_REPORT = Path(__file__).resolve().parent
_ENGINE = _REPORT.parent
# Modules outside the package whose fixed text reaches a page.
_ENGINE_MODULES = ("maphtml.py", "mapview.py", "maptext.py", "promisemap.py")
# Data and privacy modules write no page text (their strings are messages, names and tables).
_DATA_MODULES = frozenset(
    {"_words.py", "generator.py", "allow.py", "redact.py", "scan.py", "privacyfile.py", "publicsrc.py", "logo.py", "cli.py", "__main__.py"}
)
TOKEN_ATOMS = frozenset({"redacted", "path", "email", "credits"})


def _split_atoms(text: str) -> set[str]:
    found: set[str] = set()
    start = -1
    for index, ch in enumerate(text):
        if ch in ATOM_CHARS:
            if start < 0:
                start = index
        elif start >= 0:
            found.add(text[start:index])
            start = -1
    if start >= 0:
        found.add(text[start:])
    return found


def _docstring_nodes(tree: ast.AST) -> set[int]:
    skipped: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr):
                value = body[0].value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    skipped.add(id(value))
    return skipped


def _module_files() -> list[Path]:
    files = [path for path in sorted(_REPORT.glob("*.py")) if path.name not in _DATA_MODULES]
    files.extend(_ENGINE / name for name in _ENGINE_MODULES)
    return files


def _strings_of(files: list[Path]) -> tuple[frozenset[str], frozenset[str]]:
    atoms: set[str] = set()
    characters: set[str] = set()
    for path in files:
        try:
            tree = ast.parse(read_text_file(path, 2_000_000, f"generator source {path.name}"))
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:  # fail closed: no source, no allowed words
            raise RuntimeError(f"cannot read the generator strings of {path.name}: {exc}") from exc
        skipped = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skipped:
                atoms |= _split_atoms(node.value)
                characters.update(ch for ch in node.value if not ch.isascii())
    return frozenset(a.lower() for a in atoms), frozenset(characters)


@functools.cache
def _read() -> tuple[frozenset[str], frozenset[str]]:
    atoms, characters = _strings_of(_module_files())
    return atoms | TOKEN_ATOMS, characters


def _visible(characters: frozenset[str]) -> frozenset[str]:
    return frozenset(ch for ch in characters if unicodedata.category(ch)[0] in "LMNPS")


@functools.cache
def package_strings(folder: Path) -> tuple[frozenset[str], frozenset[str]]:
    """The lower-case atoms and the visible non-ASCII characters of the string constants of the
    modules of ``folder`` (docstrings excluded)."""
    atoms, characters = _strings_of(sorted(folder.glob("*.py")))
    return atoms, _visible(characters)


def provider_strings(providers: Iterable[object]) -> tuple[frozenset[str], frozenset[str]]:
    """The Generator_Atoms and visible characters of the packages that define ``providers``.

    A provider (the Guard_Site_Builder) writes fixed labels of its own. Its package is found from
    the module of its class, so this package imports nothing from an application: the
    application hands its provider in, and the provider's own source is read with ``ast``.
    A provider whose package cannot be found adds nothing (fail closed: its labels are refused).
    """
    atoms: set[str] = set()
    characters: set[str] = set()
    for provider in providers:
        module = sys.modules.get(type(provider).__module__)
        source = getattr(module, "__file__", None)
        if not source:
            continue
        folder = Path(source).resolve().parent
        found_atoms, found_characters = package_strings(folder)
        atoms |= found_atoms
        characters |= found_characters
    return frozenset(atoms), frozenset(characters)


def atoms() -> frozenset[str]:
    """The lower-case atoms of the fixed strings of the Site_Builder."""
    return _read()[0]


def characters() -> frozenset[str]:
    """The non-ASCII characters of those strings that are visible (letters, symbols, punctuation).

    A format, control, separator or other invisible character is never allowed, even when a fixed
    string holds one.
    """
    return _visible(_read()[1])
