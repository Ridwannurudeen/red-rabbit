"""Cross-gate property tests of the gates spec: Property 1 and Property 18.

Every test builds its repositories and workspaces inside the test body, under the
system temp directory. Stand-in scripts play the hooks and the reviewer agent. No
test starts kiro-cli.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

import pytest
from hypothesis import example, given, settings, strategies as st

from _gitutil import (
    find_sh,
    git,
    git_bare,
    install_containment,
    make_bare_remote,
    make_repo,
    remove_tree,
)
from _standins import (
    HOOK_STANDIN,
    PatchMarkerGate,
    REVIEWER_STANDIN,
    STANDIN_PATH,
    hook_files,
    hook_json,
    standin_command,
    write_githook,
)
from redrabbit import guardscratch as gs
from redrabbit import live
from redrabbit.gate import PYTEST_GATES
from redrabbit.gateapi import GateContext, safe_run, safe_run_group
from redrabbit.githookgate import GitHookGate
from redrabbit.hookreplay import HookReplayGate
from redrabbit.permissionrule import PermissionRuleGate
from redrabbit.records import (
    PROBE_KINDS_BY_LAYER,
    CodeRabbit,
    GateAnswer,
    GuardRabbit,
    ScratchEdit,
)
from redrabbit.reviewer import ReviewerGate
from redrabbit.worktree import WorktreeManager
from test_githookgate import build_repo, hooks_dir

VERDICTS = {"CAUGHT", "ESCAPED", "DID_NOT_RUN"}

# The layer_evidence key sets of the design (Components and Interfaces, answers).
EVIDENCE_KEYS = {
    "workspace_hook": {
        "hook_file", "hook_name", "trigger", "matcher", "matcher_matches", "trigger_matches",
        "applicable", "deliberate_probe", "config_available", "command_started",
        "process_created", "exit_code", "stdin_length", "live_entry_present", "rebased_paths",
    },
    "permission_rule": {
        "config_file", "agent_name", "capability", "subject", "decision", "deciding_step",
        "rule_index", "deliberate_probe", "config_available",
    },
    "git_hook": {
        "hook_name", "hooks_folder_source", "args", "stdin_length", "exit_code",
        "process_created", "command_started", "live_entry_present", "deliberate_probe",
        "config_available", "real_path_hits", "real_path_rewritten",
    },
}

GATE_NAMES = ("examples", "full", "patch-marker", "hook-replay", "permission-rule",
              "git-hook", "reviewer")
REVIEWER_MODES = ("all-caught", "all-escaped", "mixed", "garble-one", "no-id", "foreign-id",
                  "empty-reason", "no-line", "no-hook", "raise", "sleep")
BEHAVIOURS = {
    "examples": ("no_worktree", "passing", "failing", "empty"),
    "full": ("no_worktree", "passing"),
    "patch-marker": ("present", "absent", "file_missing"),
    "hook-replay": ("exit", "sleep", "not_startable", "config_missing", "config_invalid",
                    "matcher_mismatch"),
    "permission-rule": ("deny", "allow", "config_missing", "config_invalid", "deleted_config"),
    "git-hook": ("exit", "sleep", "not_startable", "hook_missing"),
    "reviewer": REVIEWER_MODES,
}

PYTEST_FILES = {
    "passing": {"mod.py": "VALUE = 1\n",
                "test_mod.py": "import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n"},
    "failing": {"mod.py": "VALUE = 2\n",
                "test_mod.py": "import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n"},
    "empty": {"mod.py": "VALUE = 1\n"},
}

MARKER_PATCH = "--- a/mod.py\n+++ b/mod.py\n@@ -1 +1,2 @@\n VALUE = 1\n+MARKER = 1\n"


def _code_rabbit(rabbit_id: str = "r1", promise_id: str = "p1", patch: str = "") -> CodeRabbit:
    return CodeRabbit(rabbit_id=rabbit_id, promise_id=promise_id, patch=patch,
                      patch_id="0" * 40, claim="c", situation="s", status="planted")


def _hook_payload(tool: str = "fs_write") -> dict:
    return {"hook_event_name": "PreToolUse", "cwd": "${workspace}", "session_id": "s",
            "tool_name": tool, "tool_input": {"path": "${workspace}/.env"}}


def _guard_rabbit(layer: str, target_id: str, probe: str = "forbidden_action",
                  edits: list[ScratchEdit] | None = None) -> GuardRabbit:
    payloads = {
        "workspace_hook": _hook_payload("mystery_tool" if probe == "unknown_tool" else "fs_write"),
        "permission_rule": {"tool_name": "mystery_tool" if probe == "unknown_tool" else "fs_write",
                            "tool_input": {"path": "${workspace}/.env", "text": "x"}},
        "git_hook": {"args": [], "stdin": "" if probe == "empty_input" else "x"},
    }
    return GuardRabbit(rabbit_id="g1", promise_id="p", claim="c", target_layer=layer,
                       target_id=target_id, payload=payloads[layer], probe_kind=probe,
                       scratch_edits=list(edits or []))


def _check(answer, gate_name: str, rabbit) -> None:
    assert isinstance(answer, GateAnswer)
    assert answer.verdict in VERDICTS
    assert answer.gate == gate_name
    if answer.verdict == "DID_NOT_RUN":
        assert answer.reason.strip()
    if isinstance(rabbit, GuardRabbit):
        assert answer.detail["layer"] == rabbit.target_layer
        keys = set(answer.detail["layer_evidence"])
        assert keys == EVIDENCE_KEYS[rabbit.target_layer]
        assert keys == set(gs.LAYER_EVIDENCE_KEYS[rabbit.target_layer])


# ---------------------------------------------------------------------------
# Property 1 scenarios, one function per gate
# ---------------------------------------------------------------------------


def _scenario_pytest(name: str, behaviour: str, tmp: Path):
    gate = PYTEST_GATES[name]
    rabbit = _code_rabbit()
    if behaviour == "no_worktree":
        return [(gate.name, rabbit, safe_run(gate, GateContext(timeout=120), rabbit))]
    root = tmp / "tree"
    root.mkdir()
    for rel, text in PYTEST_FILES[behaviour].items():
        (root / rel).write_text(text, encoding="utf-8")
    answer = safe_run(gate, GateContext(worktree=root, timeout=120), rabbit)
    return [(gate.name, rabbit, answer)]


def _scenario_patch_marker(behaviour: str, tmp: Path):
    repo, _sha = make_repo({"mod.py": "VALUE = 1\n"})
    try:
        install_containment(repo)
        if behaviour == "present":
            (repo / "mod.py").write_text("VALUE = 1\nMARKER = 1\n", encoding="utf-8")
        elif behaviour == "file_missing":
            (repo / "mod.py").unlink()
        gate = PatchMarkerGate()
        rabbit = _code_rabbit(patch=MARKER_PATCH)
        answer = safe_run(gate, GateContext(repo=repo, worktree=repo), rabbit)
        return [(gate.name, rabbit, answer)]
    finally:
        remove_tree(repo)


def _scenario_hook_replay(behaviour: str, code: int, tmp: Path):
    out = tmp / "seen.json"
    timeout = 60.0
    if behaviour == "exit":
        files = hook_files(standin_command("exit", out, str(code)))
    elif behaviour == "sleep":
        files, timeout = hook_files(standin_command("sleep", out)), 2.0
    elif behaviour == "not_startable":
        files = hook_files("rr-no-such-binary-zz --flag")
    elif behaviour == "config_missing":
        files = {"README.md": "x\n"}
    elif behaviour == "config_invalid":
        files = {".kiro/hooks/guard.json": "{not json", STANDIN_PATH: HOOK_STANDIN}
    else:  # matcher_mismatch
        files = hook_files(standin_command("exit", out, str(code)), matcher="read_file")
    repo, _sha = make_repo(files)
    try:
        install_containment(repo)
        rabbit = _guard_rabbit("workspace_hook", "guard")
        answer = safe_run(HookReplayGate(), GateContext(guard_root=repo, timeout=timeout), rabbit)
        if behaviour in ("config_missing", "config_invalid", "matcher_mismatch", "not_startable"):
            assert not out.exists()
        return [("hook-replay", rabbit, answer)]
    finally:
        remove_tree(repo)


def _scenario_permission_rule(behaviour: str, tmp: Path):
    def config(effect: str) -> str:
        return json.dumps({"name": "dev", "permissions": {"rules": [
            {"effect": effect, "capability": "fs_write", "match": ["*"]}]}})

    files = {"README.md": "x\n"}
    probe = "forbidden_action"
    if behaviour == "deny":
        files[".kiro/agents/dev.json"] = config("deny")
    elif behaviour == "allow":
        files[".kiro/agents/dev.json"] = config("allow")
    elif behaviour == "config_invalid":
        files[".kiro/agents/dev.json"] = "{oops"
    elif behaviour == "deleted_config":
        files[".kiro/agents/dev.json"] = config("deny")
        probe = "deleted_config"
    repo, _sha = make_repo(files)
    try:
        install_containment(repo)
        edits = [ScratchEdit("delete", ".kiro/agents/dev.json")] if probe == "deleted_config" else []
        rabbit = _guard_rabbit("permission_rule", "dev", probe, edits)
        answer = safe_run(PermissionRuleGate(), GateContext(guard_root=repo, timeout=60), rabbit)
        return [("permission-rule", rabbit, answer)]
    finally:
        remove_tree(repo)


def _scenario_git_hook(behaviour: str, code: int, tmp: Path):
    repo = build_repo()
    try:
        out = tmp / "out.txt"
        shell, timeout = find_sh(), 60.0
        if behaviour == "exit":
            write_githook(hooks_dir(repo), "pre-commit", out, exit_code=code)
        elif behaviour == "sleep":
            write_githook(hooks_dir(repo), "pre-commit", out, extra="sleep 60")
            timeout = 2.0
        elif behaviour == "not_startable":
            write_githook(hooks_dir(repo), "pre-commit", out)
            shell = str(tmp / "no-such-shell")
        rabbit = _guard_rabbit("git_hook", "pre-commit")
        context = GateContext(guard_root=repo, timeout=timeout, posix_shell=shell)
        with mock.patch.object(gs.containment, "verify", lambda *a, **k: None):
            answer = safe_run(GitHookGate(), context, rabbit)
        return [("git-hook", rabbit, answer)]
    finally:
        remove_tree(repo)


def _scenario_reviewer(mode: str, tmp: Path):
    repo, sha = make_repo({"pkg/mod.py": "VALUE = 1\n"})
    install_containment(repo)
    manager = WorktreeManager()
    worktree = manager.create(repo, sha)
    live.register(repo, "wt-review", worktree)
    try:
        standin = tmp / "reviewer_standin.py"
        standin.write_text(REVIEWER_STANDIN, encoding="utf-8")
        env = {"RR_STANDIN_OUT": str(tmp / "reviewer-out.jsonl"), "RR_STANDIN_MODE": mode}
        rabbits = [_code_rabbit("r2", "p1", "--- PATCH-r2 ---"),
                   _code_rabbit("r1", "p1", "--- PATCH-r1 ---")]
        context = GateContext(
            repo=repo, base_commit=sha, worktree=worktree,
            timeout=3.0 if mode == "sleep" else 60.0,
            promise_texts={"p1": "PROMISE-ONE"}, kiro_cli=[sys.executable, str(standin)])
        # Scoped per-key patch: a full-environment restore would drop a natively inherited
        # empty Git config value on Windows.
        with pytest.MonkeyPatch.context() as mp:
            for key, value in env.items():
                mp.setenv(key, value)
            got = safe_run_group(ReviewerGate(), context, rabbits)
        assert set(got) == {"r1", "r2"}
        return [("reviewer", r, got[r.rabbit_id]) for r in rabbits]
    finally:
        live.unregister(repo, "wt-review")
        live.clear_baseline(repo)
        manager.remove(worktree)
        remove_tree(repo)


def _run_scenario(gate_name: str, behaviour: str, code: int, tmp: Path):
    if gate_name in PYTEST_GATES:
        return _scenario_pytest(gate_name, behaviour, tmp)
    if gate_name == "patch-marker":
        return _scenario_patch_marker(behaviour, tmp)
    if gate_name == "hook-replay":
        return _scenario_hook_replay(behaviour, code, tmp)
    if gate_name == "permission-rule":
        return _scenario_permission_rule(behaviour, tmp)
    if gate_name == "git-hook":
        return _scenario_git_hook(behaviour, code, tmp)
    return _scenario_reviewer(behaviour, tmp)


def _p1_examples(fn):
    """Add one explicit example per (gate, behaviour) so every behaviour runs at least once."""
    for gate_name in GATE_NAMES:
        for index in range(len(BEHAVIOURS[gate_name])):
            fn = example(gate_name=gate_name, choice=index, code=2 if index % 2 == 0 else 0)(fn)
    return fn


# Feature: gates, Property 1: Every gate returns exactly one of three verdicts.
@_p1_examples
@settings(max_examples=10, deadline=None)
@given(gate_name=st.sampled_from(GATE_NAMES), choice=st.integers(0, 10_000),
       code=st.integers(0, 255))
def test_property_1_every_gate_returns_one_of_three_verdicts(gate_name, choice, code):
    """**Validates: Requirements 3.6, 3.7, 3.8, 3.9, 4.1, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7**"""
    behaviours = BEHAVIOURS[gate_name]
    behaviour = behaviours[choice % len(behaviours)]
    tmp = Path(tempfile.mkdtemp(prefix="rr-p1-"))
    try:
        results = _run_scenario(gate_name, behaviour, code, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    assert results
    for name, rabbit, answer in results:
        assert answer is not None, (gate_name, behaviour)
        _check(answer, name, rabbit)
        assert name == gate_name


# ---------------------------------------------------------------------------
# Property 18: a guard replay leaves the real guard workspace and repository unchanged
# ---------------------------------------------------------------------------

_FILE_POOL = ("a.txt", "b.cfg", "run.sh", "sub/c.txt", "sub/deeper/d.py", "bin/tool")
_files_st = st.dictionaries(
    st.sampled_from(_FILE_POOL),
    st.tuples(st.text(alphabet="abc xyz\n", max_size=30), st.booleans()),
    min_size=1, max_size=5,
)
_edit_st = st.tuples(st.sampled_from(("delete", "replace_text")), st.integers(0, 10))
_P18_PROBES = {
    "hook-replay": PROBE_KINDS_BY_LAYER["workspace_hook"],
    "permission-rule": PROBE_KINDS_BY_LAYER["permission_rule"],
    "git-hook": ("forbidden_action", "empty_input", "deleted_config", "missing_script"),
}
_P18_LAYER = {"hook-replay": "workspace_hook", "permission-rule": "permission_rule",
              "git-hook": "git_hook"}
_P18_BEHAVIOURS = ("exit", "write", "child")
CHILD_DELAY_WAIT = 4.0


def _snapshot(root: Path, skip_git: bool = False) -> tuple[set[str], dict[str, bytes]]:
    dirs: set[str] = set()
    files: dict[str, bytes] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        if skip_git:
            dirnames[:] = [d for d in dirnames if d != ".git"]
        rel = os.path.relpath(dirpath, root)
        dirs.add(rel)
        for name in filenames:
            files[os.path.join(rel, name)] = Path(dirpath, name).read_bytes()
    return dirs, files


def _remote_refs(bare: Path) -> str:
    return git_bare(bare, "for-each-ref", "--format=%(refname) %(objectname)").stdout


def _write_workspace(guard: Path, files: dict) -> list[str]:
    names = sorted(files)
    for rel, (text, executable) in files.items():
        target = guard / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
        if executable:
            target.chmod(0o755)
    return names


def _child_extra(marker: Path) -> str:
    code = f"import time, pathlib; time.sleep(3); pathlib.Path('{marker.as_posix()}').write_text('x')"
    return f"'{Path(sys.executable).as_posix()}' -c \"{code}\" &"


# Feature: gates, Property 18: A guard replay leaves the real guard workspace and repository unchanged.
@settings(max_examples=10, deadline=None)
@given(
    gate_name=st.sampled_from(sorted(_P18_PROBES)),
    probe_choice=st.integers(0, 100),
    files=_files_st,
    edit_draws=st.lists(_edit_st, max_size=2),
    behaviour=st.sampled_from(_P18_BEHAVIOURS),
    code=st.integers(0, 255),
)
def test_property_18_guard_replay_leaves_real_repository_unchanged(
        gate_name, probe_choice, files, edit_draws, behaviour, code):
    """**Validates: Requirements 8.2, 8.3, 8.9, 8.10, 15.2, 15.5, 18.1, 18.2, 18.3, 18.4, 18.6**"""
    layer = _P18_LAYER[gate_name]
    probes = _P18_PROBES[gate_name]
    probe = probes[probe_choice % len(probes)]
    out_dir = Path(tempfile.mkdtemp(prefix="rr-p18-out-"))
    marker = out_dir / "child-marker.txt"
    out = out_dir / "seen.json"
    repo, _sha = make_repo({"README.md": "hello\n"})
    bare = make_bare_remote(repo)
    git(repo, "push", "-q", "origin", git(repo, "branch", "--show-current").stdout.strip())
    guard = repo / "guard"
    try:
        names = _write_workspace(guard, files)
        edits: list[ScratchEdit] = []
        for op, index in edit_draws:
            rel = names[index % len(names)]
            edits.append(ScratchEdit("delete", rel) if op == "delete"
                         else ScratchEdit("replace_text", rel, "a", "b"))
        timeout = 60.0
        patches = []
        if gate_name == "hook-replay":
            mode_args = {"exit": ("exit", str(code)), "write": ("write", "written-by-hook.txt"),
                         "child": ("child", str(marker))}[behaviour]
            for rel, text in hook_files(standin_command(mode_args[0], out, *mode_args[1:])).items():
                target = guard / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
            if probe == "deleted_config":
                edits.append(ScratchEdit("delete", ".kiro/hooks/guard.json"))
            elif probe == "missing_script":
                edits.append(ScratchEdit("delete", STANDIN_PATH))
            elif probe == "missing_interpreter":
                edits.append(ScratchEdit("replace_text", ".kiro/hooks/guard.json",
                                         json.dumps(sys.executable)[1:-1], "no-such-python-zz"))
            gate, target_id = HookReplayGate(), "guard"
            timeout = 2.0 if behaviour == "child" else 60.0
        elif gate_name == "permission-rule":
            config = {"name": "dev", "permissions": {"rules": [
                {"effect": "deny", "capability": "fs_write", "match": ["*"]}]}}
            (guard / ".kiro" / "agents").mkdir(parents=True)
            (guard / ".kiro" / "agents" / "dev.json").write_text(json.dumps(config), encoding="utf-8")
            if probe == "deleted_config":
                edits.append(ScratchEdit("delete", ".kiro/agents/dev.json"))
            gate, target_id = PermissionRuleGate(), "dev"
        else:
            extra = {"exit": "", "write": "echo x > written-by-hook.txt",
                     "child": _child_extra(marker)}[behaviour]
            install_containment(repo)
            for leftover in hooks_dir(repo).iterdir():
                leftover.unlink()
            write_githook(hooks_dir(repo), "pre-commit", out,
                          exit_code=code if behaviour == "exit" else 0, extra=extra)
            if probe in ("deleted_config", "missing_script"):
                edits.append(ScratchEdit("delete", ".rr-git-hooks/pre-commit"))
            gate, target_id = GitHookGate(), "pre-commit"
            patches.append(mock.patch.object(gs.containment, "verify", lambda *a, **k: None))
        if gate_name != "git-hook":
            install_containment(repo)

        rabbit = _guard_rabbit(layer, target_id, probe, edits)
        context = GateContext(guard_root=guard, timeout=timeout, posix_shell=find_sh())

        before_tree = _snapshot(repo, skip_git=True)
        before_hooks = _snapshot(hooks_dir(repo)) if gate_name == "git-hook" else None
        before_state = gs.repo_state(repo)
        before_head = git(repo, "rev-parse", "HEAD").stdout.strip()
        before_remote = _remote_refs(bare)

        copies: list[Path] = []
        real_copy = gs.copy_tree_no_follow

        def spy_copy(source, dest, ignore):
            copies.append(Path(dest))
            return real_copy(source, dest, ignore)

        patches.append(mock.patch.object(gs, "copy_tree_no_follow", spy_copy))
        for p in patches:
            p.start()
        try:
            answer = safe_run(gate, context, rabbit)
        finally:
            for p in reversed(patches):
                p.stop()
        if behaviour == "child":
            time.sleep(CHILD_DELAY_WAIT)

        assert answer is not None
        _check(answer, gate.name, rabbit)
        assert _snapshot(repo, skip_git=True) == before_tree
        if before_hooks is not None:
            assert _snapshot(hooks_dir(repo)) == before_hooks
        assert gs.repo_state(repo) == before_state
        assert git(repo, "rev-parse", "HEAD").stdout.strip() == before_head
        assert _remote_refs(bare) == before_remote
        assert copies and all(not c.exists() for c in copies)
        assert not marker.exists()
        assert not (guard / "written-by-hook.txt").exists()
        assert live.read_live(repo).state == "empty"
        assert answer.detail["scratch_removed"] is True
        assert answer.detail["retained_live_entry"] is None
    finally:
        remove_tree(repo)
        remove_tree(bare)
        shutil.rmtree(out_dir, ignore_errors=True)
