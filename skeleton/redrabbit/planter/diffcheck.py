"""The Diff_Check: a pure parser that accepts or refuses one candidate diff."""

from __future__ import annotations

import re
from dataclasses import dataclass

from redrabbit.planter.rules import is_source_path, is_test_path

MAX_FILES = 2
MAX_LINES = 12

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?$")
_INDEX_RE = re.compile(r"^index [0-9a-fA-F]+\.\.[0-9a-fA-F]+(?: ([0-7]{6}))?$")

_CONSTRUCTS = (
    ("new file mode", "create"),
    ("deleted file mode", "delete"),
    ("old mode", "mode change"),
    ("new mode", "mode change"),
    ("rename from", "rename"),
    ("rename to", "rename"),
    ("copy from", "copy"),
    ("copy to", "copy"),
    ("similarity index", "rename"),
    ("dissimilarity index", "rename"),
    ("Binary files", "binary"),
    ("GIT binary patch", "binary"),
)


@dataclass(frozen=True)
class DiffCheck:
    ok: bool
    reason: str
    paths: tuple[str, ...]
    files_changed: int
    lines_changed: int


def _unusual(token: str) -> bool:
    return (
        token.startswith('"')
        or " " in token
        or any(ord(ch) < 32 or ord(ch) > 126 for ch in token)
    )


def _refuse(reason: str, paths: list[str], files: int = 0, lines: int = 0) -> DiffCheck:
    return DiffCheck(False, reason, tuple(paths), files, lines)


def _path_fault(path: str) -> str:
    if is_test_path(path):
        return f"test file: {path}"
    return f"path not allowed: {path}"


def check_diff(text: str) -> DiffCheck:
    try:
        return _check(text)
    except Exception:  # the check is total
        return _refuse("malformed hunk", [])


def _check(text: str) -> DiffCheck:
    # Step 1
    if not isinstance(text, str) or text == "":
        return _refuse("no change", [])
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return _refuse("text is not valid UTF-8", [])
    if not text.endswith("\n"):
        return _refuse("malformed hunk: text does not end with a line feed", [])
    if not text.startswith("diff --git "):
        return _refuse("not a git diff", [])
    lines = text[:-1].split("\n")

    sections: list[list[str]] = []
    for line in lines:
        if line.startswith("diff --git "):
            sections.append([line])
        elif sections:
            sections[-1].append(line)

    paths: list[str] = []
    all_paths: list[str] = []

    def note(p: str) -> None:
        if p not in paths:
            paths.append(p)
        all_paths.append(p)

    # Step 2: headers
    for sec in sections:
        rest = sec[0][len("diff --git "):]
        toks = rest.split(" ")
        if (
            len(toks) != 2
            or any(_unusual(t) for t in toks)
            or not toks[0].startswith("a/")
            or not toks[1].startswith("b/")
            or toks[0][2:] != toks[1][2:]
            or toks[0][2:] == ""
        ):
            return _refuse("quoted or unusual path", paths)
        note(toks[0][2:])
        for line in sec[1:]:
            if line.startswith("@@"):
                break
            if line.startswith(("--- ", "+++ ")):
                tok = line[4:]
                if tok == "/dev/null":
                    continue
                if _unusual(tok):
                    return _refuse("quoted or unusual path", paths)

    # Step 3: forbidden constructs and header shape
    for sec in sections:
        for line in sec[1:]:
            if line.startswith("@@"):
                break
            for prefix, name in _CONSTRUCTS:
                if line.startswith(prefix):
                    return _refuse(name, paths)
            if line.startswith(("--- ", "+++ ")):
                if line[4:] == "/dev/null":
                    return _refuse("/dev/null", paths)
                continue
            m = _INDEX_RE.match(line)
            if m:
                if m.group(1) == "120000":
                    return _refuse("symbolic link", paths)
                if m.group(1) == "160000":
                    return _refuse("submodule", paths)
                continue
            return _refuse("malformed hunk: unknown header line", paths)

    # Step 4: every path must satisfy the Source_Rule
    for sec in sections:
        for line in sec[1:]:
            if line.startswith("@@"):
                break
            if line.startswith("--- "):
                if not line[4:].startswith("a/"):
                    return _refuse("quoted or unusual path", paths)
                note(line[6:])
            elif line.startswith("+++ "):
                if not line[4:].startswith("b/"):
                    return _refuse("quoted or unusual path", paths)
                note(line[6:])
    for p in all_paths:
        if not is_source_path(p):
            return _refuse(_path_fault(p), paths)

    # Step 5: hunks by their counts
    hunks: list[tuple[list[str], list[str], int, int]] = []
    for sec in sections:
        i = 1
        saw_old = saw_new = False
        while i < len(sec) and not sec[i].startswith("@@"):
            saw_old = saw_old or sec[i].startswith("--- ")
            saw_new = saw_new or sec[i].startswith("+++ ")
            i += 1
        if not (saw_old and saw_new) or i >= len(sec):
            return _refuse("malformed hunk: no hunk", paths)
        want = sec[0].split(" ")[2][2:]
        named = [l[6:] for l in sec[1:i] if l.startswith(("--- ", "+++ "))]
        if named != [want, want]:
            return _refuse("malformed hunk: path mismatch", paths)
        while i < len(sec):
            m = _HUNK_RE.match(sec[i])
            if not m:
                return _refuse("malformed hunk", paths)
            old_n = int(m.group(2)) if m.group(2) is not None else 1
            new_n = int(m.group(4)) if m.group(4) is not None else 1
            i += 1
            pre: list[str] = []
            post: list[str] = []
            added = removed = 0
            while i < len(sec) and (len(pre) < old_n or len(post) < new_n or sec[i].startswith("\\")):
                line = sec[i]
                i += 1
                if line.startswith("\\"):
                    continue
                tag, body = line[:1], line[1:]
                if tag == " ":
                    pre.append(body)
                    post.append(body)
                elif tag == "-":
                    pre.append(body)
                    removed += 1
                elif tag == "+":
                    post.append(body)
                    added += 1
                else:
                    return _refuse("malformed hunk", paths)
            if len(pre) != old_n or len(post) != new_n:
                return _refuse("malformed hunk", paths)
            hunks.append((pre, post, added, removed))

    # Step 6: no-op hunks
    for pre, post, _a, _r in hunks:
        if pre == post:
            return _refuse("no-op hunk", paths)

    # Step 7: narrow
    files = len(sections)
    changed = sum(a + r for _p, _q, a, r in hunks)
    if files > MAX_FILES or changed > MAX_LINES:
        return _refuse("not narrow", paths, files, changed)
    return DiffCheck(True, "", tuple(paths), files, changed)
