"""Tests of guarddrill.census.listfile (requirements 1.1 to 1.12)."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import CENSUS_MAX_LIST_BYTES, CENSUS_MAX_LIST_ENTRIES
from guarddrill.census.listfile import (
    CensusList,
    Entry,
    ListError,
    canonical_json,
    copying_allowed,
    label_for,
    parse_list,
    print_list,
)

SHA = "a" * 40


def entry(**over):
    d = {
        "url": "https://github.com/owner/repo",
        "sha": SHA,
        "licence": "MIT",
        "chosen": "2025-11-19",
        "current_kiroween_2026": False,
    }
    d.update(over)
    return {k: v for k, v in d.items() if v is not ...}


def doc(*entries, version=1):
    return json.dumps({"version": version, "entries": list(entries)}).encode("utf-8")


def err(data) -> ListError:
    with pytest.raises(ListError) as info:
        parse_list(data)
    return info.value


def test_valid_list_parses():
    lst = parse_list(doc(entry(), entry(sha="b" * 40, git_hooks_dir="tools/hooks")))
    assert len(lst.entries) == 2
    assert lst.entries[0].git_hooks_dir is None
    assert lst.entries[1].git_hooks_dir == "tools/hooks"
    assert lst.entries[0].current_kiroween_2026 is False


@pytest.mark.parametrize("bad", [b"\xff\xfe", b"{", b"[]", b"3"])
def test_bad_bytes_json_or_shape(bad):
    assert err(bad).path == ""


def test_deep_nesting_rejected():
    assert err(b"[" * 100000 + b"]" * 100000).path == ""


def test_size_limit():
    assert err(b" " * (CENSUS_MAX_LIST_BYTES + 1)).path == ""


@pytest.mark.parametrize("v", [2, "1", True, None])
def test_version(v):
    assert err(doc(entry(), version=v)).path == "version"


def test_entry_count_bounds():
    assert err(doc()).path == "entries"
    many = [entry(sha=f"{i:040x}") for i in range(CENSUS_MAX_LIST_ENTRIES + 1)]
    assert err(doc(*many)).path == "entries"


def test_unknown_key_and_label_key_rejected():
    assert err(doc(entry(extra=1))).path == "entries[0].extra"
    assert err(doc(entry(label="C01"))).path == "entries[0].label"


@pytest.mark.parametrize("key", ["url", "sha", "licence", "chosen"])
def test_missing_required_key(key):
    assert err(doc(entry(**{key: ...}))).path == f"entries[0].{key}"


@pytest.mark.parametrize(
    "url",
    [
        "https://user@github.com/o/r",
        "https://github.com:443/o/r",
        "https://github.com/o/r?x=1",
        "https://github.com/o/r#f",
        "https://github.com/o/r/",
        "https://GitHub.com/o/r",
        "https://github.com/o",
        "https://github.com/o/r/x",
        "https://github.com/o/r s",
        "github.com/o/r",
        5,
    ],
)
def test_bad_url_forms(url):
    assert err(doc(entry(), entry(url=url, sha="b" * 40))).path == "entries[1].url"


@pytest.mark.parametrize("scheme", ["file", "http", "ssh", "git", "ext"])
def test_forbidden_scheme_names_position_and_scheme(scheme):
    e = err(doc(entry(), entry(url=f"{scheme}://host/o/r", sha="b" * 40)))
    assert e.path == "entries[1].url"
    assert scheme in str(e) and "2" in str(e)


@pytest.mark.parametrize("sha", ["a" * 39, "a" * 41, "A" * 40, "g" * 40, "", 7])
def test_bad_sha(sha):
    assert err(doc(entry(sha=sha))).path == "entries[0].sha"


@pytest.mark.parametrize("lic", ["", "x" * 65, "MIT License", "M/T", 3])
def test_bad_licence(lic):
    assert err(doc(entry(licence=lic))).path == "entries[0].licence"


def test_licence_none_accepted():
    assert parse_list(doc(entry(licence="none"))).entries[0].licence == "none"


@pytest.mark.parametrize("d", ["2025-1-01", "2025-02-30", "20251119", "2025-11-19T00", 5])
def test_bad_date(d):
    assert err(doc(entry(chosen=d))).path == "entries[0].chosen"


@pytest.mark.parametrize(
    "p",
    ["", "/abs", "a//b", "./a", "a/./b", "../a", "a/..", "a/", "C:/x", "c:x", "a\\b", "x" * 201, 4, None],
)
def test_bad_git_hooks_dir(p):
    assert err(doc(entry(git_hooks_dir=p))).path == "entries[0].git_hooks_dir"


def test_hooks_dir_length_boundary():
    ok = "a" * 200
    assert parse_list(doc(entry(git_hooks_dir=ok))).entries[0].git_hooks_dir == ok


def test_duplicate_url_and_sha_names_both_positions():
    e = err(doc(entry(), entry(sha="b" * 40), entry()))
    assert e.path == "entries[2]"
    assert "1" in str(e) and "3" in str(e)


def test_same_url_different_sha_allowed():
    assert len(parse_list(doc(entry(), entry(sha="b" * 40))).entries) == 2


def test_missing_kiroween_flag_is_rejected():
    assert err(doc(entry(current_kiroween_2026=...))).path == "entries[0].current_kiroween_2026"


def test_true_kiroween_flag_is_rejected():
    assert err(doc(entry(current_kiroween_2026=True))).path == "entries[0].current_kiroween_2026"


@pytest.mark.parametrize("v", [0, 1, "false", None])
def test_non_boolean_kiroween_flag_is_rejected(v):
    assert err(doc(entry(current_kiroween_2026=v))).path == "entries[0].current_kiroween_2026"


def test_kiroween_flag_error_names_the_path():
    assert err(doc(entry(), entry(sha="b" * 40, current_kiroween_2026=True))).path == (
        "entries[1].current_kiroween_2026"
    )


def test_labels_and_copying():
    assert label_for(1) == "C01"
    assert label_for(9) == "C09"
    assert label_for(100) == "C100"
    with pytest.raises(ValueError):
        label_for(0)
    assert copying_allowed("MIT") is True
    assert copying_allowed("mit") is False
    for lic in ("none", "NOASSERTION", "Other", "CC-BY-NC-4.0", "BUSL-1.1", "SSPL-1.0"):
        assert copying_allowed(lic) is False


def test_canonical_json_form():
    text = canonical_json({"b": 1, "a": ["é"]})
    assert text == '{\n  "a": [\n    "é"\n  ],\n  "b": 1\n}\n'
    assert not text.encode("utf-8").startswith(b"\xef\xbb\xbf")
    assert "\r" not in text


def test_print_is_canonical_and_roundtrips():
    lst = parse_list(doc(entry(), entry(sha="b" * 40, git_hooks_dir="h")))
    text = print_list(lst)
    assert "\r" not in text and text.endswith("}\n") and not text.endswith("\n\n")
    assert '"current_kiroween_2026": false' in text
    assert parse_list(text.encode("utf-8")) == lst
    assert print_list(parse_list(text.encode("utf-8"))) == text


_name = st.text(alphabet="abcXYZ019._-", min_size=1, max_size=8)
_entry = st.builds(
    Entry,
    url=st.builds(lambda h, o, r: f"https://{h}.com/{o}/{r}", _name.map(lambda s: "h" + "".join(c for c in s.lower() if c.isalnum())), _name, _name),
    sha=st.text(alphabet="0123456789abcdef", min_size=40, max_size=40),
    licence=st.sampled_from(["MIT", "none", "Apache-2.0", "GPL-3.0-only"]),
    chosen=st.dates().map(lambda d: d.strftime("%Y-%m-%d") if d.year >= 1000 else "2025-01-01"),
    current_kiroween_2026=st.just(False),
    git_hooks_dir=st.one_of(st.none(), st.lists(_name.filter(lambda s: s not in (".", "..")), min_size=1, max_size=3).map("/".join)),
)


@settings(max_examples=10, deadline=None)
@given(st.lists(_entry, min_size=1, max_size=5, unique_by=lambda e: (e.url, e.sha)))
def test_print_parse_roundtrip_property(entries):
    lst = CensusList(entries=tuple(entries))
    assert parse_list(print_list(lst).encode("utf-8")) == lst
