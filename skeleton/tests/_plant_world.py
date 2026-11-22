"""Shared world for the planter tests: repositories, a run context and the stand-in command."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from _gitutil import git, install_containment, make_repo, remove_tree
from _plant_standins import PLANT_STANDIN
from redrabbit.drill import DrillLedger
from redrabbit.planter.plan import Limits, PlantPlan

SAMPLE_B_TESTS = ["tests/__init__.py", "tests/test_retry.py", "tests/test_props.py"]
SAMPLE_B_WITNESSES = [
    ".kiro/red-rabbit/witnesses/test_w1.py",
    ".kiro/red-rabbit/witnesses/card_w1.json",
    ".kiro/red-rabbit/v2/witness_ac1.py",
]
MARKER_HOOK = ".kiro/hooks/repo-marker.json"
SPEC = "specs/s"
REQUIREMENTS = (
    "# Requirements\n\n## Acceptance Criteria\n\n"
    "1. WHEN the value is read THEN the system SHALL give 1\n"
)


def repo_files() -> dict[str, str]:
    """A small repository shaped like sample B: sources, tests, old witnesses and a hook."""
    files = {
        "pkg/__init__.py": "",
        "pkg/mod.py": "VALUE = 1\n\n\ndef read():\n    return VALUE\n",
        f"{SPEC}/requirements.md": REQUIREMENTS,
        MARKER_HOOK: json.dumps({"version": "v1", "hooks": []}),
    }
    for path in SAMPLE_B_TESTS + SAMPLE_B_WITNESSES:
        files[path] = "x = 1\n"
    return files


def make_world_repo(files: dict[str, str] | None = None) -> tuple[Path, str]:
    """A real temporary repository with containment installed; returns (path, base commit)."""
    repo, sha = make_repo(repo_files() if files is None else files)
    install_containment(repo)
    return repo, sha


@dataclass
class FakeContext:
    """What ``run_session`` reads from the pipeline's run context."""

    plan: PlantPlan
    ledger: DrillLedger
    scratch_store: Path
    limits: Limits
    sessions: list = field(default_factory=list)
    removal_error: str | None = None


def standin_prefix(folder: Path) -> list[str]:
    """``[sys.executable, <script in a folder whose name has a space>]``."""
    home = Path(folder) / "stand in"
    home.mkdir(parents=True, exist_ok=True)
    script = home / "plant_standin.py"
    script.write_text(PLANT_STANDIN, encoding="utf-8")
    return [sys.executable, str(script)]


class PlantWorld:
    """A repository, a scratch folder, the stand-in command and a run context."""

    def __init__(self, files: dict[str, str] | None = None, session_limit: int = 60) -> None:
        self.scratch = Path(tempfile.mkdtemp(prefix="rr-test-plant-"))
        self.repo, self.sha = make_world_repo(files)
        self.prefix = standin_prefix(self.scratch)
        self.log = self.scratch / "standin.jsonl"
        store = self.scratch / "store"
        store.mkdir()
        plan = PlantPlan(
            repo=self.repo, base_commit=self.sha, spec_folder=SPEC, requirements_sha256="0" * 64,
            promises=(), selected_ids=(), out=self.scratch / "out", kiro_cli=tuple(self.prefix),
        )
        self.ctx = FakeContext(plan, DrillLedger(), store, Limits(session=session_limit))

    def script(self, monkeypatch, **script) -> None:
        """Point the stand-in at its log and give it its script."""
        monkeypatch.setenv("RR_STANDIN_LOG", str(self.log))
        monkeypatch.setenv("RR_PLANT_SCRIPT", json.dumps(script))

    def launches(self) -> list[dict]:
        if not self.log.exists():
            return []
        with open(self.log, encoding="utf-8") as fh:
            return [r for r in (json.loads(line) for line in fh if line.strip()) if not r.get("usage")]

    def worktrees(self) -> int:
        return git(self.repo, "worktree", "list", "--porcelain").stdout.count("worktree ")

    def live_entries(self) -> list[str]:
        from redrabbit import live

        folder = live.live_dir(self.repo)
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []

    def close(self) -> None:
        remove_tree(self.repo)
        remove_tree(self.scratch)


@pytest.fixture
def no_real_kiro(monkeypatch):
    """Remove every ``PATH`` entry that holds a ``kiro-cli`` executable."""
    kept = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry and any(
            os.path.exists(os.path.join(entry, name))
            for name in ("kiro-cli", "kiro-cli.exe", "kiro-cli.cmd", "kiro-cli.bat")
        ):
            continue
        kept.append(entry)
    monkeypatch.setenv("PATH", os.pathsep.join(kept))
    assert shutil.which("kiro-cli") is None
