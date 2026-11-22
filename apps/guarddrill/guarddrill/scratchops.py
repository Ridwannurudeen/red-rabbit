"""Named scratch operations, resolved per Rule.

A Case's ``scratch_edits`` holds Engine edits (``delete`` and ``replace_text``) and
named operations (``wrap_command``, ``break_interpreter``, ``delete_script``,
``delete_arg_file``, ``delete_guard_file``). A named operation needs the command
text of the Rule it is bound to, so the binder resolves it per Rule here.

A command rewrite (``wrap_command``, ``break_interpreter``) changes one hook inside a hook
file that may hold several hooks with the same command. ``rewrite_hook_command`` finds the
hook by its position in the parsed JSON and shows that no other byte of the file changes,
or refuses.

The functions read files of the Project and write nothing. A pair that cannot be
resolved raises ``Refusal``; the binder then gives the Engine nothing to run.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shlex
import shutil
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

from guarddrill.discovery import _unique_ids
from guarddrill.model import Rule

NO_SUCH_PROGRAM = "redrabbit-no-such-program"
LAUNCHERS = ("cmd", "powershell", "sh")


def launcher_available(launcher: str, platform: str | None = None, which=shutil.which) -> bool:
    """Whether the launcher of a ``wrap_command`` operation can start on this host.

    ``cmd`` exists on Windows only. ``powershell`` needs ``powershell`` or ``pwsh`` on PATH and
    ``sh`` needs ``sh`` on PATH. A name outside ``LAUNCHERS`` is reported as available, so the
    unknown-launcher Refusal of ``wrap_command`` keeps its own reason.
    """
    system = sys.platform if platform is None else platform
    if launcher == "cmd":
        return system == "win32"
    if launcher == "powershell":
        return which("powershell") is not None or which("pwsh") is not None
    if launcher == "sh":
        return which("sh") is not None
    return True


def missing_launcher_reason(operations: Iterable[dict]) -> str | None:
    """The refusal text for the first ``wrap_command`` launcher that is not on this host."""
    for op in operations:
        if op.get("op") == "wrap_command":
            launcher = op.get("launcher", "")
            if isinstance(launcher, str) and launcher in LAUNCHERS and not launcher_available(launcher):
                return f"launcher {launcher} is not available on this host"
    return None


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


def _inside_dir(project: Path, token: str) -> str | None:
    """The Project-relative path (with ``/``) when ``token`` names a folder below the Project root."""
    if not token or "\x00" in token:
        return None
    try:
        root = Path(os.path.realpath(project))
        full = Path(os.path.realpath(project / token))
        if not full.is_dir():
            return None
        rel = full.relative_to(root)
    except (OSError, ValueError):
        return None
    text = rel.as_posix()
    return None if text in ("", ".") else text


def candidate_dirs(command: str, project: Path, windows: bool | None = None) -> list[str]:
    """Project folders named by the arguments after the program (also ``--name=<folder>``), in order."""
    found: list[str] = []
    for value, _s, _e in split_command(command, windows)[1:]:
        texts = [value]
        if value.startswith("-") and "=" in value:
            texts.append(value.split("=", 1)[1])
        for text in texts:
            rel = _inside_dir(project, text)
            if rel is not None and rel not in found:
                found.append(rel)
    return found


def _files_below(project: Path, folder: str, limit: int = 200) -> list[str]:
    """Project-relative regular files below ``folder`` (links are not followed or counted)."""
    out: list[str] = []
    root = os.path.realpath(project)
    for here, dirs, names in os.walk(os.path.join(root, folder), followlinks=False):
        dirs.sort()
        for name in sorted(names):
            path = os.path.join(here, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            out.append(Path(os.path.relpath(path, root)).as_posix())
            if len(out) >= limit:
                return out
    return out


def _names(paths: Sequence[str]) -> str:
    shown = ", ".join(paths[:5])
    return shown + (f" and {len(paths) - 5} more" if len(paths) > 5 else "")


def delete_arg_file(
    rule: Rule, command: str | None, project: Path, windows: bool | None = None, file: str | None = None
) -> dict:
    """A ``delete`` edit for the argument file of the hook command.

    Without ``file``: the first argument file other than the hook JSON and the first script.
    When the command names no such file but names one folder (``--root <folder>``), the file
    is the only file below that folder besides the script. Several candidates are a refusal
    that names them, because the Case does not say which one to damage. With ``file`` (a
    path relative to the folder, or to the Project when the command names the file itself)
    exactly that file is damaged.
    """
    if command is None:
        raise Refusal("the hook has no command text")
    files = candidate_files(command, project, exclude=(rule.guard_file,), windows=windows)
    if file is None and len(files) >= 2:
        return _delete(files[1])
    dirs = candidate_dirs(command, project, windows)
    if file is not None:
        want = file.replace("\\", "/").lstrip("/")
        hits = [f for f in files[1:] if f == want]
        for d in dirs:
            rel = _inside_file(project, f"{d}/{want}")
            if rel is not None and rel != rule.guard_file and rel not in files[:1] and rel not in hits:
                hits.append(rel)
        if len(hits) == 1:
            return _delete(hits[0])
        if not hits:
            raise Refusal(f"the file {file!r} is not named by the hook command or found in its folders")
        raise Refusal(f"the file {file!r} is found at {len(hits)} places: {_names(hits)}")
    if not dirs:
        raise Refusal("the hook command names no argument file besides its script")
    if len(dirs) > 1:
        raise Refusal(
            f"the hook command names {len(dirs)} folders ({_names(dirs)}); the Case does not say "
            "which file to damage")
    skip = {rule.guard_file, *files}
    held = [f for f in _files_below(project, dirs[0]) if f not in skip]
    if len(held) == 1:
        return _delete(held[0])
    if not held:
        raise Refusal(f"the folder {dirs[0]} named by the hook command holds no file besides the script")
    raise Refusal(
        f"the folder {dirs[0]} named by the hook command holds {len(held)} files ({_names(held)}); "
        "the Case does not say which one to damage. Add a site Case whose delete_arg_file names "
        "the file with a file key")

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
                edits.append(delete_arg_file(rule, command, project, windows, file=op.get("file")))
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
        if rule.command == "":
            raise Refusal("the hook command is empty and cannot be edited")
        if project is None:
            raise Refusal("no Project folder is known, so the hook file cannot be read to rewrite one hook")
        edits.append(rewrite_hook_command(rule, command, project, edits))
    return edits


# --------------------------------------------------------------------------- rewriting one hook

_WS = " \t\n\r"
_DECODER = json.JSONDecoder()
MAX_DEPTH = 100


def _ws(text: str, i: int) -> int:
    while i < len(text) and text[i] in _WS:
        i += 1
    return i


def _scan(text: str, i: int = 0, depth: int = 0) -> tuple:
    """Parse one JSON value with offsets: ``("obj"|"arr"|"val", start, end, payload)``.

    ``obj`` payload is a list of ``(key, node)`` in file order (duplicate keys are kept), ``arr``
    payload a list of nodes. Raises ``ValueError`` on anything that is not JSON.
    """
    if depth > MAX_DEPTH:
        raise ValueError("nested too deeply")
    i = _ws(text, i)
    if i >= len(text):
        raise ValueError("unexpected end")
    start = i
    ch = text[i]
    if ch == "{":
        items: list[tuple[str, tuple]] = []
        i = _ws(text, i + 1)
        if text[i : i + 1] == "}":
            return ("obj", start, i + 1, items)
        while True:
            i = _ws(text, i)
            if text[i : i + 1] != '"':
                raise ValueError("object key expected")
            key, i = _DECODER.raw_decode(text, i)
            i = _ws(text, i)
            if text[i : i + 1] != ":":
                raise ValueError("colon expected")
            node = _scan(text, i + 1, depth + 1)
            items.append((key, node))
            i = _ws(text, node[2])
            if text[i : i + 1] == ",":
                i += 1
                continue
            if text[i : i + 1] == "}":
                return ("obj", start, i + 1, items)
            raise ValueError("comma or end of object expected")
    if ch == "[":
        elems: list[tuple] = []
        i = _ws(text, i + 1)
        if text[i : i + 1] == "]":
            return ("arr", start, i + 1, elems)
        while True:
            node = _scan(text, i, depth + 1)
            elems.append(node)
            i = _ws(text, node[2])
            if text[i : i + 1] == ",":
                i += 1
                continue
            if text[i : i + 1] == "]":
                return ("arr", start, i + 1, elems)
            raise ValueError("comma or end of array expected")
    value, end = _DECODER.raw_decode(text, i)
    return ("val", start, end, value)


def _only(node: tuple, key: str) -> tuple:
    """The value node of ``key`` in an object node; the key must occur exactly once."""
    if node[0] != "obj":
        raise Refusal("the hook file does not have the expected shape")
    found = [n for k, n in node[3] if k == key]
    if len(found) != 1:
        raise Refusal(f"the key {key!r} occurs {len(found)} times where one hook is expected to hold it once")
    return found[0]


def hook_position(rule: Rule, data: object) -> int:
    """The index in the parsed JSON of the hook that Discovery turned into ``rule``."""
    stem = rule.guard_file.rsplit("/", 1)[-1]
    stem = stem[: -len(".json")] if stem.endswith(".json") else stem
    if isinstance(data, dict) and isinstance(data.get("hooks"), list):
        entries = list(enumerate(data["hooks"]))
    elif isinstance(data, dict):
        entries = [(0, data)]
    else:
        raise Refusal("the hook file holds neither a hook object nor a hooks list")
    good = [(pos, e) for pos, e in entries if isinstance(e, dict)]
    locals_ = [(pos, e["name"] if isinstance(e.get("name"), str) and e["name"] else stem) for pos, e in good]
    ids = _unique_ids(locals_)
    prefix = rule.guard_file + "#"
    if not rule.rule_id.startswith(prefix):
        raise Refusal(f"the Rule_Id {rule.rule_id!r} does not belong to {rule.guard_file}")
    want = rule.rule_id[len(prefix):]
    hits = [pos for (pos, _e), uid in zip(good, ids) if uid == want]
    if len(hits) != 1:
        raise Refusal(f"the hook of {rule.rule_id} cannot be found by position in {rule.guard_file}")
    return hits[0]


def rewrite_hook_command(rule: Rule, new_command: str, project: Path, prior_edits: Sequence[dict] = ()) -> dict:
    """One ``replace_text`` edit that sets the command of the Rule's own hook and nothing else.

    The hook is found by its position in the parsed JSON. The Engine replaces the first
    occurrence of ``old``, so ``old`` runs from the start of the hook object to the end of its
    command text, and is used only when it occurs once in the file. The edit is then applied to
    a copy in memory and checked: every byte outside the hook is the same, every other hook is
    the same text, and the drilled hook parses to its old value with the new command. Anything
    that cannot be shown this way is a ``Refusal``.
    """
    path = rule.guard_file
    if any(e.get("path") == path for e in prior_edits):
        raise Refusal(f"another edit of this Case already changes {path}, so one hook cannot be rewritten alone")
    try:
        raw = (project / path).read_bytes()
    except OSError as exc:
        raise Refusal(f"cannot read {path}: {exc.strerror or exc}") from None
    if raw.startswith(b"\xef\xbb\xbf"):
        raise Refusal(f"{path} starts with a byte order mark, so the hook cannot be rewritten by position")
    try:
        text = raw.decode("utf-8")
        data = json.loads(text)
        tree = _scan(text)
    except (ValueError, RecursionError):
        raise Refusal(f"{path} cannot be read by position as JSON") from None
    index = hook_position(rule, data)
    has_list = isinstance(data, dict) and isinstance(data.get("hooks"), list)
    try:
        container = _only(tree, "hooks") if has_list else None
        hook = container[3][index] if container is not None else tree
        command_node = _only(_only(hook, "action"), "command")
    except IndexError:
        raise Refusal(f"the hook of {rule.rule_id} cannot be found by position in {path}") from None
    if command_node[0] != "val" or command_node[3] != rule.command:
        raise Refusal(f"the command at the position of {rule.rule_id} is not the Rule's command")
    a, s, e = hook[1], command_node[1], command_node[2]
    old = text[a:e]
    new = text[a:s] + json.dumps(new_command)
    if text.count(old) != 1:
        raise Refusal(f"the text of the hook of {rule.rule_id} occurs {text.count(old)} times in {path}")
    after = text.replace(old, new, 1)
    delta = len(after) - len(text)
    try:
        expected = copy.deepcopy(data)
        target = expected["hooks"][index] if has_list else expected
        target["action"]["command"] = new_command
        after_tree = _scan(after)
        after_items = _only(after_tree, "hooks")[3] if has_list else None
        same = (
            after[:a] == text[:a]
            and after[e + delta:] == text[e:]
            and json.loads(after) == expected
        )
        if same and container is not None and after_items is not None:
            same = len(container[3]) == len(after_items) and all(
                text[b[1]:b[2]] == after[c[1]:c[2]]
                for j, (b, c) in enumerate(zip(container[3], after_items)) if j != index
            )
    except (ValueError, RecursionError, KeyError, IndexError, TypeError, Refusal):
        same = False
    if not same:
        raise Refusal(f"a rewrite of one hook in {path} cannot be shown to leave every other hook unchanged")
    return {"op": "replace_text", "path": path, "old": old, "new": new}