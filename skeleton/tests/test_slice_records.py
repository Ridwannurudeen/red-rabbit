"""Property 9: the drill record round-trips."""

from __future__ import annotations

import copy
import dataclasses
import json

import pytest
from hypothesis import given, settings

from _slice_strategies import st_drill_record
from redrabbit.records import drill_record_from_dict, drill_record_to_dict

SETTINGS = settings(max_examples=100, deadline=None)


def _via_json(d: dict) -> dict:
    return json.loads(json.dumps(d))


# Feature: slice, Property 9: The drill record round-trips
@SETTINGS
@given(st_drill_record())
def test_round_trip_equals_record(record):
    """**Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.8, 6.9, 9.1, 9.2, 9.3, 9.4, 9.5**"""
    d = drill_record_to_dict(record)
    assert drill_record_from_dict(d) == record
    assert drill_record_from_dict(_via_json(d)) == record


def test_legacy_settings_without_engine_load_as_v2():
    from redrabbit.records import ReviewerSettings, _reviewer_settings_from_dict, _reviewer_settings_to_dict

    d = _reviewer_settings_to_dict(ReviewerSettings("a", {}, ["read_file"], [], 1.0))
    assert d["engine"] == "v3"
    del d["engine"]
    assert _reviewer_settings_from_dict(d).engine == "v2"


# Feature: slice, Property 9: The drill record round-trips
@SETTINGS
@given(st_drill_record())
def test_legacy_dict_without_criteria_and_identity(record):
    """**Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.8, 6.9, 9.1, 9.2, 9.3, 9.4, 9.5**"""
    d = _via_json(drill_record_to_dict(record))
    del d["criteria"]
    if d["reviewer_settings"] is not None:
        for key in ("kind", "config_path", "config_sha256"):
            del d["reviewer_settings"][key]
    loaded = drill_record_from_dict(d)
    assert loaded.criteria == []
    if record.reviewer_settings is None:
        assert loaded.reviewer_settings is None
    else:
        rs = loaded.reviewer_settings
        assert (rs.kind, rs.config_path, rs.config_sha256) == ("built-in", None, None)
        assert dataclasses.replace(
            rs, kind=record.reviewer_settings.kind,
            config_path=record.reviewer_settings.config_path,
            config_sha256=record.reviewer_settings.config_sha256,
        ) == record.reviewer_settings


# Feature: slice, Property 9: The drill record round-trips
@SETTINGS
@given(st_drill_record())
def test_null_reviewer_settings(record):
    """**Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.8, 6.9, 9.1, 9.2, 9.3, 9.4, 9.5**"""
    record = dataclasses.replace(record, reviewer_settings=None)
    d = _via_json(drill_record_to_dict(record))
    assert d["reviewer_settings"] is None
    assert drill_record_from_dict(d).reviewer_settings is None
    del d["reviewer_settings"]
    assert drill_record_from_dict(d).reviewer_settings is None


# Feature: slice, Property 9: The drill record round-trips
@SETTINGS
@given(st_drill_record())
def test_repeated_criterion_id_raises(record):
    """**Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.8, 6.9, 9.1, 9.2, 9.3, 9.4, 9.5**"""
    d = _via_json(drill_record_to_dict(record))
    if not d["criteria"]:
        d["criteria"] = [{"id": "A", "text": "t", "source_line": 1}]
    d["criteria"].append(copy.deepcopy(d["criteria"][0]))
    with pytest.raises(ValueError):
        drill_record_from_dict(d)


# Feature: slice, Property 9: The drill record round-trips
@SETTINGS
@given(st_drill_record())
def test_user_identity_needs_path_and_hash(record):
    """**Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.8, 6.9, 9.1, 9.2, 9.3, 9.4, 9.5**"""
    base = _via_json(drill_record_to_dict(record))
    if base["reviewer_settings"] is None:
        base["reviewer_settings"] = _via_json(
            drill_record_to_dict(
                dataclasses.replace(record, reviewer_settings=_builtin_settings())
            )
        )["reviewer_settings"]
    bad_values = [
        {"config_path": None, "config_sha256": "a" * 64},
        {"config_path": "", "config_sha256": "a" * 64},
        {"config_path": ".kiro/agents/x.json", "config_sha256": None},
        {"config_path": ".kiro/agents/x.json", "config_sha256": "a" * 63},
        {"config_path": ".kiro/agents/x.json", "config_sha256": "A" * 64},
    ]
    for bad in bad_values:
        d = copy.deepcopy(base)
        d["reviewer_settings"].update(kind="user", **bad)
        with pytest.raises(ValueError):
            drill_record_from_dict(d)
    d = copy.deepcopy(base)
    d["reviewer_settings"]["kind"] = "other"
    with pytest.raises(ValueError):
        drill_record_from_dict(d)


def _builtin_settings():
    from redrabbit.records import ReviewerSettings

    return ReviewerSettings("a", {}, ["read_file"], [], 1.0)
