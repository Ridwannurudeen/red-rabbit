"""Test client for an MCP Server started as a child process.

The Server is started with an argument list and shell=False. Pipes are binary so a
test can send bytes that are not valid UTF-8; lines read back are decoded with
errors="replace". A thread drains standard error so the child never blocks.
"""

from __future__ import annotations

import json
import queue
import subprocess
import tempfile
import threading
from pathlib import Path

import pytest

READ_TIMEOUT = 30.0


def assert_no_onedrive(path: str | Path) -> None:
    assert "onedrive" not in str(path).lower(), f"path is under OneDrive: {path}"


@pytest.fixture
def tmp_no_onedrive():
    """The system temporary directory, asserted to be outside OneDrive."""
    base = tempfile.gettempdir()
    assert_no_onedrive(base)
    with tempfile.TemporaryDirectory(prefix="rr-mcp-") as made:
        assert_no_onedrive(made)
        yield Path(made)


class McpClient:
    def __init__(self, argv: list[str], env: dict[str, str] | None = None,
                 cwd: str | Path | None = None) -> None:
        self.proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            shell=False, env=env, cwd=None if cwd is None else str(cwd),
        )
        self.stdout_bytes = bytearray()
        self.stderr_lines: list[str] = []
        self._lines: queue.Queue[bytes | None] = queue.Queue()
        self._next_id = 1
        self._out = threading.Thread(target=self._pump_stdout, daemon=True)
        self._err = threading.Thread(target=self._drain_stderr, daemon=True)
        self._out.start()
        self._err.start()

    def _pump_stdout(self) -> None:
        for line in iter(self.proc.stdout.readline, b""):
            self.stdout_bytes += line
            self._lines.put(line)
        self._lines.put(None)

    def _drain_stderr(self) -> None:
        for line in iter(self.proc.stderr.readline, b""):
            self.stderr_lines.append(line.decode("utf-8", errors="replace"))

    def send_bytes(self, data: bytes) -> None:
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def send(self, message: object) -> None:
        text = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
        self.send_bytes(text.encode("utf-8") + b"\n")

    def request(self, method: str, params: dict | None = None) -> int:
        """Send a request with a fresh integer id and return the id."""
        rid = self._next_id
        self._next_id += 1
        msg: dict = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        return rid

    def read_line(self, timeout: float = READ_TIMEOUT) -> bytes | None:
        """Next raw Protocol_Line including its LF, or None at end of output.

        Raises TimeoutError when no line arrives in time.
        """
        try:
            return self._lines.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError("no protocol line within the timeout") from None

    def read_json(self, timeout: float = READ_TIMEOUT) -> dict | None:
        raw = self.read_line(timeout)
        if raw is None:
            return None
        return json.loads(raw.decode("utf-8", errors="replace"))

    def handshake(self, protocol_version: str = "2025-06-18") -> dict:
        """Send initialize, read the answer, then send notifications/initialized."""
        self.request("initialize", {
            "protocolVersion": protocol_version,
            "capabilities": {},
            "clientInfo": {"name": "test-client", "version": "0"},
        })
        answer = self.read_json()
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return answer

    def close(self, timeout: float = 30.0) -> int:
        """Close standard input, wait for exit, kill on timeout. Returns the exit code."""
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            code = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            code = self.proc.wait()
        self._out.join(5)
        self._err.join(5)
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                stream.close()
            except OSError:
                pass
        return code
