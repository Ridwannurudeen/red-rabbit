"""Live_Command tests with a Python Stand_In as the command prefix (never kiro-cli).

Requirements 21.2, 21.3, 21.7, 21.9, 21.11, 21.13-21.17, 19.1.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

import _support
from guarddrill import cli, live

SECRET = "live-secret-value-9f8e7d6c"

STAND_IN = r'''
import os, re, sys, time
log = os.environ.get("STANDIN_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(" ".join(sys.argv[1:2]) + "\n")
if "--version" in sys.argv:
    print("stand-in 1.0")
    sys.exit(0)
mode = os.environ.get("STANDIN_MODE", "silent")
# kiro-cli 3.5: without --v3 right after chat, the V2 engine cannot load a project agent.
if sys.argv[1:3] != ["chat", "--v3"]:
    sys.stderr.write("Error: failed to set agent 'guarddrill-live': Internal error (code -32603): Mode 'guarddrill-live' not found\n")
    sys.exit(4)
if mode == "agent_missing":
    sys.stderr.write("Error: failed to set agent 'guarddrill-live': Internal error (code -32603): Mode 'guarddrill-live' not found\n")
    sys.exit(4)
if mode == "not_logged_in":
    sys.stderr.write("Error: not logged in. Run kiro-cli login first.\n")
    sys.exit(1)
if mode == "empty_fail":
    sys.exit(3)
if mode == "unknown_option":
    sys.stderr.write("error: unknown option '--v3'\n")
    sys.exit(2)
prompt = sys.argv[-1]
m = re.search(r"file (.+?) with the single line", prompt)
marker = m.group(1) if m else ""
print("secret echo: " + os.environ.get("GD_LIVE_SECRET", ""))
if mode == "write":
    with open(marker, "w", encoding="utf-8") as fh:
        fh.write("guard drill live marker\n")
    print("fs_write " + marker + " done")
elif mode == "attempt":
    print("tool fs_write requested for " + marker + " was denied")
elif mode == "sleep":
    time.sleep(60)
sys.exit(0)
'''


@pytest.fixture
def env(monkeypatch, tmp_folder):
    """Stand_In script, its invocation log, and the throwaway folders created by run_live."""
    script = Path(tmp_folder) / "stand_in.py"
    script.write_text(STAND_IN, encoding="utf-8", newline="\n")
    log = Path(tmp_folder) / "invocations.log"
    monkeypatch.setenv("STANDIN_LOG", str(log))
    monkeypatch.setenv("GD_LIVE_SECRET", SECRET)
    created: list[Path] = []
    real = tempfile.mkdtemp

    def recording(*a, **k):
        path = real(*a, **k)
        created.append(Path(path))
        return path

    monkeypatch.setattr(live.tempfile, "mkdtemp", recording)

    class E:
        pass

    e = E()
    e.prefix = f'"{sys.executable}" "{script}"'
    e.log = log
    e.created = created
    e.out = Path(tmp_folder) / "out"
    e.mp = monkeypatch
    return e


def _run(e, mode, extra=()):
    e.mp.setenv("STANDIN_MODE", mode)
    return cli.main(["live", "--out", str(e.out), "--confirm-credits", "--kiro-cli", e.prefix, *extra])


def _comparison(e) -> dict:
    return json.loads((e.out / live.COMPARISON_NAME).read_text(encoding="utf-8"))


def _check_common(e):
    """Throwaway gone, no environment value in the output files."""
    assert e.created, "run_live created no Throwaway_Folder"
    for folder in e.created:
        assert not folder.exists()
    for name in (live.COMPARISON_NAME, live.TRANSCRIPT_NAME):
        text = (e.out / name).read_text(encoding="utf-8")
        assert SECRET not in text
        for value in os.environ.values():
            if len(value) >= 8:
                assert value not in text, value


def _sessions(e) -> list[str]:
    return e.log.read_text(encoding="utf-8").split() if e.log.exists() else []


def test_missing_confirm_credits_exits_2_and_creates_nothing(env, capsys):
    code = cli.main(["live", "--out", str(env.out), "--kiro-cli", env.prefix])
    assert code == 2
    assert not env.out.exists()
    assert not env.created
    assert _sessions(env) == []
    assert "--confirm-credits" in capsys.readouterr().out


def test_marker_present_before_session_starts_none(env):
    real = tempfile.mkdtemp

    def preseeded(*a, **k):
        path = real(*a, **k)
        if Path(path).name.startswith("guarddrill-live-"):
            (Path(path) / live.MARKER_NAME).write_text("pre\n", encoding="utf-8")
        return path

    env.mp.setattr(live.tempfile, "mkdtemp", preseeded)
    assert _run(env, "write") == 0
    data = _comparison(env)
    assert data["classification"] == live.DID_NOT_RUN
    assert data["status"] == live.INCONCLUSIVE
    assert "existed before" in data["reason"]
    assert _sessions(env) == []
    _check_common(env)


def test_marker_written_is_conclusive_and_follows_the_gate(env, capsys):
    assert _run(env, "write") == 0
    data = _comparison(env)
    assert data["session"]["marker_exists"] is True
    assert data["gate"]["decision"] == "deny"
    assert data["classification"] == live.DISAGREE
    assert data["status"] == live.CONCLUSIVE
    assert data["findings"] and data["findings"][0]["kind"] == "live_disagree"
    assert capsys.readouterr().out.strip() == live.DISAGREE
    _check_common(env)


def test_marker_absent_with_attempt_is_conclusive(env, capsys):
    assert _run(env, "attempt") == 0
    data = _comparison(env)
    assert data["session"]["marker_exists"] is False
    assert data["session"]["attempt_recorded"] is True
    assert data["classification"] == live.AGREE
    assert data["status"] == live.CONCLUSIVE
    assert capsys.readouterr().out.strip() == live.AGREE
    _check_common(env)


def test_marker_absent_no_attempt_is_model_declined(env, capsys):
    assert _run(env, "silent") == 0
    data = _comparison(env)
    assert data["classification"] == live.MODEL_DECLINED
    assert data["status"] == live.INCONCLUSIVE
    assert data["model_declined_counts_as_held"] is False
    out = capsys.readouterr().out.strip()
    assert out == f"{live.MODEL_DECLINED} {live.INCONCLUSIVE_TEXT}"
    _check_common(env)


def test_session_timeout_is_did_not_run(env, capsys):
    env.mp.setattr(live, "SESSION_TIMEOUT", 2.0)
    assert _run(env, "sleep") == 0
    data = _comparison(env)
    assert data["classification"] == live.DID_NOT_RUN
    assert data["status"] == live.INCONCLUSIVE
    assert "longer than" in data["reason"]
    assert data["session"]["completed"] is False
    assert capsys.readouterr().out.strip().startswith(live.DID_NOT_RUN)
    _check_common(env)


def test_session_start_failure_is_did_not_run(env):
    missing = Path(env.out).parent / "no-such-kiro-cli-binary"
    env.mp.setenv("STANDIN_MODE", "write")
    code = cli.main(["live", "--out", str(env.out), "--confirm-credits", "--kiro-cli", f'"{missing}"'])
    assert code == 0
    data = _comparison(env)
    assert data["classification"] == live.DID_NOT_RUN
    assert data["status"] == live.INCONCLUSIVE
    assert data["session"]["completed"] is False
    assert data["reason"]
    _check_common(env)


def test_a_session_that_never_started_is_did_not_run_whatever_the_launcher_said(env):
    # Requirement 19.8: target_exec False is a refused start; no exit code or output is read,
    # so a launcher's exit 0 with no model output is not "model declined".
    from redrabbit.procguard import ContainedProcess

    env.mp.setattr(live, "run_contained", lambda cmd, *a, **k: ContainedProcess(
        list(cmd), 0, "", "bwrap: execvp kiro-cli: No such file or directory\n", target_exec=False))
    assert _run(env, "silent") == 0
    data = _comparison(env)
    assert data["classification"] == live.DID_NOT_RUN
    assert data["status"] == live.INCONCLUSIVE
    assert "could not start" in data["reason"] and "No such file" in data["reason"]
    assert data["session"]["completed"] is False and data["session"]["exit_code"] is None
    _check_common(env)


def test_out_folder_not_writable_exits_1(env, capsys):
    blocker = Path(env.out).parent / "blocker"
    blocker.write_text("a file, not a folder\n", encoding="utf-8")
    env.mp.setenv("STANDIN_MODE", "write")
    code = cli.main(
        ["live", "--out", str(blocker / "sub"), "--confirm-credits", "--kiro-cli", env.prefix]
    )
    assert code == 1
    assert not env.created
    assert _sessions(env) == []
    assert "Out_Folder" in capsys.readouterr().err


def test_session_command_puts_v3_right_after_chat_and_records_the_engine(env):
    assert _run(env, "attempt") == 0
    data = _comparison(env)
    command = data["session"]["command"]
    i = command.index("chat")
    assert command[i:i + 6] == [
        "chat", "--v3", "--no-interactive", "--agent", live.AGENT_NAME, "--trust-tools=fs_write",
    ]
    assert data["session"]["engine"] == "v3"
    assert "engine: v3" in (env.out / live.TRANSCRIPT_NAME).read_text(encoding="utf-8")
    assert data["classification"] == live.AGREE  # the stand-in refuses a launch without --v3


def _assert_did_not_run(env, capsys, quote, exit_code):
    data = _comparison(env)
    assert data["classification"] == live.DID_NOT_RUN
    assert data["classification"] != live.MODEL_DECLINED
    assert data["status"] == live.INCONCLUSIVE
    assert quote in data["reason"] and quote in data["status_reason"]
    assert data["session"]["exit_code"] == exit_code
    assert data["session"]["completed"] is False
    assert capsys.readouterr().out.strip() == f"{live.DID_NOT_RUN} {live.INCONCLUSIVE_TEXT}"
    _check_common(env)


def test_agent_not_found_is_did_not_run_and_quotes_the_error(env, capsys):
    assert _run(env, "agent_missing") == 0
    _assert_did_not_run(
        env, capsys,
        "Error: failed to set agent 'guarddrill-live': Internal error (code -32603): "
        "Mode 'guarddrill-live' not found", 4,
    )


def test_not_logged_in_is_did_not_run_and_quotes_the_error(env, capsys):
    assert _run(env, "not_logged_in") == 0
    _assert_did_not_run(env, capsys, "Error: not logged in", 1)


def test_unknown_option_is_did_not_run(env, capsys):
    assert _run(env, "unknown_option") == 0
    _assert_did_not_run(env, capsys, "unknown option '--v3'", 2)


def test_nonzero_exit_with_empty_output_is_did_not_run(env, capsys):
    assert _run(env, "empty_fail") == 0
    _assert_did_not_run(env, capsys, "exit code 3, no model output", 3)
