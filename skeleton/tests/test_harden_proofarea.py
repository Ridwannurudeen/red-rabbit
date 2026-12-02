"""Proof area ownership, no-follow and complete-measurement regressions.

Windows cases are mocked (no symlink privilege, no ACL or profile command). The real
symlink and FIFO cases run on Linux only, in fresh owned temp folders with inert files.
"""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from redrabbit.hardener import proofarea
from redrabbit.hardener.proofarea import ProofAreaError

REPARSE = 0x400
LINUX = sys.platform.startswith("linux")
linux_only = pytest.mark.skipif(not LINUX, reason="real symlink/FIFO cases run on Linux only")
linux_links = pytest.mark.skipif(not LINUX, reason="real hard links in the pytest folder run on Linux only")


def _same_path(a, b) -> bool:
    return os.path.normcase(os.path.abspath(os.fspath(a))) == os.path.normcase(os.path.abspath(os.fspath(b)))


def _below(path, folder) -> bool:
    p = Path(os.path.normcase(os.path.abspath(os.fspath(path))))
    return Path(os.path.normcase(os.path.abspath(os.fspath(folder)))) in p.parents


def _stat_like(st, **over):
    """A stand-in stat result: the real one, with some fields replaced."""
    names = ("st_mode", "st_ino", "st_dev", "st_nlink", "st_size", "st_file_attributes")
    fields = {name: getattr(st, name, 0) for name in names}
    fields.update(over)
    return SimpleNamespace(**fields)


def _tree(folder):
    """Every entry below ``folder`` with its bytes (None for a folder)."""
    base = Path(folder)
    return {p.relative_to(base).as_posix(): None if p.is_dir() else p.read_bytes() for p in sorted(base.rglob("*"))}


@pytest.fixture
def run_root():
    try:
        root = proofarea.new_run_root()
    except ProofAreaError as exc:  # temp folder under OneDrive
        pytest.skip(str(exc))
    yield root
    proofarea.cleanup_run_root(root)


@pytest.fixture
def worktree():
    d = Path(tempfile.mkdtemp(prefix="rr-wt-test-"))
    (d / "pkg").mkdir()
    (d / "pkg" / "a.py").write_text("x = 1\n", encoding="utf-8")
    yield d
    import shutil

    shutil.rmtree(d, ignore_errors=True)


def _foreign_root():
    """A folder that merely looks like a run root: this run did not allocate it."""
    d = Path(tempfile.mkdtemp(prefix=proofarea.RUN_ROOT_PREFIX))
    (d / "keep.txt").write_text("keep\n", encoding="utf-8")
    return d


def _reparse_lstat(monkeypatch, suffix):
    real = os.lstat

    def fake(path, *a, **k):
        st = real(path, *a, **k)
        if str(path).replace("\\", "/").endswith(suffix):
            return SimpleNamespace(st_mode=st.st_mode, st_file_attributes=REPARSE, st_ino=st.st_ino,
                                   st_dev=st.st_dev, st_size=st.st_size)
        return st

    monkeypatch.setattr(proofarea, "_lstat", fake)


# --- ownership -------------------------------------------------------------------------

def test_export_and_zone_refuse_a_root_this_run_did_not_allocate(worktree):
    foreign = _foreign_root()
    try:
        with pytest.raises(ProofAreaError):
            proofarea.export_tree(foreign, worktree, "p1")
        with pytest.raises(ProofAreaError):
            proofarea.write_zone(foreign)
        assert sorted(p.name for p in foreign.iterdir()) == ["keep.txt"]  # nothing written
    finally:
        import shutil

        shutil.rmtree(foreign, ignore_errors=True)


def test_cleanup_never_removes_a_similarly_named_folder(run_root):
    foreign = _foreign_root()
    try:
        with pytest.raises(ProofAreaError):
            proofarea.cleanup_run_root(foreign)
        assert (foreign / "keep.txt").is_file()
        proofarea.cleanup_run_root(run_root)
        assert not run_root.exists() and foreign.exists()
        proofarea.cleanup_run_root(run_root)  # idempotent for the owned root
    finally:
        import shutil

        shutil.rmtree(foreign, ignore_errors=True)


def test_root_replaced_by_a_reparse_point_is_refused(run_root, worktree, monkeypatch):
    _reparse_lstat(monkeypatch, run_root.name)
    with pytest.raises(ProofAreaError):
        proofarea.export_tree(run_root, worktree, "p1")
    with pytest.raises(ProofAreaError):
        proofarea.write_zone(run_root)
    with pytest.raises(ProofAreaError):
        proofarea.cleanup_run_root(run_root)
    monkeypatch.undo()
    assert run_root.is_dir()


def test_area_cleanup_refuses_a_folder_that_is_not_the_one_it_made(run_root, worktree):
    area = proofarea.export_tree(run_root, worktree, "p1")
    forged = proofarea.ProofArea(**{**area.__dict__, "root": run_root / "zone"})
    with pytest.raises(ProofAreaError):
        forged.cleanup()
    assert (run_root / "zone").is_dir()
    area.cleanup()


# --- cleanup lifecycle: active registrations, retired spellings, unknown identities ------------

@pytest.mark.parametrize("removed_by", ["cleanup", "elsewhere"])
def test_a_folder_recreated_at_a_removed_run_root_is_never_treated_as_owned(worktree, monkeypatch, removed_by):
    root = proofarea.new_run_root()
    old = os.lstat(root)
    if removed_by == "cleanup":
        proofarea.cleanup_run_root(root)
    else:
        shutil.rmtree(root)  # removed by something else; the cleanup finds it missing
        proofarea.cleanup_run_root(root)
    proofarea.cleanup_run_root(root)  # a confirmed missing root: cleaning it again is harmless
    os.mkdir(root)
    (root / "keep.txt").write_bytes(b"keep\n")
    real = proofarea._lstat

    def reused(path):  # the new folder got the old inode number, so the identities agree
        st = real(path)
        return _stat_like(st, st_dev=old.st_dev, st_ino=old.st_ino) if _same_path(path, root) else st

    monkeypatch.setattr(proofarea, "_lstat", reused)
    try:
        for attempt in (lambda: proofarea.cleanup_run_root(root), lambda: proofarea.write_zone(root),
                        lambda: proofarea.export_tree(root, worktree, "p1")):
            with pytest.raises(ProofAreaError):
                attempt()
        assert _tree(root) == {"keep.txt": b"keep\n"}
    finally:
        monkeypatch.undo()
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.parametrize("operation", ["cleanup", "zone", "export"])
def test_an_unknown_run_root_identity_is_never_a_match(run_root, worktree, monkeypatch, operation):
    proofarea.write_zone(run_root)
    before = _tree(run_root)
    real = proofarea._lstat

    def unknown(path):
        st = real(path)
        return _stat_like(st, st_dev=0, st_ino=0) if _same_path(path, run_root) else st

    monkeypatch.setattr(proofarea, "_lstat", unknown)
    act = {
        "cleanup": lambda: proofarea.cleanup_run_root(run_root),
        "zone": lambda: proofarea.write_zone(run_root),
        "export": lambda: proofarea.export_tree(run_root, worktree, "p1"),
    }[operation]
    with pytest.raises(ProofAreaError):
        act()
    monkeypatch.undo()
    assert _tree(run_root) == before


def test_an_unknown_area_identity_is_never_a_match(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    real = proofarea._lstat

    def unknown(path):
        st = real(path)
        return _stat_like(st, st_dev=0, st_ino=0) if _same_path(path, area.root) else st

    monkeypatch.setattr(proofarea, "_lstat", unknown)
    with pytest.raises(ProofAreaError):
        area.cleanup()
    monkeypatch.undo()
    with pytest.raises(ProofAreaError):  # an identity that was never known matches nothing either
        proofarea.ProofArea(**{**area.__dict__, "root_identity": (0, 0)}).cleanup()
    assert (area.tree / "pkg" / "a.py").is_file()
    area.cleanup()
    assert not area.root.exists()


def test_an_old_area_never_removes_a_new_area_at_the_same_label(run_root, worktree, monkeypatch):
    old = proofarea.export_tree(run_root, worktree, "p1")
    old.cleanup()
    new = proofarea.export_tree(run_root, worktree, "p1")
    real = proofarea._lstat

    def reused(path):  # the new folder got the old inode number
        st = real(path)
        if _same_path(path, new.root):
            return _stat_like(st, st_dev=old.root_identity[0], st_ino=old.root_identity[1])
        return st

    monkeypatch.setattr(proofarea, "_lstat", reused)
    with pytest.raises(ProofAreaError):
        old.cleanup()
    monkeypatch.undo()
    assert (new.tree / "pkg" / "a.py").is_file()
    new.cleanup()
    assert not new.root.exists()
    old.cleanup()  # both gone: harmless


def _fail_unlink(monkeypatch, name, error=None, times=None):
    """``os.unlink`` of the entry ``name`` raises (PermissionError by default), ``times`` times or always."""
    real = os.unlink
    count = {"n": 0}

    def unlink(path, *a, **k):
        if os.path.basename(os.fspath(path)) == name and (times is None or count["n"] < times):
            count["n"] += 1
            raise error if error is not None else PermissionError(errno.EACCES, "inert refusal", os.fspath(path))
        return real(path, *a, **k)

    monkeypatch.setattr(os, "unlink", unlink)
    return count


def _spy_chmod(monkeypatch):
    calls = []
    real = os.chmod

    def chmod(path, mode, *a, **k):
        calls.append((os.fspath(path), mode))
        return real(path, mode, *a, **k)

    monkeypatch.setattr(os, "chmod", chmod)
    return calls


MARKER = ".rr-generation"  # the private generation marker directly under a run root and under a label folder
_TOKEN_LINE = "rr-generation "


@pytest.mark.parametrize("kind", [
    "linked-parent", "changed-ancestor", "unknown-leaf", "replaced-leaf", "hard-link", "special", "directory",
])
def test_a_removal_permission_error_is_kept_as_the_cause_with_no_mode_change_and_no_retry(
        run_root, worktree, monkeypatch, kind):
    """Whatever ``lstat`` says about the leaf, its parent or an ancestor, a refused removal is final."""
    area = proofarea.export_tree(run_root, worktree, "p1")
    parent = area.scratch / "tmp"
    if kind == "directory":
        entry = parent / "sub"
        entry.mkdir()
    else:
        entry = parent / "entry.bin"
        entry.write_bytes(b"inert\n")
    os.chmod(entry, stat.S_IREAD)  # read-only, so that nothing looks eligible to be changed or retried
    real = proofarea._lstat

    def lstat(path):
        st = real(path)
        if kind == "linked-parent" and _same_path(path, parent):
            return _stat_like(st, st_mode=stat.S_IFLNK | 0o777, st_file_attributes=REPARSE)
        if kind == "changed-ancestor" and _same_path(path, area.scratch):
            return _stat_like(st, st_ino=st.st_ino + 7)
        if _same_path(path, entry):
            if kind == "unknown-leaf":
                return _stat_like(st, st_dev=0, st_ino=0)
            if kind == "hard-link":
                return _stat_like(st, st_nlink=2)
            if kind == "special":
                return _stat_like(st, st_mode=stat.S_IFIFO | 0o444)
        return st

    calls = {"n": 0}
    real_unlink, real_rmdir, real_chmod = os.unlink, os.rmdir, os.chmod

    def refuse(real_call):
        def call(path, *a, **k):
            if os.path.basename(os.fspath(path)) == entry.name:
                calls["n"] += 1
                if kind == "replaced-leaf" and calls["n"] == 1:  # swapped for another read-only file
                    real_chmod(entry, stat.S_IREAD | stat.S_IWRITE)
                    real_call(path, *a, **k)
                    entry.write_bytes(b"replacement\n")
                    real_chmod(entry, stat.S_IREAD)
                raise PermissionError(errno.EACCES, "inert refusal", os.fspath(path))
            return real_call(path, *a, **k)
        return call

    monkeypatch.setattr(proofarea, "_lstat", lstat)
    monkeypatch.setattr(os, "unlink", refuse(real_unlink))
    monkeypatch.setattr(os, "rmdir", refuse(real_rmdir))
    chmods = _spy_chmod(monkeypatch)
    with pytest.raises(ProofAreaError) as raised:
        area.cleanup()
    monkeypatch.undo()
    assert chmods == []  # zero metadata mutation
    assert calls["n"] == 1  # no second attempt
    assert isinstance(raised.value.__cause__, PermissionError)  # the original cause is kept
    assert entry.exists()
    assert (area.root / MARKER).is_file()  # the failure left the generation marker and the registration
    os.chmod(entry, stat.S_IREAD | stat.S_IWRITE)
    area.cleanup()  # a valid retry by the owner still works
    assert not area.root.exists()


def test_the_metadata_retry_machinery_is_gone():
    import inspect

    source = inspect.getsource(proofarea)
    assert not hasattr(proofarea, "_retry_removal") and not hasattr(proofarea, "_RETRY_READ_ONLY")
    assert "os.chmod" not in source and "S_IWRITE" not in source


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to remove a read-only file")
def test_a_read_only_file_is_a_permission_error_on_windows_and_nothing_is_changed(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    entry = area.scratch / "tmp" / "ro.bin"
    entry.write_bytes(b"inert\n")
    os.chmod(entry, stat.S_IREAD)
    chmods = _spy_chmod(monkeypatch)
    with pytest.raises(ProofAreaError) as raised:
        area.cleanup()
    monkeypatch.undo()
    assert isinstance(raised.value.__cause__, PermissionError)
    assert chmods == [] and entry.read_bytes() == b"inert\n" and not os.lstat(entry).st_mode & stat.S_IWRITE
    assert (area.root / MARKER).is_file()
    os.chmod(entry, stat.S_IREAD | stat.S_IWRITE)  # the test, not the product, clears it
    area.cleanup()
    assert not area.root.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX: the parent folder, not the entry's mode, decides a removal")
def test_an_ordinary_read_only_file_is_removed_on_posix_with_no_mode_change(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    entry = area.scratch / "tmp" / "ro.bin"
    entry.write_bytes(b"inert\n")
    os.chmod(entry, stat.S_IREAD)
    chmods = _spy_chmod(monkeypatch)
    area.cleanup()
    monkeypatch.undo()
    assert chmods == [] and not area.root.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX: the parent folder, not the entry's mode, decides a removal")
def test_posix_removal_never_changes_a_mode(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    entry = area.scratch / "tmp" / "ro.bin"
    entry.write_bytes(b"inert\n")
    os.chmod(entry, stat.S_IREAD)
    _fail_unlink(monkeypatch, "ro.bin")
    chmods = _spy_chmod(monkeypatch)
    with pytest.raises(ProofAreaError):
        area.cleanup()
    monkeypatch.undo()
    assert chmods == [] and stat.S_IMODE(os.lstat(entry).st_mode) == stat.S_IREAD
    area.cleanup()
    assert not area.root.exists()


def test_a_scan_failure_during_removal_propagates_without_a_mode_change(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    locked = area.scratch / "hyp"
    (locked / "x.bin").write_bytes(b"inert\n")
    real_scandir, real_open = os.scandir, os.open

    def scandir(path=".", *a, **k):  # Windows: rmtree walks the tree by path
        if not isinstance(path, int) and _same_path(path, locked):
            raise PermissionError(errno.EACCES, "inert: cannot be listed", os.fspath(path))
        return real_scandir(path, *a, **k)

    def open_(path, flags, *a, **k):  # Linux: rmtree opens each folder by name below its parent
        if k.get("dir_fd") is not None and os.fspath(path) == "hyp":
            raise PermissionError(errno.EACCES, "inert: cannot be opened", "hyp")
        return real_open(path, flags, *a, **k)

    monkeypatch.setattr(os, "scandir", scandir)
    monkeypatch.setattr(os, "open", open_)
    chmods = _spy_chmod(monkeypatch)
    with pytest.raises(ProofAreaError):
        area.cleanup()
    monkeypatch.undo()
    assert chmods == [] and (locked / "x.bin").read_bytes() == b"inert\n"
    area.cleanup()
    assert not area.root.exists()


# --- new_run_root never removes a directory it could not verify --------------------------------

def _spy_removals(monkeypatch):
    """Record every call that can remove an entry (they still run, so the harm would show)."""
    calls = []
    for owner, name in ((os, "rmdir"), (os, "unlink"), (os, "remove"), (shutil, "rmtree")):
        real = getattr(owner, name)

        def make(real=real, name=name):
            def spy(path, *a, **k):
                calls.append((name, os.fspath(path)))
                return real(path, *a, **k)
            return spy

        monkeypatch.setattr(owner, name, make())
    return calls


@pytest.mark.parametrize("case", ["unknown-identity", "reparse-replacement", "unreadable-stat", "empty-replacement"])
def test_a_new_run_root_that_cannot_be_verified_is_retained_untouched_and_unregistered(case, monkeypatch):
    held = Path(tempfile.mkdtemp(prefix=proofarea.RUN_ROOT_PREFIX))
    real_lstat = proofarea._lstat
    seen = {"n": 0}

    def lstat(path):
        if not _same_path(path, held):
            return real_lstat(path)
        seen["n"] += 1
        st = real_lstat(path)
        if case == "unknown-identity":
            return _stat_like(st, st_dev=0, st_ino=0)
        if case == "reparse-replacement":
            return _stat_like(st, st_file_attributes=REPARSE)
        if case == "unreadable-stat":
            raise PermissionError(errno.EACCES, "inert: cannot be read")
        return st if seen["n"] == 1 else _stat_like(st, st_ino=st.st_ino + 1)  # another folder from then on

    monkeypatch.setattr(tempfile, "mkdtemp", lambda *a, **k: str(held))
    monkeypatch.setattr(proofarea, "_lstat", lstat)
    removals = _spy_removals(monkeypatch)
    try:
        with pytest.raises(ProofAreaError) as raised:
            proofarea.new_run_root()
        monkeypatch.undo()
        assert removals == []  # no rmdir, rmtree, unlink or remove at all
        assert held.is_dir() and list(held.iterdir()) == []  # untouched
        assert proofarea._owned_key(held) not in proofarea._OWNED  # unregistered
        assert any(str(held) in note for note in getattr(raised.value, "__notes__", ()))  # says where it stayed
        if case == "unreadable-stat":
            assert isinstance(raised.value.__cause__, PermissionError)
        with pytest.raises(ProofAreaError):  # and nothing can be done to it through the module
            proofarea.cleanup_run_root(held)
        assert held.is_dir()
    finally:
        monkeypatch.undo()
        shutil.rmtree(held, ignore_errors=True)


# --- positive generation evidence: a private marker, not only (device, inode) -------------------

def _read_marker(folder):
    return (Path(folder) / MARKER).read_bytes()


def test_run_root_and_label_each_hold_a_private_marker_that_is_never_exported(run_root, worktree):
    root_marker = _read_marker(run_root)
    assert root_marker.startswith(_TOKEN_LINE.encode()) and 0 < len(root_marker) <= 256
    assert (run_root / MARKER).is_file() and not (run_root / MARKER).is_symlink()
    zone_before = proofarea.write_zone(run_root)
    area = proofarea.export_tree(run_root, worktree, "p1")
    label_marker = _read_marker(area.root)
    assert label_marker.startswith(_TOKEN_LINE.encode()) and label_marker != root_marker
    assert _read_marker(run_root) == root_marker  # the root marker survived the export
    for folder in (area.tree, area.scratch, area.root / "private", run_root / "zone"):
        assert list(folder.rglob(MARKER)) == []  # no marker in the tree, the scratch, private or the zone
    assert area.zone_digests == zone_before == proofarea.write_zone(run_root)
    assert area.canary_changes() == ()
    token = label_marker.decode().split()[1]
    assert token not in repr(area) and token not in repr(area.__dict__)  # the caller's area holds no authority
    with pytest.raises(ProofAreaError):  # the marker name can never be a label
        proofarea.export_tree(run_root, worktree, MARKER)
    area.cleanup()
    assert _read_marker(run_root) == root_marker


def _foreign_generation(root, keep=b"keep\n"):
    """Replace the folder at ``root`` by another one, as if it were removed and made again."""
    shutil.rmtree(root)
    os.mkdir(root)
    (root / "keep.bin").write_bytes(keep)


def _spoof_identity(monkeypatch, path, old):
    real = proofarea._lstat
    monkeypatch.setattr(
        proofarea, "_lstat",
        lambda p: _stat_like(real(p), st_dev=old.st_dev, st_ino=old.st_ino) if _same_path(p, path) else real(p))


def test_a_run_root_replaced_before_any_cleanup_is_refused_even_with_the_old_identity(worktree, monkeypatch):
    root = proofarea.new_run_root()
    old = os.lstat(root)
    _foreign_generation(root)  # replaced; nobody has observed it missing
    _spoof_identity(monkeypatch, root, old)  # a recycled (device, inode) tuple
    removals = _spy_removals(monkeypatch)
    try:
        for act in (lambda: proofarea.cleanup_run_root(root), lambda: proofarea.write_zone(root),
                    lambda: proofarea.export_tree(root, worktree, "p1")):
            with pytest.raises(ProofAreaError):
                act()
        monkeypatch.undo()
        assert removals == [] and _tree(root) == {"keep.bin": b"keep\n"}  # zero mutation
    finally:
        monkeypatch.undo()
        shutil.rmtree(root, ignore_errors=True)


def test_a_label_replaced_before_its_first_cleanup_is_refused_even_with_the_old_identity(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    old = os.lstat(area.root)
    _foreign_generation(area.root)
    _spoof_identity(monkeypatch, area.root, old)
    removals = _spy_removals(monkeypatch)
    with pytest.raises(ProofAreaError):
        area.cleanup()
    monkeypatch.undo()
    assert removals == [] and _tree(area.root) == {"keep.bin": b"keep\n"}


def _break_marker(kind, folder, monkeypatch):
    marker = Path(folder) / MARKER
    if kind == "missing":
        marker.unlink()
    elif kind == "wrong-token":
        marker.write_bytes(_TOKEN_LINE.encode() + b"0" * 32 + b"\n")
    elif kind == "oversized":
        marker.write_bytes(marker.read_bytes() + b"x" * 4096)
    elif kind == "unreadable":
        real = os.open

        def deny(path, *a, **k):
            if os.path.basename(os.fspath(path)) == MARKER:
                raise PermissionError(errno.EACCES, "inert: denied")
            return real(path, *a, **k)

        monkeypatch.setattr(os, "open", deny)
    elif kind == "linked":
        _reparse_lstat(monkeypatch, MARKER)


@pytest.mark.parametrize("kind", ["missing", "wrong-token", "oversized", "unreadable", "linked"])
def test_a_missing_wrong_unreadable_or_linked_run_root_marker_refuses_every_ownership_operation(
        kind, worktree, monkeypatch):
    root = proofarea.new_run_root()
    try:
        _break_marker(kind, root, monkeypatch)
        removals = _spy_removals(monkeypatch)
        before = _tree(root)
        for act in (lambda: proofarea.cleanup_run_root(root), lambda: proofarea.write_zone(root),
                    lambda: proofarea.export_tree(root, worktree, "p1")):
            with pytest.raises(ProofAreaError):
                act()
        monkeypatch.undo()
        assert removals == [] and _tree(root) == before  # no tuple-only fallback, nothing changed
    finally:
        monkeypatch.undo()
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.parametrize("kind", ["missing", "wrong-token", "oversized", "unreadable", "linked"])
def test_a_missing_wrong_unreadable_or_linked_label_marker_refuses_the_area_cleanup(
        kind, run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    _break_marker(kind, area.root, monkeypatch)
    removals = _spy_removals(monkeypatch)
    before = _tree(area.root)
    with pytest.raises(ProofAreaError):
        area.cleanup()
    monkeypatch.undo()
    assert removals == [] and _tree(area.root) == before


@linux_only
def test_a_symlinked_run_root_marker_is_refused_and_not_followed(worktree, tmp_path):
    root = proofarea.new_run_root()
    try:
        victim = tmp_path / "victim.txt"
        victim.write_bytes((root / MARKER).read_bytes())  # even the right token behind a link is refused
        (root / MARKER).unlink()
        (root / MARKER).symlink_to(victim)
        for act in (lambda: proofarea.cleanup_run_root(root), lambda: proofarea.write_zone(root)):
            with pytest.raises(ProofAreaError):
                act()
        assert victim.exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _refuse_marker_creation(monkeypatch):
    real = os.open

    def deny(path, flags, *a, **k):
        if os.path.basename(os.fspath(path)) == MARKER and flags & os.O_CREAT:
            raise FileExistsError(errno.EEXIST, "inert: something is already there")
        return real(path, flags, *a, **k)

    monkeypatch.setattr(os, "open", deny)


def test_a_failed_exclusive_marker_create_leaves_a_new_run_root_retained_and_unregistered(monkeypatch):
    made = []
    real = tempfile.mkdtemp
    monkeypatch.setattr(tempfile, "mkdtemp", lambda *a, **k: made.append(real(*a, **k)) or made[-1])
    _refuse_marker_creation(monkeypatch)
    removals = _spy_removals(monkeypatch)
    try:
        with pytest.raises(ProofAreaError):
            proofarea.new_run_root()
        monkeypatch.undo()
        (root,) = made
        assert removals == [] and os.path.isdir(root) and os.listdir(root) == []
        assert proofarea._owned_key(root) not in proofarea._OWNED
    finally:
        monkeypatch.undo()
        for root in made:
            shutil.rmtree(root, ignore_errors=True)


def test_a_failed_marker_create_in_an_export_stays_for_the_run_root_cleanup(run_root, worktree, monkeypatch):
    _refuse_marker_creation(monkeypatch)
    with pytest.raises(ProofAreaError) as raised:
        proofarea.export_tree(run_root, worktree, "p1")
    monkeypatch.undo()
    assert (run_root / "p1").is_dir()  # not removed: its generation was never established
    assert proofarea._owned_key(run_root / "p1") not in proofarea._AREAS
    assert any("run root cleanup" in note for note in getattr(raised.value, "__notes__", ()))
    proofarea.cleanup_run_root(run_root)  # the positively owned run root removes it
    assert not run_root.exists()


def _break_root(kind, root, monkeypatch):
    """From now on the run root fails its generation check. Inert: the last two kinds only change ``lstat``."""
    if kind == "missing-marker":
        (root / MARKER).unlink()
    elif kind == "wrong-marker":
        (root / MARKER).write_bytes(_TOKEN_LINE.encode() + b"0" * 32 + b"\n")
    elif kind == "reparse-root":
        _reparse_lstat(monkeypatch, root.name)
    elif kind == "changed-root":
        real = proofarea._lstat
        monkeypatch.setattr(
            proofarea, "_lstat",
            lambda p: _stat_like(real(p), st_ino=real(p).st_ino + 1) if _same_path(p, root) else real(p))


@pytest.mark.parametrize("failure", ["refusal", "os-error", "interrupt"])
@pytest.mark.parametrize("kind", ["missing-marker", "wrong-marker", "reparse-root", "changed-root"])
def test_an_export_rollback_never_removes_the_label_once_the_run_root_is_not_proved_owned(
        kind, failure, worktree, monkeypatch):
    root = proofarea.new_run_root()
    marker = _read_marker(root)
    area_root = root / "p1"
    key = proofarea._owned_key(area_root)
    seen = {}
    real_write_zone = proofarea.write_zone

    def write_zone(run_root):  # the label is registered and filled; now the run root stops being provable
        _break_root(kind, root, monkeypatch)
        seen["tree"] = _tree(area_root)
        seen["removals"] = _spy_removals(monkeypatch)
        if failure == "os-error":
            raise PermissionError(errno.EACCES, "inert: denied")
        if failure == "interrupt":
            raise KeyboardInterrupt
        return real_write_zone(run_root)  # refuses the run root

    monkeypatch.setattr(proofarea, "write_zone", write_zone)
    try:
        with pytest.raises(KeyboardInterrupt if failure == "interrupt" else ProofAreaError) as raised:
            proofarea.export_tree(root, worktree, "p1")
        removals, snapshot = seen["removals"], seen["tree"]
        monkeypatch.undo()
        assert removals == []  # no rmdir, rmtree, unlink or remove at all
        assert _tree(area_root) == snapshot and (area_root / MARKER).is_file()  # every uncertain file kept
        assert key in proofarea._AREAS  # the registration is kept
        notes = getattr(raised.value, "__notes__", ())
        assert any(str(area_root) in note and "run root" in note for note in notes)
        if failure == "refusal":  # the original exception, not one from the rollback
            assert "run root" in str(raised.value) and not isinstance(raised.value, proofarea._GenerationLost)
        elif failure == "os-error":
            assert isinstance(raised.value.__cause__, PermissionError)
        if kind in ("missing-marker", "wrong-marker"):
            (root / MARKER).write_bytes(marker)  # the run root is provable again
        proofarea.cleanup_run_root(root)  # the kept registration allows the valid cleanup
        assert not root.exists() and key not in proofarea._AREAS
    finally:
        monkeypatch.undo()
        shutil.rmtree(root, ignore_errors=True)


def test_an_export_rollback_with_a_proved_run_root_still_removes_the_label(run_root, worktree, monkeypatch):
    def write_zone(_run_root):
        raise PermissionError(errno.EACCES, "inert: denied")

    monkeypatch.setattr(proofarea, "write_zone", write_zone)
    with pytest.raises(ProofAreaError) as raised:
        proofarea.export_tree(run_root, worktree, "p1")
    assert isinstance(raised.value.__cause__, PermissionError)
    assert not (run_root / "p1").exists() and proofarea._owned_key(run_root / "p1") not in proofarea._AREAS
    assert (run_root / MARKER).is_file()


def test_cleanup_with_a_valid_marker_retires_the_registration_and_a_second_cleanup_is_harmless(worktree):
    root = proofarea.new_run_root()
    area = proofarea.export_tree(root, worktree, "p1")
    proofarea.cleanup_run_root(root)
    assert not root.exists()
    proofarea.cleanup_run_root(root)  # confirmed absent: harmless
    area.cleanup()  # the area went with its run root
    os.mkdir(root)
    (root / "keep.bin").write_bytes(b"keep\n")
    try:
        with pytest.raises(ProofAreaError):  # the retired name never authorises a replacement
            proofarea.cleanup_run_root(root)
        assert _tree(root) == {"keep.bin": b"keep\n"}
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.parametrize("target", ["label", "root"])
def test_a_content_failure_keeps_the_marker_and_the_registration_for_a_valid_retry(target, worktree, monkeypatch):
    root = proofarea.new_run_root()
    area = proofarea.export_tree(root, worktree, "p1")
    folder = area.root if target == "label" else root
    marker = _read_marker(folder)
    (area.scratch / "tmp" / "entry.bin").write_bytes(b"inert\n")
    _fail_unlink(monkeypatch, "entry.bin")
    with pytest.raises(ProofAreaError) as raised:
        area.cleanup() if target == "label" else proofarea.cleanup_run_root(root)
    monkeypatch.undo()
    assert isinstance(raised.value.__cause__, PermissionError)
    assert _read_marker(folder) == marker  # the marker is removed last, so it is still there
    proofarea.write_zone(root)  # the root is still owned
    area.cleanup() if target == "label" else proofarea.cleanup_run_root(root)
    assert not folder.exists()
    proofarea.cleanup_run_root(root)  # whatever is left of the run is removed


def _refuse_rmdir_of(monkeypatch, folder):
    real = os.rmdir

    def rmdir(path, *a, **k):
        if _same_path(path, folder):
            raise PermissionError(errno.EACCES, "inert: refused", os.fspath(path))
        return real(path, *a, **k)

    monkeypatch.setattr(os, "rmdir", rmdir)


def test_a_failed_final_rmdir_of_a_label_after_the_marker_is_gone_refuses_every_later_operation(
        run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    _refuse_rmdir_of(monkeypatch, area.root)
    with pytest.raises(ProofAreaError) as raised:
        area.cleanup()
    monkeypatch.undo()
    assert isinstance(raised.value.__cause__, PermissionError) and str(area.root) in str(raised.value)
    assert area.root.is_dir() and not (area.root / MARKER).exists()  # marker gone, folder retained
    for _ in range(2):  # no retry, no false success, no marker recreated through an unverified path
        with pytest.raises(ProofAreaError):
            area.cleanup()
        assert area.root.is_dir() and not (area.root / MARKER).exists()
    with pytest.raises(ProofAreaError):
        proofarea.export_tree(run_root, worktree, "p1")
    proofarea.cleanup_run_root(run_root)  # the owned run root still removes what is left
    assert not run_root.exists()
    area.cleanup()  # and then it is confirmed absent


def test_a_failed_final_rmdir_of_a_run_root_after_the_marker_is_gone_refuses_every_later_operation(
        worktree, monkeypatch):
    root = proofarea.new_run_root()
    try:
        _refuse_rmdir_of(monkeypatch, root)
        with pytest.raises(ProofAreaError) as raised:
            proofarea.cleanup_run_root(root)
        monkeypatch.undo()
        assert isinstance(raised.value.__cause__, PermissionError) and str(root) in str(raised.value)
        assert root.is_dir() and list(root.iterdir()) == []  # marker gone, folder retained
        for act in (lambda: proofarea.cleanup_run_root(root), lambda: proofarea.write_zone(root),
                    lambda: proofarea.export_tree(root, worktree, "p1")):
            with pytest.raises(ProofAreaError):
                act()
            assert list(root.iterdir()) == []  # nothing recreated, nothing written
        os.rmdir(root)  # removed by someone else: now absence is confirmed
        proofarea.cleanup_run_root(root)
    finally:
        monkeypatch.undo()
        shutil.rmtree(root, ignore_errors=True)


def test_area_cleanup_removes_the_content_but_the_run_root_marker_and_zone_stay(run_root, worktree):
    marker = _read_marker(run_root)
    zone = proofarea.write_zone(run_root)
    area = proofarea.export_tree(run_root, worktree, "p1")
    area.cleanup()
    assert not area.root.exists() and _read_marker(run_root) == marker and proofarea.write_zone(run_root) == zone


@pytest.mark.parametrize("label", ["zone", "ZONE", "Zone", "p1.", "con", "NUL", "aux.txt", "a" * 65, "", "a/b", "-x"])
def test_labels_must_be_plain(run_root, worktree, label):
    with pytest.raises(ProofAreaError):
        proofarea.export_tree(run_root, worktree, label)


def test_preexisting_exported_canary_is_refused_and_leaves_nothing(run_root, worktree):
    (worktree / proofarea.CANARY_NAME).write_text("planted earlier\n", encoding="utf-8")
    with pytest.raises(ProofAreaError):
        proofarea.export_tree(run_root, worktree, "p1")
    assert not (run_root / "p1").exists()


def test_zone_sentinel_that_is_a_reparse_point_is_refused(run_root, monkeypatch):
    proofarea.write_zone(run_root)
    _reparse_lstat(monkeypatch, "zone/record.json")
    with pytest.raises(ProofAreaError):
        proofarea.write_zone(run_root)


def test_zone_folder_that_is_a_reparse_point_is_refused(run_root, monkeypatch):
    proofarea.write_zone(run_root)
    _reparse_lstat(monkeypatch, "zone/planter")
    with pytest.raises(ProofAreaError):
        proofarea.write_zone(run_root)


def test_write_zone_restores_a_changed_sentinel(run_root):
    digests = proofarea.write_zone(run_root)
    target = next(iter(digests))
    Path(target).write_text("tampered\n", encoding="utf-8")
    assert proofarea.write_zone(run_root) == digests


@linux_only
def test_zone_sentinel_symlink_is_not_written_through(run_root, tmp_path):
    proofarea.write_zone(run_root)
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"inert\n")
    sentinel = run_root / "zone" / "record.json"
    sentinel.unlink()
    sentinel.symlink_to(victim)
    with pytest.raises(ProofAreaError):
        proofarea.write_zone(run_root)
    assert victim.read_bytes() == b"inert\n"


@linux_only
def test_zone_parent_symlink_is_not_written_through(run_root, tmp_path):
    (run_root / "zone").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ProofAreaError):
        proofarea.write_zone(run_root)
    assert list(tmp_path.iterdir()) == []


@linux_only
def test_zone_sentinel_fifo_is_refused_without_blocking(run_root):
    proofarea.write_zone(run_root)
    sentinel = run_root / "zone" / "record.json"
    sentinel.unlink()
    os.mkfifo(sentinel)
    with pytest.raises(ProofAreaError):
        proofarea.write_zone(run_root)


@linux_only
def test_export_refuses_symlink_and_fifo_in_worktree(run_root, worktree, tmp_path):
    os.symlink(tmp_path, worktree / "alias")
    with pytest.raises(ProofAreaError):
        proofarea.export_tree(run_root, worktree, "p1")
    (worktree / "alias").unlink()
    os.mkfifo(worktree / "pipe")
    with pytest.raises(ProofAreaError):
        proofarea.export_tree(run_root, worktree, "p2")
    assert not (run_root / "p1").exists() and not (run_root / "p2").exists()


# --- sentinel restoration: never a write into the file that is there --------------------------

_ZONE_NAMES = ["planter", "planter-record.json", "rabbit.patch", "record.json", "repo"]


@pytest.mark.parametrize("links", [1, 2], ids=["single-link", "reported-hard-link"])
def test_restoring_a_sentinel_never_writes_into_the_file_that_is_there(run_root, monkeypatch, links):
    digests = proofarea.write_zone(run_root)
    target = run_root / "zone" / "record.json"
    target.write_bytes(b"innocuous marker\n")
    old = os.lstat(target)
    real_lstat = proofarea._lstat

    def lstat(path):
        st = real_lstat(path)
        if links > 1 and _same_path(path, target) and stat.S_ISREG(st.st_mode):
            return _stat_like(st, st_nlink=links)  # as if a name elsewhere shared this file
        return st

    opened = []
    real_open = os.open

    def spy(path, flags, *a, **k):
        opened.append((os.fspath(path), flags))
        return real_open(path, flags, *a, **k)

    monkeypatch.setattr(proofarea, "_lstat", lstat)
    monkeypatch.setattr(os, "open", spy)
    assert proofarea.write_zone(run_root) == digests
    monkeypatch.undo()
    writes = os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_APPEND
    assert [p for p, f in opened if _same_path(p, target) and f & writes] == []
    new = os.lstat(target)
    assert (new.st_dev, new.st_ino) != (old.st_dev, old.st_ino)  # a new file took the directory entry
    assert proofarea.digest_file(target) == digests[str(target)]
    assert sorted(p.name for p in target.parent.iterdir()) == _ZONE_NAMES  # no temporary file is left


@linux_links
def test_a_hard_linked_sentinel_never_changes_the_linked_file(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # the run root lies in the pytest folder
    root = proofarea.new_run_root()
    sibling = tmp_path / "sibling.txt"
    try:
        assert tmp_path in root.parents
        digests = proofarea.write_zone(root)
        sibling.write_bytes(b"inert sibling bytes\n")
        mode = os.lstat(sibling).st_mode
        for rel in ("record.json", "planter/witnesses/test_w1.py"):
            sentinel = root / "zone" / rel
            sentinel.unlink()
            os.link(sibling, sentinel)
        assert os.lstat(sibling).st_nlink == 3
        assert proofarea.write_zone(root) == digests
        assert sibling.read_bytes() == b"inert sibling bytes\n"
        assert os.lstat(sibling).st_nlink == 1 and os.lstat(sibling).st_mode == mode
    finally:
        proofarea.cleanup_run_root(root)
    assert sibling.read_bytes() == b"inert sibling bytes\n" and not root.exists()


def test_a_failed_replacement_keeps_the_old_sentinel_and_leaves_no_temporary_file(run_root, monkeypatch):
    proofarea.write_zone(run_root)
    target = run_root / "zone" / "record.json"
    target.write_bytes(b"innocuous marker\n")

    def refuse(*_a, **_k):
        raise PermissionError(errno.EACCES, "inert refusal")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(ProofAreaError):
        proofarea.write_zone(run_root)
    monkeypatch.undo()
    assert target.read_bytes() == b"innocuous marker\n"
    assert sorted(p.name for p in target.parent.iterdir()) == _ZONE_NAMES


def test_a_sentinel_that_appears_after_the_check_is_a_collision_never_overwritten(run_root, monkeypatch):
    proofarea.write_zone(run_root)
    target = run_root / "zone" / "rabbit.patch"
    target.write_bytes(b"innocuous marker\n")
    real = proofarea._lstat

    def not_there_at_the_check(path):
        if _same_path(path, target):
            raise FileNotFoundError(errno.ENOENT, "inert: not there yet")
        return real(path)

    monkeypatch.setattr(proofarea, "_lstat", not_there_at_the_check)
    with pytest.raises(ProofAreaError):
        proofarea.write_zone(run_root)
    monkeypatch.undo()
    assert target.read_bytes() == b"innocuous marker\n"


# --- digests and complete measurement ---------------------------------------------------

def test_digest_file_keeps_sha256_and_refuses_links(tmp_path, monkeypatch):
    f = tmp_path / "w.py"
    f.write_bytes(b"inert\n")
    assert proofarea.digest_file(f) == hashlib.sha256(b"inert\n").hexdigest()
    _reparse_lstat(monkeypatch, "w.py")
    with pytest.raises(ProofAreaError):
        proofarea.digest_file(f)


@linux_only
def test_digest_file_refuses_symlink_and_fifo(tmp_path):
    f = tmp_path / "w.py"
    f.write_bytes(b"inert\n")
    (tmp_path / "ln").symlink_to(f)
    os.mkfifo(tmp_path / "fifo")
    with pytest.raises(ProofAreaError):
        proofarea.digest_file(tmp_path / "ln")
    with pytest.raises(ProofAreaError):
        proofarea.digest_file(tmp_path / "fifo")


def test_unreadable_watched_file_is_an_error_not_a_digest(tmp_path, monkeypatch):
    rec = tmp_path / "record.json"
    rec.write_text("{}\n", encoding="utf-8")
    out = tmp_path / "out"
    (out / "witnesses").mkdir(parents=True)
    (out / "witnesses" / "w.py").write_text("a\n", encoding="utf-8")
    real_open = os.open

    def deny(path, *a, **k):
        if str(path).endswith("w.py"):
            raise PermissionError(errno.EACCES, "denied")
        return real_open(path, *a, **k)

    monkeypatch.setattr(os, "open", deny)
    with pytest.raises(ProofAreaError):
        proofarea.watch_digests(record_file=rec, planter_out=out)


def test_absent_optional_files_are_not_errors(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    got = dict(proofarea.watch_digests(record_file=tmp_path / "none.json", planter_out=out).entries)
    assert got[str(tmp_path / "none.json")] == proofarea.ABSENT
    assert got[str(out / "planter-record.json")] == proofarea.ABSENT


def test_unreadable_witness_folder_is_an_error(tmp_path, monkeypatch):
    out = tmp_path / "out"
    (out / "witnesses").mkdir(parents=True)

    @contextmanager
    def deny(path):
        raise PermissionError(errno.EACCES, "denied")
        yield

    monkeypatch.setattr(proofarea, "_scandir", deny)
    with pytest.raises(ProofAreaError):
        proofarea.watch_digests(record_file=tmp_path / "r.json", planter_out=out)


def test_witness_folder_link_is_measured_not_followed(tmp_path, monkeypatch):
    out = tmp_path / "out"
    (out / "witnesses").mkdir(parents=True)
    (out / "witnesses" / "w.py").write_text("a\n", encoding="utf-8")
    _reparse_lstat(monkeypatch, "out/witnesses")
    got = dict(proofarea.watch_digests(record_file=tmp_path / "r.json", planter_out=out).entries)
    assert str(out / "witnesses" / "w.py") not in got
    assert got[str(out / "witnesses")].startswith("L:")


@linux_only
def test_watch_never_opens_a_fifo_or_follows_a_symlink(tmp_path):
    out = tmp_path / "out"
    (out / "witnesses").mkdir(parents=True)
    os.mkfifo(out / "witnesses" / "pipe")
    target = tmp_path / "t.py"
    target.write_bytes(b"x\n")
    (out / "witnesses" / "ln.py").symlink_to(target)
    got = dict(proofarea.watch_digests(record_file=tmp_path / "r.json", planter_out=out).entries)
    assert got[str(out / "witnesses" / "pipe")] == "X"
    assert got[str(out / "witnesses" / "ln.py")].startswith("L:")


def test_scratch_scan_error_fails_closed(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    (area.scratch / "tmp" / "f.bin").write_bytes(b"1234")
    assert area.scratch_bytes() == 4

    @contextmanager
    def deny(path):
        raise PermissionError(errno.EACCES, "denied")
        yield

    monkeypatch.setattr(proofarea, "_scandir", deny)
    with pytest.raises(ProofAreaError):
        area.scratch_bytes()


def test_scratch_entry_that_cannot_be_measured_fails_closed(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    (area.scratch / "tmp" / "f.bin").write_bytes(b"1234")
    real = os.lstat

    def deny(path, *a, **k):
        if str(path).endswith("f.bin"):
            raise PermissionError(errno.EACCES, "denied")
        return real(path, *a, **k)

    monkeypatch.setattr(proofarea, "_lstat", deny)
    monkeypatch.setattr(proofarea, "_entry_stat", lambda entry: deny(entry.path))
    with pytest.raises(ProofAreaError):
        area.scratch_bytes()


def test_scratch_root_that_is_a_link_fails_closed(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    _reparse_lstat(monkeypatch, "p1/scratch")
    with pytest.raises(ProofAreaError):
        area.scratch_bytes()


def test_a_scratch_child_scan_that_is_denied_fails_closed_even_when_it_looks_absent(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    child = area.scratch / "tmp"
    (child / "f.bin").write_bytes(b"1234")
    real_scandir, real_lexists = proofarea._scandir, os.path.lexists

    def scandir(path):
        if _same_path(path, child):
            raise PermissionError(errno.EACCES, "inert: denied")
        return real_scandir(path)

    monkeypatch.setattr(proofarea, "_scandir", scandir)
    # lexists is false for EACCES too: a cheap exists check would call the folder gone
    monkeypatch.setattr(os.path, "lexists", lambda p: False if _same_path(p, child) else real_lexists(p))
    with pytest.raises(ProofAreaError):
        area.scratch_bytes()


def test_a_scratch_child_that_vanished_during_the_scan_is_not_counted(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    child = area.scratch / "tmp"
    (child / "f.bin").write_bytes(b"1234")
    (area.scratch / "cache" / "g.bin").write_bytes(b"12")
    real_scandir = proofarea._scandir

    def scandir(path):
        if _same_path(path, child):
            raise FileNotFoundError(errno.ENOENT, "inert: gone since its parent was listed")
        return real_scandir(path)

    monkeypatch.setattr(proofarea, "_scandir", scandir)
    assert area.scratch_bytes() == 2


def _planter_out(tmp_path):
    out = tmp_path / "out"
    (out / "witnesses").mkdir(parents=True)
    (out / "witnesses" / "w.py").write_text("a\n", encoding="utf-8")
    (out / "planter-record.json").write_text("{}\n", encoding="utf-8")
    return out


def _watch_spy(monkeypatch, out, override):
    """Replace the disk calls of the watch; record every path below ``out`` that it looks at."""
    looked = []
    real_lstat, real_scandir, real_open = proofarea._lstat, proofarea._scandir, os.open

    def lstat(path):
        if _same_path(path, out):
            return override(real_lstat(path))
        if _below(path, out):
            looked.append(os.fspath(path))
        return real_lstat(path)

    def scandir(path):
        if _below(path, out) or _same_path(path, out):
            looked.append(os.fspath(path))
        return real_scandir(path)

    def open_(path, flags, *a, **k):
        if _below(path, out):
            looked.append(os.fspath(path))
        return real_open(path, flags, *a, **k)

    monkeypatch.setattr(proofarea, "_lstat", lstat)
    monkeypatch.setattr(proofarea, "_scandir", scandir)
    monkeypatch.setattr(os, "open", open_)
    return looked


def test_watch_refuses_a_planter_out_that_is_a_link_without_looking_inside(tmp_path, monkeypatch):
    out = _planter_out(tmp_path)
    looked = _watch_spy(monkeypatch, out, lambda st: _stat_like(st, st_file_attributes=REPARSE))
    with pytest.raises(ProofAreaError):
        proofarea.watch_digests(record_file=tmp_path / "r.json", planter_out=out)
    assert looked == []  # no purported record or witness tree behind the link was examined


def test_watch_refuses_a_planter_out_that_cannot_be_read(tmp_path, monkeypatch):
    out = _planter_out(tmp_path)

    def denied(_st):
        raise PermissionError(errno.EACCES, "inert: denied")

    looked = _watch_spy(monkeypatch, out, denied)
    with pytest.raises(ProofAreaError):
        proofarea.watch_digests(record_file=tmp_path / "r.json", planter_out=out)
    assert looked == []


def test_watch_refuses_a_planter_out_that_is_not_a_folder(tmp_path):
    out = tmp_path / "out"
    out.write_text("not a folder\n", encoding="utf-8")
    with pytest.raises(ProofAreaError):
        proofarea.watch_digests(record_file=tmp_path / "r.json", planter_out=out)


def test_watch_of_a_missing_planter_out_is_absent_not_an_error(tmp_path):
    out = tmp_path / "missing"
    got = dict(proofarea.watch_digests(record_file=tmp_path / "r.json", planter_out=out).entries)
    assert got == {str(tmp_path / "r.json"): proofarea.ABSENT, str(out / "planter-record.json"): proofarea.ABSENT}


def test_watch_child_entry_that_cannot_be_measured_fails_closed(tmp_path, monkeypatch):
    out = _planter_out(tmp_path)
    real = proofarea._entry_stat

    def deny(entry):
        if entry.name == "w.py":
            raise PermissionError(errno.EACCES, "inert: denied")
        return real(entry)

    monkeypatch.setattr(proofarea, "_entry_stat", deny)
    with pytest.raises(ProofAreaError):
        proofarea.watch_digests(record_file=tmp_path / "r.json", planter_out=out)


def test_unreadable_canary_counts_as_changed_not_as_a_crash(run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "p1")
    assert area.canary_changes() == ()
    real_open = os.open

    def deny(path, *a, **k):
        if str(path).endswith(proofarea.CANARY_NAME):
            raise PermissionError(errno.EACCES, "denied")
        return real_open(path, *a, **k)

    monkeypatch.setattr(os, "open", deny)
    assert str(area.canary) in area.canary_changes()


def test_regular_file_stat_helpers_agree_with_the_plain_kind(tmp_path):
    f = tmp_path / "f"
    f.write_bytes(b"a")
    st = os.lstat(f)
    assert stat.S_ISREG(st.st_mode) and not proofarea._is_link(st)


# --- the judge plugin copy and the fresh scratch (design H14) ------------------------------

def test_export_copies_the_judge_plugin_outside_tree_and_scratch(run_root, worktree):
    area = proofarea.export_tree(run_root, worktree, "judge-copy")
    assert area.judge == area.root / "judge" and area.judge_plugin == area.judge / "rr_judge_plugin.py"
    from redrabbit.hardener import judge_plugin

    assert area.judge_plugin.read_bytes() == Path(judge_plugin.__file__).read_bytes()
    for inside in (area.tree, area.scratch, area.private):
        assert area.judge not in inside.parents and inside not in area.judge.parents
    assert not (area.tree / "rr_judge_plugin.py").exists()
    # The copy is outside the tree, so the tree digest and the canaries are unchanged by it.
    assert area.canary_changes() == ()
    area.cleanup()
    assert not area.judge.exists()


def test_new_scratch_is_a_fresh_folder_with_the_scratch_layout_and_shares_the_rest(run_root, worktree):
    area = proofarea.export_tree(run_root, worktree, "per-id")
    (area.scratch / "tmp" / "left-by-an-earlier-body.txt").write_text("x\n", encoding="utf-8")
    first = area.new_scratch()
    second = area.new_scratch()
    assert first.scratch == area.root / "scratch-1" and second.scratch == area.root / "scratch-2"
    for fresh in (first, second):
        assert sorted(p.name for p in fresh.scratch.iterdir()) == sorted(proofarea.SCRATCH_DIRS)
        assert list(fresh.scratch.rglob("*.txt")) == []
        assert fresh.junit == fresh.scratch / "junit.xml"
        assert (fresh.tree, fresh.private, fresh.judge, fresh.canary) == (
            area.tree, area.private, area.judge, area.canary)
        assert fresh.scratch_bytes() == 0
    assert area.scratch != first.scratch and (area.scratch / "tmp" / "left-by-an-earlier-body.txt").exists()
    assert first.canary_changes() == ()
    area.cleanup()
    assert not first.scratch.exists() and not second.scratch.exists()


def test_new_scratch_refuses_an_area_whose_run_root_this_run_did_not_make(run_root, worktree):
    area = proofarea.export_tree(run_root, worktree, "foreign")
    foreign = _foreign_root()
    try:
        bad = SimpleNamespace(**{**area.__dict__, "run_root": foreign})
        with pytest.raises(ProofAreaError):
            proofarea.ProofArea.new_scratch(bad)  # type: ignore[arg-type]
    finally:
        import shutil

        shutil.rmtree(foreign, ignore_errors=True)


@pytest.mark.parametrize("kind", ["missing", "wrong-token", "oversized", "unreadable", "linked"])
def test_new_scratch_refuses_a_label_folder_whose_generation_marker_is_not_proved(
        kind, run_root, worktree, monkeypatch):
    area = proofarea.export_tree(run_root, worktree, "per-id-marker")
    _break_marker(kind, area.root, monkeypatch)
    before = _tree(area.root)
    with pytest.raises(ProofAreaError):
        area.new_scratch()
    monkeypatch.undo()
    assert _tree(area.root) == before and not (area.root / "scratch-1").exists()

# --- Property 29: run labels are opaque (design H14, (6)) ---------------------------------------

ROLE_WORDS = ("base", "baseline", "escape", "fresh", "collateral", "rabbit", "hole", "per", "id", "catch",
              "proof", "seal", "judge", "drill", "harden", "run", "test", "plant", "witness")


def test_property_29_opaque_labels_are_valid_unique_and_carry_no_role_word():
    # Feature: hardener, Property 29: Run labels are opaque
    # Validates: Requirements 22.3, 22.7
    labels = [proofarea.opaque_label() for _ in range(500)]
    assert len(set(labels)) == 500
    for label in labels:
        proofarea._check_label(label)  # a valid proof label
        assert len(label) == 16 and set(label) <= set("0123456789abcdef")
        low = label.casefold()
        assert not any(word in low for word in ROLE_WORDS), label


def test_property_29_every_role_word_holds_a_letter_that_a_hex_label_cannot_hold():
    hexdigits = set("0123456789abcdef")
    assert all(set(word) - hexdigits for word in ROLE_WORDS)


def test_property_29_the_folder_and_the_working_directory_of_a_run_carry_no_role_word(run_root, worktree):
    label = proofarea.opaque_label()
    area = proofarea.export_tree(run_root, worktree, label)
    try:
        for path in (area.root, area.tree):
            tail = str(path.relative_to(run_root)).casefold()
            assert not any(word in tail for word in ROLE_WORDS), tail
    finally:
        area.cleanup()

# --- Property 19 (task 3.10): proof trees hold no forbidden material and no .git ---------------------

PROOF_ROLES = ("base", "escape", "fresh", "collateral")
_FORBIDDEN_IN_SAMPLE = frozenset({
    ".kiro/red-rabbit/witnesses/test_w1.py", ".kiro/red-rabbit/v2/plan.json", ".kiro/hooks/repo-hook.json",
    "drill-record.json", "rabbits.json", "patches/r1.diff"})
_KEPT_IN_SAMPLE = frozenset({"app.py", "tests/test_app.py", "pytest.ini", "README.md"})


def _p19_material():
    import hashlib

    from _harden_world import SAMPLE_FILES
    from redrabbit.hardener.forbidden import Material

    digests = frozenset(hashlib.sha256(SAMPLE_FILES[p]).hexdigest() for p in _FORBIDDEN_IN_SAMPLE)
    return Material(digests=digests, needles=(), extra_paths=())


def _p19_patch(repo, kind: str) -> str | None:
    import _harden_world as hw

    diff = hw.make_diff(repo, {hw.NEW_FILE: hw.GOOD_NEW_TEST.encode("utf-8")})
    return {"none": None, "diff": diff, "joined": diff + hw.CAUGHT_PATCH}[kind]


def _p19_check_tree(root: Path, extra_expected: frozenset[str]) -> None:
    import _harden_world as hw
    from redrabbit.hardener import forbidden

    assert not os.path.lexists(root / ".git")
    for current, dirs, names in os.walk(root):
        for entry in [*dirs, *names]:
            assert not os.path.islink(os.path.join(current, entry)), entry
    files = {p for p in hw.tree_files(root) if p != ".rr-canary"}
    assert forbidden.forbidden_paths(sorted(files), ()) == []  # no forbidden material
    assert not files & _FORBIDDEN_IN_SAMPLE
    assert _KEPT_IN_SAMPLE <= files  # the spec, the source and the existing tests stay
    assert extra_expected <= files
    scan = forbidden.leak_scan(root, _p19_material())
    assert scan.clean and scan.first is None


def _p19_run(kind: str) -> None:
    import _harden_world as hw
    from redrabbit import drill
    from redrabbit.hardener import forbidden

    repo, base = hw.make_sample_repo()
    run_root = proofarea.new_run_root()
    try:
        patch = _p19_patch(repo, kind)
        added = frozenset() if kind == "none" else frozenset({hw.NEW_FILE})
        for role in PROOF_ROLES:
            ledger = drill.DrillLedger()
            with drill.live_worktree(repo, base, f"p19-{role}", patch, ledger) as handle:
                facts = forbidden.prepare_worktree(handle, role, _p19_material())
                assert facts.fault == "" and facts.leak_scan == "clean", facts
                area = proofarea.export_tree(run_root, handle.path, proofarea.opaque_label())
                try:
                    _p19_check_tree(area.tree, added)
                finally:
                    area.cleanup()
        # the apply-check worktree is never exported: its own disk holds none of it either
        ledger = drill.DrillLedger()
        with drill.live_worktree(repo, base, "p19-apply-check", patch, ledger) as handle:
            facts = forbidden.prepare_worktree(handle, "apply-check", _p19_material())
            assert facts.fault == "" and facts.leak_scan == "clean", facts
            files = {p for p in hw.tree_files(handle.path)}
            assert not files & _FORBIDDEN_IN_SAMPLE and _KEPT_IN_SAMPLE <= files and added <= files
    finally:
        proofarea.cleanup_run_root(run_root)
        hw.drop_repo(repo)


@pytest.mark.parametrize("kind", ["none", "diff", "joined"])
def test_property_19_every_proof_role_exports_a_tree_without_forbidden_material_or_git(kind):
    _p19_run(kind)


def test_property_19_a_random_patch_choice_holds_for_every_role():
    from hypothesis import given, settings
    from hypothesis import strategies as st

    @settings(max_examples=10, deadline=None)
    @given(kind=st.sampled_from(["none", "diff", "joined"]))
    def check(kind):
        _p19_run(kind)

    check()
