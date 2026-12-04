"""Hook-replay gate: pure helpers.

The helpers decide what a workspace hook is, whether Kiro would fire it for a
payload, and how its command is moved into a scratch copy. None of them starts
a process or touches the real workspace. Hook matchers are evaluated by
``matcher_reading``; ``re`` is applied only to entries made of plain name characters,
``*``, ``?`` and the anchors ``^`` and ``$``.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from redrabbit.gateapi import GateContext
from redrabbit.guardscratch import guard_answer, guard_scratch, path_within, real_path_spellings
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


class HookLookupError(Exception):
    """The hook named by the rabbit cannot be identified."""


class SplitError(Exception):
    """The command text cannot be split into arguments."""


class RebaseError(Exception):
    """The command holds a real workspace path that cannot be rebased safely."""


class OutsideGuardError(RebaseError):
    """The command names a path inside the containing repository but outside the guard root."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(message)
        self.path = path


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
#
# Matcher rules. Source: https://kiro.dev/docs/hooks/types/ (Pre Tool Use, MCP tool hooks)
# and https://kiro.dev/docs/tools/ ("Common category mappings"). Where those pages leave an
# answer open, the reading is ``None`` (an open point) and the gate does not run the hook.

CATEGORY_MEMBERS: dict[str, tuple[str, ...] | None] = {
    "read": ("read_file", "list_directory", "file_search", "grep_search", "code", "introspect"),
    "write": ("fs_write", "fs_append", "str_replace", "delete_file", "code"),
    "shell": ("execute_bash", "execute_pwsh", "control_bash_process", "control_pwsh_process",
              "get_process_output", "list_processes"),
    "web": ("web_fetch", "remote_web_search"),
    "spec": None,  # the docs do not list what spec covers
}
UNCATEGORISED_BUILTINS = ("knowledge", "invoke_sub_agent")
BUILTIN_TOOLS = frozenset(
    {t for members in CATEGORY_MEMBERS.values() if members for t in members}
    | set(UNCATEGORISED_BUILTINS) | set(CAPTURED_TOOL_NAMES))
# Tool IDs whose MCP server and tool are known from a live kiro-cli 3.5.0 trial.
CONFIRMED_MCP_IDS: dict[str, tuple[str, str]] = {"mcp_rr_rr_ping": ("rr", "rr_ping")}

NOT_MCP_RULE = (
    "{selector}: V3 hook events name every MCP tool mcp_<server>_<tool>, "
    "and this ID does not start with mcp_"
)
CASE_POINT = "case sensitivity of hook matchers is not documented"
TRIM_POINT = "whether spaces around a matcher entry are trimmed is not documented"
COMMA_POINT = "whether a comma separates matcher entries is not documented"
EMPTY_POINT = "an empty matcher entry is not documented"
SPEC_POINT = "the tools in the spec category are not documented"

MAX_ENTRY = 64
MAX_TOOL = 256
_PLAIN_ENTRY = re.compile(r"\^?[A-Za-z0-9_\-*?]*\$?")
_SERVER_CHARS = re.compile(r"[A-Za-z0-9_]+")
_LOWER_BUILTINS = frozenset(t.lower() for t in BUILTIN_TOOLS)


@dataclass(frozen=True)
class EntryReading:
    """What one matcher entry says about a tool: True, False, or None (an open point)."""

    entry: str
    result: bool | None
    rule: str
    open_point: str | None = None


@dataclass(frozen=True)
class MatcherReading:
    """The reading of a whole matcher for one tool, for the Guard_Record."""

    matcher: str | None
    tool: str
    result: bool | None
    entry: str | None
    rule: str
    open_points: tuple[str, ...] = ()
    entries: tuple[EntryReading, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "matcher": self.matcher, "tool": self.tool, "result": self.result,
            "entry": self.entry, "rule": self.rule, "open_points": list(self.open_points),
            "entries": [{"entry": e.entry, "result": e.result, "rule": e.rule,
                         "open_point": e.open_point} for e in self.entries],
        }

    def summary(self) -> str:
        """One line for the Guard_Map."""
        if self.result is True:
            return f"fires: entry {self.entry!r} by {self.rule}"
        if self.result is False:
            return f"does not fire: {self.rule}"
        return "open: " + "; ".join(self.open_points)


def _yes(entry: str, rule: str) -> EntryReading:
    return EntryReading(entry, True, rule)


def _no(entry: str, rule: str) -> EntryReading:
    return EntryReading(entry, False, rule)


def _open(entry: str, point: str) -> EntryReading:
    return EntryReading(entry, None, "open point", point)


def _decide_case(entry: str, tool: str, read) -> EntryReading:
    """Run ``read(ci)`` case-sensitively. A "no" that turns into "yes" when case is ignored is open."""
    first = read(False)
    if first.result is not False:
        return first
    if read(True).result is False:
        return first
    return _open(entry, CASE_POINT)


def _category_reading(word: str, tool: str, ci: bool) -> EntryReading:
    members = CATEGORY_MEMBERS[word]
    t = tool.lower() if ci else tool
    if members is None:
        if t.startswith("mcp_") and word not in t:
            return _no(word, "category spec groups built-in tools; an MCP tool is not one")
        return _open(word, SPEC_POINT)
    if t in members:
        return _yes(word, f"category {word}: documented member")
    if word in t:
        return _open(word, (
            f"entry {word!r} is a category (documented members only) and a regular expression "
            f"(matches any tool ID containing the text); tool {tool} contains the text but is "
            "not a documented member"))
    return _no(word, f"category {word}: tool is not a documented member")


def _source_reading(entry: str, tool: str, ci: bool) -> EntryReading:
    body = entry[1:].lower() if ci else entry[1:]
    t = tool.lower() if ci else tool
    builtins = _LOWER_BUILTINS if ci else BUILTIN_TOOLS
    is_builtin = t in builtins
    is_mcp = t.startswith("mcp_")
    if body == "builtin":
        if is_builtin:
            return _yes(entry, "source selector @builtin: documented built-in tool")
        if is_mcp:
            return _no(entry, "source selector @builtin: an mcp_ tool ID is an MCP tool")
        return _open(entry, f"whether tool {tool} is a built-in tool is not documented")
    if body == "mcp":
        if is_mcp:
            return _yes(entry, "source selector @mcp: ID form mcp_<server>_<tool>")
        if is_builtin:
            return _no(entry, "source selector @mcp: documented built-in tool")
        return _no(entry, NOT_MCP_RULE.format(selector="source selector @mcp"))
    if body == "powers":
        if is_builtin:
            return _no(entry, "source selector @powers: documented built-in tool")
        return _open(entry, "how a Powers tool is named in a hook event is not documented")
    if not is_mcp:
        # Every MCP tool is named mcp_<server>_<tool> in a V3 hook event, so no other ID is one.
        if is_builtin:
            return _no(entry, "source selector: documented built-in tool is not an MCP server tool")
        return _no(entry, NOT_MCP_RULE.format(selector="source selector"))
    server, slash, name = body.partition("/")
    if not _SERVER_CHARS.fullmatch(server) or (slash and not _SERVER_CHARS.fullmatch(name)):
        return _open(entry, "how server and tool names are sanitized in tool IDs is not documented")
    known = CONFIRMED_MCP_IDS.get(t)
    if known is not None:
        hit = known[0] == server and (not slash or known[1] == name)
        rule = "source selector: server and tool confirmed by a live kiro-cli 3.5.0 trial"
        return _yes(entry, rule) if hit else _no(entry, rule)
    if is_builtin:
        return _no(entry, "source selector: documented built-in tool is not an MCP server tool")
    if slash:
        if t == f"mcp_{server}_{name}":
            return _yes(entry, "source selector @<server>/<tool>: ID form mcp_<server>_<tool>")
        if is_mcp:
            return _no(entry, "source selector @<server>/<tool>: the ID differs from mcp_<server>_<tool>")
    else:
        if t.startswith(f"mcp_{server}_"):
            return _open(entry, "an mcp_<server>_<tool> ID does not say where the server name ends")
        if is_mcp:
            return _no(entry, "source selector @<server>: the ID does not start with mcp_<server>_")
    return _open(entry, f"whether tool {tool} belongs to an MCP server is not documented")


def _plain_reading(entry: str, tool: str, ci: bool) -> EntryReading:
    flags = re.IGNORECASE if ci else 0
    wild = "*" in entry or "?" in entry
    values: list[bool] = []
    try:
        values.append(re.search(entry, tool, flags) is not None)
    except re.error:
        pass  # a pattern the IDE rejects as a regular expression: read as a wildcard only
    if wild:
        body = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in entry)
        values.append(re.fullmatch(body, tool, flags | re.DOTALL) is not None)
        values.append(re.search(body, tool, flags | re.DOTALL) is not None)
    if not values:
        return _open(entry, f"entry {entry!r} is not a valid pattern under the documented forms")
    if all(values):
        if wild:
            return _yes(entry, "wildcard pattern (* any number of characters, ? one character)")
        if entry.startswith("^") or entry.endswith("$"):
            return _yes(entry, "regular expression of plain characters, matched against the tool ID")
        return _yes(entry, "plain name: matches any tool ID containing the text")
    if not any(values):
        return _no(entry, "no documented reading of the entry matches the tool ID")
    return _open(entry, (
        f"wildcard entry {entry!r}: whether a pattern is anchored, and whether it is read as a "
        "wildcard or as a regular expression, is not documented"))


def _read_entry(entry: str, tool: str) -> EntryReading:
    if entry == "":
        return _open(entry, EMPTY_POINT)
    if len(entry) > MAX_ENTRY or len(tool) > MAX_TOOL:
        return _open(entry, "the entry or the tool ID is too long to evaluate")
    if entry != entry.strip():
        inner = _read_entry(entry.strip(), tool)
        if inner.result is False:
            return _no(entry, inner.rule)
        return _open(entry, TRIM_POINT)
    if "," in entry:
        parts = [_read_entry(p, tool) for p in entry.split(",")]
        if all(p.result is False for p in parts):
            return _no(entry, "no comma-separated part matches the tool ID")
        return _open(entry, COMMA_POINT)
    if entry.startswith("@"):
        return _decide_case(entry, tool, lambda ci: _source_reading(entry, tool, ci))
    if entry in CATEGORY_MEMBERS:
        return _decide_case(entry, tool, lambda ci: _category_reading(entry, tool, ci))
    if _PLAIN_ENTRY.fullmatch(entry) is None:
        return _open(entry, (
            f"regex entry {entry!r}: the regular-expression flavour of hook matchers is not documented"))
    return _decide_case(entry, tool, lambda ci: _plain_reading(entry, tool, ci))


def matcher_reading(matcher: str | None, tool_name: str) -> MatcherReading:
    """Evaluate every documented matcher form for one tool.

    Entries are separated by ``|`` (the same as a regular-expression alternation). One
    entry that matches settles the answer. Otherwise an open point in any entry leaves
    the answer open (``result`` None), and only entries that all say "no" give False.
    """
    tool = tool_name if isinstance(tool_name, str) else ""
    if matcher is None or matcher == "":
        return MatcherReading(matcher, tool, True, None, "a blank matcher matches every tool")
    if matcher == "*":
        return MatcherReading(matcher, tool, True, "*", "wildcard * matches every tool")
    entries = tuple(_read_entry(e, tool) for e in matcher.split("|"))
    for e in entries:
        if e.result is True:
            return MatcherReading(matcher, tool, True, e.entry, e.rule, (), entries)
    opens = [e for e in entries if e.result is None]
    if opens:
        points = tuple(dict.fromkeys(e.open_point or "" for e in opens))
        return MatcherReading(matcher, tool, None, opens[0].entry, "open point", points, entries)
    return MatcherReading(matcher, tool, False, None, "no entry matches the tool ID", (), entries)


def matcher_matches(matcher: str | None, tool_name: str) -> bool | str:
    """True, False, or ``"unsupported:<entry>"`` for the first entry with an open point."""
    reading = matcher_reading(matcher, tool_name)
    if reading.result is None:
        return f"unsupported:{reading.entry}"
    return reading.result


@dataclass(frozen=True)
class Applicability:
    matcher_matches: bool | str
    trigger_matches: bool
    applicable: bool
    reading: MatcherReading | None = None


def applicability(hook: HookRef, payload: dict) -> Applicability:
    tool = payload.get("tool_name")
    reading = matcher_reading(hook.matcher, tool if isinstance(tool, str) else "")
    result: bool | str = (
        f"unsupported:{reading.entry}" if reading.result is None else reading.result)
    # A hook with no trigger (missing or not a string) names no event, so Kiro never fires it.
    trigger = hook.trigger is not None and hook.trigger == payload.get("hook_event_name")
    return Applicability(result, trigger, result is True and trigger, reading)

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
    needs_shell: bool = False

    @property
    def plain(self) -> bool:
        return not (self.shell_wrapper or self.has_script_text or self.needs_shell)


_POSIX_OPERATOR_CHARS = frozenset("();<>|&")
_WINDOWS_OPERATOR_CHARS = frozenset("&|<>^")
_WINDOWS_VARIABLE = re.compile(r"%[A-Za-z_][A-Za-z0-9_()]*%")


def needs_shell(command: str) -> bool:
    """True when the command holds shell syntax that only a shell would act on.

    Kiro runs a hook command through a shell; the Engine starts it without one. An
    unquoted operator, redirect, variable or substitution would reach the program as
    a plain argument, so the exit code would come from a different program.
    """
    if sys.platform == "win32":
        if _WINDOWS_VARIABLE.search(command):  # cmd expands %NAME% inside quotes too
            return True
        quoted = False
        for ch in command:
            if ch == '"':
                quoted = not quoted
            elif not quoted and ch in _WINDOWS_OPERATOR_CHARS:
                return True
        return False
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return False  # unbalanced quotes: the split itself fails later with its own reason
    for token in tokens:
        if token and set(token) <= _POSIX_OPERATOR_CHARS:
            return True
        if "$" in token or "`" in token:
            return True
    return False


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
    # A shell wrapper (sh -c, cmd /c) is itself the shell, so its syntax is not a problem.
    return CommandShape(wrapper, script, (not wrapper) and needs_shell(command))


# ---------------------------------------------------------------- rebase


def _boundary_ok(text: str, end: int) -> bool:
    if end >= len(text):
        return True
    ch = text[end]
    return ch in "/\\'\"" or ch.isspace()


def _occurrences(text: str, spellings: list[str]) -> list[tuple[int, int]]:
    """Non-overlapping (start, end) spans of a real-root spelling, longest first.

    On Windows both sides are compared with every ``/`` turned into ``\\`` and in
    lower case, so a root written with mixed slashes is still found. That map is
    one character to one character, so the spans index ``text`` unchanged.
    """
    ci = sys.platform == "win32"
    hay = text.replace("/", "\\").lower() if ci else text
    if len(hay) != len(text):
        hay = text.replace("/", "\\")
    spans: dict[int, int] = {}
    for sp in spellings:
        needle = sp.replace("/", "\\").lower() if ci else sp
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


_SEPARATORS = ("/", "\\") if sys.platform == "win32" else ("/",)


def _check_no_real_path(command: str, real_root: Path, scratch: Path) -> None:
    """Raise ``RebaseError`` if any path argument resolves into the real workspace.

    Text matching cannot list every spelling (``..`` segments, a linked parent, a
    trailing ``\\.``, an 8.3 name). Each argument that holds a path separator is
    resolved, relative ones against the scratch copy, and compared with the real
    root. The value after a leading ``--name=`` is checked as well.
    """
    try:
        args = split_command(command)
    except SplitError as exc:
        raise RebaseError(f"the command cannot be split for the final path check: {exc}") from exc
    root_norm = os.path.normcase(os.path.realpath(os.fspath(real_root)))
    for arg in args:
        candidates = [arg]
        if arg.startswith("-") and "=" in arg:
            candidates.append(arg.split("=", 1)[1])
        for text in candidates:
            if not any(sep in text for sep in _SEPARATORS):
                continue
            full = text if os.path.isabs(text) else os.path.join(os.fspath(scratch), text)
            try:
                resolved = os.path.normcase(os.path.realpath(full))
            except (OSError, ValueError):
                continue
            if path_within(root_norm, resolved):
                raise RebaseError(
                    f"the command argument {arg!r} resolves into the real guard workspace "
                    f"{os.fspath(real_root)}; refusing to start it")


_PATH_TOKEN = re.compile(r"""[^\s"']*""")


def check_outside_guard(
    command: str, repo: Path | None, guard_root: Path, scratch: Path
) -> None:
    """Raise ``OutsideGuardError`` if the command names a path inside the containing
    repository ``repo`` that lies outside ``guard_root``.

    Two passes. Every spelling of the repository path found anywhere in the text
    (script text included) is read as a path up to the next space or quote. Every
    argument with a path separator (and the value after a leading ``--name=``) is
    resolved, a relative one both against the real guard root, where Kiro would run
    it, and against the scratch copy. A path inside the guard root is fine: the rebase
    moves it to the scratch copy.
    """
    if repo is None:
        return
    repo_norm = os.path.normcase(os.path.realpath(os.fspath(repo)))
    guard_norm = os.path.normcase(os.path.realpath(os.fspath(guard_root)))
    if repo_norm == guard_norm:
        return

    def outside(resolved: str) -> bool:
        return path_within(repo_norm, resolved) and not path_within(guard_norm, resolved)

    def refuse(text: str) -> None:
        raise OutsideGuardError(
            text,
            f"the command names the path '{text}', which is inside the repository "
            f"{os.fspath(repo)} but outside the guard workspace {os.fspath(guard_root)}; "
            "refusing to start it")

    for start, _end in _occurrences(command, real_path_spellings(repo)):
        text = _PATH_TOKEN.match(command, start).group(0)
        try:
            resolved = os.path.normcase(os.path.realpath(text))
        except (OSError, ValueError):
            continue
        if outside(resolved):
            refuse(text)
    try:
        args = split_command(command)
    except SplitError:
        return  # the rebase that follows refuses a command that cannot be split
    for arg in args:
        candidates = [arg]
        if arg.startswith("-") and "=" in arg:
            candidates.append(arg.split("=", 1)[1])
        for text in candidates:
            if not any(sep in text for sep in _SEPARATORS):
                continue
            bases = [""] if os.path.isabs(text) else [os.fspath(guard_root), os.fspath(scratch)]
            for base in bases:
                full = os.path.join(base, text) if base else text
                try:
                    resolved = os.path.normcase(os.path.realpath(full))
                except (OSError, ValueError):
                    continue
                if outside(resolved):
                    refuse(arg)


def rebase_command(command: str, real_root: Path, scratch: Path) -> tuple[str, int]:
    """Move top-level argument paths from the real workspace to the scratch copy.

    The last step before returning resolves every path argument of the result and
    refuses a command that still reaches the real workspace (``_check_no_real_path``).
    """
    new, count = _rebase_text(command, real_root, scratch)
    _check_no_real_path(new, real_root, scratch)
    return new, count


def _rebase_text(command: str, real_root: Path, scratch: Path) -> tuple[str, int]:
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


def _first_token_span(command: str) -> tuple[int, int]:
    """The span of the program name, by the rule CommandLineToArgvW uses for it."""
    start = len(command) - len(command.lstrip())
    if command[start:start + 1] == '"':
        close = command.find('"', start + 1)
        return start, (len(command) if close == -1 else close + 1)
    end = start
    while end < len(command) and not command[end].isspace():
        end += 1
    return start, end


def anchor_executable(command: str, scratch: Path) -> tuple[str, str | None]:
    """On Windows, point a relative program name at the scratch copy.

    ``CreateProcess`` resolves a relative program name against the parent's current
    directory, not the child's, so ``.kiro\\hooks\\guard.exe`` would start the
    engine's (often the real workspace's) file. A relative name with a separator
    becomes the absolute scratch path, or ``RebaseError`` when the scratch copy has
    no such file. A bare name becomes the scratch path when ``scratch\\<name>`` or
    ``scratch\\<name>.exe`` exists; otherwise it is left to the normal search.
    Returns the command and the absolute path used, or ``None`` when unchanged.
    On Linux the child changes directory before ``exec``, so nothing is done.
    """
    if sys.platform != "win32":
        return command, None
    args = split_command(command)
    first = args[0] if args else ""
    if not first or os.path.isabs(first) or (len(first) > 1 and first[1] == ":"):
        return command, None
    root = os.fspath(scratch)
    candidate = os.path.join(root, first)
    # CreateProcess adds ".exe" to a name with no extension and tries nothing else.
    has_ext = bool(os.path.splitext(first)[1])
    options = [candidate] if has_ext else [candidate + ".exe"]
    if any(sep in first for sep in ("/", "\\")):
        found = next((p for p in options if os.path.isfile(p)), None)
        if found is None:
            raise RebaseError(
                f"the hook program {first} is a relative path that does not exist in the scratch copy")
    else:
        found = next((p for p in options if os.path.isfile(p)), None)
        if found is None:
            return command, None
    found = os.path.normpath(found)
    start, end = _first_token_span(command)
    new = f'{command[:start]}"{found}"{command[end:]}'
    again = split_command(new)
    if again[:1] != [found] or again[1:] != args[1:]:
        raise RebaseError(f"the hook program {first} could not be anchored to the scratch copy")
    return new, found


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
        extra: dict[str, Any] = {}  # detail keys outside layer_evidence, e.g. the matcher reading

        def answer(verdict, reason, evidence=None, **kw):
            kw = {**extra, **kw}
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
            answer.extra = extra  # type: ignore[attr-defined]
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
        if app.reading is not None:
            answer.extra["matcher_reading"] = app.reading.as_dict()  # type: ignore[attr-defined]
        if isinstance(app.matcher_matches, str):
            points = "; ".join(app.reading.open_points) if app.reading is not None else "open point"
            info["matcher_matches"] = None
            info["applicable"] = None
            return answer(
                "DID_NOT_RUN",
                f"hook matcher {hook.matcher} cannot be evaluated for tool {tool}: {points}; "
                "the Engine does not guess where the Kiro documentation leaves this open",
                info, scratch_edits_applied=edits)
        info["matcher_matches"] = app.matcher_matches
        info["applicable"] = app.applicable
        if not app.applicable:
            if app.matcher_matches is False:
                why = f"hook {hook.name} has matcher {hook.matcher} and Kiro would not fire it for tool {tool}"
            elif hook.trigger is None:
                why = f"hook {hook.name} has no trigger, so Kiro would never fire it"
            else:
                why = (f"hook {hook.name} has trigger {hook.trigger} and Kiro would not fire it "
                       f"for event {payload.get('hook_event_name')}")
            return answer("DID_NOT_RUN", why, info, scratch_edits_applied=edits)

        try:
            shape = classify_command(split_command(hook.command), hook.command)
        except SplitError:
            shape = None  # rebase_command below refuses it with a reason naming the path
        if shape is not None and shape.needs_shell:
            return answer(
                "DID_NOT_RUN",
                "the hook command needs a shell; the Engine does not emulate Kiro's shell",
                info, scratch_edits_applied=edits)
        try:
            check_outside_guard(hook.command, session.repo, session.guard_root, scratch)
            command, count = rebase_command(hook.command, session.guard_root, scratch)
            command, anchored = anchor_executable(command, scratch)
        except OutsideGuardError as exc:
            return answer("DID_NOT_RUN", str(exc), info, scratch_edits_applied=edits,
                          refused_path=exc.path)
        except (RebaseError, SplitError) as exc:
            return answer("DID_NOT_RUN", str(exc), info, scratch_edits_applied=edits)
        if anchored is not None:
            count += 1  # the program name itself was moved to the scratch copy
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
            if context.launcher_prefix:
                argv = split_command(command)
                done = session.run([*context.launcher_prefix, *argv], scratch, timeout,
                                   stdin, command_string=False, behind_launcher=True)
            else:
                done = session.run(popen_cmd, scratch, timeout, stdin,
                                   command_string=(sys.platform == "win32"))
        except (OSError, SplitError, ContainError) as exc:
            return answer("DID_NOT_RUN", f"the hook command could not be started: {type(exc).__name__}: {exc}",
                          info, commands=record, scratch_edits_applied=edits)
        elapsed = time.perf_counter() - began
        if done is None:
            # Behind a launcher prefix only the launcher is known to have started.
            info["process_created"] = not context.launcher_prefix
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
