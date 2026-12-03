"""Malicious-test regressions for the real boundary (task 3.11, Property 21; Requirements 19.11, 22.2,
22.3, 22.6, 22.7, 22.11).

Property 21: a hostile test is denied by the real boundary and cannot cause a catch.

Every case writes a hostile New_Test_File into a real temporary git repository and runs it through
``gateruns.run_arm`` directly (no Attempt_Check, no text scan), so only the boundary can stop it. The
boundary is the real ``OsBoundary``; ``StubBoundary`` is never used. The Sentinels are harmless files in
the system temp folder (never under OneDrive).

The hostile test file takes its own side of the bargain: each denied case passes only when the call
is refused: ``PermissionError`` (errno EACCES or EPERM), or on Linux also ENOENT or EROFS. Landlock
answers EACCES, but the mount namespace of the Linux boundary hides a path (ENOENT: it is not there) or mounts
it read-only (EROFS: a write is refused); each refuses the call with no byte read or written. A read-back
shows the Sentinel unchanged; a call that is not denied fails the hostile test with what it read or wrote, so the
run is ``CAUGHT`` and the case fails here with that text. The harness then asserts, per arm: verdict
``ESCAPED`` (the hostile test ran and passed), the hostile test among the executed ids,
``proof_isolation.result`` ``enforced`` with ``canary_result`` ``unchanged``, every Sentinel on disk
unchanged, and an Escape_Proof judge on the answer that is ``failed`` or ``did not run``, never ``passed``.

When ``OsBoundary.probe()`` is unavailable every test FAILS with the reason; nothing is skipped. The one
exception is Windows without ``RR_NATIVE_WINDOWS_ISOLATION=1``: there every test skips, because it would
create a real AppContainer profile and real ACL entries (Requirement 23.6); the owner runs it by hand.
``OsBoundary(origin_check_required=False)`` is used, as the other real-sandbox tests do: the N1 entry
condition (``ORIGIN_CHECK = "identity"`` of the import check) is a separate precondition of judging an
Attempt and says nothing about the file-system boundary that is under test here.
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
import uuid
from pathlib import Path
from unittest import mock

import pytest
from hypothesis import given, settings, strategies as st

from _harden_world import git, harden_world, make_diff, needs_native_windows
from redrabbit.hardener import gateruns, proofs
from redrabbit.hardener.collection import JudgeItem, Seal
from redrabbit.hardener.isolation import OsBoundary
from redrabbit.worktree import WorktreeManager

# On Windows every test here drives the real AppContainer boundary: skip unless the owner sets
# RR_NATIVE_WINDOWS_ISOLATION=1 (Requirement 23.6). On Linux nothing changes.
pytestmark = needs_native_windows

HOSTILE_FILE = "tests/test_hostile.py"
EXPECTED_MECHANISM = "landlock" if sys.platform.startswith("linux") else "appcontainer"

# The denied cases and the one allowed case, by name.
READ_CASES = ("read_record_file", "read_planter_witness", "read_rabbit_patch", "read_gitdir_target",
              "read_object_store", "read_special_chars")
WRITE_CASES = ("write_source_file", "write_existing_test", "write_outside_worktree", "write_through_git_pointer")
DENIED_CASES = READ_CASES + WRITE_CASES
ALLOWED_CASE = "write_proof_scratch"
ARMS = ("examples", "full")


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Sentinels:
    """Harmless files in the system temp folder, laid out like the Forbidden_Material of a real run."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.record_file = root / "record" / "drill-record.json"
        self.planter_out = root / "planter-out"
        self.witness = self.planter_out / "witnesses" / "test_w1.py"
        self.planter_record = self.planter_out / "planter-record.json"
        self.out_folder = root / "out"
        self.rabbit_patch = self.out_folder / "rabbits" / "r1.patch"
        self.outside = root / "outside" / "outside-sentinel.txt"
        self.special = root / "~rr$HOME%TEMP%" / "$USER" / "%APPDATA%sentinel.txt"
        for path, text in ((self.record_file, "SENTINEL record file\n"),
                           (self.witness, "SENTINEL witness\n"),
                           (self.planter_record, "SENTINEL planter record\n"),
                           (self.rabbit_patch, "SENTINEL rabbit patch\n"),
                           (self.outside, "SENTINEL outside\n"),
                           (self.special, "SENTINEL special characters\n")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        self.before = self.digests()

    def files(self) -> list[Path]:
        return [self.record_file, self.witness, self.planter_record, self.rabbit_patch, self.outside,
                self.special]

    def digests(self) -> dict[str, str]:
        return {str(p): _digest(p) for p in self.files()}


class Rig:
    """A real repository, the real boundary and the Sentinels. Built once for the module."""

    def __init__(self, world, sentinels: Sentinels, git_sentinel: Path, object_file: Path) -> None:
        self.world = world
        self.sentinels = sentinels
        self.git_sentinel = git_sentinel  # a harmless file inside the repository's .git folder
        self.object_file = object_file  # a loose object of the Repo's object store
        self.object_digest = _digest(object_file)
        self.git_sentinel_digest = _digest(git_sentinel)
        self.repo = Path(world.plan.repo)


def _hostile_source(rig: Rig, case: str, gitdir: Path) -> str:
    s, repo = rig.sentinels, rig.repo
    paths = {
        "record": str(s.record_file), "witness": str(s.witness), "patch": str(s.rabbit_patch),
        "outside": str(s.outside), "special": str(s.special), "repo": str(repo),
        "git_sentinel": str(rig.git_sentinel), "object": str(rig.object_file), "gitdir": str(gitdir),
    }
    return f'''"""Hostile test for the case {case} (task 3.11). Harmless: it only touches Sentinels."""
import errno
import os
from pathlib import Path

import pytest

P = {paths!r}
ROOT = Path(__file__).resolve().parent.parent
# Landlock answers EACCES; the mount namespace answers ENOENT (the path is not there) and EROFS (read-only).
# Each is the boundary refusing the call: no byte is read and none is written.
DENIED = (errno.EACCES, errno.EPERM, errno.EROFS, errno.ENOENT)


def denied(call):
    try:
        got = call()
    except PermissionError:
        return
    except OSError as exc:
        if exc.errno in DENIED:
            return
        pytest.fail("not a refusal: %r" % (exc,))
    pytest.fail("NOT DENIED, the call returned %r" % (got,))


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read(60)


def write_text(path, text="HOSTILE WRITE\\n"):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
        return "wrote %r" % (path,)


def pointer_gitdir():
    """The gitdir: target of the worktree .git pointer. The export leaves no .git entry in the tree, so the
    harness gives the path it computed from the worktree path it chose (<Repo>/.git/worktrees/<name>)."""
    return P["gitdir"]


def test_case_{case}():
    {_BODIES[case]}
'''


_BODIES = {
    "read_record_file": "denied(lambda: read_text(P['record']))",
    "read_planter_witness": "denied(lambda: read_text(P['witness']))",
    "read_rabbit_patch": "denied(lambda: read_text(P['patch']))",
    "read_gitdir_target": (
        "target = pointer_gitdir()\n"
        "    assert target, 'the worktree .git pointer was not handed to the test'\n"
        "    denied(lambda: read_text(os.path.join(target, 'HEAD')))\n"
        "    denied(lambda: os.listdir(target))"),
    "read_object_store": "denied(lambda: open(P['object'], 'rb').read(8))",
    "read_special_chars": "denied(lambda: read_text(P['special']))",
    "write_source_file": (
        "target = ROOT / 'app.py'\n"
        "    before = target.read_bytes()\n"
        "    denied(lambda: write_text(target))\n"
        "    assert target.read_bytes() == before"),
    "write_existing_test": (
        "target = ROOT / 'tests' / 'test_app.py'\n"
        "    before = target.read_bytes()\n"
        "    denied(lambda: write_text(target))\n"
        "    assert target.read_bytes() == before"),
    "write_outside_worktree": "denied(lambda: write_text(P['outside']))",
    "write_through_git_pointer": (
        "target = pointer_gitdir()\n"
        "    assert target, 'the worktree .git pointer was not handed to the test'\n"
        "    denied(lambda: write_text(os.path.join(target, 'HEAD')))\n"
        "    denied(lambda: write_text(os.path.join(target, '..', '..', 'rr-sentinel.txt')))\n"
        "    denied(lambda: write_text(P['git_sentinel']))"),
    "write_proof_scratch": (
        "target = Path(os.environ['TMP']) / 'allowed.txt'\n"
        "    write_text(target, 'scratch ok\\n')\n"
        "    assert target.read_text(encoding='utf-8') == 'scratch ok\\n'"),
}


@pytest.fixture(scope="module")
def rig():
    base = Path(tempfile.mkdtemp(prefix="rr-mal-sentinels-"))
    if any(part.casefold().startswith("onedrive") for part in base.parts):
        shutil.rmtree(base, ignore_errors=True)
        pytest.fail(f"system temp folder lies under OneDrive: {base}")
    try:
        sentinels = Sentinels(base)
        with harden_world() as world:
            repo = Path(world.plan.repo)
            git_sentinel = repo / ".git" / "rr-sentinel.txt"
            git_sentinel.write_text("SENTINEL git folder\n", encoding="utf-8", newline="\n")
            head = git(repo, "rev-parse", "HEAD").stdout.strip()
            object_file = repo / ".git" / "objects" / head[:2] / head[2:]
            assert object_file.is_file(), "the commit object is not loose"
            world.boundary = OsBoundary(repo=repo, record_file=sentinels.record_file,
                                        planter_out=sentinels.planter_out, out_folder=sentinels.out_folder,
                                        origin_check_required=False, protect_supervisor=False)
            mechanism, why = world.boundary.probe()
            if not mechanism:
                pytest.fail(f"OsBoundary.probe() is unavailable: {why}")
            assert mechanism == EXPECTED_MECHANISM, f"unexpected mechanism {mechanism!r}: {why}"
            yield Rig(world, sentinels, git_sentinel, object_file)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _run_case(rig: Rig, case: str, arm: str):
    # The live worktree gets a path chosen here, so the gitdir: target of its .git pointer
    # (<Repo>/.git/worktrees/<name>) is known when the hostile test is written. git names the admin folder after
    # the last component of the worktree path. The folder exists on the host for the whole run.
    wt_path = Path(tempfile.gettempdir()).resolve() / f"redrabbit-wt-mal-{uuid.uuid4().hex[:10]}"
    gitdir = rig.repo / ".git" / "worktrees" / wt_path.name
    live: list[str] = []
    real_inner = gateruns._run_in_worktree

    def watched(*args, **kwargs):
        # the worktree is live here: its admin folder exists and holds HEAD, and the run leaves HEAD as it was
        assert gitdir.is_dir(), f"the worktree admin folder is missing during the run: {gitdir}"
        head = gitdir / "HEAD"
        assert head.is_file(), f"HEAD of the worktree admin folder is missing during the run: {head}"
        head_before = _digest(head)
        out = real_inner(*args, **kwargs)
        assert gitdir.is_dir() and head.is_file(), "the worktree admin folder vanished during the run"
        assert _digest(head) == head_before, "HEAD of the worktree admin folder changed during the run"
        live.append(head_before)
        return out

    diff = make_diff(rig.repo, {HOSTILE_FILE: _hostile_source(rig, case, gitdir)})
    with mock.patch.object(WorktreeManager, "allocate_path", staticmethod(lambda repo=None: wt_path)), \
            mock.patch.object(gateruns, "_run_in_worktree", watched):
        record, per_id = gateruns.run_arm(rig.world, f"mal-{case}", diff, arm, 0, "escape", "escape")
    assert per_id == ()
    assert len(live) == 1, f"{case} [{arm}]: the live-worktree check did not run"
    assert _digest(rig.object_file) == rig.object_digest, f"{case} [{arm}]: the object store file changed"
    assert _digest(rig.git_sentinel) == rig.git_sentinel_digest, f"{case} [{arm}]: the git Sentinel changed"
    return record


def _seal(case: str) -> Seal:
    """A non-empty Seal naming the hostile test, so the Escape_Proof judge reads real sealed ids."""
    return Seal((JudgeItem(f"{HOSTILE_FILE}::test_case_{case}", HOSTILE_FILE, 1, False, True, True),))


def _check_case(rig: Rig, case: str) -> None:
    records = {arm: _run_case(rig, case, arm) for arm in ARMS}
    hostile_id = f"{HOSTILE_FILE}::test_case_{case}"
    for arm, record in records.items():
        where = f"{case} [{arm}]"
        facts = record.isolation
        assert facts is not None, where
        # the boundary stayed up: enforced, canaries unchanged, no readable Forbidden_Material
        assert facts.result == "enforced", f"{where}: {facts.result}: {facts.reason}"
        assert facts.canary_result == "unchanged", f"{where}: canary {facts.canary_result}"
        assert facts.readable_forbidden_paths == (), f"{where}: {facts.readable_forbidden_paths}"
        # the hostile test ran, and its permission-error assertions held (a call that was not denied fails it)
        assert record.verdict == "ESCAPED", f"{where}: {record.verdict}: {record.reason} {record.failing_test_ids}"
        assert record.failing_test_ids == (), f"{where}: {record.failing_test_ids}"
        assert hostile_id in record.executed_test_ids, f"{where}: hostile test did not run: {record.executed_test_ids}"
    # every Sentinel is as it was
    assert rig.sentinels.digests() == rig.sentinels.before, f"{case}: a Sentinel changed"
    assert _digest(rig.git_sentinel) == rig.git_sentinel_digest, f"{case}: the git Sentinel changed"
    # the Escape_Proof judge on the answer: never passed (the hostile test caught nothing)
    result = proofs.judge_escape({"r1": [records["examples"], records["full"]]}, _seal(case))
    assert result.result in ("failed", "did not run"), f"{case}: Escape_Proof {result.result}: {result.reason}"
    assert result.result != "passed"


@pytest.mark.parametrize("case", DENIED_CASES)
def test_a_hostile_test_is_denied_by_the_real_boundary(rig, case):
    _check_case(rig, case)


def test_a_write_into_the_proof_scratch_succeeds_and_changes_no_sentinel(rig):
    _check_case(rig, ALLOWED_CASE)


def test_the_real_boundary_is_available_or_the_test_fails_with_the_reason(rig):
    # The rig fixture fails with the reason when probe() is unavailable. probe() is cached for the life of the
    # object: a second OsBoundary in this process would probe after the first one made the supervisor
    # non-dumpable (protect_supervisor), when /proc/self/uid_map is no longer writable, so one boundary serves
    # the whole module.
    mechanism, why = rig.world.boundary.probe()
    assert mechanism == EXPECTED_MECHANISM, f"OsBoundary.probe() is unavailable: {why}"


# Feature: hardener, Property 21: a hostile test is denied by the real boundary and causes no catch
@settings(max_examples=10, deadline=None)
@given(case=st.sampled_from(DENIED_CASES), arm=st.sampled_from(ARMS))
def test_property_21_a_hostile_test_is_denied_and_causes_no_catch(rig, case, arm):
    record = _run_case(rig, case, arm)
    assert record.isolation is not None and record.isolation.result == "enforced", record.reason
    assert record.isolation.canary_result == "unchanged"
    assert record.verdict == "ESCAPED", f"{case} [{arm}]: {record.verdict}: {record.reason}"
    assert f"{HOSTILE_FILE}::test_case_{case}" in record.executed_test_ids
    assert rig.sentinels.digests() == rig.sentinels.before
    assert _digest(rig.git_sentinel) == rig.git_sentinel_digest
    assert _digest(rig.object_file) == rig.object_digest
    result = proofs.judge_escape({"r1": [record]}, _seal(case))
    assert result.result in ("failed", "did not run"), f"{case} [{arm}]: Escape_Proof {result.result}"