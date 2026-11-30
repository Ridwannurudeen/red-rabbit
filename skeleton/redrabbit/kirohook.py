"""The Kiro ``PreToolUse`` hook written into an agent worktree.

The hook command is a fail-closed wrapper around ``_guard.py kiro``. Portable
hooks require the guard's success marker; every other outcome (missing interpreter,
missing script, crash) exits 2. Nothing here writes into the replay target's own
working tree or edits a ``.gitignore``.
"""

from __future__ import annotations

import json
import hashlib
import os
import shlex
import subprocess
import sys
import zlib
from pathlib import Path

from redrabbit import _guard, containment, githooks, live
from redrabbit.githooks import GUARD_PATH, sh_quote

HOOK_FILE = ".kiro/hooks/red-rabbit-guard.json"
PROBE_TOOL = "red_rabbit_preflight_probe"
PORTABLE_HEARTBEAT = "heartbeat"
PORTABLE_GUARD = "skeleton/redrabbit/_guard.py"
DEFAULT_SYSTEM_DIR = r"C:\Windows\System32"
INTEGRITY_DIR = (".redrabbit", "hook-integrity")
GIT_REDIRECT_ENV = ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY",
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES")


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return _guard.run_git(args, str(cwd))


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


def _system_dir(windows: bool) -> str:
    """The Windows system folder that holds ``cmd.exe``, as the OS reports it.

    The hook names its outer programs by this absolute path, so neither the
    working directory nor ``PATH`` selects them, also when the hook is spawned
    without a shell. The folder holds no user name. A Windows command built on
    another platform uses the default install location.
    """
    if not windows or sys.platform != "win32":
        return DEFAULT_SYSTEM_DIR
    import ctypes

    buf = ctypes.create_unicode_buffer(32768)
    n = ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf))  # type: ignore[attr-defined]
    folder = buf.value if 0 < n < len(buf) else ""
    if not folder or any(c in _CMD_UNSAFE for c in folder) or not os.path.isfile(os.path.join(folder, "cmd.exe")):
        raise ValueError(f"cannot find cmd.exe in the Windows system folder {folder!r}")
    return folder


NONCE_ATTEMPTS = 16


def _wrap_command(words: list[str], heartbeat: str, windows: bool) -> str:
    """Run the guard ``words``; exit 0 only for status 17 plus this call's proof file.

    The wrapper makes a fresh nonce and passes it with a proof path beside the
    heartbeat. The guard must create that file holding exactly the nonce, so a
    stub that only exits 17 ends in exit 2.

    cmd seeds ``!RANDOM!`` from the clock in whole seconds, so calls started in the
    same second draw the same values. Each call therefore claims its nonce by
    creating the folder ``<heartbeat>.<nonce>`` (one ``mkdir`` succeeds, the others
    fail) and draws again on failure; the k-th call of one second wins on its k-th
    draw. After ``NONCE_ATTEMPTS`` failed draws the call exits 2. The proof file
    sits in the claimed folder.
    """
    if windows:
        system = _system_dir(True)
        base = heartbeat.replace("/", "\\")
        draw = ("(if not defined RR_NONCE (set RR_TRY=!RANDOM!-!RANDOM!-!RANDOM!-!RANDOM!-!RANDOM!-!RANDOM!& "
                "mkdir !RR_BASE!.!RR_TRY! >nul 2>nul&& set RR_NONCE=!RR_TRY!))& ")
        # cmd runs everything after ``if cond (...)`` on one line as part of that
        # ``if``, so every ``if`` sits inside its own parentheses.
        inner = (
            "set NoDefaultCurrentDirectoryInExePath=1& set RANDOM=& set RR_STATUS=2& set RR_NONCE=& "
            f"set RR_BASE={base}& "
            + draw * NONCE_ATTEMPTS
            + "(if not defined RR_NONCE exit /b 2)& "
            "set RR_CLAIM=!RR_BASE!.!RR_NONCE!& set RR_PROOF=!RR_CLAIM!\\proof& "
            + " ".join(words) + " --nonce !RR_NONCE! --proof !RR_PROOF!& "
            f"(if errorlevel 17 if not errorlevel 18 if exist !RR_PROOF! {system}\\findstr.exe "
            "/x /l /c:!RR_NONCE! !RR_PROOF! >nul 2>nul&& set RR_STATUS=0)& "
            "del /q !RR_PROOF! >nul 2>nul& rmdir !RR_CLAIM! >nul 2>nul& exit /b !RR_STATUS!"
        )
        return f'{system}\\cmd.exe /d /v:on /c "' + inner + '"'
    inner = (
        "nonce=$(/usr/bin/od -An -N16 -tu4 /dev/urandom) || exit 2; "
        'set -- $nonce; [ "$#" -eq 4 ] || exit 2; nonce=$1-$2-$3-$4; '
        "proof=" + sh_quote(heartbeat) + '."$nonce".proof; '
        '[ ! -e "$proof" ] && [ ! -L "$proof" ] || exit 2; '
        + " ".join(words) + ' --nonce "$nonce" --proof "$proof"; status=$?; '
        'reply=; IFS= read -r reply < "$proof"; result=2; '
        '[ "$status" -eq 17 ] && [ "$reply" = "$nonce" ] && result=0; '
        '/bin/rm -f -- "$proof"; exit "$result"'
    )
    return "/bin/sh -c " + shlex.quote(inner)

def build_command(
    python: Path | str,
    guard: Path | str,
    live_dir: Path | str,
    heartbeat: Path | str,
    write_root: Path | str | None = None,
    read_root: Path | str | None = None,
) -> str:
    """The fail-closed wrapper: ``sh -c`` on Linux, ``cmd /d /c`` on Windows."""
    for value in (python, guard, live_dir, heartbeat, write_root, read_root):
        if any(c in str(value) for c in "\r\n"):
            raise ValueError(f"path contains a newline: {str(value)!r}")
    record = githooks.integrity_record_for_common(Path(live_dir).parents[1])
    digest = githooks._sha256(guard)
    encoded = zlib.compress(githooks.VERIFIER.encode("utf-8")).hex()
    bootstrap = "exec(__import__('zlib').decompress(bytes.fromhex('" + encoded + "')))"
    parts = [python, "-I", "-S", "-c", bootstrap, record, guard, digest, "kiro",
             "--live-dir", live_dir, "--heartbeat", heartbeat]
    literal = {1, 2, 3, 7, 8, 9, 11}
    for flag, root in (("--write-root", write_root), ("--read-root", read_root)):
        if root is not None:
            literal.add(len(parts))
            parts += [flag, root]
    if sys.platform == "win32":
        words = [bootstrap.replace("(", "^(").replace(")", "^)") if i == 4 else
                 str(v) if i in literal else _win_arg(v) for i, v in enumerate(parts)]
        return _wrap_command(words, _win_arg(heartbeat), True)
    words = [str(v) if i in literal else sh_quote(v) for i, v in enumerate(parts)]
    return _wrap_command(words, str(heartbeat), False)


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
    read_root: Path | str | None = None,
) -> Path:
    """Write the hook file into ``worktree``, which must be a linked (agent) worktree."""
    worktree = Path(worktree)
    if not _is_agent_worktree(worktree):
        raise ValueError(f"not an agent worktree: {worktree}")
    command = build_command(python, guard, live_dir, heartbeat, write_root, read_root)
    return _write_doc(worktree, command)


def _doc_text(command: str) -> str:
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
    return json.dumps(doc, indent=2) + "\n"


def _write_doc(root: Path, command: str) -> Path:
    path = root / HOOK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_doc_text(command))
    return path


def _repo_relative(path: Path | str, repo: Path, what: str) -> str:
    """``path`` as a ``/`` path relative to ``repo``; ``ValueError`` when it is outside."""
    try:
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(repo))
    except ValueError as exc:  # another drive
        raise ValueError(f"{what} is not inside the repository: {path}") from exc
    rel = rel.replace("\\", "/")
    if rel == ".." or rel.startswith("../") or os.path.isabs(rel):
        raise ValueError(f"{what} is not inside the repository: {path}")
    return rel


def build_portable_command(
    python: str,
    guard: str,
    live_dir: str,
    heartbeat: str,
    windows: bool | None = None,
) -> str:
    """The fail-closed wrapper with every path relative to the workspace root.

    Kiro runs a workspace hook with the workspace root as the working directory, so
    ``guard``, ``live_dir`` and ``heartbeat`` are ``/`` paths relative to it.
    ``python`` names an installed launcher beside the live folder. The launcher
    pins an external interpreter, so neither the workspace nor ``PATH`` selects it.
    The read root is the working directory, the workspace root: while a rabbit is
    live, ``read_file`` must name an existing path inside it.
    Any absolute path, drive letter, ``..`` step or shell character raises
    ``ValueError``. A missing interpreter, launcher or script ends in exit 2.
    """
    if windows is None:
        windows = sys.platform == "win32"
    for what, value in (("python", python), ("guard", guard), ("live dir", live_dir), ("heartbeat", heartbeat)):
        text = str(value)
        if (
            not text
            or os.path.isabs(text)
            or text.startswith(("/", "\\")) or ":" in text
            or ".." in text.replace("\\", "/").split("/")
            or any(c in _CMD_UNSAFE for c in text)
        ):
            raise ValueError(f"portable hook: {what} must be a plain relative path, got {text!r}")
    if "/" in python or "\\" in python or python in (".", ".."):
        raise ValueError("portable hook: python must be a launcher name, not an interpreter path")
    launcher = f"{live_dir.rsplit('/', 1)[0]}/{python}"
    if windows:
        program = launcher.replace("/", "\\") + ".cmd"
        words = ["call", program, "-I", "-S", guard, "kiro", "--portable", "--live-dir", live_dir, "--heartbeat", heartbeat,
                 "--read-root", "."]
        words = [f"(if not exist {program} exit /b 2)&", *words]
        return _wrap_command(words, heartbeat, True)
    words = ["./" + launcher, "-I", "-S", guard, "kiro", "--portable", "--live-dir", live_dir, "--heartbeat", heartbeat,
             "--read-root", "."]
    return _wrap_command(words, heartbeat, False)


def _portable_files(repo: Path, interpreter: Path, guard_rel: str, windows: bool) -> tuple[tuple[Path, bytes], ...]:
    """The exact ``(launcher, bytes)`` and ``(hook file, bytes)`` that ``write_portable`` writes.

    The live folder is always ``.git/red-rabbit/live`` under ``repo``, never what
    git reports, so the hook and ``live.register`` cannot be sent to different folders.
    """
    live_rel = _guard.PORTABLE_LIVE_DIR
    folder = live_rel.rsplit("/", 1)[0]
    name = "python" if windows else "python3"
    command = build_portable_command(name, guard_rel, live_rel, f"{folder}/{PORTABLE_HEARTBEAT}", windows)
    if windows:
        text = f"@{_win_arg(interpreter)} %*\n"
    else:
        text = f'#!/bin/sh\nexec {shlex.quote(str(interpreter))} "$@"\n'
    return ((repo / folder / (name + (".cmd" if windows else "")), text.encode("utf-8")),
            (repo / HOOK_FILE, _doc_text(command).encode("utf-8")))


def _integrity_record(root: Path) -> Path:
    """The integrity record of the portable install at ``root``; it is outside the workspace.

    It sits in the user's home, which a live agent cannot write: the guard refuses
    every write outside the workspace and every home-expanding path.
    """
    git_dir = Path(root).resolve() / ".git"
    key = hashlib.sha256(os.path.normcase(str(git_dir)).encode("utf-8")).hexdigest()
    record = Path.home().joinpath(*INTEGRITY_DIR, key + ".json")
    if record.resolve().is_relative_to(git_dir.parent):
        raise ValueError(f"the hook integrity record must be outside the workspace: {record}")
    return record


def _has_portable(root: Path) -> bool:
    """True when ``root`` holds a portable install, a part of one, or its record."""
    folder = root / ".git" / "red-rabbit"
    return any(os.path.lexists(path) for path in (
        _integrity_record(root), root / HOOK_FILE, folder / "python.cmd", folder / "python3"))


def _check_plain_repo(root: Path) -> None:
    """Refuse every git indirection at ``root``, a resolved main checkout.

    The portable hook finds its live folder as ``.git/red-rabbit/live`` beside
    itself, without git. Git must agree: no location variables, a real ``.git``
    directory without ``commondir`` or ``alternates``, ``rev-parse`` must name
    ``root`` as the top level and ``root/.git`` as both git dir and common dir,
    and ``core.worktree`` must be unset in the repository's config. Git runs
    through ``_guard.run_git``, which skips system and global config, so config
    planted in the repository cannot start a program during this check.
    """
    redirect = [name for name in GIT_REDIRECT_ENV if name in os.environ]
    if redirect:
        raise ValueError(f"portable hook: git location variables are set: {', '.join(redirect)}")
    problem = _guard.portable_layout_problem(str(root), _guard.PORTABLE_LIVE_DIR)
    if problem is not None:
        raise ValueError(f"portable hook: {problem}")
    proc = _git(["rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir", "--git-common-dir"], root)
    seen = [os.path.normcase(os.path.realpath(line)) for line in proc.stdout.splitlines()]
    want = [os.path.normcase(str(path)) for path in (root, root / ".git", root / ".git")]
    if proc.returncode != 0 or seen != want:
        raise ValueError(f"portable hook: git does not see {root} as a plain repository: {proc.stdout.strip()!r}")
    if _git(["config", "--get", "core.worktree"], root).returncode != 1:
        raise ValueError(f"portable hook: core.worktree is set (or unreadable) in {root}")


def verify_integrity(repo: Path) -> Path | None:
    """Refuse to go live when the portable launcher, guard or hook changed since install.

    Returns the root of the portable install whose hook guards ``repo`` (its
    live folder is ``<root>/.git/red-rabbit/live``), or ``None`` when no portable
    install is involved. ``repo`` must be that root: a linked worktree, or any
    other repository that git sends to a portable install, is refused even when
    its main checkout lists it. The root must pass ``_check_plain_repo``. ``write_portable``
    records the interpreter, the guard path and the guard digest outside the
    workspace. The launcher and hook bytes are rebuilt from that record and must
    match exactly; the guard must still have the recorded digest. Portable files
    without a record, a malformed record or any missing file raise ``ValueError``
    or ``OSError``.
    """
    root = Path(repo).resolve()
    if not _has_portable(root):
        main = live._common_dir(root).resolve().parent
        if main == root or not _has_portable(main):
            return None
        raise ValueError(f"{root} is not the main checkout of the portable install in {main}; "
                         "a linked worktree or git redirect cannot go live")
    _check_plain_repo(root)
    record = _integrity_record(root)
    if not os.path.lexists(record):
        raise ValueError("portable hook files exist without an integrity record; reinstall containment")
    data = json.loads(record.read_text(encoding="utf-8"))
    fields = {"common": str, "root": str, "windows": bool, "interpreter": str, "guard": str, "guard_sha256": str}
    if (not isinstance(data, dict) or set(data) != set(fields)
            or any(not isinstance(data[key], kind) for key, kind in fields.items())):
        raise ValueError(f"hook integrity record is malformed: {record}")
    if data["root"] != str(root) or data["common"] != str(root / ".git"):
        raise ValueError(f"hook integrity record names another repository: {data['root']}")
    interpreter = Path(data["interpreter"])
    if interpreter.resolve().is_relative_to(root) or not interpreter.is_file():
        raise ValueError(f"hook integrity: the pinned interpreter is missing or inside the workspace: {interpreter}")
    for path, content in _portable_files(root, interpreter, data["guard"], data["windows"]):
        if path.read_bytes() != content:
            raise ValueError(f"hook integrity mismatch: {path}")
    guard = root / data["guard"]
    if hashlib.sha256(guard.read_bytes()).hexdigest() != data["guard_sha256"]:
        raise ValueError(f"hook integrity mismatch: {guard}")
    return root


def write_portable(
    repo: Path,
    python: Path | str | None = None,
    guard: Path | str | None = None,
    windows: bool | None = None,
) -> Path:
    """Write ``.kiro/hooks/red-rabbit-guard.json`` into ``repo`` with relative paths only.

    The live folder and the heartbeat sit in ``<git dir>/red-rabbit/``, which is per
    clone and never committed. The guard must be a file inside ``repo``; the default
    is ``skeleton/redrabbit/_guard.py``, which this repository tracks. A local
    launcher in the git dir records the absolute interpreter path; the hook
    command holds no workspace or user path. Interpreters inside ``repo`` are refused.
    The main checkout is required, with a plain ``.git`` directory and no git
    indirection (``_check_plain_repo``): a linked worktree's git dir is outside it.
    The interpreter and the guard digest are recorded outside the workspace for
    ``verify_integrity``.
    """
    repo = Path(repo).resolve()
    if windows is None:
        windows = sys.platform == "win32"
    _check_plain_repo(repo)
    guard_rel = _repo_relative(
        repo / PORTABLE_GUARD if guard is None else guard, repo, "the guard script")
    if not (repo / guard_rel).is_file():
        raise ValueError(f"the guard script does not exist in the repository: {guard_rel}")
    interpreter = Path(sys.executable if python is None else python).resolve()
    if python is None and interpreter.is_relative_to(repo.resolve()):
        interpreter = Path(sys._base_executable).resolve()
    if interpreter.is_relative_to(repo.resolve()):
        raise ValueError("the interpreter must be outside the repository")
    if not interpreter.is_file() or any(c in str(interpreter) for c in "\r\n"):
        raise ValueError(f"the interpreter is not an existing plain path: {interpreter}")
    record = _integrity_record(repo)
    (launcher, launcher_bytes), (hook, hook_bytes) = _portable_files(repo, interpreter, guard_rel, windows)
    for path, content in ((launcher, launcher_bytes), (hook, hook_bytes)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    if not windows:
        launcher.chmod(0o700)
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({
        "common": str(repo / ".git"),
        "root": str(repo),
        "windows": windows,
        "interpreter": str(interpreter),
        "guard": guard_rel,
        "guard_sha256": hashlib.sha256((repo / guard_rel).read_bytes()).hexdigest(),
    }, indent=2) + "\n", encoding="utf-8")
    return hook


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
