"""The Diff_Check: a pure parser that accepts or refuses one candidate diff."""

from __future__ import annotations

import re
import difflib
from dataclasses import dataclass, replace
from typing import Mapping

from redrabbit.planter import contextcheck, mutations
from redrabbit.planter.rules import is_source_path, is_test_path

MAX_FILES = 2
MAX_LINES = 12
MAX_MIDDLE_LINES = 24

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


# --------------------------------------------------------------------------- semantic admission

EVIDENCE_TRANSFORMATION = "trusted_transformation"
MODES = ("planter", "loud", "clean")


@dataclass(frozen=True)
class Admission:
    """The verdict of ``admit_edit`` on one candidate edit.

    ``ok`` False: the edit is refused at ``stage`` (``mutation`` or ``semantics``) for ``reason``.
    ``ok`` True: ``edited`` holds the bytes that trusted code built, ``proposal`` the mutation that
    built them and ``status`` the context verdict: ``context-free`` or ``unresolved`` for a
    behaviour-changing rule, ``preserving`` for a behaviour-preserving rule whose preconditions held
    (its slice is context-free), ``unverified`` for a behaviour-preserving rule whose slice is not
    shown context-free. ``evidence`` is ``trusted_transformation`` for ``preserving`` and empty
    otherwise; ``status_reason`` says why a status is not ``context-free`` or ``preserving``.

    A clean control that no rule rebuilds is admitted as a free-form rewrite (``status``
    ``unverified``, no proposal, no evidence) when no changed unit reads the run context: its
    cleanliness stays unverified. No behaviour-changing candidate is admitted that way.
    """

    ok: bool
    stage: str
    reason: str
    edited: bytes = b""
    proposal: mutations.Proposal | None = None
    status: str = ""
    status_reason: str = ""
    evidence: str = ""
    model: str = ""


def _changed_blocks(base: bytes, edit: bytes) -> list[tuple[int, int]] | None:
    """The 1-based line ranges of ``edit`` that differ from ``base``, or None when the changed
    middle (after the common leading and trailing lines are trimmed) is more than 24 lines."""
    a = base.splitlines()
    b = edit.splitlines()
    top = 0
    while top < len(a) and top < len(b) and a[top] == b[top]:
        top += 1
    tail = 0
    while tail < len(a) - top and tail < len(b) - top and a[-1 - tail] == b[-1 - tail]:
        tail += 1
    a = a[top:len(a) - tail]
    b = b[top:len(b) - tail]
    if len(a) > MAX_MIDDLE_LINES or len(b) > MAX_MIDDLE_LINES:
        return None
    out: list[tuple[int, int]] = []
    for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            out.append((max(top + j1 + 1, 1), max(top + j2, top + j1 + 1, 1)))
    return out


def _free_form_clean(sources: Mapping[str, bytes], path: str, base: bytes, edit: bytes) -> Admission:
    if base == edit:
        return _refused("mutation", "no change")
    edited_sources = dict(sources)
    edited_sources[path] = edit
    blocks = _changed_blocks(base, edit)
    if blocks is None:
        return _refused("mutation", "a free-form rewrite of more than 24 changed lines is not checked")
    if not blocks:
        return _refused("mutation", "no change")
    if len(blocks) > 12:
        return _refused("mutation", "a free-form rewrite of more than 12 places is not checked")
    for lo, hi in blocks:
        verdict = contextcheck.check_context(edited_sources, path, lo, hi)
        if not verdict.ok:
            return _refused("semantics", verdict.reason)
    return Admission(
        True, "", "", edit, None, "unverified",
        "a free-form rewrite that no rule of the grammar rebuilds: its cleanliness is not established", "",
        contextcheck.MODEL_TEXT,
    )


def _refused(stage: str, reason: str, proposal: mutations.Proposal | None = None) -> Admission:
    return Admission(False, stage, reason[:300], proposal=proposal)


def admit_edit(
    sources: Mapping[str, bytes],
    path: str,
    *,
    proposal: mutations.Proposal | None = None,
    edit: bytes | None = None,
    mode: str = "planter",
) -> Admission:
    """Admit or refuse one candidate edit of ``path`` against the base ``sources``. Total.

    Trusted code builds the edit. With a ``proposal`` the edited bytes come from the mutation
    grammar alone. Without one, ``edit`` (bytes a model wrote) is admitted only when some rule of
    the grammar rebuilds it byte for byte. Then the slice of the edit is checked for reads of the
    run context. A parse error, a failed rebuild or an unreadable source is a refusal.
    """
    try:
        return _admit(sources, path, proposal, edit, mode)
    except Exception as exc:  # fail closed
        return _refused("semantics", f"the semantic check failed: {type(exc).__name__}")


def _admit(
    sources: Mapping[str, bytes], path: str, proposal: mutations.Proposal | None, edit: bytes | None, mode: str
) -> Admission:
    if mode not in MODES:
        return _refused("mutation", f"unknown candidate mode {mode!r}")
    base = sources.get(path)
    if base is None or not isinstance(path, str) or not path.endswith(".py"):
        return _refused("mutation", f"{path} is not a Python source file of the base")
    allowed = mutations.CLEAN_RULES if mode == "clean" else mutations.BEHAVIOUR_RULES
    if proposal is not None:
        proposal = replace(proposal, path=path)
        built = mutations.build_edit(base, proposal, allowed=allowed)
        if not built.ok:
            return _refused("mutation", built.reason, proposal)
    elif edit is not None:
        found = mutations.recognise(base, edit, allowed)
        if found is None and mode == "clean":
            return _free_form_clean(sources, path, base, edit)
        if found is None:
            return _refused(
                "mutation",
                "the edit is outside the mutation grammar (rules: " + ", ".join(allowed) + "); propose a mutation",
            )
        proposal = replace(found[0], path=path)
        built = found[1]
    else:
        return _refused("mutation", "no mutation was proposed")
    edited_sources = dict(sources)
    edited_sources[path] = built.edited
    verdict = contextcheck.check_context(edited_sources, path, built.line, built.end_line)
    if not verdict.ok:
        return _refused("semantics", verdict.reason, proposal)
    if built.clean:
        # A clean rule holds under its model only when the slice observes no source text, position,
        # frame or local name; the context check is that precondition. When the slice is not shown
        # context-free, the control is published as unverified, with no evidence.
        if not verdict.verified:
            return Admission(True, "", "", built.edited, proposal, "unverified",
                             "the preconditions of the clean rule are not checked: " + verdict.reason, "",
                             contextcheck.MODEL_TEXT)
        return Admission(True, "", "", built.edited, proposal, "preserving", "", EVIDENCE_TRANSFORMATION,
                         mutations.TRANSFORMATION_MODEL + "; " + contextcheck.MODEL_TEXT)
    return Admission(True, "", "", built.edited, proposal, verdict.status, verdict.reason, "", contextcheck.MODEL_TEXT)
