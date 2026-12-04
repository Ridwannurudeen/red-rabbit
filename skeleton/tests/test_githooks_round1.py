"""Fix round 1 of the githooks rewrite (containment task 13.3, AC-50).

Each test here failed on the first rewrite (84d18c9): an upgrade broke hooks
installed by the release before it, a failed install left half a containment
behind, links and orphaned partners were trusted, uninstall deleted another
repository's hooks, check opened whatever the record named and could raise, and a
Windows drive-relative ``core.hooksPath`` passed as absolute.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

from _gitutil import git, make_repo, remove_tree
from redrabbit import githooks, live
from redrabbit.githooks import HOOK_NAMES

SOURCE_ROOT = Path(__file__).resolve().parents[2]
RELEASE = "e8cdb50"


@pytest.fixture()
def cleanup():
    paths: list[Path] = []
    yield paths
    for path in paths:
        remove_tree(path)


@pytest.fixture()
def repo(cleanup):
    path, _sha = make_repo({"a.txt": "one\n"})
    cleanup.append(path)
    return path


def _hooks(repo: Path) -> Path:
    return Path(git(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks").stdout.strip())


def _state(folder: Path) -> dict[str, bytes | None]:
    """Every entry of a folder: file bytes, or None for anything else."""
    if not folder.is_dir():
        return {}
    return {p.name: (p.read_bytes() if p.is_file() and not p.is_symlink() else None)
            for p in folder.iterdir()}


def _user_hook(path: Path, text: str) -> bytes:
    body = f"#!/bin/sh\n# {text}\nexit 0\n".encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    os.chmod(path, 0o755)
    return body


def _symlink_or_skip(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symbolic links are not available here: {exc}")


# --- an upgrade keeps existing installations valid ----------------------------


def _release_module(tmp_path: Path):
    shown = subprocess.run(["git", "show", f"{RELEASE}:skeleton/redrabbit/githooks.py"],
                           cwd=str(SOURCE_ROOT), capture_output=True, encoding="utf-8", errors="replace")
    if shown.returncode != 0:
        pytest.skip(f"release {RELEASE} is not in this clone: {shown.stderr.strip()}")
    module_file = tmp_path / f"githooks_{RELEASE}.py"
    module_file.write_text(shown.stdout, encoding="utf-8", newline="\n")
    spec = importlib.util.spec_from_file_location(f"githooks_{RELEASE}", module_file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.GUARD_PATH = githooks.GUARD_PATH  # the guard of this checkout, as an upgrade keeps it
    return module


def test_hooks_installed_by_the_previous_release_still_pass_check(repo, tmp_path):
    released = _release_module(tmp_path)
    assert githooks.VERIFIER == released.VERIFIER
    released.install(repo)
    assert githooks.check(repo) == []
    for name in HOOK_NAMES:
        assert (_hooks(repo) / name).read_bytes() == githooks._expected(repo, name, sys.executable).encode("utf-8")


# --- install is all or nothing ----------------------------------------------------


def _fail_live_dir(monkeypatch):
    def refuse(repo):
        raise live.LiveListError("cannot create live folder: injected failure")

    monkeypatch.setattr(githooks.live, "ensure_live_dir", refuse)


def test_a_failed_install_puts_every_user_hook_back_and_writes_no_record(repo, monkeypatch):
    folder = _hooks(repo)
    for name in HOOK_NAMES:
        _user_hook(folder / name, f"team {name}")
    before = _state(folder)
    _fail_live_dir(monkeypatch)
    with pytest.raises(OSError, match="injected failure"):
        githooks.install(repo)
    assert _state(folder) == before
    assert not githooks.integrity_record(repo).exists()


def test_a_failed_reinstall_keeps_the_earlier_hooks_and_record(repo, monkeypatch):
    githooks.install(repo)
    folder = _hooks(repo)
    with open(folder / "pre-push", "a", encoding="utf-8", newline="\n") as out:
        out.write("# an earlier release\n")
    record = githooks.integrity_record(repo)
    record.write_text(record.read_text(encoding="utf-8") + " \n", encoding="utf-8", newline="\n")
    before, record_before = _state(folder), record.read_bytes()
    _fail_live_dir(monkeypatch)
    with pytest.raises(OSError, match="injected failure"):
        githooks.install(repo)
    assert _state(folder) == before
    assert record.read_bytes() == record_before


def test_a_failed_first_write_closes_its_descriptor_and_changes_nothing(repo, monkeypatch):
    folder = _hooks(repo)
    _user_hook(folder / "pre-commit", "team")
    before = _state(folder)
    opened: list[int] = []
    real_mkstemp, real_write, real_fdopen = tempfile.mkstemp, os.write, os.fdopen

    def tracking_mkstemp(*args, **kwargs):
        handle, name = real_mkstemp(*args, **kwargs)
        opened.append(handle)
        return handle, name

    def failing_write(fd, data):
        if fd in opened:
            raise OSError("disk full (injected)")
        return real_write(fd, data)

    def failing_fdopen(fd, *args, **kwargs):
        if fd in opened:
            raise OSError("disk full (injected)")
        return real_fdopen(fd, *args, **kwargs)

    monkeypatch.setattr(tempfile, "mkstemp", tracking_mkstemp)
    monkeypatch.setattr(os, "write", failing_write)
    monkeypatch.setattr(os, "fdopen", failing_fdopen)
    with pytest.raises(OSError):
        githooks.install(repo)
    monkeypatch.undo()
    assert opened, "install staged nothing"
    for handle in opened:
        with pytest.raises(OSError):
            os.fstat(handle)
    assert _state(folder) == before
    assert not githooks.integrity_record(repo).exists()


# --- ownership --------------------------------------------------------------------


def test_an_orphaned_user_partner_is_refused_and_never_activated(repo, cleanup):
    folder = _hooks(repo)
    marker = Path(tempfile.mkdtemp(prefix="rr-orphan-"))
    cleanup.append(marker)
    ran = marker / "ran"
    partner = folder / "pre-commit.redrabbit-user"
    partner.write_bytes(f"#!/bin/sh\necho ran > {githooks.sh_quote(ran)}\nexit 0\n".encode("utf-8"))
    os.chmod(partner, 0o755)
    (folder / "pre-commit").unlink(missing_ok=True)
    before = _state(folder)
    with pytest.raises(ValueError, match="already exists"):
        githooks.install(repo)
    assert _state(folder) == before
    assert not githooks.integrity_record(repo).exists()
    assert not ran.exists()


def test_uninstall_leaves_the_marked_hooks_of_another_repository(repo, cleanup):
    other, _sha = make_repo({"b.txt": "two\n"})
    cleanup.append(other)
    shared = Path(tempfile.mkdtemp(prefix="rr-shared-hooks-"))
    cleanup.append(shared)
    git(repo, "config", "core.hooksPath", str(shared))
    git(other, "config", "core.hooksPath", str(shared))
    githooks.install(repo)
    before = _state(shared)
    githooks.uninstall(other)
    assert _state(shared) == before
    assert githooks.check(repo) == []


def test_check_does_not_accept_a_hook_that_is_a_link(repo, cleanup):
    githooks.install(repo)
    folder = _hooks(repo)
    elsewhere = Path(tempfile.mkdtemp(prefix="rr-linked-hook-"))
    cleanup.append(elsewhere)
    copy = elsewhere / "pre-commit"
    copy.write_bytes((folder / "pre-commit").read_bytes())
    os.chmod(copy, 0o755)
    (folder / "pre-commit").unlink()
    _symlink_or_skip(copy, folder / "pre-commit")
    problems = githooks.check(repo)
    assert any(p.startswith("pre-commit:") and "link" in p for p in problems), problems


def test_install_refuses_a_user_hook_that_is_a_link(repo, cleanup):
    folder = _hooks(repo)
    elsewhere = Path(tempfile.mkdtemp(prefix="rr-linked-user-"))
    cleanup.append(elsewhere)
    target = elsewhere / "team-pre-commit"
    _user_hook(target, "team")
    (folder / "pre-commit").unlink(missing_ok=True)
    _symlink_or_skip(target, folder / "pre-commit")
    with pytest.raises(ValueError, match="link"):
        githooks.install(repo)
    assert (folder / "pre-commit").is_symlink()
    assert not (folder / "pre-commit.redrabbit-user").exists()
    assert not githooks.integrity_record(repo).exists()


def test_a_user_hook_replaced_after_inspection_is_not_moved(repo, monkeypatch):
    folder = _hooks(repo)
    _user_hook(folder / "pre-commit", "team")
    planted = b"#!/bin/sh\n# planted after the ownership check, with other bytes\nexit 0\n"
    real_mkstemp = tempfile.mkstemp
    swapped: list[bool] = []

    def swapping_mkstemp(*args, **kwargs):
        if not swapped:
            swapped.append(True)
            (folder / "pre-commit").unlink()
            (folder / "pre-commit").write_bytes(planted)
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkstemp", swapping_mkstemp)
    with pytest.raises(ValueError, match="changed while install ran"):
        githooks.install(repo)
    monkeypatch.undo()
    assert swapped
    assert (folder / "pre-commit").read_bytes() == planted
    assert not (folder / "pre-commit.redrabbit-user").exists()
    assert not githooks.integrity_record(repo).exists()


# --- check derives its paths, reads bounded and never raises --------------------------


def _edit_record(repo: Path, change) -> Path:
    record = githooks.integrity_record(repo)
    data = json.loads(record.read_text(encoding="utf-8"))
    change(data)
    record.write_text(json.dumps(data), encoding="utf-8")
    return record


def test_a_deeply_nested_record_is_reported_not_raised(repo):
    githooks.install(repo)
    githooks.integrity_record(repo).write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")
    problems = githooks.check(repo)
    assert any(p.startswith("integrity record unreadable") for p in problems), problems


def test_a_record_path_with_a_nul_is_reported_not_raised(repo):
    githooks.install(repo)
    _edit_record(repo, lambda data: data["runtime"]["files"].update({"bad\x00path": None}))
    problems = githooks.check(repo)
    assert any(p.startswith("integrity record malformed") for p in problems), problems


def test_an_oversized_record_is_refused(repo):
    githooks.install(repo)
    record = githooks.integrity_record(repo)
    text = record.read_text(encoding="utf-8")
    record.write_text(text + " " * (9 * 1024 * 1024), encoding="utf-8")
    problems = githooks.check(repo)
    assert any(p.startswith("integrity record unreadable") for p in problems), problems


def test_a_record_that_is_a_link_is_refused(repo, cleanup):
    githooks.install(repo)
    record = githooks.integrity_record(repo)
    elsewhere = Path(tempfile.mkdtemp(prefix="rr-linked-record-"))
    cleanup.append(elsewhere)
    real = elsewhere / "record.json"
    real.write_bytes(record.read_bytes())
    record.unlink()
    _symlink_or_skip(real, record)
    problems = githooks.check(repo)
    assert any(p.startswith("integrity record unreadable") for p in problems), problems


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs are POSIX only")
def test_a_record_that_names_a_fifo_does_not_hang_check(repo, cleanup):
    githooks.install(repo)
    folder = Path(tempfile.mkdtemp(prefix="rr-fifo-"))
    cleanup.append(folder)
    fifo = folder / "blocks"
    os.mkfifo(fifo)
    _edit_record(repo, lambda data: data["runtime"]["files"].update({str(fifo): "0" * 64}))
    result: list[list[str]] = []
    worker = threading.Thread(target=lambda: result.append(githooks.check(repo)), daemon=True)
    worker.start()
    worker.join(120)
    if worker.is_alive():
        writer = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)  # release the blocked reader
        os.close(writer)
        worker.join(30)
        pytest.fail("check blocked on a FIFO named by the record")
    assert result and result[0], "check found nothing wrong with a record that names a FIFO"


@pytest.mark.skipif(os.name != "nt", reason="drive-relative paths exist only on Windows")
def test_a_drive_relative_hooks_path_is_refused(repo):
    drive = Path(tempfile.gettempdir()).drive
    name = f"rr-drive-relative-{os.getpid()}-{os.urandom(4).hex()}"
    resolved = Path(f"{drive}\\{name}")  # where git puts a drive-relative value: the drive's root
    git(repo, "config", "core.hooksPath", f"{drive}{name}")
    try:
        with pytest.raises(ValueError, match=r"^core\.hooksPath is relative"):
            githooks.install(repo)
        assert not resolved.exists()
        assert any(p.startswith("core.hooksPath is relative") for p in githooks.check(repo))
    finally:
        if resolved.exists():  # only an install that wrongly accepted the value made it
            remove_tree(resolved)
