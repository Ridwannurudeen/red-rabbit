"""Allowlisted environments, a bounded process runner and a scan deadline.

Every environment here is built from nothing. Nothing reads ``os.environ``
except ``os.devnull`` and the platform check, which are not environment reads.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from guarddrill.census import CENSUS_TRUSTED_PATH

# The one fixed trusted Git config the census reasserts wherever Git runs: refuse a bare
# repository reached by discovery (walking up from the working directory), while still
# honouring an explicit ``--git-dir``/``GIT_DIR``. It is a FIXED policy, never an inherited
# ``GIT_CONFIG_*`` entry. Verified against real git 2.43: discovery of a bare repository
# exits 128 "cannot use bare repository ... (safe.bareRepository is 'explicit')", an
# explicit ``--git-dir`` or ``GIT_DIR`` works, and a non-bare repository is unaffected.
#
# Fresh Git and child environments carry only the fixed config triple. The child dispatch
# reasserts it before the unmodified Engine runs Git; the startup gate accepts only that
# exact tuple. ``run_bounded`` also adds the constant argv policy for direct Git calls,
# and ``launcher.build_sandbox_env`` reasserts it for sandboxed commands.
SAFE_BARE_ARGS: tuple[str, ...] = ("-c", "safe.bareRepository=explicit")
SAFE_BARE_GIT_CONFIG: dict[str, str] = {
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "safe.bareRepository",
    "GIT_CONFIG_VALUE_0": "explicit",
}

GIT_ENV_KEYS = frozenset(SAFE_BARE_GIT_CONFIG) | frozenset(
    {
        "PATH",
        "HOME",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "GIT_CONFIG_NOSYSTEM",
        "GIT_CONFIG_GLOBAL",
        "GIT_CONFIG_SYSTEM",
        "GIT_ATTR_NOSYSTEM",
        "GIT_TERMINAL_PROMPT",
        "GIT_LFS_SKIP_SMUDGE",
        "GIT_OPTIONAL_LOCKS",
        "GIT_PAGER",
    }
)

CHILD_ENV_KEYS = GIT_ENV_KEYS | {"PYTHONPATH", "PYTHONNOUSERSITE"}


def _is_git_config_name(name: str) -> bool:
    upper = name.upper()
    return (upper in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")
            or upper.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")))


def apply_safe_bare(environ) -> None:
    """Set exactly the fixed safe.bareRepository policy in ``environ``, in place.

    Every other ``GIT_CONFIG_*`` entry is removed first, so nothing inherited is forwarded.
    Used by a census child on its own fresh environment before the Engine runs any Git.
    """
    for name in [k for k in environ if _is_git_config_name(k)]:
        del environ[name]
    for name, value in SAFE_BARE_GIT_CONFIG.items():
        environ[name] = value


def with_safe_bare(argv: list[str]) -> list[str]:
    """``argv`` with ``SAFE_BARE_ARGS`` after the program when the program is ``git``."""
    items = list(argv)
    if items and os.path.basename(str(items[0])).lower() in ("git", "git.exe"):
        return [items[0], *SAFE_BARE_ARGS, *items[1:]]
    return items


class ScanTimeout(Exception):
    """A scan loop ran past its Deadline."""


class Deadline:
    """A monotonic deadline that scan loops check on every iteration."""

    def __init__(self, seconds: float) -> None:
        self._end = time.monotonic() + float(seconds)

    def remaining(self) -> float:
        return self._end - time.monotonic()

    def check(self) -> None:
        if time.monotonic() >= self._end:
            raise ScanTimeout("scan deadline exceeded")


def git_env(label_home: Path, label_tmp: Path) -> dict[str, str]:
    """Environment of a Git call, built fresh. Never reads ``os.environ``.

    Global and system config are denied (both set to the null device), and only the fixed
    safe.bareRepository config tuple is supplied, never inherited config entries.
    """
    return {
        "PATH": CENSUS_TRUSTED_PATH,
        "HOME": str(label_home),
        "TMPDIR": str(label_tmp),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_PAGER": "cat",
        **SAFE_BARE_GIT_CONFIG,
    }


def trusted_import_root() -> Path:
    """Folder that holds the ``guarddrill`` package, resolved from this file.

    It is the parent of the package folder, so it lies outside any Clone.
    """
    return Path(__file__).resolve().parents[2]


def child_env(label_home: Path, label_tmp: Path, import_root: Path) -> dict[str, str]:
    """Git_Env plus the Trusted_Import_Root and no user site."""
    env = git_env(label_home, label_tmp)
    env["PYTHONPATH"] = str(import_root)
    env["PYTHONNOUSERSITE"] = "1"
    return env


@dataclass(frozen=True)
class BoundedResult:
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool
    truncated: bool


def _kill_tree(proc: subprocess.Popen) -> None:
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _cap(text: str | None, limit: int) -> tuple[str, bool]:
    text = text or ""
    if len(text) > limit:
        return text[:limit], True
    return text, False


def run_bounded(
    argv: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout: float,
    *,
    max_output: int = 1048576,
) -> BoundedResult:
    """Run ``argv`` with no shell and the given environment only.

    The child gets its own process group. On timeout the whole process tree is
    killed and the result says so. Output beyond ``max_output`` characters per
    stream is cut and flagged. A ``git`` call gets the fixed ``SAFE_BARE_ARGS``.
    """
    argv = with_safe_bare(argv)
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(
        list(argv),
        cwd=str(cwd),
        env=dict(env),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        shell=False,
        **kwargs,
    )
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            out, err = "", ""
    except BaseException:
        _kill_tree(proc)
        raise
    out, t1 = _cap(out, max_output)
    err, t2 = _cap(err, max_output)
    return BoundedResult(
        returncode=None if timed_out else proc.returncode,
        stdout=out,
        stderr=err,
        timed_out=timed_out,
        truncated=t1 or t2,
    )
