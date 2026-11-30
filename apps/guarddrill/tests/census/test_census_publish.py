"""Tests of guarddrill.census.publish (requirements 11.1 to 11.10)."""

from __future__ import annotations

import copy

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import CENSUS_MAX_CASES_PER_REPO, CENSUS_TRUSTED_PATH
from guarddrill.census.counts import LabelCounts
from guarddrill.census.listfile import Entry, label_for
from guarddrill.census.publish import (
    PUBLISHED_JSON,
    TABLE_TXT,
    PublishError,
    ViewError,
    allowed_strings,
    build_view,
    decode_view,
    encode_view,
    render_table,
    write_published,
)
from guarddrill.census.records import CensusRecord, TerminalRecord

SALT = "0" * 64
URL = "https://example.invalid/secret-owner/secret-repo"
SHA = "a" * 40


def _counts(let_through=1):
    return LabelCounts(
        classes={"push": {"HELD": 2, "LET THROUGH": let_through}},
        layers=("workspace_hook",),
        rules_per_layer={"workspace_hook": 1},
        findings={"bad_rule": 1},
        named_failure_classes={"parse_failopen": True},
        facts=({"rule_id": "SECRET-RULE", "guard_file": ".kiro/hooks/secret.json", "exit_code": 0},),
    )


def _terminal(i, drilled=True):
    t = TerminalRecord.begin(
        label_for(i),
        Entry(url=URL + str(i), sha=SHA, licence="MIT", chosen="2026-01-02",
              current_kiroween_2026=False, git_hooks_dir=None),
        SALT,
    )
    if drilled:
        t.set_counts(_counts())
    else:
        t.add_reason("clone failed")
        t.add_reason("other")
    t.finalise()
    return t


def _record(n_drilled=2, n_failed=1, listed=None, partial=False):
    labels = [_terminal(i + 1) for i in range(n_drilled)]
    labels += [_terminal(n_drilled + i + 1, drilled=False) for i in range(n_failed)]
    return CensusRecord(
        version=1,
        started="2026-01-01T00:00:00Z",
        ended="2026-01-01T00:01:00Z",
        platform="linux",
        python_version="3.12.0",
        git_version="2.43.0",
        isolation={"backend": "bwrap", "self_test": "passed"},
        list_sha256="b" * 64,
        salt=SALT,
        constants={
            "CENSUS_MAX_CASES_PER_REPO": CENSUS_MAX_CASES_PER_REPO,
            "CENSUS_TRUSTED_PATH": CENSUS_TRUSTED_PATH,
        },
        listed=len(labels) if listed is None else listed,
        partial=partial,
        unselected=[],
        labels=labels,
    )


def test_view_has_no_stray_strings_and_no_private_data():
    view = build_view(_record())
    assert allowed_strings(view) == []
    text = encode_view(view) + render_table(view)
    for secret in ("secret-owner", "secret-repo", SHA, SALT, "SECRET-RULE", "secret.json", "MIT"):
        assert secret not in text
    assert [lab["label"] for lab in view["labels"]] == ["C01", "C02", "C03"]
    assert all(len(lab["commitment"]) == 64 for lab in view["labels"])


def test_build_view_takes_only_a_census_record():
    with pytest.raises(TypeError):
        build_view({"labels": []})


def test_allowed_strings_reports_a_stray_value_and_key():
    view = build_view(_record())
    bad = copy.deepcopy(view)
    bad["labels"][0]["reasons"].append(URL)
    bad["labels"][0]["findings"]["my-secret-key"] = 1
    assert URL in allowed_strings(bad)
    assert "my-secret-key" in allowed_strings(bad)
    with pytest.raises(PublishError):
        write_published("unused-never-created", bad)


def test_codec_round_trip_and_faulty_key_path():
    view = build_view(_record())
    assert decode_view(encode_view(view)) == view
    bad = copy.deepcopy(view)
    bad["aggregate"]["drilled"] = "two"
    with pytest.raises(ViewError) as err:
        decode_view(encode_view(bad))
    assert err.value.path == "aggregate.drilled"
    bad = copy.deepcopy(view)
    bad["labels"][1]["reasons"] = [SHA]
    with pytest.raises(ViewError) as err:
        decode_view(encode_view(bad))
    assert err.value.path == "labels[1].reasons[0]"


def test_table_shape_and_determinism():
    view = build_view(_record(partial=True, listed=5))
    table = render_table(view)
    assert table == render_table(view)
    assert table.endswith("\n") and not table.endswith("\n\n")
    assert not table.startswith("\ufeff")
    assert "\t" not in table and "\r" not in table
    assert all(len(line) <= 100 for line in table.split("\n"))
    for needle in ("HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN", "Labels with LET THROUGH",
                   "parse_failopen", "clone failed", "exit code 2", "offline replay",
                   "counts once under each", "Unselected: 2", "C03  DID NOT RUN"):
        assert needle in table


def test_opt_out_line_is_published(tmp_path):
    record = _record()
    record.isolation["landlock"] = {"mode": "opt-out", "abi": 0}
    view = build_view(record)
    json_path, table_path = write_published(tmp_path / "published", view)
    assert decode_view(json_path.read_bytes())["isolation"]["landlock"] == {
        "mode": "opt-out", "abi": 0}
    assert "landlock: not applied (opt-out, kernel without landlock)" in table_path.read_text()
    record.isolation["landlock"] = {"mode": "required", "abi": 3}
    assert "landlock: not applied" not in render_table(build_view(record))


def test_write_published_writes_exactly_two_files(tmp_path):
    view = build_view(_record())
    folder = tmp_path / "published"
    json_path, table_path = write_published(folder, view)
    assert sorted(p.name for p in folder.iterdir()) == [PUBLISHED_JSON, TABLE_TXT]
    assert decode_view(json_path.read_bytes()) == view
    assert table_path.read_bytes() == render_table(view).encode("utf-8")
    (folder / "extra.txt").write_text("x", encoding="utf-8")
    with pytest.raises(PublishError):
        write_published(folder, view)


@settings(max_examples=25, deadline=None)
@given(st.integers(0, 4), st.integers(0, 3), st.booleans())
def test_round_trip_property(n_drilled, n_failed, partial):
    """**Validates: Requirements 11.3, 11.6**"""
    if n_drilled + n_failed == 0:
        return
    view = build_view(_record(n_drilled, n_failed, listed=n_drilled + n_failed + 2, partial=partial))
    assert allowed_strings(view) == []
    again = decode_view(encode_view(view))
    assert again == view
    assert render_table(again) == render_table(view)
