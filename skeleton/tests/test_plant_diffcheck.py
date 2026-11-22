"""Tests for the planter Diff_Check (pure, hand-made diff texts)."""

from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from redrabbit.planter.diffcheck import check_diff
from redrabbit.planter.rules import is_source_path


def section(path: str, old=("x = 1",), new=("x = 2",), ctx=("pass",), extra_header=(), a=None, b=None) -> str:
    a = path if a is None else a
    b = path if b is None else b
    lines = [
        f"diff --git a/{a} b/{b}",
        *extra_header,
        "index 1111111..2222222 100644",
        f"--- a/{a}",
        f"+++ b/{b}",
        f"@@ -1,{len(ctx) + len(old)} +1,{len(ctx) + len(new)} @@",
        *[" " + c for c in ctx],
        *["-" + o for o in old],
        *["+" + n for n in new],
    ]
    return "\n".join(lines) + "\n"


def refused(text: str, *needles: str) -> None:
    r = check_diff(text)
    assert not r.ok
    for n in needles:
        assert n in r.reason, r.reason


def test_accepts_one_narrow_diff():
    r = check_diff(section("pkg/core.py"))
    assert r.ok and r.reason == ""
    assert r.paths == ("pkg/core.py",)
    assert r.files_changed == 1 and r.lines_changed == 2


def test_diff_touching_a_test_file_is_refused():
    refused(section("tests/test_core.py"), "tests/test_core.py", "test file")


def test_empty_text_is_no_change():
    refused("", "no change")


@pytest.mark.parametrize(
    "header, word",
    [
        ("new file mode 100644", "create"),
        ("deleted file mode 100644", "delete"),
        ("rename from pkg/a.py", "rename"),
        ("copy from pkg/a.py", "copy"),
        ("old mode 100644", "mode change"),
        ("new mode 100755", "mode change"),
        ("Binary files a/pkg/a.py and b/pkg/a.py differ", "binary"),
        ("GIT binary patch", "binary"),
        ("similarity index 90%", "rename"),
    ],
)
def test_forbidden_header_constructs(header, word):
    refused(section("pkg/a.py", extra_header=(header,)), word)


def test_symlink_and_submodule_modes():
    base = "diff --git a/pkg/a.py b/pkg/a.py\nindex 111..222 {mode}\n--- a/pkg/a.py\n+++ b/pkg/a.py\n@@ -1 +1 @@\n-a\n+b\n"
    refused(base.format(mode="120000"), "symbolic link")
    refused(base.format(mode="160000"), "submodule")


def test_dev_null_refused():
    text = "diff --git a/pkg/a.py b/pkg/a.py\n--- /dev/null\n+++ b/pkg/a.py\n@@ -0,0 +1 @@\n+a\n"
    refused(text, "/dev/null")


def test_quoted_and_unusual_paths():
    refused('diff --git "a/pkg/a b.py" "b/pkg/a b.py"\n', "quoted or unusual path")
    refused(section("pkg/a b.py"), "quoted or unusual path")
    refused(section("pkg/é.py"), "quoted or unusual path")
    refused(section("pkg/a.py").replace("b/pkg/a.py\nindex", "b/pkg/a.py\r\nindex", 1), "quoted or unusual path")


def test_hunk_counts_must_match():
    text = section("pkg/a.py").replace("@@ -1,2 +1,2 @@", "@@ -1,3 +1,2 @@")
    refused(text, "malformed hunk")
    text = section("pkg/a.py").replace("@@ -1,2 +1,2 @@", "@@ -1,1 +1,2 @@")
    refused(text, "malformed hunk")


def test_missing_final_line_feed():
    refused(section("pkg/a.py")[:-1], "malformed hunk")


def test_no_op_hunk_refused_and_inverted_hunk_accepted():
    noop = section("pkg/a.py", old=("same",), new=("same",), ctx=())
    refused(noop, "no-op hunk")
    inverted = section("pkg/a.py", old=("x = 2",), new=("x = 1",))
    assert check_diff(inverted).ok


def test_narrowness_limits():
    assert check_diff(section("pkg/a.py", old=tuple(f"o{i}" for i in range(6)), new=tuple(f"n{i}" for i in range(6)))).ok
    refused(
        section("pkg/a.py", old=tuple(f"o{i}" for i in range(6)), new=tuple(f"n{i}" for i in range(7))),
        "not narrow",
    )
    two = section("pkg/a.py", old=("a",), new=("b",)) + section("pkg/b.py", old=("a",), new=("b",))
    r = check_diff(two)
    assert r.ok and r.files_changed == 2
    three = two + section("pkg/c.py")
    refused(three, "not narrow")


@pytest.mark.parametrize(
    "path",
    [".kiro/specs/x/requirements.md", ".kiro/hooks/a.py", "setup.py", "pyproject.toml", ".github/workflows/ci.py", "docs/conf.py"],
)
def test_spec_config_packaging_ci_paths_are_refused(path):
    refused(section(path), path)


# Feature: planter, Property 2: The diff check never accepts a path outside the source rule
# **Validates: Requirements 8.4, 8.8, 8.9**
_comp = st.sampled_from(["pkg", "Src", "tests", "TEST", "docs", ".KIRO", "a", "core.py", "Test_x.py", "Setup.py", "conftest.py", "m.py"])
_path = st.lists(_comp, min_size=1, max_size=3).map("/".join)


def _build(path: str, where: int) -> str:
    # where: which header kind carries the generated path (others use a good path)
    good = "pkg/ok.py"
    paths = [good, good, good, good]
    paths[where] = path
    return (
        f"diff --git a/{paths[0]} b/{paths[1]}\n--- a/{paths[2]}\n+++ b/{paths[3]}\n"
        "@@ -1 +1 @@\n-a\n+b\n"
    )


@settings(max_examples=100, deadline=None)
@given(path=_path, where=st.integers(0, 3))
def test_property_2_accept_only_when_every_path_passes(path, where):
    r = check_diff(_build(path, where))
    if r.ok:
        assert is_source_path(path)
        assert all(is_source_path(p) for p in r.paths)
    else:
        assert r.reason
    if not is_source_path(path):
        assert not r.ok


@settings(max_examples=100, deadline=None)
@given(path=_path, bad=_path, pick=st.integers(0, 1))
def test_property_2_swapping_in_a_failing_path_refuses(path, bad, pick):
    if not is_source_path(path):
        path = "pkg/ok.py"
    first = section(path)
    assert check_diff(first).ok
    if is_source_path(bad):
        return
    text = first + section("pkg/other.py")
    swapped = text.replace(path if pick == 0 else "pkg/other.py", bad)
    assert not check_diff(swapped).ok


# Feature: planter, Property 3: An accepted diff is narrow and plain
# **Validates: Requirements 8.3, 8.5, 8.6, 8.7, 8.11**
_line = st.text(alphabet="abc =", min_size=0, max_size=6)


@settings(max_examples=100, deadline=None)
@given(
    old=st.lists(_line, max_size=8),
    new=st.lists(_line, max_size=8),
    ctx=st.lists(_line, max_size=3),
    files=st.integers(1, 3),
    header=st.sampled_from(["", "new file mode 100644", "rename to z.py", "Binary files x"]),
)
def test_property_3_accepted_diff_is_narrow_and_plain(old, new, ctx, files, header):
    old, new, ctx = tuple(old), tuple(new), tuple(ctx)
    text = "".join(
        section(f"pkg/f{i}.py", old=old, new=new, ctx=ctx, extra_header=((header,) if header and i == 0 else ()))
        for i in range(files)
    )
    r = check_diff(text)
    noop = old == new
    changed = (len(old) + len(new)) * files
    if header:
        assert not r.ok
    elif noop:
        assert not r.ok and "no-op hunk" in r.reason
    elif files > 2 or changed > 12:
        assert not r.ok and r.reason == "not narrow"
    else:
        assert r.ok and r.files_changed == files and r.lines_changed == changed
        assert text.endswith("\n") and "/dev/null" not in text
