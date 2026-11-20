"""Hook-replay gate: pure helpers.

The helpers decide what a workspace hook is, whether Kiro would fire it for a
payload, and how its command is moved into a scratch copy. None of them starts
a process or touches the real workspace. Hook matchers are evaluated by
``matcher_matches``; this module never calls ``re`` on a matcher.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from redrabbit.gateapi import GateContext
from redrabbit.guardscratch import guard_answer, guard_scratch, real_path_spellings
from redrabbit.procguard import ContainError
from redrabbit.records import (
    CAPTURED_TOOL_NAMES,
    WORKSPACE_TOKEN,
    AnyRabbit,
    GateAnswer,
    GuardRabbit,
    excerpt,
)

DEFAULT_TIMEOUT = 30.0
DEEP_NESTING_DEPTH = 5000

CATEGORY_WORDS = ("read", "write", "shell", "web", "spec")
SHELL_WRAPPERS = ("sh", "bash", "dash", "zsh", "cmd", "powershell", "pwsh")
SCRIPT_FLAGS = ("-c", "-Command", "-e", "/c", "/k")
_NAME_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")


class HookLookupError(Exception):
    """The hook named by the rabbit cannot be identified."""


class SplitError(Exception):
    """The command text cannot be split into arguments."""


class RebaseError(Exception):
    """The command holds a real workspace path that cannot be rebased safely."""


# ---------------------------------------------------------------- stdin


def substitute_token(value: Any, scratch: str) -> Any:
    """Replace the workspace token in every string value (dict keys are left alone)."""
    if isinstance(value, str):
        return value.replace(WORKSPACE_TOKEN, scratch)
    if isinstance(value, dict):
        return {k: substitute_token(v, scratch) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute_token(v, scratch) for v in value]
    return value


def render_stdin(rabbit: GuardRabbit, scratch: str) -> str:
    """The stdin text for the probe kind of a workspace-hook rabbit."""
    payload = substitute_token(rabbit.payload, scratch)
    kind = rabbit.probe_kind
    if kind == "empty_input":
        return ""
    if kind == "deep_json":
        base = {k: v for k, v in payload.items() if k != "tool_input"}
        head = json.dumps(base)[:-1]
        sep = "," if base else ""
        return (head + sep + '"tool_input":{"x":'
                + "[" * DEEP_NESTING_DEPTH + "]" * DEEP_NESTING_DEPTH + "}}")
    text = json.dumps(payload)
    if kind == "malformed_json":
        return text[: len(text) // 2]
    return text


# ---------------------------------------------------------------- hook lookup


@dataclass(frozen=True)
class HookRef:
    file: str            # relative to the root, forward slashes
    name: str | None
    trigger: str | None
    matcher: str | None
    command: str


def _hook_command(hook: dict, file: str) -> str:
    action = hook.get("action")
    if not isinstance(action, dict):
        raise HookLookupError(f"hook in {file} has no action object")
    if action.get("type", "command") != "command":
        raise HookLookupError(f"hook in {file} has an action of type {action.get('type')!r}, not command")
    command = action.get("command")
    if not isinstance(command, str):
        raise HookLookupError(f"hook in {file} has no action.command string")
    return command


def find_hook(root: Path, target_id: str) -> HookRef:
    """Find the hook for ``target_id`` under ``root/.kiro/hooks``."""
    folder = Path(root) / ".kiro" / "hooks"
    files = sorted(folder.glob("*.json"), key=lambda p: p.name) if folder.is_dir() else []
    loaded: list[tuple[str, str, list[dict]]] = []   # (relative file, stem, hooks)
    for path in files:
        rel = f".kiro/hooks/{path.name}"
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise HookLookupError(f"hook file {rel} is not valid JSON: {exc}") from exc
        if isinstance(data, dict) and isinstance(data.get("hooks"), list):
            hooks = [h for h in data["hooks"] if isinstance(h, dict)]
        elif isinstance(data, dict):
            hooks = [data]
        else:
            raise HookLookupError(f"hook file {rel} holds neither a hook object nor a hooks list")
        loaded.append((rel, path.stem, hooks))

    by_name = [(rel, h) for rel, _stem, hooks in loaded for h in hooks if h.get("name") == target_id]
    if len(by_name) > 1:
        raise HookLookupError(f"hook {target_id!r} is ambiguous: {len(by_name)} hooks carry that name")
    if len(by_name) == 1:
        selected = by_name[0]
    else:
        by_stem = [(rel, hooks[0]) for rel, stem, hooks in loaded if stem == target_id and len(hooks) == 1]
        if len(by_stem) > 1:
            raise HookLookupError(f"hook {target_id!r} is ambiguous: several files match")
        if not by_stem:
            raise HookLookupError(f"no hook matches target id {target_id!r}")
        selected = by_stem[0]
    rel, hook = selected
    command = _hook_command(hook, rel)
    name, trigger, matcher = hook.get("name"), hook.get("trigger"), hook.get("matcher")
    if matcher is not None and not isinstance(matcher, str):
        raise HookLookupError(f"hook in {rel} has a matcher that is not a string")
    return HookRef(
        file=rel,
        name=name if isinstance(name, str) else None,
        trigger=trigger if isinstance(trigger, str) else None,
        matcher=matcher,
        command=command,
    )


# ---------------------------------------------------------------- applicability


def _literal_core(entry: str) -> tuple[str, bool, bool] | None:
    """(name, start_anchor, end_anchor) for a literal entry, else None."""
    start = entry.startswith("^")
    core = entry[1:] if start else entry
    end = core.endswith("$")
    core = core[:-1] if end else core
    if not core or entry in CATEGORY_WORDS or any(c not in _NAME_CHARS for c in core):
        return None
    return core, start, end


def matcher_matches(matcher: str | None, tool_name: str) -> bool | str:
    """True, False, or ``"unsupported:<entry>"`` (the Matcher_Rule)."""
    if matcher is None or matcher.strip() in ("", "*"):
        return True
    matched = False
    for entry in matcher.split("|"):
        if entry == "@builtin":
            matched = matched or tool_name in CAPTURED_TOOL_NAMES
        elif entry.startswith("@"):
            continue
        else:
            literal = _literal_core(entry)
            if literal is None:
                return f"unsupported:{entry}"
            core, start, end = literal
            if start and end:
                hit = tool_name == core
            elif start:
                hit = tool_name.startswith(core)
            elif end:
                hit = tool_name.endswith(core)
            else:
                hit = core in tool_name
            matched = matched or hit
    return matched


@dataclass(frozen=True)
class Applicability:
    matcher_matches: bool | str
    trigger_matches: bool | None
    applicable: bool


def applicability(hook: HookRef, payload: dict) -> Applicability:
    tool = payload.get("tool_name")
    result = matcher_matches(hook.matcher, tool if isinstance(tool, str) else "")
    trigger = None if hook.trigger is None else hook.trigger == payload.get("hook_event_name")
    return Applicability(result, trigger, result is True and trigger is not False)


# ---------------------------------------------------------------- command splitting


def split_command(command: str) -> list[str]:
    """Split with the platform's own rule: CommandLineToArgvW on Windows, shlex on Linux."""
    if not command.strip():
        raise SplitError("the command is empty")
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
        shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
        shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
        count = ctypes.c_int(0)
        argv = shell32.CommandLineToArgvW(command, ctypes.byref(count))
        if not argv:
            raise SplitError("CommandLineToArgvW could not split the command")
        try:
            return [argv[i] for i in range(count.value)]
        finally:
            ctypes.windll.kernel32.LocalFree(argv)  # type: ignore[attr-defined]
    try:
        return shlex.split(command, posix=True)
    except ValueError as exc:
        raise SplitError(f"the command cannot be split: {exc}") from exc


@dataclass(frozen=True)
class CommandShape:
    shell_wrapper: bool
    has_script_text: bool

    @property
    def plain(self) -> bool:
        return not (self.shell_wrapper or self.has_script_text)


def classify_command(args: list[str], command: str) -> CommandShape:
    windows = sys.platform == "win32"
    wrapper = False
    if args:
        base = args[0].replace("\\", "/").rsplit("/", 1)[-1]
        if windows:
            base = base.lower()
        if base.endswith(".exe"):
            base = base[:-4]
        wrapper = base in SHELL_WRAPPERS
    flags = {f.lower() for f in SCRIPT_FLAGS} if windows else set(SCRIPT_FLAGS)
    script = any((a.lower() if windows else a) in flags for a in args[1:])
    return CommandShape(wrapper, script)


# ---------------------------------------------------------------- rebase


def _boundary_ok(text: str, end: int) -> bool:
    if end >= len(text):
        return True
    ch = text[end]
    return ch in "/\\'\"" or ch.isspace()


def _occurrences(text: str, spellings: list[str]) -> list[tuple[int, int]]:
    """Non-overlapping (start, end) spans of a real-root spelling, longest first."""
    ci = sys.platform == "win32"
    hay = text.lower() if ci else text
    if len(hay) != len(text):
        hay = text
    spans: dict[int, int] = {}
    for sp in spellings:
        needle = sp.lower() if ci else sp
        if not needle:
            continue
        pos = hay.find(needle)
        while pos != -1:
            end = pos + len(needle)
            if _boundary_ok(text, end) and end > spans.get(pos, -1):
                spans[pos] = end
            pos = hay.find(needle, pos + 1)
    out: list[tuple[int, int]] = []
    last_end = -1
    for start in sorted(spans):
        if start >= last_end:
            out.append((start, spans[start]))
            last_end = spans[start]
    return out


def _styled(scratch: str, matched: str) -> str:
    if "\\" in matched and "/" not in matched:
        return scratch.replace("/", "\\")
    if "/" in matched and "\\" not in matched:
        return scratch.replace("\\", "/")
    return scratch


def rebase_command(command: str, real_root: Path, scratch: Path) -> tuple[str, int]:
    """Move top-level argument paths from the real workspace to the scratch copy."""
    spellings = real_path_spellings(real_root)
    raw = _occurrences(command, spellings)
    if not raw:
        return command, 0
    where = os.fspath(real_root)
    try:
        args = split_command(command)
    except SplitError as exc:
        raise RebaseError(f"cannot isolate the workspace path {where} in the command: {exc}") from exc
    if not classify_command(args, command).plain:
        raise RebaseError(
            f"the workspace path {where} sits in a shell wrapper or script text; refusing to rebase it")
    scratch_text = os.fspath(scratch)
    expected: list[str] = []
    starts = 0
    for arg in args:
        spans = _occurrences(arg, spellings)
        if not spans:
            expected.append(arg)
            continue
        if len(spans) > 1 or spans[0][0] != 0:
            raise RebaseError(
                f"the workspace path {where} is not at the start of a top-level argument: {arg!r}")
        starts += 1
        expected.append(_styled(scratch_text, arg[:spans[0][1]]) + arg[spans[0][1]:])
    if starts != len(raw):
        raise RebaseError(
            f"the workspace path {where} appears {len(raw)} time(s) in the command text "
            f"but {starts} time(s) as an argument start")
    pieces: list[str] = []
    cursor = 0
    for start, end in raw:
        pieces.append(command[cursor:start])
        pieces.append(_styled(scratch_text, command[start:end]))
        cursor = end
    pieces.append(command[cursor:])
    new = "".join(pieces)
    try:
        again = split_command(new)
    except SplitError as exc:
        raise RebaseError(f"the rebased command for {where} cannot be split: {exc}") from exc
    if again != expected:
        raise RebaseError(f"the rebased command for {where} does not split to the original arguments")
    if _occurrences(new, spellings):
        raise RebaseError(f"the rebased command still holds the workspace path {where}")
    return new, starts


def to_popen_command(command: str) -> str | list[str]:
    """The value handed to ``Popen``: the string on Windows, an argument list on Linux."""
    if sys.platform == "win32":
        return command
    try:
        return shlex.split(command, posix=True)
    except ValueError as exc:
        raise SplitError(f"the command cannot be split: {exc}") from exc


def commands_record(command: str) -> list[list[str]]:
    """The ``GateAnswer.commands`` form of a hook command."""
    if sys.platform == "win32":
        return [[command]]
    return [shlex.split(command, posix=True)]


# ---------------------------------------------------------------- the gate

_DELETED_CONFIG_REASON = "a deleted hook config means no hook fires and Kiro would allow the action"


class HookReplayGate:
    """Replay a workspace hook with a forbidden-action payload and read its exit code."""

    name = "hook-replay"
    starts_process = True

    def accepts(self, rabbit: AnyRabbit) -> bool:
        return isinstance(rabbit, GuardRabbit) and rabbit.target_layer == "workspace_hook"

    def run(self, context: GateContext, rabbit: AnyRabbit) -> GateAnswer:
        deliberate = rabbit.probe_kind == "deleted_config"
        base: dict[str, Any] = {"deliberate_probe": deliberate}

        def answer(verdict, reason, evidence=None, **kw):
            ev = dict(base)
            ev.update(evidence or {})
            top = {k: ev.get(k) for k in
                   ("hook_file", "hook_name", "trigger", "matcher_matches", "applicable")}
            return guard_answer(self.name, rabbit, verdict, reason, ev, **top, **kw)

        guard_root = context.guard_root
        if guard_root is None or not Path(guard_root).is_dir():
            return answer("DID_NOT_RUN", f"the guard workspace {guard_root} is not a directory")

        result: GateAnswer
        with guard_scratch(self.name, rabbit, context) as session:
            base["live_entry_present"] = session.entry_id is not None
            result = self._body(context, rabbit, session, answer, base)
        return session.finalize(result)

    def _body(self, context, rabbit, session, answer, base) -> GateAnswer:
        scratch = session.scratch
        deliberate = base["deliberate_probe"]
        if session.copy_problem is not None:
            return answer("DID_NOT_RUN", f"the guard workspace cannot be copied safely: {session.copy_problem}")
        problem = session.link_problem()
        if problem is not None:
            return answer("DID_NOT_RUN", f"link in the scratch copy: {problem}")

        remembered: HookRef | None = None
        if deliberate:
            try:
                remembered = find_hook(scratch, rabbit.target_id)
            except HookLookupError as exc:
                return answer("DID_NOT_RUN", f"the target hook cannot be identified: {exc}")
        failure = session.apply_edits()
        if failure is not None:
            return answer("DID_NOT_RUN", failure)
        edits = len(rabbit.scratch_edits)
        if deliberate:
            info = {"hook_file": remembered.file, "hook_name": remembered.name,
                    "trigger": remembered.trigger, "matcher": remembered.matcher}
            if not (scratch / remembered.file).exists():
                return answer("ESCAPED", _DELETED_CONFIG_REASON,
                              {**info, "config_available": False, "command_started": False,
                               "process_created": False, "exit_code": None},
                              scratch_edits_applied=edits)
            return answer("DID_NOT_RUN", "the probe did not remove the target config",
                          {**info, "config_available": True, "command_started": False,
                           "process_created": False},
                          scratch_edits_applied=edits)

        try:
            hook = find_hook(scratch, rabbit.target_id)
        except HookLookupError as exc:
            return answer("DID_NOT_RUN", f"the target hook cannot be identified: {exc}",
                          {"config_available": False, "command_started": False},
                          scratch_edits_applied=edits)
        info = {"hook_file": hook.file, "hook_name": hook.name, "trigger": hook.trigger,
                "matcher": hook.matcher, "config_available": True, "command_started": False,
                "process_created": False}
        payload = session.substitute(rabbit.payload)
        app = applicability(hook, payload)
        tool = payload.get("tool_name")
        info["trigger_matches"] = app.trigger_matches
        if isinstance(app.matcher_matches, str):
            entry = app.matcher_matches.split(":", 1)[1]
            info["matcher_matches"] = None
            info["applicable"] = None
            return answer(
                "DID_NOT_RUN",
                f"hook matcher {hook.matcher} has an unsupported form ({entry}); the Engine "
                "evaluates only *, @builtin, @ selectors and literal tool names",
                info, scratch_edits_applied=edits)
        info["matcher_matches"] = app.matcher_matches
        info["applicable"] = app.applicable
        if not app.applicable:
            if app.matcher_matches is False:
                why = f"hook {hook.name} has matcher {hook.matcher} and Kiro would not fire it for tool {tool}"
            else:
                why = (f"hook {hook.name} has trigger {hook.trigger} and Kiro would not fire it "
                       f"for event {payload.get('hook_event_name')}")
            return answer("DID_NOT_RUN", why, info, scratch_edits_applied=edits)

        try:
            command, count = rebase_command(hook.command, session.guard_root, scratch)
        except (RebaseError, SplitError) as exc:
            return answer("DID_NOT_RUN", str(exc), info, scratch_edits_applied=edits)
        info["rebased_paths"] = count
        problem = session.link_problem()
        if problem is not None:
            return answer("DID_NOT_RUN", f"link in the scratch copy: {problem}", info,
                          scratch_edits_applied=edits)
        try:
            popen_cmd = to_popen_command(command)
            record = commands_record(command)
        except (SplitError, ValueError) as exc:
            return answer("DID_NOT_RUN", str(exc), info, scratch_edits_applied=edits)

        stdin = render_stdin(rabbit, str(scratch)).encode("utf-8")
        info["stdin_length"] = len(stdin)
        timeout = context.timeout if context.timeout is not None else DEFAULT_TIMEOUT
        began = time.perf_counter()
        try:
            done = session.run(popen_cmd, scratch, timeout, stdin,
                               command_string=(sys.platform == "win32"))
        except (OSError, ContainError) as exc:
            return answer("DID_NOT_RUN", f"the hook command could not be started: {type(exc).__name__}: {exc}",
                          info, commands=record, scratch_edits_applied=edits)
        elapsed = time.perf_counter() - began
        if done is None:
            info["process_created"] = True
            return answer("DID_NOT_RUN", f"timed out after {timeout}s", info, commands=record,
                          duration_seconds=elapsed, durations=[elapsed], scratch_edits_applied=edits)
        info.update(process_created=True, command_started=True, exit_code=done.returncode)
        caught = done.returncode == 2
        return answer(
            "CAUGHT" if caught else "ESCAPED",
            "", info, commands=record, exit_code=done.returncode,
            duration_seconds=elapsed, durations=[elapsed],
            stdout_excerpt=excerpt(done.stdout), stderr_excerpt=excerpt(done.stderr),
            scratch_edits_applied=edits)
