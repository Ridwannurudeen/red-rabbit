"""The capability check of Requirement 4.1.

``check()`` returns the name of every capability that the Engine in this interpreter lacks, in a
fixed order, and ``[]`` when none is missing. Each capability is found by inspection of the Engine
modules at call time (signatures, dataclass fields, the text of the hook guard). Nothing is
imported from ``redrabbit.planter``, at module load or later, and nothing is started or written.
"""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import inspect
from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = ["CAPABILITY_NAMES", "MISSING_SENTENCE", "check"]

MISSING_SENTENCE = "harden cannot contain the hardener without them; merge the planter spec first"

CAP_HOOK_READ_ROOT = "kiro hook --read-root check"
CAP_READ_ROOT_ARG = "agents.guarded_run read_root argument"
CAP_CONTAINED_ARG = "agents.guarded_run contained argument"
CAP_LAUNCHED = "AgentRun.launched"
CAP_LIVE_WORKTREE = "drill.live_worktree"
CAP_EXCLUSIVE_RUN = "procguard.exclusive_run"
CAP_ESCAPES_PENDING = "procguard.escapes_pending"
CAP_LAUNCH_FAILURE = "launchfail.launch_failure"


def _module(name: str) -> Any:
    return importlib.import_module(name)


def _has_params(func: Any, *names: str) -> bool:
    try:
        params = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return False
    return all(n in params for n in names)


def _hook_read_root() -> bool:
    """The hook command builder takes ``read_root`` and the guard script parses ``--read-root``."""
    kirohook = _module("redrabbit.kirohook")
    if not (_has_params(kirohook.build_command, "read_root") and _has_params(kirohook.write, "read_root")):
        return False
    spec = importlib.util.find_spec("redrabbit._guard")
    origin = getattr(spec, "origin", None)
    if not origin:
        return False
    text = Path(origin).read_text(encoding="utf-8", errors="replace")
    return '"--read-root"' in text and "_read_allowed" in text


def _read_root_arg() -> bool:
    return _has_params(_module("redrabbit.agents").guarded_run, "read_root")


def _contained_arg() -> bool:
    return _has_params(_module("redrabbit.agents").guarded_run, "contained")


def _launched() -> bool:
    return "launched" in {f.name for f in dataclasses.fields(_module("redrabbit.agents").AgentRun)}


def _callable_in(module: str, name: str) -> Callable[[], bool]:
    def probe() -> bool:
        return callable(getattr(_module(module), name, None))
    return probe


_PROBES: tuple[tuple[str, Callable[[], bool]], ...] = (
    (CAP_HOOK_READ_ROOT, _hook_read_root),
    (CAP_READ_ROOT_ARG, _read_root_arg),
    (CAP_CONTAINED_ARG, _contained_arg),
    (CAP_LAUNCHED, _launched),
    (CAP_LIVE_WORKTREE, _callable_in("redrabbit.drill", "live_worktree")),
    (CAP_EXCLUSIVE_RUN, _callable_in("redrabbit.procguard", "exclusive_run")),
    (CAP_ESCAPES_PENDING, _callable_in("redrabbit.procguard", "escapes_pending")),
    (CAP_LAUNCH_FAILURE, _callable_in("redrabbit.launchfail", "launch_failure")),
)

CAPABILITY_NAMES = tuple(name for name, _probe in _PROBES)


def check() -> list[str]:
    """The names of the missing capabilities, in the order of ``CAPABILITY_NAMES``."""
    missing: list[str] = []
    for name, probe in _PROBES:
        try:
            present = bool(probe())
        except Exception:  # noqa: BLE001 - a capability that cannot be inspected is missing
            present = False
        if not present:
            missing.append(name)
    return missing
