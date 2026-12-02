"""The hardener session, the 5.8 split, the proposed diff and its apply check, and the base facts.

``run_session`` makes a live worktree of the Base_Commit, prepares it (``forbidden.prepare_worktree``,
role ``agent``), runs the Kiro hardener agent through ``agents.guarded_run`` (contained, ``read_root``
the worktree) inside ``procguard.exclusive_run``, and reads the Attempt: the files that
``git status --porcelain=v1 -z --untracked-files=all`` lists, each by ``lstat`` and a bounded read.
``classify_session_facts`` is the pure 5.8 split: only a dirty status before the session and a changed
``HEAD`` or index file are DID_NOT_RUN; every status entry after the session goes to the Attempt_Check, so
a source write is the failure ``attempt check``, never a launch problem.

``compute_diff`` makes the Proposed_Diff with git from the New_Test_Files only. ``apply_check`` applies it
in a dedicated live worktree (role ``apply-check``) and compares the bytes. ``read_base_facts`` reads the
Base_Commit's ``.py`` blobs once for the pipeline.

Every git call goes through ``redrabbit._guard.run_git`` or ``run_git_write``. Two details differ from the
wording of the design because the guarded runners do not list ``git add --intent-to-add`` and ``git
cat-file --batch``: the diff of a new file is ``git diff --no-index -- /dev/null <path>`` (git computes it,
with the ``new file mode`` header; requirement 10.1 allows "an equivalent that git computes"), and the
base blobs are read with ``git cat-file blob <id>`` per blob, with the ids and sizes from ``git ls-tree -r
-z -l``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import stat
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from redrabbit import _guard, agents, containment, drill, kirohook, launchfail, procguard
from redrabbit.hardener import forbidden, fresh
from redrabbit.hardener.attempt import (
    MAX_FILE_BYTES,
    Attempt,
    AttemptFile,
    AttemptVerdict,
    BaseFacts,
    StatusEntry,
    check_diff_paths,
    parse_status_z,
)
from redrabbit.hardener.gateruns import SESSION_TIMEOUT_SECONDS, entry_id
from redrabbit.hardener.imports import allowed_imports
from redrabbit.worktree import PatchApplyError, WorktreeError

__all__ = [
    "BASE_BLOB_LIMIT", "ApplyCheck", "DiffResult", "SessionFault", "SessionResult", "apply_check",
    "classify_session_facts", "compute_diff", "read_base_facts", "read_base_py", "run_session",
]

EXCERPT_CHARS = 2000
REASON_CHARS = 300
BASE_BLOB_LIMIT = 1024 * 1024  # a Base_Commit .py file over this is left out and counted
GIT_TIMEOUT = 300.0
ADMIN_NAMES = ("HEAD", "index")
_STATUS_FAILED = re.compile(r"status:\s*Failed\b", re.IGNORECASE)
_REFUSAL_PREFIX = "red-rabbit:"


@dataclass(frozen=True)
class SessionFault:
    """A session fact that makes the session DID_NOT_RUN (Requirement 5.8)."""

    reason: str


@dataclass(frozen=True)
class SessionResult:
    ran: bool | str  # True, False, or "not started"
    launched: bool
    reason: str
    duration_seconds: float
    launch_args: tuple[str, ...]  # the prompt replaced by "sha256:<hex>"
    exit_code: int | None
    output_excerpt: str  # at most 2000 characters
    guard_refusals: tuple[str, ...]  # first 5 lines, each cut at 300
    guard_refusal_count: int
    strip: forbidden.StripResult | None
    leak: forbidden.ScanResult | None
    attempt: Attempt | None  # None unless ran
    diff_bytes: bytes | None  # filled when ``check`` accepted the Attempt
    escapes: tuple[str, ...]
    prep: forbidden.PrepFacts | None = None
    prompt_sha256: str = ""
    prompt_length: int = 0
    verdict: AttemptVerdict | None = None  # the verdict of ``check``, when one was given
    diff_error: str = ""  # why no diff was made for an accepted Attempt
    removal_error: str = ""
    agent_line: str | None = None


@dataclass(frozen=True)
class DiffResult:
    diff_bytes: bytes | None
    reason: str  # "" when the diff was made


@dataclass(frozen=True)
class ApplyCheck:
    ok: bool
    reason: str  # "" when ok, else the git message, ``diff does not reproduce <path>`` or the leak reason
    facts: Any  # IsolationFacts of the worktree (role ``apply-check``, ``required`` false, ``not required``)
    prep: forbidden.PrepFacts | None
    removal_error: str = ""


# ---------------------------------------------------------------------------
# the 5.8 split
# ---------------------------------------------------------------------------


def classify_session_facts(before_status: bytes, after_entries: Sequence[StatusEntry],
                           git_admin_before: Mapping[str, str],
                           git_admin_after: Mapping[str, str]) -> SessionFault | None:
    """The 5.8 split. Pure and total.

    A status that is not empty before the session is ``dirty before session: <first entry>``. A ``HEAD`` or
    index file whose digest differs after the session is ``git admin files changed: <name>``. Nothing else is
    a fault: ``after_entries`` never makes one, because every entry that git lists after the session goes to
    the Attempt_Check, so a write to a source file is the failure ``attempt check``.
    """
    try:
        raw = before_status.encode("utf-8") if isinstance(before_status, str) else bytes(before_status)
        if raw:
            entries = parse_status_z(raw)
            first = entries[0].path if entries else raw[:80].decode("utf-8", errors="replace")
            return SessionFault(f"dirty before session: {first}")
        names = [n for n in ADMIN_NAMES if n in git_admin_before or n in git_admin_after]
        names += sorted((set(git_admin_before) | set(git_admin_after)) - set(ADMIN_NAMES))
        for name in names:
            if git_admin_before.get(name) != git_admin_after.get(name):
                return SessionFault(f"git admin files changed: {name}")
        return None
    except Exception as exc:  # total: a fact that cannot be read is a fault, never a pass
        return SessionFault(f"session facts could not be read: {type(exc).__name__}")


# ---------------------------------------------------------------------------
# reading the worktree
# ---------------------------------------------------------------------------


def _world_plan(world: Any) -> Any:
    return getattr(world, "plan", world)


def _status_bytes(root: Path) -> bytes | None:
    proc = _guard.run_git(["status", "--porcelain=v1", "-z", "--untracked-files=all"], str(root),
                          protected=True, timeout=_guard.STATUS_TIMEOUT_SECONDS, binary=True)
    if isinstance(proc, _guard.GitRefused) or proc.returncode != 0:
        return None
    return bytes(proc.stdout)


def _git_dir(root: Path) -> Path | None:
    proc = _guard.run_git(["rev-parse", "--absolute-git-dir"], str(root), protected=True, timeout=GIT_TIMEOUT)
    if isinstance(proc, _guard.GitRefused) or proc.returncode != 0 or not proc.stdout.strip():
        return None
    return Path(proc.stdout.strip())


def _admin_digests(git_dir: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in ADMIN_NAMES:
        try:
            out[name] = hashlib.sha256((git_dir / name).read_bytes()).hexdigest()
        except OSError:
            out[name] = "missing"
    return out


def _read_attempt_file(root: Path, rel: str) -> AttemptFile:
    parts = rel.split("/")
    if not rel or any(p in ("", ".", "..") for p in parts):
        return AttemptFile(rel, None, False, False)
    path = root.joinpath(*parts)
    try:
        st = os.lstat(path)
    except OSError:
        return AttemptFile(rel, None, False, False)
    is_link = stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)
    if is_link or not stat.S_ISREG(st.st_mode):
        return AttemptFile(rel, None, False, is_link)
    try:
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as fh:
            data = fh.read(MAX_FILE_BYTES + 1)
    except OSError:
        return AttemptFile(rel, None, True, False)
    return AttemptFile(rel, data, True, False)


def _own_config_paths(spec: agents.AgentSpec) -> frozenset[str]:
    return frozenset({f"{agents.AGENTS_DIR}/{spec.name}.json".casefold(), kirohook.HOOK_FILE.casefold()})


def _read_attempt(root: Path, status: bytes, hidden: Sequence[str], skip: frozenset[str]) -> Attempt:
    entries = [e for e in parse_status_z(status) if e.path.casefold() not in skip]
    for path in hidden:  # the blind spot of skip-worktree: a hidden path that exists again
        if path.casefold() not in skip and os.path.lexists(root.joinpath(*path.split("/"))):
            entries.append(StatusEntry("H", path))
    files = {e.path: _read_attempt_file(root, e.path) for e in entries}
    return Attempt(tuple(entries), files)


def _refusal_line(stdout: str, stderr: str) -> str | None:
    """The first output line that is a guard refusal or a failed write-tool status (Requirement 5.11)."""
    for text in (stderr, stdout):
        for raw in (text or "").splitlines():
            line = raw.strip()
            if line.startswith(_REFUSAL_PREFIX) or _STATUS_FAILED.search(line):
                return line[:REASON_CHARS]
    return None


def _excerpt(run: agents.AgentRun) -> str:
    text = (run.stdout or "") + (("\n" + run.stderr) if run.stderr else "")
    return text[:EXCERPT_CHARS]


# ---------------------------------------------------------------------------
# the session
# ---------------------------------------------------------------------------


def run_session(world: Any, hole: Any, prompt: str,
                check: Callable[[Attempt], AttemptVerdict] | None = None) -> SessionResult:
    """Run one hardener session in a stripped worktree and describe what happened (tasks 3.4, 3.5).

    The steps are those of the design: live worktree of the Base_Commit, ``prepare_worktree`` (role ``agent``:
    strip, hide, empty status, leak scan), the git admin snapshot, ``procguard.exclusive_run`` around
    ``agents.guarded_run(..., read_root=<worktree>, contained=True)`` with ``dataclasses.replace(
    agents.HARDENER(tests_path), prompt=prompt)`` (``guarded_run`` writes the agent config with
    ``agents.write_config``), launch-failure classification, the platform refusal rule, the guard refusals, the
    escapes and the Attempt. A missing executable (``OSError``) is ``not started`` and not counted.

    ``check`` is optional: a function from the Attempt to the Attempt_Check verdict. When it accepts, the
    Proposed_Diff is computed (``compute_diff``) while the worktree still exists and kept in ``diff_bytes``. A
    refused Attempt produces no diff bytes. The worktree is removed before this returns; a removal failure is in
    ``removal_error`` and ``world.removal_error``.
    """
    started = time.monotonic()
    plan = _world_plan(world)
    repo = Path(getattr(plan, "repo"))
    record = getattr(plan, "record", None)
    base_commit = getattr(plan, "base_commit", None) or getattr(record, "base_commit")
    tests_path = getattr(plan, "tests_path")
    prefix = tuple(getattr(plan, "kiro_cli"))
    limits = getattr(world, "limits", None)
    seconds = int(getattr(limits, "session_seconds", SESSION_TIMEOUT_SECONDS))
    spec = dataclasses.replace(agents.HARDENER(tests_path), prompt=prompt)
    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    shown = tuple(agents.launch_args(spec, prompt, prefix)[:-1]) + (f"sha256:{digest}",)
    number = len(getattr(world, "sessions", ()) or ())
    position = getattr(hole, "position", number)
    escapes_before = procguard.escapes_pending()

    def outcome(reason: str, *, ran: bool | str = "not started", launched: bool = False, excerpt: str = "",
                exit_code: int | None = None, refusals: tuple[tuple[str, ...], int] = ((), 0),
                prep: forbidden.PrepFacts | None = None, attempt: Attempt | None = None,
                escapes: tuple[str, ...] = (), agent_line: str | None = None) -> SessionResult:
        strip = leak = None
        if prep is not None:
            strip = forbidden.StripResult(deleted=prep.deleted_all, hidden=prep.hidden_all)
            leak = forbidden.ScanResult(clean=not prep.fault.startswith("forbidden material"),
                                        first=None if prep.leak_scan in ("clean",) or prep.leak_scan.startswith("not run")
                                        else prep.leak_scan, scanned=prep.scanned, skipped_large=prep.skipped_large)
        return SessionResult(
            ran=ran, launched=launched, reason=reason[:REASON_CHARS], duration_seconds=time.monotonic() - started,
            launch_args=shown, exit_code=exit_code, output_excerpt=excerpt, guard_refusals=refusals[0],
            guard_refusal_count=refusals[1], strip=strip, leak=leak, attempt=attempt, diff_bytes=None,
            escapes=escapes, prep=prep, prompt_sha256=digest, prompt_length=len(prompt), agent_line=agent_line)

    def inside(handle: drill.WorktreeHandle) -> SessionResult:
        root = Path(handle.path)
        prep = forbidden.prepare_worktree(handle, "agent", world.material)
        if prep.fault:
            return outcome(prep.fault, prep=prep)
        before = _status_bytes(root)
        git_dir = _git_dir(root)
        if before is None or git_dir is None:
            return outcome("git status failed before the session", prep=prep)
        admin_before = _admin_digests(git_dir)
        fault = classify_session_facts(before, (), admin_before, admin_before)
        if fault is not None:
            return outcome(fault.reason, prep=prep)
        try:
            with procguard.exclusive_run(os.environ):
                run = agents.guarded_run(
                    repo, root, spec, prompt, seconds, kiro_cli=list(prefix), hook_python=sys.executable,
                    base_commit=base_commit, read_root=root, contained=True)
        except (OSError, ValueError, containment.ContainmentError) as exc:
            return outcome(f"the session could not start: {type(exc).__name__}: {exc}", prep=prep)
        pending = procguard.escapes_pending()
        new_escapes = tuple(pending[len(escapes_before):]) if len(pending) >= len(escapes_before) else tuple(pending)
        refusals = fresh.refusal_lines([run.stdout or "", run.stderr or ""])
        common = dict(launched=run.launched, excerpt=_excerpt(run), exit_code=run.exit_code, refusals=refusals,
                      prep=prep, escapes=new_escapes, agent_line=run.agent_line)
        if run.verdict != agents.RAN:
            quote = launchfail.launch_failure(run.exit_code, run.stdout, run.stderr)
            reason = f"{quote}; {run.reason}" if quote else run.reason
            return outcome(reason or "the session did not run", ran=False, **common)
        after = _status_bytes(root)
        git_dir_after = _git_dir(root)
        if after is None or git_dir_after is None:
            return outcome("git status failed after the session", ran=False, **common)
        admin_after = _admin_digests(git_dir_after)
        fault = classify_session_facts(before, parse_status_z(after), admin_before, admin_after)
        if fault is not None:
            return outcome(fault.reason, ran=False, **common)
        attempt = _read_attempt(root, after, prep.hidden_all, _own_config_paths(spec))
        if not attempt.entries:
            line = _refusal_line(run.stdout, run.stderr)
            if line is not None:
                return outcome(line, ran=False, **common)
        result = outcome("", ran=True, attempt=attempt, **common)
        if check is not None:
            verdict = check(attempt)
            result = dataclasses.replace(result, verdict=verdict)
            if verdict.accepted:
                made = compute_diff(root, verdict.new_files, _check_base(world), is_test_path=getattr(
                    world, "is_test_path", None))
                result = dataclasses.replace(result, diff_bytes=made.diff_bytes, diff_error=made.reason)
        return result

    result: SessionResult | None = None
    handle: drill.WorktreeHandle | None = None
    try:
        with drill.live_worktree(repo, base_commit, entry_id(f"agent-{position}", "session", 0), None,
                                 world.ledger) as handle:
            result = inside(handle)
    except (WorktreeError, OSError) as exc:
        if result is None:
            result = outcome(f"the worktree could not be created: {exc}")
    assert result is not None
    if handle is not None and handle.removal_error:
        result = dataclasses.replace(result, removal_error=str(handle.removal_error))
        try:
            world.removal_error = str(handle.removal_error)  # the pipeline stops on it
        except AttributeError:
            pass
    return result


def _check_base(world: Any) -> BaseFacts | None:
    return getattr(world, "base", None)


# ---------------------------------------------------------------------------
# the proposed diff and the apply check
# ---------------------------------------------------------------------------


def compute_diff(worktree: Path, new_files: Sequence[str], base: BaseFacts | None,
                 is_test_path: Callable[[str], bool] | None = None) -> DiffResult:
    """The Proposed_Diff, made by git from the New_Test_Files only (Requirements 10.1, 10.2, 10.5, 10.6).

    For each new file ``git diff --no-index --no-color --no-ext-diff --no-textconv -- /dev/null <path>`` runs
    in ``worktree`` through ``run_git`` (argument list, bytes, a timeout, ``core.autocrlf=false``), so carriage
    returns survive. The diffs are joined in the order of ``new_files``. A failed git call, an empty diff or a
    ``check_diff_paths`` refusal gives ``DiffResult(None, reason)``. The agent never writes a diff.
    """
    root = Path(worktree)
    chunks: list[bytes] = []
    for rel in new_files:
        proc = _guard.run_git(
            ["diff", "--no-index", "--no-color", "--no-ext-diff", "--no-textconv", "--", "/dev/null", rel],
            str(root), timeout=GIT_TIMEOUT, config=("core.autocrlf=false",), binary=True)
        if isinstance(proc, _guard.GitRefused) or proc.returncode not in (0, 1) or not proc.stdout:
            err = proc.stderr.decode("utf-8", errors="replace") if isinstance(proc.stderr, bytes) else str(proc.stderr)
            return DiffResult(None, f"git diff failed for {rel}: {err.strip()[:200] or 'no output'}"[:REASON_CHARS])
        chunks.append(bytes(proc.stdout))
    data = b"".join(chunks)
    if not data:
        return DiffResult(None, "the proposed diff is empty")
    if base is not None:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return DiffResult(None, "the proposed diff is not UTF-8 text")
        refusal = check_diff_paths(text, base, is_test_path)
        if refusal:
            return DiffResult(None, str(refusal)[:REASON_CHARS])
    return DiffResult(data, "")


def apply_check(world: Any, diff_bytes: bytes, attempt: Attempt, new_files: Sequence[str],
                label: str = "apply-check") -> ApplyCheck:
    """Apply the Proposed_Diff in a dedicated live worktree and compare every applied file (Requirement 10.4).

    The worktree has the role ``apply-check``: it is on the live list and in the ledger, stripped and
    leak-scanned by ``prepare_worktree`` (Requirement 22.8), runs no test, has ``required`` false and the
    isolation result ``not required``. The diff goes through ``drill.live_worktree(..., patch=diff)``; the
    Repo is never touched. A diff that does not apply is the git message; a file whose bytes differ from the
    Attempt's, or a file the diff made that is not a New_Test_File, is ``diff does not reproduce <path>``; a
    leak-scan match is ``forbidden material on disk: <first path>``.
    """
    from redrabbit.hardener.isolation import IsolationFacts

    plan = _world_plan(world)
    repo = Path(getattr(plan, "repo"))
    base_commit = getattr(plan, "base_commit", None) or getattr(getattr(plan, "record", None), "base_commit")
    try:
        text = bytes(diff_bytes).decode("utf-8")
    except UnicodeDecodeError:
        return ApplyCheck(False, "the proposed diff is not UTF-8 text", None, None)
    wanted = {p: attempt.files.get(p) for p in new_files}
    state: dict[str, Any] = {}

    def facts_of(path: Path) -> IsolationFacts:
        return IsolationFacts(role="apply-check", path=str(path), required=False, mechanism=None,
                              platform=sys.platform, result="not required", reason="", self_test="not run",
                              readable_forbidden_paths=(), writable_paths=(), canary_result="not run")

    def inside(handle: drill.WorktreeHandle) -> None:
        root = Path(handle.path)
        state["facts"] = facts_of(root)
        prep = forbidden.prepare_worktree(handle, "apply-check", world.material)
        state["prep"] = prep
        if prep.fault:
            state["reason"] = prep.fault
            return
        status = _status_bytes(root)
        if status is None:
            state["reason"] = "git status failed in the apply-check worktree"
            return
        made = {e.path for e in parse_status_z(status) if e.code == "??"}
        for rel in sorted(made - set(wanted)):
            state["reason"] = f"diff does not reproduce {rel}"
            return
        for rel in new_files:
            expected = wanted[rel]
            got = _read_attempt_file(root, rel)
            if expected is None or expected.data is None or got.data is None or got.data != expected.data:
                state["reason"] = f"diff does not reproduce {rel}"
                return

    handle: drill.WorktreeHandle | None = None
    try:
        with drill.live_worktree(repo, base_commit, entry_id(label, "full", 0), text, world.ledger) as handle:
            inside(handle)
    except PatchApplyError as exc:
        state.setdefault("reason", str(exc))
    except (WorktreeError, OSError) as exc:
        state.setdefault("reason", f"worktree could not be created: {exc}")
    removal = str(handle.removal_error) if handle is not None and handle.removal_error else ""
    reason = str(state.get("reason", ""))[:REASON_CHARS]
    return ApplyCheck(ok=not reason and not removal, reason=reason, facts=state.get("facts") or facts_of(Path("")),
                      prep=state.get("prep"), removal_error=removal)


# ---------------------------------------------------------------------------
# the base facts
# ---------------------------------------------------------------------------


def read_base_py(repo: Path, base_commit: str) -> tuple[Mapping[str, bytes] | None, frozenset[str], int]:
    """``(base_py, base_paths, left_out)`` of the Base_Commit, or ``(None, frozenset(), 0)`` on a git fault.

    ``git ls-tree -r -z -l`` lists every path with its size; every ``.py`` blob of at most 1 MB is read with
    ``git cat-file blob <id>`` (argument lists, bytes, a timeout). Larger files are left out and counted. An
    empty mapping is never used as a stand-in: a fault is ``None``.
    """
    listed = _guard.run_git(["ls-tree", "-r", "-z", "-l", "--full-tree", base_commit], str(repo),
                            timeout=GIT_TIMEOUT, binary=True)
    if isinstance(listed, _guard.GitRefused) or listed.returncode != 0:
        return None, frozenset(), 0
    paths: set[str] = set()
    blobs: list[tuple[str, str, int]] = []
    left_out = 0
    for record in bytes(listed.stdout).split(b"\0"):
        if not record:
            continue
        meta, _tab, name = record.partition(b"\t")
        fields = meta.decode("ascii", errors="replace").split()
        if len(fields) < 4 or not name:
            return None, frozenset(), 0
        mode, kind, oid, size = fields[0], fields[1], fields[2], fields[3]
        path = name.decode("utf-8", errors="replace")
        paths.add(path.replace("\\", "/").casefold())
        if kind != "blob" or mode == "120000" or not path.endswith(".py"):
            continue
        number = int(size) if size.isdigit() else BASE_BLOB_LIMIT + 1
        if number > BASE_BLOB_LIMIT:
            left_out += 1
            continue
        blobs.append((path, oid, number))
    base_py: dict[str, bytes] = {}
    for path, oid, _size in blobs:
        proc = _guard.run_git(["cat-file", "blob", oid], str(repo), timeout=GIT_TIMEOUT, binary=True)
        if isinstance(proc, _guard.GitRefused) or proc.returncode != 0:
            return None, frozenset(), 0
        base_py[path] = bytes(proc.stdout)
    return base_py, frozenset(paths), left_out


def read_base_facts(repo: Path, base_commit: str, tests_path: str,
                    requirement_texts: Sequence[str] = ()) -> BaseFacts:
    """``BaseFacts`` of the Base_Commit, read once per run (task 3.16).

    ``base_py`` holds every ``.py`` blob (files over 1 MB left out), ``base_paths`` every path (casefolded
    POSIX) and ``allowed_imports`` is computed from the same bytes. A git fault leaves ``base_py`` as ``None``,
    so ``check_attempt`` refuses with ``dependency source not available``.
    """
    base_py, base_paths, _left_out = read_base_py(Path(repo), base_commit)
    if base_py is None:
        return BaseFacts(tests_path=tests_path, base_paths=frozenset(), allowed_imports=frozenset(), base_py=None)
    return BaseFacts(tests_path=tests_path, base_paths=base_paths,
                     allowed_imports=allowed_imports(base_py, requirement_texts), base_py=base_py)
