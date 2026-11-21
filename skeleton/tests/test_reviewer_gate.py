"""The reviewer gate: marker parser, prompt, settings, and run_group with a stand-in."""

from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path

import pytest

from _gitutil import git, install_containment, make_repo, remove_tree
from _standins import REVIEWER_STANDIN
from redrabbit import agents, live, reviewer
from redrabbit.gateapi import Gate, GateContext, safe_run, safe_run_group
from redrabbit.records import CodeRabbit, GuardRabbit
from redrabbit.reviewer import (
    DEFAULT_TIMEOUT,
    ReviewerGate,
    build_prompt,
    parse_markers,
    reviewer_settings,
)
from redrabbit.worktree import WorktreeManager

P = "AGENT: red-rabbit-reviewer"


# ---------------------------------------------------------------------------
# Pure parts
# ---------------------------------------------------------------------------


def test_marker_caught_and_escaped():
    out = f"{P} a CAUGHT: it breaks\n{P} b ESCAPED: no break found\n"
    got = parse_markers(out, ["a", "b"])
    assert (got["a"].verdict, got["a"].reason) == ("CAUGHT", "it breaks")
    assert (got["b"].verdict, got["b"].reason) == ("ESCAPED", "no break found")
    assert got["a"].line == f"{P} a CAUGHT: it breaks"


@pytest.mark.parametrize(
    "line",
    [
        f"{P} a caught: x",  # lower case
        f"{P} a CAUGHT:",  # empty reason
        f"{P} a CAUGHT:   ",  # blank reason
        f"{P} a CAUGHT x",  # missing colon
        f"{P} a MAYBE: x",
        f"agent: red-rabbit-reviewer a CAUGHT: x",
    ],
)
def test_marker_garbled_gives_no_verdict(line):
    got = parse_markers(line, ["a"])["a"]
    assert got.verdict is None
    assert got.reason == "reviewer marker for a missing or garbled"


def test_marker_no_line():
    got = parse_markers("nothing here", ["a"])["a"]
    assert got.verdict is None and got.line is None
    assert parse_markers(None, ["a"])["a"].verdict is None


def test_marker_last_line_wins():
    out = f"{P} a CAUGHT: first\n{P} a ESCAPED: second\n"
    assert parse_markers(out, ["a"])["a"].verdict == "ESCAPED"
    out = f"{P} a CAUGHT: first\n{P} a oops\n"
    assert parse_markers(out, ["a"])["a"].verdict is None  # the last candidate is garbled


def test_marker_prefix_ids_are_separate():
    out = f"{P} a.1 ESCAPED: for the long one\n{P} a CAUGHT: for the short one\n"
    got = parse_markers(out, ["a", "a.1"])
    assert got["a"].verdict == "CAUGHT" and got["a"].reason == "for the short one"
    assert got["a.1"].verdict == "ESCAPED"
    only_long = parse_markers(f"{P} a.1 CAUGHT: x\n", ["a", "a.1"])
    assert only_long["a"].verdict is None


def test_marker_foreign_id_and_single_rabbit_form():
    got = parse_markers(f"{P} zz CAUGHT: x\n{P} CAUGHT: y\n", ["a"])
    assert got["a"].verdict is None


def test_prompt_content_and_order():
    text = build_prompt("The promise text.", [("b", "PATCH-B"), ("a", "PATCH-A")])
    assert "The promise text." in text
    assert text.index("PATCH-A") < text.index("PATCH-B")
    assert text.index(f"{P} a <CAUGHT|ESCAPED>") < text.index(f"{P} b <CAUGHT|ESCAPED>")
    assert list(inspect.signature(build_prompt).parameters) == ["promise_text", "rabbits"]


def test_settings_model_none_when_unknown():
    ctx = GateContext()
    s = reviewer_settings(ctx, None)
    assert s.model is None
    assert s.timeout_seconds == DEFAULT_TIMEOUT
    assert s.trust_tools == ["read_file"]
    assert s.agent_name == "red-rabbit-reviewer"
    assert s.agent_config == agents.config_dict(agents.REVIEWER())
    assert "<prompt>" in s.launch_args
    assert s.engine == "v3" and s.launch_args[s.launch_args.index("chat") + 1] == "--v3"
    s2 = reviewer_settings(GateContext(reviewer_model="m1"), 5)
    assert s2.model == "m1" and s2.timeout_seconds == 5.0
    assert ReviewerGate().settings(GateContext(reviewer_model="m1"), 7).timeout_seconds == 7.0


def test_gate_attributes_and_accepts():
    gate = ReviewerGate()
    assert isinstance(gate, Gate)
    assert (gate.name, gate.scope, gate.starts_process) == ("reviewer", "promise", True)
    code = CodeRabbit("r", "p", "d", "pid", "c", "s", "planted")
    guard = GuardRabbit("g", "p", "c", "git_hook", "pre-push", {"args": [], "stdin": ""}, "empty_input")
    assert gate.accepts(code) and not gate.accepts(guard)


# ---------------------------------------------------------------------------
# Real repository, stand-in agent
# ---------------------------------------------------------------------------


def _rabbit(rid: str, pid: str) -> CodeRabbit:
    return CodeRabbit(
        rabbit_id=rid,
        promise_id=pid,
        patch=f"--- PATCH-{rid} ---",
        patch_id=f"PATCHID-{rid}",
        claim=f"CLAIM-{rid}",
        situation=f"SITUATION-{rid}",
        status="planted",
    )


class Rig:
    def __init__(self, tmp: Path, monkeypatch):
        self.repo, self.sha = make_repo({"pkg/mod.py": "VALUE = 1\n"})
        install_containment(self.repo)
        self.mgr = WorktreeManager()
        self.worktree = self.mgr.create(self.repo, self.sha)
        live.register(self.repo, "wt-review", self.worktree)
        self.standin = tmp / "reviewer_standin.py"
        self.standin.write_text(REVIEWER_STANDIN, encoding="utf-8")
        self.out = tmp / "reviewer-out.jsonl"
        self.monkeypatch = monkeypatch
        monkeypatch.setenv("RR_STANDIN_OUT", str(self.out))

    def context(self, texts: dict[str, str] | None = None, timeout: float = 60.0) -> GateContext:
        return GateContext(
            repo=self.repo,
            base_commit=self.sha,
            worktree=self.worktree,
            timeout=timeout,
            promise_texts={"p1": "PROMISE-ONE", "p2": "PROMISE-TWO"} if texts is None else texts,
            kiro_cli=[sys.executable, str(self.standin)],
        )

    def run(self, rabbits, mode="all-caught", **kw):
        self.monkeypatch.setenv("RR_STANDIN_MODE", mode)
        if self.out.exists():
            self.out.unlink()
        return safe_run_group(ReviewerGate(), self.context(**kw), rabbits)

    def launches(self) -> list[dict]:
        if not self.out.exists():
            return []
        with open(self.out, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def close(self) -> None:
        self.monkeypatch.undo()
        live.unregister(self.repo, "wt-review")
        live.clear_baseline(self.repo)
        self.mgr.remove(self.worktree)
        remove_tree(self.repo)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    yield r
    r.close()


GROUP = [_rabbit("r2", "p1"), _rabbit("r1", "p1")]


def test_all_caught_and_all_escaped(rig):
    got = rig.run(GROUP, "all-caught")
    assert {k: v.verdict for k, v in got.items()} == {"r1": "CAUGHT", "r2": "CAUGHT"}
    a = got["r1"]
    assert a.gate == "reviewer" and a.detail["agent_status"] == "answered"
    assert a.detail["promise_id"] == "p1" and a.detail["group_rabbit_ids"] == ["r2", "r1"]
    assert a.detail["agent_line"].startswith(f"{P} r1 CAUGHT:")
    assert got["r2"].detail["agent_line"].startswith(f"{P} r2 CAUGHT:")
    assert a.detail["entry"] == got["r2"].detail["entry"]
    assert a.detail["entry"].startswith("agent-red-rabbit-reviewer-")
    assert a.exit_code == 0 and a.durations and a.stdout_excerpt
    got = rig.run(GROUP, "all-escaped")
    assert {v.verdict for v in got.values()} == {"ESCAPED"}


def test_mixed_and_garble_one(rig):
    got = rig.run(GROUP, "mixed")
    assert (got["r1"].verdict, got["r2"].verdict) == ("CAUGHT", "ESCAPED")
    got = rig.run(GROUP, "garble-one")
    assert got["r1"].verdict == "DID_NOT_RUN"
    assert got["r1"].detail["agent_status"] == "did_not_answer"
    assert got["r1"].reason == "reviewer marker for r1 missing or garbled"
    assert got["r2"].verdict == "CAUGHT" and got["r2"].detail["agent_status"] == "answered"


@pytest.mark.parametrize("mode", ["no-id", "foreign-id", "empty-reason", "lower-case"])
def test_unusable_markers_give_no_verdict(rig, mode):
    got = rig.run(GROUP, mode)
    assert {v.verdict for v in got.values()} == {"DID_NOT_RUN"}
    assert {v.detail["agent_status"] for v in got.values()} == {"did_not_answer"}


@pytest.mark.parametrize("mode", ["no-line", "no-hook", "sleep", "raise"])
def test_agent_failure_is_group_wide(rig, mode):
    timeout = 3.0 if mode == "sleep" else 60.0
    got = rig.run(GROUP, mode, timeout=timeout)
    assert set(got) == {"r1", "r2"}
    for v in got.values():
        assert v.verdict == "DID_NOT_RUN" and v.reason
        assert v.detail["agent_status"] == "did_not_answer"
        assert v.detail["group_rabbit_ids"] == ["r2", "r1"]
    assert not [n for n in live.read_live(rig.repo).items if n.startswith("agent-")]


def test_argv_config_and_prompt(rig):
    rig.run(GROUP, "all-caught")
    (launch,) = rig.launches()
    argv = launch["argv"]
    assert argv.count("--trust-tools=read_file") == 1
    flags = argv[:-1]
    for bad in ("--trust-all-tools", "-a", "--trust-tools=fs_write", "--trust-tools=execute_bash"):
        assert bad not in flags
    assert not [a for a in flags if "write" in a or "shell" in a or "execute" in a]
    prompt = argv[-1]
    assert "PROMISE-ONE" in prompt
    assert prompt.index("--- PATCH-r1 ---") < prompt.index("--- PATCH-r2 ---")
    assert "r1" in prompt and "r2" in prompt
    for banned in ("CLAIM-", "SITUATION-", "PATCHID-"):
        assert banned not in prompt
    config = rig.worktree / ".kiro" / "agents" / "red-rabbit-reviewer.json"
    with open(config, encoding="utf-8") as fh:
        rules = json.load(fh)["permissions"]["rules"]
    assert all(rule["capability"] != "fs_write" for rule in rules)


def test_launch_count_and_worktree_state(rig):
    rabbits = [_rabbit("a", "p1"), _rabbit("b", "p1"), _rabbit("c", "p2")]
    gate = ReviewerGate()
    rig.monkeypatch.setenv("RR_STANDIN_MODE", "all-caught")
    answers: dict[str, object] = {}
    ctx = rig.context()
    for pid in ("p1", "p2"):
        group = [r for r in rabbits if r.promise_id == pid]
        answers.update(safe_run_group(gate, ctx, group))
    assert set(answers) == {"a", "b", "c"}
    launches = rig.launches()
    assert len(launches) == 2
    for launch in launches:
        assert launch["status"] == ""
        assert launch["head"] == rig.sha
        assert Path(launch["cwd"]).resolve() == Path(rig.worktree).resolve()
        names = list(launch["entries"])
        assert "wt-review.live" in names and any(n.startswith("agent-") for n in names)
    assert launches[0]["ids"] == ["a", "b"] and launches[1]["ids"] == ["c"]
    state, items = live.read_live(rig.repo)
    assert len(items) == 1  # only the test's own worktree entry remains


def test_missing_promise_text_starts_no_agent(rig):
    got = rig.run([_rabbit("a", "px")], "all-caught")
    assert got["a"].verdict == "DID_NOT_RUN"
    assert "px" in got["a"].reason
    assert rig.launches() == []


def test_run_single_rabbit_and_skip(rig):
    rig.monkeypatch.setenv("RR_STANDIN_MODE", "all-escaped")
    ans = safe_run(ReviewerGate(), rig.context(), _rabbit("only", "p1"))
    assert ans is not None and ans.verdict == "ESCAPED"
    guard = GuardRabbit("g", "p1", "c", "git_hook", "pre-push", {"args": [], "stdin": ""}, "empty_input")
    assert safe_run(ReviewerGate(), rig.context(), guard) is None