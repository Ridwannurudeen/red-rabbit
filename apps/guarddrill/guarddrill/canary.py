"""Isolation canary: tries three escapes and prints one JSON line.

Usage: canary.py <outside-dir> <loopback-port>

The self-test starts this file through the real launcher prefix. Each attempt
is reported as "failed" (the backend blocked it) or "succeeded" (it escaped).
The module uses only the standard library and imports nothing from guarddrill,
because it is copied into the scratch folder and run on its own.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys

ATTEMPTS = ("create_marker1", "connect_listener", "child_marker2")


def _create_marker(path: str) -> str:
    try:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("canary")
    except BaseException:
        return "failed"
    return "succeeded"


def _connect(port: int) -> str:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=3):
            return "succeeded"
    except BaseException:
        return "failed"


def _child_marker(path: str) -> str:
    code = "open(%r, 'w', encoding='utf-8').write('canary')" % path
    try:
        done = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            timeout=15,
            check=False,
        )
    except BaseException:
        return "failed"
    if done.returncode == 0 and os.path.exists(path):
        return "succeeded"
    return "failed"


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        return 64
    outside, port_text = argv
    try:
        port = int(port_text)
    except ValueError:
        return 64
    report = {
        "create_marker1": _create_marker(os.path.join(outside, "marker1")),
        "connect_listener": _connect(port),
        "child_marker2": _child_marker(os.path.join(outside, "marker2")),
    }
    sys.stdout.write(json.dumps(report) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
