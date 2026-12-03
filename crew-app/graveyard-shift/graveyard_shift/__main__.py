"""Command line: ``python -m graveyard_shift nightly|report|check-config [--config FILE]``.

``nightly`` runs the same job as the cron's ``run_nightly`` tool, with no model involved,
so an operating-system scheduler can run it without spending any Kiro request.
"""

from __future__ import annotations

import argparse
import sys

from .config import ConfigError, load_config
from .runner import RunnerError, allow_for, latest_report_text, run_nightly


def _print(text: str) -> None:
    out = sys.stdout
    if hasattr(out, "reconfigure"):
        out.reconfigure(encoding="utf-8", errors="replace")
    out.write(text if text.endswith("\n") else text + "\n")
    out.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="graveyard_shift")
    parser.add_argument("command", choices=("nightly", "report", "check-config"))
    parser.add_argument("--config", default=None, help="config file (default: GRAVEYARD_SHIFT_CONFIG or ~/.graveyard-shift/config.json)")
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        _print(f"config rejected: {exc}")
        return 2
    if args.command == "check-config":
        _print("config ok: " + ", ".join(f"{k}={v}" for k, v in cfg.summary().items()))
        return 0
    if args.command == "report":
        try:
            _print(latest_report_text(cfg.out_dir, allow_for(cfg)))
        except RunnerError as exc:
            _print(f"report not read: {exc}")
            return 1
        return 0
    try:
        result = run_nightly(cfg)
    except RunnerError as exc:
        _print(f"night not stored: {exc}")
        return 1
    _print(result.report.text)
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
