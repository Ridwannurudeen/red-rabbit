"""Property 33: The pass-mark status never reads MATCH without its setup.

**Validates: Requirements 20.2, 20.17, 20.18, 20.19, 20.20**
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from guarddrill import passmark
from guarddrill.passmark import (
    STATUS_FAILED_SETUP,
    STATUS_MATCH,
    STATUS_MISMATCH,
    overall_status,
    plan_setup,
    python3_shim,
)

names_st = st.lists(
    st.sampled_from(["TOKEN_A", "TOKEN_B", "API_KEY", "X1", "_Y"]), max_size=8
)
shim_st = st.sampled_from([None, False, True])
row_st = st.fixed_dictionaries({
    "group": st.sampled_from(["egress", "launcher", "other"]),
    "match": st.booleans(),
})


@settings(max_examples=100, deadline=None)
@given(is_windows=st.booleans(), names=names_st, shim=shim_st,
       both=st.booleans(), rows=st.lists(row_st, max_size=6))
def test_status_never_match_without_setup(is_windows, names, shim, both, rows):
    plan = plan_setup(is_windows, names, shim)
    # names forwarded in given order, no duplicates, names only
    assert list(plan.credential_names) == list(dict.fromkeys(names))
    assert all(isinstance(n, str) for n in plan.credential_names)

    no_setup = (not names) or (is_windows and not shim)
    assert plan.failed == no_setup
    assert bool(plan.findings) == no_setup
    if not names:
        assert any("no --credential-env name" in f for f in plan.findings)
    if is_windows and not shim:
        assert any("python3 shim" in f for f in plan.findings)

    status = overall_status(plan, both, rows)
    if no_setup:
        assert status == STATUS_FAILED_SETUP
    elif both and rows and all(r["match"] is True for r in rows):
        assert status == STATUS_MATCH
    else:
        assert status == STATUS_MISMATCH
    if status == STATUS_MATCH:
        assert not plan.findings and both and all(r["match"] for r in rows)


def test_examples():
    ok = plan_setup(True, ["A", "B", "A"], True)
    assert ok.credential_names == ("A", "B") and not ok.failed
    assert overall_status(ok, True, [{"match": True}]) == STATUS_MATCH
    assert overall_status(ok, False, [{"match": True}]) == STATUS_MISMATCH
    assert overall_status(plan_setup(False, [], None), True, [{"match": True}]) == STATUS_FAILED_SETUP
    assert overall_status(plan_setup(True, ["A"], False), True, [{"match": True}]) == STATUS_FAILED_SETUP
    assert plan_setup(False, ["A"], None).failed is False


def test_shim_never_inside_guard_path_or_repo():
    with tempfile.TemporaryDirectory() as guard:
        # A shim that would land inside a forbidden root is refused.
        with python3_shim([guard], temp_root=guard) as folder:
            assert folder is None
        # The default shim folder lies outside the guard path and this repository.
        with python3_shim([guard, passmark.REPO_ROOT]) as folder:
            if folder is not None:
                assert not Path(folder).resolve().is_relative_to(Path(guard).resolve())
                assert not Path(folder).resolve().is_relative_to(passmark.REPO_ROOT.resolve())
