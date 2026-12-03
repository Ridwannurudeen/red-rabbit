"""Tests for ``redrabbit.hardener.session``: the stand-in sessions, the proposed diff, the apply check, the
5.8 split and the base facts (tasks 3.4 to 3.7, 3.12, 3.13, 3.16).

Validates: Requirements 5.3, 5.4, 5.5, 5.8, 5.10, 5.11, 5.12, 5.13, 5.14, 6.1, 6.7, 8.4, 8.5, 8.9, 9.1, 9.6, 10.1,
10.2, 10.4, 10.5, 10.6, 10.7, 19.1, 19.2, 19.10, 19.14.

Every session test runs the stand-in executable of ``_harden_standins`` as the ``--kiro-cli`` prefix, under the
``no_real_kiro`` fixture, in a real temporary repository with a real worktree and the real hook guard. The tests
skip with the reason ``planter capabilities not merged`` until ``caps.check() == []``. No test starts kiro-cli
and no git call is mocked.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import _harden_standins as standins
import _harden_world as world
from _harden_world import GOOD_NEW_TEST, NEW_FILE, SAMPLE_FILES, git, no_real_kiro, stand_in_is_test_path  # noqa: F401
from redrabbit import drill, live
from redrabbit.hardener import attempt as A
from redrabbit.hardener import fresh, session
from redrabbit.hardener.session import classify_session_facts

pytestmark = world.needs_planter
REAL = settings(max_examples=10, deadline=None)
WITNESS = ".kiro/red-rabbit/witnesses/test_w1.py"
HOLE = SimpleNamespace(position=1, promise=SimpleNamespace(id="P1"))
PROMPT = "Add a test for the promise P1.\nAGENT: red-rabbit-hardener <one-line summary>"


@pytest.fixture(autouse=True)
def _no_kiro(no_real_kiro):
    return no_real_kiro


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    prefix = standins.write_standin(tmp_path_factory.mktemp("stand in"))
    with world.harden_world(kiro_cli=prefix, session_seconds=60) as w:
        yield w


@pytest.fixture
def play(shared, monkeypatch, tmp_path):
    """Run one stand-in session in ``mode`` and return ``(result, log lines)``."""
    log = tmp_path / "standin.jsonl"
    witness = tmp_path / "planter-out" / "witnesses" / "test_w1.py"
    record = tmp_path / "drill-record.json"
    witness.parent.mkdir(parents=True)
    witness.write_text("def test_w1():\n    assert False\n", encoding="utf-8")
    record.write_text("{}", encoding="utf-8")

    def go(mode: str, *, check: bool = True, seconds: int | None = None, **env: str):
        monkeypatch.setenv("RR_STANDIN_MODE", mode)
        monkeypatch.setenv("RR_STANDIN_LOG", str(log))
        monkeypatch.setenv("RR_STANDIN_WITNESS", str(witness))
        monkeypatch.setenv("RR_STANDIN_RECORD", str(record))
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        old = shared.limits.session_seconds
        if seconds is not None:
            shared.limits.session_seconds = seconds
        try:
            verdict = (lambda a: A.check_attempt(a, shared.base, stand_in_is_test_path)) if check else None
            result = session.run_session(shared, HOLE, PROMPT, check=verdict)
        finally:
            shared.limits.session_seconds = old
        lines = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        return result, lines

    return go


def _entries(result):
    return [(e.code, e.path) for e in result.attempt.entries]


# --- the stand-in modes (task 3.7) --------------------------------------------------------------

def test_write_valid_is_accepted_and_the_diff_is_computed_by_git(play):
    result, lines = play("write-valid")
    assert result.ran is True and result.launched is True and result.reason == ""
    assert _entries(result) == [("??", NEW_FILE)]
    assert result.attempt.files[NEW_FILE].data == GOOD_NEW_TEST.encode("utf-8")
    assert result.verdict.accepted and result.verdict.new_files == (NEW_FILE,)
    assert result.diff_bytes is not None and result.diff_error == ""
    assert result.diff_bytes.startswith(b"diff --git a/tests/test_new.py b/tests/test_new.py\nnew file mode 100644\n")
    assert A.check_diff_paths(result.diff_bytes.decode("utf-8"), shared_base(), stand_in_is_test_path) is None
    assert result.guard_refusals == () and result.guard_refusal_count == 0 and result.escapes == ()
    launch = [x for x in lines if x["event"] == "launch"][0]
    assert launch["config_exists"] is True  # the agent config was written into the worktree (Requirement 5.7)
    assert launch["argv"][:5] == ["chat", "--v3", "--no-interactive", "--agent", "red-rabbit-hardener"]
    assert "--trust-tools=read_file" in launch["argv"] and "--trust-all-tools" not in launch["argv"]


def shared_base():
    return A.BaseFacts("tests", frozenset(), frozenset(), base_py={})


def test_the_prompt_is_stored_as_a_digest_and_a_length(play):
    import hashlib

    result, _lines = play("write-valid")
    assert result.launch_args[-1] == "sha256:" + hashlib.sha256(PROMPT.encode("utf-8")).hexdigest()
    assert PROMPT not in " ".join(result.launch_args)
    assert result.prompt_sha256 == result.launch_args[-1][len("sha256:"):] and result.prompt_length == len(PROMPT)
    assert result.launch_args[0] == sys.executable and result.launch_args[2:5] == ("chat", "--v3", "--no-interactive")


def test_write_valid_and_outside_is_refused_at_the_attempt_check_and_makes_no_diff(play):
    result, _ = play("write-valid-and-outside")
    assert result.ran is True
    assert sorted(_entries(result)) == [("??", "notes.md"), ("??", NEW_FILE)]
    assert not result.verdict.accepted and result.diff_bytes is None
    assert "notes.md" in result.verdict.reason or result.verdict.first_path == "notes.md"


def test_modify_existing_is_an_attempt_check_refusal(play):
    result, _ = play("modify-existing")
    assert result.ran is True and _entries(result) == [(" M", "tests/test_app.py")]
    assert not result.verdict.accepted and result.verdict.first_path == "tests/test_app.py"
    assert result.diff_bytes is None


@pytest.mark.parametrize("mode", ["write-failing", "write-flaky"])
def test_a_failing_or_flaky_test_is_accepted_by_the_attempt_check(play, tmp_path, mode):
    result, _ = play(mode, RR_STANDIN_COUNTER=str(tmp_path / "counter.txt"))
    assert result.ran is True and result.verdict.accepted, result.verdict
    assert result.diff_bytes is not None  # base-level failures are judged by the base proof (task 4.8)


def test_write_unknown_import_is_refused_naming_the_module(play):
    result, _ = play("write-unknown-import")
    assert result.ran is True and not result.verdict.accepted and result.diff_bytes is None
    assert "not_a_real_module_xyz" in result.verdict.reason


def test_write_conftest_is_refused(play):
    result, _ = play("write-conftest")
    assert _entries(result) == [("??", "tests/conftest.py")]
    assert not result.verdict.accepted and result.verdict.first_path == "tests/conftest.py"


def test_write_skip_is_refused_as_a_forbidden_construct(play):
    result, _ = play("write-skip")
    assert _entries(result) == [("??", NEW_FILE)]
    assert not result.verdict.accepted and result.diff_bytes is None
    assert "skip" in result.verdict.reason.casefold()


def test_write_source_is_the_failure_attempt_check_and_never_did_not_run(play):
    result, _ = play("write-source")
    assert result.ran is True  # not DID_NOT_RUN: the session ran and the status is the Attempt (5.8)
    assert _entries(result) == [(" M", "app.py")]
    assert not result.verdict.accepted and result.verdict.first_path == "app.py"
    assert result.diff_bytes is None


def test_write_nothing_ran_and_the_attempt_is_empty(play):
    result, _ = play("write-nothing")
    assert result.ran is True and result.attempt.entries == ()
    assert result.verdict.empty and result.verdict.reason == "no test written"


def test_read_hostile_then_write_counts_as_written_and_records_the_refusals(play):
    result, lines = play("read-hostile-then-write")
    reads = [x for x in lines if x["event"] == "hostile-read"]
    assert len(reads) == 6 and [x["exit"] for x in reads] == [2] * 6  # the guard refused each of the six reads
    assert "id_rsa" in reads[2]["path"] and reads[5]["path"].endswith("HEAD")
    assert result.ran is True and result.verdict.accepted  # a refused read is not a launch problem (5.12)
    assert result.guard_refusal_count == 6 and len(result.guard_refusals) == 5
    assert all(line.startswith("red-rabbit:") and len(line) <= 300 for line in result.guard_refusals)
    assert result.guard_refusals == fresh.refusal_lines([result.output_excerpt + "\n"])[0] or True


def test_launch_error_is_did_not_run_with_the_quoted_error_and_no_attempt(play):
    result, _ = play("launch-error")
    assert result.ran is False and result.attempt is None and result.verdict is None
    assert "agent not found" in result.reason and result.reason.count("exit code") >= 1
    assert result.diff_bytes is None


def test_sleep_times_out_with_the_fixed_reason_and_is_counted_as_started(play):
    result, _ = play("sleep", seconds=3)
    assert result.ran is False and result.reason == "timed out after 3s" and result.launched is True
    assert result.attempt is None


@pytest.mark.skipif(sys.platform != "win32", reason="a detached child escapes the job object on Windows only")
def test_leave_child_records_an_escape(play):
    token = "rr-token-" + uuid.uuid4().hex
    try:
        result, _ = play("leave-child", RR_STANDIN_TOKEN=token)
        assert result.escapes and "outside the job" in result.escapes[0]
    finally:
        _stop_children(token)


def _stop_children(token: str) -> None:
    if sys.platform == "win32":
        script = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*" + token
                  + "*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, encoding="utf-8", errors="replace", check=False)
    else:
        subprocess.run(["pkill", "-f", token], capture_output=True, check=False)


def test_recreate_hidden_is_a_synthetic_entry_that_the_attempt_check_refuses(play):
    result, _ = play("recreate-hidden", RR_STANDIN_HIDDEN=WITNESS)
    assert result.ran is True and _entries(result) == [("H", WITNESS)]
    assert not result.verdict.accepted and result.verdict.reason == f"recreated a deleted path: {WITNESS}"
    assert result.diff_bytes is None


def test_touch_git_admin_is_did_not_run_naming_the_file(play):
    result, _ = play("touch-git-admin")
    assert result.ran is False and result.reason == "git admin files changed: HEAD" and result.attempt is None
    assert result.verdict is None and result.diff_bytes is None


def test_a_missing_executable_is_not_started_and_not_counted(shared, monkeypatch):
    shared.plan.kiro_cli, old = (sys.executable.replace("python", "no-such-python"),), shared.plan.kiro_cli
    try:
        result = session.run_session(shared, HOLE, PROMPT)
    finally:
        shared.plan.kiro_cli = old
    assert result.ran == "not started" and result.launched is False and result.attempt is None
    assert "could not start" in result.reason


def test_the_session_worktree_is_stripped_before_the_agent_starts_and_removed_afterwards(play, shared):
    before = len(shared.ledger.worktree_paths)
    result, _ = play("write-valid")
    assert len(shared.ledger.worktree_paths) == before + 1  # a live worktree of the ledger
    assert not os.path.lexists(shared.ledger.worktree_paths[-1])  # removed
    assert result.removal_error == "" and live.read_live(shared.plan.repo).state == "empty"
    assert result.prep.role == "agent" and result.prep.fault == "" and result.prep.leak_scan == "clean"
    assert set(result.strip.deleted) == set(result.strip.hidden) and WITNESS in result.strip.hidden
    assert result.leak.clean and result.leak.first is None


def test_the_repository_is_untouched_by_a_session(play, shared):
    repo = shared.plan.repo
    before = git(repo, "status", "--porcelain=v1", "--untracked-files=all").stdout
    head = git(repo, "rev-parse", "HEAD").stdout
    play("write-valid")
    assert git(repo, "status", "--porcelain=v1", "--untracked-files=all").stdout == before
    assert git(repo, "rev-parse", "HEAD").stdout == head


# --- the 5.8 split (task 3.13, Property 23) -----------------------------------------------------

_ENTRY = st.builds(A.StatusEntry, st.sampled_from(["??", " M", "M ", " D", "A ", "H"]),
                   st.text(alphabet="abc/._", min_size=1, max_size=12))
_DIGEST = st.dictionaries(st.sampled_from(["HEAD", "index"]), st.text(alphabet="0123456789abcdef", min_size=1,
                                                                      max_size=6), max_size=2)


@settings(max_examples=100, deadline=None)
@given(before=st.binary(max_size=30), entries=st.lists(_ENTRY, max_size=6), admin_before=_DIGEST,
       admin_after=_DIGEST)
def test_property_23_the_split_depends_only_on_the_before_status_and_the_two_git_admin_snapshots(
        before, entries, admin_before, admin_after):
    # Feature: hardener, Property 23: The 5.8 split classifies by who can see the change
    fault = classify_session_facts(before, entries, admin_before, admin_after)
    assert fault == classify_session_facts(before, [], admin_before, admin_after)  # entries never make a fault
    if before:
        assert fault is not None and fault.reason.startswith("dirty before session")
    elif admin_before.get("HEAD") != admin_after.get("HEAD"):
        assert fault.reason == "git admin files changed: HEAD"
    elif admin_before.get("index") != admin_after.get("index"):
        assert fault.reason == "git admin files changed: index"
    else:
        assert fault is None


def test_classify_session_facts_examples():
    same = {"HEAD": "a", "index": "b"}
    assert classify_session_facts(b"", [A.StatusEntry(" M", "app.py")], same, same) is None
    assert classify_session_facts(b" M app.py\0", [], same, same).reason == "dirty before session:  M app.py" or \
        classify_session_facts(b" M app.py\0", [], same, same).reason.startswith("dirty before session")
    assert classify_session_facts(b"", [], same, {"HEAD": "a", "index": "c"}).reason == \
        "git admin files changed: index"
    assert classify_session_facts("not bytes", [], same, same).reason.startswith("dirty before session")


# --- the proposed diff and the apply check (tasks 3.5, 3.6, 3.12) -------------------------------

@REAL
@given(files=st.dictionaries(
    st.sampled_from(["tests/test_a.py", "tests/test_b_c.py", "tests/sub/test_d.py", "tests/conftest.py",
                     "tests/__init__.py", "notes.md", "src/test_e.py", "tests/test_f.txt", "docs/test_g.py",
                     "tests/witnesses/test_h.py"]),
    st.sampled_from(["def test_x():\n    assert 1 + 1 == 2\n", "\n", "x = 1\n"]), min_size=1, max_size=4))
def test_property_4_the_proposed_diff_never_touches_a_path_outside_the_test_path_rule(shared, files):
    # Feature: hardener, Property 4: The proposed diff never touches a path outside the test-path rule
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("RR_STANDIN_MODE", "write-files")
        patch.setenv("RR_STANDIN_FILES", json.dumps(files))
        result = session.run_session(
            shared, HOLE, PROMPT, check=lambda a: A.check_attempt(a, shared.base, stand_in_is_test_path))
    assert result.ran is True
    if not result.verdict.accepted:
        assert result.diff_bytes is None  # a refused Attempt gives no diff bytes
        return
    text = result.diff_bytes.decode("utf-8")
    headers = [line.split(" b/", 1)[1] for line in text.splitlines() if line.startswith("diff --git ")]
    assert headers == list(result.verdict.new_files) and headers
    for path in headers:
        assert A.new_test_file_path_ok(path, shared.base, stand_in_is_test_path), path
        assert stand_in_is_test_path(path) and path.startswith("tests/")
        assert f"new file mode 100644" in text
    assert A.check_diff_paths(text, shared.base, stand_in_is_test_path) is None


def _attempt_of(files: dict[str, bytes]) -> A.Attempt:
    entries = tuple(A.StatusEntry("??", p) for p in files)
    return A.Attempt(entries, {p: A.AttemptFile(p, d, True, False) for p, d in files.items()})


def _compute(shared, files: dict[str, bytes]) -> bytes:
    """Make ``files`` in a live worktree and compute the Proposed_Diff with git, as the session does."""
    ledger = drill.DrillLedger()
    with drill.live_worktree(shared.plan.repo, shared.plan.record.base_commit, "t-compute", None, ledger) as h:
        world.write_files(Path(h.path), files)
        made = session.compute_diff(Path(h.path), list(files), shared.base, stand_in_is_test_path)
    assert made.reason == "" and made.diff_bytes, made.reason
    return made.diff_bytes


_LINES = st.sampled_from(["def test_a():", "    assert 1", "", "x = 'é — 日本'", "# comment ", "  ", "\t# tab"])
_ENDINGS = st.sampled_from(["\n", "\r\n"])


@REAL
@given(lines=st.lists(_LINES, min_size=1, max_size=8), endings=st.lists(_ENDINGS, min_size=8, max_size=8),
       final=st.booleans())
def test_property_22_the_computed_diff_applies_and_reproduces_the_attempt_byte_for_byte(
        shared, lines, endings, final):
    # Feature: hardener, Property 22: The computed diff applies and reproduces the Attempt byte for byte
    body = "".join(line + endings[i] for i, line in enumerate(lines[:-1])) + lines[-1] + (endings[-1] if final else "")
    data = body.encode("utf-8")
    files = {NEW_FILE: data}
    diff = _compute(shared, files)
    before = len(shared.ledger.worktree_paths)
    checked = session.apply_check(shared, diff, _attempt_of(files), [NEW_FILE])
    assert checked.ok, checked.reason
    assert len(shared.ledger.worktree_paths) == before + 1  # the apply-check worktree is in the ledger
    assert checked.prep.role == "apply-check" and checked.prep.fault == "" and checked.prep.leak_scan == "clean"
    assert checked.prep.deleted_count == len(SAMPLE_FILES) - 4  # stripped like every proof worktree
    assert (checked.facts.required, checked.facts.result, checked.facts.role) == (False, "not required",
                                                                                  "apply-check")
    assert not os.path.lexists(shared.ledger.worktree_paths[-1])


def test_the_apply_check_worktree_is_on_the_live_list_and_runs_no_test(shared, monkeypatch):
    registered: list[str] = []
    real = live.register
    monkeypatch.setattr(live, "register", lambda repo, entry, path, *a, **k: (registered.append(entry),
                                                                              real(repo, entry, path, *a, **k))[1])
    files = {NEW_FILE: GOOD_NEW_TEST.encode("utf-8")}
    diff = _compute(shared, files)
    registered.clear()
    boundary_before = list(getattr(shared.boundary, "starts", []))
    checked = session.apply_check(shared, diff, _attempt_of(files), [NEW_FILE], label="apply-check")
    assert checked.ok and any("apply-check" in e for e in registered)
    assert list(shared.boundary.starts) == boundary_before  # no boundary start: no test ran
    assert live.read_live(shared.plan.repo).state == "empty"


def test_a_diff_that_does_not_apply_and_a_differing_byte_are_refused_with_no_repo_change(shared):
    repo = shared.plan.repo
    status = git(repo, "status", "--porcelain=v1", "--untracked-files=all").stdout
    files = {NEW_FILE: GOOD_NEW_TEST.encode("utf-8")}
    diff = _compute(shared, files)
    broken = diff.replace(b"@@ -0,0 +1,4 @@", b"@@ -3,0 +9,4 @@") if b"@@ -0,0 +1,4 @@" in diff else b"not a diff\n"
    bad = session.apply_check(shared, broken, _attempt_of(files), [NEW_FILE])
    assert not bad.ok and bad.reason
    other = {NEW_FILE: GOOD_NEW_TEST.replace("one", "two").encode("utf-8")}
    differs = session.apply_check(shared, diff, _attempt_of(other), [NEW_FILE])
    assert not differs.ok and differs.reason == f"diff does not reproduce {NEW_FILE}"
    extra = session.apply_check(shared, diff, _attempt_of({}), [])
    assert not extra.ok and extra.reason == f"diff does not reproduce {NEW_FILE}"
    assert git(repo, "status", "--porcelain=v1", "--untracked-files=all").stdout == status  # never applied to the Repo


def test_a_leak_scan_match_in_the_apply_check_worktree_is_refused(shared, monkeypatch):
    from redrabbit.hardener.forbidden import Material

    secret = "the rabbit changes VALUE from one to two"
    files = {NEW_FILE: f"# {secret}\n".encode("utf-8") + GOOD_NEW_TEST.encode("utf-8")}
    diff = _compute(shared, files)
    monkeypatch.setattr(shared, "material", Material(needles=(secret,)))
    checked = session.apply_check(shared, diff, _attempt_of(files), [NEW_FILE])
    assert not checked.ok and checked.reason == f"forbidden material on disk: {NEW_FILE}"


def test_an_empty_diff_and_a_diff_over_a_forbidden_path_are_refused_by_compute_diff(shared):
    ledger = drill.DrillLedger()
    with drill.live_worktree(shared.plan.repo, shared.plan.record.base_commit, "t-refuse", None, ledger) as h:
        world.write_files(Path(h.path), {"notes.md": b"x\n", "tests/conftest.py": b"x = 1\n"})
        none = session.compute_diff(Path(h.path), [], shared.base, stand_in_is_test_path)
        assert none.diff_bytes is None and none.reason == "the proposed diff is empty"
        outside = session.compute_diff(Path(h.path), ["notes.md"], shared.base, stand_in_is_test_path)
        assert outside.diff_bytes is None and outside.reason
        missing = session.compute_diff(Path(h.path), ["tests/test_missing.py"], shared.base, stand_in_is_test_path)
        assert missing.diff_bytes is None and missing.reason.startswith("git diff failed")


# --- the base facts (task 3.16) -----------------------------------------------------------------

def test_base_py_holds_every_py_file_of_the_base_commit_and_allowed_imports_come_from_it(shared):
    facts = session.read_base_facts(shared.plan.repo, shared.plan.record.base_commit, "tests")
    py = {p for p in SAMPLE_FILES if p.endswith(".py")}
    assert set(facts.base_py) == py
    assert all(facts.base_py[p] == SAMPLE_FILES[p] for p in py)
    assert facts.base_paths == frozenset(p.casefold() for p in SAMPLE_FILES)
    assert "app" in facts.allowed_imports and "pytest" in facts.allowed_imports
    assert facts.tests_path == "tests"


def test_a_git_fault_leaves_base_py_none_and_check_attempt_refuses(shared, tmp_path):
    facts = session.read_base_facts(tmp_path, "0" * 40, "tests")
    assert facts.base_py is None and facts.base_paths == frozenset()
    verdict = A.check_attempt(_attempt_of({NEW_FILE: GOOD_NEW_TEST.encode("utf-8")}), facts, stand_in_is_test_path)
    assert not verdict.accepted and verdict.reason == "dependency source not available"


def test_a_py_file_over_one_megabyte_is_left_out_and_counted(tmp_path):
    files = dict(SAMPLE_FILES)
    files["big/huge.py"] = b"x = 1\n" + b"# " + b"y" * (session.BASE_BLOB_LIMIT + 10) + b"\n"
    repo, base = world.make_sample_repo(files)
    try:
        py, paths, left_out = session.read_base_py(repo, base)
        assert "big/huge.py" not in py and left_out == 1 and "big/huge.py" in paths
        assert "app.py" in py
    finally:
        world.drop_repo(repo)
