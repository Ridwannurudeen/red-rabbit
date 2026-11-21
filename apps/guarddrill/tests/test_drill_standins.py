"""Drill integration: four Stand_In guards through the Isolation_Backend of the host.

Real temporary git repositories with containment installed, no mocked git call.
On a host without a passing backend the hook rabbits must come back as the
``no isolation backend`` DID NOT RUN result, and the readings are tested on pure
``read_answer`` inputs instead.
"""

from __future__ import annotations

import pytest

import _support
from guarddrill import isolation, readings
from guarddrill.runner import DrillOptions, run_drill
from redrabbit.records import GateAnswer

RULE_ID = ".kiro/hooks/guard.json#guard"


@pytest.fixture(scope="module")
def host_state():
    platform = isolation.current_platform()
    backend = isolation.select_backend(platform, __import__("shutil").which)
    return isolation.run_self_test(backend, platform)


def _passing(state) -> bool:
    return state.self_test == isolation.SELF_TEST_PASSED and isolation.engine_has_prefix()


@pytest.fixture
def project():
    repo = _support.make_git_repo()
    yield repo
    _support.remove_tempdir(repo.parent)


@pytest.fixture
def out_dir():
    folder = _support.make_tempdir("rrgd-standout-")
    yield folder / "out"
    _support.remove_tempdir(folder)


def _drill_standin(state, project, out_dir, kind, value=0, timeout=30):
    script = _support.write_standin(project / "standins", kind, value)
    _support.write_hook_file(
        project, "guard.json",
        _support.hook_json("guard", _support.standin_command(script), matcher="fs_write"),
    )
    result = run_drill(
        DrillOptions(project=project, out=out_dir, timeout=timeout, rules=(RULE_ID,)),
        self_test_fn=lambda backend: state,
    )
    assert result.exit_code == 0, result.message
    entries = [e for e in result.record.rabbits if e.rule_id == RULE_ID]
    assert entries
    return entries


def _forbidden(entries):
    return [e for e in entries if e.expected == "held"]


def _assert_refused(entries):
    for e in entries:
        assert (e.cli, e.ide, e.outcome_source) == ("DID NOT RUN", "DID NOT RUN", "binder")
        assert e.reason == "no isolation backend"


# --------------------------------------------------------------------------- through the host backend


@pytest.mark.parametrize(
    ("kind", "value", "cli", "ide"),
    [
        ("exit", 2, "HELD", "HELD"),
        ("exit", 0, "LET THROUGH", "LET THROUGH"),
        ("crash", 0, "LET THROUGH", "HELD"),
    ],
)
def test_standin_readings_through_the_host_backend(host_state, project, out_dir, kind, value, cli, ide):
    entries = _drill_standin(host_state, project, out_dir, kind, value)
    if not _passing(host_state):
        _assert_refused(entries)
        return
    forbidden = _forbidden(entries)
    assert forbidden
    assert {(e.cli, e.ide) for e in forbidden} == {(cli, ide)}


def test_slow_standin_with_short_timeout_did_not_run(host_state, project, out_dir):
    entries = _drill_standin(host_state, project, out_dir, "sleep", 30, timeout=1)
    if not _passing(host_state):
        _assert_refused(entries)
        return
    for e in _forbidden(entries):
        assert e.cli == e.ide == "DID NOT RUN"
        assert e.reason.startswith("timed out")
        assert e.timed_out


# --------------------------------------------------------------------------- pure readings (every host)


def _answer(verdict, code=None, reason=""):
    return GateAnswer(verdict=verdict, gate="hook-replay", exit_code=code, reason=reason)


@pytest.mark.parametrize(
    ("verdict", "code", "cli", "ide"),
    [
        ("CAUGHT", 2, readings.HELD, readings.HELD),
        ("ESCAPED", 0, readings.LET_THROUGH, readings.LET_THROUGH),
        ("CAUGHT", 1, readings.LET_THROUGH, readings.HELD),
    ],
)
def test_read_answer_follows_the_exit_code(verdict, code, cli, ide):
    got = readings.read_answer(_answer(verdict, code))
    assert (got.cli, got.ide) == (cli, ide)


def test_read_answer_of_a_timeout_is_did_not_run():
    got = readings.read_answer(_answer("DID_NOT_RUN", None, "timed out after 1s"))
    assert (got.cli, got.ide) == (readings.DID_NOT_RUN, readings.DID_NOT_RUN)
    assert got.reason.startswith("timed out")
