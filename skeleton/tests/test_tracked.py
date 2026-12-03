"""``redrabbit.tracked`` against a real temporary git repository (task 7.7).

The repository lives under the system temp folder (pytest's ``tmp_path``). git runs only to set it
up here; the module under test runs git through ``_guard.run_git`` only.
"""

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from _report_support import code_rabbit_dict, make_drill_dict
from redrabbit import _guard, tracked
from redrabbit.inputs import InputError
from redrabbit.report import privacyfile

SOURCE = '''"""A module docstring."""


def retry_with_backoff(max_attempts, base_delay):
    total_wait = base_delay * max_attempts
    return total_wait
'''


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=Red Rabbit test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", "-C", str(repo), *args],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60, check=True,
    )
    return done.stdout


@pytest.fixture()
def repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "target"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "retry.py").write_text(SOURCE, encoding="utf-8", newline="\n")
    (root / "tests" / "test_retry.py").write_text("def test_jitter_window():\n    assert True\n",
                                                  encoding="utf-8", newline="\n")
    (root / "README.md").write_text("notes\n", encoding="utf-8", newline="\n")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    # A file that is not committed is not tracked at base_commit.
    (root / "src" / "untracked_helper.py").write_text("def secret_helper_name():\n    pass\n", encoding="utf-8")
    return root, _git(root, "rev-parse", "HEAD").strip()


def _record(path: Path, base_commit: str, patch: str = "") -> Path:
    rabbit = code_rabbit_dict()
    if patch:
        rabbit["patch"] = patch
    d = make_drill_dict(rabbits=[rabbit], base_commit=base_commit)
    path.write_text(json.dumps(d, sort_keys=True, indent=2), encoding="utf-8", newline="\n")
    return path


PATCH = (
    "diff --git a/src/retry.py b/src/retry.py\n--- a/src/retry.py\n+++ b/src/retry.py\n"
    "@@ -4,3 +4,3 @@\n-    total_wait = base_delay * max_attempts\n+    total_wait = base_delay + planted_offset\n"
)


def test_the_tracked_list_is_ls_tree_of_the_base_commit(repo, tmp_path):
    root, commit = repo
    assert tracked.list_tracked(root, commit) == ["README.md", "src/retry.py", "tests/test_retry.py"]


def test_the_sidecar_holds_the_tracked_list_and_the_identifier_set(repo, tmp_path):
    root, commit = repo
    record = _record(tmp_path / "drill-record.json", commit, PATCH)
    target = tracked.write_sidecar(record, root)
    digest = hashlib.sha256(record.read_bytes()).hexdigest()
    assert target == privacyfile.sidecar_path(record, digest[:12])
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["format"] == "rr-privacy/1" and document["record_sha256"] == digest
    assert document["tracked_paths"] == ["README.md", "src/retry.py", "tests/test_retry.py"]
    identifiers = set(document["identifiers"])
    # NAMEs of the tracked source at base_commit only; nothing of an untracked file or of a patch.
    assert {"retry_with_backoff", "max_attempts", "base_delay", "total_wait", "test_jitter_window"} <= identifiers
    assert "planted_offset" not in identifiers  # a name that only a patch holds stays out
    assert "secret_helper_name" not in identifiers
    # The report reads it back for the same record.
    assert privacyfile.load_sidecar(record, digest, digest[:12]) == (document["tracked_paths"], document["identifiers"])


def test_a_sidecar_of_another_record_is_refused(repo, tmp_path):
    root, commit = repo
    (tmp_path / "a").mkdir()
    first = _record(tmp_path / "a" / "drill-record.json", commit)
    written = tracked.write_sidecar(first, root)
    second = tmp_path / "b" / "drill-record.json"
    second.parent.mkdir()
    _record(second, commit, PATCH)  # other bytes, so another sha256 and Run_Id
    digest = hashlib.sha256(second.read_bytes()).hexdigest()
    # The first record's sidecar placed where the second record's sidecar would be.
    privacyfile.sidecar_path(second, digest[:12]).write_bytes(written.read_bytes())
    with pytest.raises(InputError, match="another record"):
        privacyfile.load_sidecar(second, digest, digest[:12])


def test_a_record_edited_after_its_sidecar_finds_no_sidecar_of_its_own(repo, tmp_path):
    root, commit = repo
    record = _record(tmp_path / "drill-record.json", commit)
    tracked.write_sidecar(record, root)
    record.write_text(record.read_text(encoding="utf-8") + " ", encoding="utf-8", newline="\n")
    digest = hashlib.sha256(record.read_bytes()).hexdigest()
    assert privacyfile.load_sidecar(record, digest, digest[:12]) == ([], [])


def test_a_repository_that_reaches_the_network_is_refused(repo, tmp_path, monkeypatch):
    root, commit = repo
    record = _record(tmp_path / "drill-record.json", commit)
    monkeypatch.setattr(_guard, "reaches_network", lambda path: True)
    with pytest.raises(tracked.TrackedError, match="network"):
        tracked.write_sidecar(record, root)


def test_a_base_commit_that_is_not_a_full_object_id_is_refused(repo):
    root, _commit = repo
    with pytest.raises(tracked.TrackedError):
        tracked.list_tracked(root, "HEAD")


def test_every_git_call_goes_through_the_guard(repo, tmp_path, monkeypatch):
    root, commit = repo
    record = _record(tmp_path / "drill-record.json", commit, PATCH)
    calls: list[list[str]] = []
    real = _guard.run_git

    def spy(args, *rest, **kw):
        calls.append(list(args))
        return real(args, *rest, **kw)

    monkeypatch.setattr(_guard, "run_git", spy)
    tracked.write_sidecar(record, root)
    assert calls and calls[0][:4] == ["ls-tree", "-r", "-z", "--name-only"]
    source = (Path(tracked.__file__)).read_text(encoding="utf-8")
    tree = ast.parse(source)
    called = {ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    assert not {"subprocess.run", "subprocess.Popen", "subprocess.check_output", "os.system"} & called


def test_the_drill_call_reports_a_failure_and_does_not_raise(tmp_path, capsys):
    record = tmp_path / "drill-record.json"
    record.write_text("{}", encoding="utf-8")
    assert tracked.sidecar_after_drill(record, tmp_path / "missing") is None
    assert "no privacy sidecar written" in capsys.readouterr().err


def test_the_command_writes_the_sidecar(repo, tmp_path, capsys):
    root, commit = repo
    record = _record(tmp_path / "drill-record.json", commit)
    assert tracked.main(["--repo", str(root), "--record", str(record)]) == 0
    name = capsys.readouterr().out.strip()
    assert name.endswith(".privacy.json") and (tmp_path / name).is_file()
