"""Validate a request body and build the new ``parser.py`` (requirements 2 and 3).

``validate`` is pure. It reads bytes and a ``Pin`` and returns a ``Request`` or raises
``Rejected`` with a status and a code. The message of a rejection is the fixed text that
``config.MESSAGES`` holds for the code, so no part of the request can leave through an error.
"""

from __future__ import annotations

import ast
import difflib
import json
from dataclasses import dataclass

from redrabbit import livespan

from livedrill import config
from livedrill.pin import Pin, module_dump


class Rejected(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code

    @property
    def message(self) -> str:
        return config.MESSAGES[self.code]


@dataclass(frozen=True)
class Request:
    promise: str
    source: str
    function: str
    parser_text: str  # the whole new file, built by the service
    diff: str  # unified diff of the pinned function against the source, built by the service
    source_bytes: int


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _fields(body: bytes) -> tuple[str, str]:
    if len(body) > config.MAX_BODY_BYTES:
        raise Rejected(413, "too_large")
    try:
        data = json.loads(body.decode("utf-8"), object_pairs_hook=_no_duplicates)
    except (UnicodeDecodeError, ValueError, RecursionError, MemoryError):
        raise Rejected(400, "bad_json") from None
    if not isinstance(data, dict) or set(data) != {"promise", "source"}:
        raise Rejected(400, "bad_json")
    promise, source = data["promise"], data["source"]
    if not isinstance(promise, str) or not isinstance(source, str):
        raise Rejected(400, "bad_json")
    return promise, source


def _check_text(source: str) -> int:
    try:
        raw = source.encode("utf-8")  # a lone surrogate from a JSON escape is not valid UTF-8
    except UnicodeEncodeError:
        raise Rejected(400, "bad_source") from None
    if b"\x00" in raw or not source.strip() or len(raw) > config.MAX_SOURCE_BYTES:
        raise Rejected(400, "bad_source")
    if len(livespan.split_lines(source)) > config.MAX_SOURCE_LINES:
        raise Rejected(400, "bad_source")
    return len(raw)


def _function_node(source: str) -> ast.FunctionDef:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise Rejected(400, "bad_function") from None
    if len(tree.body) != 1 or type(tree.body[0]) is not ast.FunctionDef:
        raise Rejected(400, "bad_function")  # also refuses async def, a class, an import, two functions
    node = tree.body[0]
    if node.decorator_list:
        raise Rejected(400, "bad_function")
    return node


def validate(body: bytes, pin: Pin) -> Request:
    """The ``Request`` for ``body``, or ``Rejected``."""
    promise, source = _fields(body)
    if promise not in config.PROMISES or promise not in pin.functions:
        raise Rejected(400, "bad_promise")
    size = _check_text(source)
    node = _function_node(source)
    name = pin.functions[promise]
    if livespan.signature_key(node) != pin.signatures[name]:
        raise Rejected(400, "bad_signature")
    # The server builds the file. The client never sends a path or a whole file.
    try:
        new_file = livespan.replace_span(pin.parser_text, name, source)
        tree = ast.parse(new_file)
        other = livespan.changed_function(pin.parser_text, new_file) if new_file != pin.parser_text else name
    except (livespan.SpanError, SyntaxError, ValueError, RecursionError, MemoryError):
        raise Rejected(400, "bad_file") from None
    # Defence in depth: only the one function may differ, and every other statement is the pinned one.
    if other != name or module_dump(tree) != pin.module_dump:
        raise Rejected(400, "bad_file")
    if [n.name for n in tree.body if isinstance(n, ast.FunctionDef)] != [
        n.name for n in ast.parse(pin.parser_text).body if isinstance(n, ast.FunctionDef)
    ]:
        raise Rejected(400, "bad_file")
    old = livespan.split_lines(pin.function_texts[name])
    new = livespan.split_lines(livespan.top_level_function(new_file, name).text)
    diff = "".join(difflib.unified_diff(old, new, fromfile="pinned", tofile="yours", n=3))
    return Request(promise, source, name, new_file, diff, size)
