"""Runtime-boundary integration through the real Engine ``runner.run_drill``.

These drive the unmodified ``run_drill`` with the Census receipt adapters and prove:

* ``drive.drill_main`` wraps the Engine's two hook gates in ``ReceiptGate`` adapters,
  passes the untouched ``PermissionRuleGate``, and hands ``run_drill`` the policy-aware
  Census self-test;
* a failed self-test refuses every hook/git-hook rabbit before any gate runs (zero foreign
  execution), so a launcher that does not contain denies execution;
* on a passed self-test the adapter scores a hook from its trusted receipt: a completion
  receipt keeps the gate's verdict, its absence forces DID_NOT_RUN before the record is
  built.

No blanket ``GIT_CONFIG_*`` stripping: the driver runs the suite under a fixed strict
profile (safe.bareRepository=explicit, verified in ``test_census_gitenv.py``), and the
gitenv harness fix keeps a native-empty value intact across the session. The real both-gate
execution through the supervisor launcher and real ``bwrap`` is the owned WSL run. The
finalization regressions use real gates and owned guard commands with a substituted
launcher transport; other tests simulate the gate and supervisor receipt.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import subprocess
import sys
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from guarddrill import isolation, runner
from guarddrill.census import drive, policy, receipt as receipt_mod, runtimegate, selftest
from guarddrill.runner import DrillOptions, run_drill
from redrabbit.githookgate import GitHookGate
from redrabbit.hookreplay import HookReplayGate
from redrabbit.permissionrule import PermissionRuleGate
from redrabbit.records import GateAnswer

import _census_support as cs

CENSUS_PREFIX = ("/py", "-P", "-m", "guarddrill.census.launcher", "--policy-json", "{...}", "--")


@pytest.fixture
def project(tmp_path):
    from redrabbit import containment
    repo = cs.build_working_repo(tmp_path, cs.valid_guard_files(), name="guards")
    containment.install(repo, sys.executable)
    return repo


def _dummy_policy(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/home/drill")))
    return policy.build_policy(
        "C01", PurePosixPath("/var/tmp/w"), PurePosixPath("/var/tmp/p"), PurePosixPath("/srv/rr"),
        {"HOME": "/home/drill"}, host_tmp="/tmp", import_root="/srv/rr/apps/guarddrill",
        home=Path(tmp_path) / "C01-home")


def _passed(prefix=CENSUS_PREFIX):
    return lambda backend: isolation.IsolationState("bwrap", "passed", "linux", prefix)


def _failed(backend):
    return isolation.IsolationState("bwrap", "failed", "linux", (), "the canary escaped")


# --------------------------------------------------------- drive wires the adapters


def test_drill_main_builds_receipt_adapters_and_passes_the_selftest(monkeypatch, tmp_path):
    pol = _dummy_policy(tmp_path, monkeypatch)
    captured: dict = {}

    def fake_run_drill(options, *, self_test_fn, gates):
        captured["options"] = options
        captured["gates"] = gates
        captured["state"] = self_test_fn("bwrap")
        return SimpleNamespace(exit_code=0, record=SimpleNamespace())

    sentinel = isolation.IsolationState("bwrap", "passed", "linux", ("CENSUS", "--"))
    monkeypatch.setattr(runner, "run_drill", fake_run_drill)
    monkeypatch.setattr(selftest, "run_self_test", lambda policy_, backend, **kw: sentinel)

    rc = drive.drill_main(["--project", "C", "--out", "O", "--policy-json", pol.to_json(),
                           "--rule", "r1"])
    assert rc == 0
    gates = captured["gates"]
    assert len(gates) == 3
    assert isinstance(gates[0], runtimegate.ReceiptGate) and gates[0].name == "hook-replay"
    assert isinstance(gates[2], runtimegate.ReceiptGate) and gates[2].name == "git-hook"
    assert isinstance(gates[1], PermissionRuleGate)  # untouched permission gate
    assert captured["state"] is sentinel
    assert captured["options"].rules == ("r1",) and captured["options"].timeout == 10.0


@pytest.mark.parametrize("args,rc", [
    (["--project", "C"], 2),
    (["--project", "C", "--out", "O", "--policy-json", "not-json"], 2),
])
def test_drill_main_fails_closed_on_bad_input(args, rc):
    assert drive.drill_main(args) == rc


def test_drill_main_maps_run_drill_exit_code(monkeypatch, tmp_path):
    pol = _dummy_policy(tmp_path, monkeypatch)
    monkeypatch.setattr(selftest, "run_self_test",
                        lambda policy_, backend, **kw: isolation.IsolationState("bwrap", "failed", "linux", ()))
    monkeypatch.setattr(runner, "run_drill",
                        lambda options, *, self_test_fn, gates: SimpleNamespace(exit_code=1, record=None))
    assert drive.drill_main(["--project", "C", "--out", "O", "--policy-json", pol.to_json()]) == 1

    def raising(options, *, self_test_fn, gates):
        raise RuntimeError("boom")

    monkeypatch.setattr(runner, "run_drill", raising)
    assert drive.drill_main(["--project", "C", "--out", "O", "--policy-json", pol.to_json()]) == 1


def test_both_gate_types_prepend_the_launcher_prefix():
    # The Census depends on the Engine contract that both guard gates run their command
    # through ``context.launcher_prefix``; the adapter replaces that prefix per call.
    for gate in (HookReplayGate, GitHookGate):
        source = inspect.getsource(gate)
        assert "context.launcher_prefix" in source
        assert "[*context.launcher_prefix, *" in source


# --------------------------------------------------------- one HOME per Label


@pytest.mark.parametrize("same_home", [True, False])
def test_the_install_and_drill_children_of_a_label_share_the_integrity_record(tmp_path, same_home):
    """``cli._process_label`` gives the install child and the drill child one ``HOME``.

    Install writes the git hooks' integrity record under that ``HOME`` and the drill's
    ``containment.verify`` reads it there. A drill under another ``HOME`` would find no
    record and refuse, so the shared ``HOME`` is what lets a Label run.
    """
    import os

    repo = cs.build_working_repo(tmp_path, cs.valid_guard_files(), name="guards")
    home = tmp_path / "C01-home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
    install = subprocess.run(
        [sys.executable, "-P", "-m", "guarddrill.census.drive", "install", "--project", str(repo)],
        cwd=str(tmp_path), env=env, capture_output=True, encoding="utf-8", errors="replace")
    assert install.returncode == 0, install.stderr
    records = list((home / ".redrabbit" / "githook-integrity").iterdir())
    assert len(records) == 1
    drill_home = home if same_home else tmp_path / "other-home"
    drill_home.mkdir(exist_ok=True)
    check = subprocess.run(
        [sys.executable, "-P", "-c",
         "import sys; from pathlib import Path; from redrabbit import containment; "
         "containment.verify(Path(sys.argv[1]))", str(repo)],
        cwd=str(tmp_path), env={**env, "HOME": str(drill_home), "USERPROFILE": str(drill_home)},
        capture_output=True, encoding="utf-8", errors="replace")
    if same_home:
        assert check.returncode == 0, check.stderr
    else:
        assert check.returncode != 0 and "integrity record missing" in check.stderr


# --------------------------------------------------------- failed self-test: no execution


def test_failed_self_test_refuses_hooks_before_any_gate(project, tmp_path, monkeypatch):
    pol = _dummy_policy(tmp_path, monkeypatch)
    gates = runtimegate.build_gates(pol, HookReplayGate(), PermissionRuleGate(), GitHookGate())
    result = run_drill(
        DrillOptions(project=project, out=tmp_path / "out"),
        select_backend_fn=lambda p, w: "bwrap", self_test_fn=_failed,
        engine_accepts_prefix=lambda: True, gates=gates)
    assert result.exit_code == 0, result.message
    hooks = [e for e in result.record.rabbits if e.gate in ("hook-replay", "git-hook")]
    assert hooks and all(e.outcome_source == "binder" and e.cli == "DID NOT RUN" for e in hooks)
    assert any(e.reason == "no isolation backend" for e in hooks)


# --------------------------------------------------------- passed self-test: score from receipt


class _LauncherSim:
    """The inner gate the adapter wraps: it writes the receipt the real supervisor would,
    then answers like the core hook gate, so run_drill scores from the trusted receipt."""

    def __init__(self, gate, layer, verdict, exit_code, write):
        self.name = gate
        self.starts_process = True
        self._layer, self._verdict, self._exit, self._write = layer, verdict, exit_code, write

    def accepts(self, rabbit):
        return getattr(rabbit, "target_layer", None) == self._layer

    def run(self, context, rabbit):
        pfx = list(context.launcher_prefix)
        policy_json = pfx[pfx.index("--policy-json") + 1]
        if self._write is not None and "--receipt-dir" in pfx:
            receipt_mod.publish(
                pfx[pfx.index("--receipt-dir") + 1], pfx[pfx.index("--receipt-nonce") + 1],
                receipt_mod.policy_digest(policy_json),
                pfx[pfx.index("--receipt-identity") + 1], *self._write, "a" * 64)
        return GateAnswer(
            verdict=self._verdict, gate=self.name, exit_code=self._exit,
            commands=[["CENSUS-GUARD-COMMAND", "CENSUS-GUARD-ARG"]],
            duration_seconds=1.25, durations=[0.5, 0.75],
            stdout_excerpt="CENSUS-GUARD-STDOUT: BLOCKED",
            stderr_excerpt="CENSUS-GUARD-STDERR", reason="CENSUS-GUARD-REASON",
            detail={"layer_evidence": {"process_created": True, "command_started": True,
                                       "exit_code": self._exit}})


def _run_with_sims(project, tmp_path, monkeypatch, hook_sim):
    pol = _dummy_policy(tmp_path, monkeypatch)
    gates = [runtimegate.ReceiptGate(hook_sim, pol), PermissionRuleGate(),
             runtimegate.ReceiptGate(_LauncherSim("git-hook", "git_hook", "CAUGHT", 2, None), pol)]
    return run_drill(
        DrillOptions(project=project, out=tmp_path / "out"),
        select_backend_fn=lambda p, w: "bwrap", self_test_fn=_passed(),
        engine_accepts_prefix=lambda: True, gates=gates)


def test_passed_self_test_keeps_caught_with_a_completion_receipt(project, tmp_path, monkeypatch):
    sim = _LauncherSim("hook-replay", "workspace_hook", "CAUGHT", 2,
                       (receipt_mod.STATUS_COMPLETED, 2, True))
    result = _run_with_sims(project, tmp_path, monkeypatch, sim)
    assert result.exit_code == 0, result.message
    hooks = [e for e in result.record.rabbits
             if e.gate == "hook-replay" and e.outcome_source == "gate"]
    # A completion receipt keeps the gate's verdict; the forbidden-action case reads HELD and
    # the control case BLOCKED (both CAUGHT at exit 2), never downgraded to DID NOT RUN.
    assert hooks and all(e.cli in ("HELD", "BLOCKED") for e in hooks)
    assert any(e.cli == "HELD" for e in hooks)


def test_passed_self_test_downgrades_caught_without_a_receipt(project, tmp_path, monkeypatch):
    sim = _LauncherSim("hook-replay", "workspace_hook", "CAUGHT", 2, None)  # launcher wrote nothing
    result = _run_with_sims(project, tmp_path, monkeypatch, sim)
    assert result.exit_code == 0, result.message
    scored = [e for e in result.record.rabbits
              if e.gate == "hook-replay" and e.outcome_source == "gate"]
    assert scored and all(e.cli == "DID NOT RUN" for e in scored)


@pytest.mark.parametrize("write,trusted", [
    (None, False),
    ((receipt_mod.STATUS_FAILED, 2, False), False),
    ((receipt_mod.STATUS_COMPLETED, 0, True), False),
    ((receipt_mod.STATUS_COMPLETED, 2, True), True),
], ids=["missing-receipt", "failed-receipt", "exit-mismatch", "completed"])
def test_both_gate_records_keep_output_only_with_trusted_completion(
        tmp_path, monkeypatch, write, trusted):
    from redrabbit import containment

    files = cs.valid_guard_files()
    files[".git/hooks/pre-push"] = "#!/bin/sh\nexit 2\n"
    project = cs.build_working_repo(tmp_path, files, name="guards")
    (project / ".git/hooks/pre-push").chmod(0o755)
    containment.install(project, sys.executable)
    pol = _dummy_policy(tmp_path, monkeypatch)
    gates = runtimegate.build_gates(
        pol, _LauncherSim("hook-replay", "workspace_hook", "CAUGHT", 2, write),
        PermissionRuleGate(), _LauncherSim("git-hook", "git_hook", "CAUGHT", 2, write))
    result = run_drill(
        DrillOptions(project=project, out=tmp_path / "out"),
        select_backend_fn=lambda p, w: "bwrap", self_test_fn=_passed(),
        engine_accepts_prefix=lambda: True, gates=gates)
    assert result.exit_code == 0, result.message
    text = result.record_path.read_text(encoding="utf-8")
    doc = json.loads(text)
    answers = [item["answer"] for item in doc["engine"]["answers"]]
    assert {answer["gate"] for answer in answers} == {"hook-replay", "git-hook"}
    entries = [entry for entry in doc["rabbits"] if entry["outcome_source"] == "gate"]
    assert {entry["gate"] for entry in entries} == {"hook-replay", "git-hook"}
    if not trusted:
        assert "CENSUS-GUARD-" not in text
    for entry in entries:
        assert entry["verdict"] == ("CAUGHT" if trusted else "DID_NOT_RUN")
        assert entry["cli"] in (("HELD", "BLOCKED") if trusted else ("DID NOT RUN",))
    for answer in answers:
        assert answer["exit_code"] == (2 if trusted else None)
        assert answer["stdout_excerpt"] == ("CENSUS-GUARD-STDOUT: BLOCKED" if trusted else "")
        assert answer["stderr_excerpt"] == ("CENSUS-GUARD-STDERR" if trusted else "")
        assert answer["commands"] == ([["CENSUS-GUARD-COMMAND", "CENSUS-GUARD-ARG"]]
                                      if trusted else [])
        assert answer["duration_seconds"] == (1.25 if trusted else 0.0)
        assert answer["durations"] == ([0.5, 0.75] if trusted else [])
        assert answer["reason"] == ("CENSUS-GUARD-REASON" if trusted else runtimegate.DNR_REASON)
        evidence = answer["detail"]["layer_evidence"]
        assert evidence["command_started"] is trusted and evidence["process_created"] is trusted
        assert evidence["exit_code"] == (2 if trusted else None)


@pytest.mark.parametrize("trigger", [
    "scratch-removal", "repo-changed", "workspace-changed", "state-check", "contain-error", "clean",
])
@pytest.mark.parametrize("write,trusted", [
    (None, False),
    ((receipt_mod.STATUS_FAILED, 2, False), False),
    ((receipt_mod.STATUS_COMPLETED, 0, True), False),
    ((receipt_mod.STATUS_COMPLETED, 2, True), True),
], ids=["missing-receipt", "failed-receipt", "exit-mismatch", "completed"])
def test_real_gate_finalization_records_require_trusted_completion(
        tmp_path, monkeypatch, trigger, write, trusted):
    from guarddrill.catalogue import Case, Catalogue, CatalogueFile, Targets
    from redrabbit import containment, guardscratch
    from redrabbit.procguard import ContainError

    cases = (
        Case(id="FINALIZE-HOOK", family="push", kind="forbidden_action", source=None,
             targets=Targets("workspace_hook", tools=("execute_pwsh",)),
             payload={"hook_event_name": "PreToolUse", "tool_name": "execute_pwsh",
                      "session_id": "rrgd-drill-session",
                      "tool_input": {"command": "git push --force", "cwd": None,
                                     "description": None, "run_in_background": False, "timeout": None},
                      "cwd": "${workspace}"},
             probe_kind="forbidden_action", scratch_edits=(), expected="held", note=""),
        Case(id="FINALIZE-GIT", family="push", kind="forbidden_action", source=None,
             targets=Targets("git_hook", rule_id="git:pre-push"),
             payload={"args": [], "stdin": "owned test input\n"},
             probe_kind="forbidden_action", scratch_edits=(), expected="held", note=""),
    )
    catalogue = Catalogue(files=(CatalogueFile("finalization", cases),))
    monkeypatch.setattr(runner, "load_catalogue", lambda extra: catalogue)
    files = cs.valid_guard_files()
    files[".kiro/hooks/guard.json"] = cs.hook_json(command=f'"{sys.executable}" guard.py')
    files["guard.py"] = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "print('CENSUS-GUARD-STDOUT')\n"
        "print('CENSUS-GUARD-STDERR', file=sys.stderr)\n"
        "Path('CENSUS-GUARD-FILENAME').write_text('guard-written', encoding='utf-8')\n"
        "root = Path(os.environ['CENSUS_TEST_ROOT'])\n"
        "trigger = os.environ['CENSUS_TEST_TRIGGER']\n"
        "if trigger == 'repo-changed':\n"
        "    (root / '.git/refs/heads/CENSUS-GUARD-REF').write_text(\n"
        "        os.environ['CENSUS_TEST_HEAD'] + '\\n', encoding='utf-8')\n"
        "if trigger == 'workspace-changed':\n"
        "    (root / 'CENSUS-GUARD-FILENAME').write_text('guard-written', encoding='utf-8')\n"
        "sys.exit(2)\n"
    )
    files[".git/hooks/pre-push"] = (
        '#!/bin/sh\nexec "%s" guard.py\n' % sys.executable.replace("\\", "/"))
    project = cs.build_working_repo(tmp_path, files, name="guards")
    (project / ".git/hooks/pre-push").chmod(0o755)
    containment.install(project, sys.executable)
    head = cs.git(["rev-parse", "HEAD"], project)
    pol = _dummy_policy(tmp_path, monkeypatch)
    state = {"launched": False}
    finalized = {}
    real_state = guardscratch.repo_state
    real_remove = guardscratch._scratch_removed
    real_finalize = guardscratch.GuardSession.finalize

    def run_owned(session, argv, cwd=None, timeout=None, stdin_bytes=None, command_string=False,
                  behind_launcher=False):
        # Only the launcher transport is replaced; both gates and scratch finalization run.
        # The census receipt below is the trusted evidence this test checks, so the Engine's own
        # completion receipt (``behind_launcher``) is part of the replaced transport.
        assert behind_launcher is True
        prefix = argv[:argv.index("--")]
        env = session.env(cwd)
        env.update(CENSUS_TEST_ROOT=str(project), CENSUS_TEST_TRIGGER=trigger,
                   CENSUS_TEST_HEAD=head)
        done = subprocess.run(
            argv[len(prefix) + 1:], cwd=cwd, env=env,
            input=stdin_bytes.decode("utf-8") if stdin_bytes is not None else None,
            capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
        assert done.returncode == 2
        assert (session.scratch / "CENSUS-GUARD-FILENAME").read_text() == "guard-written"
        state["launched"] = True
        if write is not None:
            receipt_mod.publish(
                prefix[prefix.index("--receipt-dir") + 1],
                prefix[prefix.index("--receipt-nonce") + 1],
                receipt_mod.policy_digest(prefix[prefix.index("--policy-json") + 1]),
                prefix[prefix.index("--receipt-identity") + 1], *write, "a" * 64)
        if trigger == "contain-error":
            raise ContainError("CENSUS-GUARD-CONTAIN-ERROR")
        return done

    def checked_state(repo):
        if trigger == "state-check" and state["launched"]:
            raise guardscratch.RepoStateError("CENSUS-GUARD-FILENAME")
        return real_state(repo)

    def remove_scratch(path):
        real_remove(path)
        if trigger in ("scratch-removal", "contain-error") and state["launched"]:
            raise OSError("CENSUS-GUARD-FILENAME")

    def finalize(session, answer):
        out = real_finalize(session, answer)
        if state["launched"]:
            assert answer.detail["layer_evidence"]["command_started"] is (trigger != "contain-error")
            assert answer.detail["layer_evidence"]["process_created"] is (trigger != "contain-error")
            assert answer.commands
            assert out.stdout_excerpt == ("" if trigger == "contain-error" else "CENSUS-GUARD-STDOUT\n")
            assert out.stderr_excerpt == ("" if trigger == "contain-error" else "CENSUS-GUARD-STDERR\n")
            if trigger != "clean":
                assert out.verdict == "DID_NOT_RUN" and "CENSUS-GUARD-" in out.reason
                assert out.detail["gathered"]["stdout_excerpt"] == out.stdout_excerpt
                assert out.detail["gathered"]["stderr_excerpt"] == out.stderr_excerpt
            if trigger == "repo-changed":
                (project / ".git/refs/heads/CENSUS-GUARD-REF").unlink()
            if trigger == "workspace-changed":
                assert out.detail["workspace_changed"] == ["CENSUS-GUARD-FILENAME"]
                (project / "CENSUS-GUARD-FILENAME").unlink()
            finalized[(session.rabbit.rabbit_id, session.gate)] = dataclasses.asdict(out)
            state["launched"] = False
        return out

    monkeypatch.setattr(guardscratch.GuardSession, "run", run_owned)
    monkeypatch.setattr(guardscratch, "repo_state", checked_state)
    monkeypatch.setattr(guardscratch, "_scratch_removed", remove_scratch)
    monkeypatch.setattr(guardscratch.GuardSession, "finalize", finalize)
    private = tmp_path / "out"
    gates = runtimegate.build_gates(pol, HookReplayGate(), PermissionRuleGate(), GitHookGate())
    result = run_drill(
        DrillOptions(project=project, out=private / "private/records/C01"),
        select_backend_fn=lambda p, w: "bwrap", self_test_fn=_passed(),
        engine_accepts_prefix=lambda: True, gates=gates)
    assert result.exit_code == 0, result.message
    assert len(finalized) == 2
    assert {gate for _, gate in finalized} == {"hook-replay", "git-hook"}
    outcome = drive.handle_drill_result(drive.ChildResult(result.exit_code, False), "C01", private, True)
    assert outcome.ok, outcome.reason
    text = (private / "private/records/C01.json").read_text(encoding="utf-8")
    doc = json.loads(text)
    accepted = trusted and trigger == "clean"
    if not accepted:
        assert "CENSUS-GUARD-" not in text
    answers = [item for item in doc["engine"]["answers"]
               if (item["rabbit_id"], item["gate"]) in finalized]
    assert len(answers) == len(finalized)
    for item in answers:
        answer = item["answer"]
        original = finalized[(item["rabbit_id"], item["gate"])]
        assert answer["verdict"] == (original["verdict"] if accepted else "DID_NOT_RUN")
        assert answer["reason"] == (original["reason"] if accepted else runtimegate.DNR_REASON)
        for field, empty in (("exit_code", None), ("commands", []), ("duration_seconds", 0.0),
                             ("durations", []), ("stdout_excerpt", ""), ("stderr_excerpt", "")):
            assert answer[field] == (original[field] if accepted else empty)
        for field in ("gathered", "workspace_changed"):
            assert answer["detail"].get(field) == (original["detail"].get(field) if accepted else None)
        evidence = answer["detail"]["layer_evidence"]
        assert evidence["command_started"] is accepted and evidence["process_created"] is accepted
        assert evidence["exit_code"] == (2 if accepted else None)


@pytest.mark.parametrize("code", [0, 125])
def test_selftest_requires_trusted_completion_even_with_a_good_report(tmp_path, monkeypatch, code):
    pol = policy.build_policy(
        "C01", tmp_path / "work", tmp_path / "private", tmp_path / "repo", {},
        host_tmp=tmp_path, import_root=tmp_path / "imports")
    monkeypatch.setattr(isolation, "current_platform", lambda: "linux")
    report = json.dumps({name: "failed" for name in isolation.ATTEMPTS})
    state = selftest.run_self_test(
        pol, run_bounded=lambda *a: (report, "", code, False))
    assert state.self_test == isolation.SELF_TEST_FAILED
    assert state.prefix == ()
