"""Property 10: manifest validation accepts exactly the valid manifests."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.inputs import InputError
from redrabbit.manifest import ManifestEntry, parse_manifest

_STEM = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,20}", fullmatch=True)
_CRIT = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9.]{0,6}", fullmatch=True)
_DESC = st.text(
    alphabet=st.characters(blacklist_characters="\r\n", blacklist_categories=("Cs",)),
    min_size=1,
    max_size=30,
)

_FAULTS = (
    "none",
    "invalid_json",
    "not_object",
    "rabbits_not_list",
    "entry_not_object",
    "missing_key",
    "extra_key",
    "non_string_key",
    "unlisted_file",
    "unknown_diff",
    "duplicate_diff",
    "unknown_criterion",
    "empty_description",
    "newline_description",
    "bad_rabbit_id",
    "path_in_diff",
)


@st.composite
def st_manifest(draw):
    """Return (text, diff_names, criterion_ids, fault, token, expected_entries)."""
    stems = draw(st.lists(_STEM, min_size=1, max_size=5, unique_by=str.lower))
    crit_ids = draw(st.lists(_CRIT, min_size=1, max_size=4, unique=True))
    entries = [
        {
            "diff": stem + ".diff",
            "criterion": draw(st.sampled_from(crit_ids)),
            "description": draw(_DESC),
        }
        for stem in stems
    ]
    order = draw(st.permutations(range(len(entries))))
    entries = [entries[i] for i in order]
    names = [s + ".diff" for s in stems]
    fault = draw(st.sampled_from(_FAULTS))
    token = ""
    raw_text: str | None = None
    doc: object = {"rabbits": entries}
    target = draw(st.integers(0, len(entries) - 1))

    if fault == "invalid_json":
        raw_text = '{"rabbits": ['
    elif fault == "not_object":
        doc = [entries]
    elif fault == "rabbits_not_list":
        doc = {"rabbits": {"a": 1}}
    elif fault == "entry_not_object":
        entries[target] = "oops"
    elif fault == "missing_key":
        key = draw(st.sampled_from(["diff", "criterion", "description"]))
        del entries[target][key]
        token = f"entry {target + 1}"
    elif fault == "extra_key":
        entries[target]["bonus"] = "x"
        token = f"entry {target + 1}"
    elif fault == "non_string_key":
        key = draw(st.sampled_from(["diff", "criterion", "description"]))
        entries[target][key] = draw(st.sampled_from([1, None, ["a"]]))
        token = f"entry {target + 1}"
    elif fault == "unlisted_file":
        extra = "zz-extra.diff"
        names.append(extra)
        token = extra
    elif fault == "unknown_diff":
        entries[target]["diff"] = "zz-missing.diff"
        token = "zz-missing.diff"
    elif fault == "duplicate_diff":
        if len(entries) < 2:
            entries.append(dict(entries[0]))
        else:
            entries[1]["diff"] = entries[0]["diff"]
        token = entries[0]["diff"]
    elif fault == "unknown_criterion":
        entries[target]["criterion"] = "NOPE-9"
        token = "NOPE-9"
    elif fault == "empty_description":
        entries[target]["description"] = ""
        token = entries[target]["diff"]
    elif fault == "newline_description":
        sep = draw(st.sampled_from(["\n", "\r", "\r\n"]))
        entries[target]["description"] = "a" + sep + "b"
        token = entries[target]["diff"]
    elif fault == "bad_rabbit_id":
        bad = ".hidden.diff"
        names.append(bad)
        entries.append({"diff": bad, "criterion": crit_ids[0], "description": "d"})
        token = bad
    elif fault == "path_in_diff":
        bad = draw(st.sampled_from(["sub/x.diff", "sub\\x.diff"]))
        names.append(bad)
        entries[target]["diff"] = bad
        token = bad

    text = raw_text if raw_text is not None else json.dumps(doc)
    shuffled = draw(st.permutations(names))
    return text, list(shuffled), crit_ids, fault, token, entries


@settings(max_examples=100, deadline=None)
@given(st_manifest())
def test_manifest_validation_accepts_exactly_valid(case):
    # Feature: slice, Property 10: Manifest validation accepts exactly the valid manifests
    text, names, crit_ids, fault, token, entries = case
    if fault == "none":
        got = parse_manifest(text, names, crit_ids)
        assert got == tuple(
            ManifestEntry(e["diff"], e["criterion"], e["description"]) for e in entries
        )
        assert [e.diff for e in got] == [e["diff"] for e in entries]
    else:
        with pytest.raises(InputError) as info:
            parse_manifest(text, names, crit_ids)
        if token:
            msg = str(info.value)
            assert token in msg or repr(token) in msg


def test_same_criterion_on_several_entries_is_accepted():
    text = json.dumps(
        {
            "rabbits": [
                {"diff": "b.diff", "criterion": "1.1", "description": "x"},
                {"diff": "a.diff", "criterion": "1.1", "description": "y"},
            ]
        }
    )
    got = parse_manifest(text, ["a.diff", "b.diff"], ["1.1"])
    assert [e.diff for e in got] == ["b.diff", "a.diff"]
