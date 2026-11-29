"""Tests for the planter Test_Path_Rule and Source_Rule."""

from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from redrabbit.planter.rules import is_source_path, is_test_path, rule_text

TRUE_EXAMPLES = [
    "tests/a.py", "test/a.py", "testing/a.py", "pkg/__tests__/a.js",
    ".hypothesis/x", ".pytest_cache/v", "pkg/tests/", "TESTS/a.py", "a\\tests\\b.py",
    "test_a.py", "test-a.py", "a_test.py", "a-test.py", "test.py", "tests.py",
    "conftest.py", "conftest.txt", "src/conftest.py",
    ".kiro/red-rabbit", ".kiro/red-rabbit/", ".kiro/red-rabbit/v2/x.json",
    "src/fixtures/a.json", "testdata/a", "test_data/a", "snapshots/a", "__snapshots__/a",
    "x/a.feature", "x/a.snap", "A.SNAP",
]
FALSE_EXAMPLES = [
    "retry/_core.py", "testing_utils.py", "latest.py", "src/blog/models.py",
    "x/fixtures", ".kiro/specs/a/requirements.md", ".kiro/agents/a.json",
    "pytest.ini", "tox.ini", "contest.py", "a.snapshot", "docs/index.md", "",
]


def test_test_path_rule_is_shared_with_the_import_check():
    from redrabbit import importcheck
    from redrabbit.testpaths import is_test_path as shared_is_test_path

    assert is_test_path is shared_is_test_path
    assert importcheck.is_test_path is shared_is_test_path


@pytest.mark.parametrize("p", TRUE_EXAMPLES)
def test_test_paths_true(p):
    assert is_test_path(p)


@pytest.mark.parametrize("p", FALSE_EXAMPLES)
def test_test_paths_false(p):
    assert not is_test_path(p)


def test_requirement_patterns_are_pinned():
    for d in ["tests", "test", "testing", "__tests__", ".hypothesis", ".pytest_cache"]:
        assert is_test_path(f"x/{d}/f.py")
    for n in ["test_x.py", "test-x.py", "x_test.py", "x-test.py", "test.md", "tests.md", "conftest.cfg"]:
        assert is_test_path(n)
    assert is_test_path(".kiro/red-rabbit/anything")


def _kept_deleted(paths):
    return {p for p in paths if is_test_path(p)}


def test_sample_b_layout():
    paths = [
        "retry/_core.py", "retry/__init__.py", "tests/test_a.py", "tests/conftest.py",
        "tests/__init__.py", ".kiro/red-rabbit/v2/w.py", ".kiro/red-rabbit/witnesses/w.py",
        ".kiro/specs/retry-backoff/requirements.md", ".kiro/agents/rr-reviewer.json",
        ".gitignore", "requirements-dev.txt",
    ]
    assert _kept_deleted(paths) == {
        "tests/test_a.py", "tests/conftest.py", "tests/__init__.py",
        ".kiro/red-rabbit/v2/w.py", ".kiro/red-rabbit/witnesses/w.py",
    }


def test_src_blog_layout():
    paths = [
        "src/blog/__init__.py", "src/blog/models.py", "src/blog/testing_utils.py",
        "src/blog/latest.py", "src/blog/fixtures/initial.json",
        "src/blog/tests/test_models.py", "src/blog/tests/conftest.py",
        "docs/index.md", "pytest.ini", "tox.ini",
    ]
    assert _kept_deleted(paths) == {
        "src/blog/fixtures/initial.json", "src/blog/tests/test_models.py",
        "src/blog/tests/conftest.py",
    }


def test_rule_text_holds_both_versions():
    t = rule_text()
    assert t["test_path_rule"].startswith("1:")
    assert t["source_rule"].startswith("1:")


@pytest.mark.parametrize("p", ["DOCS/conf.py", "Setup.py", ".GitHub/x.py", ".KIRO/x.py"])
def test_source_refuses_case_variants(p):
    assert not is_source_path(p)


@pytest.mark.parametrize(
    "p",
    ["/a.py", "a\\b.py", "a:b.py", "a/../b.py", "a//b.py", "a.txt", "a\x00.py",
     "tests/a.py", "x/.rr-witness/a.py", ".red-rabbit-scratch/a.py", "conftest.py",
     "build/a.py", "pkg/dist/a.py", "a/", ""],
)
def test_source_refuses(p):
    assert not is_source_path(p)


@pytest.mark.parametrize("p", ["retry/_core.py", "src/blog/models.py", "a.PY", "testing_utils.py"])
def test_source_accepts(p):
    assert is_source_path(p)


_NAMES = ["tests", "Test", "TESTING", "__tests__", "fixtures", "src", "pkg", "a", "test_x.py",
          "x_test.py", "conftest.py", "docs", ".kiro", "red-rabbit", "m.py", "u.snap", "latest.py"]
_SEPS = st.sampled_from(["/", "\\", "//", "\\/"])


@st.composite
def _paths(draw):
    comps = draw(st.lists(st.sampled_from(_NAMES), min_size=1, max_size=5))
    out = comps[0]
    for c in comps[1:]:
        out += draw(_SEPS) + c
    if draw(st.booleans()):
        out += draw(_SEPS)
    return out


# Feature: planter, Property 6: The test-path rule is pure, case-blind and slash-blind, and sources are never tests
# **Validates: Requirements 5.1, 5.2, 5.3, 5.4, 8.1, 8.2**
@settings(max_examples=100, deadline=None)
@given(_paths())
def test_property_rule_invariances(p):
    assert is_test_path(p) == is_test_path(p.upper()) == is_test_path(p.lower())
    assert is_test_path(p) == is_test_path(p.replace("\\", "/"))
    assert is_test_path(p) == is_test_path(p)
    if is_source_path(p):
        assert not is_test_path(p)
    comps = [c for c in p.replace("\\", "/").lower().split("/") if c]
    if any(c in {"tests", "test", "testing", "__tests__"} for c in comps[:-1]):
        assert is_test_path(p)
