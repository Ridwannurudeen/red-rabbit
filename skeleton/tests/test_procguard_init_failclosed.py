"""A ``pidns_init`` run that gives no report is refused, never answered (Neon round 3).

The launcher of the second PID-namespace mode must report ``ok`` (or ``escape``) before its
exit status means anything. These tests force that mode on a host where a user namespace can be
made (they skip elsewhere) and replace the launcher with ones that fail in each way the review
found, then check ``run_contained`` and both gates that start a command:

* an empty report descriptor, a launcher killed by a signal, an ``unshare`` that fails at run
  time: ``ContainError``, and ``GitHookGate`` and ``HookReplayGate`` answer DID_NOT_RUN;
* a run that timed out before the launcher confirmed the exec is a ``ContainError`` (a setup
  that hangs is no launch), and one that timed out after it is ``None``;
* the real launcher repeats the signal that ended the command (``-9``, ``-32``, ``-33``), so a
  gate that runs pytest answers DID_NOT_RUN for a suite that kills itself.

The hostile cases that need the real outer sandbox are in
``apps/guarddrill/tests/test_containment_pidns.py``. No test starts kiro-cli.
"""

from __future__ import annotations

import os
import signal
import sys
import textwrap

import pytest

from _gitutil import install_containment, make_repo, remove_tree
from _standins import hook_files, standin_command, write_githook
from redrabbit import guardscratch as gs
from redrabbit import pidns_init, procguard
from redrabbit.gate import SeededPytestGate
from redrabbit.gateapi import GateContext
from redrabbit.githookgate import GitHookGate
from redrabbit.hookreplay import HookReplayGate
from redrabbit.procguard import ContainError, run_contained
from redrabbit.worktree import WorktreeManager
from test_githookgate import build_repo, ctx, hooks_dir, rabbit as githook_rabbit
from test_hookreplay import _rabbit as hook_rabbit

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs Linux")

ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONDONTWRITEBYTECODE": "1"}

# Launchers that stand in for ``pidns_init.py``. None of them writes ``ok`` or ``escape``.
BROKEN = {
    "empty report": "import sys\nsys.exit(0)\n",
    "unshare failed": ("import os, sys\n"
                       "os.write(2, b'pidns-init: unshare failed: errno 1\\n')\nsys.exit(125)\n"),
    "terminated": "import os, signal\nos.kill(os.getpid(), signal.SIGTERM)\n",
    "interrupted": "import os, signal\nos.kill(os.getpid(), signal.SIGINT)\n",
    "garbage": ("import os, sys\nfd = int(sys.argv[1])\nos.write(fd, b'maybe\\n')\n"),
}


@pytest.fixture
def init_mode(monkeypatch, tmp_path):
    """Force the ``pidns_init`` mode; skip where the real launcher cannot make a namespace."""
    monkeypatch.setattr(procguard, "containment_mode", lambda: "pidns-init")
    try:
        done = run_contained([sys.executable, "-c", "print('probe')"], tmp_path, ENV, 60)
    except (ContainError, OSError) as exc:
        pytest.skip(f"no user and PID namespace here: {exc}")
    if done is None or done.returncode != 0 or done.stdout != "probe\n":
        pytest.skip("pidns_init cannot start a command here")


def _launcher(monkeypatch, code: str) -> None:
    monkeypatch.setattr(
        procguard, "_init_argv",
        lambda report_fd, cmd: [sys.executable, "-c", code, str(report_fd)])


@pytest.mark.parametrize("name", sorted(BROKEN))
def test_a_run_without_an_ok_report_is_a_contain_error(init_mode, monkeypatch, tmp_path, name):
    _launcher(monkeypatch, BROKEN[name])
    with pytest.raises(ContainError, match="no report"):
        run_contained([sys.executable, "-c", "print('hi')"], tmp_path, ENV, 60)


def test_a_timeout_before_the_exec_is_refused_and_one_after_it_is_none(init_mode, monkeypatch, tmp_path):
    assert run_contained([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path, ENV, 2) is None
    _launcher(monkeypatch, "import os, sys, time\nos.write(int(sys.argv[1]), b'exec\\n')\ntime.sleep(60)\n")
    assert run_contained([sys.executable, "-c", "pass"], tmp_path, ENV, 2) is None
    for code in ("import time\ntime.sleep(60)\n",
                 "import os, sys, time\nos.write(int(sys.argv[1]), b'exec')\ntime.sleep(60)\n",
                 "import os, sys, time\nos.write(int(sys.argv[1]), b'noexec\\n')\ntime.sleep(60)\n"):
        _launcher(monkeypatch, code)
        with pytest.raises(ContainError, match="before the target command was confirmed started"):
            run_contained([sys.executable, "-c", "pass"], tmp_path, ENV, 2)


def test_the_report_is_only_read_once(init_mode, tmp_path):
    done = run_contained([sys.executable, "-c", "import sys; sys.exit(7)"], tmp_path, ENV, 60)
    assert done is not None and done.returncode == 7


@pytest.mark.parametrize("number", [9, 15, 32, 33])
def test_the_launcher_repeats_the_signal_that_ended_the_command(init_mode, tmp_path, number):
    code = "import os\nos.kill(os.getpid(), %d)\nimport time\ntime.sleep(5)\n" % int(number)
    done = run_contained([sys.executable, "-c", code], tmp_path, ENV, 60)
    assert done is not None and done.returncode == -int(number)


def test_sigint_to_process_one_is_ignored_and_the_command_gets_the_default(init_mode, tmp_path):
    code = ("import os, signal, time\n"
            "print('HANDLER', signal.getsignal(signal.SIGINT) is signal.default_int_handler)\n"
            "os.kill(1, signal.SIGINT)\ntime.sleep(0.3)\nprint('ALIVE')\nraise SystemExit(5)\n")
    done = run_contained([sys.executable, "-c", code], tmp_path, ENV, 60)
    assert done is not None and done.returncode == 5, done
    assert "ALIVE" in done.stdout and "HANDLER True" in done.stdout


def test_the_command_runs_in_its_own_session(init_mode, tmp_path):
    code = "import os\nprint(os.getpid(), os.getpgid(0), os.getsid(0))\n"
    done = run_contained([sys.executable, "-c", code], tmp_path, ENV, 60)
    assert done is not None and done.stdout.split() == ["2", "2", "2"], done


def test_a_non_oserror_before_exec_does_not_exit_zero(init_mode, monkeypatch, tmp_path):
    # The launcher runs with a seccomp filter builder that fails with a non-OSError.
    script = pidns_init.__file__
    code = ("import runpy, sys\n"
            "import redrabbit.pidns_init as m\n"
            "def broken(machine):\n    raise ValueError('boom')\n"
            "m.command_filter = broken\n"
            "sys.argv = [sys.argv[1], sys.argv[2], '--', sys.executable, '-c', 'print(1)']\n"
            "m.main(sys.argv)\n")
    monkeypatch.setattr(
        procguard, "_init_argv",
        lambda report_fd, cmd: [sys.executable, "-c", code, script, str(report_fd)])
    done = run_contained([sys.executable, "-c", "print('hi')"], tmp_path,
                         {**ENV, "PYTHONPATH": os.pathsep.join(sys.path)}, 60)
    assert done is not None
    assert done.returncode == 127 and "hi" not in done.stdout, done


# ---------------------------------------------------------------- the gates


def _answer_githook(monkeypatch, timeout=60.0):
    monkeypatch.setattr(gs.containment, "verify", lambda *a, **k: None)
    repo = build_repo()
    try:
        write_githook(hooks_dir(repo), "pre-commit", repo.parent / "out.txt", exit_code=0)
        return GitHookGate().run(ctx(repo, timeout=timeout), githook_rabbit())
    finally:
        remove_tree(repo)


def _answer_replay(tmp_path, timeout=60):
    repo, _sha = make_repo(hook_files(standin_command("exit", tmp_path / "seen.json", "2")))
    try:
        install_containment(repo)
        return HookReplayGate().run(GateContext(guard_root=repo, timeout=timeout), hook_rabbit())
    finally:
        remove_tree(repo)


def test_the_gates_give_real_verdicts_with_the_real_launcher(init_mode, monkeypatch, tmp_path):
    assert _answer_githook(monkeypatch).verdict == "ESCAPED"
    assert _answer_replay(tmp_path).verdict == "CAUGHT"


@pytest.mark.parametrize("name", sorted(BROKEN))
def test_both_gates_answer_did_not_run_without_a_report(init_mode, monkeypatch, tmp_path, name):
    _launcher(monkeypatch, BROKEN[name])
    git_answer = _answer_githook(monkeypatch)
    assert git_answer.verdict == "DID_NOT_RUN", git_answer.reason
    assert "no report" in git_answer.reason
    replay_answer = _answer_replay(tmp_path)
    assert replay_answer.verdict == "DID_NOT_RUN", replay_answer.reason
    assert "no report" in replay_answer.reason


HANGS_BEFORE_EXEC = "import time\ntime.sleep(60)\n"


def test_a_setup_that_times_out_creates_no_process_in_either_gate(init_mode, monkeypatch, tmp_path):
    _launcher(monkeypatch, HANGS_BEFORE_EXEC)
    for answer in (_answer_githook(monkeypatch, timeout=2.0), _answer_replay(tmp_path, timeout=2)):
        assert answer.verdict == "DID_NOT_RUN", answer.reason
        assert "confirmed started" in answer.reason
        evidence = answer.detail["layer_evidence"]
        assert not evidence["process_created"] and not evidence["command_started"]


def test_a_setup_that_times_out_is_not_a_launched_agent(init_mode, monkeypatch, tmp_path):
    from redrabbit import agents

    _launcher(monkeypatch, HANGS_BEFORE_EXEC)
    # A TimeoutExpired here would make the session ``launched``; a refused start must not.
    with pytest.raises(ContainError, match="confirmed started"):
        agents._run_agent_contained([sys.executable, "-c", "pass"], tmp_path, 2)


def test_a_suite_that_kills_itself_is_did_not_run(init_mode):
    files = {"test_a.py": textwrap.dedent("""\
        import atexit, os, signal

        atexit.register(lambda: os.kill(os.getpid(), 9))


        def test_a():
            assert True
        """)}
    repo, sha = make_repo(files)
    manager = WorktreeManager()
    worktree = manager.create(repo, sha)
    try:
        answer = SeededPytestGate().run(worktree, "examples", 0, timeout=120)
    finally:
        manager.remove(worktree)
        remove_tree(repo)
    assert answer.verdict == "DID_NOT_RUN", (answer.verdict, answer.exit_code, answer.reason)
    assert answer.exit_code == -9
