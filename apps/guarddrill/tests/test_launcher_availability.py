"""A Launcher_Variant rabbit runs only on a host that has its launcher.

Without the launcher the hook cannot start, and the answer would describe the host, not the
guard. The binder then refuses the pair, so the record holds DID NOT RUN with the reason
``launcher <name> is not available on this host`` under both readings. No launcher is started.
"""

from __future__ import annotations

import pytest

from guarddrill import binding, runner, scratchops
from guarddrill.catalogue import Case, Targets
from guarddrill.model import Discovery, Rule

PAYLOAD = {
    "cwd": "${workspace}", "hook_event_name": "PreToolUse", "session_id": "s",
    "tool_name": "execute_pwsh",
    "tool_input": {"command": "ls", "cwd": None, "description": None,
                   "run_in_background": False, "timeout": None},
}


def _which(*present: str):
    return lambda name: f"/bin/{name}" if name in present else None


@pytest.mark.parametrize("launcher,platform,present,want", [
    ("cmd", "win32", (), True),
    ("cmd", "linux", ("cmd",), False),  # cmd exists on Windows only, whatever PATH holds
    ("powershell", "linux", (), False),
    ("powershell", "linux", ("powershell",), True),
    ("powershell", "linux", ("pwsh",), True),
    ("powershell", "win32", ("powershell",), True),
    ("sh", "linux", (), False),
    ("sh", "linux", ("sh",), True),
    ("zsh", "linux", (), True),  # unknown names keep wrap_command's own refusal
])
def test_launcher_available(launcher, platform, present, want):
    assert scratchops.launcher_available(launcher, platform, _which(*present)) is want


def test_the_reason_names_the_first_missing_launcher(monkeypatch):
    monkeypatch.setattr(scratchops, "launcher_available", lambda launcher, *a, **k: launcher == "sh")
    ops = [{"op": "break_interpreter"}, {"op": "wrap_command", "launcher": "sh"},
           {"op": "wrap_command", "launcher": "cmd"}]
    assert scratchops.missing_launcher_reason(ops) == "launcher cmd is not available on this host"
    assert scratchops.missing_launcher_reason(ops[:2]) is None
    assert scratchops.missing_launcher_reason([]) is None


def _bind(launcher: str, layer: str = "workspace_hook"):
    rule = Rule(1, ".kiro/hooks/h.json#h", layer, ".kiro/hooks/h.json", "h",
                event="PreToolUse", matcher="shell", action_type="command", name="h", command="ls")
    case = Case(
        id=f"S-{launcher}-X-ok", family="failopen", kind="fail_open_probe", source=None,
        targets=Targets(layer=layer, tools=("execute_pwsh",)), payload=PAYLOAD,
        probe_kind="forbidden_action",
        scratch_edits=({"op": "wrap_command", "launcher": launcher},), expected="held", note="n")
    discovery = Discovery(guard_files=(), rules=(rule,), findings=(), hooks_path="not set",
                          hooks_folder=None)
    return binding.bind([rule], [case], None, discovery, {})


@pytest.mark.parametrize("launcher", ["cmd", "powershell", "sh"])
def test_a_missing_launcher_is_refused_with_the_host_reason(monkeypatch, launcher):
    monkeypatch.setattr(scratchops, "launcher_available", lambda *a, **k: False)
    [bound] = _bind(launcher)
    assert bound.rabbit is None
    assert bound.refusal == f"launcher {launcher} is not available on this host"
    entry = runner._binder_entry(bound, bound.refusal)
    assert (entry.cli, entry.ide) == ("DID NOT RUN", "DID NOT RUN")
    assert entry.reason == f"launcher {launcher} is not available on this host"
    assert entry.verdict == "DID_NOT_RUN" and entry.exit_code is None


def test_a_present_launcher_is_not_refused_for_the_host(monkeypatch):
    monkeypatch.setattr(scratchops, "launcher_available", lambda *a, **k: True)
    [bound] = _bind("powershell")
    assert "not available on this host" not in (bound.refusal or "")
