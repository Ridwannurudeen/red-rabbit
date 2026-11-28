"""Child command lines for the Jobs. Pure functions: each returns an argument list.

``plant_argv`` follows the planter CLI: ``--controls`` and ``--confirm-credits`` are
valueless flags, ``--per-promise`` takes 1 to 10.

None of them passes ``--kiro-cli`` (the child uses its own default) or a ``task`` value.
"""

from __future__ import annotations

import sys
from typing import Optional, Sequence


def drill_argv(
    repo: str,
    spec: str,
    rabbits: str,
    out: str,
    gates: Optional[Sequence[str]] = None,
    seeds: Optional[Sequence[int]] = None,
    reviewer_agent: Optional[str] = None,
    confirm_credits: bool = False,
) -> list[str]:
    argv = [
        sys.executable, "-m", "redrabbit", "drill",
        "--repo", str(repo), "--spec", str(spec), "--rabbits", str(rabbits), "--out", str(out),
    ]
    if gates:
        argv += ["--gates", *[str(g) for g in gates]]
    if seeds:
        argv += ["--seeds", *[str(int(s)) for s in seeds]]
    if reviewer_agent:
        argv += ["--reviewer-agent", str(reviewer_agent)]
    if confirm_credits:
        argv.append("--confirm-credits")
    return argv


def guard_argv(
    project: str,
    out: str,
    timeout: Optional[float] = None,
    rules: Optional[Sequence[str]] = None,
) -> list[str]:
    argv = [sys.executable, "-m", "guarddrill", "drill", "--project", str(project), "--out", str(out)]
    if timeout is not None:
        argv += ["--timeout", str(timeout)]
    for rule in rules or ():
        argv += ["--rule", str(rule)]
    return argv


def plant_argv(
    repo: str,
    spec: str,
    out: str,
    per_promise: Optional[int] = None,
    promise: Optional[Sequence[str]] = None,
    controls: bool = False,
    confirm_credits: bool = False,
) -> list[str]:
    argv = [
        sys.executable, "-m", "redrabbit", "plant",
        "--repo", str(repo), "--spec", str(spec), "--out", str(out),
    ]
    if per_promise is not None:
        argv += ["--per-promise", str(int(per_promise))]
    for item in promise or ():
        argv += ["--promise", str(item)]
    if controls:
        argv.append("--controls")
    if confirm_credits:
        argv.append("--confirm-credits")
    return argv
