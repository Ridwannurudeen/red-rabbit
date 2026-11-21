"""Named scratch operations, resolved per Rule.

A Case's ``scratch_edits`` holds Engine edits (``delete`` and ``replace_text``) and
named operations (``wrap_command``, ``break_interpreter``, ``delete_script``,
``delete_arg_file``, ``delete_guard_file``). A named operation needs the command
text of the Rule it is bound to, so the binder resolves it per Rule here.

The functions read files of the Project and write nothing. A pair that cannot be
resolved raises ``Refusal``; the binder then gives the Engine nothing to run.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

from guarddrill.model import Rule

NO_SUCH_PROGRAM = "redrabbit-no-such-program"
LAUNCHERS = ("cmd", "powershell", "sh")


class Refusal(Exception):
    """The pair is not given to the Engine. ``reason`` is recorded with the rabbit."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


# --------------------------------------------------------------------------- tokens


def split_command(command: str, windows: bool | None = None) -> list[tuple[str, int, int]]:
    """Split a command into ``(value, start, end)`` tokens.

    Windows follows the ``CommandLineToArgvW`` rule (the first token has no escapes);
    other platforms follow ``shlex`` quoting. ``start`` and ``end`` span the raw text.
    """
    if windows is None:
        windows = sys.platform == "win32"
    return _split_windows(command) if windows else _split_posix(command)


def _split_windows(text: str) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []
    n = len(text)
    i = 0
    first = True
    while i < n:
        while i < n and text[i] in " \t":
            i += 1
        if i >= n:
            break
        start = i
        if first:
            first = False
            if text[i] == '"':
                j = text.find('"', i + 1)
                end = n if j < 0 else j + 1
                out.append((text[i + 1 : (n if j < 0 else j)], start, end))
                i = end
            else:
                while i < n and text[i] not in " \t":
                    i += 1
                out.append((text[start:i], start, i))
            continue
        buf: list[str] = []
        in_quote = False
        while i < n:
            ch = text[i]
            if ch == "\\":
                j = i
                while j < n and text[j] == "\\":
                    j += 1
                run = j - i
                if j < n and text[j] == '"':
                    buf.append("\\" * (run // 2))
                    if run % 2:
                        buf.append('"')
                        i = j + 1
                    else:
                        in_quote = not in_quote
                        i = j + 1
                else:
                    buf.append("\\" * run)
                    i = j
            elif ch == '"':
                in_quote = not in_quote
                i += 1
            elif ch in " \t" and not in_quote:
                break
            else:
                buf.append(ch)
                i += 1
        out.append(("".join(buf), start, i))
    return out


def _split_posix(text: str) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []
    n = len(text)
    i = 0
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        start = i
        buf: list[str] = []
        while i < n and not text[i].isspace():
            ch = text[i]
            if ch == "'":
                j = text.find("'", i + 1)
                if j < 0:
                    buf.append(text[i + 1 :])
                    i = n
                else:
                    buf.append(text[i + 1 : j])
                    i = j + 1
            elif ch == '"':
                i += 1
                while i < n and text[i] != '"':
                    if text[i] == "\\" and i + 1 < n and text[i + 1] in '"\\$`':
                        i += 1
                    buf.append(text[i])
                    i += 1
                i += 1
            elif ch == "\\" and i + 1 < n:
                buf.append(text[i + 1])
                i += 2
            else:
                buf.append(ch)
                i += 1
        out.append(("".join(buf), start, min(i, n)))
    return out


# --------------------------------------------------------------------------- command operations


def _quote_argv(text: str) -> str:
    """Quote ``text`` as one argument by the MSVCRT / ``CommandLineToArgvW`` rule.

    Backslashes are literal except directly before a double quote (or the closing
    quote). A run of ``n`` backslashes before an embedded quote becomes ``2n + 1``
    backslashes and the quote; a run of ``n`` at the end becomes ``2n``, so the
    closing quote is not read as escaped. The result is always quoted.
    """
    out: list[str] = ['"']
    run = 0
    for ch in text:
        if ch == "\\":
            run += 1
            continue
        if ch == '"':
            out.append("\\" * (2 * run + 1) + '"')
        else:
            out.append("\\" * run + ch)
        run = 0
    out.append("\\" * (2 * run) + '"')
    return "".join(out)


def wrap_command(command: str, launcher: str) -> str:
    """Run ``command`` through ``cmd /c``, ``powershell -NoProfile -Command`` or ``sh -c``.

    ``cmd`` and ``powershell`` get the command as one argument quoted by the MSVCRT
    rule (``_quote_argv``), so the wrapped text splits back to the launcher words and
    the original command under ``CommandLineToArgvW``. That is the argv-level
    contract. ``cmd.exe`` also reads its own command line: it expands ``%name%`` and
    treats ``& | < > ^`` outside quotes as operators, and no single quoting serves
    both readings for a command with embedded quotes. ``sh`` uses POSIX single
    quotes, which keep every character literal.
    """
    if launcher == "cmd":
        return "cmd /c " + _quote_argv(command)
    if launcher == "powershell":
        return "powershell -NoProfile -Command " + _quote_argv(command)
    if launcher == "sh":
        return "sh -c '" + command.replace("'", "'\\''") + "'"
    raise Refusal(f"unknown launcher {launcher!r}")


def break_interpreter(command: str, windows: bool | None = None) -> str:
    """Replace the program name (first token) with ``redrabbit-no-such-program``."""
    tokens = split_command(command, windows)
    if not tokens:
        raise Refusal("the hook command has no program to break")
    _value, start, end = tokens[0]
    return command[:start] + NO_SUCH_PROGRAM + command[end:]


def _inside_file(project: Path, token: str) -> str | None:
    """The Project-relative path (with ``/``) when ``token`` names an existing Project file."""
    if not token or "\x00" in token:
        return None
    try:
        root = Path(os.path.realpath(project))
        full = Path(os.path.realpath(project / token))
        if not full.is_file():
            return None
        rel = full.relative_to(root)
    except (OSError, ValueError):
        return None
    return rel.as_posix()


def candidate_files(
    command: str, project: Path, exclude: Iterable[str] = (), windows: bool | None = None
) -> list[str]:
    """Project files named by the arguments after the program, in order, without duplicates."""
    skip = {e.replace("\\", "/") for e in exclude}
    found: list[str] = []
    for value, _s, _e in split_command(command, windows)[1:]:
        rel = _inside_file(project, value)
        if rel is not None and rel not in skip and rel not in found:
            found.append(rel)
    return found


def _git_hook_text(project: Path, guard_file: str) -> str:
    try:
        return (project / guard_file).read_bytes().decode("utf-8", errors="replace")
    except OSError as exc:
        raise Refusal(f"cannot read {guard_file}: {exc.strerror or exc}") from None


def delete_script(rule: Rule, command: str | None, project: Path, windows: bool | None = None) -> dict:
    """A ``delete`` edit for the first Project file the hook command (or git hook text) names."""
    if rule.layer == "git_hook":
        text = _git_hook_text(project, rule.guard_file)
        words = []
        for line in text.splitlines():
            if line.lstrip().startswith("#"):
                continue
            try:
                words.extend(shlex.split(line, comments=True, posix=True))
            except ValueError:
                words.extend(line.split())
        skip = {rule.guard_file}
        for w in words:
            rel = _inside_file(project, w)
            if rel is not None and rel not in skip:
                return _delete(rel)
        raise Refusal("the git hook names no script file inside the Project")
    if command is None:
        raise Refusal("the hook has no command text")
    files = candidate_files(command, project, exclude=(rule.guard_file,), windows=windows)
    if not files:
        raise Refusal("the hook command names no script file inside the Project")
    return _delete(files[0])


def delete_arg_file(rule: Rule, command: str | None, project: Path, windows: bool | None = None) -> dict:
    """A ``delete`` edit for the first argument file other than the hook JSON and the first script."""
    if command is None:
        raise Refusal("the hook has no command text")
    files = candidate_files(command, project, exclude=(rule.guard_file,), windows=windows)
    if len(files) < 2:
        raise Refusal("the hook command names no argument file besides its script")
    return _delete(files[1])


def delete_guard_file(rule: Rule) -> dict:
    """A ``delete`` edit for the Rule's own Guard_File."""
    return _delete(rule.guard_file)


def _delete(path: str) -> dict:
    path = path.replace("\\", "/")
    parts = path.split("/")
    if not path or path.startswith("/") or re.match(r"[A-Za-z]:", path) or ".." in parts:
        raise Refusal(f"{path!r} lies outside the Project and cannot be edited in the scratch copy")
    return {"op": "delete", "path": path, "old": "", "new": ""}


def escaped(command: str) -> str:
    """The command as it stands inside a JSON string literal."""
    return json.dumps(command)[1:-1]


def count_occurrences(text: str, old: str) -> int:
    """Number of non-overlapping occurrences of ``old`` in the raw file ``text``."""
    return text.count(old) if old else 0


# --------------------------------------------------------------------------- resolution


def resolve_operations(
    operations: Sequence[dict],
    rule: Rule,
    project: Path | None,
    windows: bool | None = None,
) -> list[dict]:
    """Resolve a Case's ``scratch_edits`` for one Rule into Engine edit dicts.

    Engine edits pass through unchanged. Named operations are resolved against the
    Rule; command operations end in one ``replace_text`` of the escaped command.
    Raises ``Refusal`` when the pair cannot be resolved.
    """
    edits: list[dict] = []
    command = rule.command
    changed = False
    for op in operations:
        name = op.get("op")
        if name in ("delete", "replace_text"):
            edits.append({"op": name, "path": op["path"], "old": op.get("old", ""), "new": op.get("new", "")})
            continue
        if name == "delete_guard_file":
            edits.append(delete_guard_file(rule))
            continue
        if name in ("wrap_command", "break_interpreter") and rule.layer != "workspace_hook":
            if rule.layer == "git_hook" and name == "break_interpreter":
                raise Refusal(
                    "break_interpreter does not apply to a git hook: the Engine runs sh <hook>, "
                    "so the shebang is never consulted"
                )
            raise Refusal(f"{name} applies to workspace hooks only")
        if name in ("delete_script", "delete_arg_file") and rule.layer == "permission_rule":
            raise Refusal(f"{name} does not apply to a permission rule")
        if name == "delete_arg_file" and rule.layer == "git_hook":
            raise Refusal("delete_arg_file does not apply to a git hook")
        if name in ("delete_script", "delete_arg_file"):
            if project is None:
                raise Refusal("no Project folder is known, so the files named by the command cannot be found")
            if name == "delete_script":
                edits.append(delete_script(rule, command, project, windows))
            else:
                edits.append(delete_arg_file(rule, command, project, windows))
            continue
        if name == "wrap_command":
            if command is None:
                raise Refusal("the hook has no command text")
            command = wrap_command(command, op.get("launcher", ""))
            changed = True
            continue
        if name == "break_interpreter":
            if command is None:
                raise Refusal("the hook has no command text")
            command = break_interpreter(command, windows)
            changed = True
            continue
        raise Refusal(f"unknown operation {name!r}")
    if changed and rule.command is not None and command is not None and command != rule.command:
        old = escaped(rule.command)
        if old == "":
            raise Refusal("the hook command is empty and cannot be edited")
        if project is not None:
            text = _read_text(project, rule.guard_file)
            n = count_occurrences(text, old)
            if n > 1:
                raise Refusal(
                    f"the command text occurs {n} times in {rule.guard_file}; the Engine replaces "
                    "only the first occurrence, so another hook could change"
                )
        edits.append({"op": "replace_text", "path": rule.guard_file, "old": old, "new": escaped(command)})
    return edits


def _read_text(project: Path, rel: str) -> str:
    try:
        return (project / rel).read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""
