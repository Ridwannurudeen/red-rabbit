"""Hook gates behind an isolation launcher prefix need a completion receipt (Requirement 19.7).

With ``GateContext.launcher_prefix`` the exec status confirms only the launcher. Its own setup
refusal exits 125, which a hook may also do, so the gates classify an exit only when the launcher
left a receipt with the gate's nonce and that exit (``redrabbit.launchreceipt``). A stand-in
launcher (Python, never kiro-cli) plays each case. Runs on Windows and Linux.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from _gitutil import find_sh, install_containment, make_repo, remove_tree
from _standins import hook_files, standin_command, write_githook
from redrabbit import guardscratch as gs
from redrabbit.gateapi import GateContext
from redrabbit.githookgate import GitHookGate
from redrabbit.hookreplay import HookReplayGate
from redrabbit.launchreceipt import NONCE_ENV, RECEIPT_ENV, LaunchReceipt
from test_githookgate import build_repo, hooks_dir, rabbit as githook_rabbit
from test_hookreplay import _rabbit as hook_rabbit

# Usage: launcher.py MODE -- COMMAND ...  The receipt variables never reach COMMAND.
STAND_IN_LAUNCHER = r'''
import os, subprocess, sys
mode = sys.argv[1]
command = sys.argv[sys.argv.index("--") + 1:]
path = os.environ.pop("RR_LAUNCH_RECEIPT", None)
nonce = os.environ.pop("RR_LAUNCH_NONCE", None)

def receipt(nonce, code):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("rr-launch-receipt %s exit %d\n" % (nonce, code))

if mode == "refuse":
    sys.stderr.write("isolate: isolation step refused\n")
    sys.exit(125)
code = subprocess.run(command).returncode
if mode == "not-accepted":
    # The supervisor did not accept the finished run: it returns its own 125, writes no receipt.
    sys.exit(125)
if mode == "run":
    receipt(nonce, code)
elif mode == "wrong-exit":
    receipt(nonce, code + 1)
elif mode == "wrong-nonce":
    receipt("0" * 32, code)
sys.exit(code)
'''


@pytest.fixture
def prefix(tmp_path):
    script = tmp_path / "launcher.py"
    script.write_text(STAND_IN_LAUNCHER, encoding="utf-8", newline="\n")
    return lambda mode: (sys.executable, str(script), mode, "--")


def _replay(tmp_path, launcher, hook_exit):
    repo, _sha = make_repo(hook_files(standin_command("exit", tmp_path / "seen.json", str(hook_exit))))
    try:
        install_containment(repo)
        context = GateContext(guard_root=repo, timeout=60, launcher_prefix=launcher)
        return HookReplayGate().run(context, hook_rabbit())
    finally:
        remove_tree(repo)


def _githook(monkeypatch, launcher, hook_exit):
    sh = find_sh()
    if sh is None:
        pytest.skip("no POSIX shell to run the git hook")
    monkeypatch.setattr(gs.containment, "verify", lambda *a, **k: None)
    repo = build_repo()
    try:
        write_githook(hooks_dir(repo), "pre-commit", repo.parent / "out.txt", exit_code=hook_exit)
        context = GateContext(guard_root=repo, timeout=60.0, posix_shell=sh, launcher_prefix=launcher)
        return GitHookGate().run(context, githook_rabbit())
    finally:
        remove_tree(repo)


def _did_not_run(answer):
    assert answer.verdict == "DID_NOT_RUN", (answer.verdict, answer.exit_code, answer.reason)
    assert answer.verdict not in ("ESCAPED", "CAUGHT")
    assert "did not confirm" in answer.reason
    evidence = answer.detail["layer_evidence"]
    assert not evidence["command_started"] and not evidence["process_created"]


@pytest.mark.parametrize("mode", ["refuse", "not-accepted", "wrong-exit", "wrong-nonce", "none"])
def test_hook_replay_without_a_valid_receipt_is_did_not_run(tmp_path, prefix, mode):
    # Hook exit 0 would be ESCAPED and the refusal's 125 too; neither may stand.
    _did_not_run(_replay(tmp_path, prefix(mode), 0))


@pytest.mark.parametrize("mode", ["refuse", "not-accepted", "wrong-exit", "wrong-nonce", "none"])
def test_git_hook_without_a_valid_receipt_is_did_not_run(monkeypatch, prefix, mode):
    # Hook exit 1 would be CAUGHT and the refusal's 125 too; neither may stand.
    _did_not_run(_githook(monkeypatch, prefix(mode), 1))


@pytest.mark.parametrize("hook_exit, verdict", [(2, "CAUGHT"), (0, "ESCAPED"), (125, "ESCAPED")])
def test_hook_replay_with_a_receipt_keeps_the_hook_verdict(tmp_path, prefix, hook_exit, verdict):
    answer = _replay(tmp_path, prefix("run"), hook_exit)
    assert (answer.verdict, answer.exit_code) == (verdict, hook_exit), answer.reason
    assert answer.detail["layer_evidence"]["command_started"] is True


@pytest.mark.parametrize("hook_exit, verdict", [(0, "ESCAPED"), (1, "CAUGHT"), (125, "CAUGHT")])
def test_git_hook_with_a_receipt_keeps_the_hook_verdict(monkeypatch, prefix, hook_exit, verdict):
    answer = _githook(monkeypatch, prefix("run"), hook_exit)
    assert (answer.verdict, answer.exit_code) == (verdict, hook_exit), answer.reason


def test_a_receipt_is_exactly_one_line_with_the_nonce_and_the_status(tmp_path):
    receipt = LaunchReceipt(tmp_path)
    assert set(receipt.env()) == {RECEIPT_ENV, NONCE_ENV}
    assert Path(receipt.env()[RECEIPT_ENV]).parent == tmp_path
    assert len(receipt.nonce) == 32 and receipt.nonce != LaunchReceipt(tmp_path).nonce
    assert not receipt.confirms(0)  # no file
    good = "rr-launch-receipt %s exit 7\n" % receipt.nonce
    for text, code, ok in [
        (good, 7, True), (good, 0, False), (good.rstrip("\n"), 7, False), (good + good, 7, False),
        (good.replace("exit", "status"), 7, False), ("rr-launch-receipt %s exit 07\n" % receipt.nonce, 7, False),
        ("rr-launch-receipt %s exit 7\n" % ("0" * 32), 7, False), (" " + good, 7, False),
        (good.replace("\n", "\r\n"), 7, False), ("rr-launch-receipt %s exit -1\n" % receipt.nonce, -1, False),
    ]:
        receipt.path.write_text(text, encoding="utf-8", newline="")
        assert receipt.confirms(code) is ok, (text, code)
