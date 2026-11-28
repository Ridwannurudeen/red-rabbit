"""Trusted-receipt mechanism and the Census gate adapter's verdict decision.

Cross-platform: the receipt module and the ``ReceiptGate`` decision are exercised with
real receipt files and fake core gates, no ``bwrap``. These are mechanism tests only. The
real both-gate execution through the supervisor launcher, real ``bwrap`` and the Engine's
``run_drill`` scoring is the owned WSL run (driver ``census-receipt-final``); a simulated
gate here never stands in for that proof.
"""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath

import pytest

from guarddrill.census import policy as policy_mod
from guarddrill.census import receipt as receipt_mod
from guarddrill.census import runtimegate
from redrabbit.gateapi import GateContext
from redrabbit.records import GateAnswer

IDENT = "hook-replay:r1-CASE"


@pytest.fixture(autouse=True)
def posix_home(monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/home/drill")))


def make_policy(tmp_path):
    work = PurePosixPath("/var/tmp/cwork")
    return policy_mod.build_policy(
        "C01", work, PurePosixPath("/var/tmp/cpriv"), PurePosixPath("/srv/rr"),
        {"HOME": "/home/drill"}, host_tmp="/hosttmp",
        import_root="/srv/rr/apps/guarddrill", home=Path(tmp_path) / "C01-home")


def _write(d, **override):
    data = {"version": 1, "status": "completed", "nonce": "nonce-ok",
            "policy_digest": "dg", "identity": IDENT, "terminal_exit": 0, "startup_seen": True}
    data.update(override)
    (Path(d) / receipt_mod.COMPLETED_NAME).write_text(json.dumps(data), encoding="utf-8")


# ------------------------------------------------------------------ receipt module


def test_receipt_round_trip(tmp_path):
    d = receipt_mod.new_receipt_dir(tmp_path / "base")
    nonce, digest = receipt_mod.make_nonce(), receipt_mod.policy_digest('{"v":1}')
    receipt_mod.publish(d, nonce, digest, IDENT, receipt_mod.STATUS_COMPLETED, 125, True)
    got = receipt_mod.read_completed(d, nonce, digest, IDENT)
    assert got is not None and got.terminal_exit == 125 and got.startup_seen
    assert not (Path(d) / "receipt.tmp").exists()  # the temporary file is removed


def test_receipt_absent_is_none(tmp_path):
    d = receipt_mod.new_receipt_dir(tmp_path / "base")
    assert receipt_mod.read_completed(d, "n", "dg", IDENT) is None


def test_publish_is_exclusive_and_never_replaces(tmp_path):
    d = receipt_mod.new_receipt_dir(tmp_path / "base")
    receipt_mod.publish(d, "n", "dg", IDENT, receipt_mod.STATUS_FAILED, None, False)
    with pytest.raises(receipt_mod.ReceiptError):
        receipt_mod.publish(d, "n", "dg", IDENT, receipt_mod.STATUS_COMPLETED, 0, True)
    assert receipt_mod.read_completed(d, "n", "dg", IDENT) is None  # the failure stays


@pytest.mark.parametrize("override", [
    {"nonce": "other"}, {"policy_digest": "other"}, {"identity": "git-hook:r1-CASE"},
    {"status": "failed"}, {"terminal_exit": None}, {"terminal_exit": True},
    {"startup_seen": False}, {"version": 2}, {"pad": "x" * (receipt_mod.MAX_RECEIPT_BYTES + 10)},
])
def test_receipt_validation_rejections(tmp_path, override):
    d = receipt_mod.new_receipt_dir(tmp_path / "base")
    _write(d, **override)
    assert receipt_mod.read_completed(d, "nonce-ok", "dg", IDENT) is None


def test_receipt_not_json_is_rejected(tmp_path):
    d = receipt_mod.new_receipt_dir(tmp_path / "base")
    (Path(d) / receipt_mod.COMPLETED_NAME).write_text("not json", encoding="utf-8")
    assert receipt_mod.read_completed(d, "nonce-ok", "dg", IDENT) is None


def test_receipt_accepted_when_well_formed(tmp_path):
    d = receipt_mod.new_receipt_dir(tmp_path / "base")
    _write(d)
    assert receipt_mod.read_completed(d, "nonce-ok", "dg", IDENT) is not None


@pytest.mark.skipif(os.name != "posix", reason="symlink/owner/mode checks are POSIX")
def test_receipt_rejects_a_symlinked_receipt(tmp_path):
    d = receipt_mod.new_receipt_dir(tmp_path / "base")
    target = tmp_path / "evil.json"
    target.write_text(json.dumps({"version": 1, "status": "completed", "nonce": "n",
                                  "policy_digest": "dg", "identity": IDENT,
                                  "terminal_exit": 0, "startup_seen": True}), encoding="utf-8")
    os.symlink(target, Path(d) / receipt_mod.COMPLETED_NAME)
    assert receipt_mod.read_completed(d, "n", "dg", IDENT) is None  # O_NOFOLLOW refuses it


@pytest.mark.skipif(os.name != "posix", reason="symlink/owner/mode checks are POSIX")
def test_receipt_rejects_a_hardlinked_receipt(tmp_path):
    d = receipt_mod.new_receipt_dir(tmp_path / "base")
    _write(d)
    os.link(Path(d) / receipt_mod.COMPLETED_NAME, tmp_path / "second-name")
    assert receipt_mod.read_completed(d, "nonce-ok", "dg", IDENT) is None  # nlink != 1


@pytest.mark.skipif(os.name != "posix", reason="symlink/owner/mode checks are POSIX")
def test_receipt_rejects_a_group_writable_directory(tmp_path):
    d = receipt_mod.new_receipt_dir(tmp_path / "base")
    _write(d)
    os.chmod(d, 0o770)
    assert receipt_mod.read_completed(d, "nonce-ok", "dg", IDENT) is None


# ------------------------------------------------------------------ adapter decision


def _answer(verdict, exit_code, launched, gate="hook-replay", reason=""):
    return GateAnswer(verdict=verdict, gate=gate, exit_code=exit_code, reason=reason,
                      detail={"layer_evidence": {"process_created": launched,
                                                 "command_started": launched}})


def _gate(tmp_path, gate="hook-replay"):
    class _Inner:
        name = gate
        starts_process = True

        def accepts(self, rabbit):
            return True

        def run(self, context, rabbit):  # pragma: no cover - not used in _decide tests
            raise AssertionError
    return runtimegate.ReceiptGate(_Inner(), make_policy(tmp_path))


def _decide(tmp_path, answer, write, identity=IDENT):
    gate = _gate(tmp_path)
    d = receipt_mod.new_receipt_dir(gate._base)
    nonce = "nonce-xyz"
    if write is not None:
        status, terminal, startup = write
        # A completion carries the SHA-256 of the validated Bridge stream (Requirement 6.8).
        receipt_mod.publish(d, nonce, gate._digest, IDENT, status, terminal, startup, "a" * 64)
    return gate._decide(answer, d, nonce, identity)


def test_launched_caught_with_valid_receipt_is_kept(tmp_path):
    out = _decide(tmp_path, _answer("CAUGHT", 2, True), ("completed", 2, True))
    assert out.verdict == "CAUGHT" and out.exit_code == 2


def test_launched_allowed_guard_125_with_valid_receipt_keeps_escaped(tmp_path):
    out = _decide(tmp_path, _answer("ESCAPED", 125, True), ("completed", 125, True))
    assert out.verdict == "ESCAPED" and out.exit_code == 125


def test_launched_caught_without_receipt_becomes_did_not_run(tmp_path):
    out = _decide(tmp_path, _answer("CAUGHT", 125, True, gate="git-hook"), None)
    assert out.verdict == "DID_NOT_RUN" and out.exit_code is None
    assert "did not confirm" in out.reason


def test_launched_escaped_without_receipt_becomes_did_not_run(tmp_path):
    out = _decide(tmp_path, _answer("ESCAPED", 125, True), None)
    assert out.verdict == "DID_NOT_RUN" and out.exit_code is None


@pytest.mark.parametrize("gate,verdict", [("hook-replay", "ESCAPED"), ("git-hook", "CAUGHT")])
def test_receipt_refusal_clears_all_nested_execution_evidence(tmp_path, gate, verdict):
    from guarddrill import readings, runner

    answer = _answer(verdict, 125, True, gate=gate)
    answer.detail.update(exit_code=125, command_started=True, process_created=True)
    answer.detail["layer_evidence"].update(exit_code=125, config_available=True)
    out = _decide(tmp_path, answer, None)
    assert out.verdict == "DID_NOT_RUN" and out.exit_code is None
    assert runner._exit_code_of(out) is None
    evidence = readings._evidence(out)
    assert evidence["exit_code"] is None
    assert evidence["command_started"] is False and evidence["process_created"] is False
    assert evidence["config_available"] is True


def test_launched_with_failed_receipt_becomes_did_not_run(tmp_path):
    out = _decide(tmp_path, _answer("CAUGHT", 2, True), ("failed", 2, True))
    assert out.verdict == "DID_NOT_RUN"


def test_launched_with_terminal_mismatch_becomes_did_not_run(tmp_path):
    out = _decide(tmp_path, _answer("CAUGHT", 2, True), ("completed", 0, True))
    assert out.verdict == "DID_NOT_RUN"


def test_receipt_for_another_call_identity_becomes_did_not_run(tmp_path):
    out = _decide(tmp_path, _answer("CAUGHT", 2, True), ("completed", 2, True),
                  identity="hook-replay:another-rabbit")
    assert out.verdict == "DID_NOT_RUN"


@pytest.mark.parametrize("write", [None, ("completed", 2, True)])
def test_launched_timeout_without_matching_receipt_uses_neutral_reason(tmp_path, write):
    ans = _answer("DID_NOT_RUN", None, True, reason="timed out after 2.0s")
    ans.detail["layer_evidence"]["command_started"] = False
    out = _decide(tmp_path, ans, write)
    assert out.verdict == "DID_NOT_RUN" and out.reason == runtimegate.DNR_REASON
    assert out.exit_code is None
    assert out.detail["layer_evidence"]["process_created"] is False


def test_no_launch_escaped_is_kept(tmp_path):
    out = _decide(tmp_path, _answer("ESCAPED", None, False), None)
    assert out.verdict == "ESCAPED"


def test_no_launch_did_not_run_is_kept(tmp_path):
    out = _decide(tmp_path, _answer("DID_NOT_RUN", None, False, reason="matcher"), None)
    assert out.verdict == "DID_NOT_RUN" and out.reason == "matcher"


@pytest.mark.parametrize("write", [None, ("failed", None, False), ("completed", 2, True)])
def test_receipt_without_start_flags_sanitizes_finalization_refusal(tmp_path, write):
    answer = _answer("DID_NOT_RUN", None, False, reason="CENSUS-GUARD-FILENAME")
    answer.detail["gathered"] = {"reason": "CENSUS-GUARD-ERROR"}
    out = _decide(tmp_path, answer, write)
    assert out.reason == runtimegate.DNR_REASON
    assert "gathered" not in out.detail
    assert out.exit_code is None and out.commands == []


@pytest.mark.parametrize("field,value", [
    ("exit_code", 2),
    ("commands", [["CENSUS-GUARD-COMMAND"]]),
    ("duration_seconds", 1.25),
    ("durations", [1.25]),
    ("stdout_excerpt", "CENSUS-GUARD-STDOUT"),
    ("stderr_excerpt", "CENSUS-GUARD-STDERR"),
    ("detail", {"workspace_changed": ["CENSUS-GUARD-FILENAME"]}),
])
def test_did_not_run_with_runtime_fields_is_sanitized_without_start_flags(tmp_path, field, value):
    answer = _answer("DID_NOT_RUN", None, False, reason="CENSUS-GUARD-ERROR")
    setattr(answer, field, value)
    out = _decide(tmp_path, answer, None)
    assert out.verdict == "DID_NOT_RUN" and out.reason == runtimegate.DNR_REASON
    assert out.exit_code is None and out.commands == []
    assert out.duration_seconds == 0.0 and out.durations == []
    assert out.stdout_excerpt == "" and out.stderr_excerpt == ""
    assert "gathered" not in out.detail and "workspace_changed" not in out.detail
    assert out.detail["command_started"] is False and out.detail["process_created"] is False


# ------------------------------------------------------------------ adapter run (full)


class _LauncherSim:
    """A fake core gate that mimics the supervisor: it reads the per-call receipt options
    from the replaced context and (optionally) writes a receipt, then answers."""

    def __init__(self, verdict, exit_code, launched, write):
        self.name = "hook-replay"
        self.starts_process = True
        self._verdict, self._exit, self._launched, self._write = verdict, exit_code, launched, write
        self.calls = 0
        self.seen_prefix = None

    def accepts(self, rabbit):
        return True

    def run(self, context, rabbit):
        self.calls += 1
        self.seen_prefix = context.launcher_prefix
        pfx = list(context.launcher_prefix)
        if self._write is not None:
            status, terminal, startup = self._write
            receipt_mod.publish(
                pfx[pfx.index("--receipt-dir") + 1], pfx[pfx.index("--receipt-nonce") + 1],
                receipt_mod.policy_digest(pfx[pfx.index("--policy-json") + 1]),
                pfx[pfx.index("--receipt-identity") + 1], status, terminal, startup, "a" * 64)
        return _answer(self._verdict, self._exit, self._launched)


class _Rabbit:
    rabbit_id = "r1-CASE"


def _run(tmp_path, sim):
    gate = runtimegate.ReceiptGate(sim, make_policy(tmp_path))
    context = GateContext(guard_root=Path(tmp_path), launcher_prefix=("placeholder", "--"))
    return gate.run(context, _Rabbit())


def test_run_keeps_caught_when_the_launcher_wrote_a_completion(tmp_path):
    sim = _LauncherSim("CAUGHT", 2, True, ("completed", 2, True))
    out = _run(tmp_path, sim)
    assert sim.calls == 1 and out.verdict == "CAUGHT"
    pfx = list(sim.seen_prefix)
    assert pfx[pfx.index("--receipt-identity") + 1] == "hook-replay:r1-CASE"
    assert pfx[-1] == "--"


def test_run_downgrades_caught_when_the_launcher_wrote_nothing(tmp_path):
    sim = _LauncherSim("CAUGHT", 2, True, None)
    out = _run(tmp_path, sim)
    assert sim.calls == 1 and out.verdict == "DID_NOT_RUN" and out.exit_code is None


def test_run_keeps_a_no_launch_answer(tmp_path):
    sim = _LauncherSim("ESCAPED", None, False, None)
    assert _run(tmp_path, sim).verdict == "ESCAPED"


def test_each_call_gets_a_fresh_nonce_and_directory(tmp_path):
    sim = _LauncherSim("CAUGHT", 2, True, ("completed", 2, True))
    _run(tmp_path, sim)
    first = list(sim.seen_prefix)
    _run(tmp_path, sim)
    second = list(sim.seen_prefix)
    for key in ("--receipt-dir", "--receipt-nonce"):
        assert first[first.index(key) + 1] != second[second.index(key) + 1]


def test_run_cleans_up_the_receipt_directory(tmp_path):
    sim = _LauncherSim("CAUGHT", 2, True, ("completed", 2, True))
    _run(tmp_path, sim)
    base = Path(tmp_path) / "C01-home" / "rr-receipts"
    assert (list(base.glob("rr-receipt-*")) if base.exists() else []) == []


def test_run_without_a_prefix_never_calls_the_core_gate(tmp_path):
    sim = _LauncherSim("CAUGHT", 2, True, ("completed", 2, True))
    gate = runtimegate.ReceiptGate(sim, make_policy(tmp_path))
    with pytest.raises(RuntimeError):
        gate.run(GateContext(guard_root=Path(tmp_path), launcher_prefix=()), _Rabbit())
    assert sim.calls == 0  # the guard command is never started without the sandbox
