"""Out_Folder file list, atomic writes and apply lines (tasks 4.5 and the file-list half of 4.6).

Records here are plain mappings with placeholder paths; no real user name or home folder appears.
"""

from __future__ import annotations

import json
import shlex
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from redrabbit.hardener import output
from _gitutil import remove_tree

REPO = Path("/placeholder/repo")
FAILING = (None, "hardener session", "attempt check", "base", "escape", "fresh", "collateral")


def entry(position, pid, *, selected=True, state="CLOSED", failing=None, with_path=True):
    rel = output.promise_folder_name(position, pid) + "/proposed-tests.diff"
    return {
        "promise_id": pid, "promise_position": position, "selected": selected, "state": state,
        "failing_proof": failing, "diff_path": rel if with_path and selected else None,
    }


def record(entries, **extra):
    return {"version": "1", "promises": entries, "stopped": None,
            "headcount": {"result": "passed"}, **extra}


@pytest.fixture
def out():
    root = Path(tempfile.mkdtemp(prefix="rr-out-"))
    yield root / "out"
    remove_tree(root)


def listing(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def test_promise_folder_name_sanitizes_the_id():
    assert output.promise_folder_name(2, "AC-1.2") == "p2-AC-1.2"
    name = output.promise_folder_name(1, "a b/c\\d")
    assert "/" not in name and "\\" not in name and " " not in name and name.startswith("p1-")


def test_atomic_write_bytes_keeps_bytes_and_leaves_no_temp_file(out):
    out.mkdir(parents=True)
    target = out / "x.bin"
    output.atomic_write_bytes(target, b"a\r\nb\x00")
    output.atomic_write_bytes(target, b"c\r\n")
    assert target.read_bytes() == b"c\r\n"
    assert [p.name for p in out.iterdir()] == ["x.bin"]


def test_diffs_first_then_the_record_last_utf8_no_bom_lf(out):
    rec = record([entry(1, "AC-1"), entry(2, "AC-2")])
    written = output.write_out_folder(out, rec, {"AC-1": b"d1\r\n", "AC-2": b"d2\n"})
    assert [p.name for p in written] == ["proposed-tests.diff", "proposed-tests.diff", "harden-record.json"]
    assert (out / "p1-AC-1" / "proposed-tests.diff").read_bytes() == b"d1\r\n"
    data = (out / "harden-record.json").read_bytes()
    assert not data.startswith(b"\xef\xbb\xbf") and b"\r" not in data and data.endswith(b"\n")
    assert json.loads(data.decode("utf-8"))["promises"][0]["promise_id"] == "AC-1"
    assert listing(out) == {"harden-record.json", "p1-AC-1/proposed-tests.diff", "p2-AC-2/proposed-tests.diff"}


def test_a_diff_for_an_unselected_attempt_check_or_session_failure_is_refused_before_any_write(out):
    for ent in (entry(1, "U", selected=False, state="NOT RUN"),
                entry(1, "A", state="NOT CLOSED", failing="attempt check", with_path=False),
                entry(1, "S", state="NOT CLOSED", failing="hardener session", with_path=False)):
        with pytest.raises(ValueError, match="no diff file"):
            output.write_out_folder(out, record([ent]), {ent["promise_id"]: b"x"})
        assert not out.exists()
    with pytest.raises(ValueError, match="no diff file"):
        output.write_out_folder(out, record([entry(1, "A")]), {"other": b"x"})


@pytest.mark.parametrize("stop", [{"stopped": "worktree removal failed"},
                                  {"stopped": "repository files changed during the run"},
                                  {"headcount": {"result": "failed"}}])
def test_a_removal_or_headcount_failure_writes_the_record_only(out, stop):
    rec = record([entry(1, "AC-1")], **stop)
    written = output.write_out_folder(out, rec, {"AC-1": b"d"})
    assert listing(out) == {"harden-record.json"} and [p.name for p in written] == ["harden-record.json"]


def test_nothing_is_written_into_the_repo(out):
    repo = out.parent / "repo"
    repo.mkdir()
    output.write_out_folder(out, record([entry(1, "AC-1")]), {"AC-1": b"d"})
    assert list(repo.iterdir()) == []


def test_a_diff_path_that_differs_from_the_folder_name_is_refused(out):
    ent = entry(1, "AC-1")
    ent["diff_path"] = "elsewhere/proposed-tests.diff"
    with pytest.raises(ValueError, match="diff_path"):
        output.write_out_folder(out, record([ent]), {"AC-1": b"d"})


def test_apply_lines_only_for_selected_closed_entries():
    rec = record([entry(1, "AC-1"), entry(2, "AC-2", state="NOT CLOSED", failing="base"),
                  entry(3, "AC-3", selected=False, state="NOT RUN"),
                  entry(4, "AC-4", selected=False, state="CLOSED")])
    assert output.apply_lines(rec, REPO) == [
        f"git -C {shlex.quote(str(REPO))} apply p1-AC-1/proposed-tests.diff"]
    lines = output.apply_lines(rec, REPO, Path("/placeholder/out"))
    assert lines == [f"git -C {shlex.quote(str(REPO))} apply "
                     f"{shlex.quote(str(Path('/placeholder/out') / 'p1-AC-1/proposed-tests.diff'))}"]


def test_a_closed_entry_without_a_diff_path_is_refused():
    with pytest.raises(ValueError, match="without a diff path"):
        output.apply_lines(record([entry(1, "AC-1", with_path=False)]), REPO)


@st.composite
def runs(draw):
    n = draw(st.integers(0, 5))
    entries, diffs = [], {}
    for pos in range(1, n + 1):
        pid = f"AC-{pos}"
        selected = draw(st.booleans())
        if not selected:
            entries.append(entry(pos, pid, selected=False, state="NOT RUN"))
            continue
        failing = draw(st.sampled_from(FAILING))
        state = "CLOSED" if failing is None else "NOT CLOSED"
        has_diff = failing not in output.NO_DIFF_PROOFS
        entries.append(entry(pos, pid, state=state, failing=failing, with_path=has_diff))
        if has_diff:
            diffs[pid] = draw(st.binary(max_size=40))
    return entries, diffs


@settings(max_examples=10, deadline=None)
@given(runs())
def test_property_12_file_list_and_apply_lines_follow_the_record(case):
    entries, diffs = case
    root = Path(tempfile.mkdtemp(prefix="rr-out-"))
    try:
        target = root / "out"
        rec = record(entries)
        output.write_out_folder(target, rec, diffs)
        expected = {"harden-record.json"} | {
            f"p{e['promise_position']}-{e['promise_id']}/proposed-tests.diff"
            for e in entries if e["selected"] and e["failing_proof"] not in output.NO_DIFF_PROOFS}
        assert listing(target) == expected
        assert not any(f"-{e['promise_id']}" in f for e in entries if not e["selected"]
                       for f in listing(target))
        lines = output.apply_lines(rec, REPO)
        closed = [e for e in entries if e["selected"] and e["state"] == "CLOSED"]
        assert len(lines) == len(closed)
        for e, line in zip(closed, lines):
            assert line.endswith(e["diff_path"])
    finally:
        remove_tree(root)
