"""JSON-RPC line codec for the MCP stdio transport.

One message is one UTF-8 JSON object followed by one LF. Pure functions plus a
bounded line reader. Nothing here touches the file system or a child process.
"""

from __future__ import annotations

import json
from typing import BinaryIO

from redrabbit.mcpserver.consts import MAX_LINE_BYTES

ERR_PARSE = -32700
ERR_REQUEST = -32600
ERR_METHOD = -32601
ERR_PARAMS = -32602
ERR_NOT_INITIALIZED = -32002

_CHUNK = 65536


class LineError(Exception):
    """A line that cannot be turned into a message. Carries the JSON-RPC code."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class OverlongLine(LineError):
    """A Request_Line longer than MAX_LINE_BYTES. It was consumed to its LF."""

    def __init__(self) -> None:
        super().__init__(ERR_REQUEST, "request line is longer than the limit")


def encode_line(message: dict) -> bytes:
    """Return the message as one compact UTF-8 line ending in LF alone.

    json.dumps never leaves a CR or an LF inside the text. U+2028 and U+2029 are
    escaped by hand because some line readers split on them.
    """
    text = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    text = text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return (text + "\n").encode("utf-8")


def is_blank(raw: bytes) -> bool:
    """True for an empty line or one that holds only white space."""
    return raw.strip() == b""


def decode_line(raw: bytes) -> object:
    """Parse one Request_Line (without its LF). Raises LineError (-32700)."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise LineError(ERR_PARSE, f"request line is not valid UTF-8: {exc.reason}") from None
    try:
        return json.loads(text.strip())
    except (ValueError, RecursionError) as exc:
        raise LineError(ERR_PARSE, f"request line is not valid JSON: {type(exc).__name__}") from None


def is_request_id(value: object) -> bool:
    """True only for a str or an int that is not a bool."""
    return isinstance(value, (str, int)) and not isinstance(value, bool)


class LineReader:
    """Bounded line reader over a binary stream."""

    def __init__(self, stream: BinaryIO, max_bytes: int = MAX_LINE_BYTES) -> None:
        self._stream = stream
        self._max = max_bytes

    def read(self) -> bytes | None:
        """Return the next line without its LF, or None at end of file.

        Raises OverlongLine after consuming a line longer than the limit, so the
        next call reads the next line. Memory stays bounded by the limit.
        """
        chunk = self._stream.readline(self._max + 1)
        if not chunk:
            return None
        if chunk.endswith(b"\n"):
            body = chunk[:-1]
            if len(body) > self._max:
                raise OverlongLine()
            return body
        if len(chunk) > self._max:
            while True:
                rest = self._stream.readline(_CHUNK)
                if not rest or rest.endswith(b"\n"):
                    break
            raise OverlongLine()
        return chunk  # last line, no LF, end of file follows


def error_response(id_: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def result_response(id_: object, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "result": result}
