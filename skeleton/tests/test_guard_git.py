"""Tests for ``_guard.git_main`` (git mode), using real temporary repositories."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from _gitutil import git, make_repo, remove_tree
from redrabbit import _guard, live

GUARD_PATH = Path(_guard.__file__)
ZERO = "0" * 40
COMMIT_HOOKS = ["pre-commit", "pre-push", "pre-merge-commit", "pre-applypatch"]


@pytest.fixture()
def repo(monkeypatch):
    path, sha = make_repo({"a.txt": "one\n"})
    live.ensure_live_dir(path)
    live.snapshot_baseline(path)
    monkeypatch.chdir(path)
    yield path
    monkeypatch.undo()
    remove_tree(path)


def _args(repo: Path, hook: str, *extra: str, baseline: bool = True) -> list[str]:
    argv = [hook, "--live-dir", str(live.live_dir(repo))]
    if baseline:
        argv += ["--baseline", str(live.baseline_path(repo))]
    return argv + list(extra)


def _new_commit(repo: Path) -> str:
    """A commit not reachable from the baseline, made without touching any ref."""
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    return git(repo, "commit-tree", tree, "-m", "new", "-p", "HEAD").stdout.strip()


def _line(old: str, new: str, ref: str = "refs/heads/x") -> bytes:
    return f"{old} {new} {ref}\n".encode()


# --- commit-type hooks -------------------------------------------------------


@pytest.mark.parametrize("hook", COMMIT_HOOKS)
def test_commit_hooks_allow_when_empty(repo, hook):
    assert _guard.git_main(_args(repo, hook, "x", "y"), b"\xff\x00 junk") == 0


@pytest.mark.parametrize("hook", COMMIT_HOOKS)
@pytest.mark.parametrize("stdin", [b"", b"\xff\xfe\x00", b"refs/heads/a abc refs/heads/a abc\n"])
def test_commit_hooks_refuse_when_live(repo, hook, stdin, capsys):
    live.register(repo, "r1", "wt")
    assert _guard.git_main(_args(repo, hook), stdin) == 1
    assert _guard.git_main(_args(repo, hook, "origin", "https://x", "--amend"), stdin) == 1
    assert "r1.live" in capsys.readouterr().err


@pytest.mark.parametrize("hook", COMMIT_HOOKS)
def test_commit_hooks_refuse_when_unreadable(repo, hook):
    folder = live.live_dir(repo)
    folder.rmdir()
    assert _guard.git_main(_args(repo, hook), b"") == 1
    folder.write_text("a file, not a folder", encoding="utf-8")
    assert _guard.git_main(_args(repo, hook), b"") == 1


@pytest.mark.parametrize("hook", COMMIT_HOOKS + ["reference-transaction"])
def test_missing_live_dir_option_refuses(repo, hook):
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    assert _guard.git_main([hook, "prepared"], _line(ZERO, head)) == 1
    assert _guard.git_main([hook], b"") == 1


def test_unknown_hook_refuses(repo):
    assert _guard.git_main(_args(repo, "post-commit"), b"") == 1
    assert _guard.git_main([], b"") == 1


# --- reference-transaction ---------------------------------------------------


def test_ref_tx_committed_and_aborted_allow(repo):
    live.register(repo, "r1", "wt")
    new = _new_commit(repo)
    for state in ("committed", "aborted", "preparing"):
        assert _guard.git_main(_args(repo, "reference-transaction", state), _line(ZERO, new)) == 0


def test_ref_tx_deletion_allowed(repo):
    live.register(repo, "r1", "wt")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    assert _guard.git_main(_args(repo, "reference-transaction", "prepared"), _line(head, ZERO)) == 0


def test_ref_tx_update_to_baseline_commit_allowed(repo):
    live.register(repo, "r1", "wt")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    assert _guard.git_main(_args(repo, "reference-transaction", "prepared"), _line(ZERO, head)) == 0


def test_ref_tx_update_to_new_commit_refused(repo):
    live.register(repo, "r1", "wt")
    new = _new_commit(repo)
    assert _guard.git_main(_args(repo, "reference-transaction", "prepared"), _line(ZERO, new)) == 1


def test_ref_tx_any_new_line_refuses_the_batch(repo):
    live.register(repo, "r1", "wt")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    new = _new_commit(repo)
    stdin = _line(ZERO, head, "refs/a") + _line(ZERO, new, "refs/b")
    assert _guard.git_main(_args(repo, "reference-transaction", "prepared"), stdin) == 1


def test_ref_tx_missing_or_unreadable_baseline_refuses_non_deletions(repo):
    live.register(repo, "r1", "wt")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    args = _args(repo, "reference-transaction", "prepared", baseline=False)
    assert _guard.git_main(args, _line(ZERO, head)) == 1
    base = live.baseline_path(repo)
    with_missing = _args(repo, "reference-transaction", "prepared")
    base.unlink()
    assert _guard.git_main(with_missing, _line(ZERO, head)) == 1
    base.write_text("not json", encoding="utf-8")
    assert _guard.git_main(with_missing, _line(ZERO, head)) == 1
    base.write_text(json.dumps({"tips": ["nothex"]}), encoding="utf-8")
    assert _guard.git_main(with_missing, _line(ZERO, head)) == 1
    # A deletion needs no baseline.
    assert _guard.git_main(with_missing, _line(head, ZERO)) == 0


@pytest.mark.parametrize(
    "stdin",
    [
        b"garbage\n",
        b"only two\n",
        b"zz" + b"0" * 38 + b" " + b"0" * 40 + b" refs/x\n",
        b"0" * 40 + b" nothex-nothex-nothex-nothex-nothex-nothex12 refs/x\n",
        b"0" * 40 + b" " + b"0" * 40 + b" \n",
        b"\xff\xfe\n",
    ],
)
def test_ref_tx_malformed_input_refuses(repo, stdin):
    live.register(repo, "r1", "wt")
    assert _guard.git_main(_args(repo, "reference-transaction", "prepared"), stdin) == 1


def test_ref_tx_empty_list_allows_everything(repo):
    new = _new_commit(repo)
    assert _guard.git_main(_args(repo, "reference-transaction", "prepared"), _line(ZERO, new)) == 0
    assert _guard.git_main(_args(repo, "reference-transaction", "prepared"), b"junk") == 0


def test_ref_tx_non_commit_object_refuses(repo):
    live.register(repo, "r1", "wt")
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    assert _guard.git_main(_args(repo, "reference-transaction", "prepared"), _line(ZERO, tree)) == 1


def test_ref_tx_unknown_state_refuses(repo):
    live.register(repo, "r1", "wt")
    assert _guard.git_main(_args(repo, "reference-transaction", "weird"), b"") == 1
    assert _guard.git_main(_args(repo, "reference-transaction"), b"") == 1


# --- symbolic-ref lines ------------------------------------------------------

REFTX = "reference-transaction"


def _symref(target: str, ref: str = "HEAD", old: str = ZERO) -> bytes:
    return f"{old} ref:{target} {ref}\n".encode()


def test_ref_tx_symref_only_line_allowed_when_baseline_readable(repo):
    live.register(repo, "r1", "wt")
    assert _guard.git_main(_args(repo, REFTX, "prepared"), _symref("refs/heads/x")) == 0
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    # An old value that is itself a symref is accepted too.
    assert _guard.git_main(_args(repo, REFTX, "prepared"), _symref("refs/heads/x", old="ref:refs/heads/y")) == 0
    # The symref line may sit beside an ordinary update to a baseline commit.
    stdin = _line(ZERO, head, "refs/heads/x") + _symref("refs/heads/x")
    assert _guard.git_main(_args(repo, REFTX, "prepared"), stdin) == 0


def test_ref_tx_symref_only_line_refused_when_baseline_unreadable(repo):
    live.register(repo, "r1", "wt")
    assert _guard.git_main(_args(repo, REFTX, "prepared", baseline=False), _symref("refs/heads/x")) == 1
    live.baseline_path(repo).unlink()
    assert _guard.git_main(_args(repo, REFTX, "prepared"), _symref("refs/heads/x")) == 1


def test_ref_tx_ordinary_update_in_same_transaction_is_still_validated(repo):
    live.register(repo, "r1", "wt")
    new = _new_commit(repo)
    for stdin in (
        _symref("refs/heads/x") + _line(ZERO, new, "refs/heads/x"),
        _line(ZERO, new, "refs/heads/x") + _symref("refs/heads/x"),
    ):
        assert _guard.git_main(_args(repo, REFTX, "prepared"), stdin) == 1
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    assert _guard.git_main(_args(repo, REFTX, "prepared"), _symref("refs/heads/x") + _line(ZERO, tree)) == 1


@pytest.mark.parametrize(
    "target",
    [
        "", "HEAD", "refs", "refs/", "refs/heads", "refs/heads/", "/refs/heads/x", "heads/x",
        "refs/heads/../x", "refs//heads/x", "refs/heads/.x", "refs/heads/x.lock", "refs/heads/x.",
        "refs/heads/a b", "refs/heads/a~b", "refs/heads/a^b", "refs/heads/a:b", "refs/heads/a?b",
        "refs/heads/a*b", "refs/heads/a[b", "refs/heads/a\\b", "refs/heads/a@{b", "refs/heads/a;b",
        "refs/heads/x\x01", "refs/heads/-x" + "\t",
    ],
)
def test_ref_tx_malformed_symref_target_refuses(repo, target):
    live.register(repo, "r1", "wt")
    assert _guard.git_main(_args(repo, REFTX, "prepared"), _symref(target)) == 1


def test_ref_tx_symref_target_must_be_plain_text(repo):
    live.register(repo, "r1", "wt")
    assert _guard.git_main(_args(repo, REFTX, "prepared"), b"0" * 40 + b" ref:refs/heads/x\n") == 1
    assert _guard.git_main(_args(repo, REFTX, "prepared"), b"ref:refs/heads/x ref:refs/heads/y HEAD\n") == 0
    assert _guard.git_main(_args(repo, REFTX, "prepared"), b"ref:refs/heads/x refs/heads/y HEAD\n") == 1


def test_ref_tx_auto_merge_tree_allowed_but_only_there(repo):
    live.register(repo, "r1", "wt")
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    assert _guard.git_main(_args(repo, REFTX, "prepared"), _line(ZERO, tree, "AUTO_MERGE")) == 0
    assert _guard.git_main(_args(repo, REFTX, "prepared"), _line(ZERO, tree, "refs/keep/x")) == 1
    new = _new_commit(repo)
    assert _guard.git_main(_args(repo, REFTX, "prepared"), _line(ZERO, new, "AUTO_MERGE")) == 1


# --- errors and source -------------------------------------------------------


def test_internal_error_returns_one(repo, monkeypatch):
    live.register(repo, "r1", "wt")

    def boom(_live_dir):
        raise RuntimeError("boom")

    monkeypatch.setattr(_guard, "read_live", boom)
    assert _guard.git_main(_args(repo, "pre-commit"), b"") == 1
    assert _guard.git_main(_args(repo, "reference-transaction", "prepared"), b"") == 1


def test_script_runs_as_main_and_maps_errors_to_one(repo):
    def run(*argv: str, stdin: bytes = b"") -> int:
        return subprocess.run(
            [sys.executable, "-I", str(GUARD_PATH), *argv],
            input=stdin,
            capture_output=True,
            cwd=str(repo),
        ).returncode

    assert run("git", *_args(repo, "pre-commit")) == 0
    live.register(repo, "r1", "wt")
    assert run("git", *_args(repo, "pre-commit")) == 1
    assert run("git") == 1
    assert run("nonsense") == 1
    assert run() == 1


def test_guard_does_not_import_redrabbit():
    tree = ast.parse(GUARD_PATH.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(a.name.split(".")[0] == "redrabbit" for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] != "redrabbit"
            assert node.level == 0


@settings(max_examples=10, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    hook=st.sampled_from(COMMIT_HOOKS),
    args=st.lists(st.text(max_size=8), max_size=3),
    stdin=st.binary(max_size=64),
)
def test_commit_hooks_refuse_any_input_while_live(repo, hook, args, stdin):
    live.register(repo, "r1", "wt")
    try:
        assert _guard.git_main(_args(repo, hook, *args), stdin) == 1
    finally:
        live.unregister(repo, "r1")
    assert _guard.git_main(_args(repo, hook, *args), stdin) == 0
