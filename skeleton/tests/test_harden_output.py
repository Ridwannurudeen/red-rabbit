"""Out_Folder file list, atomic writes and apply lines (tasks 4.5 and the file-list half of 4.6).

Records here are plain mappings with placeholder paths; no real user name or home folder appears.
"""

from __future__ import annotations

from dataclasses import replace

import getpass
import hashlib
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
from redrabbit.hardener import hardenrecord
from redrabbit.hardener.collection import JudgeItem, JudgeRecord
from redrabbit.hardener.gateruns import GateRunRecord
import test_harden_record as codec_cases
from _gitutil import remove_tree

REPO = Path("/placeholder/repo")
FAILING = (None, "hardener session", "attempt check", "base", "escape", "fresh", "collateral")


def entry(position, pid, *, selected=True, state="CLOSED", failing=None, with_path=True):
    rel = output.promise_folder_name(position, pid) + "/proposed-tests.diff"
    ent = codec_cases.closed_promise(pid, position) if selected else codec_cases.unselected_promise(pid, position)
    ent.update(state=state, failing_proof=failing, diff_path=rel if with_path and selected else None)
    if ent["diff_path"] is None:
        ent["diff"] = None
    if failing == "hardener session":
        ent["session"]["ran"] = False
    elif failing == "attempt check":
        ent["attempt"]["accepted"] = False
    elif failing:
        ent["proofs"][failing]["result"] = "failed"
    return ent


def record(entries, **extra):
    rec = codec_cases.record(entries)
    if "headcount" in extra:
        extra["headcount"] = {**rec["headcount"], **extra["headcount"]}
    rec.update(extra)
    if rec["stopped"] is not None or rec["headcount"]["result"] == "failed":
        for ent in entries:
            if ent["selected"]:
                ent.update(state="NOT CLOSED", failing_proof="hardener session")
    return rec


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
    output.atomic_write_bytes(target, b"a\r\nb\x00", root=out)
    output.atomic_write_bytes(target, b"c\r\n", root=out)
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


def test_export_preserves_both_judge_phases_of_existing_runs(out):
    item = JudgeItem("tests/t.py::test_old", "tests/t.py", 8, False, True, True)
    ids = (item.node_id,)
    collect = JudgeRecord(True, (item,), exit_code=0, ended=(0,))
    ran = replace(collect, started=ids, outcomes=((item.node_id, "passed"),))
    gate = GateRunRecord("full", 0, "existing", "ESCAPED", 0, 1, (), "",
                         executed_test_ids=ids, selected_test_ids=ids, judge=(collect, ran))
    ent = codec_cases.closed_promise()
    ent["fresh_rabbits"][0]["existing_runs"] = [gate]
    ent["proofs"]["escape"]["rabbits"][0]["existing_runs"] = [gate]
    output.write_out_folder(out, codec_cases.record([ent]), {})
    written = hardenrecord.load_file(out / output.RECORD_NAME).promises[0]
    for rabbit in (written.fresh_rabbits[0], written.proofs["escape"]["rabbits"][0]):
        [saved] = rabbit["existing_runs"]
        assert hardenrecord.gate_run_from_dict(saved) == gate

    path = out / output.RECORD_NAME
    for phase in ("collect", "run"):
        data = json.loads(path.read_bytes())
        judge = data["promises"][0]["fresh_rabbits"][0]["existing_runs"][0]["judge"][phase]
        del judge["started"]
        with pytest.raises(hardenrecord.RecordError, match="started.*missing key"):
            hardenrecord.validate(data)
        judge["started"] = []
        judge["unexpected"] = True
        with pytest.raises(hardenrecord.RecordError, match="unexpected.*unknown key"):
            hardenrecord.validate(data)

    unobserved = replace(gate, judge=None)
    ent["fresh_rabbits"][0]["existing_runs"] = [unobserved]
    output.write_out_folder(out, codec_cases.record([ent]), {})
    saved = hardenrecord.load_file(path).promises[0].fresh_rabbits[0]["existing_runs"][0]
    assert hardenrecord.gate_run_from_dict(saved).judge is None


@pytest.mark.parametrize("phase_count", [1, 3])
def test_export_rejects_malformed_runtime_judge_pair_before_writing(out, phase_count):
    phases = (JudgeRecord(False),) * phase_count
    gate = GateRunRecord("full", 0, "existing", "DID_NOT_RUN", None, 0, (), "", judge=phases)
    ent = codec_cases.closed_promise()
    ent["fresh_rabbits"][0]["existing_runs"] = [gate]
    with pytest.raises(hardenrecord.RecordError):
        output.write_out_folder(out, codec_cases.record([ent]), {})
    assert not out.exists()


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
    with pytest.raises(TypeError):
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
                "fresh_rabbits": [{**codec_cases.FRESH_RABBIT, "quote": f"{WIN_HOME}\\a.py", "diff": f"+# {HOME}/b",
                                   "bug_shape": "alice's shape"}]})
    ent["proofs"] = codec_cases.proofs_closed()
    ent["proofs"]["base"]["reason"] = f"see {HOME}/x"
    ent["session"] = codec_cases.session(prompt=f"read {HOME}/x")
    return record([ent], spec_folder=f"{HOME}/proj/spec", repo=f"{HOME}/proj")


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


def test_the_private_keys_are_public_in_the_written_record_and_the_site_never_reads_them(out, synthetic_user):
    from redrabbit.report.hardenread import load_harden

    rec = private_record()
    rec.update({"version": "2", "base_commit": "a" * 40, "record_sha256": "b" * 64,
                "spec_folder": "specs/x"})
    ent = rec["promises"][0]
    ent.update({"diff": {"sha256": "c" * 64, "bytes": 1, "files": 1}, "failing_proof": None,
                "proofs": codec_cases.proofs_closed(),
                "fresh_rabbits": []})
    output.write_out_folder(out, rec, {"AC-1": b"d"})
    raw = (out / "harden-record.json").read_bytes()
    data = json.loads(raw.decode("utf-8"))
    assert data["repo"] == "<private>"
    assert b"alice" not in raw and b"placeholder/home" not in raw
    session = data["promises"][0]["session"]
    assert session["prompt_text"] != ent["session"]["prompt_text"] and "alice" not in session["prompt_text"]
    assert session["prompt_sha256"] == hashlib.sha256(session["prompt_text"].encode("utf-8")).hexdigest()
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


@pytest.mark.parametrize("veto", [{"headcount": {"result": "not run"}}, {"escapes": ["escape"]}])
def test_headcount_or_escape_stops_diffs_and_apply_lines(out, veto):
    rec = record([entry(1, "AC-1")], **veto)
    assert output.apply_lines(rec, REPO) == []
    rec["promises"][0].update(state="NOT CLOSED", failing_proof="hardener session")
    assert output.write_out_folder(out, rec, {"AC-1": b"d"}) == [out / output.RECORD_NAME]


def test_default_privacy_keeps_promise_and_diff_and_scrubs_display(out, synthetic_user):
    from redrabbit.report.allow import Privacy, using

    with using(Privacy()):
        output.write_out_folder(out, private_record(), {"AC-1": b"d"})
    saved = hardenrecord.load_file(out / output.RECORD_NAME)
    [promise] = saved.promises
    assert promise.promise_id == "AC-1"
    assert promise.diff_path == "p1-AC-1/proposed-tests.diff"
    assert (out / promise.diff_path).read_bytes() == b"d"
    assert "alice" not in promise.reason


def test_private_judge_file_and_diagnostics_are_scrubbed_everywhere(out, synthetic_user):
    item = JudgeItem("t.py::test_one", f"{HOME}/t.py", 1, False, True, True)
    collect = JudgeRecord(True, (item,), errors=(f"error in {HOME}/t.py",), fault="alice fault")
    ran = replace(collect, items=(replace(item, file=f"{HOME}/other.py"),))
    gate = GateRunRecord("full", 0, "label", "DID_NOT_RUN", None, 0, (), "", judge=(collect, ran))
    ent = codec_cases.not_closed_promise()
    ent["proofs"]["base"]["per_id_runs"][0]["run"] = replace(gate, arm="examples")
    ent["fresh_rabbits"][0]["existing_runs"] = [gate]
    output.write_out_folder(out, record([ent]), {})
    text = (out / output.RECORD_NAME).read_text(encoding="utf-8")
    assert "alice" not in text
    judge = json.loads(text)["promises"][0]["fresh_rabbits"][0]["existing_runs"][0]["judge"]
    assert judge["run"]["errors"] and judge["run"]["fault"]
    assert judge["collect"]["items"][0]["file"] != judge["run"]["items"][0]["file"]


def test_judge_hides_external_code_location(tmp_path):
    from redrabbit.hardener.judge_plugin import _Judge

    judge = object.__new__(_Judge)
    judge.root = str(tmp_path / "root")
    assert judge.relative(str(tmp_path / "root" / "t.py")) == "t.py"
    external = judge.relative(str(tmp_path / "outside-root" / "t.py"))
    assert not Path(external).is_absolute() and "outside-root" not in external
    assert external != judge.relative(str(tmp_path / "different" / "t.py"))


@pytest.mark.parametrize("param", ["/srv/private/x", "X:/private/x", r"\\host\private\x"])
def test_private_path_in_node_parameter_is_redacted_and_the_record_is_written(out, param):
    ent = codec_cases.closed_promise()
    ent["proofs"]["base"]["runs"][0]["executed_test_ids"] = [f"t.py::test_one[{param}]"]
    output.write_out_folder(out, record([ent]), {})
    text = (out / output.RECORD_NAME).read_text(encoding="utf-8")
    assert "private/x" not in text and "private\\\\x" not in text
    written = json.loads(text)["promises"][0]["proofs"]["base"]["runs"][0]["executed_test_ids"]
    assert written == [f"t.py::test_one[<redacted>:{hashlib.sha256(param.encode()).hexdigest()[:16]}]"]


@pytest.mark.parametrize("swapped", [False, True])
def test_judge_file_mask_cannot_make_different_phases_equal(out, synthetic_user, swapped):
    private = f"{HOME}/outside.py"
    literal = "<private>:" + hashlib.sha256(private.encode()).hexdigest()
    item = JudgeItem("t.py::test_one", private, 2, False, True, True)
    phases = (JudgeRecord(True, (item,)), JudgeRecord(True, (replace(item, file=literal),)))
    gate = GateRunRecord("full", 0, "existing", "ESCAPED", 0, 1, (), "",
                         judge=phases[::-1] if swapped else phases)
    ent = codec_cases.closed_promise()
    ent["fresh_rabbits"][0]["existing_runs"] = [gate]
    with pytest.raises(ValueError, match="collision"):
        output.write_out_folder(out, record([ent]), {})
    assert not out.exists()


def test_private_field_walk_does_not_normalize_invalid_proof_evidence(out):
    ent = codec_cases.closed_promise()
    ent["proofs"]["base"]["runs"][0]["executed_test_ids"] = ""
    with pytest.raises(hardenrecord.RecordError, match="executed_test_ids"):
        output.write_out_folder(out, record([ent]), {})
    assert not out.exists()


@pytest.mark.parametrize("field", ["promise_id", "label", "rabbit_id"])
def test_embedded_private_path_in_record_identifiers_is_refused(out, field):
    value = "public [/srv/private/sample]"
    ent = entry(1, value if field == "promise_id" else "AC-1")
    if field == "label":
        ent["proofs"]["base"]["runs"][0][field] = value
    elif field == "rabbit_id":
        ent["fresh_rabbits"][0][field] = value
    with pytest.raises(ValueError, match="private"):
        output.write_out_folder(out, record([ent]), {})
    assert not out.exists()


def test_apply_lines_start_with_a_posix_note_and_have_none_when_nothing_is_closed():
    rec = record([entry(1, "AC-1")])
    assert output.apply_lines(rec, REPO)[0].startswith("# POSIX shell")
    assert output.apply_lines(record([entry(1, "AC-1", state="NOT CLOSED", failing="base")]), REPO) == []


# ---- round 3 regressions -----------------------------------------------------------------------

def test_round3_atomic_requires_explicit_root(out):
    out.mkdir()
    with pytest.raises(TypeError):
        output.atomic_write_bytes(out / "x", b"x")


def test_round3_parent_parts_are_refused(out):
    (out / "sub").mkdir(parents=True)
    with pytest.raises(ValueError):
        output._check_inside(out, out / "sub" / ".." / "..")


def test_round3_full_resolved_path_is_checked(out, monkeypatch):
    out.mkdir()
    target = out / "x"
    real = os.path.realpath
    monkeypatch.setattr(os.path, "realpath", lambda p: str(out.parent / "outside") if Path(p) == target else real(p))
    with pytest.raises(ValueError, match="outside"):
        output._check_inside(out, target)


def test_round3_post_mkstemp_failure_closes_before_unlink(out, monkeypatch):
    out.mkdir()
    real_check, real_mkstemp, real_unlink = output._check_inside, tempfile.mkstemp, os.unlink
    opened = []
    def mkstemp(**kwargs):
        result = real_mkstemp(**kwargs)
        opened.append(result[0])
        return result
    def check(root, path):
        if str(path).endswith(".tmp"):
            raise ValueError("injected check failure")
        real_check(root, path)
    def unlink(path):
        with pytest.raises(OSError):
            os.fstat(opened[0])
        real_unlink(path)
    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr(output, "_check_inside", check)
    monkeypatch.setattr(os, "unlink", unlink)
    try:
        with pytest.raises(ValueError, match="injected"):
            output.atomic_write_bytes(out / "x", b"x", root=out)
    finally:
        for fd in opened:
            try:
                os.fstat(fd)
            except OSError:
                continue
            os.close(fd)


@pytest.mark.parametrize("operation", ["mkstemp", "replace", "mkdir", "mkdir-promise"])
def test_round3_folder_identity_is_pinned(out, monkeypatch, operation):
    out.mkdir()
    folder = out / "p1-AC-1" if operation == "mkdir-promise" else out
    if folder != out:
        folder.mkdir()
    moved = folder.with_name("moved")
    swapped = False
    def swap():
        nonlocal swapped
        if not swapped:
            folder.rename(moved)
            swapped = True
            folder.mkdir()
    if operation == "mkstemp":
        real = tempfile.mkstemp
        def hook(**kwargs):
            swap()
            return real(**kwargs)
        monkeypatch.setattr(tempfile, "mkstemp", hook)
    elif operation == "replace":
        real = os.replace
        def hook(src, dst):
            real(src, dst)
            swap()
        monkeypatch.setattr(os, "replace", hook)
    else:
        real = Path.mkdir
        def hook(path, *args, **kwargs):
            if path == folder:
                swap()
            return real(path, *args, **kwargs)
        monkeypatch.setattr(Path, "mkdir", hook)
    with pytest.raises(ValueError, match="changed"):
        if operation.startswith("mkdir"):
            output.write_out_folder(out, record([entry(1, "AC-1")]), {"AC-1": b"diff"})
        else:
            output.atomic_write_bytes(out / "x", b"x", root=out)


@pytest.mark.parametrize("source", ["USERNAME", "USER", "LOGNAME", "home"])
def test_round3_all_identity_sources(out, monkeypatch, synthetic_user, source):
    fake = "neonperson"
    for key in ("USERNAME", "USER", "LOGNAME"):
        monkeypatch.setenv(key, "alice")
    if source == "home":
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/placeholder") / fake))
    else:
        monkeypatch.setenv(source, fake)
    assert fake not in output.scrub_text(fake)
    assert output._holds_identity(fake.encode())


@pytest.mark.parametrize("text", ["alice_repo", "test_alice.py", "alice123"])
def test_round3_compound_identity_is_private(synthetic_user, text):
    assert "alice" not in output.scrub_text(text)
    assert output._holds_identity(text.encode())


@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_an_absolute_path_at_the_end_of_a_crlf_line_is_masked(end):
    # Session output on Windows has CRLF lines; the "\r" must not keep the last chunk from its mask.
    text = end.join(["red-rabbit: refused read_file %USERPROFILE%\\.ssh\\id_rsa",
                     "red-rabbit: refused read_file /srv/x/HEAD", "AGENT: done", ""])
    scrubbed = output.scrub_text(text)
    assert not output._has_absolute(scrubbed), scrubbed
    assert scrubbed.count(end) == 3 and scrubbed.endswith("AGENT: done" + end)


@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_a_credit_figure_on_a_line_whose_path_names_credits_stays_masked_in_both_line_endings(end):
    # The credit keyword here lives only in the path. Classifying after the path is masked would
    # lose the keyword and show the figure; the line is classified from the original text.
    text = f"used 7319 /credits/latest{end}next 4410 and /srv/x{end}"
    scrubbed = output.scrub_text(text)
    assert scrubbed == f"used <credits> <path>{end}next <credits> and <path>{end}", repr(scrubbed)


@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_a_multiline_credit_figure_stays_masked_as_it_did_before_the_cr_fix(end):
    # Trunk left the last path of a CRLF text unmasked, and read the credit lines from that text:
    # every line was then a credit line. The classification keeps that reading as well.
    text = end.join(["credits (", "1 of 10 /tmp/(first)/file x", "remaining 42", "/tmp/(last)/file"]) + end
    scrubbed = output.scrub_text(text)
    figure = "<credits>" if end == "\r\n" else "42"  # LF is what trunk printed; CRLF must hide it as trunk did
    expected = end.join(["credits (", "<credits> of <credits> <path> x", f"remaining {figure}", "<path>"]) + end
    assert scrubbed == expected, repr(scrubbed)


def test_round3_prompt_and_private_nested_fields_are_scrubbed_and_stay_valid(out, synthetic_user):
    ent = codec_cases.closed_promise()
    ent["session"] = codec_cases.session(prompt="read /placeholder/home/alice/test at https://example.invalid")
    ent["session"]["output_excerpt"] = "alice output"
    ent["guard_refusals"]["first"] = ["alice refusal"]
    rec = codec_cases.record([ent])
    output.write_out_folder(out, hardenrecord.loads(json.dumps(rec)), {})
    written = hardenrecord.load_file(out / output.RECORD_NAME)
    session = written.promises[0].session
    for text in (session["prompt_text"], session["output_excerpt"], written.promises[0].guard_refusals["first"][0]):
        assert "alice" not in text and "placeholder" not in text
    assert session["prompt_sha256"] == hashlib.sha256(session["prompt_text"].encode("utf-8")).hexdigest()
    assert session["launch_args"][-1] == ent["session"]["launch_args"][-1]  # the hash of what was sent
    assert written.promises[0].guard_refusals["count"] == ent["guard_refusals"]["count"]


@pytest.mark.parametrize("user", ["passed", "clean"])
def test_round3_enum_identity_preserves_schema_and_scrubs_display(out, monkeypatch, synthetic_user, user):
    monkeypatch.setattr(getpass, "getuser", lambda: user)
    rec = codec_cases.record([codec_cases.closed_promise()])
    rec["promises"][0]["reason"] = f"{user}_repo"
    output.write_out_folder(out, hardenrecord.loads(json.dumps(rec)), {})
    written = hardenrecord.load_file(out / output.RECORD_NAME)
    assert written.promises[0].proofs["base"]["result"] == "passed"
    assert user not in written.promises[0].reason


def test_round3_scrubbed_record_is_revalidated_before_writes(out, monkeypatch):
    rec = hardenrecord.loads(json.dumps(codec_cases.record([])))
    real = output._scrub_tree
    def corrupt(node, *args, **kwargs):
        scrubbed = real(node, *args, **kwargs)
        if isinstance(scrubbed, dict) and "version" in scrubbed:
            scrubbed["version"] = "invalid"
        return scrubbed
    monkeypatch.setattr(output, "_scrub_tree", corrupt)
    with pytest.raises(hardenrecord.RecordError, match="version"):
        output.write_out_folder(out, rec, {})
    assert not out.exists()


@pytest.mark.parametrize("stop", [{"stopped": "stopped"}, {"stopped": ""}, {"headcount": {"result": "failed"}}])
def test_round3_j2_veto_writes_only_record(out, stop):
    rec = record([entry(1, "AC-1")], **stop)
    output.write_out_folder(out, hardenrecord.loads(json.dumps(rec)), {"AC-1": b"diff"})
    assert listing(out) == {output.RECORD_NAME}
    written = hardenrecord.load_file(out / output.RECORD_NAME)
    assert written.promises[0].failing_proof == "hardener session"
    assert output.apply_lines(written, REPO) == []
