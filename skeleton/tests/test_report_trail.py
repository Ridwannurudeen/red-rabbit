"""The how page lists the pinned Kiro tree and reads bounded UTF-8 inputs."""

import json
import os
from pathlib import Path

import pytest

from _report_support import make_repo, run_git
from redrabbit.inputs import InputError
from redrabbit.report import trail


def test_trail_names_come_from_the_pin(tmp_path):
    repo = make_repo(tmp_path, {
        ".kiro/specs/first/tasks.md": "",
        ".kiro/steering/product.md": "",
        ".kiro/hooks/check.json": "",
        ".kiro/agents/review.json": "",
    })
    root = repo.path
    (root / ".kiro/hooks/check.json").unlink()
    (root / ".kiro/hooks/later.json").write_bytes(b"{}")
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "later hook")
    (root / ".kiro/specs/local").mkdir()
    (root / ".kiro/steering/local.md").write_bytes(b"")
    (root / ".kiro/agents/local.json").write_bytes(b"{}")
    (root / trail.TRIALS).write_text("| T9 | kiro-cli 1.2 |\n", encoding="utf-8")
    (root / trail.README).write_text(trail.PROOF_HEADING + "\n| hook | check | pending |\n", encoding="utf-8", newline="\n")
    pin = root / trail.PIN
    pin.parent.mkdir(parents=True)
    pin.write_text(json.dumps({"pin": repo.base_commit, "after_setup": {"source_commit": repo.base_commit}}))

    result = trail.read(root)
    assert result.specs == ("first",)
    assert result.steering == ("product.md",)
    assert result.hooks == ("check.json",)
    assert result.agents == ("review.json",)


def test_trail_read_refuses_bytes_beyond_reported_size(tmp_path, monkeypatch):
    path = tmp_path / trail.README
    path.write_bytes(b"x")
    old_stat = path.stat()
    path.write_bytes(b"12345")
    stat = Path.stat
    monkeypatch.setattr(Path, "stat", lambda self, **kw: old_stat if self == path else stat(self, **kw))
    lstat = os.lstat
    monkeypatch.setattr(os, "lstat", lambda name, **kw: old_stat if name == path else lstat(name, **kw))
    monkeypatch.setattr(os, "fstat", lambda fd: old_stat)
    monkeypatch.setattr(trail, "MAX_BYTES", 4)
    with pytest.raises(InputError, match=trail.README):
        trail._read(tmp_path, trail.README)
