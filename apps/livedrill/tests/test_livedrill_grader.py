"""The trusted grader's rules (task 8.2). The whole path through a container is in test_livedrill_entry.py."""

from __future__ import annotations

import io
import json
import struct

import pytest

from livedrill import grader, wire


def _phases(ids, call="passed", **override):
    return {i: {"setup": "passed", "call": call, "teardown": "passed", **override.get(i, {})} for i in ids}


IDS = ["t.py::t%d" % i for i in range(28)]


def test_all_calls_passing_is_escaped() -> None:
    got = grader.evaluate(28, IDS, _phases(IDS), 0, False)
    assert (got["verdict"], got["selected"], got["executed"], got["failing"]) == ("ESCAPED", 28, 28, [])


def test_a_failing_call_is_caught_with_its_id() -> None:
    phases = _phases(IDS)
    phases[IDS[3]]["call"] = "failed"
    got = grader.evaluate(28, IDS, phases, 1, False)
    assert got["verdict"] == "CAUGHT" and got["failing"] == [IDS[3]]


@pytest.mark.parametrize("case", ["missing_id", "duplicate_id", "skip", "setup_error", "teardown_error", "no_call",
                                  "fault", "no_exit", "inconsistent_exit", "extra_id"])
def test_an_incomplete_gate_did_not_run(case: str) -> None:
    ids, phases, code, fault = list(IDS), _phases(IDS), 0, False
    if case == "missing_id":
        ids = ids[:-1]
    elif case == "duplicate_id":
        ids = ids[:-1] + [ids[0]]
    elif case == "extra_id":
        ids = ids + ["t.py::extra"]
        phases["t.py::extra"] = _phases(["t.py::extra"])["t.py::extra"]
    elif case == "skip":
        phases[ids[0]]["call"] = "skipped"
    elif case == "setup_error":
        phases[ids[0]]["setup"] = "failed"
    elif case == "teardown_error":
        phases[ids[0]]["teardown"] = "failed"
    elif case == "no_call":
        del phases[ids[0]]["call"]
    elif case == "fault":
        fault = True
    elif case == "no_exit":
        code = None
    elif case == "inconsistent_exit":
        code = 1
    got = grader.evaluate(28, ids, phases, code, fault)
    assert got["verdict"] == "DID_NOT_RUN"


def _transport(reply):
    inp = io.BytesIO(wire.encode({"status": {"landlock": "a", "seccomp": "b"}}) + (wire.encode(reply) if reply is not None else b""))
    out = io.BytesIO()
    transport = grader.Transport(inp, out)
    transport.start()
    return transport, out


def test_a_valid_reply_is_rebuilt_as_plain_pinned_records() -> None:
    transport, out = _transport({"n": 1, "ok": True, "promises": [{"id": "AC-1", "text": "t", "source_line": 5}],
                                 "warnings": [{"message": "m", "lines": [2]}]})
    result = transport.parse("abc")
    assert type(result).__name__ == "ParseResult" and result.promises[0].source_line == 5
    assert result.warnings[0].lines == [2]
    assert wire.read_frame(io.BytesIO(out.getvalue())) == {"n": 1, "text": "abc"}
    assert transport.layers == {"landlock": "a", "seccomp": "b"}


def test_a_declared_parser_exception_is_a_fixed_local_failure() -> None:
    transport, _ = _transport({"n": 1, "ok": False, "error": wire.ERROR_TAG})
    with pytest.raises(grader.ParserFailure):
        transport.parse("x")
    assert transport.fault is False


@pytest.mark.parametrize("reply", [None, {"n": 9, "ok": True, "promises": [], "warnings": []}, {"n": 1, "ok": True}])
def test_a_transport_failure_is_sticky(reply) -> None:
    transport, _ = _transport(reply)
    for _ in range(2):  # the second call must fail too, even if a caller swallowed the first exception
        with pytest.raises(grader.ParserFailure):
            transport.parse("x")
    assert transport.fault is True
    assert grader.evaluate(28, IDS, _phases(IDS), 0, transport.fault)["verdict"] == "DID_NOT_RUN"


def test_an_oversized_reply_frame_is_a_fault() -> None:
    inp = io.BytesIO(wire.encode({"status": {"landlock": "a", "seccomp": "b"}}) + struct.pack(">I", wire.MAX_FRAME + 1))
    transport = grader.Transport(inp, io.BytesIO())
    transport.start()
    with pytest.raises(grader.ParserFailure):
        transport.parse("x")
    assert transport.fault


def test_the_shim_is_valid_and_exports_parse_requirements() -> None:
    namespace: dict = {}
    compile(grader.SHIM, "shim", "exec")
    assert "def parse_requirements(text)" in grader.SHIM and json.dumps(grader.COUNTS) == '{"before": 28, "after": 42}'
    del namespace
