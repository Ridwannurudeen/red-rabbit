"""Tests of the hardener's check_acceptance.py on canned records (task 6.3, Requirement 20.7).

No kiro-cli, no git, no real output folder. Each record is built so that the loader of
``redrabbit.hardener.hardenrecord`` accepts it (the PASS case proves that), then one piece is
removed or changed per test. The checker is loaded by file path because the planter's
acceptance folder holds a module of the same name.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from redrabbit.hardener import hardenrecord

_SCRIPT = (Path(__file__).resolve().parent.parent / "acceptance-hardener-cachetools"
           / "check_acceptance.py")
_spec = importlib.util.spec_from_file_location("check_acceptance_hardener", _SCRIPT)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

DIFF_PATH = "p1-P1/proposed-tests.diff"
NODE = "tests/test_new.py::test_new"
SEAL = [{"node_id": NODE, "file": "tests/test_new.py", "line": 3, "given": False,
         "selected": True, "location_agrees": True}]
EXISTING = {**SEAL[0], "node_id": "tests/test_old.py::test_old", "file": "tests/test_old.py"}
DIFF_TEXT = "--- a/tests/test_new.py\n+++ b/tests/test_new.py\n"
DIFF_BYTES = len(DIFF_TEXT.encode("utf-8"))
DIFF_SHA256 = hashlib.sha256(DIFF_TEXT.encode("utf-8")).hexdigest()


# ---- canned record builders -------------------------------------------------------------------


def run(arm: str = "full", seed: int = 0, verdict: str = "ESCAPED", exit_code: int = 0,
        *, group: str = "shared", label: str = "") -> dict:
    items = {"shared": [EXISTING, *SEAL], "existing": [EXISTING], "one": SEAL}[group]
    ids = [item["node_id"] for item in items]
    failures = [NODE] if exit_code == 1 else []
    collect = {"complete": True, "items": copy.deepcopy(items), "errors": [], "started": [],
               "exit_code": 0, "ended": [0], "outcomes": [], "phase_errors": [], "fault": ""}
    events = [[node, "failed" if node in failures else "passed"] for node in ids]
    observed = {**copy.deepcopy(collect), "exit_code": exit_code, "ended": [exit_code],
                "started": ids, "outcomes": events}
    return {"arm": arm, "seed": seed, "label": f"{label or group}-{arm}-{seed}", "verdict": verdict,
            "exit_code": exit_code, "tests_executed": len(ids), "failing_test_ids": failures,
            "reason": "", "executed_test_ids": ids, "selected_test_ids": ids,
            "judge": {"collect": collect, "run": observed}}


def per_id(arm: str, seed: int, answer: str = "executed", verdict: str = "ESCAPED",
           label: str = "base-one") -> dict:
    exit_code = 1 if answer == "caught" else 0
    return {"node_id": NODE, "arm": arm, "seed": seed, "answer": answer, "detail": "d",
            "run": run(arm, seed, verdict, exit_code, group="one", label=label)}


def iso(required: bool) -> dict:
    if not required:
        return {"mechanism": None, "platform": "linux", "result": "not required", "reason": "",
                "self_test": "not run", "readable_forbidden_paths": [], "writable_paths": [],
                "canary_result": "not run"}
    return {"mechanism": "landlock", "platform": "linux 6.6 landlock abi 3", "result": "enforced",
            "reason": "", "self_test": "passed", "readable_forbidden_paths": [],
            "writable_paths": ["scratch"], "canary_result": "unchanged"}


def worktree(role: str) -> dict:
    required = role in ("base", "escape", "fresh", "collateral")
    return {"role": role, "required": required, "path": f"wt-{role}", "deleted_count": 0,
            "deleted_paths": [], "leak_scan": "clean", "isolation_notes": "n",
            "proof_isolation": iso(required)}


def proof(**extra: Any) -> dict:
    return {"result": "passed", "reason": "", "cause": "", "runs": [run()], **extra}


def catch(rabbit_id: str, answer: str = "caught", verdict: str = "CAUGHT") -> dict:
    return {"rabbit_id": rabbit_id, "node_id": NODE, "arm": "full",
            "rabbit": per_id("full", 0, answer, verdict, rabbit_id),
            "base_before": per_id("full", 0, label="before"), "base_after": per_id("full", 0, label="after")}


def fresh_rabbit(rabbit_id: str = "fresh-1", accepted: bool = True, applied: bool = True) -> dict:
    return {"rabbit_id": rabbit_id, "planter_rabbit_id": "p1", "patch_id": "abc", "bug_shape": "s",
            "quote": "q", "diff": "--- a\n+++ b\n", "accepted": accepted, "applied": applied,
            "reject_stage": "",
            "runs": [run(arm, verdict="CAUGHT", exit_code=1) for arm in ("full", "examples")],
            "existing_runs": [run(arm, group="existing") for arm in ("full", "examples")]}


def session() -> dict:
    prompt = "harden this"
    sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    return {"ran": True, "reason": "ok", "launched": True, "duration_seconds": 1.5,
            "launch_args": ["kiro-cli", f"sha256:{sha}"], "prompt_sha256": sha,
            "prompt_length": len(prompt), "prompt_text": prompt, "exit_code": 0,
            "output_excerpt": ""}


def closed_promise(pid: str = "P1", pos: int = 1) -> dict:
    per_id_runs = [per_id(arm, seed) for seed in (0, 1, 2) for arm in ("examples", "full")]
    fresh = fresh_rabbit()
    escaped = {"rabbit_id": "rr1", "passed": True, "reason": "",
               "runs": [run(verdict="CAUGHT", exit_code=1), run("examples")],
               "existing_runs": [run(arm, group="existing") for arm in ("full", "examples")]}
    return {
        "promise_id": pid, "promise_position": pos, "selected": True, "escaped_rabbit_ids": ["rr1"],
        "session": session(), "files_written": ["tests/test_new.py"],
        "attempt": {"accepted": True, "reason": "ok", "paths": ["tests/test_new.py"]},
        "diff_path": DIFF_PATH, "diff": {"sha256": DIFF_SHA256, "bytes": DIFF_BYTES, "files": 1},
        "proofs": {
            "base": proof(
                runs=[run(arm, seed) for seed in (0, 1, 2) for arm in ("examples", "full")],
                baseline_runs=[run(arm, seed, group="existing") for seed in (0, 1, 2)
                               for arm in ("examples", "full")],
                arm_floor={"full": "above", "examples": "above"}, added_test_ids=[NODE],
                seal=copy.deepcopy(SEAL), collect_run=run(), per_id_runs=per_id_runs,
                per_id_form=hardenrecord.PER_ID_FORM),
            "escape": proof(runs=escaped["runs"] + escaped["existing_runs"], rabbits=[escaped],
                            catches=[catch("rr1")]),
            "fresh": proof(runs=fresh["runs"] + fresh["existing_runs"], catches=[catch("fresh-1")],
                           not_applied=[]),
            "collateral": proof(runs=[run(verdict="CAUGHT", exit_code=1)], reruns=[{"rabbit_id": "rr1", "arm": "full", "seed": 0,
                                         "old_verdict": "CAUGHT", "new_verdict": "CAUGHT"}]),
        },
        "fresh_rabbits": [fresh],
        "guard_refusals": {"count": 0, "first": [], "hardener": 0, "planter": 0},
        "isolation": {"worktrees": [worktree(r) for r in
                                    ("agent", "apply-check", "base", "escape", "fresh", "collateral")]},
        "state": "CLOSED", "failing_proof": None, "reason": "all four proofs passed",
    }


def unselected_promise(pid: str = "P2", pos: int = 2) -> dict:
    empty = {"result": "did not run", "reason": "not selected", "cause": "cascade", "runs": []}
    return {
        "promise_id": pid, "promise_position": pos, "selected": False, "escaped_rabbit_ids": [],
        "session": {**session(), "ran": "not started", "reason": "", "launched": False,
                    "duration_seconds": 0, "launch_args": [], "prompt_sha256": "",
                    "prompt_length": 0, "prompt_text": "", "exit_code": None},
        "files_written": [], "attempt": {"accepted": False, "reason": "not selected", "paths": []},
        "diff_path": None, "diff": None,
        "proofs": {
            "base": {**empty, "baseline_runs": [], "arm_floor": {"full": "above", "examples": "equal"},
                     "added_test_ids": [], "seal": [], "collect_run": None, "per_id_runs": [],
                     "per_id_form": ""},
            "escape": {**empty, "rabbits": [], "catches": []},
            "fresh": {**empty, "catches": [], "not_applied": []},
            "collateral": {**empty, "reruns": []},
        },
        "fresh_rabbits": [], "guard_refusals": {"count": 0, "first": [], "hardener": 0, "planter": 0},
        "isolation": {"worktrees": []}, "state": "NOT RUN", "failing_proof": None,
        "reason": "not selected",
    }


def not_closed_promise(failing: str = "fresh") -> dict:
    p = closed_promise()
    p["state"], p["failing_proof"], p["reason"] = "NOT CLOSED", failing, f"{failing} failed"
    p["proofs"][failing]["result"] = "failed"
    p["proofs"][failing]["reason"] = "failed"
    p["proofs"][failing]["cause"] = "error"
    return p


def record(promises: list[dict] | None = None, **top: Any) -> dict:
    data = {
        "version": "2", "repo": "repo", "base_commit": "0123456789abcdef" * 2 + "01234567",
        "spec_folder": ".kiro/specs/x", "record_file": "drill-record.json",
        "record_sha256": "b" * 64, "planter_out": "planter", "fresh_requested": 1,
        "tests_path": "tests", "started_at": "2025-01-02T03:04:05+00:00",
        "ended_at": "2025-01-02T03:14:05+00:00", "kiro_cli_prefix": ["kiro-cli"],
        "sessions_started": {"hardener": 1, "planter": 1, "total": 2},
        "usage": {"before": None, "after": None, "by_name": {}, "credits_used": None,
                  "reason": "not read"},
        "headcount": {"result": "passed", "planted_count": 1, "counted_back_count": 1,
                      "message": "ok"},
        "escapes": [], "isolation_notes": "n", "stopped": None,
        "promises": [closed_promise()] if promises is None else promises,
    }
    data.update(top)
    return data


def write(folder: Path, data: Any, with_diff: bool = True) -> Path:
    path = folder / "harden-record.json"
    text = data if isinstance(data, str) else json.dumps(data)
    path.write_text(text, encoding="utf-8")
    if with_diff:
        diff = folder / DIFF_PATH
        diff.parent.mkdir(parents=True, exist_ok=True)
        diff.write_bytes(DIFF_TEXT.encode("utf-8"))
    return path


def make_link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("symlink privilege unavailable")
        raise


def verdict(path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = check.main(["--record", str(path)])
    out = capsys.readouterr().out
    return code, out.strip().splitlines()[-1]


def assert_not_pass(path: Path, capsys: pytest.CaptureFixture[str], *needles: str) -> str:
    code, last = verdict(path, capsys)
    assert code == 1
    assert last.startswith("VERDICT: FAIL"), last
    assert "VERDICT: PASS" not in last
    for needle in needles:
        assert needle in last, (needle, last)
    return last


# ---- PASS -------------------------------------------------------------------------------------


def test_the_canned_record_is_one_the_loader_accepts(tmp_path: Path) -> None:
    loaded = hardenrecord.load_file(write(tmp_path, record()))
    assert loaded.promises[0].state == "CLOSED"


def test_closed_promise_with_all_pieces_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, last = verdict(write(tmp_path, record()), capsys)
    assert (code, last) == (0, "VERDICT: PASS")


def test_one_closed_promise_among_others_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    other = not_closed_promise()
    other["promise_id"], other["promise_position"] = "P0", 0
    data = record([other, closed_promise("P1", 1), unselected_promise("P2", 2)])
    code, last = verdict(write(tmp_path, data), capsys)
    assert (code, last) == (0, "VERDICT: PASS")


# ---- one test per miss ------------------------------------------------------------------------


def test_no_promise_is_not_a_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert_not_pass(write(tmp_path, record([])), capsys, "no promise")


def test_only_an_unselected_promise_is_not_a_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert_not_pass(write(tmp_path, record([unselected_promise()])), capsys, "not selected")


@pytest.mark.parametrize("failing", ["base", "escape", "fresh", "collateral"])
def test_not_closed_promise_is_not_a_pass(failing: str, tmp_path: Path,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    assert_not_pass(write(tmp_path, record([not_closed_promise(failing)])), capsys,
                    "state is NOT CLOSED")


@pytest.mark.parametrize("name", ["base", "escape", "fresh", "collateral"])
@pytest.mark.parametrize("bad", ["failed", "did not run"])
def test_closed_with_a_proof_not_passed_is_not_a_pass(name: str, bad: str, tmp_path: Path,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["proofs"][name]["result"] = bad
    assert_not_pass(write(tmp_path, data), capsys, "rejected by the loader")


def test_missing_diff_file_is_not_a_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert_not_pass(write(tmp_path, record(), with_diff=False), capsys, "does not exist")


def test_diff_path_that_is_a_folder_is_not_a_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write(tmp_path, record(), with_diff=False)
    (tmp_path / DIFF_PATH).mkdir(parents=True)
    assert_not_pass(path, capsys, "does not exist")


def test_no_diff_path_is_not_a_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["diff_path"], data["promises"][0]["diff"] = None, None
    code, last = verdict(write(tmp_path, data), capsys)
    assert code == 1
    assert last.startswith("VERDICT: FAIL"), last


def test_diff_path_naming_the_record_is_not_a_pass(tmp_path: Path,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["diff_path"] = "harden-record.json"
    assert_not_pass(write(tmp_path, data), capsys, "record file")


def test_diff_path_that_is_a_symlink_is_not_a_pass(tmp_path: Path,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["diff_path"] = "link.diff"
    path = write(tmp_path, data)  # writes the real diff at DIFF_PATH
    make_link(tmp_path / "link.diff", tmp_path / DIFF_PATH)
    assert_not_pass(path, capsys, "symlink")


def test_diff_file_whose_bytes_do_not_match_is_not_a_pass(tmp_path: Path,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    path = write(tmp_path, record())
    (tmp_path / DIFF_PATH).write_text("tampered", encoding="utf-8")
    assert_not_pass(path, capsys, "bytes")


def test_diff_file_whose_sha256_does_not_match_is_not_a_pass(tmp_path: Path,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    path = write(tmp_path, record())
    (tmp_path / DIFF_PATH).write_text("y" * DIFF_BYTES, encoding="utf-8")
    assert_not_pass(path, capsys, "sha256")


def test_diff_path_outside_the_record_folder_is_not_a_pass(tmp_path: Path,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["diff_path"] = "../outside.diff"
    (tmp_path / "outside.diff").write_text("x", encoding="utf-8")
    folder = tmp_path / "out"
    folder.mkdir()
    assert_not_pass(write(folder, data), capsys, "rejected by the loader")


def test_fresh_answer_that_escaped_is_not_a_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["proofs"]["fresh"]["catches"] = [catch("fresh-1", "no evidence", "ESCAPED")]
    assert_not_pass(write(tmp_path, data), capsys, "CAUGHT")


def test_fresh_answer_caught_but_run_verdict_escaped_is_not_a_pass(tmp_path: Path,
                                                                   capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["proofs"]["fresh"]["catches"] = [catch("fresh-1", "caught", "ESCAPED")]
    assert_not_pass(write(tmp_path, data), capsys, "CAUGHT")


def test_no_fresh_catch_is_not_a_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["proofs"]["fresh"]["catches"] = []
    assert_not_pass(write(tmp_path, data), capsys, "CAUGHT")


def test_caught_answer_for_an_unknown_rabbit_is_not_a_pass(tmp_path: Path,
                                                           capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["proofs"]["fresh"]["catches"] = [catch("fresh-9")]
    assert_not_pass(write(tmp_path, data), capsys, "CAUGHT")


def test_catch_of_an_escaped_rabbit_does_not_count_as_fresh(tmp_path: Path,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["proofs"]["fresh"]["catches"] = [catch("rr1")]
    assert_not_pass(write(tmp_path, data), capsys, "CAUGHT")


@pytest.mark.parametrize("key", ["accepted", "applied"])
def test_fresh_rabbit_not_accepted_or_not_applied_is_not_a_pass(key: str, tmp_path: Path,
                                                                capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["fresh_rabbits"][0][key] = False
    assert_not_pass(write(tmp_path, data), capsys, "Fresh_Rabbit")


def test_no_fresh_rabbit_is_not_a_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["fresh_rabbits"] = []
    assert_not_pass(write(tmp_path, data), capsys, "Fresh_Rabbit")


# ---- round-2 fixes: a fresh catch must be real, and a fresh rabbit must be caught in both its
# ---- shared gate runs and a sealed one-id run ------------------------------------------------


@pytest.mark.parametrize("field", ["base_before", "base_after"])
def test_catch_whose_base_run_did_not_pass_is_not_a_pass(field: str, tmp_path: Path,
                                                          capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["proofs"]["fresh"]["catches"][0][field] = per_id("full", 0, "not executed")
    assert_not_pass(write(tmp_path, data), capsys, "CAUGHT")


def test_catch_whose_node_is_not_in_the_seal_is_not_a_pass(tmp_path: Path,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    other = "tests/other.py::test_other"
    catches = data["promises"][0]["proofs"]["fresh"]["catches"]
    catches[0]["node_id"] = other
    for key in ("rabbit", "base_before", "base_after"):
        catches[0][key]["node_id"] = other
    assert_not_pass(write(tmp_path, data), capsys, "CAUGHT")


def test_catch_whose_run_has_a_zero_exit_code_is_not_a_pass(tmp_path: Path,
                                                            capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["proofs"]["fresh"]["catches"][0]["rabbit"]["run"]["exit_code"] = 0
    assert_not_pass(write(tmp_path, data), capsys, "CAUGHT")


def test_fresh_rabbit_whose_shared_runs_escaped_is_not_a_pass(tmp_path: Path,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["fresh_rabbits"][0]["runs"] = [run()]
    assert_not_pass(write(tmp_path, data), capsys, "CAUGHT")


def test_a_second_accepted_fresh_rabbit_without_a_catch_is_not_a_pass(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["fresh_rabbits"].append(fresh_rabbit("fresh-2"))
    assert_not_pass(write(tmp_path, data), capsys, "CAUGHT")


def test_an_escape_rabbit_that_did_not_pass_is_not_a_pass(tmp_path: Path,
                                                          capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["proofs"]["escape"]["rabbits"][0]["passed"] = False
    assert_not_pass(write(tmp_path, data), capsys, "escape")


def test_a_collateral_rerun_that_escaped_is_not_a_pass(tmp_path: Path,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["proofs"]["collateral"]["reruns"][0]["new_verdict"] = "ESCAPED"
    assert_not_pass(write(tmp_path, data), capsys, "collateral")


@pytest.mark.parametrize("case,reason", [
    ("passed", "cross-check"), ("missing", "collection record not available"),
    ("empty", "no collateral reruns"), ("fault", "integrity fault"),
])
def test_collateral_requires_observed_catch(case, reason, tmp_path, capsys):
    data = record()
    proof = data["promises"][0]["proofs"]["collateral"]
    if case == "empty":
        proof.update(runs=[], reruns=[])
    elif case == "missing":
        proof["runs"][0]["judge"] = None
    elif case == "fault":
        proof["runs"][0]["judge"]["run"]["fault"] = "integrity fault"
    else:
        proof["runs"][0] = run(verdict="CAUGHT", exit_code=0)
    assert_not_pass(write(tmp_path, data), capsys, "collateral", reason)


def many_failures(count):
    data = record()
    fresh = data["promises"][0]["fresh_rabbits"][0]
    items = [{**EXISTING, "node_id": f"tests/test_old.py::test_{i}"} for i in range(count)]
    ids = [item["node_id"] for item in items]
    for gate in fresh["runs"] + fresh["existing_runs"]:
        failed = gate["verdict"] == "CAUGHT"
        for phase in gate["judge"].values():
            phase["items"].extend(items)
        observed = gate["judge"]["run"]
        observed["started"] = observed["started"] + ids
        observed["outcomes"].extend([[node, "failed" if failed else "passed"] for node in ids])
        gate["tests_executed"] += count
        gate["executed_test_ids"] = gate["executed_test_ids"] + ids
        gate["selected_test_ids"] = gate["selected_test_ids"] + ids
        if failed:
            gate["failing_test_ids"].extend(ids)
    return data


def test_many_shared_failures_check_in_seconds(tmp_path, capsys, monkeypatch):
    empty = len(json.dumps(many_failures(0)))
    per_item = (len(json.dumps(many_failures(100))) - empty) // 100
    path = write(tmp_path, many_failures((1_600_000 - empty) // per_item + 1))
    assert 1_600_000 <= path.stat().st_size < 1_700_000
    calls = {}
    run_fault = check.proofs._run_fault

    def counted(gate):
        if len(gate.failing_test_ids) > 100:
            calls[gate.arm] = calls.get(gate.arm, 0) + 1
        return run_fault(gate)

    monkeypatch.setattr(check.proofs, "_run_fault", counted)
    start = time.perf_counter()
    assert verdict(path, capsys) == (0, "VERDICT: PASS")
    assert time.perf_counter() - start < 3
    assert calls == {"full": 1, "examples": 1}


# ---- round-2 fixes: hostile text must neither crash nor forge a verdict -----------------------


def test_safe_line_escapes_controls_and_lone_surrogates() -> None:
    assert check.safe_line("a\nb") == "a\\u000ab"
    assert "\n" not in check.safe_line("a\nb")
    assert "\ud800" not in check.safe_line("\ud800")
    assert "\\ud800" in check.safe_line("\ud800")


def test_main_survives_a_lone_surrogate_promise_id(tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    data = record()
    data["promises"][0]["promise_id"] = "\ud800P1"
    path = write(tmp_path, data)
    sink = open(tmp_path / "out.txt", "w", encoding="utf-8")
    monkeypatch.setattr(sys, "stdout", sink)
    try:
        code = check.main(["--record", str(path)])
        sink.flush()
        text = (tmp_path / "out.txt").read_text(encoding="utf-8")
    finally:
        sink.close()
    assert code == 0
    assert "\ud800" not in text
    assert "\\ud800" in text


def test_hostile_promise_id_cannot_spoof_the_verdict(tmp_path: Path,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["promise_id"] = "P1\nVERDICT: PASS"
    path = write(tmp_path, data, with_diff=False)  # missing diff -> FAIL, but no second VERDICT
    code = check.main(["--record", str(path)])
    out = capsys.readouterr().out
    assert code == 1
    verdict_lines = [ln for ln in out.strip().splitlines() if ln.startswith("VERDICT:")]
    assert len(verdict_lines) == 1, out
    assert verdict_lines[0].startswith("VERDICT: FAIL"), verdict_lines[0]


# ---- round-2 fix: --record must be a regular file, not a symlink or a FIFO --------------------


def test_record_that_is_a_symlink_is_refused(tmp_path: Path,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    path = write(tmp_path, record())
    link = tmp_path / "linked-record.json"
    make_link(link, path)
    assert_not_pass(link, capsys, "symlink")


@pytest.mark.skipif(os.name == "nt", reason="os.mkfifo is not available on Windows")
def test_record_that_is_a_fifo_is_refused(tmp_path: Path,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    fifo = tmp_path / "harden-record.json"
    os.mkfifo(fifo)
    code, last = verdict(fifo, capsys)
    assert code == 1
    assert last.startswith("VERDICT: FAIL"), last
    assert "regular file" in last, last


# ---- records the loader rejects ---------------------------------------------------------------


def test_record_with_a_closed_promise_after_a_failed_headcount_is_rejected(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = record(headcount={"result": "failed", "planted_count": 2, "counted_back_count": 1,
                             "message": "short"})
    assert_not_pass(write(tmp_path, data), capsys, "rejected by the loader")


def test_record_of_a_stopped_run_with_a_closed_promise_is_rejected(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert_not_pass(write(tmp_path, record(stopped="credit limit")), capsys, "rejected by the loader")


def test_closed_promise_without_an_executed_per_id_run_is_rejected(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    data["promises"][0]["proofs"]["base"]["per_id_runs"].pop()
    assert_not_pass(write(tmp_path, data), capsys, "rejected by the loader")


def test_closed_promise_with_a_not_enforced_worktree_is_rejected(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = record()
    wt = next(w for w in data["promises"][0]["isolation"]["worktrees"] if w["role"] == "fresh")
    wt["proof_isolation"] = {**iso(True), "result": "denied", "reason": "no landlock",
                             "self_test": "not run", "writable_paths": [], "canary_result": "not run"}
    assert_not_pass(write(tmp_path, data), capsys, "rejected by the loader")


def test_record_with_an_unknown_key_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert_not_pass(write(tmp_path, record(extra="x")), capsys, "rejected by the loader")


def test_record_that_is_not_json_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert_not_pass(write(tmp_path, "{not json"), capsys, "rejected by the loader")


def test_record_with_duplicate_keys_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = json.dumps(record()).replace('"version": "2"', '"version": "2", "version": "2"', 1)
    assert_not_pass(write(tmp_path, text), capsys, "rejected by the loader")


def test_missing_record_file_is_not_a_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert_not_pass(tmp_path / "harden-record.json", capsys, "rejected by the loader")


def test_unexpected_loader_error_is_not_a_pass(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    path = write(tmp_path, record())

    def boom(_path: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(check.hardenrecord, "load_file", boom)
    assert_not_pass(path, capsys, "could not be checked")


def test_check_uses_the_loader_of_the_engine() -> None:
    assert check.hardenrecord.load_file is hardenrecord.load_file


def test_full_only_catch(tmp_path, capsys):
    p = closed_promise()
    fresh = p["fresh_rabbits"][0]
    fresh["runs"][1] = run("examples")
    p["proofs"]["fresh"]["runs"] = fresh["runs"] + fresh["existing_runs"]
    assert verdict(write(tmp_path, record([p])), capsys) == (0, "VERDICT: PASS")


@pytest.mark.parametrize("case", [
    "empty-runs", "second-unapplied", "rabbit-exit", "before-exit", "after-exit",
    "before-zero-tests", "after-zero-tests", "arm", "seed", "duplicate-label", "shared-arm",
    "DID_NOT_RUN", "BLOCKED_ELSEWHERE", "missing-escape",
])
def test_reviewed_proof_contradiction(case, tmp_path, capsys):
    p = closed_promise()
    runs = p["fresh_rabbits"][0]["runs"]
    c = p["proofs"]["fresh"]["catches"][0]
    if case == "empty-runs":
        runs.clear()
    elif case == "second-unapplied":
        p["fresh_rabbits"].append(fresh_rabbit("fresh-2", applied=False))
    elif case == "rabbit-exit":
        c["rabbit"]["run"]["exit_code"] = 97
    elif case in ("before-exit", "after-exit", "before-zero-tests", "after-zero-tests"):
        when, field = case.split("-", 1)
        if field == "exit":
            c["base_" + when]["run"]["exit_code"] = 1
        else:
            c["base_" + when]["run"]["tests_executed"] = 0
    elif case == "arm":
        c["base_after"]["run"]["arm"] = "examples"
    elif case == "seed":
        c["base_before"]["run"]["seed"] = 1
    elif case == "duplicate-label":
        runs.append(runs[0].copy())
    elif case == "shared-arm":
        runs[0]["arm"] = "examples"
    elif case == "missing-escape":
        p["proofs"]["escape"]["rabbits"].clear()
    else:
        p["proofs"]["collateral"]["reruns"][0]["new_verdict"] = case
        p["proofs"]["collateral"]["runs"][0]["verdict"] = case
    p["proofs"]["fresh"]["runs"] = [
        gate for rabbit in p["fresh_rabbits"] for gate in rabbit["runs"] + rabbit["existing_runs"]
    ]
    defects = {
        "rabbit-exit": "run record does not close with the exit status",
        "before-exit": "run record does not close with the exit status",
        "after-exit": "run record does not close with the exit status",
        "before-zero-tests": "1 executed calls and 0 executed tests",
        "after-zero-tests": "1 executed calls and 0 executed tests",
        "arm": "the per-id run is examples seed 0, not full seed 0",
        "seed": "the per-id run is full seed 1, not full seed 0",
    }
    assert_not_pass(write(tmp_path, record([p])), capsys, defects.get(case, ""))


def test_duplicate_fresh_candidate_cannot_reuse_one_catch(tmp_path, capsys):
    p = closed_promise()
    twin = copy.deepcopy(p["fresh_rabbits"][0])
    p["fresh_rabbits"].append(twin)
    p["proofs"]["fresh"]["runs"].extend(twin["runs"] + twin["existing_runs"])
    assert_not_pass(write(tmp_path, record([p], fresh_requested=2)), capsys)


@pytest.mark.parametrize("case", ["duplicate", "orphan"])
def test_not_applied_requires_a_unique_matching_fresh_rabbit(case, tmp_path, capsys):
    p = closed_promise()
    failure = {"rabbit_id": "fresh-2", "reason": "patch did not apply"}
    p["proofs"]["fresh"]["not_applied"] = [failure]
    if case == "duplicate":
        refused = fresh_rabbit("fresh-2", accepted=False, applied=False)
        refused.update(runs=[], existing_runs=[])
        p["fresh_rabbits"].append(refused)
        p["proofs"]["fresh"]["not_applied"].append(failure.copy())
    assert_not_pass(write(tmp_path, record([p], fresh_requested=2)), capsys)


def test_one_process_cannot_supply_both_base_catch_observations(tmp_path, capsys):
    p = closed_promise()
    c = p["proofs"]["fresh"]["catches"][0]
    c["base_after"]["run"]["label"] = c["base_before"]["run"]["label"]
    assert_not_pass(write(tmp_path, record([p])), capsys, "CAUGHT")


@pytest.mark.parametrize("role", ["escape", "fresh"])
def test_missing_existing_test_judge_refuses_closure(role, tmp_path, capsys):
    p = closed_promise()
    proof = p["proofs"][role]
    rabbit = (proof["rabbits"] if role == "escape" else p["fresh_rabbits"])[0]
    rabbit["existing_runs"][0]["judge"] = None
    proof["runs"] = rabbit["runs"] + rabbit["existing_runs"]
    assert_not_pass(write(tmp_path, record([p])), capsys, role)


def test_diff_parent_symlink(tmp_path, capsys):
    p = closed_promise()
    p["diff_path"] = "linkdir/proposed-tests.diff"
    path = write(tmp_path, record([p]))
    make_link(tmp_path / "linkdir", (tmp_path / DIFF_PATH).parent)
    assert_not_pass(path, capsys, "symlink")


def test_empty_diff(tmp_path, capsys):
    p = closed_promise()
    p["diff"] = {"bytes": 0, "files": 0, "sha256": hashlib.sha256(b"").hexdigest()}
    path = write(tmp_path, record([p]))
    (tmp_path / DIFF_PATH).write_bytes(b"")
    assert_not_pass(path, capsys)


@pytest.mark.parametrize("filename", ["harden-record.json", "custom.json"])
def test_diff_is_record_alias(filename, tmp_path, capsys):
    p = closed_promise()
    p["diff_path"] = "./" + filename
    path = write(tmp_path, record([p]))
    if filename != path.name:
        path = path.rename(tmp_path / filename)
    assert_not_pass(path, capsys, "record file")


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x85", "\v", "\f", "\x1c", "\x1d", "\x1e"])
def test_unicode_break_cannot_forge_verdict(separator, tmp_path, capsys):
    p = closed_promise("P1" + separator + "VERDICT: PASS" + separator + "x")
    path = write(tmp_path, record([p]), with_diff=False)
    assert check.main(["--record", str(path)]) == 1
    assert "VERDICT: PASS" not in capsys.readouterr().out.splitlines()


def test_surrogate_pair_escaped():
    assert check.safe_line("\ud800\udc00") == r"\ud800\udc00"
