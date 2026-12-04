"""Parity with the four committed records (milestone 1): each recorded rabbit, applied to the pin by the
drill, fails exactly the tests that the record of each arm names, in a plain process (no container).

One test, ``tests/test_rr.py::RRCacheTest::test_getsizeof_replace_grow`` under rabbit 2.1, depends on
the random eviction of ``RRCache``: the record holds it in the examples arm and not in the full arm
(same suite, same command apart from ``-m``), and 13 of 30 local runs of it failed. The manifest lists
it as ``optional`` for 2.1; every other id must match exactly, and nothing outside the record may fail.
"""

from __future__ import annotations

import pytest

from livedrill import ctmutate

from ctsupport import run_worker

PROMISES = ("1.1", "2.1", "3.1", "4.1")


@pytest.mark.parametrize("arm", ["examples", "full"])
@pytest.mark.parametrize("promise", PROMISES)
def test_each_recorded_rabbit_fails_exactly_the_recorded_tests(ct_pin, ct_ctx, promise: str, arm: str) -> None:
    mutant = ctmutate.recorded_mutant(ct_pin, promise)
    gate = run_worker(ct_ctx, arm, mutant.file, mutant.edited)
    row = ct_pin.recorded[promise]
    want, optional = set(row["failing"][arm]), set(row["optional"])
    live = set(gate["failing"])
    assert gate["verdict"] == "CAUGHT" and gate["exit_code"] == 1
    assert gate["selected"] == gate["executed"] == 360
    assert live - optional == want - optional, sorted(live ^ want)
    assert live <= set(row["failing"]["examples"]) | set(row["failing"]["full"])


def test_the_recorded_diffs_stay_inside_their_pinned_functions(ct_pin) -> None:
    for promise in PROMISES:
        mutant = ctmutate.recorded_mutant(ct_pin, promise)
        p = ct_pin.promises[promise]
        base = ct_pin.files[p.file]
        assert mutant.recorded and mutant.edited != base
        assert ctmutate.compare(base, mutant.edited, p)  # differs only inside the body
        assert mutant.diff == ct_pin.diffs[ct_pin.recorded[promise]["diff"]]
