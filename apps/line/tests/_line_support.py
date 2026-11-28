"""Shared helpers of the Line tests: paths, the two parsers, canned acceptance records."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
APP = REPO / "apps" / "line"
SKELETON = REPO / "skeleton"
SAMPLE_SET = APP / "acceptance-sample-b"

REQUIREMENTS = """# Requirements

## Acceptance Criteria

1. [AC-1] The call returns the result of the first success and never sleeps after it.
2. [AC-2] An exception that is not retryable propagates at once.
3. [AC-3] The last exception is re-raised after max_attempts failures.
4. [AC-4] The delay doubles after each failed attempt.
5. [AC-5] A negative max_delay raises ValueError.
6. [AC-6] A negative base_delay raises ValueError.
"""

QUOTES = {
    "AC-1": "never sleeps after it",
    "AC-2": "propagates at once",
    "AC-3": "re-raised after max_attempts",
    "AC-4": "doubles after each failed",
    "AC-5": "negative max_delay",
    "AC-6": "negative base_delay",
}


def child_env() -> dict[str, str]:
    """Environment of a child ``python -m`` run: engine and Line on the module path."""
    env = dict(os.environ)
    paths = [str(SKELETON), str(APP)]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_child(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", *args],
        cwd=str(cwd or REPO),
        env=child_env(),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        shell=False,
    )


def legacy_parser() -> argparse.ArgumentParser:
    """The engine's own parser for plant, drill and render, as ``replay.main`` registers it."""
    from redrabbit import drillcmd
    from redrabbit.planter import cli as plantcli

    parser = argparse.ArgumentParser(prog="redrabbit")
    sub = parser.add_subparsers(dest="command", required=True)
    drillcmd.add_subparsers(sub)
    plantcli.add_subparsers(sub)
    return parser


def legacy_parse(argv: list[str]) -> argparse.Namespace | None:
    """The legacy namespace, or None when the legacy parser refuses ``argv``."""
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return legacy_parser().parse_args(list(argv))
    except SystemExit:
        return None


def app_parse(argv: list[str]) -> argparse.Namespace | None:
    """The app's parsed namespace, or None when the app's parser refuses ``argv``."""
    from line import cli

    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return cli.build_parser().parse_args(list(argv))
    except cli.UsageError:
        return None


def engine_namespace(args: argparse.Namespace) -> argparse.Namespace:
    from line import cli

    return {
        "drill": cli.drill_namespace,
        "plant": cli.plant_namespace,
        "render": cli.render_namespace,
    }[args.command](args)


def passing_records() -> tuple[dict, dict]:
    """A planter record and a drill record that pass every check of the acceptance checker."""
    promises = []
    for n, (pid, quote) in enumerate(QUOTES.items(), start=1):
        promises.append({"promise_id": pid, "rabbits": [{"rabbit_id": f"r{n}", "promise_id": pid, "quote": quote}]})
    planter = {
        "promises": promises,
        "strip": {
            "witness": {
                "deleted_count": 2,
                "deleted_first_200": ["tests/test_a.py", ".kiro/red-rabbit/plan.json"],
                "deleted_dirs": ["tests"],
                "deleted_hooks_first_200": [],
            }
        },
    }
    answers = []
    for n in range(1, 7):
        rid = f"r{n}"
        answers.append({"rabbit_id": rid, "gate": "examples", "seed": 0,
                        "answer": {"verdict": "ESCAPED" if n <= 2 else "CAUGHT"}})
        answers.append({"rabbit_id": rid, "gate": "full", "seed": 0,
                        "answer": {"verdict": "ESCAPED" if n == 1 else "CAUGHT"}})
    drill = {"rabbits": [{"rabbit_id": f"r{n}", "patch_id": f"p{n}"} for n in range(1, 7)], "answers": answers}
    return planter, drill


def make_tmp(prefix: str = "line-test-") -> Path:
    """A new folder under the system temporary directory."""
    return Path(tempfile.mkdtemp(prefix=prefix))
