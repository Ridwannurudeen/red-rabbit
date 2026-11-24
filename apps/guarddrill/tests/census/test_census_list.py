"""Census_List tests (requirements 1.1 to 1.12, 7.9, 16.7).

Covers valid and invalid lists, the Kiroween flag, the Driver checklist parse
step (check 2 of Requirement 2.3), Labels by list position, and the codec.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import CENSUS_MAX_LIST_ENTRIES
from guarddrill.census import cli
from guarddrill.census.listfile import (
    CensusList,
    Entry,
    ListError,
    label_for,
    parse_list,
    print_list,
)

FLAG = "current_kiroween_2026"


def raw_entry(i: int = 0, **over) -> dict:
    d = {
        "url": f"https://example.invalid/owner{i}/repo{i}",
        "sha": f"{i:040x}",
        "licence": "MIT",
        "chosen": "2025-11-19",
        FLAG: False,
    }
    d.update(over)
    return {k: v for k, v in d.items() if v is not ...}


def doc_bytes(entries: list[dict]) -> bytes:
    return json.dumps({"version": 1, "entries": entries}).encode("utf-8")


def parse_error(data: bytes) -> ListError:
    with pytest.raises(ListError) as info:
        parse_list(data)
    return info.value


def checklist_args(tmp_path: Path, data: bytes, *extra: str) -> list[str]:
    list_file = tmp_path / "list.json"
    list_file.write_bytes(data)
    return ["--list", str(list_file), "--work", str(tmp_path / "work"),
            "--out", str(tmp_path / "out"), *extra]


# ------------------------------------------------------------- valid / invalid


def test_valid_list_parses_in_order():
    lst = parse_list(doc_bytes([raw_entry(0), raw_entry(1, git_hooks_dir="tools/hooks")]))
    assert [e.sha for e in lst.entries] == [f"{0:040x}", f"{1:040x}"]
    assert lst.entries[1].git_hooks_dir == "tools/hooks"
    assert all(e.current_kiroween_2026 is False for e in lst.entries)


@pytest.mark.parametrize("data", [b"", b"\xff\xfe", b"{", b"[]", b"null"])
def test_unreadable_or_wrongly_shaped_list_is_rejected(data):
    assert parse_error(data).path == ""


def test_empty_and_oversized_entry_lists_are_rejected():
    assert parse_error(doc_bytes([])).path == "entries"
    too_many = [raw_entry(i) for i in range(CENSUS_MAX_LIST_ENTRIES + 1)]
    assert parse_error(doc_bytes(too_many)).path == "entries"


@pytest.mark.parametrize(
    "over, path",
    [
        ({"url": "http://example.invalid/o/r"}, "entries[1].url"),
        ({"url": "file:///tmp/x"}, "entries[1].url"),
        ({"sha": "A" * 40}, "entries[1].sha"),
        ({"licence": ""}, "entries[1].licence"),
        ({"chosen": "2025-02-30"}, "entries[1].chosen"),
        ({"git_hooks_dir": "../x"}, "entries[1].git_hooks_dir"),
        ({"extra": 1}, "entries[1].extra"),
    ],
)
def test_invalid_entry_names_the_first_faulty_path(over, path):
    assert parse_error(doc_bytes([raw_entry(0), raw_entry(1, **over)])).path == path


def test_duplicate_url_and_sha_is_rejected():
    assert parse_error(doc_bytes([raw_entry(0), raw_entry(0)])).path == "entries[1]"


# ------------------------------------------------------------- Kiroween flag


def test_missing_kiroween_flag_is_rejected():
    e = parse_error(doc_bytes([raw_entry(0), raw_entry(1, **{FLAG: ...})]))
    assert e.path == f"entries[1].{FLAG}"


def test_true_kiroween_flag_is_rejected():
    assert parse_error(doc_bytes([raw_entry(0, **{FLAG: True})])).path == f"entries[0].{FLAG}"


@pytest.mark.parametrize("value", [0, 1, "false", "true", None, [], {}])
def test_non_boolean_kiroween_flag_is_rejected(value):
    assert parse_error(doc_bytes([raw_entry(0, **{FLAG: value})])).path == f"entries[0].{FLAG}"


def test_kiroween_flag_error_names_the_path():
    e = parse_error(doc_bytes([raw_entry(0), raw_entry(1), raw_entry(2, **{FLAG: True})]))
    assert e.path == f"entries[2].{FLAG}"
    assert f"entries[2].{FLAG}" in str(e)


def test_false_flag_prints_as_false_and_round_trips():
    lst = parse_list(doc_bytes([raw_entry(0)]))
    text = print_list(lst)
    assert f'"{FLAG}": false' in text
    assert parse_list(text.encode("utf-8")) == lst


# ------------------------------------------------------------- Driver checklist


def test_driver_checklist_rejects_a_list_with_a_true_flag(tmp_path):
    data = doc_bytes([raw_entry(0), raw_entry(1, **{FLAG: True})])
    with pytest.raises(cli.UsageError) as info:
        cli.parse_args(checklist_args(tmp_path, data))
    assert f"entries[1].{FLAG}" in str(info.value)
    assert not (tmp_path / "work").exists() and not (tmp_path / "out").exists()


def test_driver_checklist_rejects_a_list_with_a_missing_flag(tmp_path):
    data = doc_bytes([raw_entry(0, **{FLAG: ...})])
    with pytest.raises(cli.UsageError) as info:
        cli.parse_args(checklist_args(tmp_path, data))
    assert f"entries[0].{FLAG}" in str(info.value)
    assert not (tmp_path / "work").exists() and not (tmp_path / "out").exists()


def test_driver_checklist_accepts_a_list_with_false_flags(tmp_path):
    args = cli.parse_args(checklist_args(tmp_path, doc_bytes([raw_entry(0), raw_entry(1)])))
    assert args.census_list is not None and len(args.census_list.entries) == 2


# ------------------------------------------------------------- Labels


def test_labels_follow_list_position():
    assert [label_for(i) for i in (1, 2, 9, 10, 99, 100)] == [
        "C01", "C02", "C09", "C10", "C99", "C100"]
    for bad in (0, -1, True, "1"):
        with pytest.raises(ValueError):
            label_for(bad)


# Feature: census, Property 7: Labels follow list position and do not change under --only
@settings(max_examples=100, deadline=None)
@given(st.data())
def test_labels_do_not_change_under_only(data):
    n = data.draw(st.integers(min_value=1, max_value=12))
    picked = data.draw(st.lists(st.integers(min_value=1, max_value=n), max_size=n, unique=True))
    tmp = Path(tempfile.mkdtemp())
    try:
        entries = [raw_entry(i) for i in range(n)]
        only = [f"--only={label_for(p)}" for p in picked]
        plain = cli.parse_args(checklist_args(tmp, doc_bytes(entries)))
        narrowed = cli.parse_args(checklist_args(tmp, doc_bytes(entries), *only))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    assert narrowed.only == tuple(label_for(p) for p in picked)
    assert narrowed.census_list == plain.census_list
    # The Label of an entry is its 1-based position in the list, with or without --only.
    for position, e in enumerate(narrowed.census_list.entries, start=1):
        assert e.sha == f"{position - 1:040x}"
        assert label_for(position) == f"C{position:02d}"


@settings(max_examples=100, deadline=None)
@given(st.integers(min_value=1, max_value=12), st.integers(min_value=13, max_value=200))
def test_only_label_outside_the_list_is_rejected(n, outside):
    tmp = Path(tempfile.mkdtemp())
    try:
        with pytest.raises(cli.UsageError):
            cli.parse_args(checklist_args(
                tmp, doc_bytes([raw_entry(i) for i in range(n)]), f"--only={label_for(outside)}"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------- codec


_word = st.text(alphabet="abcxyz019", min_size=1, max_size=8)
_entries = st.builds(
    Entry,
    url=st.builds(lambda o, r: f"https://example.invalid/{o}/{r}", _word, _word),
    sha=st.text(alphabet="0123456789abcdef", min_size=40, max_size=40),
    licence=st.sampled_from(["MIT", "none", "Apache-2.0", "GPL-3.0-only"]),
    chosen=st.dates(min_value=__import__("datetime").date(1970, 1, 1)).map(lambda d: d.isoformat()),
    current_kiroween_2026=st.just(False),
    git_hooks_dir=st.one_of(st.none(), st.lists(_word, min_size=1, max_size=3).map("/".join)),
)


# Feature: census, Property 8: The list codec round trips and rejects every invalid list with a path
@settings(max_examples=100, deadline=None)
@given(st.lists(_entries, min_size=1, max_size=6, unique_by=lambda e: (e.url, e.sha)))
def test_list_codec_round_trips(entries):
    lst = CensusList(entries=tuple(entries))
    text = print_list(lst)
    assert parse_list(text.encode("utf-8")) == lst
    assert print_list(parse_list(text.encode("utf-8"))) == text


_MUTATIONS = [
    ("url", "http://example.invalid/o/r"),
    ("url", 5),
    ("sha", "xyz"),
    ("sha", None),
    ("licence", ""),
    ("chosen", "2025-13-01"),
    (FLAG, True),
    (FLAG, 0),
    ("git_hooks_dir", "/abs"),
    ("unknown_key", 1),
]


# Feature: census, Property 8: The list codec round trips and rejects every invalid list with a path
@settings(max_examples=100, deadline=None)
@given(st.integers(1, 5), st.data())
def test_every_invalid_entry_is_rejected_with_its_path(n, data):
    index = data.draw(st.integers(0, n - 1))
    key, value = data.draw(st.sampled_from(_MUTATIONS))
    entries = [raw_entry(i) for i in range(n)]
    entries[index][key] = value
    e = parse_error(doc_bytes(entries))
    assert e.path == f"entries[{index}].{key}"


# Feature: census, Property 8: The list codec round trips and rejects every invalid list with a path
@settings(max_examples=100, deadline=None)
@given(st.integers(1, 5), st.sampled_from(sorted([*(k for k, _ in _MUTATIONS if k != "unknown_key"), "chosen"])))
def test_every_missing_required_key_is_rejected_with_its_path(n, key):
    if key == "git_hooks_dir":
        return
    entries = [raw_entry(i) for i in range(n)]
    del entries[n - 1][key]
    assert parse_error(doc_bytes(entries)).path == f"entries[{n - 1}].{key}"
