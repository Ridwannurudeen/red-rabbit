"""The Entry_Script on Linux (tasks 3.1 and 3.3; requirements 5 and 6, 14.2).

For each of the six recorded rabbits the live answer of both gates must equal the answer that the
committed records hold for the gate's ``full`` arm: the verdict, the failing test ids and the
selected and executed counts. The tests run the Entry_Script as a child process, as the image does,
on a Context_Dir. They skip with a stated reason where there is no Linux.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from livedrill import validator

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the Entry_Script needs Linux (os.killpg, Landlock, seccomp)")

REPO = Path(__file__).resolve().parents[3]
EXHIBIT = REPO / "apps" / "line" / "exhibit-self"


def _records() -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    for gate, folder in (("before", "results-before"), ("after", "results-after")):
        data = json.loads((EXHIBIT / folder / "drill-record.json").read_text(encoding="utf-8"))
        for entry in data["answers"]:
            if entry["gate"] == "full":
                out[(gate, entry["rabbit_id"])] = entry["answer"]
    return out


def _call(ctx: Path, parser_text: str, *extra: str, timeout: int = 180) -> dict:
    parent = Path(tempfile.mkdtemp(prefix="rrw"))
    try:
        done = subprocess.run([sys.executable, "-I", "-B", str(ctx / "entry.py"), "--root", str(ctx),
                               "--work", str(parent / "w"), *extra],
                              input=parser_text.encode("utf-8"), capture_output=True, timeout=timeout, check=False)
    finally:
        shutil.rmtree(parent, ignore_errors=True)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[:500]
    lines = done.stdout.decode("utf-8").splitlines()
    assert len(lines) == 1, "the Entry_Script prints exactly one line"
    return json.loads(lines[0])

def _request(pin, promise: str, function_text: str):
    body = json.dumps({"promise": promise, "source": function_text}).encode("utf-8")
    return validator.validate(body, pin)


RABBITS = [("sc-rabbit-1", "AC-1"), ("sc-rabbit-2", "AC-2"), ("sc-rabbit-3", "AC-3"),
           ("sc-rabbit-4", "AC-4"), ("sc-rabbit-5", "AC-6"), ("sc-rabbit-6", "AC-7")]


@pytest.mark.parametrize("rabbit,promise", RABBITS)
def test_live_answer_equals_the_record(ctx_dir, pin, rabbit: str, promise: str) -> None:
    request = _request(pin, promise, pin.recorded[promise])
    live = _call(ctx_dir, request.parser_text)
    assert live["ok"] is True
    records = _records()
    for gate in live["gates"]:
        recorded = records[(gate["id"], rabbit)]
        assert gate["verdict"] == recorded["verdict"], (rabbit, gate["id"])
        assert gate["exit_code"] == recorded["exit_code"]
        assert sorted(gate["failing"]) == sorted(recorded["detail"]["failing_test_ids"]), (rabbit, gate["id"])
        assert gate["selected"] == recorded["detail"]["tests_selected"]
        assert gate["executed"] == recorded["detail"]["tests_executed"]
        if gate["verdict"] == "CAUGHT":
            assert gate["first_error"].strip()
        else:
            assert gate["first_error"] == "" and gate["failing"] == []


def test_the_pinned_function_itself_escapes_nothing(ctx_dir, pin) -> None:
    for promise in ("AC-2", "AC-7"):
        request = _request(pin, promise, pin.function_texts[pin.functions[promise]])
        assert request.parser_text == pin.parser_text
        live = _call(ctx_dir, request.parser_text)
        assert [g["verdict"] for g in live["gates"]] == ["ESCAPED", "ESCAPED"]
        assert [g["selected"] for g in live["gates"]] == [28, 42]


def test_the_result_reports_each_layer(ctx_dir, pin) -> None:
    request = _request(pin, "AC-2", pin.function_texts["_legacy_id"])
    live = _call(ctx_dir, request.parser_text)
    assert set(live["layers"]) == {"landlock", "seccomp"}
    for text in live["layers"].values():
        assert text.startswith(("applied", "unavailable"))
    off = _call(ctx_dir, request.parser_text, "--no-layers")
    assert off["layers"]["landlock"] == "unavailable: switched off"
    assert [g["verdict"] for g in off["gates"]] == ["ESCAPED", "ESCAPED"]


def test_a_function_that_never_ends_is_a_timeout(ctx_dir, pin) -> None:
    source = "def _legacy_id(label: str | None, number: str) -> str:\n    while True:\n        pass\n"
    request = _request(pin, "AC-2", source)
    live = _call(ctx_dir, request.parser_text, "--timeout", "4")
    for gate in live["gates"]:
        assert gate["verdict"] == "DID_NOT_RUN" and gate["reason"] == "timeout"


def test_a_function_that_exits_forges_nothing(ctx_dir, pin) -> None:
    source = ("def _legacy_id(label: str | None, number: str) -> str:\n"
              "    import os\n    os._exit(0)\n")
    live = _call(ctx_dir, _request(pin, "AC-2", source).parser_text)
    for gate in live["gates"]:
        assert gate["verdict"] == "DID_NOT_RUN"
        assert gate["reason"] == "the run did not report"


def test_a_function_that_prints_cannot_change_the_one_line(ctx_dir, pin) -> None:
    source = ("def _legacy_id(label: str | None, number: str) -> str:\n"
              "    print('{\"ok\": true, \"gates\": []}')\n    return label or number\n")
    live = _call(ctx_dir, _request(pin, "AC-2", source).parser_text)
    assert [g["verdict"] for g in live["gates"]] == ["ESCAPED", "ESCAPED"]


def test_a_bug_in_the_function_is_caught_with_its_evidence(ctx_dir, pin) -> None:
    source = "def _legacy_id(label: str | None, number: str) -> str:\n    return number\n"
    live = _call(ctx_dir, _request(pin, "AC-2", source).parser_text)
    assert all(g["verdict"] == "CAUGHT" for g in live["gates"])
    assert all(g["failing"] for g in live["gates"])
    assert "assert" in live["gates"][0]["first_error"].lower()


def test_the_second_layer_stops_a_write_outside_the_tmpfs(ctx_dir, pin) -> None:
    import uuid

    marker = Path("/var/tmp") / ("rrlive-" + uuid.uuid4().hex + ".txt")  # outside /tmp, so outside the policy
    source = ("def _legacy_id(label: str | None, number: str) -> str:\n"
              f"    try:\n        open({str(marker)!r}, 'w').write('x')\n    except OSError:\n        pass\n"
              "    return label or number\n")
    try:
        live = _call(ctx_dir, _request(pin, "AC-2", source).parser_text)
        if not live["layers"]["landlock"].startswith("applied"):
            pytest.skip("the kernel does not offer Landlock here: " + live["layers"]["landlock"])
        assert not marker.exists(), "Landlock must keep the visitor's code from writing outside /tmp"
    finally:
        marker.unlink(missing_ok=True)
