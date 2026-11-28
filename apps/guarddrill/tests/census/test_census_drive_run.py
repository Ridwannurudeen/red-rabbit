"""Tests for drive.py, run half: pre-count, rule plan and drill child. No kiro-cli."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import CENSUS_MAX_CASES_PER_REPO, drive
from guarddrill.census.gitenv import BoundedResult, Deadline


def _ok(stdout="", rc=0, timed_out=False, truncated=False):
    return BoundedResult(None if timed_out else rc, stdout, "", timed_out, truncated)


GOOD = json.dumps(
    {
        "rules": [
            {"rule_id": "a#x", "position": 1, "layer": "workspace_hook", "rabbits": 3},
            {"rule_id": "b#y", "position": 2, "layer": "permission_rule", "rabbits": 0},
        ],
        "findings": {"malformed_json": 1},
        "guard_files": 2,
    }
)


# ---- plan_rule_selection ----------------------------------------------------


def test_plan_all_fit():
    assert drive.plan_rule_selection([("a", 1), ("b", 2)], 3) == (["a", "b"], [])


def test_plan_prefix_stops_at_first_overflow_even_if_later_would_fit():
    kept, capped = drive.plan_rule_selection([("a", 2), ("b", 5), ("c", 1)], 4)
    assert kept == ["a"] and capped == ["b", "c"]


def test_plan_first_rule_exceeds_cap():
    assert drive.plan_rule_selection([("a", 9), ("b", 1)], 5) == ([], ["a", "b"])


@settings(max_examples=50, deadline=None)
@given(st.lists(st.integers(0, 50), max_size=20), st.integers(0, 200))
def test_plan_prefix_property(counts, cap):
    rules = [(f"r{i}", n) for i, n in enumerate(counts)]
    kept, capped = drive.plan_rule_selection(rules, cap)
    assert kept + capped == [r for r, _ in rules]
    assert sum(n for r, n in rules if r in kept) <= cap
    if capped:
        k = len(kept)
        assert sum(n for _, n in rules[: k + 1]) > cap


# ---- argv ---------------------------------------------------------------------


def test_drill_argv_exact():
    argv = drive.build_drill_argv(Path("C"), Path("O"), ["r1", "r2"], ["r3"], "{}")
    assert argv == [
        sys.executable, "-P", "-m", "guarddrill.census.drive", "drill", "--project", "C",
        "--out", "O", "--timeout", "10", "--policy-json", "{}", "--rule", "r1", "--rule", "r2",
    ]
    assert "--credential-env" not in argv
    plain = drive.build_drill_argv(Path("C"), Path("O"), ["r1"], [], "{}")
    assert "--rule" not in plain and plain[-2:] == ["--policy-json", "{}"]


# ---- run_precount -------------------------------------------------------------


def _pre(result=None, exc=None, seconds=60):
    seen = {}

    def run(argv, cwd, env, timeout, **kw):
        seen.update(argv=argv, cwd=cwd, env=env, kw=kw)
        if exc:
            raise exc
        return result

    out = drive.run_precount(Path("clone"), Path("cwd"), {"A": "1"}, Deadline(seconds), run=run)
    return out, seen


def test_precount_ok_and_argv():
    out, seen = _pre(_ok(GOOD + "\n"))
    assert out.ok and out.rules == (("a#x", 3), ("b#y", 0))
    assert out.layers == ("workspace_hook", "permission_rule")
    assert out.findings == {"malformed_json": 1} and out.guard_files == 2
    assert seen["argv"][1:] == ["-P", "-m", "guarddrill.census.drive", "precount", "--project", "clone"]
    assert seen["kw"]["max_output"] == 1048576


def test_precount_failures():
    assert _pre(_ok(GOOD, rc=1))[0].reason == "discovery failed"
    assert _pre(_ok("not json\n"))[0].reason == "discovery failed"
    assert _pre(_ok(GOOD + "\n" + GOOD))[0].reason == "discovery failed"
    assert _pre(_ok(GOOD, truncated=True))[0].reason == "discovery failed"
    assert _pre(None, exc=OSError("x"))[0].reason == "discovery failed"
    assert _pre(_ok(json.dumps({"rules": [{"rule_id": 1}]})))[0].reason == "discovery failed"
    assert _pre(_ok(timed_out=True))[0].reason == "wall clock"
    assert _pre(_ok(GOOD), seconds=-1)[0].reason == "wall clock"


# ---- run_drill_child ----------------------------------------------------------


def test_drill_child_passes_through_and_reports_timeout():
    calls = []

    def run(argv, cwd, env, timeout):
        calls.append((argv, cwd, env))
        return _ok(rc=0)

    r = drive.run_drill_child(["x"], Path("cwd"), {"E": "1"}, Deadline(60), run=run)
    assert r.returncode == 0 and not r.timed_out and r.reason is None
    assert calls == [(["x"], Path("cwd"), {"E": "1"})]

    r = drive.run_drill_child(["x"], Path("cwd"), {}, Deadline(60), run=lambda *a: _ok(timed_out=True))
    assert r.timed_out and r.reason == "wall clock"

    r = drive.run_drill_child(["x"], Path("cwd"), {}, Deadline(-1), run=lambda *a: 1 / 0)
    assert r.timed_out


def test_drill_child_real_process_kill():
    with tempfile.TemporaryDirectory() as d:
        r = drive.run_drill_child(
            [sys.executable, "-c", "import time; time.sleep(30)"], Path(d), {}, Deadline(1.5)
        )
    assert r.timed_out and r.returncode is None


# ---- precount_main / dispatch ---------------------------------------------------


def test_precount_main_bad_args(capsys, monkeypatch):
    monkeypatch.setattr(drive.os, "environ", dict(drive.os.environ))
    assert drive.precount_main([]) == 2
    assert drive.main(["precount"]) == 2
    assert capsys.readouterr().out == ""


def test_precount_main_prints_one_json_line(capsys, monkeypatch):
    monkeypatch.setattr(drive.os, "environ", dict(drive.os.environ))
    with tempfile.TemporaryDirectory() as d:
        hooks = Path(d) / ".kiro" / "hooks"
        hooks.mkdir(parents=True)
        (hooks / "g.json").write_text(
            json.dumps({"version": "v1", "hooks": [{"name": "g", "trigger": "PreToolUse",
                        "action": {"type": "command", "command": "exit 2"}}]}),
            encoding="utf-8",
        )
        (hooks / "bad.json").write_text("{", encoding="utf-8")
        rc = drive.main(["precount", "--project", d])
    out = capsys.readouterr().out
    assert rc == 0
    lines = out.splitlines()
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert set(data) == {"rules", "findings", "guard_files"}
    assert [r["rule_id"] for r in data["rules"]] == [".kiro/hooks/g.json#g"]
    assert data["rules"][0]["rabbits"] > 0
    assert data["findings"]["malformed_json"] == 1
    assert data["guard_files"] == 2


def test_cap_constant_is_used_as_default():
    kept, capped = drive.plan_rule_selection([("a", CENSUS_MAX_CASES_PER_REPO), ("b", 1)])
    assert kept == ["a"] and capped == ["b"]
