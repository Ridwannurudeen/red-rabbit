"""Shared helpers for tests that need a real temporary git repository."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_real_run = subprocess.run


def git(
    repo: Path, *args: str, check: bool = True, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    """Run git in ``repo``; ``env`` adds variables to the inherited environment."""
    return _real_run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=check,
        env=None if env is None else {**os.environ, **env},
    )


def git_bare(
    bare: Path, *args: str, check: bool = True, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    """Run git against a bare repository, naming it with ``--git-dir``.

    Never relies on the working directory: ``safe.bareRepository=explicit`` makes git
    refuse a bare repository found by changing into it (exit 128).
    """
    return _real_run(
        ["git", f"--git-dir={bare}", *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=check,
        env=None if env is None else {**os.environ, **env},
    )

def _clear_readonly_and_retry(func, path, _exc) -> None:
    """``shutil.rmtree`` onexc handler: clear the read-only bit and retry the call."""
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    func(path)


def remove_tree(path: Path | str, attempts: int = 5) -> None:
    """Delete a temporary tree, including git's read-only object files on Windows.

    Clears read-only bits through ``shutil.rmtree(onexc=...)`` and retries a few
    times in case another process still holds a handle. Raises if the tree is
    still there afterwards, so a leak is never silent.
    """
    path = Path(path)
    for attempt in range(attempts):
        if not path.exists():
            return
        try:
            shutil.rmtree(path, onexc=_clear_readonly_and_retry)
        except OSError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.2 * (attempt + 1))
    if path.exists():
        raise OSError(f"could not remove temporary tree {path}")


def make_repo(files: dict[str, str | bytes]) -> tuple[Path, str]:
    """Create a repo in the system temp dir with one commit; return (path, sha)."""
    repo = Path(tempfile.mkdtemp(prefix="rr-test-repo-"))
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "T")
    git(repo, "config", "core.autocrlf", "false")
    for name, data in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo, git(repo, "rev-parse", "HEAD").stdout.strip()


def find_sh() -> str:
    """Path of a POSIX ``sh`` usable from tests.

    Linux: ``sh``. Windows: Git for Windows' bundled ``sh.exe``, found relative
    to ``git --exec-path`` (only ``Git\\cmd`` is normally on PATH).
    """
    if sys.platform != "win32":
        return "sh"
    proc = _real_run(
        ["git", "--exec-path"], capture_output=True, encoding="utf-8", errors="replace", check=True
    )
    exec_path = Path(proc.stdout.strip())
    candidates = [
        exec_path / ".." / ".." / "bin" / "sh.exe",
        exec_path / ".." / ".." / "usr" / "bin" / "sh.exe",
        # Git for Windows 64-bit: exec-path is <Git>\mingw64\libexec\git-core.
        exec_path / ".." / ".." / ".." / "bin" / "sh.exe",
        exec_path / ".." / ".." / ".." / "usr" / "bin" / "sh.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate.resolve())
    tried = ", ".join(str(c) for c in candidates)
    raise RuntimeError(f"could not find sh.exe from git --exec-path {exec_path}; tried: {tried}")


def make_bare_remote(repo: Path, name: str = "origin") -> Path:
    """Create a bare repository under the system temp dir and add it as remote ``name``."""
    bare = Path(tempfile.mkdtemp(prefix="rr-test-remote-"))
    _real_run(
        ["git", "init", "-q", "--bare", str(bare)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    git(repo, "remote", "add", name, str(bare))
    return bare


def install_containment(repo: Path) -> None:
    """Install containment (hooks and live folder) in ``repo``.

    Needs ``redrabbit.containment`` (task 4.1); imported lazily so this module
    loads before that task is done.
    """
    from redrabbit import containment

    containment.install(repo)


def patch_id_of(diff: str | bytes) -> str:
    """First field of ``git patch-id --stable`` for a diff, computed on its exact bytes."""
    data = diff if isinstance(diff, bytes) else diff.encode("utf-8")
    proc = _real_run(["git", "patch-id", "--stable"], input=data, capture_output=True, check=True)
    return proc.stdout.decode("utf-8").split()[0]


def write_rabbit(
    folder: Path,
    name: str,
    diff: str | bytes,
    promise_id: str = "1",
    patch_id: str | None = None,
) -> None:
    """Write ``<name>.diff`` and a matching ``<name>.json`` rabbit record.

    ``patch_id`` defaults to the real ``git patch-id --stable`` of the diff.
    """
    data = diff if isinstance(diff, bytes) else diff.encode("utf-8")
    (folder / f"{name}.diff").write_bytes(data)
    record = {
        "rabbit_id": name,
        "promise_id": promise_id,
        "patch": "",
        "patch_id": patch_id if patch_id is not None else patch_id_of(data),
        "claim": "claim",
        "situation": "situation",
        "status": "planted",
    }
    with open(folder / f"{name}.json", "w", encoding="utf-8") as fh:
        json.dump(record, fh)
