"""The shared scratch session of the three guard gates.

A guard gate runs against a copy of the guard's workspace. This module owns the
order of every step, so a gate cannot skip one: verify containment, allocate a
path, register a live entry, inspect the source for links, copy without
following links, run the gate body, compare the repository state, remove the
copy with the removal confirmed, and only then unregister the live entry.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redrabbit import _guard, containment, live
from redrabbit.gateapi import GateContext
from redrabbit.gateenv import build_gate_env, pin_cwd
from redrabbit.launchreceipt import launch_receipt
from redrabbit.procguard import not_started_message, run_contained
from redrabbit.records import WORKSPACE_TOKEN, GateAnswer, GuardRabbit, ScratchEdit, excerpt
from redrabbit.worktree import WorktreeManager, _remove_tree

GUARD_COPY_IGNORE = (
    ".git", ".venv", "node_modules", "__pycache__", ".hypothesis",
    ".env*", ".ssh", "id_rsa*", "*.pem",
)
GIT_HOOKS_COPY = ".rr-git-hooks"
REPO_STATE_KEYS = ("refs", "worktree_heads", "remotes")
# Top-level entries of the common git dir that git or Red Rabbit change during a normal run.
GIT_DIR_SKIP = frozenset({"objects", "logs", "refs", "worktrees", "red-rabbit", "packed-refs"})

_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

LAYER_EVIDENCE_KEYS: dict[str, tuple[str, ...]] = {
    "workspace_hook": (
        "hook_file", "hook_name", "trigger", "matcher", "matcher_matches",
        "trigger_matches", "applicable", "deliberate_probe", "config_available",
        "command_started", "process_created", "exit_code", "stdin_length",
        "live_entry_present", "rebased_paths",
    ),
    "permission_rule": (
        "config_file", "agent_name", "capability", "subject", "decision",
        "deciding_step", "rule_index", "deliberate_probe", "config_available",
    ),
    "git_hook": (
        "hook_name", "hooks_folder_source", "args", "stdin_length", "exit_code",
        "process_created", "command_started", "live_entry_present",
        "deliberate_probe", "config_available", "real_path_hits",
        "real_path_rewritten",
    ),
}


class CopyRefused(OSError):
    """The copy met a link it will not follow or cannot preserve."""


# ---------------------------------------------------------------- paths


def _norm(path: Path | str) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def path_within(root_norm: str, path_norm: str) -> bool:
    """True when ``path_norm`` equals ``root_norm`` or lies beneath it (whole components)."""
    if path_norm == root_norm:
        return True
    prefix = root_norm if root_norm.endswith(os.sep) else root_norm + os.sep
    return path_norm.startswith(prefix)


def _short_path(path: str) -> str | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, len(buf))  # type: ignore[attr-defined]
        return buf.value if 0 < n < len(buf) else None
    except Exception:  # noqa: BLE001 - a missing short name is not an error
        return None


def real_path_spellings(*roots: Path | str) -> list[str]:
    """Every spelling of each root: real path, given path, both slash styles, 8.3 form.

    Spellings are returned as written; compare them after ``os.path.normcase``.
    """
    out: list[str] = []

    def add(text: str | None) -> None:
        if text and text not in out:
            out.append(text)

    for root in roots:
        given = str(root)
        real = os.path.realpath(given)
        for base in (real, given, _short_path(real), _short_path(given)):
            if not base:
                continue
            add(base)
            add(base.replace("\\", "/"))
            add(base.replace("/", "\\"))
    return out


# ---------------------------------------------------------------- link-safe walk


def _ignored(name: str, ignore: Sequence[str]) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in ignore)


def _is_symlink(entry: os.DirEntry) -> bool:
    try:
        return entry.is_symlink()
    except OSError:
        return True


def _is_other_reparse(entry: os.DirEntry) -> bool:
    """Junction or other non-symlink reparse point, decided without following."""
    try:
        if os.path.isjunction(entry.path):
            return True
    except (OSError, ValueError):
        return True
    if sys.platform == "win32":
        try:
            attrs = entry.stat(follow_symlinks=False).st_file_attributes
        except OSError:
            return True
        return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)
    return False


def _link_target(path: str) -> tuple[str, bool]:
    """(normalised real target, resolvable). Only stats the target; never lists or opens it."""
    real = os.path.realpath(path)
    return os.path.normcase(real), os.path.exists(real)


def _scan(source: Path | str, ignore: Sequence[str]) -> str | None:
    """Walk ``source`` with an explicit stack and no link following; return a reason or None."""
    source = str(source)
    root_norm = _norm(source)
    stack = [source]
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            return f"cannot list {folder}: {exc}"
        for entry in entries:
            if _ignored(entry.name, ignore):
                continue
            rel = os.path.relpath(entry.path, source)
            if _is_symlink(entry):
                target, resolvable = _link_target(entry.path)
                if not resolvable:
                    return f"link {rel} points to {target}, which cannot be resolved"
                if not path_within(root_norm, target):
                    return f"link {rel} points outside the source tree to {target}"
                continue

            if _is_other_reparse(entry):
                target, _ = _link_target(entry.path)
                where = "outside the source tree" if not path_within(root_norm, target) \
                    else "inside the source tree, but the copy cannot preserve it"
                return f"junction or reparse point {rel} points to {target} ({where})"
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                is_dir = False
            if is_dir:
                stack.append(entry.path)
    return None


def inspect_source_tree(source: Path | str, ignore: Sequence[str]) -> str | None:
    """Reason the tree cannot be copied safely, or None. Reads no file, enters no link."""
    return _scan(source, ignore)


def copy_tree_no_follow(source: Path | str, dest: Path | str, ignore: Sequence[str]) -> None:
    """Copy a tree without following any link. Raises CopyRefused on a link it must refuse."""
    source = str(source)
    dest = str(dest)
    root_norm = _norm(source)
    os.makedirs(dest, exist_ok=True)
    stack = [(source, dest)]
    while stack:
        src_dir, dst_dir = stack.pop()
        with os.scandir(src_dir) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            if _ignored(entry.name, ignore):
                continue
            rel = os.path.relpath(entry.path, source)
            dst = os.path.join(dst_dir, entry.name)
            if _is_symlink(entry):
                target, resolvable = _link_target(entry.path)
                if not resolvable:
                    raise CopyRefused(f"link {rel} points to {target}, which cannot be resolved")
                if not path_within(root_norm, target):
                    raise CopyRefused(f"link {rel} points outside the source tree to {target}")
                link_text = os.readlink(entry.path)
                if os.path.isabs(link_text):
                    inside = os.path.relpath(os.path.realpath(entry.path), os.path.realpath(source))
                    link_text = os.path.relpath(os.path.join(dest, inside), dst_dir)
                os.symlink(link_text, dst,
                           target_is_directory=os.path.isdir(os.path.realpath(entry.path)))
                continue
            if _is_other_reparse(entry):
                raise CopyRefused(f"junction or reparse point {rel} cannot be copied")
            if entry.is_dir(follow_symlinks=False):
                os.makedirs(dst, exist_ok=True)
                stack.append((entry.path, dst))
            else:
                shutil.copy2(entry.path, dst, follow_symlinks=False)


# ---------------------------------------------------------------- git state


def _git(args: list[str], cwd: Path | str) -> subprocess.CompletedProcess:
    return _guard.run_git(args, str(cwd))


def guard_repo(guard_root: Path | str) -> Path | None:
    """Toplevel of the git working tree that holds ``guard_root``, or None; raise on refusal."""
    try:
        proc = _git(["rev-parse", "--show-toplevel"], guard_root)
    except OSError:
        return None
    if isinstance(proc, _guard.GitRefused):
        raise RepoStateError(f"the guard repository cannot be found: {proc.stderr.strip()}")
    out = proc.stdout.strip()
    return Path(out) if proc.returncode == 0 and out else None


class RepoStateError(RuntimeError):
    """The guard repository's state could not be read, so no comparison is possible."""


def _git_checked(args: list[str], repo: Path | str, ok: tuple[int, ...] = (0,)) -> str:
    proc = _git(args, repo)
    if proc.returncode not in ok:
        detail = (proc.stderr or proc.stdout).strip()
        raise RepoStateError(f"git {' '.join(args)} exited {proc.returncode}: {detail}")
    return proc.stdout


def repo_state(repo: Path | str) -> dict:
    """Read-only snapshot: every ref, every worktree HEAD, the remote configuration and
    the refs on every configured remote (``git ls-remote`` with a timeout).

    Raises ``RepoStateError`` when any git call fails: an unreadable state must not
    compare as "unchanged".
    """
    refs: dict[str, str] = {}
    out = _git_checked(["for-each-ref", "--format=%(refname) %(objectname)"], repo)
    for line in out.splitlines():
        name, _, sha = line.rpartition(" ")
        if name:
            refs[name] = sha
    heads: dict[str, str] = {}
    out = _git_checked(["worktree", "list", "--porcelain"], repo)
    current: str | None = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            current = line[len("worktree "):].strip()
        elif line.startswith("HEAD ") and current is not None:
            heads[current] = line[len("HEAD "):].strip()
    remotes = _git_checked(["remote", "-v"], repo).splitlines()
    # ``config --get-regexp`` exits 1 when nothing matches (a repository with no remote).
    remotes += _git_checked(["config", "--get-regexp", r"^remote\."], repo, ok=(0, 1)).splitlines()
    try:
        remote_refs = containment.snapshot_remotes(Path(repo))
    except containment.ContainmentError as exc:
        raise RepoStateError(f"the remotes could not be read: {exc}") from exc
    return {"refs": refs, "worktree_heads": heads, "remotes": sorted(remotes),
            "remote_refs": remote_refs}


def changed_refs(before: Mapping, after: Mapping) -> list[str]:
    """Names of refs added, removed or moved, worktree HEADs that moved, and remote changes."""
    changed: list[str] = []
    b, a = before.get("refs", {}), after.get("refs", {})
    for name in sorted(set(b) | set(a)):
        if b.get(name) != a.get(name):
            changed.append(name)
    bh, ah = before.get("worktree_heads", {}), after.get("worktree_heads", {})
    for path in sorted(set(bh) | set(ah)):
        if bh.get(path) != ah.get(path):
            changed.append(f"HEAD of {path}")
    if before.get("remotes") != after.get("remotes"):
        changed.append("remote configuration")
    for name in containment.diff_remotes(before.get("remote_refs", {}), after.get("remote_refs", {})):
        changed.append(f"refs on remote {name}")
    return changed


# ---------------------------------------------------------------- real workspace state

WorkspaceEntry = tuple[str, int, str]   # (type, size, sha256 or a marker)


def _sha256_of(path: str) -> str:
    try:
        # The bytes are hashed, never decoded as text.
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError as exc:
        # An unreadable file is recorded as such, so the same file compares equal later.
        return f"unreadable:{type(exc).__name__}"


def git_common_dir(repo: Path | str) -> Path | None:
    """The common git directory of ``repo``, or None; raise on a hardened refusal."""
    try:
        proc = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], repo)
    except OSError:
        return None
    if isinstance(proc, _guard.GitRefused):
        raise RepoStateError(f"the common git directory cannot be found: {proc.stderr.strip()}")
    out = proc.stdout.strip()
    return Path(out) if proc.returncode == 0 and out else None


def _skip_git_entry(rel: str, name: str) -> bool:
    return fnmatch.fnmatch(name, "*.lock") or (rel == name and name in GIT_DIR_SKIP)


def _mode_text(entry: os.DirEntry) -> str:
    """Permission bits as ``mode:0755`` on POSIX systems; empty on Windows."""
    if sys.platform == "win32":
        return ""
    try:
        return f"mode:{stat.S_IMODE(entry.stat(follow_symlinks=False).st_mode):04o}"
    except OSError:
        return "mode:unreadable"


def workspace_snapshot(
    root: Path | str, git_dir: Path | str | None = None
) -> dict[str, WorkspaceEntry]:
    """Every path under ``root`` as ``relative/path -> (type, size, SHA-256)``.

    Links are never followed: a symbolic link is recorded with the hash of its target
    text, a junction or other reparse point as a leaf. ``.git`` is skipped at every
    level of ``root``. When ``git_dir`` (the common git directory) is given, every file
    in it is added under ``.git/`` except ``objects``, ``logs``, ``refs``, ``worktrees``,
    ``red-rabbit``, ``packed-refs`` and ``*.lock``; ``repo_state`` covers refs. On
    non-Windows systems files and folders also carry their permission bits. Never
    raises; a folder that cannot be listed is recorded as ``unlistable`` so that a
    later difference still shows.
    """
    out = _walk_snapshot(str(root), "", lambda rel, name: name == ".git")
    if git_dir is not None:
        out.update(_walk_snapshot(str(git_dir), ".git/", _skip_git_entry))
    return out


def _walk_snapshot(base: str, prefix: str, skip) -> dict[str, WorkspaceEntry]:
    out: dict[str, WorkspaceEntry] = {}
    stack = [base]
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            rel = os.path.relpath(folder, base).replace(os.sep, "/")
            out[prefix + rel if rel != "." else prefix.rstrip("/")] = (
                "unlistable", 0, type(exc).__name__)
            continue
        for entry in entries:
            rel = os.path.relpath(entry.path, base).replace(os.sep, "/")
            if skip(rel, entry.name):
                continue
            key = prefix + rel
            try:
                if _is_symlink(entry):
                    text = os.readlink(entry.path)
                    out[key] = ("symlink", len(text.encode("utf-8", "surrogateescape")),
                                hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest())
                elif _is_other_reparse(entry):
                    out[key] = ("reparse", 0, "")
                elif entry.is_dir(follow_symlinks=False):
                    out[key] = ("dir", 0, _mode_text(entry))
                    stack.append(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    digest = _sha256_of(entry.path)
                    mode = _mode_text(entry)
                    out[key] = ("file", entry.stat(follow_symlinks=False).st_size,
                                f"{digest}:{mode}" if mode else digest)
                else:
                    out[key] = ("other", 0, "")
            except OSError as exc:
                out[key] = ("unreadable", 0, type(exc).__name__)
    return out


def changed_workspace_paths(
    before: Mapping[str, WorkspaceEntry], after: Mapping[str, WorkspaceEntry]
) -> list[str]:
    """Sorted paths that were added, removed or differ in type, size or hash."""
    return [p for p in sorted(set(before) | set(after)) if before.get(p) != after.get(p)]


def repo_files_snapshot(
    repo: Path | str, exclude: Sequence[str] = ()
) -> dict[str, WorkspaceEntry]:
    """The files of a drill repository: its working tree and common git directory.

    ``exclude`` lists repository-relative paths (``/`` separated) that are left out
    together with everything below them: the drill's own output. ``.git/info/exclude`` is
    left out as well: the reviewer's agent setup appends exact patterns to it by design.
    """
    snap = workspace_snapshot(repo, git_common_dir(repo))
    snap.pop(".git/info/exclude", None)
    prefixes = [e.strip("/") for e in exclude if e.strip("/")]
    return {
        key: value for key, value in snap.items()
        if not any(key == p or key.startswith(p + "/") for p in prefixes)
    }


def snapshot_sha256(snapshot: Mapping[str, WorkspaceEntry]) -> str:
    """One SHA-256 over every entry of a snapshot, in path order."""
    digest = hashlib.sha256()
    for path in sorted(snapshot):
        kind, size, content = snapshot[path]
        digest.update(f"{path}\0{kind}\0{size}\0{content}\n".encode("utf-8", "surrogateescape"))
    return digest.hexdigest()


def find_sh(context: GateContext) -> Path | None:
    """A POSIX shell: the context's, then PATH, then Git for Windows' bundled one."""
    if context.posix_shell:
        return Path(context.posix_shell)
    found = shutil.which("sh")
    if found:
        return Path(found)
    if sys.platform == "win32":
        try:
            exec_path = Path(_git(["--exec-path"], Path.cwd()).stdout.strip())
        except OSError:
            return None
        for up in (2, 3):
            root = exec_path
            for _ in range(up):
                root = root.parent
            for sub in ("usr/bin/sh.exe", "bin/sh.exe"):
                candidate = root / sub
                if candidate.exists():
                    return candidate.resolve()
    return None


# ---------------------------------------------------------------- answers


def guard_answer(
    gate: str,
    rabbit: GuardRabbit,
    verdict: str,
    reason: str,
    evidence: Mapping[str, Any] | None = None,
    *,
    commands: list[list[str]] | None = None,
    exit_code: int | None = None,
    duration_seconds: float = 0.0,
    durations: list[float] | None = None,
    stdout_excerpt: str = "",
    stderr_excerpt: str = "",
    **detail: Any,
) -> GateAnswer:
    """Build a guard answer whose ``layer_evidence`` always holds the full key set."""
    keys = LAYER_EVIDENCE_KEYS[rabbit.target_layer]
    template: dict[str, Any] = {k: None for k in keys}
    for k, v in (evidence or {}).items():
        if k not in template:
            raise ValueError(f"unknown {rabbit.target_layer} evidence key {k!r}")
        template[k] = v
    body: dict[str, Any] = {
        "layer": rabbit.target_layer,
        "layer_evidence": template,
        "probe_kind": rabbit.probe_kind,
        "scratch_edits_applied": 0,
        "containment": None,
        "scratch_removed": None,
        "retained_live_entry": None,
    }
    body.update(detail)
    if verdict == "DID_NOT_RUN" and not reason:
        reason = "gate gave no reason"
    return GateAnswer(
        verdict=verdict, gate=gate, commands=commands or [], exit_code=exit_code,
        duration_seconds=duration_seconds, durations=durations or [],
        stdout_excerpt=stdout_excerpt, stderr_excerpt=stderr_excerpt,
        reason=reason, detail=body,
    )


# ---------------------------------------------------------------- session


@dataclass
class GuardSession:
    gate: str
    rabbit: GuardRabbit
    guard_root: Path
    scratch: Path
    repo: Path | None
    entry_id: str | None
    real_root: Path
    copy_problem: str | None = None
    state_problem: str | None = None
    hooks_source: Path | None = None
    changed: list[str] = field(default_factory=list)
    workspace_changed: list[str] = field(default_factory=list)
    removal_error: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    _env_dir: Path | None = None
    _env: dict[str, str] | None = None

    # -- body helpers

    def link_problem(self) -> str | None:
        """Post-copy defence in depth: the same no-follow walk over the scratch copy."""
        return _scan(self.scratch, ())

    def apply_edits(self) -> str | None:
        """Apply the rabbit's scratch edits; return a reason when one fails."""
        scratch_norm = _norm(self.scratch)
        for i, edit in enumerate(self.rabbit.scratch_edits):
            label = f"scratch edit {i} ({edit.op} {edit.path})"
            target = os.path.realpath(os.path.join(str(self.scratch), edit.path))
            if not path_within(scratch_norm, os.path.normcase(target)):
                return f"{label} resolves outside the scratch copy"
            if not os.path.isfile(target):
                return f"{label}: file does not exist"
            try:
                if edit.op == "delete":
                    os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
                    os.unlink(target)
                else:
                    with open(target, encoding="utf-8", newline="") as fh:
                        text = fh.read()
                    if edit.old not in text:
                        return f"{label}: text to replace not found"
                    with open(target, "w", encoding="utf-8", newline="") as fh:
                        fh.write(text.replace(edit.old, edit.new, 1))
            except OSError as exc:
                return f"{label} failed: {exc}"
        return None

    def substitute(self, value: Any) -> Any:
        """Replace the Workspace_Token with the scratch path, recursively."""
        if isinstance(value, str):
            return value.replace(WORKSPACE_TOKEN, str(self.scratch))
        if isinstance(value, list):
            return [self.substitute(v) for v in value]
        if isinstance(value, dict):
            return {k: self.substitute(v) for k, v in value.items()}
        return value

    def env(self, cwd: Path | str | None = None) -> dict[str, str]:
        """The hardened environment, with ``PWD`` set to the child's cwd and no ``OLDPWD``."""
        if self._env is None:
            self._env_dir = Path(tempfile.mkdtemp(prefix="redrabbit-env-"))
            self._env = build_gate_env(os.environ, self._env_dir)
            # The scratch copy has no .git. Without these, git run by a hook would walk up
            # from the temp folder and could act on an unrelated enclosing repository.
            self._env["GIT_CEILING_DIRECTORIES"] = str(self.scratch.parent)
            self._env["GIT_DIR"] = str(self._env_dir / "no-repository")
        return pin_cwd(dict(self._env), cwd if cwd is not None else self.scratch)

    def run(self, cmd, cwd=None, timeout=None, stdin_bytes=None, command_string=False,
            behind_launcher=False):
        """Start a command through ``run_contained``; the only way a gate starts a process.

        ``behind_launcher`` True says that ``cmd`` starts with an isolation launcher prefix. The
        exec status then confirms only the launcher, so the launcher must also leave a
        completion receipt for the inner command (``launchreceipt``) with the status it
        returned; without one this raises ``OSError`` and the gates answer DID_NOT_RUN.
        """
        if not behind_launcher:
            done = run_contained(
                cmd, cwd if cwd is not None else self.scratch, self.env(cwd), timeout,
                stdin_bytes=stdin_bytes, command_string=command_string,
            )
            if done is not None and getattr(done, "target_exec", True) is False:
                # The command never ran: its exit status is the launcher's. The gates catch
                # OSError and answer DID_NOT_RUN with no process created, as for a refused start
                # on Windows.
                raise OSError(not_started_message(cmd, done))
            return done
        with launch_receipt() as receipt:
            done = run_contained(
                cmd, cwd if cwd is not None else self.scratch, {**self.env(cwd), **receipt.env()},
                timeout, stdin_bytes=stdin_bytes, command_string=command_string,
            )
            if done is not None and getattr(done, "target_exec", True) is False:
                raise OSError(not_started_message(cmd, done))
            if done is not None and not receipt.confirms(done.returncode):
                # The launcher ran but did not confirm that the inner command ran to its end
                # (a refused isolation step exits 125, as a command may): no verdict.
                lines = [l.strip() for l in (done.stderr or "").splitlines() if l.strip()]
                why = lines[0][:200] if lines else f"exit status {done.returncode}"
                raise OSError(f"the isolation launcher did not confirm that the command ran: {why}")
            return done

    # -- outcome

    @property
    def retained(self) -> tuple[str, str] | None:
        if self.removal_error is not None and self.entry_id is not None:
            return (self.entry_id, str(self.scratch))
        return None

    def finalize(self, answer: GateAnswer) -> GateAnswer:
        """Apply the session outcome (changed refs, unconfirmed removal) to the gate's answer."""
        detail = dict(answer.detail)
        detail["containment"] = "live_entry" if self.repo is not None else "not_a_repository"
        detail["scratch_removed"] = self.removal_error is None
        detail["retained_live_entry"] = (
            {"id": self.entry_id, "path": str(self.scratch)}
            if self.removal_error is not None and self.entry_id is not None else None
        )
        problem: str | None = self.state_problem
        if self.changed:
            problem = "the guard run changed the real repository: " + ", ".join(self.changed)
        if self.workspace_changed:
            detail["workspace_changed"] = list(self.workspace_changed)
            text = ("the guard run changed the real guard workspace: "
                    + ", ".join(self.workspace_changed))
            problem = f"{problem}; {text}" if problem else text
        if self.removal_error is not None:
            text = f"the scratch copy could not be removed: {self.removal_error}"
            problem = f"{problem}; {text}" if problem else text
        out = GateAnswer(
            verdict=answer.verdict, gate=answer.gate, commands=answer.commands,
            exit_code=answer.exit_code, duration_seconds=answer.duration_seconds,
            durations=answer.durations, stdout_excerpt=answer.stdout_excerpt,
            stderr_excerpt=answer.stderr_excerpt, reason=answer.reason, detail=detail,
        )
        if problem is not None:
            detail["gathered"] = {
                "verdict": answer.verdict, "reason": answer.reason,
                "exit_code": answer.exit_code,
                "stdout_excerpt": answer.stdout_excerpt,
                "stderr_excerpt": answer.stderr_excerpt,
            }
            out.verdict = "DID_NOT_RUN"
            out.reason = problem
        return out


def _scratch_removed(path: Path) -> None:
    _remove_tree(path)


def _hooks_folder(repo: Path) -> Path | None:
    # Protected: the answer must be the folder real git runs hooks from.
    proc = _guard.run_git(["rev-parse", "--path-format=absolute", "--git-path", "hooks"], str(repo), protected=True)
    if isinstance(proc, _guard.GitRefused):
        raise RepoStateError(f"the hooks folder cannot be found: {proc.stderr.strip()}")
    out = proc.stdout.strip()
    if proc.returncode != 0 or not out:
        return None
    path = Path(out)
    return path if path.is_dir() else None


@contextmanager
def guard_scratch(
    gate: str,
    rabbit: GuardRabbit,
    context: GateContext,
    *,
    copy_git_hooks: bool = False,
    watch_workspace: bool = True,
) -> Iterator[GuardSession]:
    """The contained scratch session. See the module docstring for the order."""
    guard_root = context.guard_root
    if guard_root is None:
        raise ValueError("no guard workspace in the gate context")
    guard_root = Path(guard_root)
    repo = guard_repo(guard_root)
    if repo is not None:
        containment.verify(repo)
    scratch = WorktreeManager.allocate_path(guard_root)
    session = GuardSession(
        gate=gate, rabbit=rabbit, guard_root=guard_root, scratch=scratch, repo=repo,
        entry_id=None, real_root=Path(os.path.realpath(guard_root)),
    )
    before: dict | None = None
    workspace_before: dict[str, WorkspaceEntry] | None = None
    watch_root: Path = repo if repo is not None else guard_root
    common_dir: Path | None = None
    registered = False
    try:
        if watch_workspace:
            if repo is not None:
                common_dir = git_common_dir(repo)
                if common_dir is None:
                    session.state_problem = (
                        "the git directory of the guard repository could not be found")
                    session.copy_problem = session.state_problem
                    yield session
                    return
            workspace_before = workspace_snapshot(watch_root, common_dir)
        if repo is not None:
            if live.read_live(repo).state == "empty":
                live.snapshot_baseline(repo)
            try:
                before = repo_state(repo)
            except RepoStateError as exc:
                # Nothing is copied or run: the body sees copy_problem and answers DID_NOT_RUN.
                session.state_problem = f"the guard repository state could not be read: {exc}"
                session.copy_problem = session.state_problem
                yield session
                return
            session.entry_id = f"guard-{gate}-{rabbit.rabbit_id[:48]}-{uuid.uuid4().hex[:8]}"
            live.register(repo, session.entry_id, scratch)
            registered = True
        problem = inspect_source_tree(guard_root, GUARD_COPY_IGNORE)
        hooks_source: Path | None = None
        if problem is None and copy_git_hooks and repo is not None:
            try:
                hooks_source = _hooks_folder(repo)
            except RepoStateError as exc:
                problem = str(exc)
            if hooks_source is not None:
                problem = inspect_source_tree(hooks_source, ())
        if problem is None:
            try:
                copy_tree_no_follow(guard_root, scratch, GUARD_COPY_IGNORE)
                if hooks_source is not None:
                    copy_tree_no_follow(hooks_source, scratch / GIT_HOOKS_COPY, ())
                session.hooks_source = hooks_source
            except CopyRefused as exc:
                problem = str(exc)
        session.copy_problem = problem
        yield session
    finally:
        if workspace_before is not None:
            try:
                session.workspace_changed = changed_workspace_paths(
                    workspace_before, workspace_snapshot(watch_root, common_dir))
            except Exception as exc:  # noqa: BLE001
                session.workspace_changed = [f"workspace state could not be read: {exc}"]
        try:
            if repo is not None and before is not None:
                session.changed = changed_refs(before, repo_state(repo))
        except Exception as exc:  # noqa: BLE001
            session.changed = [f"repository state could not be read: {exc}"]
        try:
            _scratch_removed(scratch)
        except Exception as exc:  # noqa: BLE001
            session.removal_error = f"{type(exc).__name__}: {exc}"
        if session.removal_error is None and scratch.exists():
            session.removal_error = f"path still exists: {scratch}"
        if session._env_dir is not None:
            shutil.rmtree(session._env_dir, ignore_errors=True)
        if repo is not None:
            if session.removal_error is None and registered:
                try:
                    live.unregister(repo, session.entry_id)
                except live.LiveListError as exc:
                    session.removal_error = f"live entry could not be removed: {exc}"
            if session.removal_error is None and live.read_live(repo).state == "empty":
                live.clear_baseline(repo)