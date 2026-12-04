"""Fix round 1 of the cachetools drill: subtest identity, the import check, a non-zero worker exit,
the 360-of-360 rule for a clean arm, the slot after an unexpected error, and record parity.

Each test fails on the code of the first round (``d18b084``)."""

from __future__ import annotations

import pytest

from livedrill import config, ctconfig, ctdrill, ctworker
from livedrill.ctdrill import ratings
from livedrill.ctrunner import ArmRequest

from ctsupport import APP, run_worker
from test_ctdrill import gate
from test_shared_slots import FILE, SLOTS, Docker, Proc, runner

THREADING = ("tests/test_threading.py::ThreadingTest::test_cached_lock",
             "tests/test_threading.py::ThreadingTest::test_cachedmethod_lock",
             "tests/test_threading.py::ThreadingTest::test_cached_cond",
             "tests/test_threading.py::ThreadingTest::test_cachedmethod_cond")


class SubtestReport:  # the name that pytest gives its class: the observer tells it by name
    def __init__(self, nodeid: str, info: bool, outcome: str = "passed") -> None:
        self.nodeid, self.outcome = nodeid, outcome
        self.skipped = outcome == "skipped"
        self.context = type("Context", (), {"msg": None, "kwargs": {"info": repr(info)}})()


def observed(reports) -> ctworker.CtObserver:
    observer = ctworker.CtObserver()
    for report in reports:
        observer.pytest_runtest_logreport(report)
    return observer


def every_case(outcome: str = "passed") -> list[SubtestReport]:
    return [SubtestReport(n, info, outcome) for n in THREADING for info in (False, True)]


# ------------------------------------------------------------------ 2. subtest identity

def test_every_info_case_of_the_four_threading_tests_exactly_once_is_complete() -> None:
    assert observed(every_case()).subtests_complete() is True
    failed = every_case()
    failed[3] = SubtestReport(THREADING[1], True, "failed")
    assert observed(failed).subtests_complete() is True  # a failing case still ran


@pytest.mark.parametrize("damage", ["missing", "duplicate", "skipped", "failed-and-skipped", "wrong-case"])
def test_a_missing_duplicate_or_skipped_case_is_not_complete(damage: str) -> None:
    reports = every_case()
    if damage == "missing":
        del reports[5]
    elif damage == "duplicate":
        reports.append(SubtestReport(THREADING[0], False))
    elif damage == "skipped":
        reports[2] = SubtestReport(THREADING[1], False, "skipped")
    elif damage == "failed-and-skipped":  # a failed case must not hide a skipped one
        reports.append(SubtestReport(THREADING[0], True, "skipped"))
        reports[1] = SubtestReport(THREADING[0], True, "failed")
    else:
        reports[0] = SubtestReport(THREADING[0], True)  # info=True twice, info=False never
    assert observed(reports).subtests_complete() is False


def test_no_subtest_report_at_all_is_not_complete() -> None:
    assert ctworker.CtObserver().subtests_complete() is False


# ------------------------------------------------------------------ 4. the import check

def test_an_edit_whose_module_cannot_be_imported_is_did_not_run_never_caught(ct_ctx) -> None:
    # cached() imports _cached lazily; before the fix a failing import counted as a failing test.
    gate_ = run_worker(ct_ctx, "full", "src/cachetools/_cached.py", b"raise ImportError('rr')\n")
    assert gate_["verdict"] == "DID_NOT_RUN" and gate_["failing"] == []
    assert gate_["reason"] == config.REASONS["noreport"]


# ------------------------------------------------------------------ 5. the runner and the clean arm

class BadExit(Proc):
    status = 1

    def wait(self, timeout=None):
        super().wait(timeout)
        return self.status


class BadExitDocker(Docker):
    def popen(self, argv, **kwargs):
        proc = super().popen(argv, **kwargs)
        proc.__class__ = BadExit
        return proc


def test_a_non_zero_worker_exit_status_makes_the_arm_did_not_run() -> None:
    docker = BadExitDocker()  # the result line says CAUGHT or ESCAPED, the worker exited 1
    ct = runner(docker)
    out = ct.run_arms([ArmRequest("clean", "examples", None, None), ArmRequest("mutant", "full", FILE, "x\n")])
    for g in (out.phases["clean"][0], out.phases["mutant"][0]):
        assert g["verdict"] == "DID_NOT_RUN" and g["reason"] == config.REASONS["failed"]
    assert sorted(ct.allocator.free) == sorted(SLOTS)


def test_a_clean_arm_is_rated_only_when_360_were_selected_and_executed() -> None:
    arms = [a for a, _ in ctconfig.GATES]
    mutant = [gate(a, "CAUGHT") for a in arms]
    for selected, executed in ((359, 359), (360, 0), (360, 359), (361, 361)):
        clean = [{**gate(a, "ESCAPED"), "selected": selected, "executed": executed} for a in arms]
        assert [r["rating"] for r in ratings({"clean": clean, "mutant": mutant})] == ["NOT RATED", "NOT RATED"]
    clean = [gate(a, "ESCAPED") for a in arms]
    assert [r["rating"] for r in ratings({"clean": clean, "mutant": mutant})] == ["AWAKE", "AWAKE"]
    assert ctconfig.ROSTER_COUNT == 360


class Boom(Docker):
    def popen(self, argv, **kwargs):
        raise ValueError("unexpected")


def test_the_slot_is_returned_after_an_unexpected_error_once_cleanup_is_confirmed() -> None:
    ct = runner(Boom())
    with pytest.raises(ValueError):
        ct.run_arms([ArmRequest("clean", "examples", None, None)])
    assert sorted(ct.allocator.free) == sorted(SLOTS)


def test_the_slot_stays_held_after_an_unexpected_error_when_cleanup_is_not_confirmed() -> None:
    ct = runner(Boom(absent=False))
    with pytest.raises(ValueError):
        ct.run_arms([ArmRequest("clean", "examples", None, None)])
    assert len(ct.allocator.free) == 1


# ------------------------------------------------------------------ 3. record parity

def test_matches_is_true_only_on_exact_equality_and_the_flaky_id_is_a_known_variation(ct_pin) -> None:
    examples = ct_pin.recorded["2.1"]["failing"]["examples"]
    full = ct_pin.recorded["2.1"]["failing"]["full"]
    assert len(examples) == 7 and len(full) == 6
    out = ctdrill.compare_record(ct_pin, "2.1", [gate("examples", "CAUGHT", full), gate("full", "CAUGHT", full)])
    assert [(a["matches"], a["result"]) for a in out["arms"]] == [(False, "known variation"), (True, "match")]
    out = ctdrill.compare_record(ct_pin, "2.1", [gate("examples", "CAUGHT", examples), gate("full", "CAUGHT", examples)])
    assert [(a["matches"], a["result"]) for a in out["arms"]] == [(True, "match"), (False, "known variation")]
    out = ctdrill.compare_record(ct_pin, "2.1", [gate("examples", "CAUGHT", full[1:]), gate("full", "ESCAPED")])
    assert [(a["matches"], a["result"]) for a in out["arms"]] == [(False, "differs"), (False, "differs")]


def test_a_rabbit_with_no_reviewed_variation_has_no_known_variation(ct_pin) -> None:
    want = ct_pin.recorded["1.1"]["failing"]["full"]
    out = ctdrill.compare_record(ct_pin, "1.1", [gate("examples", "CAUGHT", want[:0]), gate("full", "CAUGHT", want)])
    assert [(a["matches"], a["result"]) for a in out["arms"]] == [(False, "differs"), (True, "match")]


def test_the_notice_acknowledges_the_upstream_excerpts_of_the_page_data() -> None:
    notice = (APP / "cachetools-context" / "NOTICE.md").read_text(encoding="utf-8")
    assert "page-data.json" in notice and "excerpts" in notice and "MIT" in notice
