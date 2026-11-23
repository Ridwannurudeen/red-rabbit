"""Locked-down clone, part 1: init, local configuration, fetch and sha check.

The census never runs ``git clone``, ``git submodule`` or ``git lfs``, and
never uses ``--local``, ``--shared`` or ``--reference``. Every Git call gets the
allowlisted Git_Env and no shell. Git text is never kept in a reason.
"""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from guarddrill.census import (
    CENSUS_CLONE_TIMEOUT_SECONDS,
    CENSUS_GIT_OP_TIMEOUT_SECONDS,
    CENSUS_MAX_CLONE_BYTES,
    CENSUS_SCAN_TIMEOUT_SECONDS,
)
from guarddrill.census.gitenv import Deadline, ScanTimeout, git_env, run_bounded
from guarddrill.census.listfile import Entry

REASON_CLONE_FAILED = "clone failed"
REASON_CLONE_TIMED_OUT = "clone timed out"
REASON_SHA_MISMATCH = "sha mismatch"
REASON_QUOTA_EXCEEDED = "quota exceeded"
REASON_SIZE_CAP = "size cap"
REASON_WALL_CLOCK = "wall clock"
REASON_REMOTE_STATE = "remote state"
REASON_TREE_REJECTED = "tree rejected"

QUOTA_FREE_FLOOR_BYTES = 1048576  # 1 MiB, internal constant

ATTRIBUTES_TEXT = "* -filter -diff -merge\n"


@dataclass(frozen=True)
class CloneDirs:
    clone: Path
    hooks: Path
    cwd: Path
    home: Path
    tmp: Path  # all under the Scratch_Mount


@dataclass(frozen=True)
class CloneResult:
    ok: bool
    reasons: tuple[str, ...]  # Reason_Codes, empty when ok


Cloner = Callable[[Entry, Path, CloneDirs], CloneResult]


class CloneStepError(Exception):
    """A clone step failed. ``reason`` is a Reason_Code; no Git text is kept."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def template_dir(dirs: CloneDirs) -> Path:
    """Empty template folder, a sibling of the clone, removed with ``<Label>-*``."""
    return dirs.clone.with_name(dirs.clone.name + "-template")


def _env(dirs: CloneDirs) -> dict[str, str]:
    return git_env(dirs.home, dirs.tmp)


def local_config_pairs(dirs: CloneDirs) -> list[tuple[str, str]]:
    """The ``git config --local`` settings, in the order they are applied."""
    return [
        ("core.hooksPath", str(dirs.hooks.resolve())),
        ("core.fsmonitor", "false"),
        ("core.symlinks", "false"),
        ("core.attributesFile", os.devnull),
        ("core.excludesFile", os.devnull),
        ("filter.lfs.clean", ""),
        ("filter.lfs.smudge", ""),
        ("filter.lfs.process", ""),
        ("filter.lfs.required", "false"),
        ("protocol.file.allow", "never"),
        ("protocol.allow", "never"),
        ("protocol.https.allow", "always"),
        ("fetch.recurseSubmodules", "false"),
        ("submodule.recurse", "false"),
    ]


def init_and_configure(entry: Entry, dirs: CloneDirs, run=run_bounded) -> None:
    """``git init`` with an empty template, then local config, before any fetch.

    Raises ``CloneStepError`` (``clone failed`` or ``clone timed out``).
    """
    env = _env(dirs)
    for folder in (dirs.clone, dirs.hooks, dirs.cwd, dirs.home, dirs.tmp, template_dir(dirs)):
        folder.mkdir(parents=True, exist_ok=True)

    def git(args: list[str]) -> None:
        result = run(
            ["git", *args], dirs.clone, env, CENSUS_GIT_OP_TIMEOUT_SECONDS
        )
        if result.timed_out:
            raise CloneStepError(REASON_CLONE_TIMED_OUT)
        if result.returncode != 0:
            raise CloneStepError(REASON_CLONE_FAILED)

    git(["init", f"--template={template_dir(dirs).resolve()}"])
    for key, value in local_config_pairs(dirs):
        git(["config", "--local", key, value])
    info = dirs.clone / ".git" / "info"
    info.mkdir(parents=True, exist_ok=True)
    with open(info / "attributes", "w", encoding="utf-8", newline="\n") as handle:
        handle.write(ATTRIBUTES_TEXT)


def fetch(entry: Entry, dirs: CloneDirs, run=run_bounded) -> str | None:
    """Fetch the pinned sha at depth 1. Returns a Reason_Code or ``None``."""
    result = run(
        [
            "git",
            "fetch",
            "--depth",
            "1",
            "--no-tags",
            "--no-recurse-submodules",
            entry.url,
            entry.sha,
        ],
        dirs.clone,
        _env(dirs),
        CENSUS_CLONE_TIMEOUT_SECONDS,
    )
    if result.timed_out:
        return REASON_CLONE_TIMED_OUT
    if result.returncode != 0:
        return REASON_CLONE_FAILED
    return None


def verify_sha(entry: Entry, dirs: CloneDirs, run=run_bounded) -> bool:
    """True when ``git rev-parse FETCH_HEAD`` equals the pinned sha."""
    result = run(
        ["git", "rev-parse", "FETCH_HEAD"],
        dirs.clone,
        _env(dirs),
        CENSUS_GIT_OP_TIMEOUT_SECONDS,
    )
    if result.timed_out or result.returncode != 0:
        return False
    return result.stdout.strip() == entry.sha


# --- part 2: quota, post-checkout size cap, zero-remote proof -------------


def check_quota(work: Path, usage_fn=shutil.disk_usage) -> bool:
    """True when the Scratch_Mount has more than the free floor left.

    Run before the first fetch. A mount that cannot be measured is not trusted.
    """
    try:
        return usage_fn(work).free >= QUOTA_FREE_FLOOR_BYTES
    except (OSError, ValueError):
        return False


def failure_reason(work: Path, generic: str, usage_fn=shutil.disk_usage) -> str:
    """Reason for a failed Git call or child: ``quota exceeded`` comes first.

    Returns ``quota exceeded`` when the mount reports less than the floor
    free, otherwise ``generic``.
    """
    try:
        free = usage_fn(work).free
    except (OSError, ValueError):
        return generic
    if free < QUOTA_FREE_FLOOR_BYTES:
        return REASON_QUOTA_EXCEEDED
    return generic


def measure(path: Path, deadline: Deadline) -> int:
    """Total ``lstat`` size in bytes of ``path``, following no link.

    Raises ``ScanTimeout`` when the deadline runs out.
    """
    total = 0
    stack = [Path(path)]
    while stack:
        folder = stack.pop()
        deadline.check()
        with os.scandir(folder) as it:
            for entry in it:
                deadline.check()
                st = entry.stat(follow_symlinks=False)
                total += st.st_size
                if stat.S_ISDIR(st.st_mode):
                    stack.append(Path(entry.path))
    return total


def _force_remove(func, path, _exc) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    except OSError:
        pass
    func(path)


def delete_tree(path: Path) -> None:
    """Delete a folder without following links; read-only files are handled."""
    shutil.rmtree(path, onerror=_force_remove)


def enforce_size_cap(
    path: Path,
    deadline: Deadline | None = None,
    cap: int = CENSUS_MAX_CLONE_BYTES,
    delete=delete_tree,
) -> str | None:
    """After checkout: ``size cap`` (Clone deleted), ``wall clock`` or ``None``."""
    if deadline is None:
        deadline = Deadline(CENSUS_SCAN_TIMEOUT_SECONDS)
    try:
        size = measure(path, deadline)
    except ScanTimeout:
        return REASON_WALL_CLOCK
    except OSError:
        return REASON_CLONE_FAILED
    if size > cap:
        delete(Path(path))
        return REASON_SIZE_CAP
    return None


def _remote_probe(dirs: CloneDirs, run) -> tuple[bool, list[str]]:
    """Run both probes. Returns (proved_empty, names listed by ``git remote``)."""
    env = _env(dirs)
    names: list[str] = []
    proved = True
    listing = run(
        ["git", "remote"], dirs.clone, env, CENSUS_GIT_OP_TIMEOUT_SECONDS
    )
    if listing.timed_out or listing.returncode != 0 or listing.truncated:
        proved = False
    elif listing.stdout.strip():
        proved = False
        names = [n.strip() for n in listing.stdout.splitlines() if n.strip()]
    config = run(
        ["git", "config", "--local", "--get-regexp", "^remote\\."],
        dirs.clone,
        env,
        CENSUS_GIT_OP_TIMEOUT_SECONDS,
    )
    # Exit 1 with no output means "no match", which is the empty state.
    if config.timed_out or config.returncode not in (0, 1) or config.truncated:
        proved = False
    elif config.stdout.strip():
        proved = False
    return proved, names


def prove_zero_remotes(dirs: CloneDirs, run=run_bounded) -> str | None:
    """Prove the Clone has no remote. Returns ``None`` or ``remote state``.

    Both ``git remote`` and ``git config --local --get-regexp '^remote\\.'``
    must print nothing. A listed remote is removed and the state checked again.
    """
    proved, names = _remote_probe(dirs, run)
    if proved:
        return None
    env = _env(dirs)
    for name in names:
        run(
            ["git", "remote", "remove", name],
            dirs.clone,
            env,
            CENSUS_GIT_OP_TIMEOUT_SECONDS,
        )
    proved, _ = _remote_probe(dirs, run)
    return None if proved else REASON_REMOTE_STATE


# --- part 3: real_cloner, shared helpers, delete helper -------------------

from guarddrill.census import treecheck  # noqa: E402
from guarddrill.census.treecheck import check_object_store, validate_tree  # noqa: E402,F401

# Shared checks, exposed by name so the test cloner runs the same ones:
# init_and_configure, check_quota, verify_sha, validate_tree, check_object_store,
# measure, prove_zero_remotes (all defined or imported in this module).

STEP_ORDER = (
    "quota",
    "init",
    "fetch",
    "verify_sha",
    "validate_tree",
    "check_object_store",
    "checkout",
    "size_cap",
    "prove_zero_remotes",
)

FetchFn = Callable[..., "str | None"]


def _fail(reason: str) -> CloneResult:
    return CloneResult(ok=False, reasons=(reason,))


def _is_https(url: str) -> bool:
    return isinstance(url, str) and url.startswith("https://")


def checkout(dirs: CloneDirs, run=run_bounded) -> str | None:
    """``git checkout FETCH_HEAD``. Returns ``clone failed``/``clone timed out`` or ``None``."""
    result = run(
        ["git", "checkout", "FETCH_HEAD"],
        dirs.clone,
        _env(dirs),
        CENSUS_GIT_OP_TIMEOUT_SECONDS,
    )
    if result.timed_out:
        return REASON_CLONE_TIMED_OUT
    if result.returncode != 0:
        return REASON_CLONE_FAILED
    return None


def run_clone_steps(
    entry: Entry,
    label_folder: Path,
    dirs: CloneDirs,
    *,
    run=run_bounded,
    fetch_fn: FetchFn = fetch,
    usage_fn=shutil.disk_usage,
) -> CloneResult:
    """The fixed step order, shared by ``real_cloner`` and the test cloner.

    Stops at the first failure with its Reason_Code. A failed Git step
    reports ``quota exceeded`` first when the mount is full.
    """
    work = Path(label_folder)
    if not check_quota(work, usage_fn):
        return _fail(REASON_QUOTA_EXCEEDED)
    try:
        init_and_configure(entry, dirs, run=run)
    except CloneStepError as exc:
        return _fail(failure_reason(work, exc.reason, usage_fn))
    except OSError:
        return _fail(failure_reason(work, REASON_CLONE_FAILED, usage_fn))
    reason = fetch_fn(entry, dirs, run)
    if reason is not None:
        return _fail(failure_reason(work, reason, usage_fn))
    if not verify_sha(entry, dirs, run=run):
        return _fail(failure_reason(work, REASON_SHA_MISMATCH, usage_fn))
    if not validate_tree(entry, dirs, run, Deadline(CENSUS_SCAN_TIMEOUT_SECONDS)):
        return _fail(REASON_TREE_REJECTED)
    if check_object_store(dirs.clone, Deadline(CENSUS_SCAN_TIMEOUT_SECONDS)) is not None:
        return _fail(REASON_TREE_REJECTED)
    reason = checkout(dirs, run=run)
    if reason is not None:
        return _fail(failure_reason(work, reason, usage_fn))
    reason = enforce_size_cap(dirs.clone)
    if reason is not None:
        return _fail(reason)
    if prove_zero_remotes(dirs, run=run) is not None:
        return _fail(REASON_REMOTE_STATE)
    return CloneResult(ok=True, reasons=())


def real_cloner(
    entry: Entry,
    label_folder: Path,
    dirs: CloneDirs,
    *,
    run=run_bounded,
    fetch_fn: FetchFn = fetch,
    usage_fn=shutil.disk_usage,
) -> CloneResult:
    """Clone one pinned commit. Only ``https`` URLs; anything else starts no process."""
    if not _is_https(entry.url):
        return _fail(REASON_CLONE_FAILED)
    return run_clone_steps(
        entry, label_folder, dirs, run=run, fetch_fn=fetch_fn, usage_fn=usage_fn
    )


def make_test_cloner(url_map: dict[str, str | Path], *, run=run_bounded) -> Cloner:
    """A cloner that differs from ``real_cloner`` only in the source of the fetch.

    ``url_map`` maps an https URL to a local bare repository. Every other
    step and check is the one ``real_cloner`` runs.
    """
    mapping = {k: str(v) for k, v in url_map.items()}

    def local_fetch(entry: Entry, dirs: CloneDirs, run_fn=run) -> str | None:
        source = mapping.get(entry.url)
        if source is None:
            return REASON_CLONE_FAILED
        result = run_fn(
            [
                "git",
                "-c",
                "protocol.allow=always",
                "-c",
                "protocol.file.allow=always",
                "fetch",
                "--depth",
                "1",
                "--no-tags",
                "--no-recurse-submodules",
                source,
                entry.sha,
            ],
            dirs.clone,
            _env(dirs),
            CENSUS_CLONE_TIMEOUT_SECONDS,
        )
        if result.timed_out:
            return REASON_CLONE_TIMED_OUT
        if result.returncode != 0:
            return REASON_CLONE_FAILED
        return None

    def cloner(entry: Entry, label_folder: Path, dirs: CloneDirs) -> CloneResult:
        if not _is_https(entry.url):
            return _fail(REASON_CLONE_FAILED)
        return run_clone_steps(entry, label_folder, dirs, run=run, fetch_fn=local_fetch)

    return cloner


def delete_label_folders(work: Path, label: str) -> None:
    """Remove the Clone and every ``<Label>-*`` folder under ``work``.

    Also removes a folder named exactly ``<Label>``. Links are not followed and
    read-only files are handled. Missing folders are fine; call it in ``finally``.
    """
    work = Path(work)
    if not label or not work.is_dir():
        return
    prefix = label + "-"
    try:
        children = list(os.scandir(work))
    except OSError:
        return
    for child in children:
        if child.name != label and not child.name.startswith(prefix):
            continue
        path = Path(child.path)
        try:
            if child.is_symlink() or not child.is_dir(follow_symlinks=False):
                path.unlink()
            else:
                delete_tree(path)
        except OSError:
            pass
