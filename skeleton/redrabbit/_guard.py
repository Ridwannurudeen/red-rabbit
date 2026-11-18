"""Standalone guard script run by the git hooks (and, from task 5.1, the Kiro hook).

Stdlib only and no import from ``redrabbit``, so a broken or moved package
cannot make the guard fail open. Run it as::

    python -I _guard.py git <hook-name> --live-dir <abs> [--baseline <abs>] [hook args...]

Git mode exits 0 to allow and 1 to refuse. Every unexpected error refuses.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

GIT_HOOKS = frozenset(
    {"pre-commit", "pre-push", "pre-merge-commit", "pre-applypatch", "reference-transaction"}
)
_OBJECT_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_ZERO_RE = re.compile(r"0{40}|0{64}")


def read_live(live_dir: str | None) -> tuple[str, list[str]]:
    """``("empty", [])``, ``("live", [names])`` or ``("unreadable", [reason])``. Never raises."""
    try:
        if not live_dir:
            return ("unreadable", ["no live dir given"])
        with os.scandir(live_dir) as it:
            names = sorted(entry.name for entry in it)
    except (OSError, ValueError) as exc:
        return ("unreadable", [f"{type(exc).__name__}: {exc}"])
    return ("live", names) if names else ("empty", [])


def _split_args(argv: list[str]) -> tuple[str | None, str | None, list[str]]:
    """Take ``--live-dir`` and ``--baseline`` from the front; the rest are hook arguments."""
    live_dir: str | None = None
    baseline: str | None = None
    i = 0
    while i + 1 < len(argv) and argv[i] in ("--live-dir", "--baseline"):
        if argv[i] == "--live-dir":
            live_dir = argv[i + 1]
        else:
            baseline = argv[i + 1]
        i += 2
    return live_dir, baseline, argv[i:]


def _baseline_tips(path: str | None) -> list[str] | None:
    """Tips from ``baseline.json``; ``None`` when missing, unreadable or malformed."""
    import json

    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            tips = json.load(fh)["tips"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(tips, list) or not all(
        isinstance(t, str) and _OBJECT_RE.fullmatch(t) for t in tips
    ):
        return None
    return tips


def _reference_transaction(args: list[str], stdin_bytes: bytes, baseline: str | None) -> int:
    if not args:
        return 1
    state = args[0]
    if state in ("committed", "aborted", "preparing"):
        # Git 2.46+ also calls the hook in state "preparing", before any update is
        # known and with no ref lines. The "prepared" call that follows carries them.
        return 0
    if state != "prepared":
        return 1
    text = stdin_bytes.decode("utf-8")
    news: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split(" ", 2)
        if len(parts) != 3 or not parts[2]:
            print(f"red-rabbit: malformed reference-transaction line: {line!r}", file=sys.stderr)
            return 1
        old, new, _ref = parts
        for obj in (old, new):
            if not (_OBJECT_RE.fullmatch(obj) or _ZERO_RE.fullmatch(obj)):
                print(f"red-rabbit: bad object name in line: {line!r}", file=sys.stderr)
                return 1
        if _ZERO_RE.fullmatch(new):
            continue  # a deletion
        news.append(new)
    if not news:
        return 0
    tips = _baseline_tips(baseline)
    if tips is None:
        print("red-rabbit: baseline missing or unreadable; refusing ref update", file=sys.stderr)
        return 1
    for new in dict.fromkeys(news):
        peel = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{new}^{{commit}}"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
        if peel.returncode != 0:
            print(f"red-rabbit: {new} is not a commit; refused", file=sys.stderr)
            return 1
        request = "\n".join([new, "--not", *tips]) + "\n"
        proc = subprocess.run(
            ["git", "rev-list", "-n", "1", "--stdin"],
            input=request,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
        if proc.returncode != 0 or proc.stdout.strip():
            print(f"red-rabbit: ref update to {new} reaches a new commit; refused", file=sys.stderr)
            return 1
    return 0


def git_main(argv: list[str], stdin_bytes: bytes) -> int:
    """``argv`` is ``[hook-name, --live-dir, X, [--baseline, Y], hook args...]``."""
    try:
        if not argv or argv[0] not in GIT_HOOKS:
            print(f"red-rabbit: unknown hook {argv[:1]!r}", file=sys.stderr)
            return 1
        hook = argv[0]
        live_dir, baseline, hook_args = _split_args(argv[1:])
        state, items = read_live(live_dir)
        if state == "empty":
            return 0
        if hook == "reference-transaction":
            if state == "unreadable":
                # An unreadable list still guards, but only new commits are refused.
                print(f"red-rabbit: live list unreadable: {items[0]}", file=sys.stderr)
            return _reference_transaction(hook_args, stdin_bytes, baseline)
        if state == "unreadable":
            print(f"red-rabbit: live list unreadable: {items[0]}", file=sys.stderr)
        else:
            print("red-rabbit: a rabbit is live: " + ", ".join(items), file=sys.stderr)
        return 1
    except BaseException as exc:  # noqa: BLE001 - every error refuses
        try:
            print(f"red-rabbit: guard error: {type(exc).__name__}: {exc}", file=sys.stderr)
        except BaseException:  # noqa: BLE001
            pass
        return 1


def _main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "git":
        return git_main(argv[1:], sys.stdin.buffer.read())
    print(f"red-rabbit: unknown guard mode {argv[:1]!r}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    try:
        code = _main()
    except BaseException:  # noqa: BLE001
        code = 1
    sys.exit(code)
