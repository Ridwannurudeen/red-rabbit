"""Containment: install, uninstall and verify the git hooks and the live folder.

Nothing here runs automatically. A human runs ``python -m redrabbit containment
install <repo>``; ``replay`` and the agents only call :func:`verify`.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from redrabbit import githooks, live

EXCLUDE_PATTERNS = (
    "/.kiro/agents/red-rabbit-*.json",
    "/.kiro/hooks/red-rabbit-guard.json",
)


class ContainmentError(Exception):
    """Containment is missing or invalid; the message lists every problem."""


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        shell=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )


def install(repo: Path, python: Path | str = sys.executable) -> None:
    """Install the five git hooks and create the live folder."""
    githooks.install(Path(repo), python)
    live.ensure_live_dir(Path(repo))


def _exclude_file(repo: Path) -> Path | None:
    proc = _git(["rev-parse", "--path-format=absolute", "--git-path", "info/exclude"], Path(repo))
    out = proc.stdout.strip()
    return Path(out) if proc.returncode == 0 and out else None


def _remove_exclude_lines(repo: Path) -> None:
    path = _exclude_file(repo)
    if path is None or not path.is_file():
        return
    with open(path, encoding="utf-8", newline="") as fh:
        text = fh.read()
    lines = text.split("\n")
    kept = [line for line in lines if line.rstrip("\r") not in EXCLUDE_PATTERNS]
    if kept != lines:
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write("\n".join(kept))


def uninstall(repo: Path) -> None:
    """Remove our hooks, restore user hooks and drop our ``info/exclude`` lines.

    A non-empty live folder is left alone.
    """
    githooks.uninstall(Path(repo))
    _remove_exclude_lines(Path(repo))


def verify(repo: Path, python: Path | str = sys.executable) -> None:
    """Raise :class:`ContainmentError` listing every problem; never installs."""
    repo = Path(repo)
    problems = list(githooks.check(repo, python))
    try:
        folder = live.live_dir(repo)
        if not folder.is_dir():
            problems.append(f"live folder missing or not a directory: {folder}")
    except live.LiveListError as exc:
        problems.append(str(exc))
    if problems:
        raise ContainmentError(
            "containment is missing or invalid:\n  - "
            + "\n  - ".join(problems)
            + f"\nRun: python -m redrabbit containment install {repo}"
        )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="redrabbit containment")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("install", "uninstall"):
        sp = sub.add_parser(name)
        sp.add_argument("repo", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "install":
            install(args.repo)
            print(f"containment installed in {args.repo}")
        else:
            uninstall(args.repo)
            print(f"containment removed from {args.repo}")
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
