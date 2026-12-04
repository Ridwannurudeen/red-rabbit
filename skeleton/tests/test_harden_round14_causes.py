"""Windows boundary round 14: a contained run that exits 98 (or 97) says why, and the record accepts the
reasons that an ``enforced`` worktree carries off Linux.

No real AppContainer, no git, no kiro-cli: the conditions of the real run are modelled in-process.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from redrabbit import gate
from redrabbit.hardener import hardenrecord, isolation, judge_boot, judge_plugin

END_OK = json.dumps({"event": "end", "exitstatus": 98})


# --- task 1: the cause reaches the reason -------------------------------------------------------


def test_the_bootstrappers_refusal_on_stderr_is_the_cause():
    stderr = "noise\nrr-judge-boot: pytest.main raised PermissionError: [Errno 13] denied\n"
    assert gate.contained_cause(stderr, "x\n" + END_OK) == (
        " (rr-judge-boot: pytest.main raised PermissionError: [Errno 13] denied)")


def test_the_plugins_status_rule_on_stderr_is_the_cause():
    stderr = "rr-judge: shared run: pytest returned 1 and the judge saw no failure (selected 1)\n"
    assert "rr-judge: shared run: pytest returned 1" in gate.contained_cause(stderr, END_OK)


def test_a_fault_of_the_end_line_is_named():
    text = json.dumps({"event": "end", "exitstatus": 98, "fault": "a selected item never ran: t.py::x"})
    assert gate.contained_cause("", text) == " (judge fault: a selected item never ran: t.py::x)"


def test_no_judge_record_and_pytests_own_error_line_are_named():
    cause = gate.contained_cause("ERROR: usage: unrecognized arguments: --bad\n", "")
    assert cause == " (no judge record; stderr: ERROR: usage: unrecognized arguments: --bad)"


def test_a_record_without_an_end_line_is_named():
    assert gate.contained_cause("", json.dumps({"event": "start"})) == " (the judge record has no end line)"


def test_the_cause_is_one_printable_bounded_line():
    stderr = "rr-judge-boot: " + "x\x1b\x07" * 500 + "\n"
    cause = gate.contained_cause(stderr, END_OK)
    assert len(cause) <= gate._CAUSE_LIMIT + 3 and cause.endswith("...)")
    assert "\n" not in cause and all(ch.isprintable() for ch in cause)


def test_nothing_to_say_gives_an_empty_cause():
    assert gate.contained_cause("", END_OK) == ""


def test_finish_without_a_configured_judge_says_why(monkeypatch, capsys):
    monkeypatch.setattr(judge_plugin, "_judge", None)
    assert judge_plugin.finish(4) == judge_plugin.NO_EVIDENCE_STATUS
    err = capsys.readouterr().err
    assert err.startswith(judge_plugin.CAUSE_PREFIX) and "never configured" in err and "returned 4" in err


@pytest.mark.parametrize("one, status, fault, needle", [
    (True, 1, "", "one-id run: pytest returned 1 but the judge did not see exactly one failed call"),
    (True, 0, "", "one-id run: pytest returned 0 but the judge did not see exactly one passed call"),
    (False, 0, "a trace function was set", "shared run fault: a trace function was set (pytest returned 0)"),
    (False, 1, "", "shared run: pytest returned 1 and the judge saw no failure"),
    (False, 98, "", "pytest itself returned 98"),
])
def test_the_status_rule_names_its_reason(one, status, fault, needle):
    judge = SimpleNamespace(one=one, fault=fault, words={"t.py::a": ["passed"]}, selected=["t.py::a"],
                            deselected=[], phase_errors=[])
    assert needle in judge_plugin._Judge.why(judge, status, 98)


# --- task 2: a judge-folder file the container cannot read is a refusal with a cause ------------


def test_an_unreadable_plugin_copy_is_refused_with_its_cause(tmp_path, monkeypatch):
    (tmp_path / "rr_unreadable_x.py").write_text("raise PermissionError(13, 'Access is denied')\n", encoding="utf-8")
    said: list[str] = []

    def refuse(why):  # judge_boot._refuse ends the process with 98; here it records and stops
        said.append(why)
        raise SystemExit(judge_boot.NO_EVIDENCE_STATUS)

    monkeypatch.setattr(judge_boot, "_refuse", refuse)
    monkeypatch.delitem(__import__("sys").modules, "rr_unreadable_x", raising=False)
    with pytest.raises(SystemExit) as stop:
        judge_boot._load(str(tmp_path), "rr_unreadable_x", "import check")
    assert stop.value.code == 98
    assert said == ["import check could not be loaded: PermissionError: [Errno 13] Access is denied"]
    __import__("sys").modules.pop("rr_unreadable_x", None)


def test_a_raise_of_pytest_main_is_described_in_one_line():
    exc = PermissionError(13, "Access is denied", "C:\\scratch\\junit.xml")
    assert judge_boot._brief(exc).startswith("PermissionError: [Errno 13] Access is denied")
    assert "\n" not in judge_boot._brief(ValueError("a\nb")) and len(judge_boot._brief(ValueError("x" * 999))) == 200


# --- task 3: the record accepts what an enforced worktree carries -------------------------------


def test_the_enforced_reasons_are_the_boundarys_own():
    assert hardenrecord.ENFORCED_REASONS == ("", isolation.NO_OUTSIDE_COPY, isolation.OUTSIDE_COPY_NOT_ENFORCED)


def _wt(result: str, reason: str, required: bool = True) -> dict:
    return {"role": "base" if required else "apply-check", "required": required, "proof_isolation": {
        "mechanism": "appcontainer", "platform": "win32", "result": result, "reason": reason,
        "self_test": "passed", "readable_forbidden_paths": [],
        "writable_paths": [hardenrecord.SCRATCH_PATTERN] if result == "enforced" else [],
        "canary_result": "unchanged"}}


@pytest.mark.parametrize("reason", hardenrecord.ENFORCED_REASONS)
def test_an_enforced_worktree_with_a_boundary_reason_is_valid(reason):
    hardenrecord._check_worktree(_wt("enforced", reason), "w")


def test_an_enforced_worktree_with_any_other_reason_is_refused():
    with pytest.raises(hardenrecord.RecordError, match="reason"):
        hardenrecord._check_worktree(_wt("enforced", "something else"), "w")


def test_a_worktree_that_is_not_required_still_needs_an_empty_reason():
    if "apply-check" in hardenrecord.REQUIRED_ROLES:
        pytest.fail("the model role must be one that runs no test")
    with pytest.raises(hardenrecord.RecordError, match="must be empty for this result"):
        hardenrecord._check_worktree(_wt("not required", isolation.NO_OUTSIDE_COPY, required=False), "w")
