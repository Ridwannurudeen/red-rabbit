"""Standalone guard script run by the git hooks and the Kiro hook.

Stdlib only and no import from ``redrabbit``, so a broken or moved package
cannot make the guard fail open. Run it as::

    python -I _guard.py git <hook-name> --live-dir <abs> [--baseline <abs>] [hook args...]
    python -I _guard.py kiro --live-dir <abs> --heartbeat <abs> [--write-root <abs>] [--read-root <abs>]

Git mode exits 0 to allow and 1 to refuse. Kiro mode exits 0 to allow and 2 to refuse.\nEvery unexpected error refuses.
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
_REF_COMPONENT_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._+=@,-]*")


AUTO_MERGE_REF = "AUTO_MERGE"


def _is_tree(obj: str) -> bool:
    """True when ``obj`` is a tree object. ``git stash branch`` and merges write one to AUTO_MERGE."""
    proc = subprocess.run(
        ["git", "cat-file", "-t", obj],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "tree"

def _symref_target(value: str) -> str | None:
    """The full refname of a strictly valid ``ref:<refname>`` value, else ``None``.

    Git reports a symbolic-ref update (``git checkout -b``, ``git stash branch``,
    ``git symbolic-ref``) as ``<old> ref:refs/heads/x HEAD``. The refname must start
    with ``refs/`` and every component must be plain: no empty component, no
    leading dot, no ``..``, no ``@{``, no ``.lock`` suffix, no characters git bans.
    """
    if not value.startswith("ref:"):
        return None
    name = value[len("ref:"):]
    if not name.startswith("refs/") or name.endswith(("/", ".")) or "@{" in name or ".." in name:
        return None
    parts = name.split("/")
    if len(parts) < 3:
        return None
    for part in parts:
        if not _REF_COMPONENT_RE.fullmatch(part) or part.endswith(".lock") or part.endswith("."):
            return None
    return name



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
    symrefs = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split(" ", 2)
        if len(parts) != 3 or not parts[2]:
            print(f"red-rabbit: malformed reference-transaction line: {line!r}", file=sys.stderr)
            return 1
        old, new, ref = parts
        for obj in (old, new):
            if not (
                _OBJECT_RE.fullmatch(obj)
                or _ZERO_RE.fullmatch(obj)
                or _symref_target(obj) is not None
            ):
                print(f"red-rabbit: bad object name in line: {line!r}", file=sys.stderr)
                return 1
        if _symref_target(new) is not None:
            if ref != ref.strip() or any(c.isspace() for c in ref):
                print(f"red-rabbit: bad ref name in symref line: {line!r}", file=sys.stderr)
                return 1
            symrefs += 1  # a symbolic-ref update; it names a ref, never an object
            continue
        if _ZERO_RE.fullmatch(new):
            continue  # a deletion
        if ref == AUTO_MERGE_REF and _is_tree(new):
            continue  # git's merge diagnostic pseudo-ref holds a tree; no commit is reachable
        news.append(new)
    if not news and not symrefs:
        return 0
    tips = _baseline_tips(baseline)
    if tips is None:
        print("red-rabbit: baseline missing or unreadable; refusing ref update", file=sys.stderr)
        return 1
    if not news:
        return 0  # symref-only transaction, baseline readable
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

ALLOWED_TOOLS = frozenset({"read_file", "fs_write", "str_replace"})
WRITE_TOOLS = frozenset({"fs_write", "str_replace"})


def _kiro_args(argv: list[str]) -> dict[str, str]:
    """Parse ``--live-dir``, ``--heartbeat``, ``--write-root`` and ``--read-root`` pairs; ignore anything else."""
    out: dict[str, str] = {}
    i = 0
    while i + 1 < len(argv):
        if argv[i] in ("--live-dir", "--heartbeat", "--write-root", "--read-root"):
            out[argv[i][2:]] = argv[i + 1]
            i += 2
        else:
            i += 1
    return out


def _beat(path: str | None) -> None:
    """Write the heartbeat file. Best effort: a failure never changes the decision."""
    if not path:
        return
    try:
        import time

        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"{time.time()}\n")
    except BaseException:  # noqa: BLE001
        pass


def _norm(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _inside(root: str, path: str) -> bool:
    root_n, path_n = _norm(root), _norm(path)
    try:
        return os.path.commonpath([root_n, path_n]) == root_n
    except ValueError:  # different drives, or a mix of absolute and relative
        return False


def _read_allowed(root: str, payload: dict) -> str | None:
    """``None`` when a ``read_file`` payload may proceed, else the refusal reason."""
    tool_input = payload.get("tool_input")
    target = tool_input.get("path") if isinstance(tool_input, dict) else None
    if not isinstance(target, str) or not target or target != target.strip():
        return "read without a plain path"
    first = target.replace("\\", "/").split("/", 1)[0]
    if first.startswith("~") or "$" in target or "%" in target:
        return f"read path needs expansion: {target}"
    if not os.path.isabs(target):
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not os.path.isabs(cwd):
            return "relative read path without an absolute cwd"
        target = os.path.join(cwd, target)
    if not _inside(root, target):
        return f"read outside {root}: {target}"
    if not os.path.exists(target):
        return f"read of a path that does not exist: {target}"
    return None


def kiro_main(argv: list[str], stdin_bytes: bytes) -> int:
    """``argv`` is ``[--live-dir X, --heartbeat Y, [--write-root Z]]``. Exit 0 allow, 2 refuse.

    Order: heartbeat, parse payload, live list, allowlist, path check. Nothing in
    ``tool_input`` other than ``path`` is read, and never ``command``.
    """
    try:
        args = _kiro_args(argv)
        _beat(args.get("heartbeat"))
        import json

        payload = json.loads(stdin_bytes.decode("utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("tool_name"), str):
            print("red-rabbit: payload has no string tool_name", file=sys.stderr)
            return 2
        tool = payload["tool_name"]
        state, items = read_live(args.get("live-dir"))
        if state == "unreadable":
            print(f"red-rabbit: live list unreadable: {items[0]}", file=sys.stderr)
            return 2
        if state == "empty":
            return 0
        if tool not in ALLOWED_TOOLS:
            print(f"red-rabbit: tool {tool!r} is not allowed while a rabbit is live", file=sys.stderr)
            return 2
        if tool == "read_file" and args.get("read-root") is not None:
            reason = _read_allowed(args["read-root"], payload)
            if reason is not None:
                print(f"red-rabbit: {reason}", file=sys.stderr)
                return 2
        if tool in WRITE_TOOLS:
            root = args.get("write-root")
            tool_input = payload.get("tool_input")
            target = tool_input.get("path") if isinstance(tool_input, dict) else None
            if not root or not isinstance(target, str) or not target:
                print("red-rabbit: write without a write root or a path", file=sys.stderr)
                return 2
            if not os.path.isabs(target):
                cwd = payload.get("cwd")
                if not isinstance(cwd, str) or not os.path.isabs(cwd):
                    print("red-rabbit: relative path without an absolute cwd", file=sys.stderr)
                    return 2
                target = os.path.join(cwd, target)
            if not _inside(root, target):
                print(f"red-rabbit: write outside {root}: {target}", file=sys.stderr)
                return 2
        return 0
    except BaseException as exc:  # noqa: BLE001 - every error refuses
        try:
            print(f"red-rabbit: guard error: {type(exc).__name__}: {exc}", file=sys.stderr)
        except BaseException:  # noqa: BLE001
            pass
        return 2


def _main() -> int:
    try:
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    except BaseException:  # noqa: BLE001
        pass
    argv = sys.argv[1:]
    if argv and argv[0] == "git":
        return git_main(argv[1:], sys.stdin.buffer.read())
    if argv and argv[0] == "kiro":
        try:
            data = sys.stdin.buffer.read()
        except BaseException:  # noqa: BLE001
            return 2
        return kiro_main(argv[1:], data)
    print(f"red-rabbit: unknown guard mode {argv[:1]!r}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    try:
        code = _main()
    except BaseException:  # noqa: BLE001
        code = 2 if sys.argv[1:2] == ["kiro"] else 1
    sys.exit(code)
