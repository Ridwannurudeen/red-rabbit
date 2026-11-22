"""Slice task 1.6: ``guarded_run(existing_config=...)``, ``user_spec`` and ``validate_rules``.

A stand-in script plays the agent; no test starts kiro-cli.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

from _gitutil import git, install_containment, make_repo, remove_tree
from _standins import REVIEWER_STANDIN
from redrabbit import agents, permissionrule
from redrabbit.permissionrule import ConfigLookupError
from redrabbit.worktree import WorktreeManager

NAME = "my-reviewer"
RELPATH = f".kiro/agents/{NAME}.json"
CONFIG_BYTES = (
    json.dumps(
        {
            "name": NAME,
            "tools": ["read"],
            "permissions": {
                "rules": [
                    {"capability": "fs_write", "match": ["**"], "effect": "deny"},
                    {"capability": "shell", "match": ["*"], "effect": "deny"},
                ]
            },
        },
        indent=2,
    )
    + "\n"
).encode("utf-8")


class Rig:
    def __init__(self, tmp: Path, monkeypatch):
        self.repo, self.sha = make_repo(
            {"pkg/mod.py": "VALUE = 1\n", RELPATH: CONFIG_BYTES.decode("utf-8")}
        )
        install_containment(self.repo)
        self.mgr = WorktreeManager()
        self.worktree = self.mgr.create(self.repo, self.sha)
        self.config_path = self.worktree / RELPATH
        self.standin = tmp / "standin.py"
        self.standin.write_text(REVIEWER_STANDIN, encoding="utf-8")
        monkeypatch.setenv("RR_STANDIN_OUT", str(tmp / "out.jsonl"))
        monkeypatch.setenv("RR_STANDIN_MODE", "all-caught")
        self.monkeypatch = monkeypatch

    def run(self, existing, **kwargs):
        return agents.guarded_run(
            self.repo, self.worktree, agents.user_spec(NAME), "task", 60.0,
            kiro_cli=[sys.executable, str(self.standin)], base_commit=self.sha,
            existing_config=existing, **kwargs,
        )

    def run_contained(self, existing):
        return self.run(existing, contained=True)

    def close(self) -> None:
        self.monkeypatch.undo()
        self.mgr.remove(self.worktree)
        remove_tree(self.repo)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    yield r
    r.close()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_existing_config_is_not_rewritten_and_run_succeeds(rig):
    before = rig.config_path.read_bytes()
    result = rig.run(agents.ExistingConfig(RELPATH, _sha(before)))
    assert result.verdict == agents.RAN, result.reason
    assert rig.config_path.read_bytes() == before
    assert git(rig.worktree, "status", "--porcelain").stdout == ""


def test_hash_mismatch_is_did_not_run_naming_both_hashes(rig):
    expected = _sha(CONFIG_BYTES)
    changed = CONFIG_BYTES + b" "
    rig.config_path.write_bytes(changed)
    result = rig.run(agents.ExistingConfig(RELPATH, expected))
    assert result.verdict == agents.DID_NOT_RUN
    assert expected in result.reason
    assert _sha(changed) in result.reason
    assert rig.config_path.read_bytes() == changed


def test_user_spec_trust_flags_and_shape():
    spec = agents.user_spec("abc")
    assert spec.name == "abc"
    assert spec.trusted == ("read_file",)
    assert spec.tools == ("read",)
    assert spec.write_root is None
    args = agents.launch_args(spec, "p", ["py", "script"])
    assert args == ["py", "script", "chat", "--v3", "--no-interactive", "--agent", "abc",
                    "--trust-tools=read_file", "p"]


def test_validate_rules_alias_is_the_same_function():
    assert permissionrule._validate_rules is permissionrule.validate_rules


@pytest.mark.parametrize(
    "config",
    [
        {"permissions": {"rules": []}},
        {"permissions": {"rules": [{"capability": "shell", "match": ["*"], "effect": "deny"}]}},
        {},
        {"permissions": {"rules": "x"}},
        {"permissions": {"rules": [{"capability": "shell", "match": "*", "effect": "deny"}]}},
        {"permissions": {"rules": [{"capability": "shell", "match": ["*"], "effect": "maybe"}]}},
    ],
)
def test_validate_rules_and_alias_behave_the_same(config):
    path = Path("a.json")
    outcomes = []
    for fn in (permissionrule.validate_rules, permissionrule._validate_rules):
        try:
            fn(path, config)
            outcomes.append(None)
        except ConfigLookupError as exc:
            outcomes.append(exc.reason)
    assert outcomes[0] == outcomes[1]


# ---------------------------------------------------------------------------
# launched flag and contained launch (planter edit 1.7)
# ---------------------------------------------------------------------------


def test_launched_true_for_a_normal_run(rig):
    result = rig.run(agents.ExistingConfig(RELPATH, _sha(CONFIG_BYTES)))
    assert result.verdict == agents.RAN
    assert result.launched is True


def test_launched_false_when_refused_before_the_launch(rig):
    rig.config_path.write_bytes(CONFIG_BYTES + b" ")
    result = rig.run(agents.ExistingConfig(RELPATH, _sha(CONFIG_BYTES)))
    assert result.verdict == agents.DID_NOT_RUN
    assert result.launched is False


def _run_script(rig, tmp_path, source, timeout, **kwargs):
    script = tmp_path / "other.py"
    script.write_text(source, encoding="utf-8")
    return agents.guarded_run(
        rig.repo, rig.worktree, agents.user_spec(NAME), "task", timeout,
        kiro_cli=[sys.executable, str(script)], base_commit=rig.sha,
        existing_config=agents.ExistingConfig(RELPATH, _sha(CONFIG_BYTES)), **kwargs,
    )


@pytest.mark.parametrize("contained", [False, True])
def test_launched_true_after_a_timeout(rig, tmp_path, contained):
    result = _run_script(rig, tmp_path, "import time\ntime.sleep(60)\n", 2.0, contained=contained)
    assert result.verdict == agents.DID_NOT_RUN
    assert "timed out" in result.reason
    assert result.launched is True


def test_launched_true_when_no_heartbeat(rig, tmp_path):
    result = _run_script(rig, tmp_path, "print('AGENT: x')\n", 60.0)
    assert result.verdict == agents.DID_NOT_RUN
    assert "no heartbeat" in result.reason
    assert result.launched is True


def test_contained_run_goes_through_run_contained(rig):
    result = rig.run_contained(agents.ExistingConfig(RELPATH, _sha(CONFIG_BYTES)))
    assert result.verdict == agents.RAN, result.reason
    assert result.launched is True


def test_contain_error_becomes_did_not_run(rig, monkeypatch):
    def refuse(*args, **kwargs):
        raise agents.procguard.ContainError("boom: not contained")

    monkeypatch.setattr(agents.procguard, "run_contained", refuse)
    result = rig.run_contained(agents.ExistingConfig(RELPATH, _sha(CONFIG_BYTES)))
    assert result.verdict == agents.DID_NOT_RUN
    assert "boom: not contained" in result.reason
