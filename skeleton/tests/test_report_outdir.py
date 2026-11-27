"""The output folder of the report: preflight, compare and write (task 2.3) and the stateful
Property 11 (task 2.7).

Every refusal is checked on a disposable fixture under the system temp folder, with harmless
sentinel content. No test points at a real folder. No process is started except, on Windows,
``cmd /c mklink /J`` to make a junction.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
import pytest
from hypothesis import settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from _report_site import StubProvider, plan_of
from _report_support import make_drill_dict, remove_tree, temp_folder
from redrabbit.inputs import InputError
from redrabbit.report import build, outdir
from redrabbit.report.plan import SiteFiles

SENTINEL = b"SENTINEL: keep me byte for byte\n"
MANIFEST = "rr-site.json"

_CACHE: dict[tuple[int, int], SiteFiles] = {}


def site(drills: int = 1, guards: int = 0) -> SiteFiles:
    """A real Site of ``drills`` maps and ``guards`` guard pages (cached; SiteFiles is immutable)."""
    key = (drills, guards)
    if key not in _CACHE:
        providers = tuple(StubProvider(n, f"Guard {n}") for n in range(1, guards + 1))
        _CACHE[key] = build.build_site(plan_of(*[make_drill_dict() for _ in range(drills)], providers=providers))
    return _CACHE[key]


def is_link(path: Path) -> bool:
    """A symbolic link or a Windows reparse point (a junction), by ``os.lstat``."""
    st = os.lstat(path)
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def snapshot(root: Path) -> dict[str, bytes | None]:
    """Every entry under ``root``: bytes for a file, None for a folder or a link.

    A link or junction is one entry and is never followed.
    """
    out: dict[str, bytes | None] = {}
    if not os.path.lexists(root):
        return out
    for current, dirs, names in os.walk(root, followlinks=False):
        base = Path(current)
        for d in list(dirs):
            out[(base / d).relative_to(root).as_posix()] = None
            if is_link(base / d):
                dirs.remove(d)
        for n in names:
            p = base / n
            out[p.relative_to(root).as_posix()] = None if is_link(p) else p.read_bytes()
    return out


def prepare(out: Path, files: SiteFiles) -> outdir.OutFolderState:
    """The checks of the command before the write: the state that the writer must be given."""
    return outdir.preflight(outdir.check_out_folder(out), files)


def publish(out: Path, files: SiteFiles) -> outdir.WriteReport:
    """The refusal checks and the write, in the order of the command."""
    return outdir.write_site(out, files, prepare(out, files))


def as_bytes(files: SiteFiles) -> dict[str, bytes]:
    return dict(files.files)


def mentions(message: str, name: str) -> bool:
    return name in message or repr(name)[1:-1] in message


def make_link(link: Path, target: Path) -> bool:
    """A symbolic link, or a junction on Windows. False when the OS refuses to make one."""
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
        return True
    except (OSError, NotImplementedError):
        pass
    if sys.platform == "win32" and target.is_dir():
        done = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True, encoding="utf-8", errors="replace",
        )
        return done.returncode == 0 and os.path.lexists(link)
    return False


def remove_link(link: Path) -> None:
    try:
        if link.is_dir() and not link.is_symlink() and sys.platform == "win32":
            os.rmdir(link)  # a junction
        else:
            os.unlink(link)
    except OSError:
        os.rmdir(link)


@pytest.fixture
def tmp():
    with temp_folder("rr-outdir-") as path:
        yield path


@pytest.fixture
def tree(tmp):
    """A fake working tree: a folder with a ``.git`` folder, a tracked file and a ``src`` folder."""
    root = tmp / "work"
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "HEAD").write_bytes(b"ref: refs/heads/main\n")
    (root / "README.md").write_bytes(SENTINEL)
    (root / "src").mkdir()
    (root / "src" / "app.py").write_bytes(SENTINEL)
    return root


def untouched(tree: Path) -> dict[str, bytes | None]:
    return snapshot(tree)


# ---------------------------------------------------------------------------
# Where the Out_Folder may be
# ---------------------------------------------------------------------------


def test_a_folder_outside_every_working_tree_is_accepted_even_when_missing(tmp):
    state = outdir.check_out_folder(tmp / "a" / "b")
    assert state.previous == frozenset() and state.root is None
    assert not (tmp / "a").exists()  # the check creates nothing


def test_docs_of_a_working_tree_is_accepted_and_every_other_folder_is_refused(tree):
    before = untouched(tree)
    outdir.check_out_folder(tree / "docs")
    for bad in ("src", "src/deeper", "docs/deeper", "other", ".", ".git", ".git/x", ".git/objects/docs"):
        target = tree if bad == "." else tree / bad
        with pytest.raises(InputError) as info:
            outdir.check_out_folder(target)
        assert str(tree.name) in str(info.value) or "docs" in str(info.value), bad
    assert untouched(tree) == before


def test_the_message_for_a_wrong_folder_names_docs_and_the_working_tree(tree):
    with pytest.raises(InputError) as info:
        outdir.check_out_folder(tree / "src")
    message = str(info.value)
    assert "docs" in message and tree.name in message


def test_an_out_folder_inside_dot_git_is_refused_naming_it(tree):
    with pytest.raises(InputError, match=r"\.git"):
        outdir.check_out_folder(tree / ".git" / "x")


def test_an_out_folder_that_is_a_file_is_refused(tmp):
    target = tmp / "out"
    target.write_bytes(SENTINEL)
    with pytest.raises(InputError, match="not a folder"):
        outdir.check_out_folder(target)
    assert target.read_bytes() == SENTINEL


def test_a_missing_docs_is_created_by_the_write_and_holds_the_whole_site(tree):
    written = publish(tree / "docs", site())
    assert (tree / "docs").is_dir()
    assert snapshot(tree / "docs") == as_bytes(site())
    assert (tree / "README.md").read_bytes() == SENTINEL and (tree / "src" / "app.py").read_bytes() == SENTINEL
    assert written[-1] == MANIFEST


def test_a_refused_folder_writes_nothing(tree):
    before = untouched(tree)
    with pytest.raises(InputError):
        publish(tree / "src", site())
    assert untouched(tree) == before


# ---------------------------------------------------------------------------
# Foreign files, the manifest, stale files
# ---------------------------------------------------------------------------


def test_a_foreign_file_that_is_no_site_name_is_kept(tmp):
    out = tmp / "out"
    out.mkdir()
    (out / "README.md").write_bytes(SENTINEL)
    (out / "notes.txt").write_bytes(SENTINEL)
    publish(out, site())
    publish(out, site(2))
    publish(out, site())
    assert (out / "README.md").read_bytes() == SENTINEL and (out / "notes.txt").read_bytes() == SENTINEL


@pytest.mark.parametrize("name", ["index.html", "rr.css", "how.html", ".nojekyll", "map-1.html", "rr-site.json"])
def test_a_foreign_file_with_a_site_name_refuses_before_the_first_write(tmp, name):
    out = tmp / "out"
    out.mkdir()
    (out / name).write_bytes(SENTINEL)
    before = snapshot(out)
    with pytest.raises((InputError,)) as info:
        publish(out, site())
    assert name in str(info.value)
    assert snapshot(out) == before


def test_a_foreign_file_with_a_name_of_a_larger_site_does_not_refuse_a_smaller_one(tmp):
    out = tmp / "out"
    out.mkdir()
    (out / "map-3.html").write_bytes(SENTINEL)
    publish(out, site())
    assert (out / "map-3.html").read_bytes() == SENTINEL
    with pytest.raises(InputError, match="map-3.html"):
        publish(out, site(3))


def test_a_stale_listed_file_is_removed_after_the_new_files_are_written(tmp):
    out = tmp / "out"
    publish(out, site(3))
    assert (out / "map-3.html").exists()
    report = publish(out, site(1))
    assert not (out / "map-3.html").exists() and not (out / "map-2.html").exists()
    assert report.removed == ["map-2.html", "map-3.html"]
    assert snapshot(out) == as_bytes(site(1))


def test_a_second_identical_build_changes_no_byte_and_check_reports_nothing(tmp):
    out = tmp / "out"
    publish(out, site(2, 1))
    first = snapshot(out)
    publish(out, site(2, 1))
    assert snapshot(out) == first
    assert outdir.compare_site(out, site(2, 1)) == []


def test_compare_reports_a_hand_edit_a_missing_file_and_every_extra_entry(tmp):
    out = tmp / "out"
    publish(out, site(2))
    (out / "index.html").write_bytes(b"edited\n")
    (out / "rr.css").unlink()
    (out / "README.md").write_bytes(SENTINEL)
    (out / "sub").mkdir()
    diffs = outdir.compare_site(out, site(2))
    assert sorted(diffs) == sorted(["differs: index.html", "extra: README.md", "missing: rr.css", "extra: sub"])
    assert (out / "index.html").read_bytes() == b"edited\n"  # compare writes nothing
    assert not (out / "rr.css").exists()


def test_compare_on_a_missing_folder_reports_every_file_missing(tmp):
    diffs = outdir.compare_site(tmp / "nowhere", site())
    assert diffs == sorted(f"missing: {n}" for n in site().files)
    assert not (tmp / "nowhere").exists()


def test_compare_reports_a_file_that_holds_no_site_name_even_with_the_same_bytes(tmp):
    out = tmp / "out"
    publish(out, site())
    (out / "copy-of-index.html").write_bytes(site().files["index.html"])
    assert outdir.compare_site(out, site()) == ["extra: copy-of-index.html"]


# ---------------------------------------------------------------------------
# A previous manifest is validated before any write or delete
# ---------------------------------------------------------------------------


def _manifest(names, **over) -> bytes:
    data = {
        "files": [{"bytes": 1, "name": n, "sha256": "a" * 64} for n in names],
        "format": "rr-site/1",
        "sources": [],
    }
    data.update(over)
    return (json.dumps(data, sort_keys=True, indent=2) + "\n").encode("utf-8")


HOSTILE_NAMES = [
    "../README.md",
    "..",
    "..\\README.md",
    "sub/map-1.html",
    "sub\\map-1.html",
    "/etc/passwd",
    "C:\\Windows\\x.html",
    "C:x.html",
    "c:/x.html",
    "\\\\host\\share\\x.html",
    "//host/share/x.html",
    "map-01.html",
    "map-0.html",
    "map-.html",
    "harden-x.html",
    "Index.html",
    "index.html ",
    " index.html",
    "index.html\u0000",
    "notes.txt",
    "",
    ".",
    "docs/index.html",
    "map-1.html:stream",
]


@pytest.mark.parametrize("name", HOSTILE_NAMES)
def test_a_manifest_that_names_a_bad_file_refuses_and_touches_nothing(tmp, name):
    out = tmp / "out"
    out.mkdir()
    outside = tmp / "README.md"
    outside.write_bytes(SENTINEL)
    (out / "index.html").write_bytes(b"managed\n")
    (out / MANIFEST).write_bytes(_manifest(["index.html", name]))
    before = snapshot(tmp)
    with pytest.raises(InputError) as info:
        publish(out, site())
    assert mentions(str(info.value), name) or name == ""
    assert snapshot(tmp) == before
    assert outside.read_bytes() == SENTINEL


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b"\xef\xbb\xbf" + _manifest(["index.html"]),
        b"\xff\xfe",
        b"[]",
        b"null",
        _manifest(["index.html"], format="rr-site/2"),
        _manifest(["index.html"], extra=1),
        _manifest(["index.html"], files="index.html"),
        _manifest(["index.html"], sources="x"),
        json.dumps({"files": [], "format": "rr-site/1"}).encode(),
        json.dumps({"files": [{"name": "index.html", "bytes": 1}], "format": "rr-site/1", "sources": []}).encode(),
        json.dumps({"files": [{"name": "index.html", "bytes": True, "sha256": "a" * 64}], "format": "rr-site/1", "sources": []}).encode(),
        json.dumps({"files": [{"name": "index.html", "bytes": 1, "sha256": "A" * 64}], "format": "rr-site/1", "sources": []}).encode(),
        json.dumps({"files": [{"name": "index.html", "bytes": 1, "sha256": "a" * 63}], "format": "rr-site/1", "sources": []}).encode(),
        json.dumps({"files": [{"name": 7, "bytes": 1, "sha256": "a" * 64}], "format": "rr-site/1", "sources": []}).encode(),
        json.dumps({"files": [{"name": "index.html", "bytes": 1, "sha256": "a" * 64, "x": 1}], "format": "rr-site/1", "sources": []}).encode(),
        _manifest(["index.html", "index.html"]),
    ],
)
def test_a_manifest_that_fails_the_schema_refuses_and_touches_nothing(tmp, raw):
    out = tmp / "out"
    out.mkdir()
    (out / "index.html").write_bytes(b"managed\n")
    (out / MANIFEST).write_bytes(raw)
    before = snapshot(tmp)
    with pytest.raises(InputError) as info:
        publish(out, site())
    assert MANIFEST in str(info.value)
    assert snapshot(tmp) == before


def test_a_valid_manifest_with_every_generated_name_form_is_accepted(tmp):
    out = tmp / "out"
    out.mkdir()
    names = ["index.html", "map-1.html", "map-12.html", "harden-3.html", "guard-2.html", "spot.html", "how.html",
             "rr.css", ".nojekyll"]
    (out / MANIFEST).write_bytes(_manifest(names))
    state = outdir.check_out_folder(out)
    assert state.previous == frozenset(names)


def test_listed_files_that_are_missing_do_not_stop_a_rebuild(tmp):
    out = tmp / "out"
    publish(out, site(2))
    (out / "map-2.html").unlink()
    publish(out, site(1))
    assert snapshot(out) == as_bytes(site(1))


# ---------------------------------------------------------------------------
# Links and reparse points
# ---------------------------------------------------------------------------


def test_an_out_folder_that_is_a_link_is_refused(tmp):
    real = tmp / "real"
    real.mkdir()
    (real / "keep.txt").write_bytes(SENTINEL)
    link = tmp / "out"
    if not make_link(link, real):
        pytest.skip("the OS refused to make a symbolic link or junction")
    before = snapshot(tmp)
    with pytest.raises(InputError, match="out"):
        publish(link, site())
    assert snapshot(real) == {"keep.txt": SENTINEL} and snapshot(tmp) == before


@pytest.mark.parametrize("name", ["map-1.html", MANIFEST, "index.html"])
def test_a_target_file_that_is_a_link_refuses_with_nothing_written_or_deleted(tmp, name):
    out = tmp / "out"
    publish(out, site(1))
    tracked_dir = tmp / "tracked"
    tracked_dir.mkdir()
    tracked = tracked_dir / "README.md"
    tracked.write_bytes(SENTINEL)
    (out / name).unlink()
    if not make_link(out / name, tracked_dir):
        pytest.skip("the OS refused to make a symbolic link or junction")
    before = snapshot(tmp)
    with pytest.raises(InputError) as info:
        publish(out, site(1))
    assert name in str(info.value)
    assert snapshot(tmp) == before
    assert tracked.read_bytes() == SENTINEL
    remove_link(out / name)


def test_a_stale_file_that_is_a_link_refuses_and_leaves_the_target_alone(tmp):
    out = tmp / "out"
    publish(out, site(2))
    tracked_dir = tmp / "tracked"
    tracked_dir.mkdir()
    tracked = tracked_dir / "README.md"
    tracked.write_bytes(SENTINEL)
    (out / "map-2.html").unlink()
    if not make_link(out / "map-2.html", tracked_dir):
        pytest.skip("the OS refused to make a symbolic link or junction")
    before = snapshot(tmp)
    with pytest.raises(InputError, match="map-2.html"):
        publish(out, site(1))  # map-2.html is stale and a link
    assert snapshot(tmp) == before and tracked.read_bytes() == SENTINEL
    remove_link(out / "map-2.html")


def test_a_reparse_point_is_detected_through_the_file_attributes(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site())
    publish(out, site())  # the control: a plain rebuild is accepted
    before = snapshot(out)
    real_lstat = os.lstat

    class Reparse:
        st_mode = stat.S_IFREG | 0o644
        st_file_attributes = 0x400
        st_size = 0

    def fake_lstat(path, *a, **k):
        if Path(path).name == "how.html":
            return Reparse()
        return real_lstat(path, *a, **k)

    monkeypatch.setattr(os, "lstat", fake_lstat)
    with pytest.raises(InputError, match="how.html"):
        publish(out, site())
    monkeypatch.undo()
    assert snapshot(out) == before

# ---------------------------------------------------------------------------
# The write itself
# ---------------------------------------------------------------------------


def test_every_file_goes_through_a_temp_file_and_replace_with_the_manifest_last(tmp, monkeypatch):
    out = tmp / "out"
    calls: list[tuple[str, str]] = []
    real = os.replace

    def spy(src, dst, *a, **k):
        calls.append((Path(src).name, Path(dst).name))
        assert Path(src).parent == Path(dst).parent  # the temp file sits in the Out_Folder
        assert Path(src).name != Path(dst).name
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", spy)
    report = publish(out, site(2, 1))
    names = [d for _s, d in calls if d in site(2, 1).files]  # the final replaces
    stages = [d for _s, d in calls if d not in site(2, 1).files]  # the shared writer's staging files
    assert names[-1] == MANIFEST and names.count(MANIFEST) == 1
    assert sorted(names) == sorted(site(2, 1).files)
    assert stages and all(d.startswith(STAGE_PREFIX) for d in stages)
    assert list(report) == names
    assert [p for p in out.iterdir() if p.name.endswith(".tmp")] == []


def test_written_files_are_the_site_bytes_utf8_lf_without_bom(tmp):
    out = tmp / "out"
    publish(out, site(1, 1))
    for name, data in site(1, 1).files.items():
        got = (out / name).read_bytes()
        assert got == data and b"\r" not in got and not got.startswith(b"\xef\xbb\xbf")


def test_a_failed_replace_reports_what_was_written_and_keeps_the_old_manifest(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(1))
    old = snapshot(out)
    real = os.replace

    def fail_on_css(src, dst, *a, **k):
        if Path(dst).name == "map-2.html":
            raise PermissionError(13, "locked")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", fail_on_css)
    monkeypatch.setattr(outdir, "_pause", lambda _seconds: None)
    with pytest.raises(outdir.WriteError) as info:
        publish(out, site(2))
    err = info.value
    assert err.name == "map-2.html"
    assert MANIFEST not in err.written and "map-2.html" not in err.written
    monkeypatch.undo()
    now = snapshot(out)
    assert now[MANIFEST] == old[MANIFEST]  # a failed run leaves the old manifest
    assert [n for n in now if n.endswith(".tmp")] == []
    for name in err.written:
        assert (out / name).exists()


def test_a_transient_permission_error_is_retried_and_the_report_is_accurate(tmp, monkeypatch):
    out = tmp / "out"
    real = os.replace
    failures = {"left": 2}

    def flaky(src, dst, *a, **k):
        if Path(dst).name == "how.html" and failures["left"] > 0:
            failures["left"] -= 1
            raise PermissionError(13, "busy")
        return real(src, dst, *a, **k)

    pauses: list[float] = []
    monkeypatch.setattr(os, "replace", flaky)
    monkeypatch.setattr(outdir, "_pause", pauses.append)
    report = publish(out, site())
    assert failures["left"] == 0 and len(pauses) == 2
    assert list(report)[-1] == MANIFEST and sorted(report) == sorted(site().files)
    assert snapshot(out) == as_bytes(site())


def test_a_stale_file_that_cannot_be_removed_is_a_write_error_and_the_old_manifest_stays(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(2))
    old_manifest = (out / MANIFEST).read_bytes()
    real_unlink = os.unlink

    def locked(path, *a, **k):
        if Path(path).name == "map-2.html":
            raise PermissionError(13, "locked")
        return real_unlink(path, *a, **k)

    monkeypatch.setattr(os, "unlink", locked)
    monkeypatch.setattr(os, "remove", locked)
    monkeypatch.setattr(outdir, "_pause", lambda _s: None)
    with pytest.raises(outdir.WriteError) as info:
        publish(out, site(1))
    assert info.value.name == "map-2.html"
    monkeypatch.undo()
    assert (out / MANIFEST).read_bytes() == old_manifest  # so the next run still lists the stale file
    assert (out / "map-2.html").exists()


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): names of the fresh Site are checked at the disk boundary
# ---------------------------------------------------------------------------

BAD_SITE_NAMES = ["../escaped.html", "sub/index.html", "sub\\index.html", "C:escaped.html", "evil.html",
                  "map-01.html", "notes.txt", "", ".", "index.html\u0000", "\\\\host\\share\\x.html"]


def _with_name(name: str) -> SiteFiles:
    files = dict(site().files)
    files[name] = b"<p>x</p>\n"
    return SiteFiles(files)


@pytest.mark.parametrize("name", BAD_SITE_NAMES)
def test_a_site_name_outside_the_generated_names_is_refused_before_any_path_is_touched(tmp, name, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    files = _with_name(name)
    touched: list[str] = []
    real_lstat = os.lstat

    def watch(path, *a, **k):
        touched.append(str(path))
        return real_lstat(path, *a, **k)

    state = outdir.check_out_folder(out)
    before = snapshot(tmp)
    monkeypatch.setattr(os, "lstat", watch)
    for call in (lambda: outdir.preflight(state, files), lambda: outdir.write_site(out, files, state),
                 lambda: outdir.compare_site(out, files)):
        with pytest.raises(InputError) as info:
            call()
        assert mentions(str(info.value), name) or name in ("", ".")
    monkeypatch.undo()
    assert not [p for p in touched if Path(p).name not in ("out",) and "escaped" in p]
    assert snapshot(tmp) == before
    assert not (tmp / "escaped.html").exists()


def test_a_site_without_its_manifest_is_refused_before_the_first_write(tmp):
    out = tmp / "out"
    files = SiteFiles({k: v for k, v in site().files.items() if k != MANIFEST})
    state = outdir.check_out_folder(out)
    with pytest.raises(InputError, match=MANIFEST):
        outdir.write_site(out, files, state)
    assert not out.exists()


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): a failed write takes back only what this run created
# ---------------------------------------------------------------------------


def _fail_replace_of(monkeypatch, name: str, *, before=None, after=None):
    """``os.replace`` fails for ``name``; ``before(dst)`` and ``after(dst)`` run around every call."""
    real = os.replace

    def replace(src, dst, *a, **k):
        if before is not None:
            before(Path(dst))
        if Path(dst).name == name:
            raise OSError(28, "No space left on device")
        result = real(src, dst, *a, **k)
        if after is not None:
            after(Path(dst))
        return result

    monkeypatch.setattr(os, "replace", replace)


@pytest.mark.parametrize("fail_on", [MANIFEST, "rr.css", "map-1.html"])
def test_a_first_build_that_fails_late_leaves_nothing_and_the_retry_succeeds(tmp, monkeypatch, fail_on):
    out = tmp / "out"
    out.mkdir()
    (out / "README.md").write_bytes(SENTINEL)  # foreign, never listed
    _fail_replace_of(monkeypatch, fail_on)
    with pytest.raises(outdir.WriteError) as info:
        publish(out, site(2))
    monkeypatch.undo()
    assert info.value.name == fail_on
    assert snapshot(out) == {"README.md": SENTINEL}
    assert list(info.value.written) == []
    assert info.value.rolled_back and set(info.value.rolled_back) <= set(site(2).files)
    publish(out, site(2))
    assert snapshot(out) == {**as_bytes(site(2)), "README.md": SENTINEL}


def test_an_additive_build_that_fails_late_keeps_the_old_site_listed_and_the_retry_succeeds(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(1))
    (out / "notes.txt").write_bytes(SENTINEL)
    old = snapshot(out)
    _fail_replace_of(monkeypatch, MANIFEST)
    with pytest.raises(outdir.WriteError) as info:
        publish(out, site(3))
    monkeypatch.undo()
    now = snapshot(out)
    assert set(now) == set(old)  # map-2.html and map-3.html were this run's and are gone
    assert now[MANIFEST] == old[MANIFEST] and now["notes.txt"] == SENTINEL
    assert sorted(info.value.rolled_back) == ["map-2.html", "map-3.html"]
    assert set(info.value.written) == set(site(1).files) - {MANIFEST}  # replaced old outputs stay
    publish(out, site(3))
    assert snapshot(out) == {**as_bytes(site(3)), "notes.txt": SENTINEL}


def test_a_new_file_that_was_edited_after_this_run_wrote_it_is_not_taken_back(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(1))
    edited = b"EDITED BY SOMEONE ELSE\n"

    def edit_map_2(dst: Path) -> None:
        if dst.name == MANIFEST and (out / "map-2.html").exists():
            (out / "map-2.html").write_bytes(edited)  # a concurrent edit before the manifest

    _fail_replace_of(monkeypatch, MANIFEST, before=edit_map_2)
    with pytest.raises(outdir.WriteError) as info:
        publish(out, site(2))
    monkeypatch.undo()
    assert (out / "map-2.html").read_bytes() == edited
    assert "map-2.html" not in info.value.rolled_back and "map-2.html" in info.value.left_new


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): the Out_Folder and each target are checked again before each change
# ---------------------------------------------------------------------------


def test_a_foreign_file_that_appears_after_the_preflight_is_never_overwritten(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()

    def plant(dst: Path) -> None:
        if dst.name == "how.html" and not (out / "map-1.html").exists():
            (out / "map-1.html").write_bytes(SENTINEL)  # another process, between two writes

    _fail_replace_of(monkeypatch, "never", before=plant)
    with pytest.raises(outdir.WriteError) as info:
        publish(out, site(1))
    monkeypatch.undo()
    assert info.value.name == "map-1.html"
    assert snapshot(out) == {"map-1.html": SENTINEL}  # this run's files are taken back, the foreign one stays


def test_a_foreign_file_that_appears_between_two_tries_is_never_overwritten(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    real = os.replace
    tries = {"index.html": 0}

    def busy_then_foreign(src, dst, *a, **k):
        if Path(dst).name == "index.html":
            tries["index.html"] += 1
            Path(dst).write_bytes(SENTINEL)  # the file appears while ours is busy
            raise PermissionError(13, "busy")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", busy_then_foreign)
    monkeypatch.setattr(outdir, "_pause", lambda _s: None)
    with pytest.raises(outdir.WriteError) as info:
        publish(out, site(1))
    monkeypatch.undo()
    assert info.value.name == "index.html" and tries["index.html"] == 1  # no second try over the foreign file
    assert (out / "index.html").read_bytes() == SENTINEL
    assert MANIFEST not in snapshot(out)


def test_an_out_folder_replaced_after_the_preflight_receives_no_write(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    moved = tmp / "moved"

    def swap(dst: Path) -> None:
        if dst.name == "how.html" and not moved.exists():
            out.rename(moved)  # the folder this run checked goes away ...
            out.mkdir()  # ... and a different folder takes its name

    _fail_replace_of(monkeypatch, "never", after=swap)
    with pytest.raises(outdir.WriteError) as info:
        publish(out, site(1))
    monkeypatch.undo()
    assert info.value.name == "how.html"  # the check right after the write that met the swap stops the run
    assert snapshot(out) == {}  # nothing was written into the replacement, and nothing was removed from it
    assert set(snapshot(moved)) == {".nojekyll", "how.html"}  # out of reach now: reported, not touched
    assert info.value.left_new == []
    assert sorted(info.value.uncertain) == [".nojekyll", "how.html"]
    assert "cannot determine" in str(info.value)


def test_an_out_folder_that_turns_into_a_link_after_the_preflight_receives_no_write(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    real_lstat = os.lstat
    real_replace = os.replace
    state = {"swapped": False}
    # Normalised before the patch: resolving inside the patched lstat would call it again.
    resolved = os.path.normcase(str(out.resolve()))

    class Junction:
        st_mode = stat.S_IFDIR | 0o755
        st_file_attributes = 0x400
        st_dev = st_ino = 0
        st_size = 0

    def lstat(path, *a, **k):
        if state["swapped"] and os.path.normcase(str(path)) == resolved:
            return Junction()
        return real_lstat(path, *a, **k)

    def replace(src, dst, *a, **k):
        result = real_replace(src, dst, *a, **k)
        if Path(dst).name == ".nojekyll":
            state["swapped"] = True  # from now on the Out_Folder reads as a junction
        return result

    monkeypatch.setattr(os, "lstat", lstat)
    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(outdir.WriteError):
        publish(out, site(1))
    monkeypatch.undo()
    assert set(snapshot(out)) <= {".nojekyll"}  # no write after the swap; the one before it may stay
    assert MANIFEST not in snapshot(out)


def test_a_missing_out_folder_whose_parent_is_replaced_is_not_created(tmp, monkeypatch):
    parent = tmp / "parent"
    parent.mkdir()
    out = parent / "out"
    state = prepare(out, site(1))
    parent.rename(tmp / "parent-moved")
    parent.mkdir()  # a different folder now has the parent's name
    with pytest.raises(outdir.WriteError):
        outdir.write_site(out, site(1), state)
    assert not out.exists()


# ---------------------------------------------------------------------------
# Ownership of every managed target (final fix of item 2)
#
# The state that ``preflight`` returns holds what the run saw at each target: nothing, or one
# regular file with its identity, size and content digest. A change after that view (a new inode
# with the same bytes, an in-place edit that keeps the length, a file that vanished or appeared)
# is never overwritten, deleted or adopted. Every change below is made with the real
# ``os.replace`` captured at import, on files of a folder that the test owns.
# ---------------------------------------------------------------------------

REAL_REPLACE = os.replace
STAGE_PREFIX = ".rr-stage-"
FOREIGN = b"FOREIGN: someone else's bytes\n"


def swap_inode(path: Path, data: bytes | None = None) -> bytes:
    """Replace ``path`` by a new file (a new inode) that holds ``data`` (default: its own bytes)."""
    if data is None:
        with open(path, "rb") as handle:
            data = handle.read()
    spare = path.with_name(path.name + ".spare")
    spare.write_bytes(data)
    REAL_REPLACE(spare, path)
    return data


def edit_in_place(path: Path) -> bytes:
    """Change one byte of ``path`` in the same inode, keeping its length and its times."""
    before = os.stat(path)
    with open(path, "rb") as handle:
        data = handle.read()
    edited = bytes([data[0] ^ 1]) + data[1:]
    with open(path, "r+b") as handle:
        handle.write(edited)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    return edited


CHANGES = {
    "new-inode-same-bytes": lambda path: swap_inode(path),
    "new-inode-other-bytes": lambda path: swap_inode(path, FOREIGN),
    "in-place-same-length": edit_in_place,
}


def intercept_replace(monkeypatch, hook) -> None:
    """``os.replace`` calls ``hook(src, dst)`` first; the hook may swap files or raise."""

    def replace(src, dst, *args, **kwargs):
        hook(Path(src), Path(dst))
        return REAL_REPLACE(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)


def no_staging_left(out: Path) -> bool:
    return not [p for p in out.iterdir() if p.name.endswith(".tmp") or p.name.startswith(STAGE_PREFIX)]


@pytest.mark.parametrize("change", CHANGES)
def test_a_listed_output_that_changed_after_the_preflight_is_not_overwritten(tmp, change):
    out = tmp / "out"
    publish(out, site(1))
    old_manifest = (out / MANIFEST).read_bytes()
    files = site(2)
    state = prepare(out, files)
    CHANGES[change](out / "index.html")
    changed = (out / "index.html").read_bytes()
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    assert info.value.name == "index.html"
    assert (out / "index.html").read_bytes() == changed  # the changed object is never overwritten
    assert (out / MANIFEST).read_bytes() == old_manifest  # a refusal leaves the old manifest
    assert not (out / "map-2.html").exists()
    assert info.value.written == [".nojekyll", "how.html"]  # listed outputs that this run replaced
    assert no_staging_left(out)


@pytest.mark.parametrize("change", CHANGES)
def test_a_stale_listed_output_that_changed_after_the_preflight_is_not_deleted(tmp, change):
    out = tmp / "out"
    publish(out, site(2))
    old_manifest = (out / MANIFEST).read_bytes()
    files = site(1)
    state = prepare(out, files)
    CHANGES[change](out / "map-2.html")
    changed = (out / "map-2.html").read_bytes()
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    assert info.value.name == "map-2.html"
    assert (out / "map-2.html").read_bytes() == changed  # the changed object is never deleted
    assert (out / MANIFEST).read_bytes() == old_manifest and info.value.removed == []
    assert info.value.written == [".nojekyll", "how.html", "index.html", "map-1.html", "rr.css"]
    assert no_staging_left(out)


def test_a_listed_output_that_vanished_after_the_preflight_is_not_recreated(tmp):
    out = tmp / "out"
    publish(out, site(1))
    files = site(2)
    state = prepare(out, files)
    (out / "index.html").unlink()
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    assert info.value.name == "index.html" and not (out / "index.html").exists()


def test_a_stale_listed_output_that_vanished_after_the_preflight_is_a_refusal(tmp):
    out = tmp / "out"
    publish(out, site(2))
    files = site(1)
    state = prepare(out, files)
    (out / "map-2.html").unlink()
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    assert info.value.name == "map-2.html" and info.value.removed == []


def test_a_listed_output_that_was_absent_at_the_preflight_is_created_only_while_absent(tmp):
    out = tmp / "out"
    publish(out, site(1))
    (out / "index.html").unlink()  # a listed output that is already missing: a legitimate rebuild input
    files = site(2)
    state = prepare(out, files)
    (out / "index.html").write_bytes(FOREIGN)  # then somebody puts a file there
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    assert info.value.name == "index.html" and (out / "index.html").read_bytes() == FOREIGN


def test_listed_outputs_that_were_edited_or_missing_before_the_preflight_are_rebuilt(tmp):
    out = tmp / "out"
    publish(out, site(1))
    (out / "how.html").unlink()
    edit_in_place(out / "index.html")
    swap_inode(out / "rr.css", FOREIGN)
    publish(out, site(2))
    assert snapshot(out) == as_bytes(site(2))


def test_a_listed_output_that_was_absent_at_the_preflight_and_is_created_here_is_taken_back(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(1))
    (out / "how.html").unlink()
    old = snapshot(out)
    files = site(1)
    state = prepare(out, files)
    _fail_replace_of(monkeypatch, MANIFEST)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert "how.html" in info.value.rolled_back and not (out / "how.html").exists()
    assert snapshot(out) == old  # the folder is as it was before the run


@pytest.mark.parametrize("change", CHANGES)
def test_a_manifest_that_changed_after_the_preflight_is_not_overwritten(tmp, change):
    out = tmp / "out"
    publish(out, site(1))
    files = site(2)
    state = prepare(out, files)
    CHANGES[change](out / MANIFEST)
    changed = (out / MANIFEST).read_bytes()
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    assert info.value.name == MANIFEST and (out / MANIFEST).read_bytes() == changed
    assert not (out / "map-2.html").exists()  # the file that this run created is taken back
    assert "map-2.html" in info.value.rolled_back


@pytest.mark.parametrize("change", CHANGES)
def test_the_preflight_does_not_adopt_a_manifest_that_changed_after_it_was_read(tmp, change):
    out = tmp / "out"
    publish(out, site(1))
    checked = outdir.check_out_folder(out)  # reads the manifest and validates exactly those bytes
    CHANGES[change](out / MANIFEST)
    with pytest.raises(InputError, match=MANIFEST):
        outdir.preflight(checked, site(2))


def test_a_target_swapped_during_the_temp_write_is_not_overwritten(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(1))
    files = site(2)
    state = prepare(out, files)
    fired: list[str] = []

    def hook(src: Path, dst: Path) -> None:
        # The shared writer prepares its bytes before its own replace; the swap lands in that window.
        if (dst.name == "index.html" or dst.name.startswith(STAGE_PREFIX)) and not fired:
            fired.append(dst.name)
            swap_inode(out / "index.html", FOREIGN)

    intercept_replace(monkeypatch, hook)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert fired and info.value.name == "index.html"
    assert (out / "index.html").read_bytes() == FOREIGN and no_staging_left(out)


def test_a_target_swapped_during_a_busy_file_retry_is_not_overwritten(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(1))
    files = site(2)
    state = prepare(out, files)
    fired: list[str] = []

    def hook(src: Path, dst: Path) -> None:
        if dst.name == "index.html" and not fired:
            fired.append("busy")
            swap_inode(out / "index.html", FOREIGN)
            raise PermissionError(13, "busy")

    intercept_replace(monkeypatch, hook)
    monkeypatch.setattr(outdir, "_pause", lambda _s: None)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert fired == ["busy"] and info.value.name == "index.html"
    assert (out / "index.html").read_bytes() == FOREIGN and no_staging_left(out)


def test_a_busy_file_retry_of_an_unchanged_target_succeeds(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(1))
    files = site(2)
    state = prepare(out, files)
    fired: list[str] = []

    def hook(src: Path, dst: Path) -> None:
        if dst.name == "index.html" and len(fired) < 2:
            fired.append("busy")
            raise PermissionError(13, "busy")

    intercept_replace(monkeypatch, hook)
    monkeypatch.setattr(outdir, "_pause", lambda _s: None)
    report = outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert len(fired) == 2 and list(report)[-1] == MANIFEST
    assert snapshot(out) == as_bytes(files) and no_staging_left(out)


def test_a_created_file_swapped_while_the_rollback_reads_it_is_left_not_deleted(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    armed: list[bool] = []
    fired: list[bool] = []

    def swap_now() -> None:
        if armed and not fired:
            fired.append(True)
            swap_inode(out / ".nojekyll", FOREIGN)

    def failing(src, dst, *args, **kwargs):
        if Path(dst).name == MANIFEST:
            armed.append(True)
            raise OSError(28, "No space left on device")
        return REAL_REPLACE(src, dst, *args, **kwargs)

    real_fstat, real_read_bytes = os.fstat, Path.read_bytes

    # The swap lands right after the read: the caller holds the bytes of the owned file, and the
    # path now names another inode.
    def fstat(fd, *args, **kwargs):
        result = real_fstat(fd, *args, **kwargs)
        swap_now()
        return result

    def read_bytes(self, *args, **kwargs):
        data = real_read_bytes(self, *args, **kwargs)
        swap_now()
        return data

    monkeypatch.setattr(os, "replace", failing)
    monkeypatch.setattr(os, "fstat", fstat)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert fired
    assert (out / ".nojekyll").exists(), "the rollback deleted the foreign object that took the place of its file"
    assert (out / ".nojekyll").read_bytes() == FOREIGN
    assert ".nojekyll" in info.value.left_new and ".nojekyll" not in info.value.rolled_back
    assert set(info.value.rolled_back) == set(files.files) - {MANIFEST, ".nojekyll"}


def test_a_created_file_edited_before_the_rollback_is_left_and_the_rest_is_taken_back(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)

    def failing(src, dst, *args, **kwargs):
        if Path(dst).name == MANIFEST:
            edit_in_place(out / "how.html")
            raise OSError(28, "No space left on device")
        return REAL_REPLACE(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", failing)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value.left_new == ["how.html"]
    assert set(snapshot(out)) == {"how.html"}


def test_a_target_whose_identity_cannot_be_read_is_not_overwritten(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(1))
    original = (out / "index.html").read_bytes()
    files = site(2)
    state = prepare(out, files)
    real_lstat = os.lstat

    class NoIdentity:
        def __init__(self, st):
            self.st_mode, self.st_size, self.st_mtime_ns = st.st_mode, st.st_size, st.st_mtime_ns
            self.st_file_attributes = getattr(st, "st_file_attributes", 0)
            self.st_dev, self.st_ino = 0, 0  # an unknown identity is no ownership

    def lstat(path, *args, **kwargs):
        st = real_lstat(path, *args, **kwargs)
        return NoIdentity(st) if Path(path).name == "index.html" else st

    monkeypatch.setattr(os, "lstat", lstat)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value.name == "index.html" and (out / "index.html").read_bytes() == original


def test_a_target_that_cannot_be_read_is_not_overwritten_and_no_bytes_are_taken_from_it(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(1))
    original = (out / "index.html").read_bytes()
    files = site(2)
    state = prepare(out, files)

    def refuse(path):
        raise PermissionError(13, "cannot be opened")

    monkeypatch.setattr(outdir, "_open_nofollow", refuse, raising=False)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value.name == ".nojekyll" or info.value.name == "index.html"
    assert (out / "index.html").read_bytes() == original and (out / MANIFEST).read_bytes() == as_bytes(site(1))[MANIFEST]


def test_a_folder_in_the_place_of_a_target_after_the_preflight_is_never_replaced(tmp):
    out = tmp / "out"
    publish(out, site(1))
    files = site(2)
    state = prepare(out, files)
    (out / "index.html").unlink()
    (out / "index.html").mkdir()
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    assert info.value.name == "index.html" and (out / "index.html").is_dir()


def test_write_site_refuses_a_state_that_preflight_did_not_prepare(tmp):
    out = tmp / "out"
    publish(out, site(1))
    unprepared = outdir.check_out_folder(out)
    before = snapshot(out)
    with pytest.raises(ValueError, match="preflight"):
        outdir.write_site(out, site(2), unprepared)
    assert snapshot(out) == before


def test_the_writer_does_not_run_the_preflight_again(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(1))
    files = site(2)
    state = prepare(out, files)

    def again(*args, **kwargs):
        raise AssertionError("write_site ran the preflight again and could adopt a change")

    monkeypatch.setattr(outdir, "preflight", again)
    outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert snapshot(out) == as_bytes(files)


def test_a_staging_file_that_a_foreign_object_replaced_is_never_deleted(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    seen: list[Path] = []

    def hook(src: Path, dst: Path) -> None:
        if dst.name == "index.html" and not seen:
            staged = [p for p in out.iterdir() if p.name.startswith(STAGE_PREFIX)]
            assert staged, "the run prepared no staging file of its own"
            seen.append(staged[0])
            swap_inode(staged[0], FOREIGN)
            raise OSError(28, "No space left on device")

    intercept_replace(monkeypatch, hook)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert seen and seen[0].read_bytes() == FOREIGN  # the foreign object stays
    assert seen[0].name in info.value.left_new


def test_a_staging_file_replaced_right_after_the_shared_writer_made_it_is_kept_and_named(tmp, monkeypatch):
    """The bytes at the staging path differ from the bytes written: that object is not adopted for cleanup."""
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_write = outdir.write_text_file
    seen: list[Path] = []

    def write_then_swap(path, text, *args, **kwargs):
        result = real_write(path, text, *args, **kwargs)
        if not seen:
            seen.append(Path(path))
            swap_inode(Path(path), FOREIGN)  # someone else's file now holds the staging name
        return result

    monkeypatch.setattr(outdir, "write_text_file", write_then_swap)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert seen and seen[0].name.startswith(STAGE_PREFIX)
    assert seen[0].read_bytes() == FOREIGN  # kept byte for byte
    assert seen[0].name in info.value.left_new  # and reported by name
    assert info.value.written == [] and info.value.removed == []


def test_interrupt_inside_the_shared_writer_before_stage_creation_has_no_phantom_leftover(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_mkstemp = tempfile.mkstemp
    attempted: list[Path] = []
    interruption = KeyboardInterrupt()

    def mkstemp(*args, **kwargs):
        if len(attempted) == 2:
            stage = Path(kwargs["dir"]) / kwargs["prefix"][:-1]
            assert not stage.exists()
            attempted.append(stage)
            raise interruption
        attempted.append(Path(kwargs["dir"]) / kwargs["prefix"][:-1])
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    report = info.value if isinstance(info.value, outdir.WriteError) else info.value.__cause__
    assert isinstance(report, outdir.WriteError)
    assert report.name == "index.html"
    assert report.written == [] and report.removed == []
    assert report.rolled_back == [".nojekyll", "how.html"]
    assert report.left_new == []
    assert snapshot(out) == {} and len(attempted) == 3
    assert info.value is interruption


def test_the_command_propagates_an_interrupt_from_stage_preparation(tmp, monkeypatch):
    from redrabbit.report import cli

    out = tmp / "out"
    interruption = KeyboardInterrupt()

    def interrupt(*args, **kwargs):
        raise interruption

    monkeypatch.setattr(outdir, "write_text_file", interrupt)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        cli.main(["--out", str(out)], providers=lambda: [StubProvider()])
    assert info.value is interruption
    assert isinstance(info.value.__cause__, outdir.WriteError)
    assert info.value.__cause__.left_new == []


@pytest.mark.parametrize("interrupt_at", ["random", "observation", "occupied"])
def test_an_interrupt_during_stage_name_selection_reports_rollback_without_adopting_the_candidate(
    tmp, monkeypatch, interrupt_at
):
    import traceback

    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_token, real_seen = outdir.secrets.token_hex, outdir._seen
    calls: list[bool] = []
    candidate: list[Path] = []
    interruption = KeyboardInterrupt()

    def token(*args, **kwargs):
        calls.append(True)
        if len(calls) == 3 and interrupt_at == "random":
            raise interruption
        value = real_token(*args, **kwargs)
        if len(calls) == 3:
            candidate.append(out / f"{STAGE_PREFIX}{value}.tmp")
            if interrupt_at == "occupied":
                candidate[0].write_bytes(FOREIGN)
        return value

    def seen(path):
        if candidate and Path(path) == candidate[0]:
            raise interruption
        return real_seen(path)

    monkeypatch.setattr(outdir.secrets, "token_hex", token)
    monkeypatch.setattr(outdir, "_seen", seen)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError)
    assert report.name == "index.html"
    assert report.rolled_back == [".nojekyll", "how.html"]
    assert report.left_new == [] and report.uncertain == [] and report.written == []
    message = "".join(traceback.format_exception(info.value))
    assert "took back .nojekyll" in message and "took back how.html" in message
    assert snapshot(out) == ({candidate[0].name: FOREIGN} if interrupt_at == "occupied" else {})


@pytest.mark.parametrize("line", ["stage_path: Path | None = None", "failure: str | None = None"])
@pytest.mark.parametrize("target", ["index.html", MANIFEST])
def test_an_interrupt_at_stage_preparation_entry_still_reports_rollback(tmp, monkeypatch, line, target):
    import linecache

    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    interruption = KeyboardInterrupt()
    fired: list[bool] = []

    def trace(frame, event, arg):
        if (event == "line" and frame.f_code is outdir._Writer._prepare_stage.__code__
                and frame.f_locals.get("name") == target
                and linecache.getline(frame.f_code.co_filename, frame.f_lineno).strip() == line):
            fired.append(True)
            raise interruption
        return trace

    previous_trace = sys.gettrace()
    try:
        sys.settrace(trace)
        with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
            outdir.write_site(out, files, state)
    finally:
        sys.settrace(previous_trace)
    assert fired == [True] and info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError) and report.name == target
    assert report.rolled_back == sorted(n for n in files.files if n != MANIFEST and (target == MANIFEST or n < target))
    assert report.left_new == [] and report.uncertain == [] and report.written == []
    assert snapshot(out) == {}


def test_an_unreadable_stage_path_is_reported_as_uncertain_on_interrupt(tmp, monkeypatch):
    import traceback

    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_write, real_lstat = outdir.write_text_file, os.lstat
    staged: list[Path] = []
    interruption = KeyboardInterrupt()

    def write(path, text, *args, **kwargs):
        real_write(path, text, *args, **kwargs)
        staged.append(Path(path))
        swap_inode(staged[0], FOREIGN)
        raise interruption

    def lstat(path, *args, **kwargs):
        if staged and Path(path) == staged[0]:
            raise PermissionError(13, "cannot examine stage")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(outdir, "write_text_file", write)
    monkeypatch.setattr(os, "lstat", lstat)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError) and report.left_new == []
    message = "".join(traceback.format_exception(info.value)).lower()
    assert staged[0].name in message and "cannot determine" in message
    assert snapshot(out) == {staged[0].name: FOREIGN}


def test_an_unrelated_handled_interrupt_is_not_adopted_as_the_current_interrupt(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    unrelated = KeyboardInterrupt()
    interruption = KeyboardInterrupt()

    def write(path, text, *args, **kwargs):
        try:
            raise unrelated
        except KeyboardInterrupt:
            raise interruption

    monkeypatch.setattr(outdir, "write_text_file", write)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value is interruption
    assert isinstance(info.value.__cause__, outdir.WriteError)
    assert info.value.__cause__.left_new == [] and snapshot(out) == {}


def test_interrupt_reports_unreadable_stage_and_output_as_unknown(tmp, monkeypatch):
    import traceback

    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_write, real_lstat = outdir.write_text_file, os.lstat
    staged: list[Path] = []
    interruption = KeyboardInterrupt()

    def write(path, text, *args, **kwargs):
        real_write(path, text, *args, **kwargs)
        staged.append(Path(path))
        if len(staged) == 3:
            raise interruption

    def lstat(path, *args, **kwargs):
        if len(staged) == 3 and Path(path) in (staged[-1], out / ".nojekyll"):
            raise PermissionError(13, "cannot examine path")
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(outdir, "write_text_file", write)
    monkeypatch.setattr(os, "lstat", lstat)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError)
    assert report.left_new == [] and report.written == []
    assert set(report.uncertain) == {".nojekyll", staged[-1].name}
    assert report.rolled_back == ["how.html"]
    message = "".join(traceback.format_exception(info.value)).lower()
    assert "cannot determine" in message and ".nojekyll" in message and staged[-1].name in message
    assert "left .nojekyll" not in message and f"left {staged[-1].name}" not in message
    assert snapshot(out) == {".nojekyll": files.files[".nojekyll"], staged[-1].name: files.files["index.html"]}


@pytest.mark.parametrize("interrupt_cleanup", [False, True])
def test_an_interrupted_shared_writer_reports_its_unremoved_inner_temp(tmp, monkeypatch, interrupt_cleanup):
    import traceback

    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_mkstemp, real_fdopen, real_unlink = tempfile.mkstemp, os.fdopen, os.unlink
    created: list[tuple[int, Path]] = []
    fired: list[bool] = []
    interruption = KeyboardInterrupt()
    cleanup_interrupt = KeyboardInterrupt()

    def mkstemp(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        created.append((fd, Path(path)))
        return fd, path

    def fdopen(fd, *args, **kwargs):
        if len(created) == 3 and fd == created[-1][0] and not fired:
            fired.append(True)
            os.close(fd)
            raise interruption
        return real_fdopen(fd, *args, **kwargs)

    def unlink(path, *args, **kwargs):
        if len(created) == 3 and Path(path) == created[-1][1]:
            if interrupt_cleanup:
                raise cleanup_interrupt
            raise PermissionError(13, "cannot remove inner temp")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr(os, "fdopen", fdopen)
    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value is interruption and fired == [True]
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError)
    assert report.rolled_back == [".nojekyll", "how.html"]
    assert report.left_new == [created[-1][1].name] and report.uncertain == []
    assert snapshot(out) == {created[-1][1].name: b""}
    message = "".join(traceback.format_exception(info.value))
    assert f"found {created[-1][1].name}" in message and "inspect" in message


def test_a_foreign_entry_matching_an_interrupted_inner_temp_is_never_deleted(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    foreign: list[Path] = []
    interruption = KeyboardInterrupt()

    def write(path, text, *args, **kwargs):
        foreign.append(Path(str(path) + ".foreign.tmp"))
        foreign[0].write_bytes(FOREIGN)
        raise interruption

    monkeypatch.setattr(outdir, "write_text_file", write)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError) and report.left_new == [foreign[0].name]
    assert snapshot(out) == {foreign[0].name: FOREIGN}


def test_an_unreadable_inner_temp_listing_is_reported_as_unknown(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_write, real_scandir = outdir.write_text_file, os.scandir
    staged: list[Path] = []
    interruption = KeyboardInterrupt()

    def write(path, text, *args, **kwargs):
        real_write(path, text, *args, **kwargs)
        staged.append(Path(path))
        if len(staged) == 3:
            raise interruption

    def scandir(path):
        if len(staged) == 3 and Path(path) == out:
            raise PermissionError(13, "cannot list temporary entries")
        return real_scandir(path)

    monkeypatch.setattr(outdir, "write_text_file", write)
    monkeypatch.setattr(os, "scandir", scandir)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError)
    assert report.left_new == [staged[-1].name]
    assert report.uncertain == [staged[-1].name + ".*.tmp"]
    assert "cannot determine" in str(report)
    assert snapshot(out) == {staged[-1].name: files.files["index.html"]}


def test_an_interrupted_stage_replaced_by_a_link_is_left_without_following_it(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    outside = tmp / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_bytes(SENTINEL)
    files = site(1)
    state = prepare(out, files)
    staged: list[Path] = []
    interruption = KeyboardInterrupt()

    def write(path, text, *args, **kwargs):
        staged.append(Path(path))
        if not make_link(staged[0], outside):
            pytest.skip("the OS refused to make a symbolic link or junction")
        raise interruption

    monkeypatch.setattr(outdir, "write_text_file", write)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError) and report.left_new == [staged[0].name]
    assert snapshot(out) == {staged[0].name: None}
    assert (outside / "keep.txt").read_bytes() == SENTINEL
    remove_link(staged[0])


def test_an_interrupt_after_deletion_during_rollback_does_not_report_a_phantom_file(tmp, monkeypatch):
    import traceback

    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_write, real_unlink = outdir.write_text_file, os.unlink
    staged: list[Path] = []
    interruption = KeyboardInterrupt()

    def write(path, text, *args, **kwargs):
        real_write(path, text, *args, **kwargs)
        staged.append(Path(path))
        if len(staged) == 3:
            raise interruption

    def unlink(path, *args, **kwargs):
        result = real_unlink(path, *args, **kwargs)
        if Path(path) == out / ".nojekyll":
            raise KeyboardInterrupt()
        return result

    monkeypatch.setattr(outdir, "write_text_file", write)
    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError)
    assert report.rolled_back == ["how.html"]
    assert report.left_new == [staged[-1].name]
    assert snapshot(out) == {staged[-1].name: files.files["index.html"]}
    message = "".join(traceback.format_exception(info.value))
    assert "took back how.html" in message and f"left {staged[-1].name}" in message
    assert "left .nojekyll" not in message


def test_an_interrupt_after_deletion_during_stage_cleanup_does_not_report_a_phantom_stage(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_unlink = os.unlink
    original = OSError(28, "No space left on device")
    interruption = KeyboardInterrupt()
    stages: list[Path] = []

    def replace(src, dst, *args, **kwargs):
        if Path(dst).name == "index.html":
            stages.append(Path(src))
            raise original
        return REAL_REPLACE(src, dst, *args, **kwargs)

    def unlink(path, *args, **kwargs):
        result = real_unlink(path, *args, **kwargs)
        if stages and Path(path) == stages[0]:
            raise interruption
        return result

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError) and report.__cause__ is original
    assert report.rolled_back == [".nojekyll", "how.html"]
    assert report.left_new == [] and len(stages) == 1
    assert snapshot(out) == {}


@pytest.mark.parametrize("line", ["stage = self.stage", "rolled: list[str] = []",
                                  "for name in sorted(self.created):", "left.extend(self._stage_left)"])
def test_an_interrupt_between_rollback_steps_keeps_the_failure_and_cleanup_report(tmp, monkeypatch, line):
    import linecache

    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    original = OSError(28, "No space left on device")
    interruption = KeyboardInterrupt()
    fired: list[bool] = []

    def replace(src, dst, *args, **kwargs):
        if Path(dst).name == "index.html":
            raise original
        return REAL_REPLACE(src, dst, *args, **kwargs)

    def trace(frame, event, arg):
        if (event == "line" and frame.f_code is outdir._Writer._rollback.__code__
                and linecache.getline(frame.f_code.co_filename, frame.f_lineno).strip() == line):
            fired.append(True)
            raise interruption
        return trace

    monkeypatch.setattr(os, "replace", replace)
    previous_trace = sys.gettrace()
    try:
        sys.settrace(trace)
        with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
            outdir.write_site(out, files, state)
    finally:
        sys.settrace(previous_trace)
    monkeypatch.undo()
    assert fired == [True] and info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError) and report.__cause__ is original
    assert report.rolled_back == [".nojekyll", "how.html"]
    assert report.written == [] and report.left_new == [] and report.uncertain == []
    assert snapshot(out) == {}


@pytest.mark.parametrize("present_after_retry", [False, True])
def test_restarted_rollback_rechecks_unknown_entries_without_reporting_absent_files(tmp, monkeypatch, present_after_retry):
    import linecache

    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_unlink, real_present = os.unlink, outdir._Writer._path_present
    original = OSError(28, "No space left on device")
    interruption = KeyboardInterrupt()
    probes: list[bool] = []
    fired: list[bool] = []

    def replace(src, dst, *args, **kwargs):
        if Path(dst).name == "index.html":
            raise original
        return REAL_REPLACE(src, dst, *args, **kwargs)

    def unlink(path, *args, **kwargs):
        if Path(path).name in (".nojekyll", "how.html"):
            raise PermissionError(13, "busy")
        return real_unlink(path, *args, **kwargs)

    def present(writer, path):
        if Path(path) == out / ".nojekyll":
            probes.append(True)
            if len(probes) == 1:
                return None
            if not present_after_retry:
                real_unlink(path)
            return present_after_retry
        return real_present(writer, path)

    def trace(frame, event, arg):
        if (event == "line" and frame.f_code is outdir._Writer._rollback.__code__
                and frame.f_locals.get("name") == ".nojekyll"
                and linecache.getline(frame.f_code.co_filename, frame.f_lineno).strip()
                == "for name in dict.fromkeys(left):"):
            fired.append(True)
            raise interruption
        return trace

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "unlink", unlink)
    monkeypatch.setattr(outdir._Writer, "_path_present", present)
    previous_trace = sys.gettrace()
    try:
        sys.settrace(trace)
        with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
            outdir.write_site(out, files, state)
    finally:
        sys.settrace(previous_trace)
    monkeypatch.undo()
    assert fired == [True] and len(probes) == 2 and info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError) and report.__cause__ is original
    assert report.left_new == ([".nojekyll", "how.html"] if present_after_retry else ["how.html"])
    assert report.uncertain == [] and report.written == []
    expected = {"how.html": files.files["how.html"]}
    if present_after_retry:
        expected[".nojekyll"] = files.files[".nojekyll"]
    assert snapshot(out) == expected


@pytest.mark.parametrize("failure", ["observation", "unlink"])
def test_an_error_after_deletion_during_stage_cleanup_does_not_report_a_phantom_stage(tmp, monkeypatch, failure):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_seen, real_unlink = outdir._seen, os.unlink
    original = OSError(28, "No space left on device")
    stages: list[Path] = []

    def replace(src, dst, *args, **kwargs):
        if Path(dst).name == "index.html":
            stages.append(Path(src))
            raise original
        return REAL_REPLACE(src, dst, *args, **kwargs)

    def seen(path):
        if stages and Path(path) == stages[0] and failure == "observation":
            real_unlink(path)
            raise outdir._Uncertain("stage disappeared while being observed")
        return real_seen(path)

    def unlink(path, *args, **kwargs):
        result = real_unlink(path, *args, **kwargs)
        if stages and Path(path) == stages[0] and failure == "unlink":
            raise OSError(5, "stage disappeared during cleanup")
        return result

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(outdir, "_seen", seen)
    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value.__cause__ is original and len(stages) == 1
    assert info.value.written == [] and info.value.left_new == []
    assert info.value.rolled_back == [".nojekyll", "how.html"]
    assert snapshot(out) == {}


@pytest.mark.parametrize("failure", ["observation", "unlink"])
def test_an_error_after_deletion_during_rollback_does_not_report_a_phantom_file(tmp, monkeypatch, failure):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_seen, real_unlink = outdir._seen, os.unlink
    original = OSError(28, "No space left on device")
    failed: list[bool] = []

    def replace(src, dst, *args, **kwargs):
        if Path(dst).name == "index.html":
            failed.append(True)
            raise original
        return REAL_REPLACE(src, dst, *args, **kwargs)

    def seen(path):
        if failed and Path(path) == out / ".nojekyll" and failure == "observation":
            real_unlink(path)
            raise outdir._Uncertain("file disappeared while being observed")
        return real_seen(path)

    def unlink(path, *args, **kwargs):
        result = real_unlink(path, *args, **kwargs)
        if failed and Path(path) == out / ".nojekyll" and failure == "unlink":
            raise OSError(5, "file disappeared during cleanup")
        return result

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(outdir, "_seen", seen)
    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value.__cause__ is original
    assert info.value.written == [] and info.value.left_new == []
    assert info.value.rolled_back == ["how.html"]
    assert snapshot(out) == {}


def test_a_replaced_output_that_disappears_before_the_error_is_not_reported_as_written(tmp, monkeypatch):
    out = tmp / "out"
    publish(out, site(1))
    files = site(1)
    state = prepare(out, files)
    old_manifest = (out / MANIFEST).read_bytes()
    original = OSError(28, "No space left on device")

    def replace(src, dst, *args, **kwargs):
        if Path(dst).name == "index.html":
            (out / ".nojekyll").unlink()
            raise original
        return REAL_REPLACE(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(outdir.WriteError) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert info.value.__cause__ is original
    assert info.value.written == ["how.html"]
    assert info.value.left_new == [] and info.value.rolled_back == []
    assert ".nojekyll" not in snapshot(out)
    assert (out / MANIFEST).read_bytes() == old_manifest and no_staging_left(out)


@pytest.mark.parametrize("interrupt_at", ["shared-write", "observation", "registration"])
@pytest.mark.parametrize("foreign", [False, True])
def test_an_interrupt_before_stage_registration_keeps_and_names_the_unowned_file(tmp, monkeypatch, interrupt_at, foreign):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_write, real_seen = outdir.write_text_file, outdir._seen
    staged: list[Path] = []
    interruption = KeyboardInterrupt()

    def interrupt() -> None:
        if foreign:
            swap_inode(staged[0], FOREIGN)
        raise interruption

    def write(path, text, *args, **kwargs):
        result = real_write(path, text, *args, **kwargs)
        staged.append(Path(path))
        if interrupt_at == "shared-write":
            interrupt()
        return result

    def seen(path):
        result = real_seen(path)
        if staged and Path(path) == staged[0] and interrupt_at == "observation":
            interrupt()
        return result

    def register(path, observed):
        interrupt()

    monkeypatch.setattr(outdir, "write_text_file", write)
    monkeypatch.setattr(outdir, "_seen", seen)
    if interrupt_at == "registration":
        monkeypatch.setattr(outdir, "_Stage", register)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert len(staged) == 1 and staged[0].name.startswith(STAGE_PREFIX)
    assert info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError)
    assert report.left_new == [staged[0].name]
    assert report.written == [] and report.removed == [] and report.rolled_back == []
    import traceback
    assert staged[0].name in "".join(traceback.format_exception(info.value))
    expected = FOREIGN if foreign else files.files[".nojekyll"]
    assert snapshot(out) == {staged[0].name: expected}


@pytest.mark.parametrize("failure", ["oserror", "uncertain"])
@pytest.mark.parametrize("foreign", [False, True])
def test_interrupt_in_stage_failure_handler_keeps_and_names_the_unregistered_stage(tmp, monkeypatch, failure, foreign):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_write, real_seen = outdir.write_text_file, outdir._seen
    staged: list[Path] = []
    original = OSError(28, "write failed") if failure == "oserror" else outdir._Uncertain("observation failed")
    interruption = KeyboardInterrupt()
    fired: list[bool] = []

    def write(path, text, *args, **kwargs):
        result = real_write(path, text, *args, **kwargs)
        staged.append(Path(path))
        if foreign:
            swap_inode(staged[0], FOREIGN)
        if failure == "oserror":
            raise original
        return result

    def seen(path):
        if staged and Path(path) == staged[0]:
            raise original
        return real_seen(path)

    def trace(frame, event, arg):
        if (
            event == "line"
            and frame.f_code is outdir._Writer._prepare_stage.__code__
            and frame.f_locals.get("exc") is original
            and (failure == "oserror" or staged[0].name in frame.f_locals["self"]._stage_left)
        ):
            fired.append(True)
            raise interruption
        return trace

    monkeypatch.setattr(outdir, "write_text_file", write)
    monkeypatch.setattr(outdir, "_seen", seen)
    previous_trace = sys.gettrace()
    try:
        sys.settrace(trace)
        with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
            outdir.write_site(out, files, state)
    finally:
        sys.settrace(previous_trace)
    monkeypatch.undo()
    assert fired == [True]
    assert info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError)
    assert report.left_new == [staged[0].name]
    assert report.written == [] and report.removed == [] and report.rolled_back == []
    expected = FOREIGN if foreign else files.files[".nojekyll"]
    assert snapshot(out) == {staged[0].name: expected}


@pytest.mark.parametrize("failure", ["changed", "uncertain", "interrupt"])
def test_stage_failure_preserves_rollback_accounting_when_cleanup_is_interrupted(tmp, monkeypatch, failure):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_write, real_seen, real_unlink = outdir.write_text_file, outdir._seen, os.unlink
    stages: list[Path] = []
    interrupted: list[str] = []
    original = outdir._Uncertain("stage observation failed")
    preparation_interrupt = KeyboardInterrupt()
    cleanup_interrupt = KeyboardInterrupt()

    def write(path, text, *args, **kwargs):
        result = real_write(path, text, *args, **kwargs)
        stages.append(Path(path))
        if len(stages) == 3 and failure == "changed":
            swap_inode(stages[-1], FOREIGN)
        if len(stages) == 3 and failure == "interrupt":
            raise preparation_interrupt
        return result

    def seen(path):
        if len(stages) == 3 and Path(path) == stages[-1] and failure == "uncertain":
            raise original
        return real_seen(path)

    def unlink(path, *args, **kwargs):
        if Path(path) == out / "how.html" and not interrupted:
            interrupted.append("how.html")
            raise cleanup_interrupt
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(outdir, "write_text_file", write)
    monkeypatch.setattr(outdir, "_seen", seen)
    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert interrupted == ["how.html"]
    if failure == "interrupt":
        assert info.value is preparation_interrupt
        report = info.value.__cause__
        assert isinstance(report, outdir.WriteError)
        assert "interrupted while preparing" in str(report)
    elif failure == "uncertain":
        assert info.value is cleanup_interrupt
        report = info.value.__cause__
        assert isinstance(report, outdir.WriteError)
        assert report.__cause__ is original
    else:
        assert info.value is cleanup_interrupt
        report = info.value.__cause__
        assert isinstance(report, outdir.WriteError)
        assert "does not hold the bytes" in str(report)
    assert report.name == "index.html"
    assert report.written == [] and report.removed == []
    assert report.rolled_back == [".nojekyll"]
    assert set(report.left_new) == {"how.html", stages[-1].name}
    assert len(report.left_new) == 2
    stage_bytes = FOREIGN if failure == "changed" else files.files["index.html"]
    assert snapshot(out) == {"how.html": files.files["how.html"], stages[-1].name: stage_bytes}


def test_interrupted_registered_stage_cleanup_keeps_and_names_the_stage(tmp, monkeypatch):
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    real_unlink = os.unlink
    original = OSError(28, "No space left on device")
    interrupted: list[Path] = []
    interruption = KeyboardInterrupt()

    def replace(src, dst, *args, **kwargs):
        if Path(dst).name == "index.html":
            raise original
        return REAL_REPLACE(src, dst, *args, **kwargs)

    def unlink(path, *args, **kwargs):
        if Path(path).name.startswith(STAGE_PREFIX) and not interrupted:
            interrupted.append(Path(path))
            raise interruption
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises((KeyboardInterrupt, outdir.WriteError)) as info:
        outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert len(interrupted) == 1 and info.value is interruption
    report = info.value.__cause__
    assert isinstance(report, outdir.WriteError) and report.__cause__ is original
    assert report.left_new == [interrupted[0].name]
    assert report.rolled_back == [".nojekyll", "how.html"]
    assert report.written == [] and report.removed == []
    assert snapshot(out) == {interrupted[0].name: files.files["index.html"]}


def test_the_final_replace_follows_the_checks_of_the_staged_file(tmp, monkeypatch):
    """Every final replace is preceded by a staging file of this run, in the Out_Folder."""
    out = tmp / "out"
    out.mkdir()
    files = site(1)
    state = prepare(out, files)
    finals: list[tuple[str, str]] = []

    def hook(src: Path, dst: Path) -> None:
        if dst.name in files.files:
            finals.append((src.name, dst.name))
            assert src.parent == dst.parent and src.name.startswith(STAGE_PREFIX)

    intercept_replace(monkeypatch, hook)
    outdir.write_site(out, files, state)
    monkeypatch.undo()
    assert [dst for _src, dst in finals] == sorted(n for n in files.files if n != MANIFEST) + [MANIFEST]
    assert no_staging_left(out)


# ---------------------------------------------------------------------------
# The observation of one path (``outdir._observe``)
# ---------------------------------------------------------------------------


def test_an_absent_path_is_absent_and_a_regular_file_has_identity_size_and_digest(tmp):
    import hashlib

    assert outdir._observe(tmp / "none.txt") == (outdir.ABSENT, None)
    target = tmp / "a.txt"
    target.write_bytes(b"hello\n")
    seen, data = outdir._observe(target, keep=True)
    st = os.lstat(target)
    assert seen == outdir.Seen(True, (st.st_dev, st.st_ino), 6, hashlib.sha256(b"hello\n").hexdigest())
    assert data == b"hello\n" and seen.identity[0] and seen.identity[1]
    empty = tmp / "empty"
    empty.write_bytes(b"")
    assert outdir._observe(empty)[0].size == 0 and outdir._observe(empty)[0].present


def test_the_observation_tells_a_new_inode_and_an_edit_in_place_from_the_same_file(tmp):
    target = tmp / "a.txt"
    target.write_bytes(b"same bytes\n")
    first = outdir._observe(target)[0]
    assert outdir._observe(target)[0] == first  # reading changes nothing
    swap_inode(target)  # the same bytes in a new inode
    second = outdir._observe(target)[0]
    assert second != first and second.digest == first.digest and second.size == first.size
    edit_in_place(target)  # the same inode, the same length, the same times
    third = outdir._observe(target)[0]
    assert third.identity == second.identity and third.size == second.size and third != second


def test_the_observation_leaves_no_open_handle_behind(tmp):
    target = tmp / "a.txt"
    target.write_bytes(b"x" * 100_000)
    for _ in range(50):
        outdir._observe(target)
    os.unlink(target)  # a handle that was left open would block the delete on Windows
    assert not target.exists()
    target.write_bytes(b"y")
    swap_inode(target, b"z")  # and the replace
    assert target.read_bytes() == b"z"


def test_a_directory_is_not_observed_as_a_file(tmp):
    folder = tmp / "folder"
    folder.mkdir()
    with pytest.raises(outdir._Uncertain):
        outdir._observe(folder)


def test_a_link_or_junction_is_never_read_through(tmp, monkeypatch):
    real = tmp / "real"
    real.mkdir()
    (real / "secret.txt").write_bytes(b"outside the Out_Folder\n")
    link = tmp / "link"
    if not make_link(link, real):
        pytest.skip("the OS refused to make a symbolic link or junction")
    opened: list[Path] = []
    original = outdir._open_nofollow
    monkeypatch.setattr(outdir, "_open_nofollow", lambda path: opened.append(Path(path)) or original(path))
    with pytest.raises(outdir._Uncertain):
        outdir._observe(link)
    assert opened == []  # refused by its attributes before the object was opened
    remove_link(link)


def test_an_object_that_changes_identity_between_the_path_and_the_open_is_refused(tmp, monkeypatch):
    target = tmp / "a.txt"
    target.write_bytes(b"first\n")
    original = outdir._open_nofollow

    def swapped(path):
        swap_inode(Path(path), b"second\n")  # the path names another inode when it is opened
        return original(path)

    monkeypatch.setattr(outdir, "_open_nofollow", swapped)
    with pytest.raises(outdir._Uncertain):
        outdir._observe(target)


def test_a_same_length_edit_while_the_bytes_are_read_is_refused(tmp, monkeypatch):
    target = tmp / "a.txt"
    target.write_bytes(b"a" * 300_000)
    original = outdir._open_nofollow

    class Editing:
        """Reads like the real handle, but edits the file after the first chunk."""

        def __init__(self, handle):
            self.handle, self.reads = handle, 0

        def __enter__(self):
            self.handle.__enter__()
            return self

        def __exit__(self, *exc):
            return self.handle.__exit__(*exc)

        def fileno(self):
            return self.handle.fileno()

        def seek(self, offset):
            return self.handle.seek(offset)

        def read(self, n):
            data = self.handle.read(n)
            self.reads += 1
            if self.reads == 1:
                with open(target, "r+b") as other:
                    other.write(b"b")
            return data

    monkeypatch.setattr(outdir, "_open_nofollow", lambda path: Editing(original(path)))
    with pytest.raises(outdir._Uncertain):
        outdir._observe(target)


@pytest.mark.skipif(sys.platform == "win32", reason="a FIFO needs a POSIX file system")
def test_a_fifo_is_refused_without_blocking(tmp):
    fifo = tmp / "pipe"
    os.mkfifo(fifo)
    with pytest.raises(outdir._Uncertain):
        outdir._observe(fifo)


def test_a_file_that_cannot_be_opened_is_uncertain_not_absent(tmp, monkeypatch):
    target = tmp / "a.txt"
    target.write_bytes(b"x")

    def refuse(path):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(outdir, "_open_nofollow", refuse)
    with pytest.raises(outdir._Uncertain):
        outdir._observe(target)


def test_the_nofollow_open_hands_over_a_descriptor_that_owns_the_file(tmp):
    target = tmp / "a.txt"
    target.write_bytes(b"abc")
    handle = outdir._open_nofollow(target)
    try:
        assert handle.read() == b"abc" and handle.mode == "rb"
        st = os.fstat(handle.fileno())
        assert (st.st_dev, st.st_ino) == (os.lstat(target).st_dev, os.lstat(target).st_ino)
        assert not os.get_inheritable(handle.fileno())
    finally:
        handle.close()
    with pytest.raises(ValueError):
        handle.read()
    os.unlink(target)


# ---------------------------------------------------------------------------
# Property 11
# ---------------------------------------------------------------------------

SITE_NAMES_POOL = ("index.html", "how.html", "rr.css", ".nojekyll", "map-1.html", "map-2.html", "map-3.html",
                   "guard-1.html", "guard-2.html")
OTHER_NAMES = ("README.md", "notes.txt", "data.bin", ".hidden", "map-9.html", "harden-1.html", "spot.html",
               "tmp.tmp")
foreign_bytes = st.binary(max_size=24).map(lambda b: b"FOREIGN:" + b)


class OutputFolderMachine(RuleBasedStateMachine):
    """Builds into one temp folder, with foreign files, hostile manifests and links in the way.

    The oracle is independent of ``outdir``: it keeps its own model of which names are foreign,
    which are listed by the manifest on disk, and whether a build must refuse.
    """

    @initialize()
    def start(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="rr-prop11-"))
        assert "onedrive" not in str(self.tmp).lower()
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.outside = self.tmp / "outside"
        self.outside.mkdir()
        (self.outside / "README.md").write_bytes(SENTINEL)  # a tracked file outside the Out_Folder
        self.tree = self.tmp / "work"
        (self.tree / ".git").mkdir(parents=True)
        (self.tree / "src").mkdir()
        (self.tree / "src" / "app.py").write_bytes(SENTINEL)
        self.foreign: dict[str, bytes] = {}
        self.listed: frozenset[str] = frozenset()  # the names of the manifest on disk
        self.hostile = False
        self.saved_manifest: bytes | None = None
        self.link_name: str | None = None
        self.last_site: SiteFiles | None = None

    def teardown(self) -> None:
        remove_tree(self.tmp)

    # -- helpers ----------------------------------------------------------

    def _outside_state(self):
        return snapshot(self.outside), snapshot(self.tree)

    def _try(self, files: SiteFiles) -> Exception | None:
        try:
            publish(self.out, files)
        except InputError as exc:
            return exc
        return None

    # -- rules ------------------------------------------------------------

    @rule(drills=st.integers(1, 3), guards=st.integers(0, 2))
    def build_site(self, drills: int, guards: int) -> None:
        files = site(drills, guards)
        names = set(files.files)
        collision = (names & set(self.foreign)) - set(self.listed)
        stale = set(self.listed) - names
        must_refuse = bool(collision) or self.hostile or (
            self.link_name is not None and (self.link_name in names or self.link_name in stale)
        )
        before = snapshot(self.out)
        outside_before = self._outside_state()
        exc = self._try(files)
        assert self._outside_state() == outside_before  # nothing outside the Out_Folder changes
        if must_refuse:
            assert isinstance(exc, InputError), "the build should have been refused"
            assert snapshot(self.out) == before  # refusal leaves every file as it was
            return
        assert exc is None, exc
        expected = dict(self.foreign)
        expected.update(files.files)
        if self.link_name is not None:  # a link at an unused name is a foreign entry that stays
            expected[self.link_name] = before.get(self.link_name)
        assert snapshot(self.out) == expected
        manifest = json.loads(files.files[MANIFEST])
        assert sorted(f["name"] for f in manifest["files"]) == sorted(n for n in names if n != MANIFEST)
        self.listed = frozenset(n for n in names if n != MANIFEST)
        self.last_site = files
        # a second identical build changes no byte
        again = snapshot(self.out)
        assert self._try(files) is None and snapshot(self.out) == again
        extras = set(self.foreign) | ({self.link_name} if self.link_name else set())
        assert sorted(outdir.compare_site(self.out, files)) == sorted(f"extra: {n}" for n in extras)

    @rule(name=st.sampled_from(OTHER_NAMES + SITE_NAMES_POOL), data=foreign_bytes)
    def add_foreign(self, name: str, data: bytes) -> None:
        if name in self.listed or name == self.link_name or self.hostile:
            return  # a managed file is not foreign; leave hostile states alone
        (self.out / name).write_bytes(data)
        self.foreign[name] = data

    @rule(drills=st.integers(1, 3), guards=st.integers(0, 2), data=st.data())
    def plant_a_foreign_file_with_a_name_of_the_next_site(self, drills: int, guards: int, data) -> None:
        """A foreign file in the way of a Site name that no manifest lists."""
        if self.hostile or self.link_name is not None:
            return
        free = sorted(n for n in site(drills, guards).files if n != MANIFEST and n not in self.listed
                      and n not in self.foreign)
        if not free:
            return
        name = data.draw(st.sampled_from(free))
        payload = data.draw(foreign_bytes)
        (self.out / name).write_bytes(payload)
        self.foreign[name] = payload

    @rule(data=st.data())
    def remove_foreign(self, data) -> None:
        if not self.foreign:
            return
        name = data.draw(st.sampled_from(sorted(self.foreign)))
        (self.out / name).unlink()
        del self.foreign[name]

    @rule(name=st.sampled_from(HOSTILE_NAMES))
    def plant_hostile_manifest(self, name: str) -> None:
        if self.hostile or self.link_name is not None:
            return
        manifest = self.out / MANIFEST
        self.saved_manifest = manifest.read_bytes() if manifest.exists() else None
        manifest.write_bytes(_manifest(sorted(self.listed) + [name]))
        self.hostile = True

    @rule()
    def repair_manifest(self) -> None:
        if not self.hostile:
            return
        manifest = self.out / MANIFEST
        if self.saved_manifest is None:
            manifest.unlink()
        else:
            manifest.write_bytes(self.saved_manifest)
        self.hostile = False

    @rule()
    def swap_a_listed_file_for_a_link(self) -> None:
        if self.hostile or self.link_name is not None or "map-1.html" not in self.listed:
            return
        link = self.out / "map-1.html"
        if not link.is_file():
            return  # the file was removed with an earlier link; nothing to swap
        saved = link.read_bytes()
        link.unlink()
        if not make_link(link, self.outside):
            link.write_bytes(saved)  # the OS refused: put the file back
            return
        self.link_name = "map-1.html"

    @rule()
    def remove_the_link(self) -> None:
        if self.link_name is None:
            return
        remove_link(self.out / self.link_name)
        self.link_name = None
        # the listed file is gone; the next build writes it again (or removes it from the listing)

    @rule(sub=st.sampled_from(["src", "src/deeper", ".git/x", "other", "."]))
    def build_into_the_working_tree_but_not_docs(self, sub: str) -> None:
        target = self.tree if sub == "." else self.tree / sub
        before = snapshot(self.tree)
        with pytest.raises(InputError):
            publish(target, site(1))
        assert snapshot(self.tree) == before

    @rule()
    def build_into_docs_of_the_working_tree(self) -> None:
        docs = self.tree / "docs"
        publish(docs, site(1))
        assert snapshot(docs) == as_bytes(site(1))
        remove_tree(docs)

    @rule()
    def check_agrees_with_the_folder(self) -> None:
        if self.last_site is None or self.hostile:
            return
        files = self.last_site
        actual = snapshot(self.out)
        equal = actual == as_bytes(files)
        diffs = outdir.compare_site(self.out, files)
        assert (diffs == []) == equal

    @invariant()
    def outside_files_and_foreign_files_are_intact(self) -> None:
        if not hasattr(self, "tmp"):
            return
        assert (self.outside / "README.md").read_bytes() == SENTINEL
        for name, data in self.foreign.items():
            assert (self.out / name).read_bytes() == data
        assert not [p for p in self.out.iterdir() if p.name.endswith(".tmp") and p.name != "tmp.tmp"]


OutputFolderMachine.TestCase.settings = settings(
    max_examples=100, deadline=None, stateful_step_count=12
)
# Feature: report, Property 11: The output folder rules hold for any sequence of builds
TestOutputFolderRules = OutputFolderMachine.TestCase
