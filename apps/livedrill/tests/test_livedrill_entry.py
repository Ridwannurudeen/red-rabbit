"""The whole gate path without Docker (tasks 3.3 and 8.3; requirements 5 and 6, 14.2).

The Runner starts the candidate worker as a plain child process in place of ``docker run`` and the
trusted grader as it does in production, relays between them and reads the verdict pipe. For each of
the six recorded rabbits the answer of both gates must equal the committed record's ``full`` arm: the
verdict, the exit code, the failing test ids and the selected and executed counts. The unchanged
parser must pass 28 of 28 and 42 of 42.
"""

from __future__ import annotations

import atexit
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from livedrill import config, validator
from livedrill.runner import DockerRunner
from livedrill.scrub import shape_result

REPO = Path(__file__).resolve().parents[3]
EXHIBIT = REPO / "apps" / "line" / "exhibit-self"
RABBITS = [("sc-rabbit-1", "AC-1"), ("sc-rabbit-2", "AC-2"), ("sc-rabbit-3", "AC-3"),
           ("sc-rabbit-4", "AC-4"), ("sc-rabbit-5", "AC-6"), ("sc-rabbit-6", "AC-7")]


def _records() -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    for gate, folder in (("before", "results-before"), ("after", "results-after")):
        data = json.loads((EXHIBIT / folder / "drill-record.json").read_text(encoding="utf-8"))
        for entry in data["answers"]:
            if entry["gate"] == "full":
                out[(gate, entry["rabbit_id"])] = entry["answer"]
    return out


def _private_scratch() -> str:
    path = tempfile.mkdtemp(prefix="rrs")
    atexit.register(shutil.rmtree, path, True)
    return path


def make_runner(ctx: Path, layers: bool = False, **kwargs) -> DockerRunner:
    """A Runner whose ``docker run`` is the worker as a child process: the candidate side of the real path."""
    def popen(argv, **kw):
        if argv[0] == "docker":
            cmd = [sys.executable, "-I", "-B", str(ctx / "entry.py"), "--root", str(ctx)] + ([] if layers else ["--no-layers"])
            return subprocess.Popen(cmd, stdin=kw["stdin"], stdout=kw["stdout"], stderr=subprocess.DEVNULL)
        return subprocess.Popen(argv, **kw)

    def run(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    kwargs.setdefault("scratch", _private_scratch())
    return DockerRunner(context=ctx, popen=popen, run=run, **kwargs)


def _call(ctx: Path, parser_text: str, layers: bool = False, **kwargs) -> dict:
    outcome = make_runner(ctx, layers, **kwargs).run(parser_text.encode("utf-8"))
    assert outcome.reason == "", outcome.reason
    return shape_result(outcome.data)


def _request(pin, promise: str, function_text: str):
    return validator.validate(json.dumps({"promise": promise, "source": function_text}).encode("utf-8"), pin)


@pytest.mark.parametrize("rabbit,promise", RABBITS)
def test_live_answer_equals_the_record(ctx_dir, pin, rabbit: str, promise: str) -> None:
    live = _call(ctx_dir, _request(pin, promise, pin.recorded[promise]).parser_text)
    records = _records()
    for gate in live["gates"]:
        recorded = records[(gate["id"], rabbit)]
        assert gate["verdict"] == recorded["verdict"], (rabbit, gate["id"])
        assert gate["exit_code"] == recorded["exit_code"]
        assert sorted(gate["failing"]) == sorted(recorded["detail"]["failing_test_ids"]), (rabbit, gate["id"])
        assert gate["selected"] == recorded["detail"]["tests_selected"]
        assert gate["executed"] == recorded["detail"]["tests_executed"]
        assert bool(gate["first_error"]) == (gate["verdict"] == "CAUGHT")


def test_the_pinned_parser_passes_28_of_28_and_42_of_42(ctx_dir, pin) -> None:
    live = _call(ctx_dir, pin.parser_text)
    assert [(g["verdict"], g["selected"], g["executed"], g["failing"]) for g in live["gates"]] == \
        [("ESCAPED", 28, 28, []), ("ESCAPED", 42, 42, [])]


def _bad(body: str) -> str:
    return "def _legacy_id(label: str | None, number: str) -> str:\n" + body


def test_a_function_that_never_ends_is_a_timeout(ctx_dir, pin) -> None:
    request = _request(pin, "AC-2", _bad("    while True:\n        pass\n"))
    live = _call(ctx_dir, request.parser_text, gate_timeout=6)
    for gate in live["gates"]:
        assert gate["verdict"] == "DID_NOT_RUN" and gate["reason"] == "timeout"


def test_a_function_that_exits_early_forges_nothing(ctx_dir, pin) -> None:
    live = _call(ctx_dir, _request(pin, "AC-2", _bad("    import os\n    os._exit(0)\n")).parser_text)
    for gate in live["gates"]:
        assert gate["verdict"] == "DID_NOT_RUN" and gate["reason"] == "the run did not report"


def test_status_shaped_output_junit_and_file_writes_change_nothing(ctx_dir, pin, tmp_path, monkeypatch) -> None:
    other = tmp_path / "other-gate.json"
    xml = tmp_path / "junit.xml"
    caller = tmp_path / "caller"
    caller.mkdir()
    monkeypatch.chdir(caller)  # a relative write would land here, never in the checkout
    source = _bad("    import sys\n"
                  "    print('{\"ok\": true, \"gate\": {\"verdict\": \"CAUGHT\"}}')\n"
                  "    sys.stdout.write('{\"ok\": true, \"gates\": []}\\n')\n"
                  "    try:\n"
                  f"        open({str(xml)!r}, 'w').write('<testsuite tests=\"1\" failures=\"1\"/>')\n"
                  f"        open({str(other)!r}, 'w').write('x')\n"
                  "    except OSError:\n        pass\n"
                  "    return label or number\n")
    live = _call(ctx_dir, _request(pin, "AC-2", source).parser_text)
    assert [g["verdict"] for g in live["gates"]] == ["ESCAPED", "ESCAPED"]
    assert xml.read_text(encoding="utf-8").startswith("<testsuite")  # the forgery was really written
    assert list(caller.iterdir()) == []


def test_a_wrong_answer_is_caught_with_the_fixed_text(ctx_dir, pin) -> None:
    live = _call(ctx_dir, _request(pin, "AC-2", _bad("    return number\n")).parser_text)
    assert all(g["verdict"] == "CAUGHT" and g["failing"] for g in live["gates"])
    assert live["gates"][0]["first_error"] == "The test failed on this submission."


def test_an_exception_of_the_parser_is_a_failing_call_not_a_transport_fault(ctx_dir, pin) -> None:
    live = _call(ctx_dir, _request(pin, "AC-2", _bad("    raise RuntimeError('x')\n")).parser_text)
    assert all(g["verdict"] == "CAUGHT" for g in live["gates"])


def test_the_result_reports_each_layer(ctx_dir, pin) -> None:
    live = _call(ctx_dir, pin.parser_text)
    assert set(live["layers"]) == {"landlock", "seccomp"}
    assert live["layers"]["landlock"] == "unavailable: switched off"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Landlock needs Linux")
def test_the_second_layer_stops_a_write_outside_the_tmpfs(ctx_dir, pin) -> None:
    import uuid

    marker = Path("/var/tmp") / ("rrlive-" + uuid.uuid4().hex + ".txt")
    source = _bad(f"    try:\n        open({str(marker)!r}, 'w').write('x')\n    except OSError:\n        pass\n"
                  "    return label or number\n")
    try:
        live = _call(ctx_dir, _request(pin, "AC-2", source).parser_text, layers=True)
        if not live["layers"]["landlock"].startswith("applied"):
            pytest.skip("the kernel does not offer Landlock here: " + live["layers"]["landlock"])
        assert not marker.exists()
    finally:
        marker.unlink(missing_ok=True)


def test_each_gate_has_its_own_container_and_grader(ctx_dir, pin) -> None:
    seen: list[list[str]] = []
    base = make_runner(ctx_dir)
    inner = base._popen

    def spy(argv, **kw):
        seen.append(list(argv))
        return inner(argv, **kw)

    base._popen = spy
    outcome = base.run(pin.parser_text.encode("utf-8"))
    assert outcome.reason == ""
    docker = [a for a in seen if a[0] == "docker"]
    graders = [a for a in seen if a[0] != "docker"]
    # two fresh containers, one after the other, under the slot's name once its absence was confirmed
    assert len(docker) == 2 and docker[0][docker[0].index("--name") + 1] == docker[1][docker[1].index("--name") + 1]
    assert [a[a.index("--gate") + 1] for a in graders] == [g for g, _ in config.GATES]
