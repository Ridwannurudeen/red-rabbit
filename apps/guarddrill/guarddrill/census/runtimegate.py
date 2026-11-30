"""Census gate adapters: wrap the Engine's hook gates with a trusted-launcher check.

The core ``HookReplayGate`` and ``GitHookGate`` read a guard's verdict from the launcher's
exit code: ``GitHookGate`` reads any non-zero as CAUGHT, ``HookReplayGate`` reads anything
but 2 as ESCAPED. A Census launcher refusal or a ``bwrap`` setup/exec failure produces an
exit code too, so without a trusted signal the Engine would record a forbidden action as
CAUGHT or let one through as ESCAPED when in fact the guard command never ran.

An adapter wraps each hook gate (passed in, so this module imports no Engine gate). Per
accepted call it creates a fresh receipt directory outside every sandbox bind source,
replaces ``GateContext.launcher_prefix`` with a per-call prefix carrying that directory and
a nonce (``dataclasses.replace``), delegates to the core gate exactly once, then validates
the receipt the supervisor launcher published before returning the answer to the runner:

* a legitimate no-launch outcome (matcher excluded, deleted config, hook not found, a shell
  command, a refused rebase) keeps the core gate's answer, read from its own trusted
  ``command_started``/``process_created`` evidence, never from an absent receipt;
* an accepted launch that produced a valid completion receipt whose terminal exit equals
  the gate's exit code keeps the original outcome, including a legitimate guard exit 125;
* a refused launch or one with no trustworthy completion becomes DID_NOT_RUN, with guard
  output and execution evidence cleared, before the runner builds ratings or records.

The untrusted command cannot forge a receipt: the directory is never a sandbox bind and the
supervisor keeps every receipt, status and Bridge descriptor to itself. A completion receipt
must also carry the SHA-256 of the validated Bridge stream; a receipt without it is not
trusted. When the supervisor refused the launch it recorded a reason from a closed list
(a Bridge refusal, a refused isolation step, Landlock required but unavailable, ...); the
gate repeats that reason in its DID_NOT_RUN answer.
"""

from __future__ import annotations

import dataclasses
import shutil
import sys
from pathlib import Path

from guarddrill.census import policy as policy_mod
from guarddrill.census import receipt as receipt_mod
from guarddrill.census import sandbox
from guarddrill.census.policy import LaunchPolicy

DNR_REASON = "the trusted census boundary did not confirm an accepted guard run"
# Reasons the supervisor may record. Anything else is replaced by DNR_REASON.
SUPERVISOR_REASONS = (
    "bridge refused: ", "bridge over the size cap", "bridge incomplete",
    "isolation step refused", "landlock required but unavailable", "payload over the size cap",
    "payload unreadable", "isolation supervisor deadline exceeded",
    "exit record differs from the status exit", "module digest mismatch",
)
NO_SANDBOX_REASON = "no isolation launcher prefix was available, so the guard command was not run"


def _force_did_not_run(answer, reason: str):
    """Rewrite a verdict to DID_NOT_RUN and clear refused execution evidence."""
    answer.verdict = "DID_NOT_RUN"
    answer.reason = reason
    answer.exit_code = None
    answer.commands = []
    answer.duration_seconds = 0.0
    answer.durations = []
    answer.stdout_excerpt = ""
    answer.stderr_excerpt = ""
    detail = dict(answer.detail) if isinstance(answer.detail, dict) else {}
    detail.pop("gathered", None)
    detail.pop("workspace_changed", None)
    cleared = {"exit_code": None, "command_started": False, "process_created": False}
    detail.update(cleared)
    if isinstance(detail.get("layer_evidence"), dict):
        detail["layer_evidence"] = {**detail["layer_evidence"], **cleared}
    answer.detail = detail
    return answer


class ReceiptGate:
    """Wrap one core hook gate; delegate once per call and gate the verdict on the receipt."""

    def __init__(self, inner, policy: LaunchPolicy, python: str | None = None) -> None:
        self._inner = inner
        self._policy = policy
        self._python = python or sys.executable
        self._digest = receipt_mod.policy_digest(policy.to_json())
        self._base = Path(policy.home) / "rr-receipts"
        self.name = inner.name
        self.starts_process = getattr(inner, "starts_process", True)
        base_norm = sandbox._norm(self._base)
        for root in policy.scratch_roots:
            if sandbox._inside(base_norm, root) or sandbox._inside(root, base_norm):
                raise ValueError("the receipt base %s overlaps a scratch root" % base_norm)

    def accepts(self, rabbit) -> bool:
        return self._inner.accepts(rabbit)

    def run(self, context, rabbit):
        # A hook gate must never run a guard command without the sandbox launcher. If no
        # prefix is set (the self-test did not pass), fail closed WITHOUT delegating, so the
        # guard command is never started unsandboxed; safe_run turns this into DID_NOT_RUN.
        if not context.launcher_prefix:
            raise RuntimeError(NO_SANDBOX_REASON)
        receipt_dir = receipt_mod.new_receipt_dir(self._base)
        nonce = receipt_mod.make_nonce()
        identity = receipt_mod.make_identity(self.name, str(getattr(rabbit, "rabbit_id", "")))
        prefix = policy_mod.argv_prefix_with_receipt(
            self._policy, self._python, receipt_dir, nonce, identity)
        if context.timeout is not None:
            prefix = (*prefix[:-1], "--timeout", format(context.timeout, "g"), "--")
        inner_context = dataclasses.replace(context, launcher_prefix=prefix)
        try:
            answer = self._inner.run(inner_context, rabbit)
            return self._decide(answer, receipt_dir, nonce, identity)
        finally:
            shutil.rmtree(receipt_dir, ignore_errors=True)

    def _decide(self, answer, receipt_dir: Path, nonce: str, identity: str = ""):
        detail = answer.detail if isinstance(answer.detail, dict) else {}
        evidence = detail.get("layer_evidence", {}) if isinstance(detail.get("layer_evidence"), dict) else {}
        launched = bool(evidence.get("process_created") or evidence.get("command_started")
                        or answer.commands or (receipt_dir / receipt_mod.COMPLETED_NAME).exists())
        runtime_refusal = answer.verdict == "DID_NOT_RUN" and (
            answer.exit_code is not None or answer.duration_seconds or answer.durations
            or answer.stdout_excerpt or answer.stderr_excerpt
            or "gathered" in detail or "workspace_changed" in detail)
        if not launched and not runtime_refusal:
            # With no attempt marker, a deleted config or deliberate probe keeps its answer.
            return answer
        got = receipt_mod.read_completed(receipt_dir, nonce, self._digest, identity,
                                         require_bridge=True)
        if (answer.verdict != "DID_NOT_RUN" and got is not None
                and got.terminal_exit == answer.exit_code):
            # A completion receipt cannot override a refusal from scratch finalization.
            return answer
        why = receipt_mod.read_failed_reason(receipt_dir, nonce, self._digest, identity)
        if why is not None and not why.startswith(SUPERVISOR_REASONS):
            why = None
        return _force_did_not_run(answer, why or DNR_REASON)


def build_gates(policy: LaunchPolicy, hook_gate, permission_gate, git_hook_gate,
                python: str | None = None) -> list:
    """The gate list for ``runner.run_drill``: wrapped hook gates, untouched permission gate.

    ``hook_gate`` and ``git_hook_gate`` are the Engine's ``HookReplayGate`` and
    ``GitHookGate`` instances; ``permission_gate`` is passed through unchanged.
    """
    return [
        ReceiptGate(hook_gate, policy, python),
        permission_gate,
        ReceiptGate(git_hook_gate, policy, python),
    ]
