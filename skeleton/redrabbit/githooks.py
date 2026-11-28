"""Install, uninstall and check the five git hooks that call ``_guard.py``.

The hooks are POSIX ``sh`` scripts (Git for Windows runs them through its own
``sh``). Each one buffers stdin, runs the guard, and on success chains a user
hook that install moved to ``<name>.redrabbit-user``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from redrabbit import _guard, live

HOOK_NAMES = (
    "pre-commit",
    "pre-push",
    "pre-merge-commit",
    "pre-applypatch",
    "reference-transaction",
)
MARKER = "# red-rabbit-guard v1"
USER_SUFFIX = ".redrabbit-user"
GUARD_PATH = Path(__file__).resolve().with_name("_guard.py")


def _git(args: list[str], cwd: Path, protected: bool = False) -> subprocess.CompletedProcess:
    """Hardened git; ``protected`` for the two reads that must see the real ``core.hooksPath``."""
    return _guard.run_git(args, str(cwd), protected=protected)


def sh_quote(path: Path | str) -> str:
    """Single-quote a path for ``sh``: backslashes become ``/``, ``'`` becomes ``'\\''``."""
    text = str(path)
    if "\n" in text or "\r" in text:
        raise ValueError(f"path contains a line break and cannot be quoted for sh: {text!r}")
    text = text.replace("\\", "/").replace("'", "'\\''")
    return f"'{text}'"


def hooks_dir(repo: Path) -> Path:
    """Effective hooks folder: ``git rev-parse --git-path hooks``, absolute."""
    proc = _git(["rev-parse", "--path-format=absolute", "--git-path", "hooks"], Path(repo), protected=True)
    out = proc.stdout.strip()
    if proc.returncode != 0 or not out:
        raise ValueError(f"cannot find the hooks folder of {repo}: {proc.stderr.strip()}")
    return Path(out)


def render_hook(name: str, python: Path | str, guard: Path | str, live_dir: Path | str,
                baseline: Path | str) -> str:
    """The exact text of one hook script. Deterministic: no timestamp."""
    if name not in HOOK_NAMES:
        raise ValueError(f"unknown hook name {name!r}")
    user = f"{name}{USER_SUFFIX}"
    return (
        "#!/bin/sh\n"
        f"{MARKER}\n"
        'hooks_dir=$(dirname "$0")\n'
        "tmp=$(mktemp) || exit 1\n"
        'cat > "$tmp" || { rm -f "$tmp"; exit 1; }\n'
        f"{sh_quote(python)} -I {sh_quote(guard)} git {name} "
        f"--live-dir {sh_quote(live_dir)} --baseline {sh_quote(baseline)} "
        '"$@" < "$tmp"\n'
        "rc=$?\n"
        'if [ "$rc" -ne 0 ]; then rm -f "$tmp"; exit "$rc"; fi\n'
        f'if [ -x "$hooks_dir/{user}" ]; then\n'
        f'  "$hooks_dir/{user}" "$@" < "$tmp"\n'
        "  rc=$?\n"
        "fi\n"
        'rm -f "$tmp"\n'
        'exit "$rc"\n'
    )


def canonical_python(python: Path | str) -> str:
    """One final filesystem path for an interpreter, whatever spelling reached it.

    Resolves symlinks and ``..`` with ``os.path.realpath`` and folds case with
    ``os.path.normcase`` (a no-op off Windows). Install and check both go through
    this, so two spellings of one executable produce the same hook text.
    """
    return os.path.normcase(os.path.realpath(os.fspath(python)))


def _expected(repo: Path, name: str, python: Path | str) -> str:
    return render_hook(name, canonical_python(python), GUARD_PATH, live.live_dir(repo), live.baseline_path(repo))


def _hooks_path_config(repo: Path) -> str | None:
    proc = _git(["config", "--get", "core.hooksPath"], Path(repo), protected=True)
    value = proc.stdout.strip()
    return value if proc.returncode == 0 and value else None


def _is_relative(value: str) -> bool:
    if value.startswith("~"):
        return False
    return not (os.path.isabs(value) or Path(value).is_absolute() or Path(value).drive)


def _relative_hooks_path(repo: Path) -> bool:
    value = _hooks_path_config(repo)
    return value is not None and _is_relative(value)


_RELATIVE_MESSAGE = (
    "core.hooksPath is relative ({value!r}). A relative path resolves per worktree, so a "
    "linked worktree would not see the hooks. Set core.hooksPath to an absolute path, or unset it."
)


def _read(path: Path) -> str | None:
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def _is_ours(path: Path) -> bool:
    text = _read(path)
    return text is not None and any(line.strip() == MARKER for line in text.split("\n"))


def _inside(path: Path, folder: Path) -> bool:
    """True when ``path`` lies in or equals ``folder`` (symlinks and case normalised)."""
    inner = os.path.normcase(os.path.realpath(path))
    outer = os.path.normcase(os.path.realpath(folder))
    try:
        return os.path.commonpath([inner, outer]) == outer
    except ValueError:
        return False


def _tracked(repo: Path, folder: Path, paths: list[Path]) -> list[Path]:
    """Files among ``paths`` that git tracks, when ``folder`` is inside the working tree."""
    top = _git(["rev-parse", "--show-toplevel"], Path(repo)).stdout.strip()
    common = live.live_dir(repo).parents[1]
    if not top or not _inside(folder, Path(top)) or _inside(folder, common):
        return []
    return [
        p for p in paths
        if _git(["ls-files", "--error-unmatch", "--", str(p)], Path(top)).returncode == 0
    ]


def install(repo: Path, python: Path | str = sys.executable) -> list[Path]:
    """Write the five hooks. Validates everything first; on refusal nothing is written."""
    repo = Path(repo)
    value = _hooks_path_config(repo)
    if value is not None and _is_relative(value):
        raise ValueError(_RELATIVE_MESSAGE.format(value=value))
    folder = hooks_dir(repo)
    rendered = {name: _expected(repo, name, python) for name in HOOK_NAMES}  # may raise ValueError
    files = {name: folder / name for name in HOOK_NAMES}
    users = {name: folder / f"{name}{USER_SUFFIX}" for name in HOOK_NAMES}

    tracked = _tracked(repo, folder, [*files.values(), *users.values()])
    if tracked:
        raise ValueError(
            "refusing to install: these hook files are tracked by git: "
            + ", ".join(str(p) for p in tracked)
        )

    moves: list[str] = []
    for name, path in files.items():
        if not path.exists() and not path.is_symlink():
            continue
        if _is_ours(path):
            text = _read(path) or ""
            live_arg = f"--live-dir {sh_quote(live.live_dir(repo))} "
            if live_arg not in text:
                raise ValueError(
                    f"hook {path} belongs to another repository (different live dir); the hooks "
                    "folder is shared. Give each repository its own core.hooksPath."
                )
            continue
        if users[name].exists() or users[name].is_symlink():
            raise ValueError(f"refusing to install: {users[name]} already exists")
        moves.append(name)

    folder.mkdir(parents=True, exist_ok=True)
    for name in moves:
        os.rename(files[name], users[name])
    written: list[Path] = []
    for name in HOOK_NAMES:
        path = files[name]
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(rendered[name])
        os.chmod(path, 0o755)
        written.append(path)
    live.ensure_live_dir(repo)
    return written


def uninstall(repo: Path) -> None:
    """Delete our hooks and restore each moved user hook. Leaves the live folder alone."""
    folder = hooks_dir(Path(repo))
    for name in HOOK_NAMES:
        path = folder / name
        user = folder / f"{name}{USER_SUFFIX}"
        if path.exists() or path.is_symlink():
            if not _is_ours(path):
                continue  # not ours: leave it, and leave any user hook where it is
            path.unlink()
        if user.exists() or user.is_symlink():
            os.rename(user, path)


def check(repo: Path, python: Path | str = sys.executable) -> list[str]:
    """Problems with the installed hooks; empty when each is present and byte-identical."""
    repo = Path(repo)
    problems: list[str] = []
    value = _hooks_path_config(repo)
    if value is not None and _is_relative(value):
        problems.append(_RELATIVE_MESSAGE.format(value=value))
    try:
        folder = hooks_dir(repo)
    except ValueError as exc:
        return [*problems, str(exc)]
    for name in HOOK_NAMES:
        path = folder / name
        if not path.is_file():
            problems.append(f"{name}: missing ({path})")
            continue
        try:
            raw = path.read_bytes()
            want = _expected(repo, name, python).encode("utf-8")
        except (OSError, ValueError) as exc:
            problems.append(f"{name}: cannot check: {exc}")
            continue
        if raw != want:
            problems.append(f"{name}: differs from the installed Red Rabbit hook ({path})")
        elif sys.platform != "win32" and not os.access(path, os.X_OK):
            problems.append(f"{name}: not executable ({path})")
    return problems
