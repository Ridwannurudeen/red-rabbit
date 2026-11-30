"""Proof isolation, pure core (Requirement 22; design "Boundary components").

This module holds the parts of the proof isolation that need no operating system: the
result vocabulary, the boundary plan (which paths a sandboxed test may read, the one path
it may write, and whether that plan is acceptable), the facts that become the record's
``proof_isolation`` object, the result classifier and the two protocols that the gate and
the pipeline see. Nothing here touches the disk, starts a process or applies a sandbox.

The OS-backed ``OsBoundary`` is a later task and is not defined here.

Engine and sibling types are imported for annotations only (``TYPE_CHECKING``), so the
module loads when ``forbidden.py`` and ``proofarea.py`` are not merged yet.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:  # pragma: no cover - names for annotations only
    from redrabbit.hardener.forbidden import PrepFacts
    from redrabbit.hardener.holes import HoleInfo
    from redrabbit.hardener.proofarea import ProofArea
    from redrabbit.records import GateAnswer

__all__ = [
    "JUDGE_BOOT_MODULE", "JUDGE_OUT_NAMES", "JUDGE_PLUGIN_MODULE", "RESULTS", "SCRATCH_LIMIT_BYTES",
    "Boundary", "BoundaryPlan", "IsolationFacts", "ProofIsolation", "classify",
    "expected_judge_plugin", "judge_command", "judge_env", "judge_out_path",
    "judge_record_fault", "plan_boundary",
]

RESULTS = ("enforced", "denied", "unavailable", "compromised", "not required")

SCRATCH_LIMIT_BYTES = 256 * 1024 * 1024  # 256 MiB, an extra layer behind the sandbox

# The judge plugin (H14): the module name, and the record file of each phase inside the scratch.
JUDGE_PLUGIN_MODULE = "rr_judge_plugin"
JUDGE_BOOT_MODULE = "rr_judge_boot"
JUDGE_OUT_NAMES = {"collect": "judge-0.jsonl", "run": "judge-1.jsonl"}

_REFUSED_ROOT = "read root holds forbidden location: "
_REFUSED_SCRATCH = "scratch is not private: "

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


def judge_record_fault(text: str, judge_dir: object) -> str:
    """``""`` when the ``start`` line of a record names the plugin copy in ``judge_dir``, else the fault.

    ``finish`` of a boundary reports ``compromised`` for a fault: another module of that name was
    loaded. A record with no readable ``start`` line is a fault too.
    """
    try:
        first = next((line for line in str(text).splitlines() if line.strip()), "")
        row = json.loads(first)
        plugin = row.get("event") == "start" and row.get("plugin")
        if not isinstance(plugin, str):
            return "judge record has no start line"
        want = expected_judge_plugin(judge_dir)
        # resolved real paths: a short (8.3) name, a junction or a link of the copy is the copy
        if os.path.normcase(os.path.realpath(plugin)) != os.path.normcase(os.path.realpath(want)):
            return f"judge plugin was loaded from {plugin}, not from {want}"
        return ""
    except (ValueError, AttributeError, TypeError, OSError):
        return "judge record has no start line"
