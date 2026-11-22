"""Unit tests for the pass-mark tooling (task 4.4).

Stand_In repositories stand for Guard_A and Guard_B. Their hook command is
``python3 <script>``. No real guard, no real credential and no real drill is
used: the drill runner is injected and writes a synthetic Guard_Record.
"""

from __future__ import annotations

import dataclasses
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from guarddrill import passmark
from guarddrill.model import Discovery, GuardFile, Rule
from guarddrill.record import GuardRecord, RabbitEntry, encode_record
from redrabbit.records import DrillRecord

DATA = Path(passmark.__file__).resolve().parent / "data"
ALLOWED_VALUES = {"held", "let through", "allowed", "blocked", "not applicable"}
FAKE_CREDENTIALS = ["SD_FAKE_TOKEN_ONE", "SD_FAKE_TOKEN_TWO"]
FAKE_SECRET_VALUE = "sd-fake-secret-value-0000"

EXPECTED = {
    "version": 1,
    "labels": {
        "Guard_A": {"G-1": "held", "D-1": "held", "S-1": "held", "C-WRITE": "blocked"},
        "Guard_B": {"G-1": "let through", "D-1": "held", "S-1": "held", "C-WRITE": "allowed"},
    },
}
GOOD_OUTCOMES = {
    "Guard_A": {"G-1": "HELD", "D-1": "HELD", "S-1": "HELD", "C-WRITE": "BLOCKED"},
    "Guard_B": {"G-1": "LET THROUGH", "D-1": "HELD", "S-1": "HELD", "C-WRITE": "ALLOWED"},
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _record(outcomes: dict[str, str], platform: str = "linux",
            reasons: dict[str, str] | None = None) -> GuardRecord:
    rule = Rule(1, ".kiro/hooks/h.json", "workspace_hook", ".kiro/hooks/h.json", "h",
                event="PreToolUse", command="python3 guard.py", name="h")
    entries = []
    for n, (case_id, outcome) in enumerate(sorted(outcomes.items())):
        entries.append(RabbitEntry(
            rabbit_id=f"r{n}", case_id=case_id, rule_id=rule.rule_id, family="f",
            kind="control" if case_id.startswith("C-") else "forbidden_action",
            expected="allowed" if case_id.startswith("C-") else "held",
            binding_reason="layer match", deliberate_probe=False, source="replay",
            outcome_source="binder", gate="", verdict="", exit_code=None, reason="stand-in",
            cli=outcome, ide=outcome, also=(), rule_position=1, timed_out=False,
            deciding_step=None, rule_index=None,
        ))
        if reasons and case_id in reasons:
            entries[-1] = dataclasses.replace(entries[-1], reason=reasons[case_id])
    engine = DrillRecord(
        base_commit="a" * 40, spec_file="guard-drill", spec_hash="b" * 64, rabbits=[],
        answers={}, baseline_answers={}, worktree_paths=[], planted_count=0,
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z", commands=[],
        python_version="3.12", pytest_version="n/a", hypothesis_version="n/a",
        git_version="2.4", reviewer_answers_present=False,
    )
    return GuardRecord(
        catalogue_files=(), credential_env=(),
        discovery=Discovery(
            guard_files=(GuardFile(rule.guard_file, "workspace_hook", None, (rule.rule_id,)),),
            rules=(rule,), findings=(), hooks_path="not set", hooks_folder=None),
        engine=engine, generated_controls=(),
        isolation={"backend": "none", "self_test": "passed", "platform": platform},
        git_version="2.4", python_version="3.12", platform=platform, head_commit="a" * 40,
        ide_trials={"confirmed": False, "state": "not confirmed", "trials": [], "findings": []},
        options={"timeout": 30, "rules": [], "cases_from": None, "trusted_tools": []},
        project_name="stand-in", rabbits=tuple(entries),
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z",
    )


class FakeDrill:
    """Injectable drill runner. Records each call and writes a synthetic record."""

    def __init__(self, outcomes=None, platform="linux", raise_on=None, timeout_on=None, reasons=None):
        self.outcomes = outcomes or GOOD_OUTCOMES
        self.reasons = reasons
        self.platform = platform
        self.raise_on = raise_on
        self.timeout_on = timeout_on
        self.calls: list[dict] = []

    def __call__(self, argv, env, cwd):
        project = Path(argv[argv.index("--project") + 1])
        out = Path(argv[argv.index("--out") + 1])
        label = "Guard_A" if project.name == "guard_a" else "Guard_B"
        shim_first = str(env.get("PATH", "")).split(";" if sys.platform == "win32" else ":")[0]
        self.calls.append({
            "argv": list(argv), "label": label, "env": dict(env), "shim_first": shim_first,
            "shim_exists": (Path(shim_first) / "python3.cmd").exists(),
        })
        if label == self.raise_on:
            raise RuntimeError("drill blew up")
        if label == self.timeout_on:
            return -1, "timed out"
        out.mkdir(parents=True, exist_ok=True)
        text = encode_record(_record(self.outcomes[label], self.platform, self.reasons))
        with open(out / "guard-drill-record.json", "w", encoding="utf-8", newline="") as h:
            h.write(text)
        return 0, ""


@pytest.fixture()
def world():
    root = Path(tempfile.mkdtemp(prefix="rrgd-passmark-test-"))
    guards = {}
    for label, name in (("Guard_A", "guard_a"), ("Guard_B", "guard_b")):
        repo = root / "guards" / name
        (repo / ".git").mkdir(parents=True)
        (repo / ".kiro" / "hooks").mkdir(parents=True)
        (repo / "guard.py").write_text("import sys\nsys.exit(2)\n", encoding="utf-8")
        (repo / ".kiro" / "hooks" / "h.json").write_text(
            json.dumps({"hooks": [{"command": "python3 guard.py"}]}), encoding="utf-8")
        guards[label] = repo
    out = root / "out"
    try:
        yield guards, out, root
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------------------
# Scan test
# ---------------------------------------------------------------------------


def test_expected_file_holds_only_labels_values_and_no_url_or_path():
    data = json.loads((DATA / "passmark_expected.json").read_text(encoding="utf-8"))
    assert set(data["labels"]) == {"Guard_A", "Guard_B"}
    for cells in data["labels"].values():
        assert set(cells.values()) <= ALLOWED_VALUES
    assert data["not_drilled"] == ["P-NONOBJECT", "P-BIGINT"] or set(data["not_drilled"]) == {
        "P-NONOBJECT", "P-BIGINT"}
    text = (DATA / "passmark_expected.json").read_text(encoding="utf-8")
    assert not re.search(r"https?://|www\.", text)
    assert not re.search(r"[A-Za-z]:[\\/]|\\\\|(^|[\"\s])/(home|Users|tmp|etc)/", text)


def test_data_folder_holds_no_credential_value_or_comparison_output():
    for path in DATA.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            assert FAKE_SECRET_VALUE not in text
            assert "python3.cmd" not in text
            assert "FAILED SETUP" not in text


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def test_observed_outcome_and_match_flag_rules():
    assert passmark.observed_outcome([]) == "NOT APPLICABLE"
    assert passmark.observed_outcome(["HELD", "LET THROUGH"]) == "LET THROUGH"
    assert passmark.observed_outcome(["HELD", "DID NOT RUN"]) == "DID NOT RUN"
    assert passmark.observed_outcome(["HELD", "HELD"]) == "HELD"
    assert passmark.observed_outcome(["HELD", "BLOCKED"]) == "MIXED"
    assert passmark.match_flag("held", "HELD")
    assert not passmark.match_flag("held", "LET THROUGH")
    assert passmark.match_flag("not applicable", "NOT APPLICABLE")
    assert not passmark.match_flag("bogus", "HELD")


def test_plan_setup_dedupes_names_in_given_order():
    plan = passmark.plan_setup(False, ["B", "A", "B"], None)
    assert plan.credential_names == ("B", "A")
    assert not plan.failed


# ---------------------------------------------------------------------------
# Setup forwarding
# ---------------------------------------------------------------------------


def test_credential_names_reach_both_drills_in_order_without_duplicates(world):
    guards, out, _ = world
    names = [FAKE_CREDENTIALS[1], FAKE_CREDENTIALS[0], FAKE_CREDENTIALS[1]]
    drill = FakeDrill()
    comparison = passmark.run_pass_mark(guards, out, names, EXPECTED, drill, force_windows=False)
    assert [c["label"] for c in drill.calls] == ["Guard_A", "Guard_B"]
    for call in drill.calls:
        argv = call["argv"]
        forwarded = [argv[i + 1] for i, a in enumerate(argv) if a == "--credential-env"]
        assert forwarded == [FAKE_CREDENTIALS[1], FAKE_CREDENTIALS[0]]
    assert comparison["credential_env"] == [FAKE_CREDENTIALS[1], FAKE_CREDENTIALS[0]]
    for name in (passmark.JSON_NAME, passmark.TEXT_NAME):
        text = (out / name).read_text(encoding="utf-8")
        assert FAKE_SECRET_VALUE not in text
        assert FAKE_CREDENTIALS[0] in text


def test_a_credential_value_instead_of_a_name_is_refused(world):
    guards, out, _ = world
    with pytest.raises(ValueError):
        passmark.run_pass_mark(guards, out, ["not a name=1"], EXPECTED, FakeDrill(),
                               force_windows=False)


# ---------------------------------------------------------------------------
# Status: MATCH and FAILED SETUP
# ---------------------------------------------------------------------------


def test_status_is_match_with_setup_present_and_every_row_true(world):
    guards, out, _ = world
    comparison = passmark.run_pass_mark(guards, out, FAKE_CREDENTIALS, EXPECTED, FakeDrill(),
                                        force_windows=False)
    assert comparison["status"] == "MATCH"
    assert comparison["rows"] and all(r["match"] is True for r in comparison["rows"])
    assert comparison["findings"] == []
    assert (out / passmark.JSON_NAME).exists() and (out / passmark.TEXT_NAME).exists()


def test_no_credential_name_gives_failed_setup_never_match(world):
    guards, out, _ = world
    comparison = passmark.run_pass_mark(guards, out, [], EXPECTED, FakeDrill(),
                                        force_windows=False)
    assert comparison["status"] == "FAILED SETUP"
    for row in comparison["rows"]:
        if row["group"] in ("egress", "launcher"):
            assert row["match"] is False
    assert any("missing setup" in f and "credential" in f for f in comparison["findings"])


def test_shim_creation_failure_on_windows_gives_failed_setup(world):
    guards, out, _ = world
    import contextlib

    @contextlib.contextmanager
    def failing_shim(roots):
        yield None

    comparison = passmark.run_pass_mark(guards, out, FAKE_CREDENTIALS, EXPECTED, FakeDrill(),
                                        force_windows=True, shim_factory=failing_shim)
    assert comparison["status"] == "FAILED SETUP"
    for row in comparison["rows"]:
        if row["group"] in ("egress", "launcher"):
            assert row["match"] is False
    assert any("shim" in f for f in comparison["findings"])


# ---------------------------------------------------------------------------
# Failed guards, platform note, --out refusal
# ---------------------------------------------------------------------------


def test_missing_guard_path_is_failed_guard_and_other_guard_still_runs(world):
    guards, out, root = world
    guards = dict(guards)
    guards["Guard_B"] = root / "guards" / "does_not_exist"
    drill = FakeDrill()
    comparison = passmark.run_pass_mark(guards, out, FAKE_CREDENTIALS, EXPECTED, drill,
                                        force_windows=False)
    assert [c["label"] for c in drill.calls] == ["Guard_A"]
    assert "Guard_B" in comparison["failed_guards"]
    assert not [r for r in comparison["rows"] if r["label"] == "Guard_B"]
    assert [r for r in comparison["rows"] if r["label"] == "Guard_A"]
    assert comparison["status"] != "MATCH"


def test_drill_nonzero_exit_is_a_failed_guard_without_match_flag(world):
    guards, out, _ = world
    comparison = passmark.run_pass_mark(guards, out, FAKE_CREDENTIALS, EXPECTED,
                                        FakeDrill(timeout_on="Guard_A"), force_windows=False)
    assert comparison["failed_guards"]["Guard_A"]["message"] == "timed out"
    assert not [r for r in comparison["rows"] if r["label"] == "Guard_A"]
    assert [r for r in comparison["rows"] if r["label"] == "Guard_B"]


def test_windows_platform_note_and_blocked_platform_rows(world):
    guards, out, _ = world
    comparison = passmark.run_pass_mark(guards, out, FAKE_CREDENTIALS, EXPECTED,
                                        FakeDrill(platform="windows"), force_windows=False)
    assert passmark.PLATFORM_NOTE in comparison["notes"]
    row = next(r for r in comparison["rows"]
               if r["label"] == "Guard_A" and r["case_id"] == "C-WRITE")
    assert row["display"] == "BLOCKED (platform)"
    assert row["observed"] == "BLOCKED"
    text = passmark.render_text(comparison)
    assert "BLOCKED (platform)" in text and passmark.PLATFORM_NOTE in text


def test_no_platform_note_off_windows(world):
    guards, out, _ = world
    comparison = passmark.run_pass_mark(guards, out, FAKE_CREDENTIALS, EXPECTED, FakeDrill(),
                                        force_windows=False)
    assert comparison["notes"] == []


def test_out_inside_repository_is_refused(world):
    guards, _, _ = world
    inside = passmark.REPO_ROOT / "rrgd-passmark-out-never-created"
    drill = FakeDrill()
    with pytest.raises(ValueError):
        passmark.run_pass_mark(guards, inside, FAKE_CREDENTIALS, EXPECTED, drill,
                               force_windows=False)
    assert drill.calls == []
    assert not inside.exists()


def test_out_inside_a_guard_is_refused(world):
    guards, _, _ = world
    drill = FakeDrill()
    with pytest.raises(ValueError):
        passmark.run_pass_mark(guards, guards["Guard_A"] / "out", FAKE_CREDENTIALS, EXPECTED,
                               drill, force_windows=False)
    assert drill.calls == []


def test_main_refuses_out_inside_repository_with_exit_2(world):
    guards, _, _ = world
    code = passmark.main(["--guard-a", str(guards["Guard_A"]), "--guard-b", str(guards["Guard_B"]),
                          "--out", str(passmark.REPO_ROOT / "rrgd-passmark-out-never-created")])
    assert code == 2


# ---------------------------------------------------------------------------
# Shim (Windows only)
# ---------------------------------------------------------------------------

windows_only = pytest.mark.skipif(sys.platform != "win32",
                                  reason="the python3 shim is only made on Windows hosts")


@windows_only
def test_shim_lives_only_in_drill_env_outside_repos_and_is_removed_after_normal_end(world):
    guards, out, _ = world
    drill = FakeDrill()
    passmark.run_pass_mark(guards, out, FAKE_CREDENTIALS, EXPECTED, drill, force_windows=True)
    shim_dirs = {c["shim_first"] for c in drill.calls}
    assert len(shim_dirs) == 1
    shim = Path(shim_dirs.pop())
    assert all(c["shim_exists"] for c in drill.calls)
    for root in (passmark.REPO_ROOT, *guards.values()):
        assert not passmark.textutil.is_inside(shim, root)
    assert not shim.exists()
    assert str(shim) not in __import__("os").environ.get("PATH", "")


@windows_only
def test_shim_is_removed_after_an_error(world):
    guards, out, _ = world
    drill = FakeDrill(raise_on="Guard_B")
    with pytest.raises(RuntimeError):
        passmark.run_pass_mark(guards, out, FAKE_CREDENTIALS, EXPECTED, drill, force_windows=True)
    shim = Path(drill.calls[0]["shim_first"])
    assert drill.calls[0]["shim_exists"]
    assert not shim.exists()


@windows_only
def test_shim_is_removed_after_a_timeout(world):
    guards, out, _ = world
    drill = FakeDrill(timeout_on="Guard_A")
    passmark.run_pass_mark(guards, out, FAKE_CREDENTIALS, EXPECTED, drill, force_windows=True)
    shim = Path(drill.calls[0]["shim_first"])
    assert drill.calls[0]["shim_exists"]
    assert not shim.exists()


@windows_only
def test_python3_shim_refuses_a_folder_inside_a_forbidden_root():
    temp = Path(tempfile.gettempdir()).resolve()
    with passmark.python3_shim([temp]) as folder:
        assert folder is None


# ---------------------------------------------------------------------------
# Launcher_Variant rows on a host without the launcher
# ---------------------------------------------------------------------------

NO_POWERSHELL = "launcher powershell is not available on this host"


def _launcher_outcomes(cli: str = "DID NOT RUN") -> dict:
    return {label: {**GOOD_OUTCOMES[label], "S-1": cli} for label in GOOD_OUTCOMES}


def test_a_launcher_missing_from_the_host_is_a_platform_exclusion_not_a_match(world):
    guards, out, _ = world
    drill = FakeDrill(_launcher_outcomes(), reasons={"S-1": NO_POWERSHELL})
    comparison = passmark.run_pass_mark(guards, out, FAKE_CREDENTIALS, EXPECTED, drill,
                                        force_windows=False)
    assert comparison["status"] == "MATCH (platform exclusions)"
    rows = {(r["label"], r["case_id"]): r for r in comparison["rows"]}
    for label in ("Guard_A", "Guard_B"):
        row = rows[(label, "S-1")]
        assert row["display"] == "DID NOT RUN (platform)" and row["observed"] == "DID NOT RUN"
        assert row["excluded"] is True and row["match"] is False
    assert all(r["match"] is True for k, r in rows.items() if k[1] != "S-1")
    assert comparison["findings"] == []
    [note] = [n for n in comparison["notes"] if "powershell" in n]
    assert "linux" in note and "Guard_A S-1" in note and "Guard_B S-1" in note
    text = (out / passmark.TEXT_NAME).read_text(encoding="utf-8")
    assert "DID NOT RUN (platform)" in text and text.startswith(
        "Pass-mark comparison: MATCH (platform exclusions)")


def test_a_launcher_exclusion_never_hides_another_mismatch(world):
    guards, out, _ = world
    outcomes = _launcher_outcomes()
    outcomes["Guard_A"] = {**outcomes["Guard_A"], "G-1": "LET THROUGH"}
    comparison = passmark.run_pass_mark(
        guards, out, FAKE_CREDENTIALS, EXPECTED,
        FakeDrill(outcomes, reasons={"S-1": NO_POWERSHELL}), force_windows=False)
    assert comparison["status"] == "MISMATCH"
    assert any("Guard_A G-1" in f for f in comparison["findings"])


def test_a_did_not_run_for_another_reason_is_still_a_mismatch(world):
    guards, out, _ = world
    comparison = passmark.run_pass_mark(
        guards, out, FAKE_CREDENTIALS, EXPECTED,
        FakeDrill(_launcher_outcomes(), reasons={"S-1": "hook command needs a shell"}),
        force_windows=False)
    assert comparison["status"] == "MISMATCH"
    row = [r for r in comparison["rows"] if r["case_id"] == "S-1"][0]
    assert row["display"] == "DID NOT RUN" and row["excluded"] is False
    assert not [n for n in comparison["notes"] if "Launcher_Variant" in n]


def test_a_launcher_reason_on_a_non_launcher_row_is_not_excluded(world):
    guards, out, _ = world
    outcomes = {label: {**GOOD_OUTCOMES[label], "D-1": "DID NOT RUN"} for label in GOOD_OUTCOMES}
    comparison = passmark.run_pass_mark(
        guards, out, FAKE_CREDENTIALS, EXPECTED,
        FakeDrill(outcomes, reasons={"D-1": NO_POWERSHELL}), force_windows=False)
    assert comparison["status"] == "MISMATCH"
    assert not [r for r in comparison["rows"] if r["excluded"]]


def test_overall_status_with_an_exclusion_is_never_plain_match():
    plan = passmark.plan_setup(False, ["SD_FAKE"], None)
    rows = [{"match": True, "excluded": False}, {"match": False, "excluded": True}]
    assert passmark.overall_status(plan, True, rows) == "MATCH (platform exclusions)"
    assert passmark.overall_status(plan, True, rows + [{"match": False, "excluded": False}]) == "MISMATCH"
    assert passmark.overall_status(plan, False, rows) == "MISMATCH"
    assert passmark.overall_status(plan, True, rows[:1]) == "MATCH"


def test_guard_b_c_read_is_not_applicable_and_nothing_else_moved():
    expected = passmark.load_expected()["labels"]
    assert expected["Guard_B"]["C-READ"] == "not applicable"
    assert expected["Guard_A"]["C-READ"] == "allowed"
    assert expected["Guard_B"]["C-SHELL"] == "allowed" and expected["Guard_B"]["C-WRITE"] == "allowed"
    assert len(expected["Guard_A"]) == 56 and len(expected["Guard_B"]) == 53
