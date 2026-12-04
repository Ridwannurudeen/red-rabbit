"""The handler of ``POST /api/drill/cachetools`` (milestone 2), with a fake runner: the body rules, the
fixed messages, the answer fields, the ratings, the record comparison and the shared admission."""

from __future__ import annotations

import json
import threading

import pytest

from livedrill import config, ctconfig, ctdrill
from livedrill.ctdrill import CtService, Refused, parse_body, ratings
from livedrill.ctrunner import CtOutcome
from livedrill.runner import CleanupUncertain
from livedrill.service import Gate

PARSER_FIELDS = {"ok", "promise", "function", "label", "seconds", "layers", "gates"}


def gate(arm: str, verdict: str, failing=(), reason: str = "") -> dict:
    return {"id": arm, "name": dict(ctconfig.GATES)[arm], "verdict": verdict, "reason": reason, "failing": list(failing),
            "first_error": "", "selected": 360, "executed": 360 if verdict != "DID_NOT_RUN" else 0,
            "exit_code": {"ESCAPED": 0, "CAUGHT": 1}.get(verdict), "seconds": 1.25, "mutant_sha256": "ab"}


class FakeRunner:
    def __init__(self, mutant=("CAUGHT", "CAUGHT"), clean=("ESCAPED", "ESCAPED"), failing=("tests/test_x.py::T::a",),
                 error: Exception | None = None) -> None:
        self.mutant, self.clean, self.failing, self.error = mutant, clean, failing, error
        self.requests: list = []

    def run_arms(self, requests):
        self.requests.append(requests)
        if self.error:
            raise self.error
        arms = [a for a, _ in ctconfig.GATES]
        return CtOutcome(phases={
            "clean": [gate(a, v) for a, v in zip(arms, self.clean)],
            "mutant": [gate(a, v, self.failing if v == "CAUGHT" else ()) for a, v in zip(arms, self.mutant)]})


def body(obj) -> bytes:
    return json.dumps(obj).encode("utf-8")


def edit_of(ct_pin, promise: str = "2.1") -> dict:
    from livedrill import ctmutate

    row = next(r for r in ctmutate.legal_proposals(ct_pin, promise) if r["rule"] == "negate_condition")
    return {"promise": promise, "line": row["line"], "rule": row["rule"]}


# ------------------------------------------------------------------ the body (no pin needed)

@pytest.mark.parametrize("raw,code", [
    (b"", "bad_json"), (b"[]", "bad_json"), (b"{", "bad_json"), (b"\xff", "bad_json"),
    (b'{"promise":"1.1","line":1,"rule":"x","rule":"y"}', "bad_json"),
    (b'{"promise":"1.1","line":1}', "bad_json"),
    (b'{"promise":"1.1","line":1,"rule":"x","source":"def f(): pass"}', "bad_json"),
    (b'{"promise":"1.1","recorded":false}', "bad_json"),
    (b'{"promise":"1.1","recorded":1}', "bad_json"),
    (b'{"promise":"1.1","recorded":true,"line":1}', "bad_json"),
    (b'{"promise":"1.1","line":1,"rule":"x","index":-1}', "bad_json"),
    (b'{"promise":"1.1","line":1,"rule":"x","index":99}', "bad_json"),
    (b'{"promise":"1.1","line":1,"rule":"x","preview":1}', "bad_json"),
    (b'{"promise":"1.1","line":1,"rule":"x","arg":NaN}', "bad_json"),
    (b'{"promise":"1.1","line":1,"rule":"x","arg":1.5}', "bad_arg"),
    (b'{"promise":"1.1","line":1,"rule":"x","arg":[1]}', "bad_arg"),
    (b"{" + b" " * 600 + b"}", "too_large"),
])
def test_a_bad_body_is_refused_with_its_code(raw: bytes, code: str) -> None:
    with pytest.raises(Refused) as caught:
        parse_body(raw)
    assert caught.value.code == code
    assert code in ctconfig.MESSAGES and code in ctconfig.STATUS


def test_every_message_is_fixed_text() -> None:
    for text in ctconfig.MESSAGES.values():
        assert isinstance(text, str) and "{" not in text and "%" not in text


# ------------------------------------------------------------------ the service

def test_an_edit_runs_four_arms_and_answers_the_parser_fields_and_both_phases(ct_pin) -> None:
    fake = FakeRunner()
    status, answer, headers = CtService(ct_pin, fake).drill(body(edit_of(ct_pin)))
    assert status == 200 and headers == {}
    assert PARSER_FIELDS <= set(answer)
    assert answer["label"] == config.LIVE_LABEL and answer["function"] == "Cache.__setitem__"
    assert [g["id"] for g in answer["gates"]] == ["examples", "full"]
    assert set(answer["phases"]) == {"clean", "mutant"} and answer["gates"] == answer["phases"]["mutant"]
    assert [r["rating"] for r in answer["rating"]] == ["AWAKE", "AWAKE"]
    assert answer["diff"].startswith("--- a/src/cachetools/__init__.py") and "not (" in answer["diff"]
    assert answer["recorded"] is False and answer["proposal"]["rule"] == "negate_condition"
    assert "mutant_sha256" not in answer["gates"][0]  # only known keys leave the service
    [reqs] = fake.requests
    assert [(r.phase, r.arm) for r in reqs] == [("clean", "examples"), ("clean", "full"), ("mutant", "examples"), ("mutant", "full")]
    assert reqs[0].source is None and reqs[2].file == "src/cachetools/__init__.py"
    assert reqs[2].source.encode("utf-8") != ct_pin.files["src/cachetools/__init__.py"]


def test_a_preview_builds_the_diff_and_runs_nothing(ct_pin) -> None:
    fake = FakeRunner()
    status, answer, _ = CtService(ct_pin, fake).drill(body({**edit_of(ct_pin), "preview": True}))
    assert status == 200 and answer["preview"] is True and answer["diff"] and fake.requests == []
    assert "gates" not in answer


def test_a_recorded_rabbit_is_compared_with_the_record(ct_pin) -> None:
    want = ct_pin.recorded["1.1"]["failing"]["full"]
    status, answer, _ = CtService(ct_pin, FakeRunner(failing=tuple(want))).drill(body({"promise": "1.1", "recorded": True}))
    assert status == 200 and answer["recorded"] is True and answer["proposal"] is None
    assert answer["record"]["rabbit"] == "ct-rabbit-1"
    assert [a["matches"] for a in answer["record"]["arms"]] == [True, True]
    status, answer, _ = CtService(ct_pin, FakeRunner(failing=("tests/other.py::X::y",))).drill(body({"promise": "1.1", "recorded": True}))
    assert [a["matches"] for a in answer["record"]["arms"]] == [False, False]


def test_the_optional_id_of_rabbit_2_1_may_differ_and_nothing_else(ct_pin) -> None:
    examples = ct_pin.recorded["2.1"]["failing"]["examples"]
    full = ct_pin.recorded["2.1"]["failing"]["full"]
    out = ctdrill.compare_record(ct_pin, "2.1", [gate("examples", "CAUGHT", examples), gate("full", "CAUGHT", full)])
    assert [a["matches"] for a in out["arms"]] == [True, True]  # each arm equals its own record
    out = ctdrill.compare_record(ct_pin, "2.1", [gate("examples", "CAUGHT", full), gate("full", "CAUGHT", examples)])
    assert [a["result"] for a in out["arms"]] == ["known variation", "known variation"]  # the flaky id: never a match
    out = ctdrill.compare_record(ct_pin, "2.1", [gate("examples", "CAUGHT", full[1:]), gate("full", "CAUGHT", full[1:])])
    assert [a["matches"] for a in out["arms"]] == [False, False]


@pytest.mark.parametrize("clean,mutant,want", [
    (("ESCAPED", "ESCAPED"), ("CAUGHT", "ESCAPED"), ["AWAKE", "ASLEEP"]),
    (("ESCAPED", "CAUGHT"), ("CAUGHT", "CAUGHT"), ["AWAKE", "NOT RATED"]),
    (("ESCAPED", "ESCAPED"), ("DID_NOT_RUN", "CAUGHT"), ["NOT RATED", "AWAKE"]),
    (("DID_NOT_RUN", "DID_NOT_RUN"), ("CAUGHT", "CAUGHT"), ["NOT RATED", "NOT RATED"]),
])
def test_an_arm_is_rated_only_when_its_clean_pin_passed(clean, mutant, want) -> None:
    arms = [a for a, _ in ctconfig.GATES]
    phases = {"clean": [gate(a, v) for a, v in zip(arms, clean)], "mutant": [gate(a, v) for a, v in zip(arms, mutant)]}
    assert [r["rating"] for r in ratings(phases)] == want


def test_a_refused_proposal_answers_a_fixed_message_and_runs_nothing(ct_pin) -> None:
    fake = FakeRunner()
    service = CtService(ct_pin, fake)
    for obj, code in (({"promise": "7.7", "recorded": True}, "bad_promise"),
                      ({"promise": "2.1", "line": 1, "rule": "negate_condition"}, "bad_line"),
                      ({"promise": "2.1", "line": 80, "rule": "rename_local"}, "bad_rule")):
        status, answer, _ = service.drill(body(obj))
        assert (status, answer) == (ctconfig.STATUS[code], {"ok": False, "error": ctconfig.MESSAGES[code]})
    assert fake.requests == []


def test_a_full_gate_answers_busy_with_retry_after(ct_pin) -> None:
    shared = Gate(running=1, waiting=0)
    assert shared.enter()
    status, answer, headers = CtService(ct_pin, FakeRunner(), gate=shared).drill(body(edit_of(ct_pin)))
    assert status == 503 and answer["error"] == ctconfig.MESSAGES["busy"] and "Retry-After" in headers


def test_an_uncertain_cleanup_closes_admission_and_keeps_the_gate_slot(ct_pin) -> None:
    fatal = []
    closed = threading.Event()
    shared = Gate(running=2, waiting=0)
    service = CtService(ct_pin, FakeRunner(error=CleanupUncertain("x")), gate=shared, fatal=lambda: fatal.append(1), closed=closed)
    status, answer, _ = service.drill(body(edit_of(ct_pin)))
    assert status == 503 and answer["error"] == config.MESSAGES["failed"] and fatal == [1] and closed.is_set()
    assert shared.counts() == (1, 0)  # the slot is not given back
    status, _, _ = service.drill(body(edit_of(ct_pin)))
    assert status == 503


def test_a_bad_runner_answer_is_502(ct_pin) -> None:
    class Bad(FakeRunner):
        def run_arms(self, requests):
            return CtOutcome(phases={"clean": [], "mutant": []})

    status, answer, _ = CtService(ct_pin, Bad()).drill(body(edit_of(ct_pin)))
    assert status == 502 and answer == {"ok": False, "error": config.MESSAGES["failed"]}


def test_every_failing_id_is_kept_and_cleaned() -> None:
    ids = [f"tests/test_{i}.py::T::t" for i in range(50)] + ["tests/a.py::T::b\x07/home/x"]
    shaped = ctdrill.shape_gate({**gate("full", "CAUGHT", ids)}, "full", "Tests, full")
    assert len(shaped["failing"]) == 51 and "\x07" not in shaped["failing"][-1] and "/home/" not in shaped["failing"][-1]
    with pytest.raises(ctdrill.BadResult):
        ctdrill.shape_gate({**gate("full", "CAUGHT"), "verdict": "MAYBE"}, "full", "Tests, full")


def test_the_log_line_holds_no_request_text(ct_pin, caplog) -> None:
    caplog.set_level("INFO", logger="livedrill")
    CtService(ct_pin, FakeRunner()).drill(body(edit_of(ct_pin)))
    [line] = [r.getMessage() for r in caplog.records]
    assert line.startswith("run cachetools promise=2.1 edit=negate_condition@") and "verdicts=ESCAPED,ESCAPED,CAUGHT,CAUGHT" in line


def test_the_page_data_lists_every_promise_with_lines_proposals_and_diffs(ct_pin) -> None:
    data = ctdrill.page_data(ct_pin)
    assert data["endpoint"] == "api/drill/cachetools" and [p["id"] for p in data["promises"]] == ["1.1", "2.1", "3.1", "4.1"]
    for p in data["promises"]:
        assert p["lines"][0]["text"].lstrip().startswith("def ") and p["proposals"]
        assert all(r["diff"].startswith("--- a/" + p["file"]) for r in p["proposals"])
        assert p["recorded"]["diff"].startswith("diff --git")


def test_the_committed_page_data_is_current(ct_pin) -> None:
    from ctsupport import APP

    committed = json.loads((APP / "cachetools-context" / "page-data.json").read_text(encoding="utf-8"))
    assert committed == json.loads(json.dumps(ctdrill.page_data(ct_pin), sort_keys=True))
