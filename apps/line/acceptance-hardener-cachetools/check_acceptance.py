"""Check the acceptance run of the hardener on cachetools v7.2.3 (Requirement 20.7).

Plain script, not a test. It reads ``harden-record.json`` with
``redrabbit.hardener.hardenrecord.load_file`` and prints one finding line per promise and a last
line ``VERDICT: PASS`` or ``VERDICT: FAIL (<why>)``. It starts no process and no ``kiro-cli``.

    python apps/line/acceptance-hardener-cachetools/check_acceptance.py [--record PATH]

Without ``--record`` the record is the ``harden-record.json`` beside this script. The exit code is
0 on PASS and 1 on anything else.

PASS needs one promise that is all of these:

* ``CLOSED`` and selected, with its four proofs (base, escape, fresh, collateral) ``passed``;
* a ``diff_path`` that names a regular, non-symlink file inside the record's folder, not the
  record itself, whose sha256 and byte count equal ``promise.diff``;
* the recorded evidence passes the base, fresh, escape and collateral judges on replay.

A record that the loader rejects, a record with no promise, a missing record file and every
missing piece give a FAIL verdict. CLOSED here means machine-proved. The person sign-off is
recorded in ``signoff.md`` only and this script never reads it.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import stat
import sys
from pathlib import Path

try:
    from redrabbit.hardener import hardenrecord, proofs
    from redrabbit.hardener.collection import JudgeItem, Seal
    from redrabbit.hardener.gateruns import CatchRuns, GateRunRecord, PerIdRun
except ImportError:  # run from a checkout without PYTHONPATH
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "skeleton"))
    from redrabbit.hardener import hardenrecord, proofs
    from redrabbit.hardener.collection import JudgeItem, Seal
    from redrabbit.hardener.gateruns import CatchRuns, GateRunRecord, PerIdRun

__all__ = ["check_record", "main", "verdict_of"]

PROOF_NAMES = ("base", "escape", "fresh", "collateral")
RECORD_NAME = "harden-record.json"


def safe_line(text: object) -> str:
    """One printable line: control characters and lone surrogates become ``\\u....`` escapes.

    A record controls promise ids, path text and loader messages; none of them may start a new
    line (and so forge a second ``VERDICT`` line) or carry a code point that the destination
    encoding cannot hold (and so crash the print).
    """
    if not isinstance(text, str):
        text = str(text)
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if code < 0x20 or 0x7F <= code <= 0x9F or 0xD800 <= code <= 0xDFFF or code in (0x2028, 0x2029):
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    return "".join(out)


def _reconfigure_stdio() -> None:
    """Print everything in a lossy encoding, so no text can crash the script."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _diff_problem(record_path: Path, promise: hardenrecord.PromiseEntry) -> str:
    diff_path = promise.diff_path
    diff = promise.diff
    if not diff_path or diff is None:
        return "no diff_path or metadata"
    target = record_path.parent
    try:
        # The strict loader has checked that the path is relative and contains no '..'.
        for part in Path(diff_path).parts:
            target /= part
            st = target.lstat()
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0):
                return f"diff file {diff_path!r} crosses a symlink or reparse point"
        if target == record_path.parent or not stat.S_ISREG(st.st_mode):
            return f"regular diff file {diff_path!r} does not exist"
        if os.path.samestat(st, record_path.stat()):
            return "diff_path names the record file itself"
        size = diff["bytes"]
        if not st.st_size or st.st_size != size:
            return f"diff file has {st.st_size} bytes and must match the positive promised size {size}"
        digest = hashlib.sha256()
        with target.open("rb") as stream:
            remaining = size
            while remaining:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    return "diff file has fewer bytes than promised"
                digest.update(chunk)
                remaining -= len(chunk)
            if stream.read(1):
                return "diff file has more bytes than promised"
    except FileNotFoundError:
        return f"diff file {diff_path!r} does not exist"
    except OSError:
        return f"diff file {diff_path!r} could not be checked"
    if digest.hexdigest() != diff["sha256"]:
        return f"diff file {diff_path!r} does not match the promise.diff sha256"
    return ""


def _runs(rows: list[dict]) -> tuple[GateRunRecord, ...]:
    return tuple(hardenrecord.gate_run_from_dict(row) for row in rows)


def _per_id(row: dict) -> PerIdRun:
    return PerIdRun(row["node_id"], row["arm"], row["seed"], row["answer"], row["detail"],
                    hardenrecord.gate_run_from_dict(row["run"]))


def _catches(rows: list[dict]) -> list[CatchRuns]:
    return [CatchRuns(row["rabbit_id"], row["node_id"], row["arm"], _per_id(row["rabbit"]),
                      _per_id(row["base_before"]), _per_id(row["base_after"])) for row in rows]


def _fresh_problem(promise: hardenrecord.PromiseEntry, seal: Seal) -> str:
    fresh = promise.proofs["fresh"]
    apply_errors = {row["rabbit_id"]: row["reason"] for row in fresh["not_applied"]}
    if len(apply_errors) != len(fresh["not_applied"]):
        return "Fresh_Rabbit application evidence names a rabbit twice"
    ids = {row["rabbit_id"] for row in promise.fresh_rabbits}
    if len(ids) != len(promise.fresh_rabbits):
        return "Fresh_Rabbit candidate IDs are repeated"
    if apply_errors.keys() - ids:
        return "Fresh_Rabbit application evidence names an unknown rabbit"
    candidates = []
    for row in promise.fresh_rabbits:
        rid = row["rabbit_id"]
        if row["accepted"] and not row["applied"]:
            return f"Fresh_Rabbit {rid!r} did not apply"
        if row["applied"] and rid in apply_errors:
            return f"Fresh_Rabbit {rid!r} has contradictory application evidence"
        candidates.append(proofs.FreshOutcome(rid, row["accepted"], _runs(row["runs"]),
                                              apply_errors.get(rid, ""), _runs(row["existing_runs"])))
    result = proofs.judge_fresh(candidates, seal, _catches(fresh["catches"]))
    if result.result != "passed":
        return f"Fresh_Rabbit CAUGHT proof: {result.reason}"
    if result.runs != _runs(fresh["runs"]):
        return "Fresh_Rabbit CAUGHT proof runs differ from the candidate runs"
    return ""


def _escape_problem(promise: hardenrecord.PromiseEntry, seal: Seal) -> str:
    escape = promise.proofs["escape"]
    shared = {}
    existing = {}
    for row in escape["rabbits"]:
        rid = row["rabbit_id"]
        if not row["passed"]:
            return f"an escape rabbit {rid!r} did not pass"
        if rid in shared:
            return f"escape rabbit {rid!r} appears twice"
        shared[rid] = _runs(row["runs"])
        existing[rid] = _runs(row["existing_runs"])
    if sorted(shared) != sorted(promise.escaped_rabbit_ids):
        return "escape proof does not cover the recorded rabbits"
    result = proofs.judge_escape(shared, seal, _catches(escape["catches"]), existing)
    if result.result != "passed":
        return f"escape proof: {result.reason}"
    if result.runs != _runs(escape["runs"]):
        return "escape proof runs differ from the recorded rabbit runs"
    return ""


def _proof_problem(promise: hardenrecord.PromiseEntry) -> str:
    base = promise.proofs["base"]
    seal = Seal(tuple(JudgeItem(**item) for item in base["seal"]))
    result = proofs.judge_base(_runs(base["runs"]), _runs(base["baseline_runs"]), seal,
                               [_per_id(row) for row in base["per_id_runs"]])
    if result.result != "passed":
        return f"base proof: {result.reason}"
    problem = _fresh_problem(promise, seal) or _escape_problem(promise, seal)
    if problem:
        return problem
    collateral = promise.proofs["collateral"]
    if len(collateral["runs"]) != len(collateral["reruns"]):
        return "collateral rerun count differs from the recorded runs"
    reruns = []
    for row, run in zip(collateral["reruns"], _runs(collateral["runs"])):
        if row["new_verdict"] != run.verdict:
            return "collateral verdict differs from the recorded run"
        reruns.append(proofs.Rerun(row["rabbit_id"], row["arm"], row["seed"],
                                   row["old_verdict"], run))
    result = proofs.judge_collateral(reruns)
    if result.result != "passed":
        return f"collateral proof: {result.reason}"
    return ""


def _promise_problem(promise: hardenrecord.PromiseEntry, base: Path) -> str:
    """Empty when ``promise`` passes the acceptance check, else the first reason it does not."""
    if not promise.selected:
        return "not selected"
    if promise.state != "CLOSED":
        return f"state is {promise.state}"
    for name in PROOF_NAMES:
        result = promise.proofs[name]["result"]
        if result != "passed":
            return f"{name} proof is {result}"
    return _diff_problem(base, promise) or _proof_problem(promise)


def check_record(record_path: Path) -> tuple[bool, list[str]]:
    """Return ``(passed, lines)`` for the record file. Never raises on a bad record."""
    record_path = Path(record_path)
    try:
        st = os.lstat(record_path)
    except OSError:  # missing (or unstatable): let the loader report it, keep its message
        st = None
    else:
        if stat.S_ISLNK(st.st_mode):
            return False, ["record rejected: --record names a symlink, not a regular file"]
        if not stat.S_ISREG(st.st_mode):
            return False, ["record rejected: --record is not a regular file"]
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
            problem = _promise_problem(promise, record_path)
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
    _reconfigure_stdio()
    parser = argparse.ArgumentParser(description="Check the cachetools hardener acceptance run.")
    parser.add_argument("--record", type=Path, default=Path(__file__).resolve().parent / RECORD_NAME,
                        help="path of harden-record.json (default: beside this script)")
    args = parser.parse_args(argv)
    passed, lines = check_record(args.record)
    safe_lines = [safe_line(line) for line in lines]
    for line in safe_lines:
        print(line)
    print(verdict_of(passed, safe_lines))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
