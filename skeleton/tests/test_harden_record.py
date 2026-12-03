"""Tests for ``redrabbit.hardener.hardenrecord`` (tasks 4.1, 4.2, the record part of 4.12).

Property 13: the record codec round-trips and the loader rejects every invalid record.

Validates: Requirements 16.7, 16.8, 16.11, 16.12.

No git, no gate, no Kiro. Records are built in memory from literal dicts.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.hardener import hardenrecord as hr
from redrabbit.hardener.hardenrecord import RecordError, dumps, load_file, loads, validate

TEXT = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=20)
SEEDS = (0, 1, 2)


# ---------------------------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------------------------


def run(arm: str = "full", seed: int = 0, verdict: str = "ESCAPED", label: str = "l1") -> dict:
    return {"arm": arm, "seed": seed, "label": label, "verdict": verdict, "exit_code": 0,
            "tests_executed": 3, "failing_test_ids": [], "reason": "",
            "executed_test_ids": [], "selected_test_ids": [], "judge": None}


def iso(result: str = "enforced") -> dict:
    enforced = result == "enforced"
    return {"mechanism": "landlock" if result != "not required" else None, "platform": "linux 6.6",
            "result": result, "reason": "" if result in ("enforced", "not required") else "why",
            "self_test": "passed" if enforced else "not run", "readable_forbidden_paths": [],
            "writable_paths": ["scratch"] if enforced else [],
            "canary_result": "unchanged" if enforced else "not run"}


def worktree(role: str) -> dict:
    required = role in ("base", "escape", "fresh", "collateral")
    return {"role": role, "required": required, "path": f"/tmp/wt-{role}", "deleted_count": 2,
            "deleted_paths": ["a", "b"], "leak_scan": "clean", "isolation_notes": "notes",
            "proof_isolation": iso("enforced" if required else "not required")}


def per_id(node_id: str, arm: str, seed: int, answer: str = "executed") -> dict:
    return {"node_id": node_id, "arm": arm, "seed": seed, "answer": answer, "detail": "d",
            "run": run(arm, seed, "ESCAPED", f"{node_id}-{arm}-{seed}")}


SEAL = [{"node_id": "t/test_a.py::test_a", "file": "t/test_a.py", "line": 3, "given": False, "selected": True, "location_agrees": True},
        {"node_id": "t/test_a.py::test_b", "file": "t/test_a.py", "line": 9, "given": True, "selected": True, "location_agrees": True}]


def per_id_runs(seal=SEAL) -> list:
    out = []
    for seed in SEEDS:
        for arm in ("examples", "full"):
            for item in seal:
                if arm == "examples" and item["given"]:
                    continue
                out.append(per_id(item["node_id"], arm, seed))
    return out


def session(ran: Any = True, prompt: str = "do the thing") -> dict:
    if ran == "not started":
        return {"ran": "not started", "reason": "", "launched": False, "duration_seconds": 0,
                "launch_args": [], "prompt_sha256": "", "prompt_length": 0, "prompt_text": "",
                "exit_code": None, "output_excerpt": ""}
    sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    return {"ran": ran, "reason": "ok", "launched": True, "duration_seconds": 12.5,
            "launch_args": ["kiro-cli", "chat", f"sha256:{sha}"], "prompt_sha256": sha,
            "prompt_length": len(prompt), "prompt_text": prompt, "exit_code": 0,
            "output_excerpt": "AGENT: red-rabbit-hardener done"}


def proof(result: str = "passed", **extra) -> dict:
    return {"result": result, "reason": "" if result == "passed" else "r",
            "cause": "" if result == "passed" else "error", "runs": [run()], **extra}


def proofs_closed(seal=SEAL) -> dict:
    catch_run = per_id(seal[0]["node_id"], "examples", 0, "caught")
    catch = {"rabbit_id": "rr1", "node_id": seal[0]["node_id"], "arm": "examples",
             "rabbit": catch_run, "base_before": per_id(seal[0]["node_id"], "examples", 0),
             "base_after": per_id(seal[0]["node_id"], "examples", 0)}
    plain = any(not i["given"] for i in seal)
    return {
        "base": proof(baseline_runs=[run()],
                      arm_floor={"full": "above", "examples": "above" if plain else "equal"},
                      added_test_ids=[i["node_id"] for i in seal], seal=copy.deepcopy(seal),
                      collect_run=run(), per_id_runs=per_id_runs(seal),
                      per_id_form=hr.PER_ID_FORM),
        "escape": proof(rabbits=[{"rabbit_id": "rr1", "passed": True, "reason": "", "runs": [run()],
                                  "existing_runs": []}],
                        catches=[catch]),
        "fresh": proof(catches=[copy.deepcopy(catch)],
                       not_applied=[{"rabbit_id": "fresh-1", "reason": "no apply"}]),
        "collateral": proof(reruns=[{"rabbit_id": "rr1", "arm": "full", "seed": 0,
                                     "old_verdict": "CAUGHT", "new_verdict": "CAUGHT"}]),
    }


def proofs_empty(result: str = "did not run", reason: str = "not selected") -> dict:
    base = {"result": result, "reason": reason, "cause": "cascade", "runs": []}
    return {
        "base": {**base, "baseline_runs": [], "arm_floor": {"full": "above", "examples": "equal"},
                 "added_test_ids": [], "seal": [], "collect_run": None, "per_id_runs": [],
                 "per_id_form": ""},
        "escape": {**base, "rabbits": [], "catches": []},
        "fresh": {**base, "catches": [], "not_applied": []},
        "collateral": {**base, "reruns": []},
    }


FRESH_RABBIT = {"rabbit_id": "fresh-1", "planter_rabbit_id": "p1", "patch_id": "abc",
                "bug_shape": "off by one", "quote": "q", "diff": "--- a\n+++ b\n", "accepted": True,
                "applied": True, "reject_stage": "", "runs": [run()], "existing_runs": []}


def closed_promise(pid: str = "P1", pos: int = 1) -> dict:
    return {
        "promise_id": pid, "promise_position": pos, "selected": True, "escaped_rabbit_ids": ["rr1"],
        "session": session(), "files_written": ["tests/test_new.py"],
        "attempt": {"accepted": True, "reason": "ok", "paths": ["tests/test_new.py"]},
        "diff_path": f"p{pos}-{pid}/proposed-tests.diff",
        "diff": {"sha256": "a" * 64, "bytes": 10, "files": 1},
        "proofs": proofs_closed(), "fresh_rabbits": [copy.deepcopy(FRESH_RABBIT)],
        "guard_refusals": {"count": 3, "first": ["x"], "hardener": 2, "planter": 1},
        "isolation": {"worktrees": [worktree(r) for r in
                                    ("agent", "apply-check", "base", "escape", "fresh", "collateral")]},
        "state": "CLOSED", "failing_proof": None, "reason": "all four proofs passed",
    }


def unselected_promise(pid: str = "P2", pos: int = 2) -> dict:
    return {
        "promise_id": pid, "promise_position": pos, "selected": False, "escaped_rabbit_ids": [],
        "session": session("not started"), "files_written": [],
        "attempt": {"accepted": False, "reason": "not selected", "paths": []},
        "diff_path": None, "diff": None, "proofs": proofs_empty(), "fresh_rabbits": [],
        "guard_refusals": {"count": 0, "first": [], "hardener": 0, "planter": 0},
        "isolation": {"worktrees": []}, "state": "NOT RUN", "failing_proof": None,
        "reason": "not selected",
    }


def not_closed_promise(pid: str = "P3", pos: int = 3) -> dict:
    p = closed_promise(pid, pos)
    p["state"], p["failing_proof"], p["reason"] = "NOT CLOSED", "escape", "escape failed"
    p["proofs"]["escape"]["result"] = "failed"
    p["proofs"]["escape"]["reason"] = "rabbit escaped"
    return p


def attempt_refused_promise(pid: str = "P4", pos: int = 4) -> dict:
    p = not_closed_promise(pid, pos)
    p["attempt"] = {"accepted": False, "reason": "collection does not match", "paths": []}
    p["diff_path"], p["diff"], p["files_written"] = None, None, []
    p["proofs"] = proofs_empty("did not run", "attempt check refused")
    p["isolation"] = {"worktrees": [worktree("agent"), worktree("apply-check")]}
    p["state"], p["failing_proof"], p["reason"] = "NOT CLOSED", "attempt check", "refused"
    return p


def record(promises: list | None = None) -> dict:
    return {
        "version": "2", "repo": "/work/repo", "base_commit": "0123456789abcdef" * 2 + "01234567",
        "spec_folder": ".kiro/specs/x", "record_file": "/work/drill.json",
        "record_sha256": "b" * 64, "planter_out": "/work/planter", "fresh_requested": 2,
        "tests_path": "tests",
        "started_at": "2025-01-02T03:04:05+00:00", "ended_at": "2025-01-02T03:14:05Z",
        "kiro_cli_prefix": ["kiro-cli"],
        "sessions_started": {"hardener": 1, "planter": 1, "total": 2},
        "usage": {"before": {"text": "t", "figures": {"credits": {"used": 1, "total": 50.5}},
                             "reason": ""},
                  "after": None, "by_name": {"credits": 0.5}, "credits_used": None,
                  "reason": "after not read"},
        "headcount": {"result": "passed", "planted_count": 3, "counted_back_count": 3, "message": "ok"},
        "escapes": [], "isolation_notes": "fixed text", "stopped": None,
        "promises": [closed_promise(), unselected_promise(), not_closed_promise(),
                     attempt_refused_promise()] if promises is None else promises,
    }


def text_of(data: dict) -> str:
    return json.dumps(data)


def reject(data: Any, *needles: str) -> str:
    text = data if isinstance(data, str) else text_of(data)
    with pytest.raises(RecordError) as info:
        loads(text)
    for needle in needles:
        assert needle in str(info.value), (needle, str(info.value))
    return str(info.value)


# ---------------------------------------------------------------------------------------------
# Examples
# ---------------------------------------------------------------------------------------------


def test_full_record_loads_and_round_trips() -> None:
    rec = loads(text_of(record()))
    text = dumps(rec)
    assert text.endswith("}\n") and "\r" not in text
    assert dumps(loads(text)) == text
    assert [p.state for p in rec.promises] == ["CLOSED", "NOT RUN", "NOT CLOSED", "NOT CLOSED"]
    assert hr.to_dict(rec)["promises"][0]["session"]["prompt_text"] == "do the thing"


def test_key_order_is_fixed_whatever_the_input_order() -> None:
    data = record()
    shuffled = {k: data[k] for k in reversed(list(data))}
    assert dumps(loads(text_of(shuffled))) == dumps(loads(text_of(data)))
    keys = list(json.loads(dumps(loads(text_of(data)))))
    assert keys[:3] == ["version", "repo", "base_commit"] and keys[-2:] == ["stopped", "promises"]


def test_v1_requires_reexport() -> None:
    data = record()
    data["version"] = "1"
    reject(data, "predates v2", "re-export")


def test_empty_promise_list_is_valid() -> None:
    assert loads(text_of(record([]))).promises == []


@pytest.mark.parametrize("count", [None, 0, 2, 4])
def test_passed_headcount_requires_every_planted_rabbit(count) -> None:
    data = record([])
    data["headcount"]["counted_back_count"] = count
    reject(data, "headcount.counted_back_count")


def test_unchecked_canary_keeps_its_reason() -> None:
    data = record([not_closed_promise()])
    p = data["promises"][0]
    w = next(w for w in p["isolation"]["worktrees"] if w["role"] == "escape")
    w["proof_isolation"]["canary_result"] = "not run: no mechanism"
    saved = loads(text_of(data)).promises[0].isolation.worktrees
    assert next(w for w in saved if w.role == "escape").proof_isolation.canary_result == "not run: no mechanism"


def test_an_enforced_worktree_with_changed_canary_can_explain_not_closed() -> None:
    p = closed_promise()
    p.update(state="NOT CLOSED", failing_proof="base", reason="canary changed")
    base = next(w for w in p["isolation"]["worktrees"] if w["role"] == "base")
    base["proof_isolation"]["canary_result"] = "changed"
    assert validate(record([p])).promises[0].failing_proof == "base"


def test_closed_with_agent_and_apply_check_not_required_loads() -> None:
    p = closed_promise()
    by_role = {w["role"]: w for w in p["isolation"]["worktrees"]}
    for role in ("agent", "apply-check"):
        assert by_role[role]["required"] is False
        assert by_role[role]["proof_isolation"]["result"] == "not required"
    for role in ("base", "escape", "fresh", "collateral"):
        assert by_role[role]["required"] is True
        assert by_role[role]["proof_isolation"]["result"] == "enforced"
    assert loads(text_of(record([p]))).promises[0].state == "CLOSED"


def test_required_inside_proof_isolation_is_rejected_naming_the_key() -> None:
    data = record()
    data["promises"][0]["isolation"]["worktrees"][2]["proof_isolation"]["required"] = True
    reject(data, "proof_isolation.required", "unknown key")


def test_missing_top_level_required_is_rejected_naming_the_key() -> None:
    data = record()
    del data["promises"][0]["isolation"]["worktrees"][2]["required"]
    reject(data, "worktrees[2].required", "missing key")


def test_required_not_a_boolean_is_rejected() -> None:
    for bad in (1, 0, "true", None):
        data = record()
        data["promises"][0]["isolation"]["worktrees"][2]["required"] = bad
        reject(data, "worktrees[2].required")


def test_required_wrong_for_its_role() -> None:
    data = record()
    data["promises"][0]["isolation"]["worktrees"][0]["required"] = True  # agent
    reject(data, "worktrees[0].required")
    data = record()
    data["promises"][0]["isolation"]["worktrees"][3]["required"] = False  # escape
    reject(data, "worktrees[3].required")


def test_result_must_match_required() -> None:
    data = record()
    data["promises"][0]["isolation"]["worktrees"][0]["proof_isolation"]["result"] = "enforced"
    reject(data, "worktrees[0].proof_isolation.result")
    data = record()
    data["promises"][0]["isolation"]["worktrees"][2]["proof_isolation"] = iso("not required")
    reject(data, "worktrees[2].proof_isolation.result")


@pytest.mark.parametrize("result", ["denied", "unavailable", "compromised"])
def test_closed_with_required_worktree_not_enforced(result: str) -> None:
    data = record()
    data["promises"][0]["isolation"]["worktrees"][2]["proof_isolation"] = iso(result)
    reject(data, "worktrees[2].proof_isolation.result")


def test_not_closed_may_hold_a_denied_worktree() -> None:
    p = not_closed_promise()
    p["isolation"]["worktrees"][3]["proof_isolation"] = iso("denied")
    assert loads(text_of(record([p]))).promises[0].state == "NOT CLOSED"


def test_closed_self_test_canary_and_leak_scan() -> None:
    for key, bad in (("self_test", "failed: no landlock"), ("canary_result", "changed: src/x.py")):
        data = record()
        data["promises"][0]["isolation"]["worktrees"][2]["proof_isolation"][key] = bad
        reject(data, f"proof_isolation.{key}")
    data = record()
    data["promises"][0]["isolation"]["worktrees"][0]["leak_scan"] = "secret.txt"  # even an agent one
    reject(data, "worktrees[0].leak_scan")
    data = record()
    data["promises"][0]["isolation"]["worktrees"][1]["leak_scan"] = "not run: boom"
    reject(data, "leak_scan")


def test_enforced_needs_empty_readable_and_scratch_only_writable() -> None:
    data = record()
    data["promises"][0]["isolation"]["worktrees"][2]["proof_isolation"]["readable_forbidden_paths"] = ["w"]
    reject(data, "readable_forbidden_paths")
    data = record()
    data["promises"][0]["isolation"]["worktrees"][2]["proof_isolation"]["writable_paths"] = ["scratch", "t"]
    reject(data, "writable_paths")


def test_closed_without_a_required_worktree_for_each_proof() -> None:
    for role in ("base", "escape", "fresh", "collateral"):
        data = record()
        wts = data["promises"][0]["isolation"]["worktrees"]
        wts[:] = [w for w in wts if w["role"] != role]
        reject(data, "worktrees", role)


def test_closed_needs_all_four_proofs_passed() -> None:
    for name in ("base", "escape", "fresh", "collateral"):
        for bad in ("failed", "did not run"):
            data = record()
            data["promises"][0]["proofs"][name]["result"] = bad
            reject(data, f"proofs.{name}.result")


def test_closed_with_selected_false_and_unselected_rules() -> None:
    data = record()
    data["promises"][0]["selected"] = False
    reject(data, "promises[0].state")
    data = record()
    data["promises"][1]["state"] = "NOT CLOSED"
    reject(data, "promises[1].state")
    data = record()
    data["promises"][1]["selected"] = True
    reject(data, "promises[1].state")
    data = record()
    data["promises"][1]["reason"] = "other"
    reject(data, "promises[1].reason")
    data = record()
    data["promises"][1]["isolation"]["worktrees"] = [worktree("base")]
    reject(data, "promises[1].isolation.worktrees")
    data = record()
    data["promises"][1]["proofs"]["base"]["runs"] = [run()]
    reject(data, "promises[1].proofs.base.runs")
    data = record()
    data["promises"][1]["diff_path"] = "p2-P2/proposed-tests.diff"
    data["promises"][1]["diff"] = {"sha256": "c" * 64, "bytes": 1, "files": 1}
    reject(data, "promises[1].diff_path")
    data = record()
    data["promises"][1]["failing_proof"] = "base"
    reject(data, "promises[1].failing_proof")
    data = record()
    data["promises"][1]["session"]["ran"] = False
    reject(data, "promises[1].session.ran")


@pytest.mark.parametrize("state", ["", "closed", "OPEN", "CLOSED ", None, 1])
def test_bad_state(state: Any) -> None:
    data = record()
    data["promises"][0]["state"] = state
    reject(data, "promises[0].state")


def test_failing_proof_rules() -> None:
    data = record()
    data["promises"][2]["failing_proof"] = None
    reject(data, "promises[2].failing_proof")
    data = record()
    data["promises"][0]["failing_proof"] = "base"
    reject(data, "promises[0].failing_proof")
    data = record()
    data["promises"][2]["failing_proof"] = "collateral"  # escape failed, so escape is first
    reject(data, "promises[2].failing_proof")
    data = record()
    data["promises"][2]["failing_proof"] = "nonsense"
    reject(data, "promises[2].failing_proof")
    data = record()
    data["promises"][3]["failing_proof"] = "base"  # attempt check refused, so it comes first
    reject(data, "promises[3].failing_proof")
    data = record()
    data["promises"][2]["failing_proof"] = "hardener session"  # earlier than the first evident: allowed
    assert loads(text_of(data)).promises[2].failing_proof == "hardener session"


def test_repeated_promise_id_and_position_order() -> None:
    data = record()
    data["promises"][2]["promise_id"] = "P1"
    reject(data, "promises[2].promise_id", "P1")
    data = record()
    data["promises"][2]["promise_position"] = 1
    reject(data, "promises[2].promise_position")


def test_seal_and_per_id_rules_of_a_closed_record() -> None:
    base = lambda d: d["promises"][0]["proofs"]["base"]  # noqa: E731
    data = record()
    base(data)["seal"] = []
    reject(data, "proofs.base.seal")
    data = record()
    base(data)["per_id_form"] = "each sealed id"
    reject(data, "proofs.base.per_id_form")
    data = record()
    base(data)["per_id_form"] = ""
    reject(data, "proofs.base.per_id_form")
    data = record()
    base(data)["added_test_ids"] = ["x"]
    reject(data, "proofs.base.added_test_ids")
    data = record()
    base(data)["arm_floor"]["examples"] = "equal"
    reject(data, "proofs.base.arm_floor")
    data = record()
    base(data)["arm_floor"]["full"] = "equal"
    reject(data, "proofs.base.arm_floor")
    for i in range(len(per_id_runs())):
        data = record()
        del base(data)["per_id_runs"][i]
        reject(data, "proofs.base.per_id_runs")
    for answer in ("not executed", "caught", "no evidence"):
        data = record()
        base(data)["per_id_runs"][0]["answer"] = answer
        reject(data, "proofs.base.per_id_runs")


def test_arm_floor_equal_when_every_sealed_item_is_given() -> None:
    seal = [dict(SEAL[1])]
    p = closed_promise()
    p["proofs"] = proofs_closed(seal)
    assert p["proofs"]["base"]["arm_floor"]["examples"] == "equal"
    assert loads(text_of(record([p]))).promises[0].state == "CLOSED"
    p["proofs"]["base"]["arm_floor"]["examples"] = "above"
    reject(record([p]), "arm_floor")


def test_baseline_entry_list_round_trips() -> None:
    p = closed_promise()
    p["proofs"]["base"]["baseline_runs"] = [
        {**run(a, s), "tests_executed": 4 + s}
        for a in ("examples", "full") for s in SEEDS]
    text = dumps(loads(text_of(record([p]))))
    assert json.loads(text)["promises"][0]["proofs"]["base"]["baseline_runs"] == \
        p["proofs"]["base"]["baseline_runs"]
    assert dumps(loads(text)) == text


def test_missing_key_at_every_level_names_it() -> None:
    for path in (["version"], ["usage", "by_name"], ["headcount", "message"], ["sessions_started", "total"],
                 ["promises", 0, "session", "ran"], ["promises", 0, "guard_refusals", "first"],
                 ["promises", 0, "attempt", "paths"], ["promises", 0, "diff", "files"],
                 ["promises", 0, "proofs", "base", "seal"], ["promises", 0, "isolation", "worktrees"],
                 ["promises", 0, "isolation", "worktrees", 2, "proof_isolation", "canary_result"]):
        data = record()
        node = data
        for part in path[:-1]:
            node = node[part]
        del node[path[-1]]
        reject(data, str(path[-1]), "missing key")


def test_unknown_key_is_rejected_everywhere() -> None:
    for path in ([], ["usage"], ["promises", 0], ["promises", 0, "session"],
                 ["promises", 0, "proofs", "escape"], ["promises", 0, "isolation"],
                 ["promises", 0, "isolation", "worktrees", 0]):
        data = record()
        node = data
        for part in path:
            node = node[part]
        node["witness_text"] = "secret"
        reject(data, "witness_text", "unknown key")


def test_wrong_types() -> None:
    cases = [
        (["fresh_requested"], True), (["fresh_requested"], "2"), (["fresh_requested"], 0),
        (["fresh_requested"], 6), (["kiro_cli_prefix"], "kiro"), (["kiro_cli_prefix"], [1]),
        (["escapes"], None), (["promises"], {}), (["promises", 0, "promise_position"], 1.0),
        (["promises", 0, "promise_position"], True), (["promises", 0, "selected"], 1),
        (["promises", 0, "session", "duration_seconds"], "1"),
        (["promises", 0, "session", "ran"], "maybe"), (["promises", 0, "session", "ran"], 1),
        (["promises", 0, "proofs", "base", "runs", 0, "seed"], -1),
        (["promises", 0, "proofs", "base", "runs", 0, "verdict"], "caught"),
        (["promises", 0, "proofs", "base", "runs", 0, "tests_executed"], 1.5),
        (["version"], 1), (["version"], "3"), (["base_commit"], "abc"), (["record_sha256"], "G" * 64),
        (["started_at"], "yesterday"), (["started_at"], "2025-01-02T03:04:05"),
        (["started_at"], "2025-01-02T03:04:05+02:00"), (["usage", "credits_used"], "3"),
        (["usage", "by_name", "credits"], "x"), (["headcount", "result"], "ok"),
    ]
    for path, bad in cases:
        data = record()
        node = data
        for part in path[:-1]:
            node = node[part]
        node[path[-1]] = bad
        reject(data, str(path[-1]))


def test_numeric_hostility() -> None:
    text = text_of(record())
    for bad in ("NaN", "Infinity", "-Infinity", "1e999", str(2**70)):
        data = text.replace('"duration_seconds": 12.5', f'"duration_seconds": {bad}', 1)
        assert data != text
        with pytest.raises(RecordError):
            loads(data)


def test_consistency_checks() -> None:
    data = record()
    data["sessions_started"]["total"] = 9
    reject(data, "sessions_started.total")
    data = record()
    data["promises"][0]["guard_refusals"]["count"] = 99
    reject(data, "guard_refusals.count")
    data = record()
    data["promises"][0]["guard_refusals"]["first"] = ["a"] * 6
    reject(data, "guard_refusals.first")
    data = record()
    data["promises"][0]["guard_refusals"]["first"] = ["a" * 301]
    reject(data, "guard_refusals.first[0]")
    data = record()
    data["promises"][0]["session"]["output_excerpt"] = "x" * 2001
    reject(data, "session.output_excerpt")
    data = record()
    data["promises"][0]["session"]["prompt_text"] = "other text"
    reject(data, "session.prompt_sha256")
    data = record()
    data["promises"][0]["session"]["prompt_length"] = 1
    reject(data, "session.prompt_length")
    data = record()
    data["promises"][0]["session"]["launch_args"] = ["kiro-cli", "do the thing"]
    reject(data, "session.launch_args")
    data = record()
    data["promises"][0]["isolation"]["worktrees"][0]["deleted_paths"] = ["p"] * 201
    reject(data, "deleted_paths")
    data = record()
    data["promises"][0]["diff"] = None
    reject(data, "promises[0].diff")


@pytest.mark.parametrize("bad", ["../x", "/abs/x", "C:/x", "a/../../x", "a\\..\\x", ""])
def test_diff_path_must_stay_inside_the_out_folder(bad: str) -> None:
    data = record()
    data["promises"][0]["diff_path"] = bad
    reject(data, "diff_path")


# ---- hostile input -------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "", " ", "null", "[]", "42", '"x"', "{", "{}", '{"version": "1"', "\ufeff{}", "{'a': 1}",
    '{"version": "1", "version": "1"}', "\x00", "{}\n{}", "true",
])
def test_garbage_is_a_record_error(text: str) -> None:
    with pytest.raises(RecordError):
        loads(text)


def test_non_text_input() -> None:
    for bad in (None, 5, b"{}", ["x"]):
        with pytest.raises(RecordError):
            loads(bad)  # type: ignore[arg-type]


def test_deep_nesting_fails_closed() -> None:
    for depth in (100, 5_000, 200_000):
        with pytest.raises(RecordError):
            loads("[" * depth + "]" * depth)
        with pytest.raises(RecordError):
            loads('{"a":' * depth + "1" + "}" * depth)


def test_deep_nesting_in_a_known_field() -> None:
    text = text_of(record()).replace('"escapes": []', '"escapes": ' + "[" * 20_000 + "]" * 20_000, 1)
    assert "[[[[" in text
    with pytest.raises(RecordError):
        loads(text)


def test_huge_input_is_refused_before_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hr, "MAX_RECORD_BYTES", 1000)
    with pytest.raises(RecordError, match="longer"):
        loads(" " * 1001)


def test_load_file_limits_and_errors(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    good = tmp_path / "harden-record.json"
    good.write_bytes(dumps(loads(text_of(record()))).encode("utf-8"))
    assert load_file(good).promises[0].promise_id == "P1"
    assert load_file(str(good)).version == "2"
    with pytest.raises(RecordError, match="cannot read"):
        load_file(tmp_path / "missing.json")
    with pytest.raises(RecordError, match="cannot read"):
        load_file(tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_bytes(b"\xff\xfe{}")
    with pytest.raises(RecordError, match="UTF-8"):
        load_file(bad)
    bad.write_bytes(b"\xef\xbb\xbf" + good.read_bytes())
    with pytest.raises(RecordError):
        load_file(bad)
    monkeypatch.setattr(hr, "MAX_RECORD_BYTES", 100)
    with pytest.raises(RecordError, match="longer"):
        load_file(good)


def test_dumps_refuses_an_invalid_record() -> None:
    rec = loads(text_of(record()))
    bad = hr.HardenRecord(**{**hr.to_dict(rec), "fresh_requested": 9, "promises": rec.promises})
    with pytest.raises(RecordError, match="fresh_requested"):
        dumps(bad)
    with pytest.raises(RecordError):
        dumps(object())  # type: ignore[arg-type]
    assert dumps(rec).count("\n\r") == 0


def test_validate_accepts_plain_data_and_records() -> None:
    rec = validate(record())
    assert validate(rec) == rec
    with pytest.raises(RecordError):
        validate([])
    with pytest.raises(RecordError):
        validate({1: 2})


def test_lone_surrogate_text_round_trips_through_ascii_escapes() -> None:
    data = record()
    data["isolation_notes"] = "\ud800 odd"
    text = dumps(loads(text_of(data)))
    text.encode("ascii")
    assert dumps(loads(text)) == text


def test_surrogate_prompt_is_refused() -> None:
    data = record()
    data["promises"][0]["session"]["prompt_text"] = "\ud800"
    reject(data, "prompt_text")


def test_record_never_stores_the_prompt_twice() -> None:
    text = dumps(loads(text_of(record([closed_promise()]))))
    assert text.count("do the thing") == 1


# ---------------------------------------------------------------------------------------------
# Property 13
# ---------------------------------------------------------------------------------------------


@st.composite
def valid_records(draw) -> dict:
    n = draw(st.integers(0, 4))
    kinds = [draw(st.sampled_from(["closed", "unselected", "not_closed", "refused", "denied"]))
             for _ in range(n)]
    promises = []
    for pos, kind in enumerate(kinds, start=1):
        pid = f"P{pos}{draw(st.text(alphabet='abc', max_size=3))}"
        if kind == "closed":
            p = closed_promise(pid, pos)
            prompt = draw(TEXT.filter(lambda s: s not in ('kiro-cli', 'chat')))  # a launch arg is not the prompt
            p["session"] = session(True, prompt)
            p["session"]["output_excerpt"] = draw(st.text(alphabet="xyz \n", max_size=2000))
            p["escaped_rabbit_ids"] = draw(st.lists(TEXT, max_size=3))
            seal = draw(st.lists(st.tuples(st.integers(0, 50), st.booleans()), min_size=1, max_size=3,
                                 unique_by=lambda t: t[0]))
            items = [{"node_id": f"t.py::t{i}", "file": "t.py", "line": i, "given": g,
                      "selected": True, "location_agrees": True}
                     for i, g in seal]
            p["proofs"] = proofs_closed(items)
            for w in p["isolation"]["worktrees"]:
                w["deleted_count"] = draw(st.integers(0, 10**6))
                w["isolation_notes"] = draw(TEXT)
            for _ in range(draw(st.integers(0, 2))):  # extra worktrees of the test roles
                extra = worktree(draw(st.sampled_from(["base", "escape", "fresh", "collateral"])))
                p["isolation"]["worktrees"].append(extra)
        elif kind == "unselected":
            p = unselected_promise(pid, pos)
        elif kind == "refused":
            p = attempt_refused_promise(pid, pos)
        elif kind == "denied":
            p = not_closed_promise(pid, pos)
            p["proofs"]["escape"]["result"] = "did not run"
            p["isolation"]["worktrees"][3]["proof_isolation"] = iso(
                draw(st.sampled_from(["denied", "unavailable", "compromised"])))
        else:
            p = not_closed_promise(pid, pos)
        p["reason"] = draw(TEXT) if kind != "unselected" else "not selected"
        promises.append(p)
    ids = [p["promise_id"] for p in promises]
    hypothesis_unique = len(set(ids)) == len(ids)
    if not hypothesis_unique:
        for i, p in enumerate(promises):
            p["promise_id"] = f"P{i}"
    data = record(promises)
    data["fresh_requested"] = draw(st.integers(1, 5))
    data["tests_path"] = draw(st.one_of(st.none(), TEXT))
    stopped = draw(st.one_of(st.none(), TEXT))
    data["stopped"] = None if "closed" in kinds else stopped  # a stopped run closes no promise
    escapes = draw(st.lists(TEXT, max_size=3))
    data["escapes"] = [] if "closed" in kinds else escapes  # escapes close no promise
    data["usage"]["credits_used"] = draw(st.one_of(st.none(), st.integers(0, 100),
                                                   st.floats(0, 100, allow_nan=False)))
    return data


@settings(max_examples=60, deadline=None)
@given(valid_records())
def test_property_round_trip(data: dict) -> None:
    text = dumps(validate(data))
    assert dumps(loads(text)) == text
    assert loads(text) == loads(dumps(loads(text)))
    assert text.endswith("\n") and "\r" not in text


def _paths(node: Any, prefix: tuple = ()):
    """Every fixed-schema key of a record, as paths. Open maps (figures, by_name) are not entered."""
    if isinstance(node, dict):
        for key, value in node.items():
            here = prefix + (key,)
            yield here
            if key not in ("figures", "by_name"):
                yield from _paths(value, here)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _paths(value, prefix + (i,))


def _get(data: Any, path: tuple) -> Any:
    for part in path:
        data = data[part]
    return data


@settings(max_examples=25, deadline=None)
@given(valid_records(), st.data())
def test_property_every_missing_key_and_wrong_type_names_the_key(data: dict, draw) -> None:
    keys = [p for p in _paths(data) if isinstance(p[-1], str)]
    path = draw.draw(st.sampled_from(keys))
    parent = _get(data, path[:-1])
    broken = copy.deepcopy(data)
    del _get(broken, path[:-1])[path[-1]]
    message = reject(broken)
    assert path[-1] in message and "missing key" in message
    broken = copy.deepcopy(data)
    value = parent[path[-1]]
    _get(broken, path[:-1])[path[-1]] = [] if isinstance(value, dict) else {"bad": 1}
    assert path[-1] in reject(broken)


@settings(max_examples=25, deadline=None)
@given(valid_records(), st.data())
def test_property_state_and_isolation_mutations_are_rejected(data: dict, draw) -> None:
    idx = draw.draw(st.integers(0, max(len(data["promises"]) - 1, 0))) if data["promises"] else None
    if idx is None:
        return
    p = data["promises"][idx]
    state = p["state"]
    wts = p["isolation"]["worktrees"]
    mutations: list[tuple[str, Any]] = [
        ("state", lambda: p.__setitem__("state", "WEIRD")),
        ("selected", lambda: p.__setitem__("selected", not p["selected"])),
        ("promise_id", lambda: data["promises"].append(copy.deepcopy(p))),
    ]
    if state == "CLOSED":
        mutations += [
            ("result", lambda: p["proofs"]["fresh"].__setitem__("result", "failed")),
            ("failing_proof", lambda: p.__setitem__("failing_proof", "base")),
            ("leak_scan", lambda: wts[0].__setitem__("leak_scan", "x.txt")),
            ("canary_result", lambda: wts[2]["proof_isolation"].__setitem__("canary_result", "changed: a")),
            ("self_test", lambda: wts[3]["proof_isolation"].__setitem__("self_test", "failed: x")),
            ("result", lambda: wts[4]["proof_isolation"].__setitem__("result", "denied")),
            ("required", lambda: wts[0].__setitem__("required", True)),
            ("required", lambda: wts[2].__setitem__("required", False)),
            ("required", lambda: wts[2].pop("required")),
            ("required", lambda: wts[2]["proof_isolation"].__setitem__("required", True)),
            ("worktrees", lambda: p["isolation"].update(worktrees=[w for w in wts if w["role"] != "base"])),
            ("seal", lambda: p["proofs"]["base"].__setitem__("seal", [])),
            ("per_id_form", lambda: p["proofs"]["base"].__setitem__("per_id_form", "")),
        ]
    if state == "NOT RUN":
        mutations += [("reason", lambda: p.__setitem__("reason", "because")),
                      ("state", lambda: p.__setitem__("state", "NOT CLOSED"))]
    if state == "NOT CLOSED":
        mutations += [("failing_proof", lambda: p.__setitem__("failing_proof", None)),
                      ("failing_proof", lambda: p.__setitem__("failing_proof", "collateral"))]
    key, mutate = draw.draw(st.sampled_from(mutations))
    if key == "failing_proof" and state == "NOT CLOSED" and p["failing_proof"] == "collateral":
        return  # already last
    mutate()
    reject(data, key)


@settings(max_examples=25, deadline=None)
@given(st.text(max_size=400))
def test_property_arbitrary_text_never_raises_anything_but_record_error(text: str) -> None:
    try:
        loads(text)
    except RecordError:
        pass


@settings(max_examples=25, deadline=None)
@given(valid_records(), st.integers(0, 10_000))
def test_property_truncation_is_rejected(data: dict, cut: int) -> None:
    text = dumps(validate(data))
    cut = cut % (len(text) - 1)
    with pytest.raises(RecordError):
        loads(text[:cut])


# ---------------------------------------------------------------------------------------------
# Round 2: a wrong CLOSED verdict is refused (session, per-id evidence, veto, failing_proof)
# ---------------------------------------------------------------------------------------------


def test_closed_needs_a_successful_session_and_an_accepted_attempt() -> None:
    data = record()
    data["promises"][0]["session"]["ran"] = False
    reject(data, "promises[0].session.ran")
    data = record()
    data["promises"][0]["attempt"]["accepted"] = False
    reject(data, "promises[0].attempt.accepted")


def _base(data: dict) -> dict:
    return data["promises"][0]["proofs"]["base"]


def test_closed_refuses_a_repeated_per_id_run() -> None:
    data = record()
    runs = _base(data)["per_id_runs"]
    runs.append(copy.deepcopy(runs[0]))
    reject(data, "proofs.base.per_id_runs")
    data = record()
    runs = _base(data)["per_id_runs"]
    twin = copy.deepcopy(runs[0])
    twin["detail"] = "other"
    runs.insert(0, twin)
    reject(data, "proofs.base.per_id_runs")


@pytest.mark.parametrize("change", [
    {"verdict": "DID_NOT_RUN"},
    {"exit_code": 97},
    {"exit_code": 1},
    {"exit_code": None},
    {"tests_executed": 0},
])
def test_closed_refuses_an_executed_entry_whose_run_says_otherwise(change: dict) -> None:
    for index in (0, len(per_id_runs()) - 1):
        data = record()
        _base(data)["per_id_runs"][index]["run"].update(change)
        reject(data, "proofs.base.per_id_runs")


def test_stopped_or_failed_headcount_forces_every_selected_promise_not_closed() -> None:
    for why in ("worktree removal failed", "repository files changed during the run"):
        data = record()
        data["stopped"] = why
        reject(data, "promises[0].state", "CLOSED")
    data = record()
    data["headcount"]["result"] = "failed"
    reject(data, "promises[0].state", "CLOSED")
    # With every selected promise NOT CLOSED the same record loads.
    data = record()
    data["stopped"] = "worktree removal failed"
    data["headcount"]["result"] = "failed"
    p = data["promises"][0]
    p["state"], p["failing_proof"], p["reason"] = "NOT CLOSED", "hardener session", "worktree removal failed"
    loaded = loads(text_of(data))
    assert [x.state for x in loaded.promises] == ["NOT CLOSED", "NOT RUN", "NOT CLOSED", "NOT CLOSED"]


def test_failing_proof_may_not_name_a_proof_the_record_shows_as_passed() -> None:
    data = record()
    data["promises"][2]["failing_proof"] = "base"  # base passed, escape failed
    reject(data, "promises[2].failing_proof", "passed")
    data = record()
    data["promises"][2]["failing_proof"] = "attempt check"  # attempt accepted
    reject(data, "promises[2].failing_proof")
    data = record()
    data["promises"][2]["proofs"]["fresh"]["result"] = "failed"
    data["promises"][2]["failing_proof"] = "escape"  # escape did not pass: still allowed
    loads(text_of(data))


# ---------------------------------------------------------------------------------------------
# Round 3: headcount veto, exact per-id verdict, null usage text, boundary-failed NOT CLOSED
# ---------------------------------------------------------------------------------------------


def test_closed_needs_a_passed_headcount_and_no_escapes() -> None:
    data = record()
    data["headcount"]["result"] = "not run"
    reject(data, "promises[0].state", "CLOSED")
    data = record()
    data["escapes"] = ["a stray process"]
    reject(data, "promises[0].state", "CLOSED")
    # With no CLOSED promise, "not run" and escapes are valid.
    data = record([unselected_promise("P2", 1), not_closed_promise("P3", 2)])
    data["headcount"] = {"result": "not run", "planted_count": 0, "counted_back_count": None,
                         "message": "no hole was hardened"}
    data["escapes"] = ["a stray process"]
    loads(text_of(data))


@pytest.mark.parametrize("verdict", ["CAUGHT", "BLOCKED_ELSEWHERE"])
def test_closed_per_id_run_must_carry_exactly_the_escaped_verdict(verdict: str) -> None:
    for index in (0, len(per_id_runs()) - 1):
        data = record()
        _base(data)["per_id_runs"][index]["run"]["verdict"] = verdict
        reject(data, "proofs.base.per_id_runs", verdict)


def test_usage_reading_text_may_be_null() -> None:
    data = record()
    data["usage"]["before"] = {"text": None, "figures": {}, "reason": "usage could not be read"}
    loaded = loads(text_of(data))
    assert loaded.usage["before"]["text"] is None
    assert dumps(loads(dumps(loaded))) == dumps(loaded)


def test_boundary_failed_not_closed_promise_loads_beside_a_closed_one() -> None:
    data = record([closed_promise("P1", 1), not_closed_promise("P2", 2)])
    p = data["promises"][1]
    p["proofs"]["escape"]["result"] = "did not run"
    box = p["isolation"]["worktrees"][3]["proof_isolation"]
    assert p["isolation"]["worktrees"][3]["role"] == "escape"
    box.update({"result": "unavailable", "reason": "no mechanism",
                "self_test": "not run: landlock unavailable", "canary_result": "not checked",
                "writable_paths": []})
    p["failing_proof"], p["reason"] = "escape", "proof isolation unavailable"
    loads(text_of(data))
    box.update({"result": "compromised", "self_test": "passed", "canary_result": "changed"})
    loads(text_of(data))
    # The CLOSED promise still needs the strict values.
    for key, value in (("self_test", "not run: x"), ("canary_result", "not checked"),
                       ("canary_result", "changed")):
        bad = record()
        bad["promises"][0]["isolation"]["worktrees"][2]["proof_isolation"][key] = value
        reject(bad, "promises[0].isolation.worktrees[2].proof_isolation." + key)


def test_closed_needs_a_diff_and_written_files() -> None:
    data = record()
    p = data["promises"][0]
    p["diff_path"], p["diff"] = None, None
    reject(data, "promises[0].diff_path")
    data = record()
    data["promises"][0]["files_written"] = []
    reject(data, "promises[0].files_written")


def test_not_closed_for_a_missing_required_worktree_loads() -> None:
    data = record()
    p = data["promises"][2]  # all four proofs but escape passed; make escape pass too
    p["proofs"]["escape"]["result"] = "passed"
    p["proofs"]["escape"]["reason"] = ""
    p["proofs"]["escape"]["cause"] = ""
    p["isolation"]["worktrees"] = [w for w in p["isolation"]["worktrees"] if w["role"] != "escape"]
    p["failing_proof"], p["reason"] = "escape", "no required escape worktree"
    loads(text_of(data))
    p["failing_proof"] = "base"  # base has its worktree and passed
    reject(data, "promises[2].failing_proof")


def test_a_cyclic_record_fails_closed() -> None:
    loop: list = []
    loop.append(loop)
    for attempt in (lambda: validate(loop), lambda: validate({"promises": loop})):
        with pytest.raises(RecordError):
            attempt()
    data = loads(text_of(record()))
    object.__setattr__(data, "repo", data)
    with pytest.raises(RecordError):
        validate(data)
