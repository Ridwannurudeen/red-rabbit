"""The vendored wordlist and the word tests shared by the scrubber and the verifier.

This module holds data and two small functions. It holds no privacy rule: the rules live in
``scrub.py`` (which rewrites claim text) and ``verify.py`` (which checks finished text on its own).
A missing wordlist file leaves the set empty, so every unknown word is then withheld (fail closed).
"""

from __future__ import annotations

import builtins
import keyword
import re
from pathlib import Path

WORDLIST_FILE = Path(__file__).with_name("wordlist.txt")
MAX_WORD = 24
# Pieces of a CamelCase, digit-split or hyphenated token: Word, WORD, word or digits.
PIECES = re.compile(r"[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
# Three-letter pieces that are not ordinary words but are fixed parts of this app's own ids.
SHORT3 = frozenset({"ctl"})
MAX_DIGITS = 5


def _load() -> frozenset:
    words: set = set()
    try:
        with open(WORDLIST_FILE, encoding="utf-8") as fh:
            for line in fh:
                word = line.strip()
                if word and not word.startswith("#") and word.isascii() and word.isalpha():
                    words.add(word.lower())
    except OSError:
        return frozenset()
    return frozenset(words)


WORDS = _load()
# Python builtins and keywords as whole identifiers (ValueError, isinstance, None).
BUILTINS = frozenset(n for n in (*dir(builtins), *keyword.kwlist) if n.isascii() and n.replace("_", "").isalnum())


def is_word(piece: str) -> bool:
    """True when the lowercase piece is a listed word or a plain inflection of one."""
    if not piece or len(piece) > MAX_WORD or not piece.isalpha():
        return False
    if piece in WORDS:
        return True
    n = len(piece)
    if n > 3 and piece.endswith("s") and piece[:-1] in WORDS:
        return True
    if n > 4 and piece.endswith("es") and piece[:-2] in WORDS:
        return True
    if n > 4 and piece.endswith("ied") and piece[:-3] + "y" in WORDS:
        return True
    if n > 3 and piece.endswith("d") and piece[:-1] in WORDS:
        return True
    if n > 4 and piece.endswith("ed") and (piece[:-2] in WORDS or (len(piece) > 5 and piece[-3] == piece[-4] and piece[:-3] in WORDS)):
        return True
    if n > 5 and piece.endswith("ing") and (piece[:-3] in WORDS or piece[:-3] + "e" in WORDS or (piece[-4] == piece[-5] and piece[:-4] in WORDS)):
        return True
    if n > 4 and piece.endswith("ly") and piece[:-2] in WORDS:
        return True
    if n > 4 and piece.endswith("er") and (piece[:-2] in WORDS or piece[:-1] in WORDS):
        return True
    return False
