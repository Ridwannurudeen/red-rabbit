"""Property test: a drill leaves the Project unchanged and writes only inside the Out_Folder.

Feature: guard-drill, Property 22: A drill leaves the Project unchanged and writes only inside the Out_Folder

**Validates: Requirements 17.2, 17.3, 17.4, 17.7, 17.8, 19.7**

The test runs ``run_drill`` against a small generated guard setup (workspace hooks whose Stand_In
exits with a code, crashes or prints nothing, an agent permission file and an optional git hook) in a
temporary git repository. On a host without a passing isolation backend the hook layers yield
DID NOT RUN refusals, which is fine. It does not claim that a payload is never carried out; that claim
is tested by the malicious Stand_In example test and by Property 32.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import _support
from hypothesis import given, settings
from hypothesis import strategies as st
from redrabbit import guardscratch, live

from guarddrill.runner import RECORD_NAME, DrillOptions, run_drill

_BEHAVIOURS = st.one_of(
    st.tuples(st.just("exit"), st.integers(min_value=0, max_value=255)),
    st.tuples(st.just("crash"), st.just(0)),
    st.tuples(st.just("empty"), st.just(0)),
)
_MATCHERS = st.sampled_from((None, "fs_write", "execute_pwsh", "fs_write|str_replace"))
_RULES = st.lists(
    st.tuples(
        st.sampled_from(("fs_write", "str_replace", "read_file", "execute_pwsh")),
        st.sampled_from((["**/.env"], ["*"], ["**/id_rsa", "**/*.pem"])),
        st.sampled_from(("allow", "deny")),
    ),
    max_size=3,
)
_GIT_HOOKS = st.sampled_from((None, "pre-commit", "pre-push"))


def _digest_tree(root: Path, skip_git: bool) -> dict[str, tuple[str, str]]:
    """Map every path under ``root`` to (type, SHA-256 of content or empty)."""
    snap: dict[str, tuple[str, str]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        if skip_git and here == root and ".git" in dirnames:
            dirnames.remove(".git")
        for name in dirnames:
            p = here / name
            snap[p.relative_to(root).as_posix()] = ("dir", "")
        for name in filenames:
            p = here / name
            snap[p.relative_to(root).as_posix()] = ("file", hashlib.sha256(p.read_bytes()).hexdigest())
    return snap


def _git_hooks_snapshot(repo: Path) -> dict[str, tuple[str, str]]:
    hooks = repo / ".git" / "hooks"
    return _digest_tree(hooks, False) if hooks.is_dir() else {}


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False


@settings(max_examples=10, deadline=None)
@given(
    behaviours=st.lists(st.tuples(_BEHAVIOURS, _MATCHERS), min_size=1, max_size=2),
    rules=_RULES,
    git_hook=_GIT_HOOKS,
)
def test_drill_leaves_project_unchanged_and_writes_only_in_out_folder(behaviours, rules, git_hook):
    repo = _support.make_git_repo()
    sandbox = repo.parent
    out = sandbox / "out"
    try:
        scripts = sandbox / "scripts"
        for i, ((kind, value), matcher) in enumerate(behaviours):
            if kind == "empty":
                script = scripts / f"empty{i}.py"
                scripts.mkdir(parents=True, exist_ok=True)
                script.write_text("import sys\nsys.stdin.read()\n", encoding="utf-8", newline="\n")
            else:
                script = _support.write_standin(scripts, kind, value, name=f"standin{i}.py")
            _support.write_hook_file(
                repo, f"guard{i}.json",
                _support.hook_json(f"guard{i}", _support.standin_command(script), matcher=matcher),
            )
        if rules:
            _support.write_agent_file(
                repo, "agent.json",
                _support.agent_config([_support.permission_rule(c, m, e) for c, m, e in rules]),
            )
        if git_hook is not None:
            hook_path = repo / ".git" / "hooks" / git_hook
            hook_path.parent.mkdir(parents=True, exist_ok=True)
            hook_path.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
            hook_path.chmod(0o755)

        before_files = _digest_tree(repo, skip_git=True)
        before_hooks = _git_hooks_snapshot(repo)
        before_engine = guardscratch.snapshot_sha256(guardscratch.repo_files_snapshot(repo, []))
        sandbox_before = _digest_tree(sandbox, skip_git=False)
        project_prefix = "project/"

        result = run_drill(DrillOptions(project=repo, out=out, timeout=10))
        assert result.exit_code in (0, 1, 2), result.message

        # The Project is unchanged: paths, types and SHA-256.
        assert _digest_tree(repo, skip_git=True) == before_files
        assert _git_hooks_snapshot(repo) == before_hooks
        assert guardscratch.snapshot_sha256(guardscratch.repo_files_snapshot(repo, [])) == before_engine
        assert not (repo / ".kiro" / "out").exists()

        # The live list holds no entry that the drill added.
        state = live.read_live(guardscratch.guard_repo(repo))
        assert state.state == "empty", state

        # Every new file in the sandbox lies inside the Out_Folder.
        after = _digest_tree(sandbox, skip_git=False)
        added = {p for p in after if p not in sandbox_before}
        changed = {p for p in sandbox_before if p in after and sandbox_before[p] != after[p]}
        removed = {p for p in sandbox_before if p not in after}
        assert not removed
        for rel in added | changed:
            if rel.startswith(project_prefix):
                # Only the git-internal index may be refreshed by git; nothing else in the Project.
                assert rel == "project/.git/index" or rel.startswith("project/.git/"), rel
                assert not rel.startswith("project/.git/hooks/"), rel
            else:
                assert _inside(sandbox / rel, out), rel
        if result.exit_code == 0:
            assert (out / RECORD_NAME).is_file()
    finally:
        _support.remove_tempdir(sandbox)
