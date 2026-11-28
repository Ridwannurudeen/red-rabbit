"""The receipt gate with the Bridge digest and the supervisor's refusal reasons (pure; any host).

The receipt module and the ``ReceiptGate`` decision run on real receipt files and a fake core
gate (no process is started), as in ``test_census_receipt.py``.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import pytest

from guarddrill.census import policy as policy_mod
from guarddrill.census import receipt as receipt_mod
from guarddrill.census import runtimegate
from redrabbit.records import GateAnswer

IDENT = "hook-replay:r1-CASE"
DIGEST = "ab" * 32


@pytest.fixture(autouse=True)
def posix_home(monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/home/drill")))


def make_gate(tmp_path):
    pol = policy_mod.build_policy(
        "C01", PurePosixPath("/var/tmp/cwork"), PurePosixPath("/var/tmp/cpriv"),
        PurePosixPath("/srv/rr"), {"HOME": "/home/drill"}, host_tmp="/hosttmp",
        import_root="/srv/rr/apps/guarddrill", home=Path(tmp_path) / "C01-home")

    class Inner:
        name = "hook-replay"
        starts_process = True

        def accepts(self, rabbit):
            return True

    return runtimegate.ReceiptGate(Inner(), pol)


def answer(verdict, exit_code, reason=""):
    return GateAnswer(verdict=verdict, gate="hook-replay", exit_code=exit_code, reason=reason,
                      detail={"layer_evidence": {"process_created": True, "command_started": True}})


def decide(tmp_path, ans, publish_args=None, **publish_kw):
    gate = make_gate(tmp_path)
    folder = receipt_mod.new_receipt_dir(gate._base)
    if publish_args is not None:
        receipt_mod.publish(folder, "nonce-1", gate._digest, IDENT, *publish_args, **publish_kw)
    return gate._decide(ans, folder, "nonce-1", IDENT)


def test_receipt_carries_the_bridge_digest(tmp_path) -> None:
    folder = receipt_mod.new_receipt_dir(tmp_path / "base")
    receipt_mod.publish(folder, "n", "dg", IDENT, receipt_mod.STATUS_COMPLETED, 2, True, DIGEST)
    got = receipt_mod.read_completed(folder, "n", "dg", IDENT, require_bridge=True)
    assert got is not None and got.bridge_sha256 == DIGEST and got.terminal_exit == 2


@pytest.mark.parametrize("digest", ["short", "G" * 64, "A" * 64, 5])
def test_a_malformed_bridge_digest_is_rejected(tmp_path, digest) -> None:
    folder = receipt_mod.new_receipt_dir(tmp_path / "base")
    import json

    (Path(folder) / receipt_mod.COMPLETED_NAME).write_text(json.dumps({
        "version": 1, "status": "completed", "nonce": "n", "policy_digest": "dg",
        "identity": IDENT, "terminal_exit": 0, "startup_seen": True, "bridge_sha256": digest}),
        encoding="utf-8")
    assert receipt_mod.read_completed(folder, "n", "dg", IDENT) is None


def test_receipt_without_bridge_digest_is_did_not_run(tmp_path) -> None:
    out = decide(tmp_path, answer("CAUGHT", 2), (receipt_mod.STATUS_COMPLETED, 2, True))
    assert out.verdict == "DID_NOT_RUN" and out.exit_code is None
    assert out.reason == runtimegate.DNR_REASON


def test_receipt_with_bridge_digest_keeps_the_verdict(tmp_path) -> None:
    out = decide(tmp_path, answer("CAUGHT", 2), (receipt_mod.STATUS_COMPLETED, 2, True), bridge_sha256=DIGEST)
    assert out.verdict == "CAUGHT" and out.exit_code == 2


def test_guard_exit_125_after_started_keeps_its_verdict(tmp_path) -> None:
    out = decide(tmp_path, answer("ESCAPED", 125), (receipt_mod.STATUS_COMPLETED, 125, True),
                 bridge_sha256=DIGEST)
    assert out.verdict == "ESCAPED" and out.exit_code == 125


@pytest.mark.parametrize("reason", [
    "bridge refused: order", "bridge refused: run id", "bridge over the size cap", "bridge incomplete",
    "isolation step refused: seccomp", "payload over the size cap", "payload unreadable",
    "isolation supervisor deadline exceeded",
    "exit record differs from the status exit"])
def test_bridge_refusal_is_did_not_run(tmp_path, reason) -> None:
    out = decide(tmp_path, answer("CAUGHT", 125), (receipt_mod.STATUS_FAILED, None, True), reason=reason)
    assert out.verdict == "DID_NOT_RUN" and out.exit_code is None and out.reason == reason
    assert out.stdout_excerpt == "" and out.commands == []


def test_landlock_refusal_is_did_not_run(tmp_path) -> None:
    out = decide(tmp_path, answer("ESCAPED", 125), (receipt_mod.STATUS_FAILED, 125, True),
                 reason="landlock required but unavailable")
    assert out.verdict == "DID_NOT_RUN" and out.reason == "landlock required but unavailable"
    assert out.detail["layer_evidence"]["process_created"] is False


def test_an_unknown_refusal_reason_is_replaced_by_the_neutral_one(tmp_path) -> None:
    out = decide(tmp_path, answer("CAUGHT", 125), (receipt_mod.STATUS_FAILED, None, False),
                 reason="forged text from somewhere else")
    assert out.verdict == "DID_NOT_RUN" and out.reason == runtimegate.DNR_REASON


def test_failed_reason_needs_the_right_nonce_and_identity(tmp_path) -> None:
    folder = receipt_mod.new_receipt_dir(tmp_path / "base")
    receipt_mod.publish(folder, "n", "dg", IDENT, receipt_mod.STATUS_FAILED, None, True, None,
                        "bridge incomplete")
    assert receipt_mod.read_failed_reason(folder, "n", "dg", IDENT) == "bridge incomplete"
    assert receipt_mod.read_failed_reason(folder, "other", "dg", IDENT) is None
    assert receipt_mod.read_failed_reason(folder, "n", "dg", "git-hook:x") is None
    assert receipt_mod.read_failed_reason(folder, "n", "other", IDENT) is None
    assert receipt_mod.read_completed(folder, "n", "dg", IDENT) is None
