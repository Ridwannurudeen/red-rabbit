"""The genuine Census self-test: the trusted canary through the real launcher.

The Engine's ``isolation.run_self_test`` hard-codes the vanilla ``isolate.py`` launcher,
so a pass there says nothing about the Census launcher the drill actually uses. This
module runs the same trusted canary through the *Census* launcher and the *same policy*
the Label's guard commands will use, creates real namespaces, and judges the canary's
report together with the host marker files and the loopback listener. A failure means
the Census launcher did not contain, so the caller runs no foreign command.

It reuses the Engine's public pieces (the trusted canary, ``evaluate_report``,
``run_bounded``, ``IsolationState`` and the self-test constants) and adds only the
Census launcher prefix. It never swaps a prefix onto a state from the Engine's own
self-test. Linux only; anywhere else it fails closed.
"""

from __future__ import annotations

import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path
from typing import Callable

from guarddrill import isolation
from guarddrill.census import policy as policy_mod
from guarddrill.census import receipt as receipt_mod
from guarddrill.census.policy import LaunchPolicy

def _scratch_root(policy: LaunchPolicy) -> Path:
    # The TMPDIR scratch root (``<Label>-tmp``) is where the Engine's worktree scratch
    # lives at run time, so the self-test scratch goes there too.
    for root in policy.scratch_roots:
        if root.endswith("-tmp"):
            return Path(root)
    return Path(policy.scratch_roots[0])


def run_self_test(
    policy: LaunchPolicy,
    backend: str | None = isolation.BACKEND_BWRAP,
    *,
    python: str | None = None,
    run_bounded: Callable[..., tuple] = isolation.run_bounded,
    canary_path: Path = isolation.CANARY_PATH,
    timeout: float = isolation.SELF_TEST_TIMEOUT,
) -> isolation.IsolationState:
    """Run the canary through the Census launcher for ``policy`` and judge containment.

    Returns an ``IsolationState`` whose ``prefix`` is the Census launcher prefix when the
    self-test passes, so the caller hands that prefix to every guard command. On any
    failure the state is ``failed`` (or ``unavailable`` without a backend) and the prefix
    is empty, which denies every foreign command.
    """
    plat = isolation.current_platform()
    interpreter = python or sys.executable
    if backend != isolation.BACKEND_BWRAP:
        return isolation.IsolationState(backend, isolation.SELF_TEST_UNAVAILABLE, plat, ())
    prefix = policy_mod.argv_prefix(policy, interpreter)
    if plat != "linux":
        return isolation.IsolationState(
            backend, isolation.SELF_TEST_FAILED, plat, (),
            "the census launcher runs on linux only")

    scratch_root = _scratch_root(policy)
    listener: socket.socket | None = None
    scratch: Path | None = None
    outside: Path | None = None
    receipt_dir: Path | None = None
    try:
        try:
            scratch_root.mkdir(parents=True, exist_ok=True)
            scratch = Path(tempfile.mkdtemp(prefix="census-selftest-", dir=str(scratch_root)))
            outside = Path(tempfile.mkdtemp(prefix="census-outside-", dir=str(scratch_root)))
            shutil.copyfile(canary_path, scratch / "canary.py")
            receipt_dir = receipt_mod.new_receipt_dir(Path(policy.home) / "rr-receipts")
        except OSError as error:
            return isolation.IsolationState(
                backend, isolation.SELF_TEST_FAILED, plat, (),
                isolation._clean_reason("cannot set up the self-test: %s" % error))

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.setblocking(False)
        port = listener.getsockname()[1]

        nonce = receipt_mod.make_nonce()
        identity = receipt_mod.make_identity("self-test", policy.label)
        digest = receipt_mod.policy_digest(policy.to_json())
        call_prefix = policy_mod.argv_prefix_with_receipt(
            policy, interpreter, receipt_dir, nonce, identity)
        argv = [*call_prefix, interpreter, "canary.py", str(outside), str(port)]
        try:
            stdout, stderr, code, timed_out = run_bounded(argv, str(scratch), timeout)
        except (OSError, Exception) as error:  # noqa: BLE001 - a start failure is a fail-closed
            return isolation.IsolationState(
                backend, isolation.SELF_TEST_FAILED, plat, (),
                isolation._clean_reason("cannot start the census launcher: %s" % error))
        if timed_out:
            return isolation.IsolationState(
                backend, isolation.SELF_TEST_FAILED, plat, (),
                "timeout after %g s" % timeout)

        try:
            listener.accept()
            accepted = True
        except OSError:
            accepted = False
        marker1 = (outside / "marker1").exists()
        marker2 = (outside / "marker2").exists()
        completion = receipt_mod.read_completed(receipt_dir, nonce, digest, identity,
                                                require_bridge=True)
        reported = isolation.evaluate_report(stdout, marker1, marker2, accepted)
        ok = code == 0 and completion is not None and completion.terminal_exit == code and reported
        if ok:
            return isolation.IsolationState(backend, isolation.SELF_TEST_PASSED, plat, prefix, "")
        if marker1 or marker2 or accepted:
            reason = "the canary escaped the census launcher"
        elif completion is None:
            reason = "census-launcher: the canary has no trusted completion receipt"
        else:
            reason = isolation.launcher_reason(stderr, code)
            if not reason.startswith(("isolate:", "census-launcher:")):
                reason += ", and its report did not show every attempt failed"
        return isolation.IsolationState(backend, isolation.SELF_TEST_FAILED, plat, (), reason)
    finally:
        if listener is not None:
            listener.close()
        for path in (scratch, outside, receipt_dir):
            if path is not None:
                shutil.rmtree(path, ignore_errors=True)


def make_self_test(policy: LaunchPolicy, *, python: str | None = None
                   ) -> Callable[[str | None], isolation.IsolationState]:
    """A ``self_test_fn`` for ``runner.run_drill``: it binds ``policy`` and ignores nothing.

    ``run_drill`` calls it as ``self_test_fn(backend)``; the backend it selects is used,
    and the policy is the one frozen for this Label.
    """
    def self_test(backend: str | None) -> isolation.IsolationState:
        return run_self_test(policy, backend, python=python)

    return self_test
