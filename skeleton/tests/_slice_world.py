"""Shared fixture for the drill command tests: a real temp repo, a spec, rabbits and an agent."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from _gitutil import git, install_containment, make_repo, remove_tree
from _standins import VERDICT_STANDIN

NAME = "my-reviewer"
AGENT_REL = f".kiro/agents/{NAME}.json"
AGENT_CONFIG = {
    "name": NAME,
    "tools": ["read"],
    "permissions": {
        "rules": [
            {"capability": "fs_write", "match": ["**"], "effect": "deny"},
            {"capability": "shell", "match": ["*"], "effect": "deny"},
        ]
    },
}
AGENT_BYTES = (json.dumps(AGENT_CONFIG, indent=2) + "\n").encode("utf-8")

REQUIREMENTS = (
    "# Requirements\n\n## Acceptance Criteria\n\n"
    "1. WHEN the value is read THEN the system SHALL give 1\n"
    "2. WHEN the other value is read THEN the system SHALL give 1\n"
)
FILES = {
    "mod.py": "VALUE = 1\n",
    "other.py": "OTHER = 1\n",
    "test_mod.py": "import mod, other\n\n\ndef test_value():\n    assert mod.VALUE == 1\n    assert other.OTHER == 1\n",
    "specs/s/requirements.md": REQUIREMENTS,
    AGENT_REL: AGENT_BYTES.decode("utf-8"),
}


class World:
    def __init__(self, install: bool = True, scratch_name: str = "rr-test-drill-") -> None:
        self.scratch = Path(tempfile.mkdtemp(prefix=scratch_name))
        self.repo, self.sha = make_repo(FILES)
        # Build two real diffs with git itself.
        self.rabbits = self.scratch / "rabbits"
        self.rabbits.mkdir()
        self._diff("rabbit-1", "mod.py", "VALUE = 2\n")
        self._diff("rabbit-2", "other.py", "OTHER = 2\n")
        manifest = {
            "rabbits": [
                {"diff": "rabbit-1.diff", "criterion": "1", "description": "value becomes 2"},
                {"diff": "rabbit-2.diff", "criterion": "2", "description": "other becomes 2"},
            ]
        }
        (self.rabbits / "rabbits.json").write_text(json.dumps(manifest), encoding="utf-8")
        if install:
            install_containment(self.repo)
        self.standin_dir = self.scratch / "stand in"  # a path with a space
        self.standin_dir.mkdir()
        self.standin = self.standin_dir / "verdict_standin.py"
        self.standin.write_text(VERDICT_STANDIN, encoding="utf-8")
        self.log = self.scratch / "standin.jsonl"
        self.out = self.scratch / "out"

    def _diff(self, name: str, rel: str, content: str) -> None:
        target = self.repo / rel
        original = target.read_bytes()
        target.write_bytes(content.encode("utf-8"))
        diff = git(self.repo, "diff", "--", rel).stdout
        target.write_bytes(original)
        git(self.repo, "checkout", "--", rel)
        with open(self.rabbits / f"{name}.diff", "w", encoding="utf-8", newline="") as fh:
            fh.write(diff)

    def argv(self, *extra: str, agent: bool = True, confirm: bool = True) -> list[str]:
        """The drill command line. ``confirm`` adds ``--confirm-credits``: the Stand_In plays
        ``kiro-cli`` but does not stand for the flag (slice Requirement 17)."""
        base = [
            "drill", "--repo", str(self.repo), "--spec", "specs/s",
            "--rabbits", str(self.rabbits), "--out", str(self.out),
        ]
        if agent:
            base += ["--reviewer-agent", AGENT_REL]
        if confirm:
            base.append("--confirm-credits")
        base += ["--kiro-cli", sys.executable, str(self.standin)]
        return base + list(extra)

    def env(self, monkeypatch, mode: str = "block") -> None:
        monkeypatch.setenv("RR_STANDIN_MODE", mode)
        monkeypatch.setenv("RR_STANDIN_OUT", str(self.log))

    def launches(self) -> list[dict]:
        if not self.log.exists():
            return []
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def worktrees(self) -> int:
        return git(self.repo, "worktree", "list", "--porcelain").stdout.count("worktree ")

    def close(self) -> None:
        remove_tree(self.repo)
        remove_tree(self.scratch)