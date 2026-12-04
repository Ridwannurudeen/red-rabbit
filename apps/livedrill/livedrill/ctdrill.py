"""The handler of ``POST /api/drill/cachetools``: a trusted mutation drill of cachetools.

    {"promise": "2.1", "line": 89, "rule": "change_comparison_operator", "arg": ">="}
    {"promise": "2.1", "line": 89, "rule": "offset_operand", "arg": 2, "index": 1}
    {"promise": "3.1", "recorded": true}
    {"promise": "2.1", "line": 89, "rule": "negate_condition", "preview": true}

The visitor sends no source code. ``arg`` is a whole number or an operator word of the rule's table,
``index`` picks the place on the line when the rule fits more than one (default 0), and ``preview``
asks only for the built diff (no container). The edit is built by trusted code (``ctmutate``), so the
unmodified upstream suite runs in the same process as the edit inside the container and its verdict
is trusted: CAUGHT when a test failed, ESCAPED when all 360 passed, DID_NOT_RUN otherwise.

The answer holds the fields of the parser drill (``ok``, ``promise``, ``function``, ``label``,
``seconds``, ``layers``, ``gates``) plus ``phases`` (``clean`` and ``mutant``, both arms each),
``rating`` for each arm, ``diff`` (the built diff, which holds only server-built text) and, for a
recorded rabbit, ``record`` (the committed failing tests and whether the live run matched them).

Route registration is the integration's: ``CtService.drill(body)`` returns ``(status, answer,
headers)`` exactly like ``service.Service.drill``. Pass the parser drill's ``Gate`` and its
``closed`` event so that the two drills share admission and shutdown, and a ``CtRunner`` built on
the parser runner's ``SlotAllocator`` so that they share the two container slots.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from typing import Protocol

from livedrill import config, ctconfig, ctmutate
from livedrill.ctpin import CtPin, load_ctpin
from livedrill.ctrunner import CtOutcome, arms
from livedrill.runner import CleanupUncertain
from livedrill.scrub import BadResult, _count, _seconds, scrub_text
from livedrill.service import Gate

LOG = logging.getLogger("livedrill")
_FIXED_REASONS = ("", *config.REASONS.values())
_KEYS_EDIT = {"promise", "line", "rule"}
_KEYS_OPTIONAL = {"arg", "index", "preview"}


class Runner(Protocol):
    def run_arms(self, requests: list) -> CtOutcome: ...


class Refused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _refuse_constant(_name: str) -> object:
    raise ValueError("not a JSON number")


def parse_body(body: bytes) -> dict:
    """The checked request object, or ``Refused``. Pure."""
    if len(body) > ctconfig.MAX_BODY_BYTES:
        raise Refused("too_large")
    try:
        obj = json.loads(body.decode("utf-8"), object_pairs_hook=_no_duplicates, parse_constant=_refuse_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refused("bad_json") from None
    if not isinstance(obj, dict):
        raise Refused("bad_json")
    keys = set(obj)
    if keys == {"promise", "recorded"}:
        if obj["recorded"] is not True:
            raise Refused("bad_json")
        return obj
    if not (_KEYS_EDIT <= keys <= _KEYS_EDIT | _KEYS_OPTIONAL):
        raise Refused("bad_json")
    if "preview" in obj and obj["preview"] is not True:
        raise Refused("bad_json")
    if "index" in obj and (type(obj["index"]) is not int or not 0 <= obj["index"] < ctconfig.MAX_INDEX_PROBE):
        raise Refused("bad_json")
    if "arg" in obj and not (type(obj["arg"]) is int or isinstance(obj["arg"], str)):
        raise Refused("bad_arg")
    return obj


def build(pin: CtPin, obj: dict) -> ctmutate.Mutant:
    try:
        if obj.get("recorded") is True:
            return ctmutate.recorded_mutant(pin, obj["promise"])
        return ctmutate.build_mutant(pin, obj["promise"], obj["line"], obj["rule"], obj.get("arg"), obj.get("index", 0))
    except ctmutate.Refused as exc:
        raise Refused(exc.code) from None


def shape_gate(raw: object, arm: str, name: str) -> dict:
    """One arm's gate from the container's line: known keys, known types, every text cleaned. Every
    failing id is kept (up to the roster size): for cachetools the full set is the evidence."""
    if not isinstance(raw, dict) or raw.get("id") != arm or raw.get("name") != name:
        raise BadResult("gate")
    verdict = raw.get("verdict")
    if verdict not in config.VERDICTS:
        raise BadResult("verdict")
    failing = raw.get("failing")
    if not isinstance(failing, list) or not all(isinstance(i, str) for i in failing) or len(failing) > ctconfig.MAX_FAILING_TESTS:
        raise BadResult("failing")
    exit_code = raw.get("exit_code")
    if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int) or not -300 <= exit_code <= 300):
        raise BadResult("exit")
    return {
        "id": arm, "name": name, "verdict": verdict,
        "reason": raw.get("reason") if raw.get("reason") in _FIXED_REASONS else config.REASONS["noreport"],
        "failing": [scrub_text(i, ctconfig.MAX_TEST_ID_CHARS).replace("\n", " ") for i in failing],
        "first_error": config.FAILED_TEST_TEXT if failing and verdict == "CAUGHT" else "",
        "selected": _count(raw.get("selected")), "executed": _count(raw.get("executed")),
        "exit_code": exit_code, "seconds": _seconds(raw.get("seconds")),
    }


def shape(outcome: CtOutcome) -> dict[str, list[dict]]:
    if outcome.reason or set(outcome.phases) != set(ctconfig.PHASES):
        raise BadResult("phases")
    out: dict[str, list[dict]] = {}
    for phase in ctconfig.PHASES:
        gates = outcome.phases[phase]
        if not isinstance(gates, list) or len(gates) != len(ctconfig.GATES):
            raise BadResult("gates")
        out[phase] = [shape_gate(g, a, n) for g, (a, n) in zip(gates, ctconfig.GATES)]
    return out


def ratings(phases: dict[str, list[dict]], roster: int = ctconfig.ROSTER_COUNT) -> list[dict]:
    """The rating of each arm: the mutant's verdict counts only when the clean pin passed in that arm,
    with every test of the roster selected and executed."""
    out = []
    for clean, mutant in zip(phases["clean"], phases["mutant"]):
        if clean["verdict"] != "ESCAPED" or clean["selected"] != roster or clean["executed"] != roster:
            rating, why = "NOT RATED", "The clean pin did not pass in this arm, so the answer on the change is not rated."
        else:
            rating = ctconfig.RATINGS[mutant["verdict"]]
            why = {"AWAKE": "A test failed on the change: the gate caught it.",
                   "ASLEEP": "Every test passed on the change: it escaped this gate.",
                   "NOT RATED": "The run on the change did not complete."}[rating]
        out.append({"id": mutant["id"], "rating": rating, "why": why})
    return out


def compare_record(pin: CtPin, promise: str, mutant: list[dict]) -> dict:
    row = pin.recorded[promise]
    optional = set(row.get("optional", []))
    out = {"rabbit": row["rabbit"], "arms": []}
    for gate in mutant:
        want = set(row["failing"][gate["id"]])
        live = set(gate["failing"])
        caught = gate["verdict"] == "CAUGHT"
        same = caught and live == want  # an exact match of this arm's record, nothing less
        varies = caught and not same and (live ^ want) <= optional  # only the reviewed flaky id differs
        result = "match" if same else "known variation" if varies else "differs"
        out["arms"].append({"id": gate["id"], "recorded_failing": sorted(want), "matches": same, "result": result})
    out["optional"] = sorted(optional)
    return out


class CtService:
    """What the handler needs: the pin, the runner, the shared gate and a clock. Holds no request."""

    def __init__(self, pin: CtPin, runner: Runner, gate: Gate | None = None,
                 clock: Callable[[], float] = time.monotonic, fatal: Callable[[], None] | None = None,
                 closed: threading.Event | None = None) -> None:
        self.pin, self.runner, self.gate, self.clock = pin, runner, gate or Gate(), clock
        self.fatal = fatal or _exit_nonzero
        self.closed = closed or threading.Event()
        self.validating = threading.BoundedSemaphore(ctconfig.MAX_VALIDATING)

    @staticmethod
    def _fail(code: str, status: int | None = None) -> tuple[int, dict, dict[str, str]]:
        headers = {"Retry-After": str(config.RETRY_AFTER_SECONDS)} if code == "busy" else {}
        return status or ctconfig.STATUS.get(code, 503), {"ok": False, "error": ctconfig.MESSAGES[code]}, headers

    def drill(self, body: bytes) -> tuple[int, dict, dict[str, str]]:
        if not self.validating.acquire(blocking=False):
            return self._fail("busy")
        try:
            obj = parse_body(body)
            mutant = build(self.pin, obj)
        except Refused as exc:
            return self._fail(exc.code)
        finally:
            self.validating.release()
        p = self.pin.promises[mutant.promise]
        head = {"ok": True, "promise": mutant.promise, "function": p.label, "file": p.file, "label": ctconfig.LABEL,
                "recorded": mutant.recorded, "diff": mutant.diff,
                "proposal": None if mutant.recorded else {"line": mutant.line, "rule": mutant.rule, "index": mutant.index,
                                                          "arg": mutant.arg}}
        if obj.get("preview") is True:
            return 200, {**head, "preview": True}, {}
        what = "recorded" if mutant.recorded else f"{mutant.rule}@{mutant.line}"
        if self.closed.is_set() or not self.gate.enter():
            LOG.info("%s", self._line(mutant.promise, what, "busy", 0.0))
            return self._fail("busy")
        started = self.clock()
        if self.closed.is_set():
            self.gate.leave()
            return self._fail("busy")
        try:
            outcome = self.runner.run_arms(arms(mutant.file, mutant.edited))
        except Exception as exc:
            self.closed.set()  # a container may still exist: its slot stays taken and admission closes
            LOG.info("%s", self._line(mutant.promise, what, "cleanup-uncertain" if isinstance(exc, CleanupUncertain) else "runner-error", 0.0))
            self.fatal()
            return self._fail("failed", 503)
        self.gate.leave()
        seconds = round(self.clock() - started, 1)
        try:
            phases = shape(outcome)
        except BadResult:
            LOG.info("%s", self._line(mutant.promise, what, "error", seconds))
            return self._fail("failed", 502)
        LOG.info("%s", self._line(mutant.promise, what, ",".join(g["verdict"] for ph in ctconfig.PHASES for g in phases[ph]), seconds))
        answer = {**head, "seconds": seconds, "layers": dict(ctconfig.LAYERS), "gates": phases["mutant"],
                  "phases": phases, "rating": ratings(phases, self.pin.roster_count)}
        if mutant.recorded:
            answer["record"] = compare_record(self.pin, mutant.promise, phases["mutant"])
        return 200, answer, {}

    @staticmethod
    def _line(promise: str, what: str, verdicts: str, seconds: float) -> str:
        return f"run cachetools promise={promise} edit={what} verdicts={verdicts} seconds={seconds}"


def _exit_nonzero() -> None:
    os._exit(3)


# ------------------------------------------------------------------ page data

def page_data(pin: CtPin) -> dict:
    """What the page builder needs: each promise's pinned lines, its legal proposals with the diff of
    each default, the recorded diffs and failing tests. The page builder is in the skeleton and
    never imports this package: it reads this JSON."""
    rules = {}
    out: dict = {"format": "rr-ctdrill-page/1", "endpoint": ctconfig.ENDPOINT.lstrip("/"),
                 "upstream": {k: pin.manifest["upstream"][k] for k in ("name", "commit", "licence", "copyright")},
                 "roster": {"count": pin.roster_count, "fingerprint": pin.roster_fingerprint}, "promises": []}
    for pid, p in pin.promises.items():
        proposals = []
        for row in ctmutate.legal_proposals(pin, pid):
            arg = (row["arg"].get("default") or None) if row["arg"]["kind"] == "operator" else None
            m = ctmutate.build_mutant(pin, pid, row["line"], row["rule"], arg, row["index"])
            proposals.append({**row, "diff": m.diff})
            rules[row["rule"]] = True
        rec = pin.recorded[pid]
        out["promises"].append({
            "id": pid, "function": p.label, "file": p.file, "body_line": p.body_line, "end_line": p.end_line,
            "lines": ctmutate.pinned_lines(pin, pid), "proposals": proposals,
            "recorded": {"rabbit": rec["rabbit"], "diff": pin.diffs[rec["diff"]], "failing": rec["failing"],
                         "optional": rec.get("optional", [])},
        })
    out["rules"] = sorted(rules)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m livedrill.ctdrill", description="Write the page data of the cachetools drill.")
    parser.add_argument("--context", required=True, help="the cachetools Context_Dir")
    parser.add_argument("--page-data", required=True, help="the JSON file to write")
    args = parser.parse_args(argv)
    data = page_data(load_ctpin(args.context))
    with open(args.page_data, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=1, sort_keys=True, ensure_ascii=True)
        handle.write("\n")
    print(f"page data: {sum(len(p['proposals']) for p in data['promises'])} proposals")
    return 0


if __name__ == "__main__":
    sys.exit(main())
