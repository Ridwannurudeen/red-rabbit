"""Real-Git tree rejection tests and Property 11 for guarddrill.census.treecheck (task 5.8).

Every rejection runs the shared clone steps (``clone.make_test_cloner``) against a local
source built with real git plumbing. A spawn recorder passes each call through to real git
and records it, so a test can prove that no ``git checkout`` started after a rejection.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from guarddrill.census import (
    CENSUS_MAX_COMPONENT_BYTES,
    CENSUS_MAX_PATH_BYTES,
    CENSUS_MAX_TREE_BYTES,
    CENSUS_MAX_TREE_DEPTH,
    CENSUS_MAX_TREE_ENTRIES,
)
from guarddrill.census import clone as clone_mod
from guarddrill.census import treecheck as tc

from _census_support import (
    URL,
    Item,
    SpawnRecorder,
    TempRoot,
    add_alternates,
    add_hardlink,
    build_source,
    builder_env,
    git,
    files_to_items,
    make_clone_dirs,
    make_entry,
    make_temp_root,
    remove_tree,
    tree_control_and_non_utf8_names,
    tree_deep,
    tree_gitlinks,
    tree_huge_pack,
    tree_long_path,
    tree_many_files,
    tree_reserved_names,
    tree_sparse_large_file,
    tree_symlinks,
    tree_traversal,
    tree_trailing_dot_and_space,
    tree_long_component,
)

REJECTED = ("tree rejected",)


# --------------------------------------------------------------------------- helpers


@pytest.fixture()
def root():
    path = make_temp_root("census-tree-")
    try:
        yield path
    finally:
        remove_tree(path)


class _AfterLsTree(SpawnRecorder):
    """A passthrough recorder that runs ``after(dirs)`` once ``git ls-tree`` has returned."""

    def __init__(self, after, dirs) -> None:
        super().__init__(passthrough=True)
        self._after = after
        self._dirs = dirs

    def __call__(self, argv, cwd, env, timeout, **kw):
        result = super().__call__(argv, cwd, env, timeout, **kw)
        if len(argv) > 1 and argv[1] == "ls-tree":
            self._after(self._dirs)
        return result


def drill(root: Path, items, *, recorder: SpawnRecorder | None = None):
    """Clone a source holding ``items`` through the real cloner steps; return the evidence."""
    src = build_source(root, items)
    dirs = make_clone_dirs(root / "work", "C01")
    (root / "work").mkdir(exist_ok=True)
    recorder = recorder or SpawnRecorder(passthrough=True)
    cloner = clone_mod.make_test_cloner({URL: src.bare}, run=recorder)
    result = cloner(make_entry(sha=src.sha), root / "work", dirs)
    return result, recorder, dirs


def assert_did_not_run_without_checkout(result, recorder: SpawnRecorder, dirs) -> None:
    assert result.ok is False
    assert result.reasons == REJECTED
    verbs = [a[1] for a in recorder.argvs if len(a) > 1 and a[0] == "git"]
    assert "checkout" not in verbs
    assert "ls-tree" in verbs  # the rejection came from the validator, not an earlier step
    # No checkout means no working tree: the Clone folder holds only ``.git``.
    assert sorted(p.name for p in dirs.clone.iterdir()) == [".git"]
    # Nothing but git ever started (no discovery, no install, no interpreter).
    assert {a[0] for a in recorder.argvs} == {"git"}


# --------------------------------------------------------------------------- rejection fixtures


def test_many_files_rejected(root):
    items = tree_many_files()
    assert len(items) == CENSUS_MAX_TREE_ENTRIES + 1
    assert_did_not_run_without_checkout(*drill(root, items))


def test_deep_tree_rejected(root):
    assert_did_not_run_without_checkout(*drill(root, tree_deep()))


def test_long_paths_rejected(root):
    for n, items in enumerate((tree_long_path(), tree_long_component())):
        sub = root / ("case%d" % n)
        sub.mkdir()
        assert_did_not_run_without_checkout(*drill(sub, items))


def test_sparse_large_file_is_rejected(root):
    items = tree_sparse_large_file()
    assert len(items[0].data) > CENSUS_MAX_TREE_BYTES
    assert_did_not_run_without_checkout(*drill(root, items))


def test_reserved_names_rejected(root):
    assert_did_not_run_without_checkout(*drill(root, tree_reserved_names()))


def test_trailing_dot_and_space_rejected(root):
    assert_did_not_run_without_checkout(*drill(root, tree_trailing_dot_and_space()))


def test_control_and_non_utf8_names_rejected(root):
    for n, item in enumerate(tree_control_and_non_utf8_names()):
        sub = root / ("case%d" % n)
        sub.mkdir()
        assert_did_not_run_without_checkout(*drill(sub, [Item("ok.txt", b"x"), item]))


def _raw_tree(work: Path, entries: list[tuple[str, bytes, str]]) -> str:
    """Write a tree object by hand (``update-index`` refuses ``.``, ``..`` and ``.git``)."""
    body = b"".join(m.encode() + b" " + n + b"\0" + bytes.fromhex(oid) for m, n, oid in entries)
    return git(["hash-object", "-t", "tree", "-w", "--literally", "--stdin"], work,
               input_bytes=body)


def _traversal_source(root: Path, kind: str):
    from _census_support import builder_env, git as run_git

    work = root / "raw"
    work.mkdir()
    run_git(["init", "-q", "-b", "main"], work)
    blob = run_git(["hash-object", "-w", "--stdin"], work, input_bytes=b"x")
    leaf = _raw_tree(work, [("100644", b"b", blob)])
    if kind == "dotdot_segment":  # a/../b
        top = _raw_tree(work, [("40000", b"a", _raw_tree(work, [("40000", b"..", leaf)]))])
    elif kind == "dot_segment":  # ./c
        top = _raw_tree(work, [("40000", b".", leaf)])
    elif kind == "git_folder":  # .git/config
        top = _raw_tree(work, [("40000", b".git", leaf)])
    else:  # .GIT/x
        top = _raw_tree(work, [("40000", b".GIT", leaf)])
    env = builder_env()
    sha = run_git(["commit-tree", top, "-m", "census fixture"], work, env=env)
    run_git(["update-ref", "refs/heads/main", sha], work, env=env)
    bare = root / "raw-bare"
    run_git(["clone", "-q", "--bare", str(work), str(bare)], root, env=env)
    run_git(["--git-dir=" + str(bare), "config", "--local", "uploadpack.allowAnySHA1InWant", "true"],
            bare, env=env)
    return bare, sha


@pytest.mark.parametrize("kind", ["dotdot_segment", "dot_segment", "git_folder", "git_folder_upper"])
def test_traversal_rejected(root, kind):
    assert tree_traversal()  # the shared fixture names the same four shapes
    bare, sha = _traversal_source(root, kind)
    dirs = make_clone_dirs(root / "work", "C01")
    (root / "work").mkdir()
    recorder = SpawnRecorder(passthrough=True)
    cloner = clone_mod.make_test_cloner({URL: bare}, run=recorder)
    result = cloner(make_entry(sha=sha), root / "work", dirs)
    assert_did_not_run_without_checkout(result, recorder, dirs)


def test_symlinks_rejected(root):
    assert_did_not_run_without_checkout(*drill(root, tree_symlinks()))


def test_gitlinks_rejected(root):
    assert_did_not_run_without_checkout(*drill(root, tree_gitlinks()))


def test_alternates_rejected(root):
    def after(dirs):
        add_alternates(dirs.clone, root / "elsewhere")

    dirs = make_clone_dirs(root / "work", "C01")
    (root / "work").mkdir()
    recorder = _AfterLsTree(after, dirs)
    src = build_source(root, files_to_items({"ok.txt": b"x"}))
    cloner = clone_mod.make_test_cloner({URL: src.bare}, run=recorder)
    result = cloner(make_entry(sha=src.sha), root / "work", dirs)
    assert_did_not_run_without_checkout(result, recorder, dirs)


def test_hardlinks_rejected(root):
    dirs = make_clone_dirs(root / "work", "C01")
    (root / "work").mkdir()

    def after(d):
        try:
            add_hardlink(d.clone)
        except OSError:
            pytest.skip("hard links unavailable")

    recorder = _AfterLsTree(after, dirs)
    src = build_source(root, files_to_items({"ok.txt": b"x"}))
    cloner = clone_mod.make_test_cloner({URL: src.bare}, run=recorder)
    result = cloner(make_entry(sha=src.sha), root / "work", dirs)
    assert_did_not_run_without_checkout(result, recorder, dirs)


def test_huge_pack_is_rejected(root):
    items = tree_huge_pack()
    assert sum(len(i.data) for i in items) > clone_mod.CENSUS_MAX_CLONE_BYTES
    result, recorder, dirs = drill(root, items)
    assert_did_not_run_without_checkout(result, recorder, dirs)


def test_an_acceptable_tree_is_checked_out(root):
    """Control: the same path with a clean tree passes and does check out."""
    result, recorder, dirs = drill(root, files_to_items({"ok.txt": b"x", "d/e.py": b"y"}))
    assert result.ok is True
    assert (dirs.clone / "ok.txt").read_bytes() == b"x"
    assert any(a[:2] == ["git", "checkout"] for a in recorder.argvs)


@pytest.mark.parametrize(
    "factory",
    [tree_deep, tree_reserved_names, tree_symlinks, tree_gitlinks, tree_trailing_dot_and_space],
)
def test_every_rejection_is_did_not_run_without_checkout(root, factory):
    result, recorder, dirs = drill(root, factory())
    assert_did_not_run_without_checkout(result, recorder, dirs)


# --------------------------------------------------------------------------- Property 11

_RESERVED_STEMS = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {
    "LPT%d" % i for i in range(1, 10)} | {"COM\u00b9", "COM\u00b2", "COM\u00b3",
                                          "LPT\u00b9", "LPT\u00b2", "LPT\u00b3"}


def _component_breaks(comp: bytes) -> bool:
    if not comp or len(comp) > CENSUS_MAX_COMPONENT_BYTES:
        return True
    try:
        name = comp.decode("utf-8")
    except UnicodeDecodeError:
        return True
    if "\ufffd" in name:
        return True
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in name):
        return True
    if "\\" in name or ":" in name:
        return True
    if name in (".", "..") or name.lower() == ".git":
        return True
    if name[-1] in ". ":
        return True
    return name.split(".", 1)[0].upper() in _RESERVED_STEMS


def _oracle_rejects(entries: list[tc.TreeEntry]) -> bool:
    if len(entries) > CENSUS_MAX_TREE_ENTRIES:
        return True
    total = 0
    for e in entries:
        if e.mode not in ("100644", "100755", "040000"):
            return True
        if not e.path_bytes or len(e.path_bytes) > CENSUS_MAX_PATH_BYTES:
            return True
        comps = e.path_bytes.split(b"/")
        if len(comps) > CENSUS_MAX_TREE_DEPTH or any(_component_breaks(c) for c in comps):
            return True
        total += max(e.size, 0)
    return total > CENSUS_MAX_TREE_BYTES


_good_component = st.sampled_from([b"a", b"src", b"README.md", b"x.py", b"d-1", b"caf\xc3\xa9", b"a b"])
_bad_component = st.sampled_from([
    b"", b".", b"..", b".git", b".GIT", b"a\\b", b"a:b", b"a\x01b", b"a\x7fb", b"\xff\xfe",
    b"a.", b"a ", b"CON", b"nul.txt", b"Com1.tar", b"lpt9", "COM\u00b9".encode(),
    b"a" * (CENSUS_MAX_COMPONENT_BYTES + 1), b"a" * CENSUS_MAX_COMPONENT_BYTES,
])
_component = st.one_of(_good_component, _good_component, _bad_component)
_path = st.lists(_component, min_size=1, max_size=4).map(b"/".join)
_deep_path = st.integers(CENSUS_MAX_TREE_DEPTH - 1, CENSUS_MAX_TREE_DEPTH + 1).map(
    lambda n: b"/".join([b"d"] * n))
_long_path = st.integers(CENSUS_MAX_PATH_BYTES - 2, CENSUS_MAX_PATH_BYTES + 2).map(
    lambda n: b"/".join([b"a" * 100] * (n // 101)) + b"/" + b"b" * (n - (n // 101) * 101 - 1))
_mode = st.one_of(st.just("100644"), st.just("100755"),
                  st.sampled_from(["040000", "120000", "160000", "100664", "000000"]))
_size = st.one_of(st.integers(0, 1000), st.sampled_from([
    CENSUS_MAX_TREE_BYTES // 2, CENSUS_MAX_TREE_BYTES // 2 + 1, CENSUS_MAX_TREE_BYTES,
    CENSUS_MAX_TREE_BYTES + 1]), st.just(-1))
_entry = st.builds(
    lambda m, p, s: tc.TreeEntry(m, "tree" if m == "040000" else "blob", s, p),
    _mode, st.one_of(_path, _path, _deep_path, _long_path), _size)
_listing = st.lists(_entry, max_size=6)


@settings(max_examples=300, deadline=None)
@given(_listing)
def test_property_11_validate_rejects_exactly_the_listings_that_break_a_rule(entries):
    """**Validates: Requirements 4.7, 4.8, 4.9, 4.10**"""
    assert (tc.validate(entries) is not None) == _oracle_rejects(entries)


@settings(max_examples=10, deadline=None)
@given(st.integers(min_value=CENSUS_MAX_TREE_ENTRIES - 1, max_value=CENSUS_MAX_TREE_ENTRIES + 1))
def test_property_11_entry_count_boundary(count):
    """**Validates: Requirements 4.7, 4.8, 4.9, 4.10**"""
    entries = [tc.TreeEntry("100644", "blob", 1, b"f")] * count
    assert (tc.validate(entries) is not None) == (count > CENSUS_MAX_TREE_ENTRIES)
