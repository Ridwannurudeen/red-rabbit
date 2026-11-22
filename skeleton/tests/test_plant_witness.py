"""Tests for the witness runner, the validity judge and the pruner."""

from __future__ import annotations

import ast
import json
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _gitutil import git, make_repo, remove_tree
from redrabbit.planter import witness as W
from redrabbit.planter.witnessrun import (
    WitnessRun,
    parse_deselected,
    run_witnesses,
    run_witnesses_together,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

GREEN = "from pkg.mod import read\n\n\ndef test_ok():\n    assert read() == 1\n"


def run_of(**kw) -> WitnessRun:
    base = dict(
        exit_code=0, selected=1, executed=1, skipped=0, deselected=0,
        failing_test_ids=(), timed_out=False, duration_seconds=0.0, stdout_excerpt="",
    )
    base.update(kw)
    return WitnessRun(**base)


@pytest.fixture
def tree():
    """A stripped-to-be worktree of a tiny repository that has project tests and config."""
    repo, sha = make_repo({
        "pkg/__init__.py": "",
        "pkg/mod.py": "VALUE = 1\n\n\ndef read():\n    return VALUE\n",
        "tests/__init__.py": "",
        "tests/helpers.py": "X = 1\n",
        "tests/test_mod.py": "def test_x():\n    assert False\n",
        "conftest.py": "raise RuntimeError('project conftest applied')\n",
        "pytest.ini": "[pytest]\naddopts = --no-such-flag-at-all\n",
    })
    parent = Path(tempfile.mkdtemp(prefix="rr-test-wt-"))
    wt = parent / "wt"
    git(repo, "worktree", "add", "--detach", str(wt), sha)
    try:
        yield wt
    finally:
        git(repo, "worktree", "remove", "--force", str(wt), check=False)
        remove_tree(parent)
        remove_tree(repo)


def one(tree: Path, source: str, timeout: float = 120) -> WitnessRun:
    return run_witnesses(tree, {"test_w1.py": source}, ["test_w1.py"], timeout)["test_w1.py"]


# ---------------------------------------------------------------------------
# Runner on a real tree
# ---------------------------------------------------------------------------


def test_stable_witness_is_green_and_project_config_does_not_apply(tree):
    r = one(tree, GREEN)
    assert (r.exit_code, r.executed, r.skipped, r.deselected, r.selected) == (0, 1, 0, 0, 1)
    assert r.failing_test_ids == ()
    ok, why = W.judge_validity([r, r, r])
    assert ok, why
    assert not (tree / "tests").exists()


def test_failing_witness_names_the_failing_id(tree):
    r = one(tree, "def test_a():\n    assert True\n\n\ndef test_bad():\n    assert 1 == 2\n")
    assert r.exit_code == 1
    assert r.failing_test_ids == ("test_w1.py::test_bad",)
    ok, why = W.judge_validity([r, r, r])
    assert not ok and "test_w1.py::test_bad" in why


def test_skip_is_counted_and_never_green(tree):
    r = one(tree, "import pytest\n\n\n@pytest.mark.skip\ndef test_s():\n    pass\n\n\ndef test_t():\n    pass\n")
    assert (r.skipped, r.executed, r.selected) == (1, 1, 2)
    assert not W.judge_validity([r, r, r])[0]


def test_expected_failure_is_skipped_not_green(tree):
    r = one(tree, "import pytest\n\n\n@pytest.mark.xfail\ndef test_x():\n    assert False\n\n\ndef test_t():\n    pass\n")
    assert r.skipped == 1 and r.failing_test_ids == ()
    assert not W.judge_validity([r, r, r])[0]


def test_unexpected_pass_fails_under_xfail_strict(tree):
    r = one(tree, "import pytest\n\n\n@pytest.mark.xfail\ndef test_x():\n    pass\n")
    assert r.exit_code == 1
    assert r.failing_test_ids == ("test_w1.py::test_x",)
    assert not W.judge_validity([r, r, r])[0]


def test_deselected_is_read_from_the_summary_line():
    assert parse_deselected("2 passed, 1 deselected in 0.01s\n") == 1
    assert parse_deselected("3 passed in 0.01s\n") == 0
    r = run_of(deselected=1, selected=2)
    assert not W.judge_validity([r, r, r])[0]


def test_collection_error_is_not_green(tree):
    r = one(tree, "def test_a(:\n    pass\n")
    assert r.exit_code == 2
    assert not W.judge_validity([r, r, r])[0]
    assert W.judge_validity([r, r, r])[1]


def test_witness_imports_tests_fails_at_import_because_tree_is_stripped(tree):
    r = one(tree, "from tests.helpers import X\n\n\ndef test_a():\n    assert X == 1\n")
    assert r.exit_code != 0
    assert not W.judge_validity([r, r, r])[0]


def test_timeout_is_reported(tree):
    r = one(tree, "import time\n\n\ndef test_slow():\n    time.sleep(60)\n", timeout=3)
    assert r.timed_out and r.exit_code is None
    ok, why = W.judge_validity([r, r, r])
    assert not ok and why == "timed out after 300s"


def test_together_and_judge_combined_name_failing_positions(tree):
    files = {
        "test_w1.py": GREEN,
        "test_w2.py": "def test_bad():\n    assert False\n",
    }
    r = run_witnesses_together(tree, files, 120)
    green, positions = W.judge_combined(r, {"test_w1": "1", "test_w2": "2"})
    assert not green and positions == ("2",)
    r2 = run_witnesses_together(tree, {"test_w1.py": GREEN}, 120)
    assert W.judge_combined(r2, {"test_w1": "1"}) == (True, ())


def test_second_combined_run_is_skipped_when_no_witness_is_left():
    # The stage skips the second run when nothing is left; the judge treats an empty run as not green.
    empty = run_of(exit_code=5, selected=0, executed=0)
    assert W.judge_combined(empty, {})[0] is False


# ---------------------------------------------------------------------------
# Source and card checks
# ---------------------------------------------------------------------------


def test_check_witness_source_cases():
    assert W.check_witness_source(GREEN.encode()) is None
    assert W.check_witness_source(b"\xff\xfe") == "not valid UTF-8"
    assert W.check_witness_source(b"#" * 65_537) == "larger than 65536 bytes"
    assert W.check_witness_source(b"def test_a(:\n").startswith("does not parse: ")
    assert W.check_witness_source(b"def helper():\n    pass\n") == "no test function or class"
    assert W.check_witness_source(b"class TestA:\n    pass\n") is None


def test_check_card_cases():
    assert W.check_card(json.dumps({"situations": ["a", "b"]}).encode()) == ["a", "b"]
    assert W.check_card(None) is None
    assert W.check_card(b"\xff") is None
    assert W.check_card(b"not json") is None
    assert W.check_card(b"[]") is None
    assert W.check_card(json.dumps({"situations": []}).encode()) is None
    assert W.check_card(json.dumps({"situations": ["x"] * 31}).encode()) is None
    assert W.check_card(json.dumps({"situations": ["x"] * 30}).encode()) is not None
    assert W.check_card(json.dumps({"situations": ["a\nb"]}).encode()) is None
    assert W.check_card(json.dumps({"situations": ["x" * 201]}).encode()) is None
    assert W.check_card(json.dumps({"situations": ["x" * 200]}).encode()) is not None
    assert W.check_card(json.dumps({"situations": [1]}).encode()) is None


# ---------------------------------------------------------------------------
# Pruning
# ---------------------------------------------------------------------------

SRC = (
    "import pytest\n\n\n"
    "def test_s1_first():\n    assert True\n\n\n"
    "@pytest.mark.parametrize('n', [1, 2])\n"
    "def test_s2_param(n):\n    assert n\n\n\n"
    "class TestA:\n    def test_s3_a(self):\n        assert True\n\n    def test_s4_b(self):\n        assert True\n\n\n"
    "class TestB:\n    def test_s5_only(self):\n        assert True\n"
)


def test_prune_one_bad_test_keeps_every_other_byte():
    res = W.prune_witness(SRC, ["test_w1.py::test_s1_first"])
    assert res.fault == "" and res.pruned_ids == ("test_w1.py::test_s1_first",)
    assert "test_s1_first" not in res.source
    assert res.source == SRC.replace("def test_s1_first():\n    assert True\n", "")


def test_prune_parametrized_deletes_function_with_decorator():
    res = W.prune_witness(SRC, ["test_w1.py::test_s2_param[1]", "test_w1.py::test_s2_param[2]"])
    assert res.fault == ""
    assert "test_s2_param" not in res.source and "parametrize" not in res.source
    ast.parse(res.source)


def test_prune_method_and_emptied_class():
    res = W.prune_witness(SRC, ["test_w1.py::TestA::test_s3_a"])
    assert "test_s3_a" not in res.source and "test_s4_b" in res.source
    res = W.prune_witness(SRC, ["test_w1.py::TestB::test_s5_only"])
    assert "TestB" not in res.source and "test_s5_only" not in res.source
    ast.parse(res.source)


def test_cannot_prune_unknown_id_and_no_test_left():
    assert W.prune_witness(SRC, ["test_w1.py::test_nope"]).fault == "cannot prune: test_w1.py::test_nope"
    only = "def test_a():\n    assert False\n"
    res = W.prune_witness(only, ["test_w1.py::test_a"])
    assert res.fault == "no test left after pruning"


def test_prune_eligible_rules():
    bad = run_of(exit_code=1, failing_test_ids=("a.py::t",))
    assert W.prune_eligible([bad, run_of(), run_of()])
    assert not W.prune_eligible([run_of(), run_of(), run_of()])
    assert not W.prune_eligible([run_of(exit_code=2, failing_test_ids=("a.py::t",))])
    assert not W.prune_eligible([run_of(exit_code=None, timed_out=True, failing_test_ids=("a",))])
    assert not W.prune_eligible([bad, run_of(skipped=1)])


def test_prune_card_drops_only_fully_pruned_situations():
    card = ["one", "two", "three"]
    assert W.prune_card(card, ["test_s2_x"]) == ["one", "three"]
    assert W.prune_card(card, ["test_s2_x"], kept_test_names=["test_s2_y"]) == card
    assert W.prune_card(card, ["test_other"]) == card
    assert W.prune_card(card, []) == card


def test_judge_validity_needs_three_runs():
    ok, why = W.judge_validity([run_of(), run_of()])
    assert not ok and "3 runs" in why


# ---------------------------------------------------------------------------
# Property 18
# ---------------------------------------------------------------------------

runs_st = st.builds(
    run_of,
    exit_code=st.one_of(st.none(), st.integers(0, 5)),
    executed=st.integers(0, 3),
    skipped=st.integers(0, 2),
    deselected=st.integers(0, 2),
    failing_test_ids=st.lists(st.sampled_from(["f.py::a", "f.py::b"]), max_size=2).map(tuple),
    timed_out=st.booleans(),
)


@settings(max_examples=100, deadline=None)
@given(st.lists(runs_st, max_size=4))
def test_property_18_validity_rule(runs):
    # Feature: planter, Property 18: A witness is valid only when it is stable on the base commit
    # **Validates: Requirements 7.1, 7.3, 7.4**
    ok, why = W.judge_validity(runs)
    expected = len(runs) == 3 and all(
        r.exit_code == 0 and r.executed >= 1 and r.skipped == 0 and r.deselected == 0
        and not r.timed_out and not r.failing_test_ids
        for r in runs
    )
    assert ok == expected
    assert (why == "") == ok and len(why) <= 300


@settings(max_examples=100, deadline=None)
@given(st.sets(st.integers(0, 5)), st.sets(st.integers(0, 5), min_size=1))
def test_property_18_pruning_rule(bad, extra):
    # Feature: planter, Property 18: A witness is valid only when it is stable on the base commit
    # **Validates: Requirements 7.8, 7.9, 7.10, 7.11**
    names = [f"test_s{i}_x" for i in range(6)]
    src = "".join(f"def {n}():\n    assert {i} >= 0  # keep {i}\n\n\n" for i, n in enumerate(names))
    ids = [f"w.py::{names[i]}" for i in sorted(bad)]
    res = W.prune_witness(src, ids)
    if not ids:
        assert res.fault
        return
    if len(bad) == 6:
        assert res.fault == "no test left after pruning"
        return
    assert res.fault == ""
    ast.parse(res.source)
    expected = "".join(
        ("\n\n" if i in bad else f"def {n}():\n    assert {i} >= 0  # keep {i}\n\n\n")
        for i, n in enumerate(names)
    )
    assert res.source == expected
    assert set(res.pruned_ids) == set(ids)
    # an id that maps to no node is a fault
    assert W.prune_witness(src, [*ids, "w.py::test_missing"]).fault.startswith("cannot prune")
    # card rule: situation k is dropped when its (only) test was pruned
    card = [f"s{i}" for i in range(1, 6)]
    pruned = [names[i] for i in sorted(bad) if i >= 1]
    kept = [names[i] for i in range(6) if i not in bad]
    assert W.prune_card(card, pruned, kept) == [c for k, c in enumerate(card, 1) if k not in bad]


@settings(max_examples=100, deadline=None)
@given(st.binary(max_size=200))
def test_property_18_source_rule_total(data):
    # Feature: planter, Property 18: A witness is valid only when it is stable on the base commit
    # **Validates: Requirements 6.5**
    out = W.check_witness_source(data)
    assert out is None or isinstance(out, str)
    if out is None:
        assert any(
            isinstance(n, ast.FunctionDef) and n.name.startswith("test_")
            or isinstance(n, ast.AsyncFunctionDef) and n.name.startswith("test_")
            or isinstance(n, ast.ClassDef) and n.name.startswith("Test")
            for n in ast.parse(data.decode("utf-8")).body
        )


@settings(max_examples=100, deadline=None)
@given(st.one_of(st.none(), st.binary(max_size=100), st.lists(st.text(max_size=30), max_size=35).map(
    lambda xs: json.dumps({"situations": xs}).encode("utf-8"))))
def test_property_18_card_rule(data):
    # Feature: planter, Property 18: A witness is valid only when it is stable on the base commit
    # **Validates: Requirements 6.9**
    out = W.check_card(data)
    if out is not None:
        assert 1 <= len(out) <= 30
        assert all(len(s) <= 200 and "\n" not in s and "\r" not in s for s in out)


@settings(max_examples=10, deadline=None)
@given(st.booleans())
def test_property_18_runner_on_real_tree_is_stable(flag):
    # Feature: planter, Property 18: A witness is valid only when it is stable on the base commit
    # **Validates: Requirements 7.1, 7.2**
    repo, sha = make_repo({"pkg/__init__.py": "", "pkg/mod.py": "VALUE = 1\n\n\ndef read():\n    return VALUE\n"})
    parent = Path(tempfile.mkdtemp(prefix="rr-test-wt-"))
    wt = parent / "wt"
    try:
        git(repo, "worktree", "add", "--detach", str(wt), sha)
        src = GREEN if flag else "def test_ok():\n    assert False\n"
        r = run_witnesses(wt, {"test_w1.py": src}, ["test_w1.py"], 120)["test_w1.py"]
        assert (r.exit_code == 0) == flag
    finally:
        git(repo, "worktree", "remove", "--force", str(wt), check=False)
        remove_tree(parent)
        remove_tree(repo)
