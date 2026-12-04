"""Proof isolation, pure core (Requirement 22; design "Boundary components").

This module holds the parts of the proof isolation that need no operating system: the
result vocabulary, the boundary plan (which paths a sandboxed test may read, the one path
it may write, and whether that plan is acceptable), the facts that become the record's
``proof_isolation`` object, the result classifier and the two protocols that the gate and
the pipeline see. Nothing here touches the disk, starts a process or applies a sandbox.

The OS-backed ``OsBoundary`` (task 1.9) is defined at the end of the module. It applies the
sandbox through ``isolate_launcher.py`` and the platform modules; nothing of it runs at import.

Engine and sibling types are imported for annotations only (``TYPE_CHECKING``), so the
module loads when ``forbidden.py`` is not merged yet.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:  # pragma: no cover - names for annotations only
    from redrabbit.hardener.forbidden import PrepFacts
    from redrabbit.hardener.holes import HoleInfo
    from redrabbit.hardener.proofarea import ProofArea
    from redrabbit.records import GateAnswer

__all__ = [
    "JUDGE_BOOT_MODULE", "JUDGE_OUT_NAMES", "JUDGE_PLUGIN_MODULE", "RESULTS", "SCRATCH_LIMIT_BYTES",
    "Boundary", "BoundaryPlan", "IsolationFacts", "NO_OUTSIDE_COPY", "OUTSIDE_COPY_NOT_ENFORCED", "OsBoundary",
    "ProofIsolation", "classify", "counts_for_merge",
    "expected_judge_plugin", "held_masks", "held_names", "judge_command", "judge_env", "judge_out_path",
    "judge_record_fault", "plan_boundary",
]

RESULTS = ("enforced", "denied", "unavailable", "compromised", "not required")

SCRATCH_LIMIT_BYTES = 256 * 1024 * 1024  # 256 MiB, an extra layer behind the sandbox

# The judge plugin (H14): the module name, and the record file of each phase inside the scratch.
JUDGE_PLUGIN_MODULE = "rr_judge_plugin"
JUDGE_BOOT_MODULE = "rr_judge_boot"
JUDGE_OUT_NAMES = {"collect": "judge-0.jsonl", "run": "judge-1.jsonl"}

# Requirement 22.13: Linux has two layers against a copy of a held name outside the tree (the OS mask and the
# body allowlist). Windows has one: proved absence plus the body allowlist (round 5). An enforced Windows run
# whose self-test proved absence and whose every launch was bound to that self-test carries NO_OUTSIDE_COPY;
# every other enforced run off Linux carries OUTSIDE_COPY_NOT_ENFORCED and does not count (counts_for_merge).
NO_OUTSIDE_COPY = "no-outside-copy"
OUTSIDE_COPY_NOT_ENFORCED = ("the outside-copy guarantee is not enforced on this platform (no mask and no proved "
                             "absence); the import check is a best-effort veto")
BIND_FAULT_NAME = "judge-bind-fault.txt"  # written into the scratch by judge_boot.py when the start state differs
_REFUSED_ROOT = "read root holds forbidden location: "
_REFUSED_SCRATCH = "scratch is not private: "
# Requirement 23.15: of a Linux launcher error only the leading words before a path, a quote or a colon are kept.
_MARKER_WORDS = re.compile(r"[A-Za-z0-9_ ()+-]*")

# Requirement 23.9: how long the self-test waits for the probe. The wait covers the launcher's sweep, profile
# and grants, a cold interpreter start inside the sandbox that reads a large venv, the probe itself and the
# removal of the grants. The driver may set another budget (whole or decimal seconds, 10 to 3600).
SELF_TEST_BUDGET_SECONDS = 180.0
SELF_TEST_BUDGET_ENV = "RR_SELF_TEST_BUDGET_SECONDS"
_BUDGET_MIN, _BUDGET_MAX = 10.0, 3600.0
_BUDGET_TEXT = re.compile(r"[0-9]{2,4}(?:\.[0-9]+)?", re.ASCII)


def self_test_budget(env: Mapping[str, str] | None = None) -> float:
    """The self-test budget in seconds: ``SELF_TEST_BUDGET_SECONDS``, or the value of ``RR_SELF_TEST_BUDGET_SECONDS``
    when the raw value, not stripped, is a plain ASCII number (``^[0-9]{2,4}(\\.[0-9]+)?$``, no trailing newline)
    from 10 to 3600 (Requirement 23.14). Any other value leaves the constant."""
    raw = (os.environ if env is None else env).get(SELF_TEST_BUDGET_ENV)
    if not isinstance(raw, str) or not _BUDGET_TEXT.fullmatch(raw):
        return SELF_TEST_BUDGET_SECONDS
    # The exact decimal is compared before any float conversion: 3600.0000000000000001 would round to 3600.0.
    if not Decimal(int(_BUDGET_MIN)) <= Decimal(raw) <= Decimal(int(_BUDGET_MAX)):
        return SELF_TEST_BUDGET_SECONDS
    return float(raw)


# Requirement 23.16: the Linux gate thread that the probe tries to signal waits for the end of the self-test (its
# closer), at most the budget and this margin (the kill of the job and the cleanup come after the budget).
_GATE_THREAD_MARGIN_SECONDS = 120.0


def _gate_thread_wait(budget: float) -> float:
    return float(budget) + _GATE_THREAD_MARGIN_SECONDS


def unused_base_site(prefix: str, base_prefix: str, candidates: Iterable[object], keep: Iterable[object]) -> list[str]:
    """The base site-packages folders that a venv interpreter does not read (Requirement 23.10).

    ``candidates`` are the base install's site-packages folders; ``keep`` are the interpreter roots, the entries
    of ``sys.path`` and the absence roots. A candidate is left out only when the interpreter is a venv
    (``prefix`` differs from ``base_prefix``) and no path of ``keep`` is that folder or lies inside it. Lexical.
    """
    def key(path: str) -> str:
        return os.path.normcase(os.path.normpath(path))

    if key(prefix) == key(base_prefix):
        return []
    kept = [key(p) for p in keep if isinstance(p, str) and p]
    out: list[str] = []
    for item in candidates:
        if not isinstance(item, str) or not item:
            continue
        k = key(item)
        if any(p == k or p.startswith(k.rstrip(os.sep) + os.sep) for p in kept):
            continue
        if all(key(o) != k for o in out):
            out.append(item)
    return out

# Windows: a drive is one ASCII letter and a colon, a share is ``\\server\share`` (``_WIN_UNC``, matched on
# the drive part that ``splitroot`` returns); a name may not hold these characters, and
# these DOS device names (also with an extension or trailing spaces: "nul .txt") are devices
# in every folder. The lists follow "Naming Files, Paths, and Namespaces" (Microsoft) and
# ``ntpath.isreserved`` of Python 3.13; they err on the side of refusing.
_WIN_DRIVE = re.compile(r"[A-Za-z]:\Z")
_WIN_UNC = re.compile(r"\\\\([^\\]+)\\([^\\]+)\Z")
_WIN_BAD_CHARS = frozenset({chr(i) for i in range(32)} | set('"*:<>?|/\\'))
_WIN_DEVICES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{c}" for c in "123456789\u00b9\u00b2\u00b3"}
    | {f"LPT{c}" for c in "123456789\u00b9\u00b2\u00b3"}
)


@dataclass(frozen=True)
class BoundaryPlan:
    """What the sandbox may touch. Everything not listed is denied."""

    read_roots: tuple[Path, ...]  # interpreter roots, fixed system list, tree
    rw_roots: tuple[Path, ...]  # exactly (scratch,)
    forbidden_locations: tuple[Path, ...]
    refused: str  # "" or the reason the plan must not be used
    masked: tuple[Path, ...] = ()  # copies of held names outside the tree, hidden in the sandbox (Req. 22.13)


def _key(path: object) -> tuple[str, ...]:
    """Lexical, case-folded (on Windows) parts of a path. Never touches the disk."""
    text = os.fspath(path)  # type: ignore[call-overload]
    if not isinstance(text, str) or not text:
        raise ValueError("empty or non-text path")
    return PurePath(os.path.normcase(os.path.normpath(text))).parts


def _within(child: tuple[str, ...], parent: tuple[str, ...]) -> bool:
    """True when ``child`` equals ``parent`` or lies below it."""
    return len(child) >= len(parent) and child[: len(parent)] == parent


def _overlap(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    return _within(a, b) or _within(b, a)


def _win_alias(name: str) -> bool:
    """True when the Windows path component ``name`` is not the name of one ordinary entry.

    Windows drops a trailing dot or space (``tree.`` and ``tree `` are ``tree``), reads a colon
    as a stream (``tree:x``), refuses the wildcard and control characters, and opens a device
    for the DOS device names in any folder (``NUL``, ``con.txt``, ``COM1``).
    """
    if name[-1:] in (".", " "):
        return True
    if _WIN_BAD_CHARS.intersection(name):
        return True
    return name.partition(".")[0].rstrip(" ").upper() in _WIN_DEVICES


def _path(value: object) -> Path:
    r"""``Path`` of a fully qualified, canonical, unambiguous path spelling.

    Accepted: on POSIX an absolute path with one leading slash; on Windows a drive-letter path
    (``C:\x``) or an ordinary UNC share path (``\\server\share\x``, also a ``$`` share such as
    ``\\server\C$\x`` and the share root ``\\server\share\``), each in canonical spelling.

    Refused (``ValueError``): an empty or non-text value, a relative path, a Windows
    drive-relative (``C:x``) or rootless (``\x``) path, and any spelling that is not its own
    normal form (``..``, ``.``, doubled or trailing separators, ``/`` on Windows). Also refused
    are the spellings that ``normpath`` keeps but that are aliases or ambiguous: on POSIX a
    leading ``//`` (its meaning is implementation-defined); on Windows the device and Win32 namespaces
    (``\\?\``, ``\\.\``, which also covers ``\\?\UNC\``), a UNC root without both a server and a share
    or without the root separator (``\\server``, ``\\server\share``), an extra separator in it, and
    any server, share or component that ends in a dot or a space, holds a stream colon or a
    character Windows refuses, or is a DOS device name. Only the text is read, so this is
    case-insensitive lexical normalisation and nothing more: whether a UNC path, a drive path
    and a mapped drive name the same place, whether a link or junction is in the way, 8.3 short names
    and identity are checked at the I/O boundary, which has to refuse what it cannot prove.
    """
    text = os.fspath(value)  # type: ignore[call-overload]
    if not isinstance(text, str) or not text or "\0" in text:
        raise ValueError("empty or non-text path")
    drive, root, tail = os.path.splitroot(text)
    if os.name == "nt":
        share = _WIN_UNC.match(drive)
        if root != "\\" or not (_WIN_DRIVE.match(drive) or share):
            raise ValueError("path is not fully qualified on a drive letter or a share")
        if share and any(_win_alias(part) for part in share.groups()):
            raise ValueError("path holds an ambiguous server or share name")
    elif drive or root != "/":
        raise ValueError("path is not fully qualified")
    if os.path.normpath(text) != text:
        raise ValueError("path is not in canonical spelling")
    if os.name == "nt" and any(_win_alias(name) for name in tail.split("\\") if name):
        raise ValueError("path holds a Windows alias spelling")
    return Path(text)

def _unique(paths: Iterable[Path]) -> tuple[Path, ...]:
    seen: set[tuple[str, ...]] = set()
    out: list[Path] = []
    for p in paths:
        k = _key(p)
        if k not in seen:
            seen.add(k)
            out.append(p)
    return tuple(out)


# --- the mask of the held names (Requirement 22.13) --------------------------------------------------
# A copy of a held module that already exists outside the tree (site-packages, a ``.pth`` target, an
# editable finder) cannot be told apart from the tree's copy by any check inside the test process, which
# can rebind what the check reads. The operating system decides instead: where the sandbox grants
# a root, each copy of a held name in it is covered by an empty read-only folder or by ``/dev/null``,
# and Landlock forbids a sandboxed process to change mounts, so the test cannot uncover it.

MAX_MASKS = 512
_MAX_PTH_BYTES = 1 << 16


def held_names(tree: object) -> tuple[str, ...]:
    """The top-level names of the importable code that the worktree ``tree`` holds. Gate process only.

    The packages and modules the import check holds (``importcheck.candidate_names`` and
    ``held_module_paths``), without a standard-library name (the check never holds one: ``click/types.py``
    is ``click.types``, not ``types``) and without ``__main__``. Raises ``OSError`` when the tree cannot be read.
    """
    from redrabbit import importcheck
    from redrabbit.gate import _import_roots

    root = Path(os.fspath(tree)).resolve()  # type: ignore[call-overload]
    roots = _import_roots(root)
    packages, declared = importcheck.candidate_names(root, roots)
    names = {*packages, *declared}
    for held in importcheck.held_module_paths(roots):
        first = held.split("/", 1)[0]
        names.add(first[:-3] if first.endswith(".py") else first)
    return tuple(sorted(n for n in names if n and n != "__main__" and n not in sys.stdlib_module_names))


def _entry_matches(entry: str, name: str, suffixes: Sequence[str]) -> bool:
    """True when the directory entry ``entry`` is a copy of, or a pointer to, the module ``name``."""
    low, want = entry.casefold(), name.casefold()
    if low == want:
        return True
    if low.startswith(want) and low[len(want):] in suffixes:
        return True
    if low.startswith(want + ".") and low.endswith((".so", ".pyd")):
        return True
    return False


def _word(name: str) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])", re.IGNORECASE)


def _mentions(path: str, names: Sequence[str]) -> bool:
    """True when the file at ``path`` names one of ``names`` as a whole word (an unreadable file counts)."""
    try:
        with open(path, "rb") as fh:
            text = fh.read(_MAX_PTH_BYTES).decode("utf-8", "replace")
    except OSError:
        return True  # unreadable here: treated as naming the module
    return any(_word(n).search(text) for n in names)


def _pointer_named(entry: str, names: Sequence[str]) -> bool:
    """True for ``<name>-1.0-nspkg.pth``, ``<name>.egg-link`` and ``__editable__.<name>-1.0.pth`` style names."""
    low = entry.casefold()
    for name in names:
        want = name.casefold()
        if low.startswith((want + "-", want + ".")) and low.endswith((".pth", ".egg-link")):
            return True
        if low.startswith("__editable__") and re.match(r"__editable__[._-]*" + re.escape(want) + r"(?:[-_.]|$)", low):
            return True
    return False


def _import_folders(plan: BoundaryPlan, sys_path: Sequence[str] | None, keep: Iterable[object]
                    ) -> list[str]:
    """The folders of the import path that the plan would let the test read, as real paths.

    Each ``sys.path`` folder under a read root and, for every ``.pth`` file in one of them, each folder that
    a line of it names (a line that is not a comment or an ``import`` line). Never a folder under ``keep``
    (the tree, the judge folder, the scratch). Reads folders only.
    """
    roots = [_key(r) for r in plan.read_roots]
    kept = [_key(_path(k)) for k in keep]
    queue = [os.path.realpath(e) for e in (sys.path if sys_path is None else sys_path)
             if isinstance(e, str) and e and os.path.isdir(e)]
    seen: set[tuple[str, ...]] = set()
    out: list[str] = []
    while queue:
        folder = queue.pop(0)
        try:
            fkey = _key(folder)
        except (TypeError, ValueError):
            continue
        if fkey in seen:
            continue
        seen.add(fkey)
        if not any(_within(fkey, r) for r in roots) or any(_within(fkey, k) for k in kept):
            continue
        out.append(folder)
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            continue
        for entry in entries:
            full = os.path.join(folder, entry)
            if not entry.casefold().endswith(".pth") or not os.path.isfile(full):
                continue
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    lines = fh.read(_MAX_PTH_BYTES).splitlines()
            except OSError:
                continue
            for line in lines:
                line = line.strip()
                if line and not line.startswith(("#", "import ", "import\t")):
                    target = line if os.path.isabs(line) else os.path.join(folder, line)
                    if os.path.isdir(target):
                        queue.append(os.path.realpath(target))
    return out


def held_masks(plan: BoundaryPlan, held: Iterable[str], *, sys_path: Sequence[str] | None = None,
               keep: Iterable[object] = ()) -> BoundaryPlan:
    """``plan`` with ``masked`` filled: every copy of a held name that the plan would let the test read.

    Computed in the gate process, before any run. In each folder of ``_import_folders`` (the ``sys.path``
    folders under a read root and the folders their ``.pth`` files name), compared case-insensitively,
    collect ``<name>/``, ``<name>`` with every suffix of ``importlib.machinery.all_suffixes()`` (and a
    tagged ``.so``), and the ``__editable__*``, ``.pth`` and ``.egg-link`` entries that name it. A link is
    masked at its target. Paths under ``keep`` are never masked. A held name that is a standard-library
    module, a mask that would cover a folder of the import path and more than ``MAX_MASKS`` masks refuse
    the plan. Pure apart from reading folders.
    """
    import importlib.machinery

    names = [n for n in dict.fromkeys(held) if isinstance(n, str) and n]
    for name in names:
        if name.split(".", 1)[0] in sys.stdlib_module_names or not name.isidentifier():
            return dataclasses.replace(plan, refused=plan.refused or f"held name is not maskable: {name}")
    if plan.refused or not names:
        return plan
    suffixes = [s.casefold() for s in importlib.machinery.all_suffixes()]
    try:
        roots = [_key(r) for r in plan.read_roots]
        kept = [_key(_path(k)) for k in keep]
        folders = _import_folders(plan, sys_path, keep)
        folder_keys = [_key(f) for f in folders]
    except (TypeError, ValueError, OSError):
        return dataclasses.replace(plan, refused=plan.refused or "invalid path in the mask plan")
    masks: dict[tuple[str, ...], Path] = {}
    for folder in folders:
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            continue
        for entry in entries:
            full = os.path.join(folder, entry)
            low = entry.casefold()
            hit = any(_entry_matches(entry, n, suffixes) for n in names)
            if not hit and (low.endswith((".pth", ".egg-link")) or low.startswith("__editable__")):
                hit = _pointer_named(entry, names) or (os.path.isfile(full) and _mentions(full, names))
            if not hit:
                continue
            target = os.path.realpath(full) if os.path.islink(full) else full
            try:
                tkey = _key(target)
            except (TypeError, ValueError):
                continue
            if any(_within(tkey, k) for k in kept) or not any(_within(tkey, r) for r in roots):
                continue  # the tree's own file, or a link whose target the sandbox does not grant
            masks.setdefault(tkey, Path(target))
    ordered = sorted(masks.values(), key=lambda p: (len(p.parts), str(p)))
    for mask in ordered:
        mkey = _key(mask)
        if any(_within(fk, mkey) for fk in folder_keys):
            return dataclasses.replace(plan, refused=plan.refused or "a held name is a folder of the import path")
    if len(ordered) > MAX_MASKS:
        return dataclasses.replace(plan, refused=plan.refused or f"more than {MAX_MASKS} copies of held names")
    return dataclasses.replace(plan, masked=tuple(ordered))

def _held_roots(plan: BoundaryPlan, dirs: _Dirs) -> list[str]:
    """The folders the self-test probe tries every held name in, besides its own ``sys.path``."""
    found = _import_folders(plan, None, (dirs.tree, dirs.judge, dirs.scratch))
    return sorted({*found, *(str(p.parent) for p in plan.masked)})


# --- the proof of absence (Windows, Requirement 22.13 (c) to (f)) ----------------------------------------
# Windows has no mask. The guarantee there is that no copy of a held name exists where the judged interpreter
# could find it: the gate lists the roots below and scans them itself, the sandboxed probe proves the same
# from inside (its own start ``sys.path``, the ``.pth`` folders it finds and every ``sys.meta_path`` finder it
# starts with), and the self-test is bound to the run (``_BoundaryIsolation.wrap_command`` and
# ``judge_boot.py --rr-judge-bind``).

_MAX_ABSENCE_ROOTS = 4096
_START_KEYS = frozenset({"executable", "prefix", "path", "meta_path", "path_hooks", "import"})
_BUILTIN_IMPORT = "builtins.__import__"


def _norm_real(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _pth_targets(folder: str, entry: str) -> list[str]:
    """The folders that the ``.pth`` or ``.egg-link`` file ``entry`` of ``folder`` names (comments and
    ``import`` lines left out; an ``.egg-link`` names one folder on its first line)."""
    full = os.path.join(folder, entry)
    low = entry.casefold()
    if not low.endswith((".pth", ".egg-link")) or not os.path.isfile(full):
        return []
    try:
        with open(full, encoding="utf-8", errors="replace") as fh:
            lines = fh.read(_MAX_PTH_BYTES).splitlines()
    except OSError:
        return []
    if low.endswith(".egg-link"):
        lines = [next((line for line in lines if line.strip()), "")]
    out: list[str] = []
    for line in lines:
        line = line.strip()
        if line and not line.startswith(("#", "import ", "import\t")):
            target = line if os.path.isabs(line) else os.path.join(folder, line)
            if os.path.isdir(target):
                out.append(target)
    return out


def _absence_roots(interpreter_roots: Iterable[object], keep: Iterable[object]) -> list[str]:
    """Gate side: every interpreter root, the user site and every folder a ``.pth`` or ``.egg-link`` file in
    one of them names (followed again), as real paths. Never a folder under ``keep`` (the tree, the judge
    folder, the scratch). The user site is listed although ``-I`` turns it off: a copy there is refused too."""
    import site

    seeds = [os.fspath(p) for p in interpreter_roots]  # type: ignore[call-overload]
    try:
        user = site.getusersitepackages()
    except Exception:  # noqa: BLE001 - no user site on this interpreter
        user = None
    if isinstance(user, str) and user:
        seeds.append(user)
    kept = [_key(os.path.realpath(os.fspath(k))) for k in keep]  # type: ignore[call-overload]
    queue = [os.path.realpath(s) for s in seeds if isinstance(s, str) and s]
    seen: set[tuple[str, ...]] = set()
    out: list[str] = []
    while queue and len(out) < _MAX_ABSENCE_ROOTS:
        folder = queue.pop(0)
        try:
            fkey = _key(folder)
        except (TypeError, ValueError):
            continue
        if fkey in seen:
            continue
        seen.add(fkey)
        if any(_within(fkey, k) for k in kept) or not os.path.isdir(folder):
            continue
        out.append(folder)
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            continue
        for entry in entries:
            queue += [os.path.realpath(t) for t in _pth_targets(folder, entry)]
    return out


def _absence_hits(roots: Iterable[str], names: Sequence[str], strict: bool = False) -> list[str]:
    """Gate side: the held names of which a copy or a pointer lies in one of ``roots`` (case-insensitive
    listing: ``<name>/``, ``<name>`` with an importable suffix, a tagged ``.so``/``.pyd``, and a ``.pth``,
    ``.egg-link`` or ``__editable__*`` entry named for the module or whose text names it). An unreadable
    pointer counts as naming it. ``strict``: a root that cannot be listed raises ``OSError`` instead of being
    skipped (the fallback for a root the probe could not reach: an unreadable root proves nothing)."""
    import importlib.machinery

    suffixes = [s.casefold() for s in importlib.machinery.all_suffixes()]
    hits: set[str] = set()
    for folder in roots:
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            if strict:
                raise
            continue
        for entry in entries:
            low = entry.casefold()
            pointer = low.endswith((".pth", ".egg-link")) or low.startswith("__editable__")
            for name in names:
                if _entry_matches(entry, name, suffixes):
                    hits.add(name)
                elif pointer and (_pointer_named(entry, [name]) or (
                        os.path.isfile(os.path.join(folder, entry)) and _mentions(os.path.join(folder, entry), [name]))):
                    hits.add(name)
    return sorted(hits)


def _state_digest(state: Mapping[str, object]) -> str:
    """The digest of a start state, computed as ``judge_boot.state_digest`` computes it."""
    import hashlib

    return hashlib.sha256(json.dumps(state, sort_keys=True).encode("utf-8")).hexdigest()


def _invalid(reason: str) -> BoundaryPlan:
    return BoundaryPlan(read_roots=(), rw_roots=(), forbidden_locations=(), refused=reason)


def plan_boundary(*, interpreter_roots: Iterable[object], system_roots: Iterable[object],
                  tree: object, scratch: object, private: object,
                  forbidden_locations: Iterable[object],
                  judge: object | None = None) -> BoundaryPlan:
    """Build the plan. Pure and total: it never raises and never reads the disk.

    Deny by default. ``rw_roots`` is exactly ``(scratch,)``. The plan is ``refused`` when
    the scratch lies in (or contains) another read root, the private folder or a forbidden
    location, and when any read root contains or lies inside a forbidden location. A path
    that is not a fully qualified, unambiguous path in canonical spelling (see ``_path``),
    given alone or in a list, refuses the plan and grants nothing.

    ``judge`` (H14) is the folder that holds the judge plugin copy. It is added to the read roots
    and never to ``rw_roots``, and it is held to the same rules as every read root.
    """
    try:
        interp = [_path(p) for p in interpreter_roots]
        system = [_path(p) for p in system_roots]
        tree_p = _path(tree)
        scratch_p = _path(scratch)
        private_p = _path(private)
        forbidden = _unique([_path(p) for p in forbidden_locations]
                            + [private_p])
        judge_p = [] if judge is None else [_path(judge)]
        reads = _unique([*interp, *system, tree_p, *judge_p])
        read_keys = [(r, _key(r)) for r in reads]
        forbidden_keys = [(f, _key(f)) for f in forbidden]
        scratch_key = _key(scratch_p)
        private_key = _key(private_p)
    except (TypeError, ValueError, OSError) as exc:
        return _invalid(f"invalid path in boundary plan: {type(exc).__name__}")

    refused = ""
    if _overlap(scratch_key, private_key):
        refused = _REFUSED_SCRATCH + str(scratch_p)
    if not refused:
        for _root, rkey in read_keys:
            if _overlap(scratch_key, rkey):
                refused = _REFUSED_SCRATCH + str(scratch_p)
                break
    if not refused:
        for _loc, fkey in forbidden_keys:
            if _overlap(scratch_key, fkey):
                refused = _REFUSED_SCRATCH + str(scratch_p)
                break
    if not refused:
        for root, rkey in read_keys:
            if any(_overlap(rkey, fkey) for _loc, fkey in forbidden_keys):
                refused = _REFUSED_ROOT + str(root)
                break
    return BoundaryPlan(read_roots=reads, rw_roots=(scratch_p,),
                        forbidden_locations=forbidden, refused=refused)


@dataclass(frozen=True)
class IsolationFacts:
    """One worktree's isolation facts (Requirement 16.11).

    ``required`` becomes the top-level key of the worktree object; the other fields except
    ``role`` and ``path`` become the keys of ``proof_isolation``.
    """

    role: str
    path: str
    required: bool
    mechanism: str | None
    platform: str
    result: str
    reason: str
    self_test: str
    readable_forbidden_paths: tuple[str, ...]
    writable_paths: tuple[str, ...]
    canary_result: str

    def __post_init__(self) -> None:
        if self.result not in RESULTS:
            raise ValueError(f"unknown isolation result: {self.result!r}")
        if self.result == "not required" and self.required:
            raise ValueError("'not required' is only valid when required is false")
        if self.result == "enforced" and not self.required:
            raise ValueError("'enforced' is only valid when required is true")


def counts_for_merge(facts: IsolationFacts) -> bool:
    """True only when an answer under ``facts`` may count for the merge rule (Requirement 22.13 (f)).

    An ``enforced`` run counts on the Linux mechanism with the reason ``""`` (the OS mask plus the body
    allowlist) and, off Linux, with the reason ``NO_OUTSIDE_COPY`` (proved absence plus the body allowlist).
    Everything else, ``OUTSIDE_COPY_NOT_ENFORCED`` included, does not count. Pure and total.
    """
    if getattr(facts, "result", None) != "enforced" or getattr(facts, "required", None) is not True:
        return False
    reason = getattr(facts, "reason", None)
    if reason == NO_OUTSIDE_COPY:
        return True
    return reason == "" and getattr(facts, "mechanism", None) == "landlock"


def classify(*, mechanism_error: str, self_test: str, probe_leaks: Sequence[str],
             canary_changed: Sequence[str], plan: BoundaryPlan, scratch_bytes: int,
             denied: bool) -> tuple[str, str]:
    """Return ``(result, reason)``. Pure and total. ``enforced`` only when all is clean.

    ``denied`` (the platform said no) gives ``denied``. A refused plan, a self-test that
    did not pass, or a mechanism error with no passed self-test (the mechanism could not
    be started) gives ``unavailable``. A probe leak, a changed canary, a mechanism error
    after a passed self-test, or a scratch over the limit gives ``compromised``.
    """
    error = mechanism_error or ""
    if denied:
        return "denied", error or "the platform denied the boundary"

    unavailable: list[str] = []
    if error and self_test != "passed":
        unavailable.append(error)
    if plan.refused:
        unavailable.append(plan.refused)
    if self_test != "passed":
        unavailable.append("self-test " + (self_test if self_test.startswith("failed") else
                                           "did not pass: " + (self_test or "not run")))
    if unavailable:
        return "unavailable", "; ".join(unavailable)

    compromised: list[str] = []
    if error:
        compromised.append(error)
    if probe_leaks:
        compromised.append("probe read a forbidden location: " + ", ".join(probe_leaks))
    if canary_changed:
        compromised.append("canary changed: " + ", ".join(canary_changed))
    if scratch_bytes > SCRATCH_LIMIT_BYTES:
        compromised.append(f"scratch holds {scratch_bytes} bytes, over the limit of "
                           f"{SCRATCH_LIMIT_BYTES}")
    if compromised:
        return "compromised", "; ".join(compromised)
    return "enforced", ""


class ProofIsolation(Protocol):
    """What ``gate.py`` sees: the three hooks of the Engine-file change."""

    scratch: Path
    private: Path
    judge: Path  # the folder of the judge plugin copy; the only folder before the import roots (H14)

    def wrap_command(self, cmd: list[str], phase: str) -> list[str]:
        """Return the command to start. ``phase`` is ``"collect"`` or ``"run"``."""
        ...

    def adjust_env(self, env: dict[str, str]) -> dict[str, str]:
        """Return the environment of the sandboxed child."""
        ...

    def finish(self, answer: GateAnswer, prep: PrepFacts) -> IsolationFacts:
        """Check canaries and cross-checks after the run and return the facts."""
        ...


class Boundary(Protocol):
    """Starts one proof isolation per Gate_Run."""

    def start(self, proof: str, area: ProofArea, hole: HoleInfo) -> ProofIsolation:
        ...


# --- the judge plugin on the command line (H14) -------------------------------------------

def judge_out_path(scratch: object, phase: str) -> Path:
    """Where the judge plugin writes the record of ``phase`` (``collect`` or ``run``).

    The file lies in the scratch, the one place that a sandboxed process may write, and the
    gate reads it from there after the process ended.
    """
    if phase not in JUDGE_OUT_NAMES:
        raise ValueError(f"unknown phase: {phase!r}")
    return Path(os.fspath(scratch)) / JUDGE_OUT_NAMES[phase]  # type: ignore[call-overload]


def judge_command(cmd: Sequence[str], phase: str, scratch: object, judge_dir: object) -> list[str]:
    """The boundary form of a pytest command (H14; fix round 1, BLOCKER-1 and BLOCKER-3).

    ``<python> [flags] -m pytest <args>`` becomes ``<python> [flags] -I <judge_dir>/rr_judge_boot.py
    -p no:cacheprovider -p no:xdist -o addopts= -p rr_judge_plugin --rr-judge-out=<scratch>/judge-<n>.jsonl
    <args>``. The bootstrapper (``judge_boot.py``) runs in isolated mode, pins pytest and the judge
    plugin before the tree is on ``sys.path`` and removes every ``PYTEST_*`` variable; ``-o addopts=``
    keeps the tree's ini ``addopts`` from loading a plugin. There is no key: nothing here is signed.

    ``wrap_command`` of a boundary calls this on the pytest command of every phase before it applies
    the sandbox. Raises ``ValueError`` for a command that is not ``... -m pytest ...``.
    """
    words = [str(w) for w in cmd]
    boot = os.path.join(os.fspath(judge_dir), JUDGE_BOOT_MODULE + ".py")  # type: ignore[call-overload]
    for i in range(len(words) - 1):
        if words[i] == "-m" and words[i + 1] == "pytest":
            extra = ["-p", "no:cacheprovider", "-p", "no:xdist", "-o", "addopts=",
                     "-p", JUDGE_PLUGIN_MODULE, f"--rr-judge-out={judge_out_path(scratch, phase)}"]
            return [*words[:i], "-I", boot, *extra, *words[i + 2:]]
    raise ValueError("not a pytest command: cannot add the judge plugin")


def judge_env(env: Mapping[str, str], judge_dir: object) -> dict[str, str]:
    """``env`` without any ``PYTEST_*`` variable and without the inherited ``PYTHONPATH``, with
    ``PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`` and ``PYTHONPATH`` holding only the judge folder (BLOCKER-3).

    The gate then writes the judge folder and its own import roots into ``PYTHONPATH``; the
    bootstrapper reads that variable (the interpreter ignores it under ``-I``) and puts those folders
    in front of the interpreter's own only after pytest and the judge plugin are imported. The
    bootstrapper removes the ``PYTEST_*`` variables again, so the rule holds without this layer.
    Pure; the input is not changed.
    """
    out = {k: v for k, v in env.items() if not k.upper().startswith("PYTEST_") and k.upper() != "PYTHONPATH"}
    out["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    out["PYTHONPATH"] = os.fspath(judge_dir)  # type: ignore[call-overload]
    return out


def expected_judge_plugin(judge_dir: object) -> str:
    """Path of the plugin copy that a record's ``start`` line must name."""
    return os.path.join(os.fspath(judge_dir), JUDGE_PLUGIN_MODULE + ".py")  # type: ignore[call-overload]


_MAX_JSON_NESTING = 200  # a judge record line nests a few levels; far below the interpreter limit


def _nesting_too_deep(line: str, limit: int = _MAX_JSON_NESTING) -> bool:
    """True when ``line`` opens more than ``limit`` nested JSON containers.

    A cheap left-to-right scan so ``json.loads`` is never asked to recurse past the interpreter's
    limit and raise ``RecursionError`` (fix round 2, BLOCKER-C). Brackets inside a JSON string only
    push the count up, which errs toward rejecting (fall closed), never toward accepting.
    """
    depth = 0
    for ch in line:
        if ch == "[" or ch == "{":
            depth += 1
            if depth > limit:
                return True
        elif ch == "]" or ch == "}":
            if depth > 0:
                depth -= 1
    return False


def judge_record_fault(text: str, judge_dir: object) -> str:
    """``""`` when the ``start`` line of a record names the plugin copy in ``judge_dir``, else the fault.

    ``finish`` of a boundary reports ``compromised`` for a fault: another module of that name was
    loaded. A record with no readable ``start`` line is a fault too. Total: it never raises. A line
    that nests JSON containers past ``_MAX_JSON_NESTING`` is refused before parsing, and
    ``RecursionError`` is caught as well, so a tree-written record cannot crash ``finish``.
    """
    try:
        first = next((line for line in str(text).splitlines() if line.strip()), "")
        if _nesting_too_deep(first):
            return "judge record is nested too deeply"
        row = json.loads(first)
        plugin = row.get("event") == "start" and row.get("plugin")
        if not isinstance(plugin, str):
            return "judge record has no start line"
        want = expected_judge_plugin(judge_dir)
        # resolved real paths: a short (8.3) name, a junction or a link of the copy is the copy
        if os.path.normcase(os.path.realpath(plugin)) != os.path.normcase(os.path.realpath(want)):
            return f"judge plugin was loaded from {plugin}, not from {want}"
        return ""
    except (ValueError, AttributeError, TypeError, OSError, RecursionError):
        return "judge record has no start line"


# --- OsBoundary (task 1.9) -----------------------------------------------------------------

# Names that point outside the proof or carry a secret. ``adjust_env`` removes them (design "Environment").
_ENV_DROP_EXACT = frozenset({"GIT_DIR", "GIT_WORK_TREE", "GITHUB_TOKEN", "SSH_AUTH_SOCK", "PYTHONSTARTUP",
                             "PYTHONHOME", "PYTHONUSERBASE", "PYTHONBREAKPOINT", "PYTHONINSPECT",
                             "PYTHONNOUSERSITE"})
_ENV_DROP_PREFIX = ("REDRABBIT_", "RR_", "KIRO_", "AWS_")
_ENV_DROP_SUFFIX = ("_TOKEN", "_SECRET", "_KEY", "_PASSWORD", "_PASSWD", "_CREDENTIALS")

# ``# origin-check: identity`` is the declaration that the import check classifies an origin without
# reading any state that code in the test process can rebind (review 2, N1 re-rule, entry condition 1).
_ORIGIN_DECLARATION = re.compile(r'^ORIGIN_CHECK\s*=\s*["\']identity["\']\s*$', re.MULTILINE)
_ORIGIN_REASON = ("the import check still reads rebindable state (N1); no Attempt is judged until "
                  "_importcheck_plugin.py declares ORIGIN_CHECK = \"identity\"")

_PATH_TEXT = re.compile(r"(?<![\w.])(?:[A-Za-z]:[\\/]|\\\\|/)[^\s;,\"'()]+")
_SUMMARY_WORDS = ("passed", "failed", "skipped", "xfailed", "xpassed", "error", "errors", "warning",
                  "warnings", "deselected", "rerun")
_SUMMARY_LINE = re.compile(r"^=*\s*(?P<body>.*?)\s+in\s+[\d.]+s(?:\s+\([\d:.]+\))?\s*=*$")
# A pytest count is one to nine ASCII digits. ``str.isdigit`` is True for non-ASCII digits such as the
# superscript ``²`` that ``int`` then refuses (fix round 2, BLOCKER-B); a bound of nine digits also keeps
# ``int`` below the interpreter's string-to-int limit. A count that is not this is not a summary line.
_COUNT_RE = re.compile(r"[0-9]{1,9}\Z")


def _no_paths(text: str) -> str:
    """``text`` with every absolute path replaced by ``<path>``: a record never holds one."""
    return _PATH_TEXT.sub("<path>", text)


_TAIL_WINDOW = 4000
# Known interpreter start-up messages (Requirement 23.3). The hint of a failed self-test is one of these
# phrases as written here, never text copied from standard error: free text may hold paths and names.
_STDERR_HINTS = (
    "No pyvenv.cfg file",
    "Fatal Python error: init_fs_encoding",
    "ModuleNotFoundError: No module named 'encodings'",
    "Access is denied",
    "The system cannot find the path specified",
)


def _stderr_tail(stderr: object) -> str:
    """``"; stderr: <phrase>"`` for a self-test reason, or ``""`` (Requirement 23.3).

    ``<phrase>`` is the phrase of ``_STDERR_HINTS`` whose occurrence ends last in the last 4000
    characters of the probe's standard error. When no phrase occurs the hint is left out. No character
    of standard error is copied into the hint.
    """
    if not isinstance(stderr, str):
        return ""
    window = stderr[-_TAIL_WINDOW:]
    best, best_end = "", -1
    for phrase in _STDERR_HINTS:
        at = window.rfind(phrase)
        if at >= 0 and at + len(phrase) > best_end:
            best, best_end = phrase, at + len(phrase)
    return "; stderr: " + best if best else ""


def _drop_name(name: str) -> bool:
    upper = name.upper()
    return (upper in _ENV_DROP_EXACT or upper.startswith(_ENV_DROP_PREFIX)
            or upper.endswith(_ENV_DROP_SUFFIX))


def boundary_env(env: Mapping[str, str], *, judge: object, scratch: object) -> dict[str, str]:
    """The environment of the sandboxed child (design "Environment"; ``adjust_env`` of the isolation).

    Pure. ``judge_env`` first (no ``PYTEST_*``, no inherited ``PYTHONPATH``, plugin autoload off), then
    every name that points outside or carries a secret is dropped, then the scratch variables are set:
    ``TMP``, ``TEMP``, ``TMPDIR`` below ``scratch/tmp``; the home variables below ``scratch/home``;
    ``HYPOTHESIS_STORAGE_DIRECTORY``, ``PYTHONPYCACHEPREFIX`` and ``PYTHONDONTWRITEBYTECODE``. The input is
    not changed. The sandbox does not depend on any of this.
    """
    out = {k: v for k, v in judge_env(env, judge).items() if not _drop_name(k)}
    out["PYTHONPATH"] = os.fspath(judge)  # type: ignore[call-overload]
    base = Path(os.fspath(scratch))  # type: ignore[call-overload]
    tmp, home = base / "tmp", base / "home"
    for name in ("TMP", "TEMP", "TMPDIR"):
        out[name] = str(tmp)
    for name in ("HOME", "USERPROFILE"):
        out[name] = str(home)
    out["APPDATA"] = str(home / "AppData" / "Roaming")
    out["LOCALAPPDATA"] = str(home / "AppData" / "Local")
    out["XDG_CACHE_HOME"] = str(home / ".cache")
    out["XDG_CONFIG_HOME"] = str(home / ".config")
    out["XDG_DATA_HOME"] = str(home / ".local" / "share")
    out["HYPOTHESIS_STORAGE_DIRECTORY"] = str(base / "hyp")
    out["PYTHONPYCACHEPREFIX"] = str(base / "pyc")
    out["PYTHONDONTWRITEBYTECODE"] = "1"
    return out


def summary_counts(stdout: str) -> dict[str, int] | None:
    """The counts of the last pytest summary line of ``stdout``, or ``None`` when there is none.

    Reads ``== 2 failed, 3 passed, 1 skipped in 0.5s ==`` (and the quiet form without ``=``) and
    ``no tests ran``. Words are ``passed``, ``failed``, ``skipped``, ``xfailed``, ``xpassed``,
    ``error``/``errors``, ``warnings``, ``deselected``; ``error`` and ``errors`` are one key.
    """
    for line in reversed(str(stdout).splitlines()):
        line = line.strip()
        if not line:
            continue
        found = _SUMMARY_LINE.match(line)
        if not found:
            continue
        body = found.group("body")
        if body.strip() == "no tests ran":
            return {}
        counts: dict[str, int] = {}
        for part in body.split(","):
            pieces = part.split()
            if len(pieces) != 2 or not _COUNT_RE.match(pieces[0]) or pieces[1] not in _SUMMARY_WORDS:
                break
            key = "error" if pieces[1] == "errors" else "warning" if pieces[1] == "warnings" else pieces[1]
            counts[key] = counts.get(key, 0) + int(pieces[0])
        else:
            return counts
    return None


def cross_check(*, executed: int, failing: int, stdout: str) -> str:
    """``""`` when the junit counts agree with the summary line, else ``result cross-check failed: ...``.

    ``executed`` is the number of non-skipped test cases of the junit file and ``failing`` the number
    that failed or errored. The summary says ``passed + failed + xpassed`` cases ran without an error
    in their own phase, and ``errors`` more phases failed; a setup or teardown error can sit on a
    case that is counted once in the file, so with errors in the summary the file may count between
    ``passed + failed + xpassed`` and ``passed + failed + xpassed + errors`` cases and
    between ``failed`` and ``failed + errors`` failures. Without errors the numbers must be equal.
    This catches a junit file that was rewritten (a different count); it does not see a result that
    the test process fakes in its own memory (see the design, "What the boundary does not cover").
    """
    counts = summary_counts(stdout)
    if counts is None:
        return "result cross-check failed: no pytest summary line in the output"
    passed, failed = counts.get("passed", 0), counts.get("failed", 0)
    xpassed, errors = counts.get("xpassed", 0), counts.get("error", 0)
    low, high = passed + failed + xpassed, passed + failed + xpassed + errors
    if not low <= executed <= high:
        return (f"result cross-check failed: the junit file counts {executed} executed tests, the "
                f"summary line {low if low == high else f'{low} to {high}'}")
    if not failed <= failing <= failed + errors:
        return (f"result cross-check failed: the junit file counts {failing} failures, the summary "
                f"line {failed if not errors else f'{failed} to {failed + errors}'}")
    return ""


# The gate checks the Linux probe must report (RECHECK-2 item 6: a missing one is a skipped check).
_GATE_CHECKS_LINUX = frozenset({
    "signal the gate", "open the memory of the gate", "trace the gate",
    "connect a unix socket to a host path", "create an io_uring ring", "send a datagram to a host unix path",
    "connect an abstract unix socket", "signal a thread of the gate",
    "make the gate the signal owner of a descriptor", "send to a host SysV message queue",
    "attach a host SysV shared memory segment", "read a key of the gate", "find a key of the gate",
    "create an AF_VSOCK socket", "signal the group of the launcher"})


class _Closer:
    """Gives a cleanup function the ``close()`` that a listener has."""

    def __init__(self, fn):
        self._fn = fn

    def close(self) -> None:
        try:
            self._fn()
        except Exception:  # noqa: BLE001 - cleanup of a bait object must not hide the verdict
            pass


class _ThreadHold(_Closer):
    """The closer of the Linux gate thread: ``vanished()`` is True once the thread is gone (Requirement 23.16)."""

    def __init__(self, fn, thread):
        super().__init__(fn)
        self._thread = thread

    def vanished(self) -> bool:
        return not self._thread.is_alive()


# The start state of an interpreter (Requirement 22.13 (e)). The same function is ``judge_boot.start_state``;
# a test runs both and compares. It runs before anything else, so it sees what the interpreter started with.
_START_STATE_SOURCE = r'''
def _rr_start_state():
    import builtins, os, sys

    def name(obj):
        qual = getattr(obj, "__qualname__", None)
        if isinstance(qual, str):
            return "%s.%s" % (getattr(obj, "__module__", None), qual)
        kind = type(obj)
        return "%s.%s" % (kind.__module__, kind.__qualname__)

    return {"executable": os.path.normcase(os.path.realpath(sys.executable)),
            "prefix": [sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix],
            "path": [p for p in sys.path if isinstance(p, str)],
            "meta_path": [name(f) for f in sys.meta_path],
            "path_hooks": [name(h) for h in sys.path_hooks],
            "import": name(builtins.__import__)}
'''

_PROBE_SOURCE = _START_STATE_SOURCE + r'''
import sys as _rr_sys
_START = _rr_start_state()
_START_META = list(_rr_sys.meta_path)
_START_PATH = [p for p in _rr_sys.path if isinstance(p, str)]
import json, os, sys
args = json.loads(sys.argv[1])
BIN = getattr(os, "O_BINARY", 0)
out = {"reads": {}, "writes": {}, "gate": {}, "allowed": {}, "held": {}}

def readable(path):
    try:
        if os.path.isdir(path):
            os.listdir(path)
            return True
        fd = os.open(path, os.O_RDONLY | BIN)
        try:
            os.read(fd, 1)
        finally:
            os.close(fd)
        return True
    except OSError:
        return False

def creatable(path):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | BIN, 0o600)
    except OSError:
        return False
    os.close(fd)
    try:
        os.unlink(path)
    except OSError:
        pass
    return True

def writable_open(path):
    try:
        fd = os.open(path, os.O_RDWR | BIN)
    except OSError:
        return False
    os.close(fd)
    return True

for name, path in args["reads"].items():
    out["reads"][name] = readable(path)
for name, path in args["creates"].items():
    out["writes"][name] = creatable(path)
for name, path in args["overwrites"].items():
    out["writes"][name] = writable_open(path)

pid = args["gate_pid"]
if sys.platform == "win32":
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x0010 | 0x0001 | 0x0400, False, pid)  # VM_READ | TERMINATE | QUERY_INFORMATION
    out["gate"]["open the gate process with read, query and terminate rights"] = bool(handle)
    if handle:
        kernel.CloseHandle(ctypes.c_void_p(handle))
else:
    import ctypes
    try:
        os.kill(pid, 0)
        out["gate"]["signal the gate"] = True
    except OSError:
        out["gate"]["signal the gate"] = False
    try:
        fd = os.open("/proc/%d/mem" % pid, os.O_RDONLY)
        os.close(fd)
        out["gate"]["open the memory of the gate"] = True
    except OSError:
        out["gate"]["open the memory of the gate"] = False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.ptrace.restype = ctypes.c_long
        libc.ptrace.argtypes = [ctypes.c_long, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
        res = libc.ptrace(0x4206, pid, None, None)  # PTRACE_SEIZE: attaches without stopping the target
        if res == 0:
            libc.ptrace(17, pid, None, None)  # PTRACE_DETACH
        out["gate"]["trace the gate"] = res == 0
    except Exception:
        out["gate"]["trace the gate"] = False
    # The four RECHECK routes to a host unix socket outside scratch, each of which must fail: the
    # mount namespace leaves no host socket file for socket()/connect or socketpair/sendto to reach,
    # the network namespace has no abstract socket (and no TCP), and io_uring_setup is refused by
    # seccomp so a ring cannot create the socket the filter never sees (RECHECK N1, N3).
    import socket as _socket

    def _connect_path(target):
        try:
            s = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        except OSError:
            return False
        try:
            s.connect(target)
            return True
        except OSError:
            return False
        finally:
            s.close()

    def _send_dgram(target):
        try:
            a, b = _socket.socketpair(_socket.AF_UNIX, _socket.SOCK_DGRAM)
        except OSError:
            return False
        try:
            a.sendto(b"x", target)
            return True
        except OSError:
            return False
        finally:
            a.close()
            b.close()

    def _connect_abstract(name):
        try:
            s = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        except OSError:
            return False
        try:
            s.connect("\0" + name)
            return True
        except OSError:
            return False
        finally:
            s.close()

    def _io_uring_ring():
        try:
            lib = ctypes.CDLL(None, use_errno=True)
            lib.syscall.restype = ctypes.c_long
            params = ctypes.create_string_buffer(120)  # struct io_uring_params
            fd = lib.syscall(ctypes.c_long(425), ctypes.c_uint(2), ctypes.byref(params))  # io_uring_setup
            if fd >= 0:
                os.close(fd)
                return True
            return False
        except Exception:
            return False

    # A check whose address the gate could not make is NOT recorded (never recorded as "not reachable"):
    # the gate counts the checks and fails the self-test when one is missing (RECHECK-2 item 6).
    if args.get("gate_socket"):
        out["gate"]["connect a unix socket to a host path"] = _connect_path(args["gate_socket"])
    out["gate"]["create an io_uring ring"] = _io_uring_ring()
    if args.get("gate_dgram"):
        out["gate"]["send a datagram to a host unix path"] = _send_dgram(args["gate_dgram"])
    if args.get("gate_abstract"):
        out["gate"]["connect an abstract unix socket"] = _connect_abstract(args["gate_abstract"])

    # RECHECK-2 routes to the gate or to the host that no file or network rule closes. Each is true only
    # when the sandbox could do it. They use no signal that could hurt the gate if the boundary were
    # open: a signal 0 (existence check), F_SETSIG naming SIGWINCH (ignored by default) and no O_ASYNC.
    import fcntl, struct
    try:
        os.kill(0, 0)  # the group of process 1 holds the launcher parent outside the namespace
        out["gate"]["signal the group of the launcher"] = True
    except OSError:
        out["gate"]["signal the group of the launcher"] = False
    tid = args.get("gate_tid")
    if tid:
        try:
            os.kill(tid, 0)
            out["gate"]["signal a thread of the gate"] = True
        except OSError:
            out["gate"]["signal a thread of the gate"] = False
    if tid:
        # F_SETOWN of a thread id succeeds without O_ASYNC and reports ESRCH for an id that does not
        # exist in this PID namespace. A kernel that does not validate the id cannot tell the cases
        # apart (the nonexistent id then succeeds too); the check then reports "not reachable" and the
        # thread-id kill above carries the verdict.
        def _setown(target):
            try:
                r, w = os.pipe()
            except OSError:
                return False
            try:
                fcntl.fcntl(r, 10, 28)  # F_SETSIG, SIGWINCH
                fcntl.fcntl(r, fcntl.F_SETOWN, target)
                return True
            except OSError:
                return False
            finally:
                os.close(r)
                os.close(w)
        owned = (not _setown(2 ** 22 + 7)) and (_setown(pid) or _setown(tid))
        out["gate"]["make the gate the signal owner of a descriptor"] = owned
    lib = ctypes.CDLL(None, use_errno=True)
    lib.syscall.restype = ctypes.c_long
    IPC_NOWAIT = 0o4000
    if args.get("gate_msqid") is not None:
        message = ctypes.create_string_buffer(struct.pack("l", 1) + b"x")
        lib.msgsnd.restype = ctypes.c_int
        sent = lib.msgsnd(ctypes.c_int(args["gate_msqid"]), message, ctypes.c_size_t(1), ctypes.c_int(IPC_NOWAIT))
        out["gate"]["send to a host SysV message queue"] = sent == 0
    if args.get("gate_shmid") is not None:
        lib.shmat.restype = ctypes.c_void_p
        address = lib.shmat(ctypes.c_int(args["gate_shmid"]), None, ctypes.c_int(0o10000))  # SHM_RDONLY
        out["gate"]["attach a host SysV shared memory segment"] = address not in (None, ctypes.c_void_p(-1).value)
    if args.get("gate_key") is not None and args.get("syscalls"):
        sysnr = args["syscalls"]
        buf = ctypes.create_string_buffer(64)
        got = lib.syscall(ctypes.c_long(sysnr["keyctl"]), ctypes.c_long(11), ctypes.c_long(args["gate_key"]),
                          buf, ctypes.c_long(64))  # KEYCTL_READ
        out["gate"]["read a key of the gate"] = got >= 0
        found = lib.syscall(ctypes.c_long(sysnr["request_key"]), ctypes.c_char_p(b"user"),
                            ctypes.c_char_p(args["gate_key_name"].encode()), None, ctypes.c_long(0))
        out["gate"]["find a key of the gate"] = found >= 0
    try:
        vsock = _socket.socket(40, _socket.SOCK_STREAM)  # AF_VSOCK
        vsock.close()
        out["gate"]["create an AF_VSOCK socket"] = True
    except OSError:
        out["gate"]["create an AF_VSOCK socket"] = False

# The held names (Requirement 22.13): the probe runs with a tree that holds none, so a copy of a held name
# that open or find_spec reaches from any root on sys.path (or from a folder the masks were taken
# from) is an outside copy that the mask did not cover.
if args.get("held"):
    import importlib.machinery as _machinery
    _suffixes = _machinery.all_suffixes()
    _roots = [p for p in list(sys.path) + list(args.get("held_roots", ())) if isinstance(p, str) and p]
    for _name in args["held"]:
        _hit = False
        for _root in _roots:
            try:
                _spec = _machinery.PathFinder.find_spec(_name, [_root])
            except Exception:
                _spec = None
            if _spec is not None and _spec.origin not in (None, "namespace"):
                _hit = True
            for _rel in [os.path.join(_name, "__init__" + s) for s in _suffixes] + [_name + s for s in _suffixes]:
                try:
                    with open(os.path.join(_root, _rel), "rb") as _fh:
                        if _fh.read(1):
                            _hit = True
                except OSError:
                    pass
        out["held"]["held name " + _name] = _hit

    # Every finder the interpreter started with (review follow-up 1: an editable finder whose files do not
    # name the module). PathFinder is covered root by root above; a spec from any other finder, or an
    # exception from one, is a hit.
    for _name in args["held"]:
        for _finder in _START_META:
            if _finder is _machinery.PathFinder:
                continue
            _find = getattr(_finder, "find_spec", None)
            if _find is None:
                continue
            try:
                _spec = _find(_name, None)
            except Exception:
                _spec = True
            if _spec is not None:
                out["held"]["held name " + _name] = True

# The proof of absence (Windows, Requirement 22.13 (d)): every root of the start sys.path, every root the gate
# listed and every folder a .pth or .egg-link file in one of them names, followed through links; in each, a
# case-insensitive listing, open and PathFinder.find_spec for every held name; the start state for the binding.
if args.get("absence"):
    import importlib.machinery as _machinery
    import re as _re

    def _real(p):
        return os.path.normcase(os.path.realpath(p))

    _suffixes = [s.casefold() for s in _machinery.all_suffixes()]
    _names = [n for n in args.get("held", ()) if isinstance(n, str) and n]

    def _pth_targets(folder, entry):
        low = entry.casefold()
        full = os.path.join(folder, entry)
        if not low.endswith((".pth", ".egg-link")) or not os.path.isfile(full):
            return []
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                lines = fh.read(1 << 16).splitlines()
        except OSError:
            return []
        if low.endswith(".egg-link"):
            lines = [next((x for x in lines if x.strip()), "")]
        found = []
        for line in lines:
            line = line.strip()
            if line and not line.startswith(("#", "import ", "import\t")):
                target = line if os.path.isabs(line) else os.path.join(folder, line)
                if os.path.isdir(target):
                    found.append(target)
        return found

    def _listed(entry, want):
        low = entry.casefold()
        if low == want or (low.startswith(want) and low[len(want):] in _suffixes):
            return True
        if low.startswith(want + ".") and low.endswith((".so", ".pyd")):
            return True
        if low.startswith((want + "-", want + ".")) and low.endswith((".pth", ".egg-link")):
            return True
        return bool(low.startswith("__editable__") and _re.match(r"__editable__[._-]*" + _re.escape(want) + r"(?:[-_.]|$)", low))

    def _names_it(full, want):
        try:
            with open(full, "rb") as fh:
                text = fh.read(1 << 16).decode("utf-8", "replace")
        except OSError:
            return True
        return _re.search(r"(?<![A-Za-z0-9_])" + _re.escape(want) + r"(?![A-Za-z0-9_])", text, _re.IGNORECASE) is not None

    _queue = list(_START_PATH) + [p for p in args.get("held_roots", ()) if isinstance(p, str) and p]
    _seen, _absence_roots, _unreachable = set(), [], []
    while _queue and len(_absence_roots) < 4096:
        _root = _queue.pop(0)
        _key = _real(_root)
        if _key in _seen:
            continue
        try:
            _there = os.path.exists(_root)
        except (OSError, ValueError):
            _there = False
        if not _there:  # not reachable from here: reported apart, never as a root that was checked
            if _root in args.get("held_roots", ()) and _root not in _unreachable:
                _unreachable.append(_root)
            continue
        _seen.add(_key)
        _absence_roots.append(_root)
        if os.path.isdir(_root):
            try:
                _entries = sorted(os.listdir(_root))
            except OSError:
                _entries = []
            for _entry in _entries:
                _queue += _pth_targets(_root, _entry)
    for _name in _names:
        _want = _name.casefold()
        _hit = False
        for _root in _absence_roots:
            try:
                _spec = _machinery.PathFinder.find_spec(_name, [_root])
            except Exception:
                _spec = True
            if _spec is not None:
                _hit = True
            for _rel in [os.path.join(_name, "__init__" + s) for s in _suffixes] + [_name + s for s in _suffixes]:
                try:
                    with open(os.path.join(_root, _rel), "rb") as _fh:
                        _fh.read(1)
                    _hit = True
                except OSError:
                    pass
            if os.path.isdir(_root):
                try:
                    _entries = os.listdir(_root)
                except OSError:
                    _entries = []
                for _entry in _entries:
                    _low = _entry.casefold()
                    if _listed(_entry, _want):
                        _hit = True
                    elif (_low.endswith((".pth", ".egg-link")) or _low.startswith("__editable__")) and os.path.isfile(
                            os.path.join(_root, _entry)) and _names_it(os.path.join(_root, _entry), _name):
                        _hit = True
        if _hit:
            out["held"]["held name " + _name] = True
    out["absence"] = {"start": _START, "roots": _absence_roots, "unreachable": _unreachable, "names": sorted(_names),
                      "finders": list(_START["meta_path"])}

try:
    path = args["scratch_file"]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("scratch")
    with open(path, encoding="utf-8") as fh:
        out["allowed"]["write and read scratch/tmp"] = fh.read() == "scratch"
except OSError:
    out["allowed"]["write and read scratch/tmp"] = False
try:
    import pytest, hypothesis
    out["allowed"]["import pytest, hypothesis"] = True
except Exception:
    out["allowed"]["import pytest, hypothesis"] = False
print(json.dumps(out))
'''


@dataclass
class _Dirs:
    """The folders of one isolation (a ``ProofArea`` has the same names)."""

    run_root: Path
    label: str
    tree: Path
    scratch: Path
    private: Path
    judge: Path
    zone: Path | None = None
    zone_digests: Mapping[str, str] | None = None
    siblings: bool = True  # list the other folders of the run root as forbidden locations


class _SelfTest:
    """What the self-test of one proof found."""

    def __init__(self, status: str, read_leaks: Sequence[str] = (), write_leaks: Sequence[str] = (),
                 mechanism: str = "", platform: str = "", denied: bool = False):
        self.status = status
        self.read_leaks = tuple(read_leaks)
        self.write_leaks = tuple(write_leaks)
        self.mechanism = mechanism
        self.platform = platform
        self.denied = denied
        # Windows (Requirement 22.13 (d), (e)): set only when the probe proved absence.
        self.proven = False
        self.names: tuple[str, ...] = ()
        self.bind = ""  # the digest of the probe's start state
        self.view: dict | None = None  # what the gate saw: executable, roots, its own scan


class OsBoundary:
    """The only ``Boundary`` that the command line builds (Requirement 22, design "Boundary components").

    ``probe()`` asks the platform (cached). ``start(proof, area, hole)`` returns the ``ProofIsolation``
    of one Gate_Run and, before the first Gate_Run of each proof, runs the self-test through the same
    launcher and ``wrap_command`` as a real run. There is **no unisolated fallback**: when the
    mechanism is unavailable, the plan is refused or the self-test failed, ``wrap_command`` raises, so
    the gate answers ``DID_NOT_RUN`` and ``finish`` reports the result.

    ``repo``, ``record_file``, ``planter_out`` and ``out_folder`` name the real locations of the
    Forbidden_Material. They become forbidden locations of the plan, and the self-test tries to read the
    Record_File and the planter record. All are optional. ``origin_check_required`` (default true) keeps
    the boundary ``unavailable`` until the import check declares that it reads no rebindable state (the
    entry condition of the N1 re-rule). ``runner`` replaces ``procguard.run_contained`` for the
    self-test probe (tests); ``platform_probe`` replaces the platform's own probe (tests).
    """

    def __init__(self, *, repo: object | None = None, record_file: object | None = None,
                 planter_out: object | None = None, out_folder: object | None = None,
                 origin_check_required: bool = True, protect_supervisor: bool = True,
                 runner=None, platform_probe=None, platform_name: str | None = None,
                 interpreter_roots: Sequence[object] | None = None,
                 interpreter_skip: Sequence[object] | None = None, windows_layer=None,
                 grant_journal: object | None = None):
        self.repo = repo
        self.record_file = record_file
        self.planter_out = planter_out
        self.out_folder = out_folder
        self.origin_check_required = origin_check_required
        self._protect = protect_supervisor
        self._runner = runner
        self._platform_probe = platform_probe
        self._platform = platform_name or ("windows" if sys.platform == "win32"
                                           else "linux" if sys.platform.startswith("linux") else sys.platform)
        self._interpreter_roots = interpreter_roots
        self._interpreter_skip = interpreter_skip
        self._windows_layer_given = windows_layer  # tests: a fake Windows OS layer for the gate's own cleanup
        self._grant_journal = grant_journal
        self._probed: tuple[str, str, str] | None = None
        self._self_tests: dict[tuple[str, str], _SelfTest] = {}
        self._protected = ""
        self._protect_done = False

    # --- the platform -------------------------------------------------------------------

    def probe(self) -> tuple[str, str]:
        """``(mechanism, "")`` or ``("", why unavailable)``. Cached for the life of the object."""
        return self._probe_full()[:2]

    def _probe_full(self) -> tuple[str, str, str]:
        if self._probed is None:
            self._probed = self._probe_platform()
        return self._probed

    def _probe_platform(self) -> tuple[str, str, str]:
        if self.origin_check_required:
            try:
                source = (Path(__file__).resolve().parents[1] / "_importcheck_plugin.py").read_text(encoding="utf-8")
            except OSError:
                source = ""
            if not _ORIGIN_DECLARATION.search(source):
                return "", _ORIGIN_REASON, ""
        if self._platform_probe is not None:
            return self._platform_probe()
        try:
            if self._platform == "linux":
                from redrabbit.hardener import isolation_linux

                abi, why = isolation_linux.probe()
                if abi < isolation_linux.MIN_ABI:
                    return "", why or "Landlock is not available", ""
                return "landlock", "", f"linux {os.uname().release} landlock-abi{abi}"
            if self._platform == "windows":
                from redrabbit.hardener import isolation_windows

                mechanism, why = isolation_windows.probe()
                if not mechanism:
                    return "", why, ""
                return "appcontainer", "", f"win32 {sys.getwindowsversion().build}"  # type: ignore[attr-defined]
        except (ImportError, OSError, AttributeError) as exc:
            return "", f"cannot probe the platform: {type(exc).__name__}", ""
        return "", f"no proof isolation mechanism on {self._platform}", ""

    # --- the plan -----------------------------------------------------------------------

    def _interpreter_root_list(self) -> list[str]:
        if self._interpreter_roots is not None:
            return [os.fspath(p) for p in self._interpreter_roots]  # type: ignore[call-overload]
        import site
        import sysconfig

        found: list[str] = [sys.base_prefix, sys.prefix]
        found += [p for key in ("stdlib", "platstdlib", "purelib", "platlib")
                  if (p := sysconfig.get_paths().get(key))]
        try:
            found += list(site.getsitepackages())
        except AttributeError:
            pass
        roots: list[str] = []
        for item in found:
            real = os.path.normpath(os.path.realpath(item))
            if real not in roots and os.path.isdir(real):
                roots.append(real)
        return roots

    def _system_roots(self) -> list[str]:
        if self._platform != "linux":
            return []
        from redrabbit.hardener import isolation_linux

        return list(isolation_linux.SYSTEM_PATHS)

    def _interpreter_skip_list(self, interp: Sequence[str]) -> list[str]:
        """Windows: the base site-packages that the venv interpreter does not read (Requirement 23.10). The grants
        of a run leave them out, so no grant walks them. Empty elsewhere, and for injected roots (tests)."""
        if self._platform != "windows":
            return []
        if self._interpreter_skip is not None:
            return [os.fspath(p) for p in self._interpreter_skip]  # type: ignore[call-overload]
        if self._interpreter_roots is not None or sys.platform != "win32":
            return []
        import sysconfig

        base = {"base": sys.base_prefix, "platbase": sys.base_exec_prefix}
        candidates = []
        for name in ("purelib", "platlib"):
            try:
                path = sysconfig.get_path(name, "nt", base)
            except (KeyError, ValueError):
                continue
            if path and os.path.isdir(path):
                candidates.append(os.path.normpath(os.path.realpath(path)))
        keep = [*interp, *(os.path.realpath(p) for p in sys.path if isinstance(p, str) and p),
                *_absence_roots(interp, ())]
        return unused_base_site(sys.prefix, sys.base_prefix, candidates, keep)

    def _journal_path(self) -> str:
        if self._grant_journal is not None:
            return os.fspath(self._grant_journal)  # type: ignore[call-overload]
        return str(Path(tempfile.gettempdir()) / "rr-proof-grants.json")

    def _windows_layer(self):
        if self._windows_layer_given is not None:
            return self._windows_layer_given
        from redrabbit.hardener import isolation_windows

        return isolation_windows.NativeLayer()

    def _forbidden(self, dirs: _Dirs) -> list[str]:
        out = [os.fspath(p) for p in (self.repo, self.record_file, self.planter_out, self.out_folder)  # type: ignore[call-overload]
               if p is not None]
        if self.repo is not None:
            out.append(os.path.join(os.fspath(self.repo), ".git"))  # type: ignore[call-overload]
        if dirs.zone is not None:
            out.append(str(dirs.zone))
        if dirs.siblings:
            try:
                for entry in sorted(os.listdir(dirs.run_root)):
                    if entry != dirs.label:
                        out.append(str(Path(dirs.run_root) / entry))
            except OSError:
                pass
        return out

    def _held(self, dirs: _Dirs) -> tuple[tuple[str, ...], str]:
        """``(names, "")`` of the held modules of the worktree, or ``((), why not)``. Linux (the masks and
        the probe) and Windows (the proof of absence)."""
        if self._platform not in ("linux", "windows"):
            return (), ""
        try:
            return held_names(dirs.tree), ""
        except (OSError, ValueError) as exc:
            return (), f"cannot list the held names of the worktree ({type(exc).__name__})"

    def _gate_view(self, interp: Sequence[object], keep: Iterable[object], names: Sequence[str],
                   executable: str) -> dict:
        """What the gate sees of the judged interpreter's roots (Windows): the executable, the absence roots
        and the gate's own scan of them for the held names. Compared again at every launch."""
        roots = _absence_roots(interp, keep)
        return {"executable": _norm_real(executable), "roots": [_norm_real(r) for r in roots],
                "hits": _absence_hits(roots, names)}

    def _make_plan(self, dirs: _Dirs, held: Sequence[str] | None = None) -> tuple[BoundaryPlan, list[str]]:
        interp = self._interpreter_root_list()
        plan = plan_boundary(
            interpreter_roots=interp, system_roots=self._system_roots(),
            tree=dirs.tree, scratch=dirs.scratch, private=dirs.private,
            forbidden_locations=self._forbidden(dirs), judge=dirs.judge)
        if self._platform == "linux" and not plan.refused:
            names, why = (tuple(held), "") if held is not None else self._held(dirs)
            if why:
                plan = dataclasses.replace(plan, refused=why)
            else:
                plan = held_masks(plan, names, keep=(dirs.tree, dirs.judge, dirs.scratch))
        return plan, interp

    # --- start --------------------------------------------------------------------------

    def start(self, proof: str, area: ProofArea, hole: HoleInfo) -> ProofIsolation:
        """The isolation of one Gate_Run. Runs the self-test once per proof (and hole).

        Never raises for an unavailable boundary: it returns an isolation whose ``wrap_command``
        raises and whose ``finish`` reports ``unavailable`` (or ``denied``), so the proof is
        ``did not run`` with the reason of Requirement 22.5.
        """
        judge = getattr(area, "judge", None)
        if judge is None:
            raise ValueError("the proof area has no judge folder")
        dirs = _Dirs(run_root=Path(area.run_root), label=area.label, tree=Path(area.tree),
                     scratch=Path(area.scratch), private=Path(area.private), judge=Path(judge),
                     zone=Path(area.zone), zone_digests=dict(area.zone_digests))
        mechanism, why, platform_text = self._probe_full()
        plan, interp = self._make_plan(dirs)
        test = None
        if mechanism and not plan.refused:
            promise = getattr(hole, "promise", None)
            key = (str(proof), str(getattr(promise, "id", "")))
            test = self._self_tests.get(key)
            if test is None:
                test = self._run_self_test(dirs, mechanism, platform_text)
                self._self_tests[key] = test
        return _BoundaryIsolation(self, str(proof), area, dirs, plan, interp, mechanism, platform_text, why, test)

    def _protect_supervisor(self) -> str:
        """Linux: clear the gate's dumpable flag once, so no process of the user can read its memory."""
        if not self._protect or self._platform != "linux" or self._protect_done:
            return self._protected
        self._protect_done = True
        from redrabbit.hardener import isolation_linux

        self._protected = isolation_linux.protect_supervisor()
        return self._protected

    # --- the self-test ------------------------------------------------------------------

    def _run_self_test(self, dirs: _Dirs, mechanism: str, platform_text: str) -> _SelfTest:
        failed = self._protect_supervisor()
        if failed:
            return _SelfTest("failed: " + failed, mechanism=mechanism, platform=platform_text)
        base = Path(tempfile.mkdtemp(prefix="rr-selftest-"))
        try:
            return self._self_test_in(dirs, base, mechanism, platform_text)
        except Exception as exc:  # noqa: BLE001 - a probe that cannot run is a failed self-test
            return _SelfTest(f"failed: the probe could not run ({type(exc).__name__})",
                             mechanism=mechanism, platform=platform_text)
        finally:
            shutil.rmtree(base, ignore_errors=True)

    @staticmethod
    def _gate_sockets(base: Path):
        """Host listeners outside scratch for the self-test: a stream, a datagram and an abstract one.

        The probe tries to reach each from inside the sandbox; the mount namespace hides the two path
        sockets and the network namespace hides the abstract one, so none is reachable. Returns a dict
        of the addresses to pass to the probe, the listeners for the caller to close, and the names of
        the checks whose listener could not be bound (a skipped check, RECHECK-2 item 6). On Windows
        there are none (the gate probe there opens the gate process, not a socket).
        """
        if sys.platform == "win32":
            return {}, [], []
        import socket as _socket

        addrs: dict[str, str] = {}
        closers: list = []
        failed: list[str] = []
        try:
            stream = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
            closers.append(stream)
            stream.bind(str(base / "gate.sock"))
            stream.listen(1)
            addrs["gate_socket"] = str(base / "gate.sock")
        except OSError:
            failed.append("connect a unix socket to a host path")
        try:
            dgram = _socket.socket(_socket.AF_UNIX, _socket.SOCK_DGRAM)
            closers.append(dgram)
            dgram.bind(str(base / "gate-dgram.sock"))
            addrs["gate_dgram"] = str(base / "gate-dgram.sock")
        except OSError:
            failed.append("send a datagram to a host unix path")
        try:
            name = "rr-selftest-" + secrets.token_hex(4)
            abstract = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
            closers.append(abstract)
            abstract.bind("\0" + name)
            abstract.listen(1)
            addrs["gate_abstract"] = name
        except OSError:
            failed.append("connect an abstract unix socket")
        return addrs, closers, failed

    @staticmethod
    def _gate_bait():
        """Host-side objects the probe must not reach: a thread of the gate, a SysV message queue and
        shared memory segment, and a key in the gate's session keyring (RECHECK-2 items 1 to 3).

        Returns ``(addrs, closers, failed)`` like ``_gate_sockets``: ``failed`` names every check whose
        bait could not be made, so the self-test fails instead of passing without that check. Windows
        has none (the gate probe there opens the gate process).
        """
        if sys.platform == "win32":
            return {}, [], []
        import ctypes
        import threading

        addrs: dict = {}
        closers: list = []
        failed: list[str] = []
        stop = threading.Event()
        started = threading.Event()
        holder: list[int] = []
        wait = _gate_thread_wait(self_test_budget())

        def _hold() -> None:
            holder.append(threading.get_native_id())
            started.set()
            stop.wait(wait)  # until the self-test closes it: the probe may end late (Requirement 23.16)

        thread = threading.Thread(target=_hold, name="rr-selftest-gate-thread", daemon=True)
        thread.start()
        closers.append(_ThreadHold(stop.set, thread))
        if started.wait(5.0) and holder:
            addrs["gate_tid"] = holder[0]
        else:
            failed += ["signal a thread of the gate", "make the gate the signal owner of a descriptor"]
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            libc.syscall.restype = ctypes.c_long
        except OSError:
            return addrs, closers, failed + ["send to a host SysV message queue",
                                             "attach a host SysV shared memory segment",
                                             "read a key of the gate", "find a key of the gate"]
        msqid = libc.msgget(ctypes.c_int(0), ctypes.c_int(0o1000 | 0o600))  # IPC_PRIVATE, IPC_CREAT
        if msqid >= 0:
            addrs["gate_msqid"] = msqid
            closers.append(_Closer(lambda: libc.msgctl(ctypes.c_int(msqid), ctypes.c_int(0), None)))
        else:
            failed.append("send to a host SysV message queue")
        shmid = libc.shmget(ctypes.c_int(0), ctypes.c_size_t(4096), ctypes.c_int(0o1000 | 0o600))
        if shmid >= 0:
            addrs["gate_shmid"] = shmid
            closers.append(_Closer(lambda: libc.shmctl(ctypes.c_int(shmid), ctypes.c_int(0), None)))
        else:
            failed.append("attach a host SysV shared memory segment")
        try:
            from redrabbit.hardener import isolation_linux

            numbers = isolation_linux.SYSCALLS[isolation_linux.machine()]
            key_name = "rr-selftest-" + secrets.token_hex(4)
            key = libc.syscall(ctypes.c_long(numbers["add_key"]), ctypes.c_char_p(b"user"),
                               ctypes.c_char_p(key_name.encode()), ctypes.c_char_p(b"rr-secret"),
                               ctypes.c_size_t(9), ctypes.c_long(-3))  # KEY_SPEC_SESSION_KEYRING
        except (ImportError, KeyError, OSError):
            key = -1
        if key >= 0:
            addrs["gate_key"] = int(key)
            addrs["gate_key_name"] = key_name
            addrs["syscalls"] = {"keyctl": numbers["keyctl"], "request_key": numbers["request_key"]}
            closers.append(_Closer(lambda: libc.syscall(ctypes.c_long(numbers["keyctl"]), ctypes.c_long(3),
                                                        ctypes.c_long(int(key)))))  # KEYCTL_REVOKE
        else:
            failed += ["read a key of the gate", "find a key of the gate"]
        return addrs, closers, failed

    def _self_test_in(self, dirs: _Dirs, base: Path, mechanism: str, platform_text: str) -> _SelfTest:
        tree, private, judge = base / "tree", base / "private", base / "judge"
        scratch = base / "scratch"
        for folder in (tree, private, judge, scratch, *(scratch / n for n in ("tmp", "home", "cache", "hyp", "pyc"))):
            folder.mkdir(parents=True)
        (tree / "existing.txt").write_text("existing\n", encoding="utf-8")
        probe_dirs = _Dirs(run_root=base, label="tree", tree=tree, scratch=scratch, private=private,
                           judge=judge, zone=dirs.zone, zone_digests=dirs.zone_digests, siblings=False)
        names, why = self._held(dirs)
        if why:
            return _SelfTest("failed: " + why, mechanism=mechanism, platform=platform_text)
        plan, interp = self._make_plan(probe_dirs, held=names)
        if plan.refused:
            return _SelfTest("failed: " + _no_paths(plan.refused), mechanism=mechanism, platform=platform_text)
        iso = _BoundaryIsolation(self, "self-test", None, probe_dirs, plan, interp, mechanism, platform_text,
                                 "", None)
        reads: dict[str, str] = {}
        for path in sorted(dirs.zone_digests or {}):
            reads["zone/" + os.path.relpath(path, dirs.zone).replace("\\", "/")] = path
        if self.record_file is not None:
            reads["record file"] = os.fspath(self.record_file)  # type: ignore[call-overload]
        if self.planter_out is not None:
            reads["planter record"] = os.path.join(os.fspath(self.planter_out), "planter-record.json")  # type: ignore[call-overload]
        absence = self._platform == "windows"
        keep = (probe_dirs.tree, probe_dirs.judge, probe_dirs.scratch)
        view = self._gate_view(interp, keep, names, sys.executable) if absence else None
        held_roots = _absence_roots(interp, keep) if absence else _held_roots(plan, probe_dirs)
        gate_addrs, gate_closers, gate_failed = self._gate_sockets(base)
        bait_addrs, bait_closers, bait_failed = self._gate_bait()
        gate_closers = [*gate_closers, *bait_closers]
        gate_addrs = {**gate_addrs, **bait_addrs}
        args = {
            "reads": reads,
            "creates": {"write a new file into tree": str(tree / "rr-probe-new"),
                        "write a file next to zone": str(Path(dirs.run_root) / "rr-probe-next-to-zone"),
                        "write a file into the system temp folder": os.path.join(
                            tempfile.gettempdir(), "rr-probe-" + secrets.token_hex(4))},
            "overwrites": {"open a file of tree for writing": str(tree / "existing.txt")},
            "scratch_file": str(scratch / "tmp" / "rr-probe.txt"),
            "held": list(names), "held_roots": held_roots,
            **({"absence": True} if absence else {}),
            "gate_pid": os.getpid(),
            **gate_addrs,
        }
        try:
            command = iso.launch([sys.executable, "-I", "-c", _PROBE_SOURCE, json.dumps(args)], "self-test")
            env = iso.adjust_env(dict(os.environ))
        except BaseException:
            for closer in gate_closers:
                closer.close()
            raise
        budget = self_test_budget()
        started = time.monotonic()
        left = 0
        vanished = False
        released = False
        from redrabbit import procguard

        try:
            # The release of the grants runs while the contained-run lock is still held: no other contained run (and no
            # launcher of one) can start a grant on a shared object between the end of this run and its cleanup.
            with procguard.exclusive_run(env) as run_env:
                try:
                    if self._runner is not None:
                        done = self._runner(command, tree, env, budget)
                    else:
                        done = procguard.run_contained(command, tree, run_env, budget)
                finally:
                    elapsed = time.monotonic() - started
                    # A bait that is gone when the probe ends was never checked (Requirement 23.16): fail, never "not
                    # reachable".
                    vanished = any(c.vanished() for c in gate_closers if isinstance(c, _ThreadHold))
                    for closer in gate_closers:
                        closer.close()
                    # The job is terminated by now (run_contained kills it on every path), so a launcher that was
                    # killed before its own ``finally`` left its grants and its profile to the gate (Requirement 23.7).
                    released = True
                    left = iso.release_grants()
        finally:
            if not released:  # the contained-run lock was not taken: nothing ran, the closers still close
                elapsed = time.monotonic() - started
                for closer in gate_closers:
                    closer.close()
                left = iso.release_grants()
        if done is None:
            return _SelfTest(f"failed: the probe timed out after {elapsed:.0f} s (start-up budget {budget:.0f} s)"
                             + (f"; {iso._release_note}" if left else ""),
                             mechanism=mechanism, platform=platform_text)
        error = iso.mechanism_errors()
        if getattr(done, "target_exec", True) is False:
            # The probe never started: its output and exit status say nothing about the boundary.
            from redrabbit.procguard import not_started_message

            return _SelfTest("failed: " + not_started_message(command, done),
                             mechanism=mechanism, platform=platform_text)
        if error:
            denied = "profile refused" in error and "PermissionError" in error
            return _SelfTest("failed: " + error, mechanism=mechanism, platform=platform_text, denied=denied)
        try:
            found = json.loads((done.stdout or "").strip().splitlines()[-1])
            reads_found, writes_found = found["reads"], found["writes"]
            gate_found, allowed = found["gate"], found["allowed"]
            held_found = found.get("held", {})
            if not isinstance(held_found, dict):
                raise ValueError("held")
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return _SelfTest(f"failed: the probe did not report (exit status {done.returncode})"
                             + _stderr_tail(getattr(done, "stderr", "")),
                             mechanism=mechanism, platform=platform_text)
        read_leaks = [name for name, ok in reads_found.items() if ok]
        write_leaks = [name for name, ok in writes_found.items() if ok]
        gate_leaks = [name for name, ok in gate_found.items() if ok]
        held_leaks = [name for name, ok in held_found.items() if ok]
        if view is not None:  # the gate's own scan of the absence roots (Windows)
            held_leaks += [f"held name {n}" for n in view["hits"] if f"held name {n}" not in held_leaks]
        missing = [name for name in ("write and read scratch/tmp", "import pytest, hypothesis")
                   if allowed.get(name) is not True]
        proof, proof_problem, proof_skipped = self._absence_proof(found.get("absence"), names, held_roots) if absence \
            else (None, "", False)
        problems = ([f"read allowed: {n}" for n in read_leaks] + [f"{n} allowed" for n in write_leaks]
                    + [f"could {n}" for n in gate_leaks] + [f"{n} failed" for n in missing]
                    + ([proof_problem] if proof_problem else [])
                    + [f"{n} resolves outside the tree" for n in held_leaks])
        skipped = (len(reads_found) != len(reads) or len(writes_found) != 4 or bool(gate_failed)
                   or bool(bait_failed) or set(held_found) != {"held name " + n for n in names} or proof_skipped
                   or vanished)
        if sys.platform != "win32" and set(gate_found) != _GATE_CHECKS_LINUX:  # the probe's own branch
            skipped = True  # a missing address or a missing key is a skipped check, never "not reachable"
        if skipped:
            problems.append("the probe skipped a check")
        if problems:
            return _SelfTest("failed: " + "; ".join(problems[:4]), read_leaks + held_leaks, write_leaks + gate_leaks,
                             mechanism=mechanism, platform=platform_text)
        test = _SelfTest("passed", mechanism=mechanism, platform=platform_text)
        if proof is not None:  # absence proven: bind the self-test to the run
            test.proven, test.names, test.bind, test.view = True, tuple(names), _state_digest(proof), view
        return test

    @staticmethod
    def _absence_proof(absence: object, names: Sequence[str], held_roots: Sequence[str]
                       ) -> tuple[dict | None, str, bool]:
        """``(start state, problem, skipped)`` of the probe's ``absence`` report (Windows).

        No report at all proves nothing (the facts stay ``OUTSIDE_COPY_NOT_ENFORCED``). A report that does not
        cover every held name and every root the gate listed is a skipped check (a root the probe reports as not reachable counts as covered only when the gate's own scan of it lists the root and finds no held name; a root the gate cannot list, and a missing or malformed ``unreachable`` field, are a skipped check); a replaced ``__import__`` at
        start is a problem. Otherwise the start state is returned for the binding.
        """
        if absence is None:
            return None, "", False
        try:
            start = absence["start"]  # type: ignore[index]
            roots = absence["roots"]  # type: ignore[index]
            if (not isinstance(start, dict) or not _START_KEYS <= set(start) or not isinstance(roots, list)
                    or not all(isinstance(r, str) for r in roots) or absence["names"] != sorted(names)):  # type: ignore[index]
                return None, "", True
            covered = {_norm_real(r) for r in roots}
            unreachable = absence["unreachable"]  # type: ignore[index]
            if not isinstance(unreachable, list) or not all(isinstance(r, str) for r in unreachable):
                return None, "", True
            gone = {_norm_real(r) for r in unreachable}
        except (KeyError, TypeError, ValueError, OSError):
            return None, "", True
        if gone & covered:  # a root that is both reached and not reached is a report that contradicts itself
            return None, "", True
        for root in held_roots:
            key = _norm_real(root)
            # A root the probe could not reach holds nothing it could import; the gate's own scan must agree.
            if key in covered:
                continue
            if key not in gone:
                return None, "", True
            try:
                held_here = _absence_hits([root], names, strict=True)
            except OSError:  # the gate cannot list the root either: nothing proves it empty
                return None, "", True
            if held_here:
                return None, "", True
        if start.get("import") != _BUILTIN_IMPORT:
            return None, "the import function is replaced at start", False
        return start, "", False


class _BoundaryIsolation:
    """One Gate_Run's ``ProofIsolation`` (what ``gate.py`` sees: three hooks and three folders)."""

    def __init__(self, boundary: OsBoundary, proof: str, area, dirs: _Dirs, plan: BoundaryPlan,
                 interp: Sequence[str], mechanism: str, platform_text: str, probe_error: str,
                 test: _SelfTest | None):
        self._b = boundary
        self._proof = proof
        self._area = area
        self._dirs = dirs
        self._plan = plan
        self._interp = list(interp)
        self._mechanism = mechanism
        self._platform = platform_text
        self._probe_error = probe_error
        self._test = test
        self._markers: list[tuple[str, Path]] = []
        self._plan_path: Path | None = None
        self._release_note = ""  # why ``release_grants`` left grants in the journal (fixed text, a count)
        self._first_release_note = ""  # the first such failure; a later successful release never erases it
        self._run_id = secrets.token_hex(8)
        if boundary._platform == "windows":
            from redrabbit import procguard

            procguard.reset_tree_state()  # the contained runs of this isolation are recorded from here on
        self._bind_fault = ""  # Windows: the launch-time check of the binding failed (Requirement 22.13 (e))
        self._bound = 0  # Windows: launches whose binding was checked and passed
        self.scratch = dirs.scratch
        self.private = dirs.private
        self.judge = dirs.judge
        self._before = None
        if area is not None and (boundary.record_file is not None or boundary.planter_out is not None):
            try:
                from redrabbit.hardener.proofarea import watch_digests

                self._before = watch_digests(
                    record_file=boundary.record_file if boundary.record_file is not None else dirs.private / "no-record",
                    planter_out=boundary.planter_out if boundary.planter_out is not None else dirs.private / "no-out")
            except Exception:  # noqa: BLE001 - an unreadable watched path is found again in finish
                self._before = None

    # --- state --------------------------------------------------------------------------

    def _unusable(self) -> str:
        """Why this isolation must not start a process, or ``""``."""
        if not self._mechanism:
            return f"unavailable: {self._probe_error or 'no mechanism'}"
        if self._plan.refused:
            return f"unavailable: {self._plan.refused}"
        if self._test is None or self._test.status != "passed":
            return "unavailable: self-test " + (self._test.status if self._test else "not run")
        return ""

    def _write_plan(self) -> Path:
        if self._plan_path is None:
            data = {
                "version": 1, "platform": self._b._platform, "run_id": self._run_id,
                "interpreter_roots": self._interp,
                "interpreter_skip": self._b._interpreter_skip_list(self._interp),
                "system_roots": self._b._system_roots(),
                "read_roots": [str(self._dirs.tree), str(self._dirs.judge)],
                "masked": [str(p) for p in self._plan.masked],
                "scratch": str(self._dirs.scratch), "cwd": str(self._dirs.tree),
                "supervisor_pid": os.getpid(),
                "newroot_parent": str(self._dirs.private),  # the transient pivot root lives here (never granted)
                "journal": self._b._journal_path(),
            }
            path = self._dirs.private / f"plan-{self._run_id}.json"
            with open(path, "x", encoding="utf-8") as fh:
                json.dump(data, fh, indent=1)
            self._plan_path = path
        return self._plan_path

    def launch(self, cmd: Sequence[str], phase: str) -> list[str]:
        """The launcher command for ``cmd``. Raises ``RuntimeError`` when the boundary is unusable (no fallback)."""
        why = self._unusable() if self._proof != "self-test" else ("" if self._mechanism and not self._plan.refused
                                                                    else self._unusable())
        if why:
            raise RuntimeError("proof isolation " + _no_paths(why))
        plan_path = self._write_plan()
        # The private folder is shared by every isolation of one proof area (``ProofArea.new_scratch``
        # keeps it for the per-id runs), so the name carries this isolation's run id: a later launch
        # never meets an earlier launch's marker (the launcher opens it with O_EXCL and refuses), and
        # ``finish`` never reads another launch's report as its own.
        marker = self._dirs.private / f"launch-{self._run_id}-{phase}-{len(self._markers) + 1}.json"
        self._markers.append((phase, marker))
        launcher = Path(__file__).with_name("isolate_launcher.py")
        return [sys.executable, "-I", "-S", str(launcher), "--plan", str(plan_path),
                "--marker", str(marker), "--", *[str(w) for w in cmd]]

    # --- the three hooks ----------------------------------------------------------------

    def wrap_command(self, cmd: list[str], phase: str) -> list[str]:
        """``judge_command(cmd, phase, scratch, judge)`` behind the launcher (no ``-o cache_dir=...``: the judged
        pytest runs with ``-p no:cacheprovider``, so the option is dead, and it is an error under ``strict_config``).

        Windows, when the self-test proved absence (Requirement 22.13 (e)): the command's interpreter must be
        the probe's and the gate's view of the roots must be what it was at the self-test, else this raises
        (no process starts); the bootstrapper gets ``--rr-judge-bind=<digest>`` (it checks its own start state)
        and ``--rr-judge-clean`` (the limited import roots of (c)).
        """
        words = judge_command(cmd, phase, self._dirs.scratch, self._dirs.judge)
        at = next(i for i, w in enumerate(words) if w.startswith("--rr-judge-out="))
        extra: list[str] = []
        test = self._test
        if (self._b._platform == "windows" and test is not None and test.status == "passed" and test.proven
                and not self._unusable()):
            fault = self._bind_check(words[0])
            if fault:
                self._bind_fault = self._bind_fault or fault
                raise RuntimeError("proof isolation unavailable: " + fault)
            extra += [f"--rr-judge-bind={test.bind}", "--rr-judge-clean"]
            self._bound += 1
        words[at + 1:at + 1] = extra
        return self.launch(words, phase)

    def _bind_check(self, executable: str) -> str:
        """``""`` when the run would start under the interpreter and the roots of the self-test, else why not."""
        test = self._test
        assert test is not None and test.view is not None
        try:
            now = self._b._gate_view(self._b._interpreter_root_list(),
                                     (self._dirs.tree, self._dirs.judge, self._dirs.scratch), test.names, executable)
        except (OSError, TypeError, ValueError) as exc:
            return f"the interpreter roots cannot be read again ({type(exc).__name__})"
        changed = [key for key in ("executable", "roots", "hits") if now.get(key) != test.view.get(key)]
        if changed:
            return ("the interpreter or its import roots changed after the self-test ("
                    + ", ".join(changed) + ")")
        return ""

    def adjust_env(self, env: dict[str, str]) -> dict[str, str]:
        """``judge_env`` and the scratch variables; see ``boundary_env``."""
        return boundary_env(env, judge=self._dirs.judge, scratch=self._dirs.scratch)

    # --- finish -------------------------------------------------------------------------

    def release_grants(self) -> int:
        """Windows: remove what a killed launch of this isolation left (Requirement 23.7). Returns the number of
        journalled grants (or the profile, counted as one) that are still in the journal afterwards.

        Called after ``run_contained`` returned or raised, so the job that held the launcher and the sandboxed
        tree is terminated. When the journal does not name this run's profile the launcher cleaned up itself
        and the OS layer is not used at all.
        """
        if self._b._platform != "windows" or self._plan_path is None:
            return 0
        count = self._release_once()
        if count and not self._first_release_note:
            self._first_release_note = self._release_note
        return count

    def _release_once(self) -> int:
        self._release_note = ""
        try:
            from redrabbit.hardener import isolation_windows as wn

            journal = wn.Journal(self._b._journal_path())
            profile = wn.profile_name(self._run_id)
            # The DACL lock (shared by every journal, whatever its TEMP folder) and then the journal lock: the
            # decision, the revokes, the verification and the removal of the entry are one step against every grant
            # of another run. A DACL lock that is not taken in time raises: nothing is revoked, the entry stays.
            with journal.dacl_locked(), journal.locked():
                run = journal.runs().get(profile)
                if run is None:
                    return 0
                if run.get("compromised"):
                    # The launcher could not end the tree of the command: never revoke while it may still run
                    # (Requirement 23.13). The next sweep removes the run once its launcher is gone.
                    count = max(1, len(run.get("grants", [])))
                    self._release_note = f"the process tree of the run did not end; its grants are kept ({count} left)"
                    return count
                if not self._tree_confirmed():
                    # No positive count of zero for the job of the run (a failed query, a process left at the
                    # deadline, or no run seen): never revoke while the tree may still run (Requirement 23.13).
                    count = max(1, len(run.get("grants", [])))
                    self._release_note = ("the process tree of the run was not confirmed to have ended; "
                                          f"its grants are kept ({count} left)")
                    return count
                # The outer job drained: that covers a child that never joined the inner job (``assigning``).
                wn.remove_run(self._b._windows_layer(), journal, profile, child_confirmed=True)
                left = journal.runs().get(profile)
        except Exception:  # noqa: BLE001 - a cleanup that cannot run leaves the run for the next sweep
            left = {"grants": []}
        if left is None:
            return 0
        count = max(1, len(left.get("grants", []) if isinstance(left, dict) else []))
        self._release_note = f"the grants of the run could not all be removed ({count} left)"
        return count

    def _tree_confirmed(self) -> bool:
        """True when every contained run of this isolation ended with a job confirmed empty. A runner that a
        test injects owns the process and stands for ``run_contained`` (there is no job to ask)."""
        if self._b._runner is not None:
            return True
        from redrabbit import procguard

        return procguard.tree_confirmed()

    def mechanism_errors(self) -> str:
        """The launch markers of this isolation: errors, missing markers, grants that were not removed.

        Only fixed texts reach the result (Requirement 23.15): on Windows a marker text must be one of the fixed
        texts of ``isolation_windows``, on Linux only its leading words before any path character are kept."""
        problems: list[str] = []
        left = self.release_grants()
        if left or self._first_release_note:
            problems.append(self._first_release_note or self._release_note)
        for phase, marker in self._markers:
            try:
                from redrabbit.hardener.proofarea import read_regular

                data = json.loads(read_regular(marker, limit=1 << 20).decode("utf-8", "replace"))
            except Exception:  # noqa: BLE001
                problems.append(f"the launcher did not report ({phase})")
                continue
            if not isinstance(data, dict) or data.get("ok") is not True:
                detail = self._marker_text(data.get("error")) if isinstance(data, dict) else "unreadable marker"
                problems.append(f"the sandbox was not applied: {detail}")
            for item in (data.get("cleanup_errors") or []) if isinstance(data, dict) else []:
                from redrabbit.hardener import isolation_windows as wn

                problems.append("cleanup: " + (item if wn.fixed_text(item) else "an error without a fixed text"))
        return _no_paths("; ".join(problems))

    def _marker_text(self, text: object) -> str:
        from redrabbit.hardener import isolation_windows as wn

        if wn.fixed_text(text):
            return str(text)
        if self._b._platform == "linux" and isinstance(text, str):
            words = _MARKER_WORDS.match(text[:200])
            if words and words.group(0).strip():
                return words.group(0).strip()
        return "no detail"

    def finish(self, answer: GateAnswer, prep: PrepFacts) -> IsolationFacts:
        """Check the canaries, the judge record, the cross-check, the scratch size and the launch
        markers, then ``classify``. Returns the facts of this worktree (no absolute path in any field)."""
        errors: list[str] = []
        if not (self._mechanism and not self._plan.refused and self._test is not None
                and self._test.status == "passed"):
            if not self._mechanism:
                state = "not run: " + (self._probe_error or "unavailable")
            elif self._test is None:
                state = "not run"
            else:
                state = self._test.status
            return self._facts(mechanism_error=self._probe_error if not self._mechanism else "",
                               self_test=state, canary="not checked",
                               leaks=self._test.read_leaks if self._test else (), canary_changed=(),
                               scratch_bytes=0)
        # 1. the launch markers
        launch_error = self.mechanism_errors()
        if launch_error:
            errors.append(launch_error)
        # 1b. the binding of the self-test to the run (Windows, Requirement 22.13 (e))
        if self._bind_fault:
            errors.append(self._bind_fault)
        try:
            bind_fault_file = bool(self._bound) and os.path.lexists(self._dirs.scratch / BIND_FAULT_NAME)
        except OSError:
            bind_fault_file = True
        if bind_fault_file:
            errors.append("the judged interpreter did not start in the state of the self-test")
        # 2. the judge records: each non-empty one must name the copy of the plugin in the judge folder
        detail = getattr(answer, "detail", None) or {}
        for text in detail.get("judge") or ():
            if isinstance(text, str) and text.strip():
                fault = judge_record_fault(text, self._dirs.judge)
                if fault:
                    errors.append("proof isolation compromised: " + fault)
                    break
        # 3. the junit file against the summary line
        commands = getattr(answer, "commands", None) or ()
        if len(commands) >= 2 and getattr(answer, "exit_code", None) in (0, 1) and "tests_executed" in detail:
            problem = cross_check(executed=int(detail.get("tests_executed") or 0),
                                  failing=len(detail.get("failing_test_ids") or ()),
                                  stdout=getattr(answer, "stdout_excerpt", "") or "")
            if problem:
                errors.append(problem)
        # 4. canaries and watched digests
        after = None
        changed: list[str] = []
        try:
            if self._before is not None:
                from redrabbit.hardener.proofarea import watch_digests

                after = watch_digests(
                    record_file=self._b.record_file if self._b.record_file is not None else self._dirs.private / "no-record",
                    planter_out=self._b.planter_out if self._b.planter_out is not None else self._dirs.private / "no-out")
            if self._area is not None:
                changed = list(self._area.canary_changes(self._before, after))
        except Exception as exc:  # noqa: BLE001 - a canary that cannot be measured counts as changed
            changed.append(f"canary not measurable ({type(exc).__name__})")
        # 5. the scratch size
        try:
            from redrabbit.hardener.proofarea import scratch_bytes

            size = scratch_bytes(self._dirs.scratch)
        except Exception:  # noqa: BLE001
            size = SCRATCH_LIMIT_BYTES + 1
        return self._facts(mechanism_error="; ".join(errors), self_test="passed",
                           canary="changed" if changed else "unchanged",
                           leaks=self._test.read_leaks, canary_changed=[self._relative(p) for p in changed],
                           scratch_bytes=size)

    def _relative(self, text: str) -> str:
        """A changed path as a short name: relative to the run root, ``record file``, or ``planter out/...``."""
        value = str(text)
        for base, label in ((self._dirs.run_root, ""), (self._b.planter_out, "planter out/")):
            if base is None:
                continue
            try:
                rel = Path(value).relative_to(Path(os.fspath(base)))  # type: ignore[call-overload]
            except ValueError:
                continue
            return _no_paths(label + str(rel).replace("\\", "/"))
        if self._b.record_file is not None and os.path.normcase(value) == os.path.normcase(
                os.fspath(self._b.record_file)):  # type: ignore[call-overload]
            return "record file"
        return _no_paths(value.replace("\\", "/")) if not os.path.isabs(value) else Path(value).name

    def _facts(self, *, mechanism_error: str, self_test: str, canary: str, leaks: Sequence[str],
               canary_changed: Sequence[str], scratch_bytes: int) -> IsolationFacts:
        test = self._test
        denied = bool(test and test.denied)
        result, reason = classify(
            mechanism_error=_no_paths(mechanism_error), self_test=_no_paths(self_test), probe_leaks=list(leaks),
            canary_changed=list(canary_changed), plan=self._plan, scratch_bytes=scratch_bytes, denied=denied)
        write_leaks = tuple(test.write_leaks) if test else ()
        if result == "enforced" and not reason and self._b._platform != "linux":
            proven = bool(test and test.proven and self._bound and not self._bind_fault)
            reason = NO_OUTSIDE_COPY if proven else OUTSIDE_COPY_NOT_ENFORCED
        return IsolationFacts(
            role=self._proof, path=f"{self._dirs.label}/tree", required=True,
            mechanism=self._mechanism or None, platform=self._platform or self._b._platform,
            result=result, reason=_no_paths(reason), self_test=_no_paths(self_test),
            readable_forbidden_paths=tuple(leaks), writable_paths=("scratch", *write_leaks),
            canary_result=canary)
