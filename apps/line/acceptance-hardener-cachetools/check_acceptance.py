"""Check the acceptance run of the hardener on cachetools v7.2.3 (Requirement 20.7).

Plain script, not a test. It reads ``harden-record.json`` with
``redrabbit.hardener.hardenrecord.load_file`` and prints one finding line per promise and a last
line ``VERDICT: PASS`` or ``VERDICT: FAIL (<why>)``. It starts no process and no ``kiro-cli``.

    python apps/line/acceptance-hardener-cachetools/check_acceptance.py [--record PATH]

Without ``--record`` the record is the ``harden-record.json`` beside this script. The exit code is
0 on PASS and 1 on anything else.

PASS needs one promise that is all of these:

* ``CLOSED`` and selected, with its four proofs (base, escape, fresh, collateral) ``passed``;
* a ``diff_path`` that names an existing regular file inside the record's folder;
* a Fresh_Rabbit (accepted, applied) whose catch in the fresh proof is answered ``caught`` with a
  ``CAUGHT`` run.

A record that the loader rejects, a record with no promise, a missing record file and every
missing piece give a FAIL verdict. CLOSED here means machine-proved. The person sign-off is
recorded in ``signoff.md`` only and this script never reads it.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    from redrabbit.hardener import hardenrecord
except ImportError:  # run from a checkout without PYTHONPATH
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "skeleton"))
    from redrabbit.hardener import hardenrecord

__all__ = ["check_record", "main", "verdict_of"]

PROOF_NAMES = ("base", "escape", "fresh", "collateral")
RECORD_NAME = "harden-record.json"


def _diff_problem(base: Path, diff_path: str | None) -> str:
    """Empty when the diff file exists inside ``base``, else the reason it does not."""
    if not diff_path:
        return "no diff_path"
    try:
        root = base.resolve()
        target = (base / diff_path).resolve()
        target.relative_to(root)
    except (OSError, ValueError, RuntimeError):
        return f"diff_path {diff_path!r} is not inside the record folder"
    if not target.is_file():
        return f"diff file {diff_path!r} does not exist"
    return ""


def _fresh_problem(promise: object) -> str:
    """Empty when a Fresh_Rabbit of ``promise`` is answered CAUGHT, else the reason it is not."""
    usable = {r["rabbit_id"] for r in promise.fresh_rabbits if r["accepted"] and r["applied"]}
    if not usable:
        return "no accepted, applied Fresh_Rabbit"
    for catch in promise.proofs["fresh"]["catches"]:
        answer = catch["rabbit"]
        if (catch["rabbit_id"] in usable and answer["answer"] == "caught"
                and answer["run"]["verdict"] == "CAUGHT"):
            return ""
    return "no Fresh_Rabbit answer shows CAUGHT"


def _promise_problem(promise: object, base: Path) -> str:
    """Empty when ``promise`` passes the acceptance check, else the first reason it does not."""
    if not promise.selected:
        return "not selected"
    if promise.state != "CLOSED":
        return f"state is {promise.state}"
    for name in PROOF_NAMES:
        result = promise.proofs[name]["result"]
        if result != "passed":
            return f"{name} proof is {result}"
    return _diff_problem(base, promise.diff_path) or _fresh_problem(promise)


def check_record(record_path: Path) -> tuple[bool, list[str]]:
    """Return ``(passed, lines)`` for the record file. Never raises on a bad record."""
    record_path = Path(record_path)
    try:
        record = hardenrecord.load_file(record_path)
    except hardenrecord.RecordError as exc:
        return False, [f"record rejected by the loader: {exc}"]
    except Exception as exc:  # fail closed on anything the loader did not foresee
        return False, [f"record could not be checked ({type(exc).__name__})"]
    if not record.promises:
        return False, ["the record holds no promise"]
    lines: list[str] = []
    passed = False
    for promise in record.promises:
        try:
            problem = _promise_problem(promise, record_path.parent)
        except Exception as exc:  # fail closed
            problem = f"could not be checked ({type(exc).__name__})"
        if problem:
            lines.append(f"{promise.promise_id}: not accepted: {problem}")
        else:
            passed = True
            lines.append(f"{promise.promise_id}: accepted (CLOSED, four proofs passed, "
                         f"diff exists, Fresh_Rabbit CAUGHT)")
    return passed, lines


def verdict_of(passed: bool, lines: list[str]) -> str:
    if passed:
        return "VERDICT: PASS"
    return f"VERDICT: FAIL ({'; '.join(lines) if lines else 'nothing checked'})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the cachetools hardener acceptance run.")
    parser.add_argument("--record", type=Path, default=Path(__file__).resolve().parent / RECORD_NAME,
                        help="path of harden-record.json (default: beside this script)")
    args = parser.parse_args(argv)
    passed, lines = check_record(args.record)
    for line in lines:
        print(line)
    print(verdict_of(passed, lines))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
