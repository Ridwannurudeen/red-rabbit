"""Entry point of the Line_Server: ``redrabbit-mcp``. Takes no arguments."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from redrabbit.mcpserver.framework import Server
from redrabbit.mcpserver.jobs import JobTable

SERVER_NAME = "redrabbit"
USAGE = "usage: redrabbit-mcp (takes no arguments; speaks MCP on standard input and output)"


def package_version(dist: str = "redrabbit", pyproject: Path | None = None) -> str:
    """Version from the installed metadata, else from pyproject.toml of a checkout."""
    try:
        from importlib.metadata import PackageNotFoundError, version

        try:
            return version(dist)
        except PackageNotFoundError:
            pass
    except ImportError:
        pass
    path = pyproject or Path(__file__).resolve().parents[2] / "pyproject.toml"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            match = re.search(r'^version\s*=\s*"([^"]+)"', fh.read(), re.MULTILINE)
        if match:
            return match.group(1)
    except OSError:
        pass
    return "0.0.0"


def build_server() -> Server:
    """Build the Line_Server. Task 2.3 replaces the empty tool list with the Line tools."""
    try:
        from redrabbit.mcpserver.linetools import build_line_server  # type: ignore[import-not-found]
    except ImportError:
        return Server(SERVER_NAME, package_version(), [], JobTable())
    return build_line_server()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        sys.stderr.write(USAGE + "\n")
        sys.stderr.flush()
        return 2
    return build_server().serve(sys.stdin.buffer)


if __name__ == "__main__":
    sys.exit(main())
