"""Link-safe copy primitives of guardscratch: no link is followed, ever."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

from redrabbit import guardscratch as gs

WIN = sys.platform == "win32"


def _can_symlink() -> bool:
    d = Path(tempfile.mkdtemp(prefix="rr-sl-"))
    try:
        (d / "t").write_text("x", encoding="utf-8")
        os.symlink(d / "t", d / "l")
        return True
    except (OSError, NotImplementedError):
        return False
    finally:
        shutil.rmtree(d, ignore_errors=True)


CAN_SYMLINK = _can_symlink()
needs_symlink = pytest.mark.skipif(not CAN_SYMLINK, reason="symlinks not permitted")
needs_junction = pytest.mark.skipif(not WIN, reason="Windows junctions only")


def make_junction(target: Path, link: Path) -> None:
    import _winapi

    _winapi.CreateJunction(str(target), str(link))


def rm_junction(link: Path) -> None:
    if link.exists() or os.path.lexists(link):
        os.rmdir(link)


@pytest.fixture
def area():
    root = Path(tempfile.mkdtemp(prefix="rr-link-"))
    yield root
    for p in root.rglob("*"):
        if WIN and os.path.isjunction(p):
            os.rmdir(p)
    shutil.rmtree(root, ignore_errors=True)


class Spy:
    """Records every path touched through scandir, open and copy2."""

    def __init__(self, monkeypatch):
        self.paths: list[str] = []
        real_scandir, real_open, real_copy2 = os.scandir, open, shutil.copy2
        spy = self

        def scandir(path="."):
            spy.paths.append(os.path.normcase(os.fspath(path)))
            return real_scandir(path)

        def opener(file, *a, **k):
            if isinstance(file, (str, os.PathLike)):
                spy.paths.append(os.path.normcase(os.fspath(file)))
            return real_open(file, *a, **k)

        def copy2(src, dst, **k):
            spy.paths.append(os.path.normcase(os.fspath(src)))
            return real_copy2(src, dst, **k)

        monkeypatch.setattr(os, "scandir", scandir)
        monkeypatch.setattr("builtins.open", opener)
        monkeypatch.setattr(shutil, "copy2", copy2)

    def touched_under(self, folder: Path) -> list[str]:
        prefix = os.path.normcase(str(folder))
        return [p for p in self.paths if p.startswith(prefix)]


def build_source(area: Path) -> tuple[Path, Path, Path]:
    source = area / "src"
    source.mkdir()
    (source / "a.txt").write_text("a", encoding="utf-8")
    (source / "sub").mkdir()
    (source / "sub" / "b.txt").write_text("b", encoding="utf-8")
    outside = area / "outside"
    outside.mkdir()
    sentinel = outside / f"sentinel-{uuid.uuid4().hex}.txt"
    sentinel.write_text("secret", encoding="utf-8")
    return source, outside, sentinel


@needs_symlink
def test_outward_symlinks_refused_and_not_traversed(area, monkeypatch):
    source, outside, sentinel = build_source(area)
    os.symlink(sentinel, source / "flink")
    os.symlink(outside, source / "dlink", target_is_directory=True)
    spy = Spy(monkeypatch)
    reason = gs.inspect_source_tree(source, gs.GUARD_COPY_IGNORE)
    assert reason is not None and "link" in reason
    assert "outside" in reason and ("flink" in reason or "dlink" in reason)
    assert spy.touched_under(outside) == []


@needs_junction
def test_outward_junction_refused_without_traversal(area, monkeypatch):
    source, outside, sentinel = build_source(area)
    make_junction(outside, source / "jn")
    before = (sentinel.read_bytes(), sentinel.stat().st_mtime_ns)
    dest = area / "dest"
    spy = Spy(monkeypatch)
    reason = gs.inspect_source_tree(source, gs.GUARD_COPY_IGNORE)
    assert reason is not None and "jn" in reason and str(outside).lower() in reason.lower()
    assert spy.touched_under(outside) == []
    assert not dest.exists()
    assert (sentinel.read_bytes(), sentinel.stat().st_mtime_ns) == before
    with pytest.raises(gs.CopyRefused):
        gs.copy_tree_no_follow(source, dest, gs.GUARD_COPY_IGNORE)
    assert not (dest / "jn").exists()
    assert not any(sentinel.name in files for _r, _d, files in os.walk(dest))


@needs_junction
def test_stdlib_copytree_follows_junction(area):
    source, outside, sentinel = build_source(area)
    make_junction(outside, source / "jn")
    dest = area / "dest"
    shutil.copytree(source, dest, symlinks=True)
    followed = (dest / "jn" / sentinel.name).exists()
    if not followed:
        pytest.skip("shutil.copytree no longer follows junctions on this interpreter")
    assert followed


@needs_junction
def test_inside_junction_refused(area):
    source, _outside, _s = build_source(area)
    make_junction(source / "sub", source / "jn")
    reason = gs.inspect_source_tree(source, ())
    assert reason is not None and "jn" in reason and "cannot preserve" in reason


@needs_symlink
def test_inside_symlink_copied_as_link(area):
    source, _o, _s = build_source(area)
    os.symlink("a.txt", source / "good")
    assert gs.inspect_source_tree(source, ()) is None
    dest = area / "dest"
    gs.copy_tree_no_follow(source, dest, ())
    assert os.path.islink(dest / "good")
    assert (dest / "good").read_text(encoding="utf-8") == "a"
    assert (dest / "sub" / "b.txt").read_text(encoding="utf-8") == "b"


@needs_symlink
def test_absolute_inside_symlink_rewritten_relative(area):
    source, _o, _s = build_source(area)
    os.symlink(source / "sub" / "b.txt", source / "abs")
    dest = area / "dest"
    gs.copy_tree_no_follow(source, dest, ())
    assert not os.path.isabs(os.readlink(dest / "abs"))
    assert (dest / "abs").read_text(encoding="utf-8") == "b"


@needs_symlink
def test_dangling_symlink_refused(area):
    source, _o, _s = build_source(area)
    os.symlink(area / "nowhere", source / "dangling")
    reason = gs.inspect_source_tree(source, ())
    assert reason is not None and "dangling" in reason and "cannot be resolved" in reason


@needs_symlink
def test_link_under_ignored_name_not_followed_or_reported(area, monkeypatch):
    source, outside, _s = build_source(area)
    (source / "node_modules").mkdir()
    os.symlink(outside, source / "node_modules" / "ext", target_is_directory=True)
    os.symlink(outside, source / ".venv", target_is_directory=True)
    spy = Spy(monkeypatch)
    assert gs.inspect_source_tree(source, gs.GUARD_COPY_IGNORE) is None
    dest = area / "dest"
    gs.copy_tree_no_follow(source, dest, gs.GUARD_COPY_IGNORE)
    assert spy.touched_under(outside) == []
    assert not (dest / "node_modules").exists() and not (dest / ".venv").exists()


@needs_symlink
def test_hooks_folder_source_with_outward_link(area):
    hooks = area / "hooks"
    hooks.mkdir()
    (hooks / "pre-commit").write_text("#!/bin/sh\n", encoding="utf-8")
    outside = area / "ext"
    outside.mkdir()
    os.symlink(outside, hooks / "evil", target_is_directory=True)
    reason = gs.inspect_source_tree(hooks, ())
    assert reason is not None and "evil" in reason


@needs_symlink
def test_link_appearing_after_inspection_refused_by_copy(area):
    source, outside, _s = build_source(area)
    assert gs.inspect_source_tree(source, ()) is None
    os.symlink(outside, source / "late", target_is_directory=True)
    dest = area / "dest"
    with pytest.raises(gs.CopyRefused):
        gs.copy_tree_no_follow(source, dest, ())
    assert not (dest / "late").exists()


def test_plain_tree_copies_equal(area):
    source, _o, _s = build_source(area)
    dest = area / "dest"
    assert gs.inspect_source_tree(source, ()) is None
    gs.copy_tree_no_follow(source, dest, ())
    assert (dest / "a.txt").read_bytes() == b"a"
    assert (dest / "sub" / "b.txt").read_bytes() == b"b"


def test_real_path_spellings_and_boundary(area):
    root = area / "ws"
    root.mkdir()
    spellings = gs.real_path_spellings(root)
    norm = {os.path.normcase(s) for s in spellings}
    assert os.path.normcase(os.path.realpath(root)) in norm
    assert os.path.normcase(str(root)) in norm
    assert os.path.normcase(str(root).replace("\\", "/")) in norm
    assert os.path.normcase(str(root).replace("/", "\\")) in norm
    base = os.path.normcase(os.path.realpath(root))
    assert gs.path_within(base, base)
    assert gs.path_within(base, base + os.sep + "x")
    assert not gs.path_within(base, base + "2")
    assert not gs.path_within(base, base + "2" + os.sep + "x")


def test_module_never_uses_copytree():
    text = Path(gs.__file__).read_text(encoding="utf-8")
    code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
    assert "shutil.copytree(" not in code