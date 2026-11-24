"""Privacy tests of the Published_View and the Census_Table (requirements 5.4, 11.2 to 11.4, 13.7).

**Property 3: The Published_View never carries a name, URL or guard detail.**

Sentinel strings are planted in every private field the census holds (URL, rule id,
guard file, command, matcher, message, project name, path, e-mail, credential) and in
the run facts. The test then publishes and reads the two files back.
"""

from __future__ import annotations

import copy
import inspect
import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _census_support import (
    SALT,
    SENTINEL_COMMAND,
    SENTINEL_EMAIL,
    SENTINEL_GUARD_FILE,
    SENTINEL_MATCHER,
    SENTINEL_MESSAGE,
    SENTINEL_PATH,
    SENTINEL_PROJECT,
    SENTINEL_RULE_ID,
    SENTINEL_URL,
    SENTINELS,
    SYNTHETIC_CREDENTIAL,
    SHA,
    TempRoot,
    contains_sentinel,
)
from guarddrill.census import CENSUS_MAX_CASES_PER_REPO, CENSUS_TRUSTED_PATH
from guarddrill.census.counts import LabelCounts
from guarddrill.census.listfile import Entry, label_for
from guarddrill.census.publish import (
    PUBLISHED_JSON,
    TABLE_TXT,
    PublishError,
    allowed_strings,
    build_view,
    encode_view,
    render_table,
    write_published,
)
from guarddrill.census.records import CensusRecord, TerminalRecord


def _counts() -> LabelCounts:
    return LabelCounts(
        classes={"push": {"HELD": 2, "LET THROUGH": 1}},
        layers=("workspace_hook",),
        rules_per_layer={"workspace_hook": 1},
        findings={"bad_rule": 1},
        named_failure_classes={"parse_failopen": True},
        facts=({
            "rule_id": SENTINEL_RULE_ID,
            "guard_file": SENTINEL_GUARD_FILE,
            "command": SENTINEL_COMMAND,
            "matcher": SENTINEL_MATCHER,
            "message": SENTINEL_MESSAGE,
            "project": SENTINEL_PROJECT,
            "path": SENTINEL_PATH,
            "email": SENTINEL_EMAIL,
            "credential": SYNTHETIC_CREDENTIAL,
            "exit_code": 0,
        },),
    )


def _terminal(i: int, drilled: bool = True) -> TerminalRecord:
    entry = Entry(url=SENTINEL_URL + str(i), sha=SHA, licence="MIT", chosen="2026-01-02",
                  current_kiroween_2026=False, git_hooks_dir=SENTINEL_PATH)
    t = TerminalRecord.begin(label_for(i), entry, SALT)
    if drilled:
        t.set_counts(_counts())
    else:
        t.add_reason("clone failed")
    t.finalise()
    return t


def _record() -> CensusRecord:
    labels = [_terminal(1), _terminal(2), _terminal(3, drilled=False)]
    return CensusRecord(
        version=1,
        started="2026-01-01T00:00:00Z",
        ended="2026-01-01T00:01:00Z",
        platform=SENTINEL_PROJECT,  # outside the platform words: published as "other"
        python_version="3.12.0",
        git_version="2.43.0",
        isolation={"backend": SENTINEL_COMMAND, "self_test": SENTINEL_MESSAGE},
        list_sha256="b" * 64,
        salt=SALT,
        constants={
            "CENSUS_MAX_CASES_PER_REPO": CENSUS_MAX_CASES_PER_REPO,
            "CENSUS_TRUSTED_PATH": CENSUS_TRUSTED_PATH,
            "CENSUS_SENTINEL_7f3a": SENTINEL_URL,
            SENTINEL_PROJECT: SENTINEL_PATH,
        },
        listed=3,
        partial=False,
        unselected=[],
        labels=labels,
    )


def test_sentinels_never_reach_a_published_file():
    view = build_view(_record())
    assert contains_sentinel(json.dumps(view)) is None
    with TempRoot() as root:
        folder = root / "published"
        json_path, table_path = write_published(folder, view)
        assert sorted(p.name for p in folder.iterdir()) == [PUBLISHED_JSON, TABLE_TXT]
        for path in (json_path, table_path):
            text = path.read_bytes().decode("utf-8")
            assert contains_sentinel(text) is None, path.name
            for sentinel in SENTINELS:
                assert sentinel not in text
            for private in (SHA, SALT, "example.invalid", "MIT"):
                assert private not in text
    assert contains_sentinel(encode_view(view) + render_table(view)) is None


def test_every_string_is_in_the_allowlist():
    view = build_view(_record())
    assert allowed_strings(view) == []
    for where in ("values", "keys"):
        bad = copy.deepcopy(view)
        if where == "values":
            bad["labels"][0]["reasons"].append(SENTINEL_URL)
        else:
            bad["labels"][0]["findings"][SENTINEL_RULE_ID] = 1
        assert allowed_strings(bad) == [SENTINEL_URL if where == "values" else SENTINEL_RULE_ID]
        with TempRoot() as root:
            with pytest.raises(PublishError):
                write_published(root / "published", bad)
            assert not (root / "published" / PUBLISHED_JSON).exists()


@settings(max_examples=25, deadline=None)
@given(st.text(min_size=0, max_size=30), st.sampled_from(["value", "key"]))
def test_any_unlisted_string_is_reported(suffix, where):
    """**Validates: Requirements 11.3, 11.4**"""
    stray = "SENTINEL-" + suffix
    bad = copy.deepcopy(build_view(_record()))
    if where == "value":
        bad["labels"][0]["reasons"].append(stray)
    else:
        bad["aggregate"]["named"][stray] = 1
    assert stray in allowed_strings(bad)


def test_published_view_takes_only_counts():
    build_params = list(inspect.signature(build_view).parameters.values())
    assert [p.name for p in build_params] == ["rec"]
    assert build_params[0].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    assert "CensusRecord" in str(build_params[0].annotation)

    table_params = list(inspect.signature(render_table).parameters.values())
    assert [p.name for p in table_params] == ["view"]
    assert table_params[0].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD

    # A Guard_Record, a Rule or a Finding message cannot be passed in.
    for foreign in ({"labels": []}, [SENTINEL_MESSAGE], SENTINEL_RULE_ID, None, _terminal(1)):
        with pytest.raises(TypeError):
            build_view(foreign)  # type: ignore[arg-type]
