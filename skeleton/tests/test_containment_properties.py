"""Hypothesis suites C-1 to C-6 for the containment spec (added group by group)."""

from __future__ import annotations

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from _gitutil import git, make_repo, remove_tree
from redrabbit import githooks, live
from redrabbit.live import LiveListError

_valid_ids = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", fullmatch=True)
_bad_ids = st.one_of(
    st.from_regex(r"[A-Za-z0-9]{1,5}[/\\*?][A-Za-z0-9]{0,5}", fullmatch=True),
    st.from_regex(r"\.[A-Za-z0-9._-]{0,10}", fullmatch=True),
    st.from_regex(r"[A-Za-z0-9]{1,5} [A-Za-z0-9]{0,5}", fullmatch=True),
    st.just(".."),
    st.just(""),
)


@pytest.fixture(scope="module")
def c6_repo():
    path, _sha = make_repo({"a.txt": "x\n"})
    live.ensure_live_dir(path)
    yield path
    remove_tree(path)


# C-6: the live list API is exclusive and name-exact. The only git call is the
# one that finds the common dir; the list itself is plain files.
@settings(
    max_examples=10,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(a=_valid_ids, b=_valid_ids, bad=_bad_ids)
def test_c6_live_list_exclusive_and_name_exact(c6_repo, a, b, bad):
    folder = live.live_dir(c6_repo)
    # Start clean: only files created by this example, removed by exact name.
    for entry in list(folder.iterdir()):
        entry.unlink()
    entry_a = folder / f"{a}.live"
    if a.lower() == b.lower():
        b = None  # same file on a case-insensitive file system

    live.register(c6_repo, a, "wt-a")
    first = entry_a.read_bytes()
    with pytest.raises(LiveListError):
        live.register(c6_repo, a, "wt-other")
    assert entry_a.read_bytes() == first

    if b is not None:
        live.register(c6_repo, b, "wt-b")
        assert live.unregister(c6_repo, a) is True
        assert not entry_a.exists()
        assert (folder / f"{b}.live").exists()
        assert live.unregister(c6_repo, b) is True
    else:
        assert live.unregister(c6_repo, a) is True

    with pytest.raises(LiveListError):
        live.register(c6_repo, bad, "x")
    with pytest.raises(LiveListError):
        live.unregister(c6_repo, bad)
    assert live.cmd_remove(c6_repo, bad) != 0  # refused before any git call
    assert live.read_live(c6_repo) == ("empty", [])


@pytest.fixture(scope="module")
def c1_repo():
    path, _sha = make_repo({"a.txt": "x\n"})
    githooks.install(path)
    live.snapshot_baseline(path)
    yield path
    remove_tree(path)


_extra_files = st.dictionaries(
    st.sampled_from(["e1.txt", "e2.txt", "sub/e3.txt", "sub/deep/e4.txt"]),
    st.text(alphabet="abc \n", max_size=20),
    max_size=4,
)


# C-1: a live rabbit refuses every commit, whatever else is staged. The rabbit's
# change is a tracked-file edit (a.txt); the extras are generated.
@settings(
    max_examples=10,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(extras=_extra_files, stage_rabbit=st.booleans(), flags=st.sampled_from([[], ["--amend"]]))
def test_c1_live_rabbit_refuses_every_commit(c1_repo, extras, stage_rabbit, flags):
    head = git(c1_repo, "rev-parse", "HEAD").stdout.strip()
    live.register(c1_repo, "r1", "wt")
    try:
        if stage_rabbit:
            (c1_repo / "a.txt").write_text("rabbit change\n", encoding="utf-8")
        for name, text in extras.items():
            target = c1_repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        git(c1_repo, "add", "-A")
        proc = git(c1_repo, "commit", "--allow-empty", "-q", "-m", "x", *flags, check=False)
        assert proc.returncode != 0, proc.stdout + proc.stderr
        assert "r1.live" in proc.stderr
        assert git(c1_repo, "rev-parse", "HEAD").stdout.strip() == head
    finally:
        live.unregister(c1_repo, "r1")
        git(c1_repo, "reset", "-q", "--hard", "HEAD")
        git(c1_repo, "clean", "-fdq")