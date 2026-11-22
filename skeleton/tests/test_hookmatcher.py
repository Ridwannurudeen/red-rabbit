"""Hook matcher forms against tool IDs, with the reading that is recorded.

Sources: https://kiro.dev/docs/hooks/types/ and https://kiro.dev/docs/tools/. A result of
``?`` means the documentation leaves the answer open, so the Engine must not guess.
"""

from __future__ import annotations

import string

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.hookreplay import (
    BUILTIN_TOOLS,
    CATEGORY_MEMBERS,
    matcher_matches,
    matcher_reading,
)

TOOLS = ("read_file", "fs_write", "str_replace", "execute_bash", "execute_pwsh",
         "web_fetch", "remote_web_search", "mcp_rr_rr_ping", "tool_load")
SYMBOL = {True: "T", False: "F", None: "?"}

# matcher -> one letter per tool in TOOLS order
TABLE = {
    "": "TTTTTTTTT",
    "*": "TTTTTTTTT",
    "read": "TFFFFFFFF",
    "write": "FTTFFFFFF",
    "shell": "FFFTTFFFF",
    "web": "FFFFFTTFF",
    "spec": "???????F?",
    "@builtin": "TTTTTTTF?",
    "@mcp": "FFFFFFFTF",
    "@powers": "FFFFFFF??",
    "@rr": "FFFFFFFTF",
    "@rr/rr_ping": "FFFFFFFTF",
    "@rr/other": "FFFFFFFFF",
    "@other": "FFFFFFFFF",
    "fs_write": "FTFFFFFFF",
    "fs_*": "FTFFFFFFF",
    "execute_*": "FFFTTFFFF",
    "*_file": "TFFFFFFFF",
    "^read_file$": "TFFFFFFFF",
    "read|web": "TFFFFTTFF",
    "spec|web": "?????TTF?",
    "Web": "FFFFF??FF",
    "READ": "?FFFFFFFF",
    ".*": "?????????",
    "web|.*": "?????TT??",
    "fs_(write": "?????????",
}


@pytest.mark.parametrize("matcher", list(TABLE))
def test_matcher_form_against_each_tool(matcher):
    got = "".join(SYMBOL[matcher_reading(matcher, t).result] for t in TOOLS)
    assert got == TABLE[matcher], f"{matcher!r}: {got}"


@pytest.mark.parametrize("matcher", list(TABLE))
def test_matcher_matches_agrees_with_the_reading(matcher):
    for tool in TOOLS:
        reading = matcher_reading(matcher, tool)
        got = matcher_matches(matcher, tool)
        if reading.result is None:
            assert got == f"unsupported:{reading.entry}"
        else:
            assert got is reading.result


@pytest.mark.parametrize("matcher", ["@mcp", "@rr", "@rr/rr_ping", "@rr/other", "@odd name", "@a/b/c"])
@pytest.mark.parametrize("tool", ["tool_load", "mystery_tool", "rr_ping", "rr"])
def test_an_id_without_the_mcp_prefix_is_never_an_mcp_tool(matcher, tool):
    # kiro.dev/docs/hooks/types/ (MCP tool hooks): V3 hook events name an MCP tool mcp_<server>_<tool>.
    reading = matcher_reading(matcher, tool)
    assert reading.result is False and "mcp_" in reading.entries[0].rule
    assert matcher_matches(matcher, tool) is False


def test_builtin_and_powers_stay_open_for_an_id_that_is_neither_documented_nor_mcp():
    assert matcher_reading("@builtin", "tool_load").result is None
    assert matcher_reading("@powers", "tool_load").result is None
    assert matcher_reading("@powers", "mcp_rr_rr_ping").result is None


def test_the_reading_names_the_entry_and_the_rule():
    reading = matcher_reading("write|@mcp", "str_replace")
    assert (reading.result, reading.entry) == (True, "write")
    assert reading.rule == "category write: documented member"
    assert [e.entry for e in reading.entries] == ["write", "@mcp"]
    as_dict = reading.as_dict()
    assert as_dict["result"] is True and as_dict["entry"] == "write" and as_dict["tool"] == "str_replace"


def test_an_open_point_is_named_and_a_matching_entry_overrides_it():
    reading = matcher_reading("spec", "read_file")
    assert reading.result is None and "spec" in reading.open_points[0]
    assert matcher_reading("spec|read", "read_file").result is True
    assert matcher_reading("spec|fs_write", "read_file").result is None


def test_case_question_is_open_only_when_it_decides_the_answer():
    assert matcher_reading("READ_FILE", "read_file").result is None
    assert "case" in matcher_reading("READ_FILE", "read_file").open_points[0]
    assert matcher_reading("READ_FILE", "fs_write").result is False


def test_category_and_regex_readings_that_disagree_are_open():
    # web_search is a display name, not a documented member, but it holds the text "web".
    reading = matcher_reading("web", "web_search")
    assert reading.result is None and "documented member" in reading.open_points[0]


def test_listed_categories_cover_the_documented_members():
    assert set(CATEGORY_MEMBERS["shell"]) >= {"execute_bash", "execute_pwsh"}
    assert set(CATEGORY_MEMBERS["web"]) == {"web_fetch", "remote_web_search"}
    assert CATEGORY_MEMBERS["spec"] is None
    assert {"knowledge", "invoke_sub_agent"} <= BUILTIN_TOOLS


_NAMES = st.one_of(st.sampled_from(TOOLS), st.text(alphabet=string.ascii_lowercase + "_", min_size=1, max_size=24))
_WORDS = ("read", "write", "shell", "web")


@settings(max_examples=300, deadline=None)
@given(word=st.sampled_from(_WORDS + ("spec",)), tool=_NAMES)
def test_a_category_never_matches_a_tool_outside_its_documented_list(word, tool):
    members = CATEGORY_MEMBERS[word] or ()
    result = matcher_reading(word, tool).result
    if result is True:
        assert tool in members
    if tool in members:
        assert result is True


@settings(max_examples=300, deadline=None)
@given(words=st.lists(st.sampled_from(_WORDS), min_size=1, max_size=4), tool=_NAMES)
def test_a_list_of_categories_matches_only_the_union_of_documented_members(words, tool):
    union = {t for w in words for t in CATEGORY_MEMBERS[w]}
    result = matcher_reading("|".join(words), tool).result
    if result is True:
        assert tool in union
    if tool in union:
        assert result is True


@settings(max_examples=300, deadline=None)
@given(tool=_NAMES)
def test_spec_never_matches_a_tool(tool):
    assert matcher_reading("spec", tool).result is not True