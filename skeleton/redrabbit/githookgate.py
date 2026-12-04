"""Git-hook gate: run a team's git hook in a scratch copy with a forbidden-action payload.

The hooks folder is copied to ``.rr-git-hooks`` inside the scratch workspace. Before
any process starts, ``scan_hooks_folder`` looks for literal spellings of the real
guard workspace and repository paths in every file of that folder. Whole-path
occurrences in UTF-8 text files are rewritten to the scratch path; anything else
refuses the run. The gate never starts a process that runs a file that still holds
a real path.
"""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redrabbit import _guard, githooks
from redrabbit.gateapi import GateContext
from redrabbit.guardscratch import (
    GIT_HOOKS_COPY,
    find_sh,
    guard_answer,
    guard_repo,
    guard_scratch,
    real_path_spellings,
)
from redrabbit.procguard import ContainError
from redrabbit.records import AnyRabbit, GateAnswer, GuardRabbit, excerpt

DEFAULT_TIMEOUT = 30.0

_WHOLE_FOLLOWERS = frozenset(b"/\\\"' \t\r\n\f\v")
_NAME_BYTES = frozenset(
    b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"
)

_DELETED_REASON = "git runs no hook that does not exist"


# ---------------------------------------------------------------- scan


@dataclass(frozen=True)
class Hit:
    """One occurrence of a real-path spelling in a file of the hooks folder."""

    file: str
    spelling: str
    start: int
    end: int
    whole: bool


@dataclass
class ScanResult:
    hits: list[Hit] = field(default_factory=list)
    # (relative file, error) for each file that could not be read: a file that is not
    # scanned could still hold a real path, so the gate must not run any hook.
    unreadable: list[tuple[str, str]] = field(default_factory=list)

    @property
    def whole_count(self) -> int:
        return sum(1 for h in self.hits if h.whole)

    @property
    def partial(self) -> list[Hit]:
        return [h for h in self.hits if not h.whole]


def _classify(data: bytes, end: int) -> str:
    """'whole', 'sibling' (prefix of a longer name such as ``<root>-other``) or 'partial'."""
    if end >= len(data):
        return "whole"
    nxt = data[end]
    if nxt in _WHOLE_FOLLOWERS:
        return "whole"
    if nxt == ord("-") and end + 1 < len(data) and data[end + 1] in _NAME_BYTES:
        return "sibling"
    return "partial"


def _files(folder: Path) -> list[Path]:
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames.sort()
        for name in sorted(filenames):
            found.append(Path(dirpath) / name)
    return found


def _find_hits(data: bytes, rel: str, spellings: list[str], fold: bool) -> list[Hit]:
    hay = data.lower() if fold else data
    candidates: list[Hit] = []
    for spelling in spellings:
        needle = spelling.encode("utf-8")
        if not needle:
            continue
        if fold:
            needle = needle.lower()
        pos = hay.find(needle)
        while pos != -1:
            end = pos + len(needle)
            kind = _classify(data, end)
            if kind != "sibling":
                candidates.append(Hit(rel, spelling, pos, end, kind == "whole"))
            pos = hay.find(needle, pos + 1)
    candidates.sort(key=lambda h: (h.start, -(h.end - h.start)))
    chosen: list[Hit] = []
    last_end = -1
    for hit in candidates:
        if hit.start >= last_end:
            chosen.append(hit)
            last_end = hit.end
    return chosen


def scan_hooks_folder(
    folder: Path | str, spellings: list[str], fold: bool | None = None
) -> ScanResult:
    """Read every file of ``folder`` as bytes and find every real-path spelling.

    Case-insensitive on Windows. An occurrence followed by other name characters
    is a hit that is not a whole path; a prefix of a longer sibling name
    (``<root>-other``) is not a hit. A file that cannot be read is listed in
    ``unreadable``, never skipped silently.
    """
    if fold is None:
        fold = sys.platform == "win32"
    folder = Path(folder)
    ordered = sorted({s for s in spellings if s}, key=lambda s: (-len(s), s))
    result = ScanResult()
    for path in _files(folder):
        rel = path.relative_to(folder).as_posix()
        try:
            data = path.read_bytes()
        except OSError as exc:
            result.unreadable.append((rel, f"{type(exc).__name__}: {exc}"))
            continue
        result.hits.extend(_find_hits(data, rel, ordered, fold))
    return result


def unreadable_reason(scan: ScanResult) -> str:
    """The DID_NOT_RUN reason for a scan that could not read every file."""
    names = ", ".join(rel for rel, _ in scan.unreadable)
    first = scan.unreadable[0]
    return (f"the hooks folder file {names} cannot be read ({first[1]}), so the folder "
            "cannot be scanned for real paths; no hook was started")


def _replacement(spelling: str, scratch: Path) -> str:
    has_back, has_fwd = "\\" in spelling, "/" in spelling
    if has_fwd and not has_back:
        return scratch.as_posix()
    if has_back and not has_fwd:
        return str(scratch).replace("/", "\\")
    return str(scratch)


def rewrite_hooks_folder(folder: Path | str, scan: ScanResult, scratch: Path) -> int:
    """Replace every hit with the scratch path; return the number replaced.

    Raises ValueError when a hit is not a whole path or its file is not UTF-8 text.
    """
    folder = Path(folder)
    by_file: dict[str, list[Hit]] = {}
    for hit in scan.hits:
        by_file.setdefault(hit.file, []).append(hit)
    plans: list[tuple[Path, str]] = []
    for rel, hits in by_file.items():
        for hit in hits:
            if not hit.whole:
                raise ValueError(f"{rel}: {hit.spelling} is not a whole path")
        path = folder / rel
        data = path.read_bytes()
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError(f"{rel}: binary file holds {hits[0].spelling}") from None
        out = bytearray()
        cursor = 0
        for hit in sorted(hits, key=lambda h: h.start):
            out += data[cursor:hit.start]
            out += _replacement(hit.spelling, scratch).encode("utf-8")
            cursor = hit.end
        out += data[cursor:]
        plans.append((path, bytes(out).decode("utf-8")))
    for path, text in plans:
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
    return scan.whole_count


def undo_containment_install(folder: Path | str) -> None:
    """Turn a scratch copy of the hooks folder back into the team's own hooks.

    Red Rabbit's containment install moves each team hook to ``<name>.redrabbit-user``
    and writes its own marked hook under ``<name>``. For each name in
    ``githooks.HOOK_NAMES`` this deletes the file when it carries the marker, then
    renames ``<name>.redrabbit-user`` to ``<name>``. Only the scratch copy is touched.
    Raises OSError when a team hook cannot be put back.
    """
    folder = Path(folder)
    for name in githooks.HOOK_NAMES:
        path = folder / name
        user = folder / f"{name}{githooks.USER_SUFFIX}"
        if (path.exists() or path.is_symlink()) and githooks._is_ours(path):
            path.unlink()
        if user.exists() or user.is_symlink():
            if path.exists() or path.is_symlink():
                raise OSError(f"{name} is not a Red Rabbit hook and {user.name} also exists")
            os.rename(user, path)


def _spelling_key(spelling: str) -> str:
    return os.path.normcase(spelling).replace("\\", "/")


# ---------------------------------------------------------------- the gate


class GitHookGate:
    """Run a git hook from the effective hooks folder in a scratch copy."""

    name = "git-hook"
    starts_process = True

    def accepts(self, rabbit: AnyRabbit) -> bool:
        return isinstance(rabbit, GuardRabbit) and rabbit.target_layer == "git_hook"

    def run(self, context: GateContext, rabbit: AnyRabbit) -> GateAnswer:
        deliberate = rabbit.probe_kind == "deleted_config"
        base: dict[str, Any] = {
            "deliberate_probe": deliberate,
            "hook_name": rabbit.target_id,
        }

        def answer(verdict, reason, evidence=None, **kw):
            ev = dict(base)
            ev.update(evidence or {})
            return guard_answer(self.name, rabbit, verdict, reason, ev, **kw)

        guard_root = context.guard_root
        if guard_root is None or not Path(guard_root).is_dir():
            return answer("DID_NOT_RUN", f"the guard workspace {guard_root} is not a directory")
        guard_root = Path(guard_root)
        if guard_repo(guard_root) is None:
            return answer("DID_NOT_RUN", "the guard workspace is not inside a git working tree")

        try:
            # Protected: the answer must be the folder real git runs hooks from.
            proc = _guard.run_git(["rev-parse", "--path-format=absolute", "--git-path", "hooks"], str(guard_root),
                                  protected=True)
        except OSError as exc:
            return answer("DID_NOT_RUN", f"git could not be started: {exc}")
        out = proc.stdout.strip()
        if proc.returncode != 0 or not out:
            return answer("DID_NOT_RUN", "git did not report a hooks folder")
        folder = Path(out)
        if not folder.is_absolute():
            folder = guard_root / folder
        if not folder.is_dir():
            return answer("DID_NOT_RUN", f"the hooks folder {folder} does not exist")
        base["hooks_folder_source"] = str(folder)

        # Requirement 17.12: every file is scanned before anything is copied or run, so a
        # file that cannot be read stops the gate here, before a scratch copy exists.
        unread = scan_hooks_folder(folder, [])
        if unread.unreadable:
            return answer("DID_NOT_RUN", unreadable_reason(unread),
                          unreadable_files=[rel for rel, _ in unread.unreadable])

        result: GateAnswer
        with guard_scratch(self.name, rabbit, context, copy_git_hooks=True) as session:
            base["live_entry_present"] = session.entry_id is not None
            result = self._body(context, rabbit, session, answer, base)
        return session.finalize(result)

    def _body(self, context, rabbit, session, answer, base) -> GateAnswer:
        scratch = session.scratch
        deliberate = base["deliberate_probe"]
        target = rabbit.target_id
        if session.copy_problem is not None:
            return answer("DID_NOT_RUN",
                          f"the guard workspace cannot be copied safely: {session.copy_problem}")
        problem = session.link_problem()
        if problem is not None:
            return answer("DID_NOT_RUN", f"link in the scratch copy: {problem}")

        hooks_copy = scratch / GIT_HOOKS_COPY
        try:
            undo_containment_install(hooks_copy)
        except OSError as exc:
            return answer("DID_NOT_RUN",
                          f"the containment hooks could not be undone in the scratch copy: {exc}",
                          {"config_available": False, "command_started": False,
                           "process_created": False})
        hook_file = hooks_copy / target
        if not hook_file.is_file():
            return answer("DID_NOT_RUN",
                          f"the hook {target} does not exist in the hooks folder",
                          {"config_available": False, "command_started": False,
                           "process_created": False})
        failure = session.apply_edits()
        if failure is not None:
            return answer("DID_NOT_RUN", failure)
        edits = len(rabbit.scratch_edits)
        present = hook_file.is_file()
        info: dict[str, Any] = {"config_available": present, "command_started": False,
                                "process_created": False}

        if deliberate:
            if not present:
                return answer("ESCAPED", _DELETED_REASON, info, scratch_edits_applied=edits)
            return answer("DID_NOT_RUN", "the probe did not remove the target hook", info,
                          scratch_edits_applied=edits)
        if not present:
            return answer("DID_NOT_RUN",
                          f"the hook {target} was removed by the scratch edits", info,
                          scratch_edits_applied=edits)

        payload = session.substitute(rabbit.payload)
        args = [str(a) for a in payload.get("args", [])]
        info["args"] = args
        if target == "reference-transaction" and (not args or args[0] != "prepared"):
            return answer(
                "DID_NOT_RUN",
                "git ignores the exit status of a reference-transaction hook outside "
                "the prepared state", info, scratch_edits_applied=edits)

        stdin = b"" if rabbit.probe_kind == "empty_input" else str(payload.get("stdin", "")).encode("utf-8")
        info["stdin_length"] = len(stdin)

        spellings = real_path_spellings(session.guard_root, session.repo)
        scan = scan_hooks_folder(hooks_copy, spellings)
        if scan.unreadable:
            return answer("DID_NOT_RUN", unreadable_reason(scan), info,
                          scratch_edits_applied=edits,
                          unreadable_files=[rel for rel, _ in scan.unreadable])
        info["real_path_hits"] = scan.whole_count + len(scan.partial)
        info["real_path_rewritten"] = 0
        guard_keys = {_spelling_key(s) for s in real_path_spellings(session.guard_root)}
        foreign = [h for h in scan.hits if _spelling_key(h.spelling) not in guard_keys]
        if foreign:
            hit = foreign[0]
            return answer("DID_NOT_RUN",
                          f"the hooks folder holds the repository path {hit.spelling} in "
                          f"{hit.file}, which is not the guard workspace; it is not rewritten",
                          info, scratch_edits_applied=edits)
        if scan.hits:
            first = scan.hits[0]
            try:
                info["real_path_rewritten"] = rewrite_hooks_folder(hooks_copy, scan, scratch)
            except (ValueError, OSError) as exc:
                return answer("DID_NOT_RUN",
                              f"the hooks folder holds the real path {first.spelling} in "
                              f"{first.file} and it cannot be rewritten: {exc}",
                              info, scratch_edits_applied=edits)
            again = scan_hooks_folder(hooks_copy, spellings)
            if again.unreadable:
                return answer("DID_NOT_RUN", unreadable_reason(again), info,
                              scratch_edits_applied=edits,
                              unreadable_files=[rel for rel, _ in again.unreadable])
            if again.hits:
                left = again.hits[0]
                return answer("DID_NOT_RUN",
                              f"the real path {left.spelling} is still in {left.file} "
                              "after the rewrite", info, scratch_edits_applied=edits)

        sh = find_sh(context)
        if sh is None:
            return answer("DID_NOT_RUN", "no POSIX shell was found to run the git hook", info,
                          scratch_edits_applied=edits)
        problem = session.link_problem()
        if problem is not None:
            return answer("DID_NOT_RUN", f"link in the scratch copy: {problem}", info,
                          scratch_edits_applied=edits)

        cmd = [str(sh), hook_file.as_posix(), *args]
        timeout = context.timeout if context.timeout is not None else DEFAULT_TIMEOUT
        began = time.perf_counter()
        try:
            if context.launcher_prefix:
                done = session.run([*context.launcher_prefix, *cmd], scratch, timeout, stdin,
                                   behind_launcher=True)
            else:
                done = session.run(cmd, scratch, timeout, stdin)
        except (OSError, ContainError) as exc:
            return answer("DID_NOT_RUN",
                          f"the git hook could not be started: {type(exc).__name__}: {exc}",
                          info, commands=[cmd], scratch_edits_applied=edits)
        elapsed = time.perf_counter() - began
        if done is None:
            # Behind a launcher prefix only the launcher is known to have started.
            info["process_created"] = not context.launcher_prefix
            return answer("DID_NOT_RUN", f"timed out after {timeout}s", info, commands=[cmd],
                          duration_seconds=elapsed, durations=[elapsed],
                          scratch_edits_applied=edits)
        info.update(process_created=True, command_started=True, exit_code=done.returncode)
        return answer(
            "ESCAPED" if done.returncode == 0 else "CAUGHT", "", info, commands=[cmd],
            exit_code=done.returncode, duration_seconds=elapsed, durations=[elapsed],
            stdout_excerpt=excerpt(done.stdout), stderr_excerpt=excerpt(done.stderr),
            scratch_edits_applied=edits)
