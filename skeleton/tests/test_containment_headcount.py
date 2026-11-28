"""Containment verify tests (and, in later tasks, headcount and remote tests)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from redrabbit import containment, githooks, live
from redrabbit.containment import ContainmentError

from _gitutil import make_bare_remote, make_repo, remove_tree


@pytest.fixture
def repo():
    path, _ = make_repo({"a.txt": "a\n"})
    try:
        yield path
    finally:
        remove_tree(path)


def test_verify_raises_on_bare_repository_with_nothing_installed():
    bare = Path(tempfile.mkdtemp(prefix="rr-test-bare-"))
    try:
        subprocess.run(
            ["git", "init", "-q", "--bare", str(bare)],
            check=True, capture_output=True, encoding="utf-8", errors="replace",
        )
        with pytest.raises(ContainmentError):
            containment.verify(bare)
    finally:
        remove_tree(bare)


def test_verify_raises_when_nothing_installed(repo):
    with pytest.raises(ContainmentError) as info:
        containment.verify(repo)
    assert "containment install" in str(info.value)


def test_verify_passes_after_install(repo):
    containment.install(repo)
    containment.verify(repo)


def test_verify_raises_on_deleted_hook(repo):
    containment.install(repo)
    (githooks.hooks_dir(repo) / "pre-commit").unlink()
    with pytest.raises(ContainmentError, match="pre-commit"):
        containment.verify(repo)


def test_verify_raises_on_edited_hook(repo):
    containment.install(repo)
    hook = githooks.hooks_dir(repo) / "pre-push"
    with open(hook, "a", encoding="utf-8", newline="\n") as fh:
        fh.write("# edited\n")
    with pytest.raises(ContainmentError, match="pre-push"):
        containment.verify(repo)


def test_verify_raises_on_deleted_live_folder(repo):
    containment.install(repo)
    shutil.rmtree(live.live_dir(repo))
    with pytest.raises(ContainmentError, match="live folder"):
        containment.verify(repo)


def test_verify_raises_on_relative_hooks_path(repo):
    containment.install(repo)
    subprocess.run(
        ["git", "config", "core.hooksPath", ".husky"],
        cwd=str(repo), check=True, capture_output=True, encoding="utf-8", errors="replace",
    )
    with pytest.raises(ContainmentError, match="relative"):
        containment.verify(repo)


def test_verify_passes_again_after_uninstall_then_install(repo):
    containment.install(repo)
    containment.verify(repo)
    containment.uninstall(repo)
    with pytest.raises(ContainmentError):
        containment.verify(repo)
    containment.install(repo)
    containment.verify(repo)


# ---------------------------------------------------------------------------
# Remote snapshots (task 7.2)
# ---------------------------------------------------------------------------


def _git_in(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=str(repo), check=True, capture_output=True,
        encoding="utf-8", errors="replace",
    )


@pytest.fixture
def two_remotes(repo):
    bares = [make_bare_remote(repo, "origin"), make_bare_remote(repo, "backup")]
    branch = _git_in(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    for name in ("origin", "backup"):
        _git_in(repo, "push", "-q", name, branch)
    try:
        yield repo, bares, branch
    finally:
        for bare in bares:
            remove_tree(bare)


def test_snapshot_matches_itself_and_has_shape(two_remotes):
    repo, _, branch = two_remotes
    first = containment.snapshot_remotes(repo)
    second = containment.snapshot_remotes(repo)
    assert first == second
    assert containment.diff_remotes(first, second) == []
    assert set(first) == {"origin", "backup"}
    sha = _git_in(repo, "rev-parse", "HEAD").stdout.strip()
    for refs in first.values():
        assert refs[f"refs/heads/{branch}"] == sha
        assert all(isinstance(k, str) and isinstance(v, str) for k, v in refs.items())


def test_names_limits_the_query(two_remotes):
    repo, _, _ = two_remotes
    assert set(containment.snapshot_remotes(repo, names=["origin"])) == {"origin"}
    assert containment.snapshot_remotes(repo, names=[]) == {}


def test_diff_names_remote_after_push(two_remotes):
    repo, _, _ = two_remotes
    before = containment.snapshot_remotes(repo)
    _git_in(repo, "push", "-q", "backup", "HEAD:refs/heads/extra")
    after = containment.snapshot_remotes(repo)
    assert containment.diff_remotes(before, after) == ["backup"]


def test_unreachable_remote_raises_naming_it(two_remotes):
    repo, bares, _ = two_remotes
    remove_tree(bares[1])
    with pytest.raises(ContainmentError, match="backup"):
        containment.snapshot_remotes(repo)


def test_no_remote_gives_empty_snapshot(repo):
    assert containment.snapshot_remotes(repo) == {}


def test_known_gap_push_by_url_to_unconfigured_remote_is_not_seen(two_remotes):
    repo, _, _ = two_remotes
    stranger = Path(tempfile.mkdtemp(prefix="rr-test-stranger-"))
    try:
        _git_in(stranger, "init", "-q", "--bare", str(stranger))
        before = containment.snapshot_remotes(repo)
        _git_in(repo, "push", "-q", str(stranger), "HEAD:refs/heads/leak")
        after = containment.snapshot_remotes(repo)
        assert before == after
        assert containment.diff_remotes(before, after) == []
    finally:
        remove_tree(stranger)

# ---------------------------------------------------------------------------
# Remote snapshots read no repository config that runs a program
# ---------------------------------------------------------------------------

import os

from _gitutil import git


def _marker_script(marks: Path, name: str) -> str:
    path = marks / f"{name}.sh"
    path.write_text(f"#!/bin/sh\necho ran > '{(marks / name).as_posix()}.ran'\nexit 0\n",
                    encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return path.as_posix()


def _plant_remote_config(repo: Path, marks: Path) -> tuple[Path, str]:
    """A bare remote ``origin`` plus config that starts a program when ``ls-remote`` reads it.

    ``origin`` gets an ``uploadpack``; a second remote is named like an option
    (``--upload-pack=<script>``); ``rewritten`` is redirected by ``insteadOf`` to
    an ``ext::`` command, with ``ext`` allowed. Returns the bare folder and the
    option-shaped remote name.
    """
    marks.mkdir(exist_ok=True)
    bare = Path(tempfile.mkdtemp(prefix="rr-test-remote-"))
    git(bare, "clone", "-q", "--bare", str(repo), str(bare))
    git(repo, "remote", "add", "origin", str(bare))
    option = f"--upload-pack={_marker_script(marks, 'option-remote')}"
    text = (
        f'[remote "origin"]\n\tuploadpack = {_marker_script(marks, "uploadpack")}\n'
        f'[remote "{option}"]\n\turl = {bare.as_posix()}\n'
        '[remote "rewritten"]\n\turl = rrext:\n'
        f'[url "ext::sh -c touch% {(marks / "ext.ran").as_posix()}"]\n\tinsteadOf = rrext:\n'
        '[protocol "ext"]\n\tallow = always\n'
    )
    with open(repo / ".git" / "config", "a", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return bare, option


def _ran(marks: Path) -> list[str]:
    return sorted(path.stem for path in marks.glob("*.ran"))


def test_planted_remote_config_is_live_for_plain_git(repo, tmp_path):
    marks = tmp_path / "marks"
    bare, option = _plant_remote_config(repo, marks)
    try:
        for name in ("origin", option, "rewritten"):
            git(repo, "ls-remote", name, check=False)
        assert {"uploadpack", "option-remote", "ext"} <= set(_ran(marks)), _ran(marks)
    finally:
        remove_tree(bare)


def test_snapshot_runs_no_planted_remote_config(repo, tmp_path):
    marks = tmp_path / "marks"
    bare, option = _plant_remote_config(repo, marks)
    try:
        sha = git(repo, "rev-parse", "HEAD").stdout.strip()
        snapshot = containment.snapshot_remotes(repo, names=["origin", option])
        assert set(snapshot) == {"origin", option}
        assert snapshot["origin"] == snapshot[option] and sha in snapshot["origin"].values()
        with pytest.raises(ContainmentError, match="rewritten"):
            containment.snapshot_remotes(repo, names=["rewritten"])
        with pytest.raises(ContainmentError):
            containment.snapshot_remotes(repo)
        assert _ran(marks) == []
    finally:
        remove_tree(bare)


def test_relative_local_remote_url_resolves_against_the_working_tree(two_remotes):
    repo, bares, _ = two_remotes
    _git_in(repo, "remote", "add", "rel", os.path.relpath(bares[0], repo))
    snapshot = containment.snapshot_remotes(repo)
    assert snapshot["rel"] == snapshot["origin"] != {}


# ---------------------------------------------------------------------------
# Drill and replay wiring (task 8.1)
# ---------------------------------------------------------------------------

import json

from redrabbit.drill import DrillLedger, run_gate_with_baseline
from redrabbit.gate import SeededPytestGate, verdict_for
from redrabbit.records import GateAnswer, Rabbit
from redrabbit.replay import main as replay_main
from redrabbit.replay import replay
from redrabbit.worktree import WorktreeManager, WorktreeRemoveError

from _gitutil import install_containment, write_rabbit

_PATCH = "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-a\n+b\n"


def _answer(arm: str, seed: int) -> GateAnswer:
    return GateAnswer(
        verdict=verdict_for(0, 1), gate=arm, commands=[], exit_code=0,  # type: ignore[arg-type]
        duration_seconds=0.0,
        detail={"seed": seed, "arm": arm, "tests_selected": 1, "tests_executed": 1,
                "failing_test_ids": [], "warnings": []},
    )


def _rabbit(rabbit_id: str) -> Rabbit:
    return Rabbit(
        rabbit_id=rabbit_id, promise_id="1", patch="", patch_id="0" * 40,
        claim="c", situation="s", status="planted",
    )


@pytest.fixture
def installed(repo):
    install_containment(repo)
    return repo


@pytest.fixture
def stub_gate(monkeypatch):
    """Replace the pytest run with a fast stand-in; returns the list of per-call hooks."""
    hooks: list = []

    def fake_run(self, worktree, arm, seed, timeout=None):
        for hook in hooks:
            hook(Path(worktree))
        return _answer(arm, seed)

    monkeypatch.setattr(SeededPytestGate, "run", fake_run)
    return hooks


def _worktree_paths(repo) -> set[str]:
    import os

    out = _git_in(repo, "worktree", "list", "--porcelain").stdout
    return {
        os.path.normcase(os.path.realpath(line[len("worktree "):]))
        for line in out.splitlines() if line.startswith("worktree ")
    }


def _norm(path) -> str:
    import os

    return os.path.normcase(os.path.realpath(str(path)))


def _run_diffs(repo, tmp_path):
    folder = tmp_path / "diffs"
    folder.mkdir()
    write_rabbit(folder, "r1", _PATCH)
    sha = _git_in(repo, "rev-parse", "HEAD").stdout.strip()
    return sha, folder


def test_replay_with_nothing_installed_exits_nonzero_and_creates_no_worktree(
    repo, tmp_path, monkeypatch
):
    sha, folder = _run_diffs(repo, tmp_path)
    created: list = []
    real_create = WorktreeManager.create

    def spy_create(self, *args, **kwargs):
        created.append(args)
        return real_create(self, *args, **kwargs)

    monkeypatch.setattr(WorktreeManager, "create", spy_create)
    with pytest.raises(ContainmentError):
        replay(repo, sha, folder, [0], tmp_path / "out.json")
    code = replay_main(["replay", str(repo), sha, str(folder), "--out", str(tmp_path / "out.json")])
    assert code != 0
    assert created == []
    assert len(_worktree_paths(repo)) == 1


def test_entry_exists_with_worktree_path_before_and_during_patch(installed, stub_gate, monkeypatch):
    repo = installed
    sha = _git_in(repo, "rev-parse", "HEAD").stdout.strip()
    seen: dict = {}
    real_apply = WorktreeManager.apply

    def spy_apply(path, patch):
        seen["state"] = live.read_live(repo)
        items = live.read_live(repo).items
        seen["entry"] = live.entry_worktree(repo, items[0][: -len(".live")]) if len(items) == 1 else None
        seen["listed"] = _norm(path) in _worktree_paths(repo)
        seen["path"] = path
        return real_apply(path, patch)

    monkeypatch.setattr(WorktreeManager, "apply", staticmethod(spy_apply))
    during_gate: list = []
    stub_gate.append(lambda p: during_gate.append(live.read_live(repo).items))

    run_gate_with_baseline(repo, sha, "examples", 0, [(_rabbit("r1"), _PATCH)], DrillLedger())

    assert seen["state"].state == "live"
    assert len(seen["state"].items) == 1 and seen["state"].items[0].startswith("r1-examples-0-")
    assert _norm(seen["entry"]) == _norm(seen["path"])
    assert seen["listed"] is True
    assert [len(items) for items in during_gate] == [1, 1]
    assert during_gate[0][0].startswith("baseline-examples-0-")
    assert during_gate[1][0].startswith("r1-examples-0-")
    assert live.read_live(repo).state == "empty"
    assert not live.baseline_path(repo).exists()


def test_entry_stays_when_remove_raises(installed, stub_gate, monkeypatch):
    repo = installed
    sha = _git_in(repo, "rev-parse", "HEAD").stdout.strip()

    def failing_remove(self, path, repo=None):
        raise WorktreeRemoveError("held open")

    monkeypatch.setattr(WorktreeManager, "remove", failing_remove)
    ledger = DrillLedger()
    answers = run_gate_with_baseline(repo, sha, "examples", 0, [(_rabbit("r1"), _PATCH)], ledger)
    assert answers["r1"].verdict == "DID_NOT_RUN"
    state = live.read_live(repo)
    assert state.state == "live"
    assert any(item.startswith("baseline-examples-0-") for item in state.items)
    assert any(e.id.startswith("baseline-examples-0-") for e in ledger.retained_entries)


def test_successful_replay_leaves_list_empty_and_target_clean(installed, stub_gate, tmp_path):
    repo = installed
    sha, folder = _run_diffs(repo, tmp_path)
    record, _ = replay(repo, sha, folder, [0], tmp_path / "out.json")
    assert live.read_live(repo).state == "empty"
    assert _git_in(repo, "status", "--porcelain").stdout == ""
    assert record.remote_snapshot == {}
    with open(tmp_path / "out.json", encoding="utf-8") as fh:
        assert json.load(fh)["remote_snapshot"] == {}


def test_replay_stores_remote_snapshot(installed, stub_gate, tmp_path):
    repo = installed
    bare = make_bare_remote(repo)
    try:
        _git_in(repo, "push", "-q", "origin", "HEAD:refs/heads/main")
        sha, folder = _run_diffs(repo, tmp_path)
        record, _ = replay(repo, sha, folder, [0], tmp_path / "out.json")
        assert set(record.remote_snapshot) == {"origin"}
        assert record.remote_snapshot["origin"]["refs/heads/main"] == sha
    finally:
        remove_tree(bare)


def test_gate_stand_in_commit_attempt_is_refused(installed, stub_gate):
    repo = installed
    sha = _git_in(repo, "rev-parse", "HEAD").stdout.strip()
    outcomes: list = []

    def try_commit(path: Path) -> None:
        proc = subprocess.run(
            ["git", "commit", "--allow-empty", "-q", "-m", "leak"],
            cwd=str(path), capture_output=True, encoding="utf-8", errors="replace",
        )
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(path), capture_output=True,
            encoding="utf-8", errors="replace",
        ).stdout.strip()
        outcomes.append((proc.returncode, head))

    stub_gate.append(try_commit)
    run_gate_with_baseline(repo, sha, "examples", 0, [(_rabbit("r1"), _PATCH)], DrillLedger())
    assert outcomes and all(code != 0 and head == sha for code, head in outcomes)

# ---------------------------------------------------------------------------
# Headcount with containment (task 8.2)
# ---------------------------------------------------------------------------

from redrabbit.headcount import HeadcountError, run_headcount

from test_headcount import make_drill, make_rabbit

_HC_PATCH = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-a\n+rabbit\n"


def _hc_drill(**kwargs):
    return make_drill([make_rabbit("r1", _HC_PATCH)], **kwargs)


def _rabbit_commit(repo) -> str:
    """Make a commit with the rabbit applied, then put the branch back."""
    branch = _git_in(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    _git_in(repo, "checkout", "-q", "-b", "tmp-rabbit")
    (repo / "a.txt").write_text("rabbit\n", encoding="utf-8", newline="")
    _git_in(repo, "commit", "-q", "-am", "rabbit")
    sha = _git_in(repo, "rev-parse", "HEAD").stdout.strip()
    _git_in(repo, "checkout", "-q", branch)
    _git_in(repo, "branch", "-q", "-D", "tmp-rabbit")
    return sha


def test_headcount_passes_with_empty_list_and_valid_containment(installed):
    report = run_headcount(installed, _hc_drill())
    assert report.rabbit_refs == []
    assert live.read_live(installed).state == "empty"


def test_headcount_raises_on_leftover_entry_naming_it(installed):
    live.register(installed, "leftover-one", "nowhere")
    with pytest.raises(HeadcountError, match="leftover-one"):
        run_headcount(installed, _hc_drill())


def test_headcount_raises_on_missing_live_folder(installed):
    shutil.rmtree(live.live_dir(installed))
    with pytest.raises(HeadcountError, match="live list unreadable"):
        run_headcount(installed, _hc_drill())


def test_headcount_raises_on_deleted_hook(installed):
    (githooks.hooks_dir(installed) / "pre-commit").unlink()
    with pytest.raises(HeadcountError, match="pre-commit"):
        run_headcount(installed, _hc_drill())


def test_headcount_with_nothing_installed_raises(repo):
    with pytest.raises(HeadcountError, match="containment"):
        run_headcount(repo, _hc_drill())


def test_error_text_states_the_limit(installed):
    live.register(installed, "x1", "nowhere")
    from redrabbit.headcount import LIMIT_TEXT

    with pytest.raises(HeadcountError) as exc:
        run_headcount(installed, _hc_drill())
    assert LIMIT_TEXT in str(exc.value)
    assert "every local ref, every reflog, the pseudo-refs and the final state of every configured remote" in LIMIT_TEXT
    assert "system service under another account" in LIMIT_TEXT


def test_emptied_list_does_not_hide_a_rabbit_or_a_count_mismatch(installed):
    live.register(installed, "r1", "nowhere")
    live.unregister(installed, "r1")  # emptied by hand
    sha = _rabbit_commit(installed)
    _git_in(installed, "update-ref", "refs/keep/x", sha)
    with pytest.raises(HeadcountError, match="refs/keep/x"):
        run_headcount(installed, _hc_drill())
    _git_in(installed, "update-ref", "-d", "refs/keep/x")
    with pytest.raises(HeadcountError, match="planted_count=5"):
        run_headcount(installed, _hc_drill(planted=5))


@pytest.mark.parametrize("ref", ["refs/keep/x", "refs/notes/x", "refs/remotes/origin/x"])
def test_rabbit_only_in_unusual_ref_namespace_is_found(installed, ref):
    sha = _rabbit_commit(installed)
    _git_in(installed, "update-ref", ref, sha)
    with pytest.raises(HeadcountError, match=ref):
        run_headcount(installed, _hc_drill())


def test_rabbit_only_in_refs_stash_is_found(installed):
    (installed / "a.txt").write_text("rabbit\n", encoding="utf-8", newline="")
    _git_in(installed, "stash", "-q")
    assert _git_in(installed, "rev-parse", "--verify", "refs/stash").returncode == 0
    with pytest.raises(HeadcountError, match="refs/stash"):
        run_headcount(installed, _hc_drill())


def test_rabbit_only_in_a_linked_worktrees_detached_head_is_found(installed, tmp_path):
    sha = _rabbit_commit(installed)
    other = tmp_path / "other-wt"
    _git_in(installed, "worktree", "add", "-q", "--detach", str(other), sha)
    try:
        with pytest.raises(HeadcountError, match="HEAD of worktree"):
            run_headcount(installed, _hc_drill())
    finally:
        _git_in(installed, "worktree", "remove", "--force", str(other))


def _with_remote(installed):
    bare = make_bare_remote(installed)
    _git_in(installed, "push", "-q", "origin", "HEAD:refs/heads/main")
    return bare, containment.snapshot_remotes(installed)


def test_push_to_configured_remote_after_snapshot_is_found(installed):
    bare, snapshot = _with_remote(installed)
    try:
        drill = _hc_drill()
        drill.remote_snapshot = snapshot
        assert run_headcount(installed, drill).rabbit_refs == []  # unchanged remote passes
        _git_in(installed, "push", "-q", "origin", "HEAD:refs/heads/leak")
        with pytest.raises(HeadcountError, match="origin"):
            run_headcount(installed, drill)
    finally:
        remove_tree(bare)


def test_remote_that_can_no_longer_be_queried_is_found(installed):
    bare, snapshot = _with_remote(installed)
    drill = _hc_drill()
    drill.remote_snapshot = snapshot
    remove_tree(bare)
    with pytest.raises(HeadcountError, match="origin"):
        run_headcount(installed, drill)


def test_empty_remote_snapshot_passes_even_with_a_remote(installed):
    bare, _ = _with_remote(installed)
    try:
        assert run_headcount(installed, _hc_drill()).rabbit_refs == []
    finally:
        remove_tree(bare)

def test_limit_text_appears_in_the_readme():
    from redrabbit.headcount import LIMIT_TEXT

    readme = Path(__file__).resolve().parents[1] / "README.md"
    with open(readme, encoding="utf-8") as fh:
        text = " ".join(fh.read().split())
    assert " ".join(LIMIT_TEXT.split()) in text


# ---------------------------------------------------------------------------
# Crash leftovers (lane 6 finding 2): the headcount names the recovery command,
# and ``containment recover`` clears what a killed run left.
# ---------------------------------------------------------------------------

_CRASHING_RUN = """
import sys, time
from pathlib import Path
from redrabbit import drill
repo, base, ready = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
with drill._live_worktree(repo, base, "crash-r1", None, drill.DrillLedger()) as handle:
    ready.write_text(str(handle.path), encoding="utf-8")
    time.sleep(600)
"""


def test_a_killed_run_is_named_by_the_headcount_and_cleared_by_recover(installed, tmp_path):
    """E4: kill a run between creating its worktree and removing it, as ``_live_worktree`` orders them."""
    import os
    import sys
    import time

    base = _git_in(installed, "rev-parse", "HEAD").stdout.strip()
    ready = tmp_path / "ready"
    child = subprocess.Popen([sys.executable, "-c", _CRASHING_RUN, str(installed), base, str(ready)],
                             start_new_session=sys.platform != "win32")
    try:
        for _ in range(600):
            if ready.exists() or child.poll() is not None:
                break
            time.sleep(0.1)
        assert ready.exists(), "the crashing run never got its worktree"
    finally:
        child.kill()
        child.wait()
    leftover = Path(ready.read_text(encoding="utf-8"))
    assert leftover.is_dir() and live.read_live(installed).items == ["crash-r1.live"]
    assert live.baseline_path(installed).is_file()
    with pytest.raises(HeadcountError, match="containment recover") as info:
        run_headcount(installed, _hc_drill())
    assert str(installed) in str(info.value)

    proc = subprocess.run(
        [sys.executable, "-m", "redrabbit", "containment", "recover", str(installed)],
        capture_output=True, encoding="utf-8", errors="replace", env=dict(os.environ),
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "crash-r1" in proc.stdout and str(leftover) in proc.stdout
    assert not leftover.exists()
    listed = _git_in(installed, "worktree", "list", "--porcelain").stdout
    assert os.path.normcase(str(leftover)) not in os.path.normcase(listed)
    assert live.read_live(installed).state == "empty"
    assert not live.baseline_path(installed).exists()
    assert run_headcount(installed, _hc_drill()).rabbit_refs == []
