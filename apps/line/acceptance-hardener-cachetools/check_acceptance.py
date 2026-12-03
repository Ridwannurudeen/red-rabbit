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
* a Fresh_Rabbit (accepted, applied) whose shared runs are all CAUGHT and whose catch in the
  fresh proof is real: the caught run answers ``caught`` with a ``CAUGHT``, non-zero-exit run, the
  ``base_before`` and ``base_after`` runs both answer ``executed`` with an ``ESCAPED`` run, and
  the caught node is in the base seal;
* every escaped rabbit ``passed``, and no collateral re-run went CAUGHT -> ESCAPED.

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
    from redrabbit.hardener import hardenrecord
except ImportError:  # run from a checkout without PYTHONPATH
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "skeleton"))
    from redrabbit.hardener import hardenrecord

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
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        code = ord(ch)
        if 0xD800 <= code <= 0xDBFF:  # possibly a high surrogate
            if i + 1 < n and 0xDC00 <= ord(text[i + 1]) <= 0xDFFF:  # a valid pair: keep it
                out.append(ch + text[i + 1])
                i += 2
                continue
            out.append(f"\\u{code:04x}")
        elif 0xDC00 <= code <= 0xDFFF:  # lone low surrogate
            out.append(f"\\u{code:04x}")
        elif code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:  # C0, DEL and C1 controls
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _reconfigure_stdio() -> None:
    """Print everything in a lossy encoding, so no text can crash the script."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _diff_problem(base: Path, promise: object) -> str:
    """Empty when the diff file is a regular, non-symlink file inside ``base`` that is not the
    record and matches ``promise.diff``, else the reason it does not."""
    diff_path = promise.diff_path
    if not diff_path:
        return "no diff_path"
    if diff_path == RECORD_NAME:
        return "diff_path names the record file itself, not a diff file"
    raw = base / diff_path
    try:
        target = raw.resolve()
        target.relative_to(base.resolve())
    except (OSError, ValueError, RuntimeError):
        return f"diff_path {diff_path!r} is not inside the record folder"
    try:
        st = os.lstat(raw)
    except OSError:
        return f"diff file {diff_path!r} does not exist"
    if stat.S_ISLNK(st.st_mode):
        return f"diff file {diff_path!r} is a symlink, not a regular file"
    if not target.is_file():
        return f"diff file {diff_path!r} does not exist"
    diff = promise.diff
    try:
        data = target.read_bytes()
    except OSError:
        return f"diff file {diff_path!r} could not be read"
    if diff is None:
        return "no diff metadata"
    if len(data) != diff["bytes"]:
        return (f"diff file {diff_path!r} has {len(data)} bytes, "
                f"the promise says {diff['bytes']}")
    if hashlib.sha256(data).hexdigest() != diff["sha256"]:
        return f"diff file {diff_path!r} does not match the promise.diff sha256"
    return ""


def _is_real_catch(catch: dict, seal_nodes: set[str]) -> tuple[bool, str]:
    """``(real, why)`` for one fresh catch, by the rule of Requirement 12.2.

    A catch counts only when its sealed id is in the seal, its rabbit run answers ``caught`` with
    a ``CAUGHT``, non-zero-exit run, and its ``base_before`` and ``base_after`` runs both answer
    ``executed`` with an ``ESCAPED`` run (the test failed alone on the rabbit tree, before and
    after, and passed alone on the base tree).
    """
    rabbit = catch["rabbit"]
    before = catch["base_before"]
    after = catch["base_after"]
    if rabbit["answer"] != "caught":
        return False, "the rabbit run does not answer caught"
    if rabbit["run"]["verdict"] != "CAUGHT":
        return False, "the caught run verdict is not CAUGHT"
    exit_code = rabbit["run"]["exit_code"]
    if not isinstance(exit_code, int) or exit_code == 0:
        return False, "the caught run has a zero or missing exit code"
    if before["answer"] != "executed" or before["run"]["verdict"] != "ESCAPED":
        return False, "the base_before run did not pass"
    if after["answer"] != "executed" or after["run"]["verdict"] != "ESCAPED":
        return False, "the base_after run did not pass"
    if catch["node_id"] not in seal_nodes:
        return False, "the caught node is not in the base seal"
    ids = {rabbit["node_id"], before["node_id"], after["node_id"]}
    if ids != {catch["node_id"]}:
        return False, "the rabbit, base_before and base_after runs name different nodes"
    return True, ""


def _fresh_problem(promise: object) -> str:
    """Empty when every accepted, applied Fresh_Rabbit is really caught, else the first reason."""
    usable = [r for r in promise.fresh_rabbits if r["accepted"] and r["applied"]]
    if not usable:
        return "no accepted, applied Fresh_Rabbit"
    seal_nodes = {item["node_id"] for item in promise.proofs["base"]["seal"]}
    catches = promise.proofs["fresh"]["catches"]
    by_id: dict[str, list[dict]] = {}
    for catch in catches:
        by_id.setdefault(catch["rabbit_id"], []).append(catch)
    for rabbit in usable:
        rid = rabbit["rabbit_id"]
        for run in rabbit["runs"]:
            if run["verdict"] != "CAUGHT":
                return f"fresh rabbit {rid!r} has a {run['verdict']} run, not CAUGHT"
        detail = "no catch"
        for catch in by_id.get(rid, []):
            ok, why = _is_real_catch(catch, seal_nodes)
            if ok:
                break
            detail = why
        else:
            return f"fresh rabbit {rid!r} is not CAUGHT: {detail}"
    return ""


def _cross_problem(promise: object) -> str:
    """Empty when the escape and collateral answers back their ``passed`` results, else a reason."""
    for rabbit in promise.proofs["escape"]["rabbits"]:
        if not rabbit["passed"]:
            return f"an escape rabbit {rabbit['rabbit_id']!r} did not pass"
    for rerun in promise.proofs["collateral"]["reruns"]:
        if rerun["old_verdict"] == "CAUGHT" and rerun["new_verdict"] == "ESCAPED":
            return f"a collateral rerun of {rerun['rabbit_id']!r} went CAUGHT to ESCAPED"
    return ""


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
    return (_diff_problem(base, promise) or _fresh_problem(promise)
            or _cross_problem(promise))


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
