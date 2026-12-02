"""Out_Folder file list, atomic writes and apply lines (tasks 4.5 and the file-list half of 4.6).

Records here are plain mappings with placeholder paths; no real user name or home folder appears.
"""

from __future__ import annotations

import getpass
import json
import os
import shlex
import subprocess
import sys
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
    note = output.apply_lines(rec, REPO)[0]
    assert note.startswith("#") and "POSIX" in note and "PowerShell" in note
    assert output.apply_lines(rec, REPO)[1:] == [
        f"git -C {shlex.quote(str(REPO))} apply p1-AC-1/proposed-tests.diff"]
    lines = output.apply_lines(rec, REPO, Path("/placeholder/out"))[1:]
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
        assert len(lines) == (len(closed) + 1 if closed else 0)
        for e, line in zip(closed, lines[1:]):
            assert line.endswith(e["diff_path"])
    finally:
        remove_tree(root)


# ---- round 2: containment, privacy, stopped runs -------------------------------------------------

def make_dir_link(link: Path, target: Path) -> None:
    """A directory symlink (Linux, and Windows with the privilege) or a Windows junction."""
    if os.name == "nt":
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                              capture_output=True, encoding="utf-8", errors="replace")
        if done.returncode != 0:
            pytest.skip("cannot create a junction here")
        return
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create a symlink here")


def snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def outside():
    root = Path(tempfile.mkdtemp(prefix="rr-outside-"))
    (root / "keep.txt").write_bytes(b"untouched")
    yield root
    remove_tree(root)


def test_a_promise_folder_that_is_a_link_to_the_outside_is_refused_and_the_outside_is_untouched(out, outside):
    out.mkdir(parents=True)
    make_dir_link(out / "p1-AC-1", outside)
    before = snapshot(outside)
    with pytest.raises(ValueError, match="link"):
        output.write_out_folder(out, record([entry(1, "AC-1")]), {"AC-1": b"d"})
    assert snapshot(outside) == before
    assert not (out / "harden-record.json").exists()


def test_an_out_folder_that_is_a_link_is_refused_and_the_outside_is_untouched(out, outside):
    out.parent.mkdir(parents=True, exist_ok=True)
    make_dir_link(out, outside)
    before = snapshot(outside)
    with pytest.raises(ValueError, match="link"):
        output.write_out_folder(out, record([entry(1, "AC-1")]), {"AC-1": b"d"})
    assert snapshot(outside) == before


def test_a_diff_file_that_is_a_file_symlink_is_refused(out, outside):
    folder = out / "p1-AC-1"
    folder.mkdir(parents=True)
    try:
        os.symlink(outside / "keep.txt", folder / "proposed-tests.diff")
    except (OSError, NotImplementedError):
        pytest.skip("cannot create a symlink here")
    with pytest.raises(ValueError, match="link"):
        output.write_out_folder(out, record([entry(1, "AC-1")]), {"AC-1": b"d"})
    assert (outside / "keep.txt").read_bytes() == b"untouched"
    assert not (out / "harden-record.json").exists()


def test_atomic_write_bytes_refuses_a_target_below_a_link(out, outside):
    out.mkdir(parents=True)
    make_dir_link(out / "sub", outside)
    before = snapshot(outside)
    with pytest.raises(ValueError, match="link"):
        output.atomic_write_bytes(out / "sub" / "x.bin", b"data", root=out)
    with pytest.raises(ValueError, match="link"):
        output.atomic_write_bytes(out / "sub" / "x.bin", b"data")
    assert snapshot(outside) == before


def test_atomic_write_bytes_refuses_a_target_outside_its_root(out, outside):
    out.mkdir(parents=True)
    with pytest.raises(ValueError, match="outside"):
        output.atomic_write_bytes(outside / "x.bin", b"data", root=out)
    assert snapshot(outside) == {"keep.txt": b"untouched"}


@pytest.mark.skipif(os.name != "nt", reason="reparse point attribute check is Windows-only")
def test_a_reparse_point_attribute_counts_as_a_link(out):
    class Fake:
        st_mode = 0o040000
        st_file_attributes = 0x400
    real = os.lstat
    out.mkdir(parents=True)
    os.lstat = lambda p, *a, **k: Fake() if str(p) == str(out) else real(p, *a, **k)
    try:
        assert output._is_link(out)
    finally:
        os.lstat = real


HOME = "/placeholder/home/alice"
WIN_HOME = "C:\\Users\\alice"


@pytest.fixture
def synthetic_user(monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path(HOME)))
    monkeypatch.setattr(getpass, "getuser", lambda: "alice")
    monkeypatch.setenv("USERPROFILE", WIN_HOME)
    monkeypatch.setenv("HOME", HOME)


def private_record():
    ent = entry(1, "AC-1")
    ent.update({"reason": f"failed in {WIN_HOME}\\proj\\t.py and {HOME}/proj/t.py, run by alice",
                "proofs": {"base": {"result": "passed", "reason": f"see {HOME}/x"}},
                "fresh_rabbits": [{"rabbit_id": "f", "quote": f"{WIN_HOME}\\a.py", "diff": f"+# {HOME}/b",
                                   "bug_shape": "alice's shape", "runs": [{"reason": f"{HOME}/r"}]}]})
    return record([ent], spec_folder=f"{HOME}/proj/spec", started_at="t0",
                   repo=f"{HOME}/proj", session={"log": f"{WIN_HOME}\\log"})


def strings(node, skip=()):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            if key not in skip:
                yield from strings(value, skip)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value, skip)


def test_the_record_carries_no_user_name_or_home_path_in_a_displayed_field(out, synthetic_user):
    output.write_out_folder(out, private_record(), {"AC-1": b"d"})
    data = json.loads((out / "harden-record.json").read_text(encoding="utf-8"))
    text = "\n".join(strings(data, skip=output.PRIVATE_KEYS))
    for needle in ("alice", "placeholder/home", "Users\\alice", "Users\\\\alice"):
        assert needle not in text
    assert data["promises"][0]["promise_id"] == "AC-1"


def test_the_private_keys_stay_as_written_and_the_site_never_reads_them(out, synthetic_user):
    from redrabbit.report.hardenread import load_harden

    rec = private_record()
    rec.update({"version": "1", "base_commit": "a" * 40, "record_sha256": "b" * 64, "ended_at": "t1",
                "spec_folder": "specs/x"})
    ent = rec["promises"][0]
    ent.update({"diff": {"sha256": "c" * 64}, "failing_proof": None,
                "proofs": {n: {"result": "passed", "reason": "ok"} for n in ("base", "escape", "fresh", "collateral")},
                "fresh_rabbits": []})
    output.write_out_folder(out, rec, {"AC-1": b"d"})
    raw = (out / "harden-record.json").read_bytes()
    data = json.loads(raw.decode("utf-8"))
    assert data["repo"] == f"{HOME}/proj" and data["session"] == {"log": f"{WIN_HOME}\\log"}
    assert "alice" not in repr(load_harden(raw))


def test_a_diff_that_holds_the_home_path_or_user_name_is_refused_before_any_write(out, synthetic_user):
    for blob in (f"+# {HOME}/x\n".encode(), b"+name = 'alice'\n"):
        with pytest.raises(ValueError, match="private"):
            output.write_out_folder(out, record([entry(1, "AC-1")]), {"AC-1": blob})
        assert not out.exists()


@pytest.mark.parametrize("stopped", ["escaped process", "crashed: ValueError", "worktree removal failed", "x"])
def test_any_stopped_run_writes_the_record_only_and_has_no_apply_lines(out, stopped):
    rec = record([entry(1, "AC-1")], stopped=stopped)
    written = output.write_out_folder(out, rec, {"AC-1": b"d"})
    assert listing(out) == {"harden-record.json"} and [p.name for p in written] == ["harden-record.json"]
    assert output.apply_lines(rec, REPO) == []


def test_a_failed_headcount_has_no_apply_lines():
    rec = record([entry(1, "AC-1")], headcount={"result": "failed"})
    assert output.apply_lines(rec, REPO) == []


def test_apply_lines_start_with_a_posix_note_and_have_none_when_nothing_is_closed():
    rec = record([entry(1, "AC-1")])
    assert output.apply_lines(rec, REPO)[0].startswith("# POSIX shell")
    assert output.apply_lines(record([entry(1, "AC-1", state="NOT CLOSED", failing="base")]), REPO) == []