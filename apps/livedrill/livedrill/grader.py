"""The trusted grader: one process for each gate, outside the candidate container.

``python grader.py --ctx <Context_Dir> --gate before|after --work <folder>``

The channel to the candidate worker is standard input (replies) and standard output (requests),
relayed by the supervisor. The verdict goes out on standard error, as one JSON line. At start the
grader moves those three descriptors to private ones and points 0, 1 and 2 at /dev/null, so nothing
the test suite prints reaches a pipe.

It builds a tree from the verified Context_Dir (the pinned tests, the exhibit's ``pytest.ini``, the
hardened tests for "after"), replaces ``redrabbit.parser`` by a shim whose ``parse_requirements``
sends the text to the worker and rebuilds plain pinned record objects from the checked reply, and
runs the unmodified suite with pytest and Hypothesis (full arm, seed zero) in this process. A small
plugin keeps the collected test ids and every setup, call and teardown outcome in memory.

A gate is complete only when the expected number of distinct ids was collected and each had one
completed call with a successful setup and teardown, no skip, and no transport fault. All calls
passing is ESCAPED, a failing call is CAUGHT, and everything else is DID_NOT_RUN. Standard library,
pytest and Hypothesis only.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

try:
    from . import wire
except ImportError:  # started as a script: the file next to it
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import wire  # noqa: E402

COUNTS = {"before": 28, "after": 42}
# SHA-256 of the sorted collected node ids, one per line, from a clean ``pytest --collect-only`` of
# each verified tree with this grader's root and selection settings (fix round R2, item 3).
FINGERPRINTS = {"before": "7426a8b4ab98aae2ae2d23ff37a2498201b17c32060ba1d19690ed7a8edee072",
                "after": "73549d6701d5bd152f7b318a578cddf8d2da8b310e176debbcf35b9a51d03f75"}
NAMES = {"before": "Tests before", "after": "Tests after"}
FIXED_ERROR = "The test failed on this submission."
SHIM = '''"""The grader's stand-in for redrabbit.parser."""
import sys

from redrabbit.records import ParseResult, ParseWarning, Promise  # noqa: F401


def parse_requirements(text):
    return sys.modules["rr_grader_transport"].parse(text)
'''


class ParserFailure(Exception):
    """The candidate's parser raised: a fixed local failure of the one call."""


class Transport:
    """One outstanding request at a time. Any fault is sticky: the gate then cannot be complete."""

    def __init__(self, inp, out) -> None:
        self.inp, self.out, self.budget = inp, out, wire.Budget()
        self.number = 0
        self.fault = False
        self.layers = {"landlock": "", "seccomp": ""}

    def start(self) -> None:
        try:
            self.layers = wire.check_status(wire.read_frame(self.inp, self.budget))
        except wire.WireError:
            self.fault = True

    def parse(self, text: str):
        from redrabbit.records import ParseResult, ParseWarning, Promise

        if self.fault:
            raise ParserFailure("transport")
        self.number += 1
        try:
            wire.write_frame(self.out, {"n": self.number, "text": text}, self.budget)
            body = wire.check_reply(wire.read_frame(self.inp, self.budget), self.number)
        except wire.WireError:
            self.fault = True
            raise ParserFailure("transport") from None
        if body is None:
            raise ParserFailure("parser")
        return ParseResult(
            promises=[Promise(id=p["id"], text=p["text"], source_line=p["source_line"]) for p in body["promises"]],
            warnings=[ParseWarning(message=w["message"], lines=list(w["lines"])) for w in body["warnings"]])


class Observer:
    """The pytest plugin: collected ids and each phase's outcome, in memory."""

    def __init__(self) -> None:
        self.ids: list[str] = []
        self.phases: dict[str, dict[str, str]] = {}

    def pytest_collection_finish(self, session) -> None:
        self.ids = [item.nodeid for item in session.items]  # after -k deselection

    def pytest_runtest_logreport(self, report) -> None:
        phase = self.phases.setdefault(report.nodeid, {})
        key = report.when
        if key in phase:
            phase[key] = "duplicate"
        elif report.skipped or hasattr(report, "wasxfail"):
            phase[key] = "skipped"
        else:
            phase[key] = report.outcome


def fingerprint(ids) -> str:
    return hashlib.sha256("\n".join(sorted(set(ids))).encode("utf-8")).hexdigest()


def evaluate(expected: int, ids: list[str], phases: dict[str, dict[str, str]], exit_code: int | None,
             fault: bool, expected_print: str) -> dict:
    """The gate's verdict from what was observed. Pure, so the rules can be tested one by one."""
    out = {"verdict": "DID_NOT_RUN", "reason": "the run did not report", "failing": [], "selected": len(ids),
           "executed": 0}
    if fault or exit_code is None or len(set(ids)) != len(ids) or len(ids) != expected \
            or fingerprint(ids) != expected_print or set(phases) != set(ids):
        return out
    failing: list[str] = []
    for ident in ids:
        phase = phases.get(ident, {})
        if set(phase) != {"setup", "call", "teardown"} or phase["setup"] != "passed" or phase["teardown"] != "passed" \
                or phase["call"] not in ("passed", "failed"):
            return out
        if phase["call"] == "failed":
            failing.append(ident)
    out["executed"] = expected
    if failing and exit_code == 1:
        return {**out, "verdict": "CAUGHT", "reason": "", "failing": failing}
    if not failing and exit_code == 0:
        return {**out, "verdict": "ESCAPED", "reason": ""}
    return out


def build_tree(ctx: str, work: str, gate: str) -> str:
    tree = os.path.join(work, gate)
    shutil.copytree(os.path.join(ctx, "tree"), tree, symlinks=False)
    setup = "setup" if gate == "before" else "setup-after"
    shutil.copyfile(os.path.join(ctx, setup, "pytest.ini"), os.path.join(tree, "pytest.ini"))
    if gate == "after":
        shutil.copyfile(os.path.join(ctx, "after", "test_parser.py"), os.path.join(tree, "skeleton", "tests", "test_parser.py"))
    with open(os.path.join(tree, "skeleton", "redrabbit", "parser.py"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(SHIM)
    return tree


def grade(ctx: str, gate: str, work: str, inp, out) -> dict:
    started = time.monotonic()
    transport = Transport(inp, out)
    transport.start()
    tree = build_tree(ctx, work, gate)
    sys.modules["rr_grader_transport"] = transport  # type: ignore[assignment]
    os.environ["HYPOTHESIS_STORAGE_DIRECTORY"] = os.path.join(work, "hypothesis")
    os.environ["PYTHONHASHSEED"] = "0"
    home = os.path.join(work, "home")
    os.makedirs(home, exist_ok=True)
    for key in ("TMPDIR", "TEMP", "TMP", "HOME", "USERPROFILE"):
        os.environ[key] = home  # pytest, Hypothesis and tempfile write only inside the scratch
    tempfile.tempdir = home
    sys.path.insert(0, os.path.join(tree, "skeleton"))
    os.chdir(tree)
    import pytest

    observer = Observer()
    code: int | None
    try:
        code = int(pytest.main(["--rootdir=" + tree, "--confcutdir=" + tree, "--hypothesis-seed=0", "-p", "no:cacheprovider",
                                "-q", tree], plugins=[observer]))
    except BaseException:
        code = None
    result = evaluate(COUNTS[gate], observer.ids, observer.phases, code, transport.fault, FINGERPRINTS[gate])
    return {"id": gate, "name": NAMES[gate], "verdict": result["verdict"], "reason": result["reason"],
            "failing": result["failing"], "first_error": FIXED_ERROR if result["failing"] else "",
            "selected": result["selected"], "executed": result["executed"], "exit_code": code,
            "seconds": round(time.monotonic() - started, 2), "layers": transport.layers}


def main(argv: list[str]) -> int:
    args = dict(zip(argv[::2], argv[1::2]))
    ctx, gate = args.get("--ctx", ""), args.get("--gate", "")
    if gate not in COUNTS or not os.path.isdir(ctx) or len(argv) % 2 or set(args) != {"--ctx", "--gate", "--work"} \
            or not os.path.isdir(args["--work"]):
        return 2
    inp = os.fdopen(os.dup(0), "rb", buffering=0)
    out = os.fdopen(os.dup(1), "wb", buffering=0)
    verdict = os.fdopen(os.dup(2), "wb", buffering=0)
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    work = os.path.abspath(args["--work"])  # made and deleted by the supervisor, never by this process
    try:
        gate_answer = grade(os.path.abspath(ctx), gate, work, inp, out)
    except Exception:
        return 1
    finally:
        os.chdir(os.path.dirname(os.path.abspath(__file__)))
    verdict.write((json.dumps({"ok": True, "gate": gate_answer}, separators=(",", ":")) + "\n").encode("utf-8"))
    verdict.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
