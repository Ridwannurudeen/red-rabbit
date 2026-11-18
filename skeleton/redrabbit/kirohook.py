"""The Kiro ``PreToolUse`` hook written into an agent worktree.

The hook command is a fail-closed wrapper around ``_guard.py kiro``: it exits 0
only when the guard exits 0, and 2 for every other outcome (missing interpreter,
missing script, crash). Nothing here writes into the replay target's own
working tree or edits a ``.gitignore``.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from redrabbit import containment
from redrabbit.githooks import GUARD_PATH, sh_quote

HOOK_FILE = ".kiro/hooks/red-rabbit-guard.json"
PROBE_TOOL = "red_rabbit_preflight_probe"


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        shell=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )


_CMD_UNSAFE = frozenset(' \t\r\n"&|<>^%!()\',;=`')


def _short_name(path: str) -> str:
    """8.3 form of an existing Windows path (``""`` when unavailable)."""
    import ctypes

    buf = ctypes.create_unicode_buffer(32768)
    n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, len(buf))  # type: ignore[attr-defined]
    return buf.value if 0 < n < len(buf) else ""


def _win_arg(value: Path | str) -> str:
    """A path that survives both ``cmd /c`` and PowerShell ``-Command`` without quotes.

    The two shells toggle quote state differently, so no quoting is shared by
    both. A path with spaces or shell characters is therefore rewritten to its
    8.3 short form (the deepest existing ancestor is shortened, the rest is
    appended). When that is not possible a ``ValueError`` says so.
    """
    text = str(value)
    if not any(c in _CMD_UNSAFE for c in text):
        return text
    head, tail = text, []
    while head and not os.path.exists(head):
        parent, name = os.path.split(head)
        if parent == head:
            break
        tail.insert(0, name)
        head = parent
    short = _short_name(head) if head and os.path.exists(head) else ""
    result = os.path.join(short, *tail) if short else ""
    if not result or any(c in _CMD_UNSAFE for c in result):
        raise ValueError(
            f"cannot build a Windows hook command for {text!r}: it needs an 8.3 short "
            "name without shell characters (is 8.3 name creation disabled on this volume?)"
        )
    return result

def build_command(
    python: Path | str,
    guard: Path | str,
    live_dir: Path | str,
    heartbeat: Path | str,
    write_root: Path | str | None = None,
) -> str:
    """The fail-closed wrapper: ``sh -c`` on Linux, ``cmd /d /c`` on Windows."""
    parts = [python, "-I", guard, "kiro", "--live-dir", live_dir, "--heartbeat", heartbeat]
    if write_root is not None:
        parts += ["--write-root", write_root]
    for value in parts:
        if any(c in str(value) for c in "\r\n"):
            raise ValueError(f"path contains a newline: {str(value)!r}")
    literal = {1, 3, 4, 6} | ({8} if write_root is not None else set())  # -I, kiro, flags
    if sys.platform == "win32":
        words = [str(v) if i in literal else _win_arg(v) for i, v in enumerate(parts)]
        return 'cmd /d /c "' + " ".join(words) + ' && exit /b 0 || exit /b 2"'
    words = [str(v) if i in literal else sh_quote(v) for i, v in enumerate(parts)]
    inner = " ".join(words) + " && exit 0; exit 2"
    return "sh -c " + sh_quote(inner)


def _is_agent_worktree(path: Path) -> bool:
    """True for an existing linked worktree (not the main checkout, not a plain folder)."""
    if not path.is_dir():
        return False
    top = _git(["rev-parse", "--path-format=absolute", "--show-toplevel"], path)
    git_dir = _git(["rev-parse", "--path-format=absolute", "--git-dir"], path)
    common = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], path)
    if top.returncode or git_dir.returncode or common.returncode:
        return False
    if os.path.normcase(os.path.realpath(top.stdout.strip())) != os.path.normcase(
        os.path.realpath(path)
    ):
        return False
    return os.path.normcase(os.path.realpath(git_dir.stdout.strip())) != os.path.normcase(
        os.path.realpath(common.stdout.strip())
    )


def write(
    worktree: Path,
    python: Path | str,
    guard: Path | str,
    live_dir: Path | str,
    heartbeat: Path | str,
    write_root: Path | str | None = None,
) -> Path:
    """Write the hook file into ``worktree``, which must be a linked (agent) worktree."""
    worktree = Path(worktree)
    if not _is_agent_worktree(worktree):
        raise ValueError(f"not an agent worktree: {worktree}")
    command = build_command(python, guard, live_dir, heartbeat, write_root)
    doc = {
        "version": "v1",
        "hooks": [
            {
                "name": "red-rabbit-guard",
                "trigger": "PreToolUse",
                "matcher": "*",
                "action": {"type": "command", "command": command},
            }
        ],
    }
    path = worktree / HOOK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    return path


def exclude(worktree: Path, paths: list[str] | tuple[str, ...] = containment.EXCLUDE_PATTERNS) -> None:
    """Append exact patterns to ``info/exclude`` (shared by linked worktrees), once each."""
    proc = _git(["rev-parse", "--path-format=absolute", "--git-path", "info/exclude"], Path(worktree))
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ValueError(f"cannot locate info/exclude from {worktree}: {proc.stderr.strip()}")
    target = Path(proc.stdout.strip())
    text = ""
    if target.is_file():
        with open(target, encoding="utf-8", newline="") as fh:
            text = fh.read()
    present = {line.rstrip("\r") for line in text.split("\n")}
    missing = [p for p in paths if p not in present]
    if not missing:
        return
    if text and not text.endswith("\n"):
        text += "\n"
    text += "".join(p + "\n" for p in missing)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def preflight(command: str, cwd: Path, heartbeat: Path | str | None = None) -> bool:
    """Run ``command`` with a payload for a non-allowlisted tool; True only for exit 2.

    The probe needs a non-empty live list to be refused, so call it after the
    agent's live entry is registered. With ``heartbeat`` given, the file must
    also appear: a wrapper that exits 2 because the guard never started (wrong
    interpreter, missing script) is not a working hook.
    """
    if heartbeat is not None:
        try:
            os.unlink(heartbeat)
        except FileNotFoundError:
            pass
    payload = json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "cwd": str(cwd),
            "tool_name": PROBE_TOOL,
            "tool_input": {},
        }
    )
    # The command starts with its own interpreter (``cmd /d /c`` or ``sh -c``), so it
    # runs as it stands: a string on Windows (CreateProcess), split words elsewhere.
    argv = command if sys.platform == "win32" else shlex.split(command)
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd),
            input=payload,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if proc.returncode != 2:
        return False
    return heartbeat is None or os.path.exists(heartbeat)
