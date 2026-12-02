"""Tests for ``redrabbit.hardener.forbidden``: the strip, the hiding and the leak scan (tasks 3.1, 3.2).

Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.9, 6.11, 19.4, 22.8.

Real temporary repositories under the system temp folder, real ``drill.live_worktree`` worktrees, no git
mock. No test starts kiro-cli. Hypothesis tests that run git use ``max_examples=10, deadline=None``.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import _harden_world as world
from _harden_world import SAMPLE_FILES, git, make_repo, stand_in_is_test_path, tree_files
from redrabbit import agents, drill
from redrabbit.hardener import attempt as A
from redrabbit.hardener import forbidden
from redrabbit.hardener.forbidden import Material

REAL = settings(max_examples=10, deadline=None)
ALL_ROLES = ("agent", "apply-check", "base", "escape", "fresh", "collateral")
WITNESS = ".kiro/red-rabbit/witnesses/test_w1.py"
KEPT = {"app.py", "tests/test_app.py", "pytest.ini", "README.md"}
FORBIDDEN_IN_SAMPLE = {
    WITNESS, ".kiro/red-rabbit/v2/plan.json", ".kiro/hooks/repo-hook.json", "drill-record.json",
    "rabbits.json", "patches/r1.diff",
}


def _material() -> Material:
    digests = frozenset(hashlib.sha256(SAMPLE_FILES[p]).hexdigest() for p in FORBIDDEN_IN_SAMPLE)
    return Material(digests=digests, needles=(), extra_paths=())


@pytest.fixture
def sample():
    repo, base = world.make_sample_repo()
    try:
        yield repo, base
    finally:
        world.drop_repo(repo)


def _prepare(repo: Path, base: str, role: str, material: Material | None = None, patch: str | None = None):
    """Prepare a worktree of ``role`` and return ``(facts, files on disk, git status -z bytes, check)``.

    ``check`` is the outcome of the unchanged ``agents._check_clean_tree`` (agent role only): ``""`` when it
    passes, else its message.
    """
    ledger = drill.DrillLedger()
    with drill.live_worktree(repo, base, f"t-{role}", patch, ledger) as handle:
        facts = forbidden.prepare_worktree(handle, role, material or _material())
        files = set(tree_files(handle.path))
        status = git(handle.path, "status", "--porcelain=v1", "-z", "--untracked-files=all", check=False).stdout
        check = None
        if role == "agent":
            try:
                agents._check_clean_tree(handle.path, base)
                check = ""
            except ValueError as exc:
                check = str(exc)
        return facts, files, status, check


# --- the pure rule ----------------------------------------------------------------------------

def test_forbidden_paths_follow_the_rule_with_casefold_and_backslashes():
    tracked = [
        ".kiro/red-rabbit/anything.txt", ".KIRO/Hooks/x.json", ".kiro/hooks", "a/Drill-Record.JSON",
        "a/rabbits.json", "docs/promise-map.html", "x/y.DIFF", "tests/witnesses/test_a.py",
        "src/Rejected/m.py", "controls\\x.py", "ok/app.py", "ok/witnesses_not.py", "out/p1/note.txt",
    ]
    got = forbidden.forbidden_paths(tracked, ["out/p1", "./"])
    assert got == [
        ".kiro/red-rabbit/anything.txt", ".KIRO/Hooks/x.json", "a/Drill-Record.JSON", "a/rabbits.json",
        "docs/promise-map.html", "x/y.DIFF", "tests/witnesses/test_a.py", "src/Rejected/m.py", "controls\\x.py",
        "out/p1/note.txt"]


@settings(max_examples=100, deadline=None)
@given(st.lists(st.text(alphabet="abcWwRr./-_ DIFfKkiohsd", min_size=1, max_size=24), max_size=12),
       st.lists(st.sampled_from(["out", "rec.json", "a/b", ""]), max_size=3))
def test_forbidden_paths_is_pure_total_idempotent_and_a_subset(tracked, extra):
    # Feature: hardener, Property 6: no witness, rabbit patch or planter file is ever inside the hardener's worktree
    first = forbidden.forbidden_paths(tracked, extra)
    assert first == forbidden.forbidden_paths(tracked, extra)
    assert set(first) <= set(tracked)
    assert len(first) == len(set(first))
    assert forbidden.forbidden_paths(first, extra) == first


def test_the_pinned_names_of_attempt_py_equal_the_names_of_forbidden_py():
    assert A.FORBIDDEN_FILE_NAMES == forbidden.FORBIDDEN_FILE_NAMES
    assert A.FORBIDDEN_DIR_NAMES == forbidden.FORBIDDEN_DIR_NAMES
    assert A.FORBIDDEN_TREES == forbidden.FORBIDDEN_TREES


def test_the_two_fixed_isolation_notes_differ_by_role():
    assert forbidden.isolation_notes("agent") == forbidden.AGENT_NOTES
    for role in ALL_ROLES[1:]:
        assert forbidden.isolation_notes(role) == forbidden.OTHER_NOTES
    assert "kiro-cli 3.5.0 (22 Nov 2026)" in forbidden.AGENT_NOTES
    assert "skip-worktree" in forbidden.AGENT_NOTES and "leak scan" in forbidden.AGENT_NOTES


# --- prepare_worktree in every role --------------------------------------------------------------

@pytest.mark.parametrize("role", ALL_ROLES)
def test_prepare_worktree_strips_every_role_and_keeps_the_spec_source_and_tests(sample, role):
    repo, base = sample
    facts, files, status, clean = _prepare(repo, base, role)
    assert facts.fault == "" and facts.leak_scan == "clean" and facts.role == role
    assert files == KEPT
    assert facts.deleted_count == len(FORBIDDEN_IN_SAMPLE)
    assert set(facts.deleted_paths) == FORBIDDEN_IN_SAMPLE
    assert facts.isolation_notes == forbidden.isolation_notes(role)
    if role == "agent":
        assert status == "" and clean == ""  # skip-worktree, and agents._check_clean_tree passes
        assert set(facts.hidden_all) == FORBIDDEN_IN_SAMPLE and facts.hidden_count == len(FORBIDDEN_IN_SAMPLE)
    else:
        assert facts.hidden_count == 0  # nothing is hidden outside the agent role
        assert status != ""  # the deleted tracked files show as deleted: only the agent role hides them


def test_a_patch_that_creates_forbidden_names_is_stripped_in_a_proof_worktree(sample):
    repo, base = sample
    patch = (
        "diff --git a/planter-record.json b/planter-record.json\nnew file mode 100644\nindex 0000000..e69de29\n"
        "diff --git a/tests/witnesses/test_hidden.py b/tests/witnesses/test_hidden.py\nnew file mode 100644\n"
        "--- /dev/null\n+++ b/tests/witnesses/test_hidden.py\n@@ -0,0 +1 @@\n+def test_x(): pass\n")
    facts, files, _status, _clean = _prepare(repo, base, "escape", patch=patch)
    assert facts.fault == ""
    assert "planter-record.json" in facts.deleted_paths and "tests/witnesses/test_hidden.py" in facts.deleted_paths
    assert files == KEPT


def test_nothing_is_copied_or_linked_into_a_worktree(sample):
    repo, base = sample
    ledger = drill.DrillLedger()
    with drill.live_worktree(repo, base, "t-copy", None, ledger) as handle:
        before = tree_files(handle.path)
        forbidden.prepare_worktree(handle, "base", _material())
        after = tree_files(handle.path)
        assert after <= before  # the strip only removes
        for current, dirs, names in os.walk(handle.path):
            for name in [*dirs, *names]:
                path = Path(current) / name
                if path.name != ".git":
                    assert not path.is_symlink()


# --- the leak scan ------------------------------------------------------------------------------

def test_a_file_equal_to_a_witness_is_a_leak_and_names_the_first_path(sample):
    repo, base = sample
    patch = world.make_diff(repo, {"docs/copy.txt": SAMPLE_FILES[WITNESS]})
    facts, _files, _status, _clean = _prepare(repo, base, "base", patch=patch)
    assert facts.fault == "forbidden material on disk: docs/copy.txt"
    assert facts.leak_scan == "docs/copy.txt"


def test_a_long_needle_in_a_file_is_a_leak_and_a_short_needle_matches_only_a_whole_file(sample):
    repo, base = sample
    long_text = "the rabbit changes VALUE from one to two"
    material = Material(digests=frozenset(), needles=(long_text, "VALUE"), extra_paths=())
    patch = world.make_diff(repo, {"docs/n.txt": f"notes: {long_text}.\n", "docs/short.txt": "x VALUE y\n"})
    facts, _f, _s, _c = _prepare(repo, base, "escape", material, patch)
    assert facts.fault == "forbidden material on disk: docs/n.txt"
    only_short = world.make_diff(repo, {"docs/short.txt": "x VALUE y\n"})
    facts, _f, _s, _c = _prepare(repo, base, "escape", material, only_short)
    assert facts.fault == ""  # "VALUE" is under 20 characters and the file is not equal to it
    whole = world.make_diff(repo, {"docs/short.txt": "VALUE\n"})
    facts, _f, _s, _c = _prepare(repo, base, "escape", material, whole)
    assert facts.fault == "forbidden material on disk: docs/short.txt"


def test_leak_scan_counts_large_files_and_never_follows_a_link(tmp_path):
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * (forbidden.MAX_DIGEST_BYTES + 1))
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("the rabbit changes VALUE from one to two", encoding="utf-8")
    root = tmp_path / "tree"
    root.mkdir()
    (root / "big.bin").write_bytes(big.read_bytes())
    try:
        os.symlink(outside, root / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available")
    result = forbidden.leak_scan(root, Material(needles=("the rabbit changes VALUE from one to two",)))
    assert result.clean and result.skipped_large == 1 and result.first is None


def test_the_top_level_git_entry_is_skipped_by_the_leak_scan(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "rabbits.json").write_text("x", encoding="utf-8")
    assert forbidden.leak_scan(tmp_path, Material()).clean


# --- a strip fault ------------------------------------------------------------------------------

def test_a_strip_fault_in_a_proof_role_reads_forbidden_material_on_disk(sample, monkeypatch):
    repo, base = sample

    def refuse(path):
        raise PermissionError("denied")

    monkeypatch.setattr(forbidden, "_remove_file", refuse)
    facts, _files, _status, _clean = _prepare(repo, base, "collateral")
    assert facts.fault.startswith("forbidden material on disk: ")
    assert facts.leak_scan.startswith("not run")


def test_a_status_that_is_not_empty_after_the_strip_is_a_setup_fault_of_the_agent(sample, monkeypatch):
    repo, base = sample
    monkeypatch.setattr(forbidden, "hide_deleted", lambda worktree, paths: None)
    facts, _files, _status, _clean = _prepare(repo, base, "agent")
    assert facts.fault.startswith("worktree not clean after the strip: ")


def test_the_agent_check_is_the_unchanged_engine_check_and_agents_py_is_not_edited():
    text = (Path(agents.__file__)).read_text(encoding="utf-8")
    assert "def _check_clean_tree(worktree: Path, base_commit: str)" in text
    assert "skip" not in text.split("def _check_clean_tree", 1)[1].split("_CREATE_NO_WINDOW", 1)[0].lower()


def test_an_unknown_role_is_refused(sample):
    repo, base = sample
    with drill.live_worktree(repo, base, "t-role", None, drill.DrillLedger()) as handle:
        with pytest.raises(ValueError):
            forbidden.prepare_worktree(handle, "witness", Material())


# --- the recreated hidden path ------------------------------------------------------------------

def test_a_hidden_path_that_the_agent_recreates_is_refused_by_the_attempt_check(sample):
    repo, base = sample
    ledger = drill.DrillLedger()
    with drill.live_worktree(repo, base, "t-recreate", None, ledger) as handle:
        facts = forbidden.prepare_worktree(handle, "agent", _material())
        assert facts.fault == ""
        target = Path(handle.path) / WITNESS
        assert not target.exists()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("recreated\n", encoding="utf-8")
        status = git(handle.path, "status", "--porcelain=v1", "-z", "--untracked-files=all", check=False).stdout
        assert WITNESS not in status  # the blind spot: git status does not show it
        from redrabbit.hardener import session

        attempt = session._read_attempt(Path(handle.path), b"", facts.hidden_all, frozenset())
    assert [(e.code, e.path) for e in attempt.entries] == [("H", WITNESS)]
    base_facts = A.BaseFacts("tests", frozenset(), frozenset(), base_py={})
    verdict = A.check_attempt(attempt, base_facts, stand_in_is_test_path)
    assert not verdict.accepted and verdict.reason == f"recreated a deleted path: {WITNESS}"


# --- Property 6, with real repositories ----------------------------------------------------------

_NAMES = st.sampled_from(["drill-record.json", "Drill-Record.json", "planter-record.json", "harden-record.json",
                          "rabbits.json", "promise-map.txt", "promise-map.html", "r1.diff", "R2.DIFF"])
_DIRS = st.sampled_from(["a", "docs/b", "tests", "pkg/sub"])
_TREES = st.sampled_from([".kiro/red-rabbit/x.txt", ".kiro/red-rabbit/v2/y.json", ".kiro/hooks/h.json",
                          "pkg/witnesses/w.py", "rejected/r.py", "pkg/controls/c.py", "Witnesses2/ok.py"])
_ORDINARY = st.sampled_from(["lib/util.py", "docs/guide.md", "tests/test_more.py", "pkg/mod.py", "notes.txt"])


@REAL
@given(names=st.lists(st.tuples(_DIRS, _NAMES), max_size=4, unique_by=lambda t: (t[0] + "/" + t[1]).casefold()),
       trees=st.lists(_TREES, max_size=3, unique_by=str.casefold),
       ordinary=st.lists(_ORDINARY, max_size=3, unique=True),
       role=st.sampled_from(ALL_ROLES))
def test_property_6_no_forbidden_file_is_on_the_disk_after_prepare_and_the_rest_stays(names, trees, ordinary, role):
    # Feature: hardener, Property 6: No witness, rabbit patch or planter file is ever inside the hardener's worktree
    files = dict(SAMPLE_FILES)
    for folder, name in names:
        path = f"{folder}/{name}".lstrip("/")
        files[path] = b"material " + path.encode("utf-8") + b"\n"
    for path in trees:
        files[path] = b"tree " + path.encode("utf-8") + b"\n"
    for path in ordinary:
        files[path] = b"ordinary " + path.encode("utf-8") + b"\n"
    repo, base = world.make_sample_repo(files)
    try:
        material = Material(digests=frozenset(), needles=(), extra_paths=())
        facts, on_disk, status, clean = _prepare(repo, base, role, material)
        assert facts.fault == "" and facts.leak_scan == "clean"
        assert forbidden.forbidden_paths(sorted(on_disk), []) == []
        assert {p for p in files if p not in set(forbidden.forbidden_paths(list(files), []))} == on_disk
        assert set(facts.deleted_all) == set(forbidden.forbidden_paths(list(files), []))
        if role == "agent":
            assert status == "" and clean == ""
    finally:
        world.drop_repo(repo)


def test_the_helpers_use_the_system_temp_folder_and_never_onedrive(sample):
    repo, _base = sample
    assert "onedrive" not in str(repo).casefold()
    assert Path(tempfile.gettempdir()) in repo.parents or repo.parent == Path(tempfile.gettempdir())
    assert subprocess is not None


# --- the strip never deletes through a linked ancestor (review blocker 1) -----------------------
#
# A patch can delete a tracked file and replace its parent folder with a symbolic link (a junction
# on Windows) to an outside folder. The candidates come from the stale git index, so a "tracked"
# path then reaches outside the worktree. `delete_forbidden` must refuse the whole strip, failing
# closed, before any unlink or chmod, and never follow the link to delete the outside file.

OUTSIDE_BYTES = b"outside victim: must survive the strip\n"


def _assert_under_private_temp(path: Path) -> None:
    temp = Path(tempfile.gettempdir())
    assert "onedrive" not in str(path).casefold()
    assert temp == path or temp in path.parents


def _make_junction(link: Path, target: Path) -> None:
    """A Windows directory junction ``link`` -> ``target`` (mklink /J needs no privilege)."""
    _assert_under_private_temp(link)
    proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                          capture_output=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        pytest.skip(f"mklink /J unavailable: {(proc.stderr or proc.stdout).strip()}")
    assert os.path.isjunction(link)


def test_the_strip_refuses_a_candidate_under_a_junctioned_ancestor(tmp_path):
    # Feature: hardener, Property 6: no witness, rabbit patch or planter file is ever inside the hardener's worktree
    if os.name != "nt":
        pytest.skip("junctions are a Windows feature")
    _assert_under_private_temp(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "victim").write_bytes(OUTSIDE_BYTES)
    root = tmp_path / "tree"
    (root / "keep").mkdir(parents=True)
    (root / "keep" / "real.txt").write_bytes(b"ok\n")
    junction = root / "witnesses"
    _make_junction(junction, outside)
    try:
        # the attack is live: the "tracked" path is reachable through the junction
        assert os.path.exists(root / "witnesses" / "victim")
        tracked = ["keep/real.txt", "witnesses/victim"]  # the stale index still lists the deleted path
        with pytest.raises(forbidden.ForbiddenError) as excinfo:
            forbidden.delete_forbidden(root, tracked, [])
        assert excinfo.value.path == "witnesses/victim"
        assert "junction" in str(excinfo.value) or "reparse" in str(excinfo.value) or "link" in str(excinfo.value)
    finally:
        os.rmdir(junction)  # remove the link only; never the target
    assert (outside / "victim").read_bytes() == OUTSIDE_BYTES  # the outside file survived


def test_prepare_worktree_refuses_a_junctioned_ancestor_from_the_real_index(tmp_path):
    # Feature: hardener, Property 6 — end to end: the stale git index feeds prepare_worktree (Req 6.3, 22.8).
    if os.name != "nt":
        pytest.skip("junctions are a Windows feature")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "victim.py").write_bytes(OUTSIDE_BYTES)
    repo, _base = make_repo({"app.py": b"VALUE = 1\n", "witnesses/victim.py": b"the witness\n"})
    junction = repo / "witnesses"
    try:
        # the patch removed the tracked file and its folder, then swapped the folder for a junction
        import shutil as _sh

        _sh.rmtree(junction)
        _make_junction(junction, outside)
        assert "witnesses/victim.py" in forbidden.tracked_paths(repo)  # the index is still stale
        facts = forbidden.prepare_worktree(repo, "base", Material())
        assert facts.fault == "forbidden material on disk: witnesses/victim.py"
        assert facts.leak_scan.startswith("not run")
    finally:
        os.rmdir(junction)
        world.drop_repo(repo)
    assert (outside / "victim.py").read_bytes() == OUTSIDE_BYTES  # the outside file survived


def test_the_strip_refuses_a_candidate_under_a_symlinked_ancestor(tmp_path):
    # Feature: hardener, Property 6 — the POSIX symbolic-link form of the escape. Runs in WSL on Windows.
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "victim").write_bytes(OUTSIDE_BYTES)
    root = tmp_path / "tree"
    (root / "keep").mkdir(parents=True)
    (root / "keep" / "real.txt").write_bytes(b"ok\n")
    try:
        os.symlink(outside, root / "witnesses", target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symbolic links are not available: {exc}")
    assert (root / "witnesses").is_symlink()
    assert os.path.exists(root / "witnesses" / "victim")  # the attack is live through the link
    tracked = ["keep/real.txt", "witnesses/victim"]  # the stale index still lists the deleted path
    with pytest.raises(forbidden.ForbiddenError) as excinfo:
        forbidden.delete_forbidden(root, tracked, [])
    assert excinfo.value.path == "witnesses/victim"
    assert (outside / "victim").read_bytes() == OUTSIDE_BYTES  # the outside file survived


def test_prepare_worktree_refuses_a_symlinked_ancestor_from_the_real_index(tmp_path):
    # Feature: hardener, Property 6 — POSIX end to end through the stale git index. Runs in WSL on Windows.
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "victim.py").write_bytes(OUTSIDE_BYTES)
    repo, _base = make_repo({"app.py": b"VALUE = 1\n", "witnesses/victim.py": b"the witness\n"})
    import shutil as _sh

    try:
        _sh.rmtree(repo / "witnesses")
        try:
            os.symlink(outside, repo / "witnesses", target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            pytest.skip(f"symbolic links are not available: {exc}")
        assert "witnesses/victim.py" in forbidden.tracked_paths(repo)
        facts = forbidden.prepare_worktree(repo, "base", Material())
        assert facts.fault == "forbidden material on disk: witnesses/victim.py"
        assert facts.leak_scan.startswith("not run")
    finally:
        world.drop_repo(repo)
    assert (outside / "victim.py").read_bytes() == OUTSIDE_BYTES  # the outside file survived


# --- B1: fail closed on a path that cannot be listed, stat-ed or read -----------------------------

def _long_witness(base: Path) -> tuple[Path, str]:
    """Create ``pkg/<4 folders of 50 chars>/witnesses/victim_witness.py`` (over 260 characters) under
    ``base`` with the extended-length prefix, which works with or without LongPathsEnabled."""
    rel = "/".join(["pkg", *[chr(97 + i) * 50 for i in range(4)], "witnesses", "victim_witness.py"])
    full = os.path.abspath(str(base)) + os.sep + rel.replace("/", os.sep)
    assert len(full) >= 260
    ext = "\\\\?\\" if os.name == "nt" else ""
    os.makedirs(ext + os.path.dirname(full))
    with open(ext + full, "wb") as fh:
        fh.write(b"def test_witness():\n    assert False\n")
    return Path(full), rel


def _drop_long(base: Path) -> None:
    import shutil as _sh

    _sh.rmtree(("\\\\?\\" if os.name == "nt" else "") + os.path.abspath(str(base)), ignore_errors=True)


@pytest.mark.skipif(os.name != "nt", reason="the 260-character limit is a Windows rule")
def test_a_path_of_260_characters_is_refused_by_the_strip_and_the_scan_never_reported_clean(tmp_path):
    # Reviewer's B1 reproduction: the witness is 309 characters deep; the old code listed nothing, said
    # "deleted" for nothing and "clean" for a disk that still held the witness.
    root = tmp_path / "tree"
    root.mkdir()
    full, rel = _long_witness(root)
    try:
        with pytest.raises(forbidden.UnseenPathError):
            forbidden.delete_forbidden(root, [rel], [])
        with pytest.raises(forbidden.UnseenPathError):
            forbidden.leak_scan(root, Material())
        with pytest.raises(forbidden.UnseenPathError):
            forbidden.delete_forbidden(root, [], [])  # an untracked long file too
        repo, _base = make_repo({"app.py": b"VALUE = 1\n"})
        try:
            for role in ("base", "agent"):
                dest = repo / "sub"
                dest.mkdir(exist_ok=True)
                long_full, _r = _long_witness(dest)
                facts = forbidden.prepare_worktree(repo, role, Material())
                assert facts.fault.startswith("cannot check the worktree: ")
                assert facts.leak_scan.startswith("not run")
                assert facts.deleted_count == 0
                assert os.path.exists("\\\\?\\" + str(long_full))  # nothing was claimed deleted
                _drop_long(dest)
                _sh_rm(dest)
        finally:
            world.drop_repo(repo)
    finally:
        _drop_long(root)


def _sh_rm(path: Path) -> None:
    try:
        os.rmdir(path)
    except OSError:
        pass


def test_a_folder_that_cannot_be_listed_is_refused_not_skipped(tmp_path, monkeypatch):
    root = tmp_path / "tree"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "rabbits.json").write_bytes(b"{}")
    real = os.scandir

    def deny(path="."):
        if os.path.basename(str(path)) == "sub":
            raise PermissionError(13, "denied")
        return real(path)

    monkeypatch.setattr(forbidden.os, "scandir", deny)
    with pytest.raises(forbidden.UnseenPathError) as excinfo:
        forbidden.delete_forbidden(root, ["sub/rabbits.json"], [])
    assert excinfo.value.path == "sub"
    with pytest.raises(forbidden.UnseenPathError):
        forbidden.leak_scan(root, Material())
    assert (root / "sub" / "rabbits.json").exists()


def test_an_entry_that_cannot_be_stat_ed_or_a_file_that_cannot_be_read_is_refused(tmp_path, monkeypatch):
    root = tmp_path / "tree"
    root.mkdir()
    (root / "a.txt").write_bytes(b"hello\n")
    real_read = Path.read_bytes

    def deny_read(self):
        if self.name == "a.txt":
            raise PermissionError(13, "denied")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", deny_read)
    with pytest.raises(forbidden.UnseenPathError) as excinfo:
        forbidden.leak_scan(root, Material())
    assert excinfo.value.path == "a.txt"
    monkeypatch.undo()

    real_scandir = os.scandir

    class _Entry:
        def __init__(self, inner):
            self._inner, self.name, self.path = inner, inner.name, inner.path

        def stat(self, follow_symlinks=True):
            raise OSError(5, "io error")

    class _Scan:
        def __init__(self, path):
            self._it = real_scandir(path)

        def __enter__(self):
            return [_Entry(e) for e in self._it]

        def __exit__(self, *exc):
            self._it.close()

    monkeypatch.setattr(forbidden.os, "scandir", lambda path=".": _Scan(path))
    with pytest.raises(forbidden.UnseenPathError) as excinfo:
        forbidden.leak_scan(root, Material())
    assert excinfo.value.path == "a.txt"


def test_prepare_worktree_reports_an_unseen_path_as_a_refusal_in_every_role(monkeypatch):
    repo, _base = make_repo({"app.py": b"VALUE = 1\n"})
    real = os.scandir

    def deny(path="."):
        if os.path.basename(str(path)) == os.path.basename(str(repo)):
            raise PermissionError(13, "denied")
        return real(path)

    try:
        monkeypatch.setattr(forbidden.os, "scandir", deny)
        for role in ("agent", "base"):
            facts = forbidden.prepare_worktree(repo, role, Material())
            assert facts.fault.startswith("cannot check the worktree: cannot list .")
            assert facts.leak_scan == "not run: unseen path"
            assert facts.deleted_count == 0
    finally:
        monkeypatch.undo()
        world.drop_repo(repo)


def test_a_long_path_that_the_os_reports_as_absent_is_never_a_clean_scan_or_a_deleted_witness(tmp_path, monkeypatch):
    # The reviewer's B1 symptom on any machine: with LongPathsEnabled=0 listing a deep folder raises
    # FileNotFoundError (WinError 3). Simulated here so the test fails on the old code everywhere.
    root = tmp_path / "tree"
    root.mkdir()
    full, rel = _long_witness(root)
    real_scandir, real_lstat = os.scandir, os.lstat

    def scandir(path="."):
        if len(os.path.abspath(str(path))) >= 256 - 40:
            raise FileNotFoundError(3, "The system cannot find the path specified")
        return real_scandir(path)

    def lstat(path, *a, **k):
        if len(os.path.abspath(str(path))) >= 256 - 40:
            raise FileNotFoundError(3, "The system cannot find the path specified")
        return real_lstat(path, *a, **k)

    monkeypatch.setattr(forbidden.os, "scandir", scandir)
    monkeypatch.setattr(forbidden.os, "lstat", lstat)
    with pytest.raises(forbidden.UnseenPathError):
        forbidden.leak_scan(root, Material())
    with pytest.raises(forbidden.UnseenPathError):
        forbidden.delete_forbidden(root, [rel], [])  # tracked: must not count as deleted
    monkeypatch.undo()
    try:
        assert os.path.exists(("\\\\?\\" if os.name == "nt" else "") + str(full))
    finally:
        _drop_long(root)

def _emoji_witness(root: Path) -> tuple[Path, str]:
    """A tracked-looking ``rabbits.json`` under an emoji folder: under 260 characters, 260 or more UTF-16 units."""
    k = 1
    while True:
        folder = "\U0001F407" * k
        full = root / folder / "rabbits.json"
        if len(str(full).encode("utf-16-le")) // 2 >= 262:
            break
        k += 1
    assert len(str(full)) < 260 and len(folder) < 128
    os.makedirs("\\\\?\\" + str(full.parent))
    with open("\\\\?\\" + str(full), "wb") as fh:
        fh.write(b"{}")
    return full, f"{folder}/rabbits.json"


@pytest.mark.skipif(os.name != "nt", reason="the UTF-16 unit count is the Windows path rule")
def test_an_emoji_path_under_260_characters_but_over_260_utf16_units_is_refused_not_counted_deleted(tmp_path):
    # Review of run 6: 164 characters / 261 units; the base role reported the file deleted while it was on disk.
    root = tmp_path / "tree"
    root.mkdir()
    full, rel = _emoji_witness(root)
    try:
        assert len(str(full)) < 260 <= len(str(full).encode("utf-16-le")) // 2
        with pytest.raises(forbidden.UnseenPathError):
            forbidden.delete_forbidden(root, [rel], [rel])
        with pytest.raises(forbidden.UnseenPathError):
            forbidden.delete_forbidden(root, [], [])
        with pytest.raises(forbidden.UnseenPathError):
            forbidden.leak_scan(root, Material())
        assert os.path.exists("\\\\?\\" + str(full))
    finally:
        shutil.rmtree("\\\\?\\" + str(root), ignore_errors=True)


def test_a_listed_path_that_lstat_cannot_find_is_refused_not_counted_deleted(tmp_path, monkeypatch):
    root = tmp_path / "tree"
    root.mkdir()
    (root / "rabbits.json").write_bytes(b"{}")
    real = os.lstat

    def missing(path, *a, **k):
        if os.path.basename(str(path)) == "rabbits.json":
            raise FileNotFoundError(3, "path not found")
        return real(path, *a, **k)

    monkeypatch.setattr(forbidden.os, "lstat", missing)
    with pytest.raises(forbidden.UnseenPathError):
        forbidden.delete_forbidden(root, ["rabbits.json"], ["rabbits.json"])
    assert (root / "rabbits.json").exists()


def _case_insensitive(tmp_path) -> bool:
    probe = tmp_path / "CaseProbe.txt"
    probe.write_bytes(b"x")
    try:
        return (tmp_path / "caseprobe.txt").exists()
    finally:
        probe.unlink()


def test_a_case_mismatch_between_index_and_disk_reports_one_deletion_and_no_fault(tmp_path):
    if not _case_insensitive(tmp_path):
        pytest.skip("the filesystem is case-sensitive")
    root = tmp_path / "tree"
    root.mkdir()
    (root / "rabbits.json").write_bytes(b"{}")
    got = forbidden.delete_forbidden(root, ["Rabbits.json"], [])
    assert len(got.deleted) == 1
    assert not (root / "rabbits.json").exists()
    # the same through prepare_worktree: no fault, one deletion
    (root / "rabbits.json").write_bytes(b"{}")
    import unittest.mock as mock
    with mock.patch.object(forbidden, "tracked_paths", lambda _r: ["Rabbits.json"]), \
            mock.patch.object(forbidden, "leak_scan", lambda *_a, **_k: forbidden.ScanResult(True, None, 0, 0)):
        facts = forbidden.prepare_worktree(root, "base", Material())
    assert facts.fault == ""


def test_an_index_holding_both_a_and_lowercase_a_folders_still_reports_two_deletions(tmp_path):
    if not _case_insensitive(tmp_path):
        pytest.skip("the filesystem is case-sensitive")
    root = tmp_path / "tree"
    (root / "a").mkdir(parents=True)
    (root / "a" / "rabbits.json").write_bytes(b"{}")
    got = forbidden.delete_forbidden(root, ["A/rabbits.json", "a/rabbits.json"], [])
    assert len(got.deleted) == 2
    assert not (root / "a" / "rabbits.json").exists()


def test_a_missing_spelling_that_only_matches_a_removed_file_by_case_is_refused(tmp_path, monkeypatch):
    root = tmp_path / "tree"
    root.mkdir()
    listing = [("Rabbits.json", None), ("rabbits.json", None)]  # the walk names two distinct spellings
    (root / "Rabbits.json").write_bytes(b"{}")
    monkeypatch.setattr(forbidden, "_walk", lambda _r: iter(listing))
    real = os.lstat

    def second_is_missing(path, *a, **k):
        if os.path.basename(str(path)) == "rabbits.json":
            raise FileNotFoundError(3, "path not found")
        return real(path, *a, **k)

    monkeypatch.setattr(forbidden.os, "lstat", second_is_missing)
    with pytest.raises(forbidden.UnseenPathError) as info:
        forbidden.delete_forbidden(root, [], [])
    assert not (root / "Rabbits.json").exists()
    assert "Rabbits.json" in info.value.deleted


def test_deletions_made_before_a_fault_are_still_reported(tmp_path, monkeypatch):
    root = tmp_path / "tree"
    root.mkdir()
    (root / "drill-record.json").write_bytes(b"{}")
    (root / "rabbits.json").write_bytes(b"{}")
    real = forbidden._remove_file

    def fail_on_rabbits(target):
        if Path(target).name == "rabbits.json":
            raise PermissionError("denied")
        return real(target)

    monkeypatch.setattr(forbidden, "_remove_file", fail_on_rabbits)
    with pytest.raises(forbidden.ForbiddenError) as info:
        forbidden.delete_forbidden(root, ["drill-record.json", "rabbits.json"], [])
    assert info.value.deleted == ("drill-record.json",)
    assert not (root / "drill-record.json").exists()
    monkeypatch.setattr(forbidden, "tracked_paths", lambda _r: ["drill-record.json", "rabbits.json"])
    for role in ("base", "agent"):
        (root / "drill-record.json").write_bytes(b"{}")
        facts = forbidden.prepare_worktree(root, role, Material())
        assert facts.deleted_count == 1 and facts.deleted_all == ("drill-record.json",)
        assert facts.fault


def test_an_unseen_path_after_a_deletion_still_reports_the_deletion(tmp_path, monkeypatch):
    root = tmp_path / "tree"
    root.mkdir()
    (root / "drill-record.json").write_bytes(b"{}")
    (root / "rabbits.json").write_bytes(b"{}")
    real = os.lstat

    def missing(path, *a, **k):
        if os.path.basename(str(path)) == "rabbits.json":
            raise FileNotFoundError(3, "path not found")
        return real(path, *a, **k)

    monkeypatch.setattr(forbidden.os, "lstat", missing)
    monkeypatch.setattr(forbidden, "tracked_paths", lambda _r: ["drill-record.json", "rabbits.json"])
    facts = forbidden.prepare_worktree(root, "base", Material())
    assert facts.deleted_count == 1 and "cannot check the worktree" in facts.fault


def test_refuse_long_counts_utf16_units_for_a_path_of_about_104_emoji():
    if os.name != "nt":
        pytest.skip("the UTF-16 unit count is the Windows path rule")
    path = "C:\\" + "d" * 50 + "\\" + "\U0001F407" * 104  # 158 characters, 262 UTF-16 units
    assert len(path) < 256 <= len(path.encode("utf-16-le")) // 2
    with pytest.raises(forbidden.UnseenPathError):
        forbidden._refuse_long(path, "x/f")