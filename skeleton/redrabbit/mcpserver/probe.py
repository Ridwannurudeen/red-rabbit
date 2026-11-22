"""Handshake_Probe: a small MCP client that checks an installed server.

Run as ``python -m redrabbit.mcpserver.probe <command> [args...]``. It is a
client, so it may print a human summary to standard output.
"""

from __future__ import annotations

import json
import queue
import shutil
import subprocess
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass

PROBE_PROTOCOL_VERSION = "2025-06-18"
EXIT_WAIT_SECONDS = 30.0

_EOF = object()


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    protocol_version: str | None
    server_name: str | None
    server_version: str | None
    tool_names: tuple[str, ...]
    problems: tuple[str, ...]  # empty when ok


def _fail(problems: list[str], protocol_version=None, name=None, version=None,
          tools: tuple[str, ...] = ()) -> ProbeResult:
    return ProbeResult(False, protocol_version, name, version, tools, tuple(problems))


def _pump(stream, q: "queue.Queue") -> None:
    try:
        for raw in iter(stream.readline, b""):
            q.put(raw)
    except (OSError, ValueError):
        pass
    finally:
        q.put(_EOF)


def _drain(stream, sink: list) -> None:
    try:
        for raw in iter(stream.readline, b""):
            sink.append(raw)
    except (OSError, ValueError):
        pass


def _send(proc: subprocess.Popen, message: dict) -> None:
    # Binary pipe: text mode on Windows would turn LF into CRLF, which the
    # protocol forbids.
    data = json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("utf-8") + b"\n"
    proc.stdin.write(data)
    proc.stdin.flush()


def _read_answer(q: "queue.Queue", timeout: float, what: str, want_id: int):
    """Return (message, problem). Exactly one of them is None."""
    try:
        raw = q.get(timeout=timeout)
    except queue.Empty:
        return None, f"no line arrived within {timeout:g} seconds after {what}"
    if raw is _EOF:
        return None, f"the process closed standard output before answering {what}"
    text = raw.decode("utf-8", errors="replace").rstrip("\n")
    try:
        msg = json.loads(text)
    except ValueError:
        return None, f"standard output line is not JSON after {what}: {text[:200]!r}"
    if not isinstance(msg, dict):
        return None, f"standard output line is not one JSON object after {what}: {text[:200]!r}"
    if "error" in msg:
        err = msg["error"]
        if isinstance(err, dict):
            return None, f"{what} answered with a protocol error {err.get('code')}: {err.get('message')}"
        return None, f"{what} answered with a protocol error: {err!r}"
    if msg.get("id") != want_id:
        return None, f"the answer to {what} has id {msg.get('id')!r}, expected {want_id}"
    if not isinstance(msg.get("result"), dict):
        return None, f"the answer to {what} has no result object"
    return msg["result"], None


def run_probe(argv: Sequence[str], timeout: float = 15.0) -> ProbeResult:
    argv = list(argv)
    if not argv:
        return _fail(["no command given"])
    exe = shutil.which(argv[0])
    if exe is None:
        return _fail([
            f"command not found: {argv[0]!r}. Use the absolute path of the console "
            "script (where.exe <name> on Windows, command -v <name> on Linux)."
        ])
    try:
        proc = subprocess.Popen(
            [exe, *argv[1:]], shell=False,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    except OSError as exc:
        return _fail([f"could not start {exe!r}: {exc}"])

    out_q: queue.Queue = queue.Queue()
    err_lines: list = []
    threading.Thread(target=_pump, args=(proc.stdout, out_q), daemon=True).start()
    threading.Thread(target=_drain, args=(proc.stderr, err_lines), daemon=True).start()

    problems: list[str] = []
    proto = name = version = None
    tools: tuple[str, ...] = ()
    try:
        _send(proc, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": PROBE_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "redrabbit-probe", "version": "1"},
            },
        })
        res, problem = _read_answer(out_q, timeout, "initialize", 1)
        if problem:
            problems.append(problem)
        else:
            proto = res.get("protocolVersion")
            info = res.get("serverInfo")
            if isinstance(info, dict):
                name, version = info.get("name"), info.get("version")
            _send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
            _send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            res, problem = _read_answer(out_q, timeout, "tools/list", 2)
            if problem:
                problems.append(problem)
            elif not isinstance(res.get("tools"), list):
                problems.append("the tools/list answer lacks a tools list")
            else:
                names = []
                for tool in res["tools"]:
                    if isinstance(tool, dict) and isinstance(tool.get("name"), str):
                        names.append(tool["name"])
                    else:
                        problems.append(f"a tools/list entry has no name: {tool!r}")
                tools = tuple(names)
    except (OSError, ValueError) as exc:
        problems.append(f"the process closed standard input early: {exc}")

    try:
        proc.stdin.close()
    except OSError:
        pass
    try:
        code = proc.wait(timeout=EXIT_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        problems.append(f"the process did not exit within {EXIT_WAIT_SECONDS:g} seconds after standard input closed")
    else:
        if code != 0:
            tail = b"".join(err_lines).decode("utf-8", errors="replace").strip()[-300:]
            problems.append(f"the process exited with code {code}" + (f"; stderr: {tail}" if tail else ""))
    # Remaining standard output after the two answers must also be JSON objects.
    while True:
        try:
            raw = out_q.get(timeout=1.0)
        except queue.Empty:
            break
        if raw is _EOF:
            break
        try:
            extra = json.loads(raw.decode("utf-8", errors="replace"))
            if not isinstance(extra, dict):
                raise ValueError
        except ValueError:
            problems.append(f"a standard output line is not one JSON object: {raw[:200]!r}")
    for stream in (proc.stdout, proc.stderr):
        try:
            stream.close()
        except OSError:
            pass
    if problems:
        return _fail(problems, proto, name, version, tools)
    return ProbeResult(True, proto, name, version, tools, ())


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: python -m redrabbit.mcpserver.probe <command> [args...]", file=sys.stderr)
        return 2
    result = run_probe(args)
    if result.server_name is not None:
        print(f"server: {result.server_name} {result.server_version}")
    if result.protocol_version is not None:
        print(f"protocol: {result.protocol_version}")
    for tool in result.tool_names:
        print(f"tool: {tool}")
    if result.ok:
        print("PASS")
        return 0
    for problem in result.problems:
        print(f"problem: {problem}")
    print("FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
