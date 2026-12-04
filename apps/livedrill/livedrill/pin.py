"""The pinned exhibit as the service reads it: the pinned ``parser.py`` and the Promise_Table.

``load_pin`` reads a Context_Dir (built by ``livedrill.context``). It checks the parser against the
digest in the manifest and derives the Promise_Table from the recorded diffs with
``redrabbit.livespan``. Nothing is typed by hand.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from redrabbit import livespan

from livedrill import config

PARSER_PATH = "skeleton/redrabbit/parser.py"
MANIFEST_NAME = "manifest.json"
MANIFEST_FORMAT = "rr-livedrill-context/1"
_DIFF_NAME = re.compile(r"sc-rabbit-[0-9]+\.diff")


class PinError(ValueError):
    """The Context_Dir is missing, altered or does not agree with the records."""


@dataclass(frozen=True)
class Pin:
    parser_text: str
    functions: Mapping[str, str]  # promise id -> name of the one function it covers
    signatures: Mapping[str, str]  # function name -> signature key of the pinned function
    function_texts: Mapping[str, str]  # function name -> pinned text of the function
    module_dump: tuple[str, ...]  # ast.dump of every top-level statement that is not a function
    recorded: Mapping[str, str]  # promise id -> the recorded rabbit's whole function text


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise PinError(f"cannot read {path.name}") from exc


def module_dump(tree: ast.Module) -> tuple[str, ...]:
    """``ast.dump`` of each top-level statement that is not a function definition, in order."""
    return tuple(ast.dump(node, include_attributes=False) for node in tree.body
                 if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))


def load_pin(context_dir: Path | str) -> Pin:
    root = Path(context_dir)
    try:
        manifest = json.loads(_read(root / MANIFEST_NAME).decode("utf-8"))
        if manifest["format"] != MANIFEST_FORMAT:
            raise PinError("the manifest has another format")
        want = manifest["tree"][PARSER_PATH]
    except (KeyError, TypeError, ValueError) as exc:
        raise PinError("the manifest is not readable") from exc
    raw = _read(root / "tree" / PARSER_PATH)
    if hashlib.sha256(raw).hexdigest() != want:
        raise PinError("the pinned parser.py differs from the manifest")
    try:
        text = raw.decode("utf-8")
        tree = ast.parse(text)
    except (ValueError, SyntaxError) as exc:
        raise PinError("the pinned parser.py does not parse") from exc
    diffs_dir = root / "diffs"
    try:
        entries = json.loads(_read(diffs_dir / "rabbits.json").decode("utf-8"))["rabbits"]
        diffs = {}
        for entry in entries:
            name = entry["diff"]
            if not _DIFF_NAME.fullmatch(name):
                raise PinError("a diff has an unexpected name")
            diffs[entry["criterion"]] = _read(diffs_dir / name).decode("utf-8")
        table = livespan.promise_functions(text, diffs)
        recorded = {key: livespan.top_level_function(livespan.apply_unified_diff(text, diff), table[key]).text
                    for key, diff in diffs.items()}
    except (KeyError, TypeError, ValueError, livespan.SpanError) as exc:
        if isinstance(exc, PinError):
            raise
        raise PinError("the recorded diffs do not fit the pinned parser.py") from exc
    if tuple(sorted(table)) != tuple(sorted(config.PROMISES)):
        raise PinError("the recorded diffs do not name the six promises")
    nodes = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    names = set(table.values())
    if not names <= set(nodes):
        raise PinError("a promise names a function that is not in the pinned file")
    return Pin(
        parser_text=text,
        functions=dict(table),
        signatures={name: livespan.signature_key(nodes[name]) for name in names},
        function_texts={name: livespan.top_level_function(text, name).text for name in names},
        module_dump=module_dump(tree),
        recorded=recorded,
    )
