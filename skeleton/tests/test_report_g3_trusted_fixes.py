"""Round-8 regressions.

The blob reader's git runs in a git dir we write, with only the target's validated object store, so
nothing in the target's config, refs or worktree files reaches it. The default path counts every
config git reads as a root of its own, and refuses a ref table outside the reftable folder.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time

import pytest

from _report_g3 import OPS_PATH, ops_text
from _report_support import git_has_reftable, make_repo, temp_folder
from redrabbit import _guard
from redrabbit.report import gitblob
from test_report_g3_include_fixes import NETWORK_INCLUDE, SLACK, TIMEOUT, _append_config, _capture, _default, \
    _directory_link, _no_git, _timed

IDENTITY = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgSign=false"]


@pytest.fixture
def tmp():
    with temp_folder("rr-g3-trusted-") as path:
        yield path


def _git(cwd, *args):
    done = subprocess.run(["git", *IDENTITY, *args], cwd=str(cwd), capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _dag(repo, width, depth):
    """``a{k}`` includes ``a{k-1}`` ``width`` times; ``config`` includes the top: ``width ** depth`` opens."""
    (repo.path / ".git/z_leaf.cfg").write_text("[ok]\n\tv = 1\n", encoding="ascii", newline="\n")
    for k in range(depth):
        target = "z_leaf.cfg" if k == 0 else f"a{k - 1}.cfg"
        (repo.path / f".git/a{k}.cfg").write_text("[include]\n" + f"\tpath = {target}\n" * width,
                                                  encoding="ascii", newline="\n")
    _append_config(repo, f"\n[include]\n\tpath = a{depth - 1}.cfg\n")


def _shifted_chain(repo):
    """``config`` -> a0 -> ... -> a8, which includes a leaf 5000 times: git reads a8 at depth 9 from ``config``."""
    (repo.path / ".git/z_leaf.cfg").write_text("[ok]\n\tv = 1\n", encoding="ascii", newline="\n")
    for k in range(8):
        (repo.path / f".git/a{k}.cfg").write_text(f"[include]\n\tpath = a{k + 1}.cfg\n", encoding="ascii",
                                                  newline="\n")
    (repo.path / ".git/a8.cfg").write_text("[include]\n" + "\tpath = z_leaf.cfg\n" * 5000, encoding="ascii",
                                           newline="\n")
    _append_config(repo, "\n[include]\n\tpath = a0.cfg\n")


# A config.worktree that names ``config`` first, so the checks read it as an include before git's own
# root read of it (Neon r7 A1a and A1b).
POISONS = {"plain path": ("[z]\n\tpath = config\n", _dag),
           "false includeIf depth shift": ('[includeIf "gitdir:NEVER_MATCHES_XYZ/"]\n\tpath = config\n', None)}


def _poisoned(tmp, poison):
    text, build = POISONS[poison]
    repo = make_repo(tmp / "poisoned", {OPS_PATH: ops_text()})
    if build is None:
        _shifted_chain(repo)
    else:
        build(repo, 20, 5)
    (repo.path / ".git/config.worktree").write_text(text, encoding="ascii", newline="\n")
    return repo


@pytest.mark.parametrize("poison", sorted(POISONS))
def test_a_config_read_first_as_an_include_is_still_counted_as_git_reads_it(tmp, monkeypatch, poison):
    repo = _poisoned(tmp, poison)
    _no_git(monkeypatch)
    outcome, elapsed = _timed(lambda: _default(repo, 30))
    assert isinstance(outcome, _guard.GitRefused), outcome
    assert f"more than {_guard.MAX_GIT_INCLUDES} includes" in outcome.stderr
    assert elapsed <= TIMEOUT + SLACK, f"{elapsed:.2f}s"


def test_a_linked_worktree_config_naming_the_common_config_is_still_counted(tmp, monkeypatch):
    repo = make_repo(tmp / "main", {OPS_PATH: ops_text()})
    worktree = tmp / "wt"
    _git(repo.path, "worktree", "add", "-q", str(worktree), "HEAD")
    _dag(repo, 20, 5)
    (repo.path / ".git/worktrees/wt/config.worktree").write_text("[z]\n\tpath = ../../config\n", encoding="ascii",
                                                                newline="\n")
    _no_git(monkeypatch)
    outcome = _guard.run_git(["cat-file", "-t", repo.base_commit], str(worktree), timeout=30)
    assert isinstance(outcome, _guard.GitRefused) and "includes" in outcome.stderr, outcome


def test_a_submodule_config_named_by_the_root_config_is_still_counted(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    module = repo.path / ".git/modules/sub"
    module.mkdir(parents=True)
    (module / "z.cfg").write_text("[ok]\n\tv = 1\n", encoding="ascii", newline="\n")
    (module / "config").write_text("[include]\n" + "\tpath = z.cfg\n" * 500, encoding="ascii", newline="\n")
    _append_config(repo, "\n[z]\n\tpath = modules/sub/config\n")
    _no_git(monkeypatch)
    outcome = _default(repo, 30)
    assert isinstance(outcome, _guard.GitRefused) and "includes" in outcome.stderr, outcome


@pytest.mark.parametrize("poison", sorted(POISONS))
def test_the_reader_never_reads_the_target_config(tmp, poison):
    repo = _poisoned(tmp, poison)
    outcome, elapsed = _timed(lambda: _capture(repo, 5))
    assert isinstance(outcome, subprocess.CompletedProcess) and not isinstance(outcome, _guard.GitRefused), outcome
    assert outcome.returncode == 0 and outcome.stdout == "commit\n", outcome
    assert elapsed <= TIMEOUT + SLACK, f"{elapsed:.2f}s"
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()


def _child_env(monkeypatch):
    seen = []
    real = subprocess.Popen

    def spy(*args, **kwargs):
        seen.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    return seen


def _under(path, folder):
    path, folder = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    return path == folder or path.startswith(folder + os.sep)


@pytest.mark.parametrize("layout", ["plain", "linked worktree"])
def test_the_reader_runs_git_in_its_own_git_dir_with_only_the_target_objects(tmp, monkeypatch, layout):
    repo = make_repo(tmp / "main", {OPS_PATH: ops_text()})
    root = repo.path
    if layout == "linked worktree":
        root = tmp / "wt"
        _git(repo.path, "worktree", "add", "-q", str(root), "HEAD")
    seen = _child_env(monkeypatch)
    assert gitblob.read_blob(root, repo.base_commit, OPS_PATH) == ops_text()
    assert seen
    for kwargs in seen:
        env = kwargs["env"]
        assert not _under(env["GIT_DIR"], tmp) and not _under(kwargs["cwd"], tmp), (env["GIT_DIR"], kwargs["cwd"])
        assert os.path.normcase(env["GIT_OBJECT_DIRECTORY"]) == os.path.normcase(str(repo.path / ".git" / "objects"))
        assert "GIT_COMMON_DIR" not in env and "GIT_WORK_TREE" not in env


def test_the_reader_reads_through_a_hostile_config(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    marker = tmp / "FSMONITOR_RAN"
    _append_config(repo, f"\n[core]\n\tfsmonitor = cmd /c echo x > {marker.as_posix()}\n\tworktree = C:evil\n"
                         f"\tpager = evil\n{NETWORK_INCLUDE}")
    seen = _child_env(monkeypatch)
    assert _capture(repo, 30).stdout == "commit\n"
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()
    assert seen and all(not _under(kwargs["env"]["GIT_DIR"], tmp) for kwargs in seen)
    assert not marker.exists()


def test_the_object_format_comes_from_the_commit_id_not_the_target_config(tmp):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    _append_config(repo, "\n[core]\n\trepositoryformatversion = 1\n[extensions]\n\tobjectFormat = sha256\n")
    assert _capture(repo, 30).stdout == "commit\n"
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()


def test_a_sha256_repository_reads_through_its_own_object_format(tmp):
    path = tmp / "s256"
    _git(tmp, "init", "-q", "--object-format=sha256", str(path))
    (path / OPS_PATH).parent.mkdir(parents=True, exist_ok=True)
    (path / OPS_PATH).write_text(ops_text(), encoding="utf-8", newline="")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "one")
    commit = _git(path, "rev-parse", "HEAD")
    assert len(commit) == 64
    assert gitblob.read_blob(path, commit, OPS_PATH) == ops_text()


def test_a_tree_entry_of_another_object_format_is_not_read(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    reader = gitblob.BlobReader(repo.path, repo.base_commit)
    assert reader.commit == repo.base_commit
    real = _guard.run_git
    later = []

    def wide(args, *rest, **kwargs):
        if args[0] != "ls-tree":
            later.append(args)
        done = real(args, *rest, **kwargs)
        if args[0] == "ls-tree" and done.returncode == 0:
            mode, kind, rest_line = done.stdout.split(" ", 2)
            oid, tail = rest_line.split("\t", 1)
            done.stdout = f"{mode} {kind} {oid + 'a' * 24}\t{tail}"
        return done

    monkeypatch.setattr(_guard, "run_git", wide)
    assert reader(OPS_PATH) is None
    assert later == [], later


def test_a_missing_object_fails_fast_with_no_fetch(tmp):
    origin = make_repo(tmp / "origin", {OPS_PATH: "ONLY_IN_ORIGIN\n"})
    origin_only = _git(origin.path, "rev-parse", f"HEAD:{OPS_PATH}")
    repo = make_repo(tmp / "target", {OPS_PATH: ops_text()})
    _git(repo.path, "repack", "-adq")
    pack = next((repo.path / ".git/objects/pack").glob("*.pack"))
    pack.with_suffix(".promisor").write_bytes(b"")
    _append_config(repo, f"\n[core]\n\trepositoryformatversion = 1\n[extensions]\n\tpartialClone = origin\n"
                         f"[remote \"origin\"]\n\turl = {origin.path.as_posix()}\n\tpromisor = true\n")
    before = sorted(p.name for p in (origin.path / ".git/objects").rglob("*"))
    outcome, elapsed = _timed(lambda: _guard.run_git(["cat-file", "-t", origin_only], str(repo.path), timeout=30,
                                                     max_output_bytes=gitblob.MAX_METADATA_BYTES))
    assert outcome.returncode != 0 and outcome.stdout == "", outcome
    assert elapsed <= TIMEOUT + SLACK, f"{elapsed:.2f}s"
    assert not list((repo.path / ".git/objects").rglob(origin_only[2:]))
    assert sorted(p.name for p in (origin.path / ".git/objects").rglob("*")) == before


def test_the_reader_never_asks_git_for_the_top_level(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    shapes = []
    real = _guard.run_git

    def spy(args, *rest, **kwargs):
        shapes.append(args[:2])
        return real(args, *rest, **kwargs)

    monkeypatch.setattr(_guard, "run_git", spy)
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()
    assert ["rev-parse", "--show-toplevel"] not in shapes, shapes
    with pytest.raises(ValueError, match="full-id object queries"):
        real(["rev-parse", "--show-toplevel"], str(repo.path), timeout=30, max_output_bytes=gitblob.MAX_METADATA_BYTES)


def test_the_reader_does_not_run_its_own_checks_past_its_deadline(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    real = _guard.reaches_network

    def slow(path):
        if _under(path, tmp):
            time.sleep(TIMEOUT + 0.1)
        return real(path)

    monkeypatch.setattr(gitblob, "TIMEOUT_SECONDS", TIMEOUT)
    monkeypatch.setattr(_guard, "reaches_network", slow)
    reader, elapsed = _timed(lambda: gitblob.BlobReader(repo.path, repo.base_commit))
    assert reader.commit is None
    assert elapsed <= TIMEOUT + SLACK, f"{elapsed:.2f}s"


def _reftable_repo(tmp, name="rt"):
    path = tmp / name
    _git(tmp, "init", "-q", "--ref-format=reftable", "-b", "main", str(path))
    (path / OPS_PATH).parent.mkdir(parents=True, exist_ok=True)
    (path / OPS_PATH).write_text(ops_text(), encoding="utf-8", newline="")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "one")
    return path, _git(path, "rev-parse", "HEAD")


def _tables_outside(tmp, path, via):
    """Move every ref table of ``path`` out of the repository and point ``tables.list`` at one of them."""
    tables = path / ".git/reftable"
    outside = tmp / "outside"
    outside.mkdir()
    names = [p.name for p in tables.iterdir() if p.name != "tables.list"]
    for name in names:
        shutil.move(str(tables / name), str(outside / name))
    if via == "junction":
        _directory_link(path / "junc", outside)
        entry = f"../../junc/{names[-1]}"
    else:
        entry = f"../../../outside/{names[-1]}"
    (tables / "tables.list").write_text(entry + "\n", encoding="ascii", newline="\n")


@pytest.mark.skipif(not git_has_reftable(), reason="reftable needs git 2.45+")
@pytest.mark.parametrize("via", ["parent folders", "junction"])
def test_a_ref_table_outside_the_reftable_folder_is_refused_on_the_default_path(tmp, monkeypatch, via):
    path, _head = _reftable_repo(tmp)
    _tables_outside(tmp, path, via)
    _no_git(monkeypatch)
    outcome = _guard.run_git(["for-each-ref"], str(path), timeout=30)
    assert isinstance(outcome, _guard.GitRefused), outcome
    assert "tables.list" in outcome.stderr


@pytest.mark.skipif(not git_has_reftable(), reason="reftable needs git 2.45+")
def test_a_linked_worktree_ref_table_outside_its_folder_is_refused_on_the_default_path(tmp, monkeypatch):
    path, head = _reftable_repo(tmp)
    worktree = tmp / "wt"
    _git(path, "worktree", "add", "-q", str(worktree), head)
    (path / ".git/worktrees/wt/reftable/tables.list").write_text("../../../../../outside.ref\n", encoding="ascii",
                                                                newline="\n")
    _no_git(monkeypatch)
    outcome = _guard.run_git(["for-each-ref"], str(worktree), timeout=30)
    assert isinstance(outcome, _guard.GitRefused) and "tables.list" in outcome.stderr, outcome


@pytest.mark.skipif(not git_has_reftable(), reason="reftable needs git 2.45+")
def test_a_genuine_reftable_repository_and_its_worktree_stay_readable(tmp):
    path, head = _reftable_repo(tmp)
    worktree = tmp / "wt"
    _git(path, "worktree", "add", "-q", str(worktree), head)
    for root in (path, worktree):
        listed = _guard.run_git(["for-each-ref", "--format=%(objectname)"], str(root), timeout=30)
        assert listed.returncode == 0 and head in listed.stdout, listed
        assert gitblob.read_blob(root, head, OPS_PATH) == ops_text()


@pytest.mark.skipif(not git_has_reftable(), reason="reftable needs git 2.45+")
def test_the_reader_is_no_oracle_for_ref_tables_outside_the_repository(tmp):
    """``includeIf onbranch`` would flip on a ref read from outside; the reader reads neither."""
    path, head = _reftable_repo(tmp)
    (path / ".git/onbranch_hit.cfg").write_text("[broken\n", encoding="ascii", newline="\n")
    with (path / ".git/config").open("a", encoding="ascii", newline="\n") as handle:
        handle.write('\n[includeIf "onbranch:main"]\n\tpath = onbranch_hit.cfg\n')
    inside = _guard.run_git(["cat-file", "-t", head], str(path), timeout=30, max_output_bytes=gitblob.MAX_METADATA_BYTES)
    _tables_outside(tmp, path, "parent folders")
    outside = _guard.run_git(["cat-file", "-t", head], str(path), timeout=30, max_output_bytes=gitblob.MAX_METADATA_BYTES)
    assert inside.stdout == outside.stdout == "commit\n", (inside, outside)
