"""Planter: the ``not_tested`` field of the Drill_Record (record half)."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings

from _slice_strategies import st_drill_record
from redrabbit.records import DrillRecord, drill_record_from_dict, drill_record_to_dict


def _minimal(**kw) -> DrillRecord:
    return DrillRecord(
        base_commit="a" * 40, spec_file="", spec_hash="", rabbits=[], answers={},
        baseline_answers={}, worktree_paths=[], planted_count=0, started_at="", ended_at="",
        commands=[], python_version="", pytest_version="", hypothesis_version="",
        git_version="", reviewer_answers_present=False, **kw,
    )


def test_record_without_not_tested_omits_the_key():
    d = drill_record_to_dict(_minimal())
    assert "not_tested" not in d
    assert json.dumps(d, sort_keys=True) == json.dumps(
        drill_record_to_dict(_minimal(not_tested={})), sort_keys=True
    )


def test_dict_without_the_key_loads_empty():
    d = drill_record_to_dict(_minimal())
    assert drill_record_from_dict(d).not_tested == {}


def test_non_empty_not_tested_is_written_and_loaded():
    rec = _minimal(not_tested={"1.1": "no witness"})
    d = drill_record_to_dict(rec)
    assert d["not_tested"] == {"1.1": "no witness"}
    assert drill_record_from_dict(d) == rec


@pytest.mark.parametrize("bad", [[], "x", None, {"a": 1}, {"a": None}, {"a": ["b"]}])
def test_bad_not_tested_raises(bad):
    d = drill_record_to_dict(_minimal())
    d["not_tested"] = bad
    with pytest.raises(ValueError, match="not_tested"):
        drill_record_from_dict(d)


# Feature: planter, Property 14: The Drill_Record round-trips with not_tested
@settings(max_examples=100, deadline=None)
@given(st_drill_record())
def test_round_trip_with_not_tested(record):
    """**Validates: Requirements 15.4, 15.5, 16.7, 16.8**"""
    d = json.loads(json.dumps(drill_record_to_dict(record)))
    assert drill_record_from_dict(d) == record
    if not record.not_tested:
        assert "not_tested" not in d
    d.pop("not_tested", None)
    assert drill_record_from_dict(d).not_tested == {}
