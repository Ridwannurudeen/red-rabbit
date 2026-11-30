"""Regressions for bounded proposed-diff reads and complete spot inputs."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from _report_g3 import fake_blob, spot_drill_dict, write_rabbit_folder
from _report_support import drill_record_bytes, temp_folder
from redrabbit.inputs import InputError
from redrabbit.report import cli, outdir
from redrabbit.report.hardenread import HoleView
from redrabbit.report.sources import OUTSIDE

DIFF = b"+inside\n"


@pytest.fixture
def tmp():
    with temp_folder("rr-g3-cli-") as path:
        yield path


def diff_fixture(tmp, data=DIFF):
    record = tmp / "records" / "harden-record.json"
    target = record.parent / "one" / "two" / "proposed.diff"
    target.parent.mkdir(parents=True)
    target.write_bytes(data)
    hole = HoleView("AC-1", 1, True, "CLOSED", None, "", (), "one/two/proposed.diff",
                    hashlib.sha256(data).hexdigest(), ())
    return record, target, hole


def changed_stat(st, **changes):
    fields = {name: getattr(st, name) for name in dir(st) if name.startswith("st_")}
    fields.update(changes)
    return SimpleNamespace(**fields)


class ReadSpy:
    def __init__(self, handle, reads, before_read=None):
        self.handle = handle
        self.reads = reads
        self.before_read = before_read

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.handle.close()

    def fileno(self):
        return self.handle.fileno()

    def read(self, size=-1):
        assert 0 < size <= cli.DIFF_MAX_BYTES + 1, "the diff read must be bounded"
        self.reads.append(size)
        if self.before_read is not None:
            self.before_read()
            self.before_read = None
        return self.handle.read(size)


@pytest.mark.parametrize("data", [b"", DIFF, "+caf\u00e9\r\n".encode("utf-8")])
def test_a_matching_nested_regular_diff_is_read_without_following_the_leaf(tmp, monkeypatch, data):
    record, target, hole = diff_fixture(tmp, data)
    opened = []
    reads = []
    real_open = outdir._open_nofollow

    def open_diff(path):
        opened.append(path)
        return ReadSpy(real_open(path), reads)

    monkeypatch.setattr(outdir, "_open_nofollow", open_diff)
    assert cli._diff_beside(record, hole) == data.decode("utf-8")
    assert opened == [target]
    assert reads and all(0 < size <= cli.DIFF_MAX_BYTES + 1 for size in reads)


@pytest.mark.parametrize("relative", [
    "one/C:/proposed.diff", "one/proposed.diff:stream", "one/bad\nname.diff",
    "one/bad\rname.diff", "one/bad\tname.diff", "one/bad\x7fname.diff", "one/bad\x85name.diff",
    "../outside.diff", "/outside.diff", "one\\proposed.diff",
])
def test_an_unsafe_diff_path_is_refused_before_any_filesystem_probe(tmp, monkeypatch, relative):
    record, _target, hole = diff_fixture(tmp)

    def refuse(*args, **kwargs):
        raise AssertionError("an unsafe path reached the filesystem")

    monkeypatch.setattr(Path, "resolve", refuse)
    monkeypatch.setattr(os, "lstat", refuse)
    assert cli._diff_beside(record, replace(hole, diff_path=relative)) is None


@pytest.mark.parametrize("part", ["folder", "one", "two", "leaf"])
@pytest.mark.parametrize("kind", ["reparse", "symlink"])
def test_every_diff_path_component_rejects_links_and_reparse_attributes(tmp, monkeypatch, part, kind):
    record, target, hole = diff_fixture(tmp)
    marked = {"folder": record.parent, "one": target.parent.parent, "two": target.parent, "leaf": target}[part]
    real_lstat = os.lstat

    def lstat(path, *args, **kwargs):
        seen = real_lstat(path, *args, **kwargs)
        if Path(path) != marked:
            return seen
        if kind == "reparse":
            return changed_stat(seen, st_file_attributes=getattr(seen, "st_file_attributes", 0) | outdir.REPARSE_POINT)
        return changed_stat(seen, st_mode=stat.S_IFLNK | 0o777)

    def refuse_open(path):
        raise AssertionError("a linked diff component reached the open")

    monkeypatch.setattr(os, "lstat", lstat)
    monkeypatch.setattr(outdir, "_open_nofollow", refuse_open)
    assert cli._diff_beside(record, hole) is None


@pytest.mark.parametrize("kind", ["fifo", "directory", "symlink", "reparse"])
def test_the_opened_diff_object_is_checked_before_reading_any_bytes(tmp, monkeypatch, kind):
    record, _target, hole = diff_fixture(tmp)
    real_open, real_fstat = outdir._open_nofollow, os.fstat
    reads = []

    def open_diff(path):
        return ReadSpy(real_open(path), reads)

    def fstat(fd):
        seen = real_fstat(fd)
        if kind == "reparse":
            return changed_stat(seen, st_file_attributes=getattr(seen, "st_file_attributes", 0) | outdir.REPARSE_POINT)
        mode = {"fifo": stat.S_IFIFO, "directory": stat.S_IFDIR, "symlink": stat.S_IFLNK}[kind]
        return changed_stat(seen, st_mode=mode | 0o600)

    monkeypatch.setattr(outdir, "_open_nofollow", open_diff)
    monkeypatch.setattr(os, "fstat", fstat)
    assert cli._diff_beside(record, hole) is None
    assert reads == []


def test_a_different_opened_file_with_matching_bytes_is_refused_before_read(tmp, monkeypatch):
    record, target, hole = diff_fixture(tmp)
    other = tmp / "other.diff"
    other.write_bytes(DIFF)
    assert os.stat(other).st_ino != os.stat(target).st_ino
    reads = []
    monkeypatch.setattr(outdir, "_open_nofollow", lambda path: ReadSpy(open(other, "rb"), reads))
    assert cli._diff_beside(record, hole) is None
    assert reads == []


@pytest.mark.parametrize("when", ["open", "read"])
@pytest.mark.parametrize("change", ["identity", "reparse"])
def test_an_intermediate_folder_changed_while_opening_or_reading_refuses_the_diff(tmp, monkeypatch, when, change):
    record, target, hole = diff_fixture(tmp)
    real_open, real_lstat = outdir._open_nofollow, os.lstat
    changed = False
    reads = []

    def alter():
        nonlocal changed
        changed = True

    def open_diff(path):
        handle = real_open(path)
        if when == "open":
            alter()
        return ReadSpy(handle, reads, alter if when == "read" else None)

    def lstat(path, *args, **kwargs):
        seen = real_lstat(path, *args, **kwargs)
        if Path(path) != target.parent or not changed:
            return seen
        if change == "reparse":
            return changed_stat(seen, st_file_attributes=getattr(seen, "st_file_attributes", 0) | outdir.REPARSE_POINT)
        return changed_stat(seen, st_ino=seen.st_ino + 1)

    monkeypatch.setattr(outdir, "_open_nofollow", open_diff)
    monkeypatch.setattr(os, "lstat", lstat)
    assert cli._diff_beside(record, hole) is None
    assert not reads if when == "open" else reads


def test_growth_after_the_size_check_is_read_with_a_hard_bound_and_refused(tmp, monkeypatch):
    record, target, hole = diff_fixture(tmp)
    larger = b"+" * 32
    hole = replace(hole, diff_sha256=hashlib.sha256(larger).hexdigest())
    monkeypatch.setattr(cli, "DIFF_MAX_BYTES", 10)
    real_open, real_read_bytes = outdir._open_nofollow, Path.read_bytes
    reads = []

    def grow():
        target.write_bytes(larger)

    def open_diff(path):
        return ReadSpy(real_open(path), reads, grow)

    def read_bytes(path):
        if path == target:
            grow()
        return real_read_bytes(path)

    monkeypatch.setattr(outdir, "_open_nofollow", open_diff)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert cli._diff_beside(record, hole) is None
    assert reads == [cli.DIFF_MAX_BYTES + 1]


@pytest.mark.parametrize("size, expected", [(10, True), (11, False)])
def test_the_diff_byte_limit_is_inclusive(tmp, monkeypatch, size, expected):
    data = b"+" * size
    record, _target, hole = diff_fixture(tmp, data)
    monkeypatch.setattr(cli, "DIFF_MAX_BYTES", 10)
    assert cli._diff_beside(record, hole) == (data.decode("utf-8") if expected else None)


@pytest.mark.parametrize("change", ["missing", "directory", "digest", "utf8"])
def test_unreadable_or_unmatched_diff_bytes_are_not_shown(tmp, change):
    data = b"\xff" if change == "utf8" else DIFF
    record, target, hole = diff_fixture(tmp, data)
    if change == "missing":
        target.unlink()
    elif change == "directory":
        target.unlink()
        target.mkdir()
    elif change == "digest":
        hole = replace(hole, diff_sha256="0" * 64)
    assert cli._diff_beside(record, hole) is None


@pytest.fixture
def spot_inputs(tmp, monkeypatch):
    data = spot_drill_dict()
    record = tmp / "drill-record.json"
    record.write_bytes(drill_record_bytes(data))
    rabbits = write_rabbit_folder(tmp / "rabbits", data)
    repo = tmp / "repo"
    repo.mkdir()
    calls = []

    def reader(repo_path, commit):
        def read_blob(path):
            calls.append((repo_path, commit, path))
            return fake_blob(path)
        return read_blob

    monkeypatch.setattr(cli.gitblob, "BlobReader", reader)
    return record, rabbits, repo, data, calls


def test_a_complete_rabbit_folder_builds_each_verified_round(spot_inputs):
    record, rabbits, repo, _data, calls = spot_inputs
    result = cli._load_spot(str(record), str(rabbits), str(repo), (cli._load_drill(str(record), 1)[0],))
    assert result.drill_n == 1
    assert [rnd.rabbit_id for rnd in result.rounds] == ["r1", "r2"]
    assert len(calls) == 2


@pytest.mark.parametrize("kept", [(), ("r1",), ("r2",)])
def test_every_code_rabbit_requires_a_verified_manifest_diff_before_any_blob_read(tmp, capsys, spot_inputs, kept):
    record, rabbits, repo, _data, calls = spot_inputs
    manifest = rabbits / "rabbits.json"
    entries = json.loads(manifest.read_text(encoding="utf-8"))["rabbits"]
    for entry in entries:
        if entry["diff"][:-5] not in kept:
            (rabbits / entry["diff"]).unlink()
    manifest.write_text(json.dumps({"rabbits": [e for e in entries if e["diff"][:-5] in kept]}), encoding="utf-8")
    out = tmp / "site"
    code = cli.main(["--out", str(out), "--drill", str(record), "--spot", str(record),
                     "--rabbits", str(rabbits), "--repo", str(repo)])
    captured = capsys.readouterr()
    assert code == 2, captured.err
    assert "--rabbits" in captured.err
    assert not out.exists() and captured.out == "" and calls == []


@pytest.mark.parametrize("different_patch", [False, True])
def test_duplicate_record_rabbit_ids_are_explicitly_refused_before_rounds(tmp, capsys, spot_inputs, different_patch):
    record, rabbits, repo, data, calls = spot_inputs
    repeated = dict(data["rabbits"][0])
    if different_patch:
        repeated["patch"] = repeated["patch"].replace("return a - 2", "return a * 2")
    data["rabbits"].append(repeated)
    record.write_bytes(drill_record_bytes(data))
    (rabbits / "r1.diff").write_bytes(repeated["patch"].encode("utf-8"))
    out = tmp / "site"
    code = cli.main(["--out", str(out), "--drill", str(record), "--spot", str(record),
                     "--rabbits", str(rabbits), "--repo", str(repo)])
    captured = capsys.readouterr()
    assert code == 2, captured.err
    assert "--spot" in captured.err and "r1" in captured.err and "duplicate" in captured.err.lower()
    assert not out.exists() and captured.out == "" and calls == []


def test_a_present_diff_must_still_match_the_record(spot_inputs):
    record, rabbits, repo, _data, calls = spot_inputs
    (rabbits / "r2.diff").write_bytes(b"+different\n")
    with pytest.raises(InputError, match="diff of rabbit 'r2' differs"):
        cli._load_spot(str(record), str(rabbits), str(repo), (cli._load_drill(str(record), 1)[0],))
    assert calls == []


@pytest.mark.parametrize("inside", [False, True])
def test_spot_rebuild_metadata_uses_output_root_relative_paths_or_private_placeholders(
    tmp, capsys, monkeypatch, spot_inputs, inside
):
    record, rabbits, repo, _data, _calls = spot_inputs
    (repo / ".git").mkdir()
    if inside:
        moved_record = repo / "records with 'quotes'" / record.name
        moved_record.parent.mkdir()
        record.rename(moved_record)
        record = moved_record
        moved_rabbits = repo / "rabbits with 'quotes'"
        rabbits.rename(moved_rabbits)
        rabbits = moved_rabbits
    captured_paths = []
    real_build = cli.build.build_site

    def build_spy(plan, **kwargs):
        captured_paths.append(kwargs["spot_paths"])
        return real_build(plan, **kwargs)

    monkeypatch.setattr(cli.build, "build_site", build_spy)
    code = cli.main(["--out", str(repo / "docs"), "--drill", str(record), "--spot", str(record),
                     "--rabbits", str(rabbits), "--repo", str(repo)])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    expected = ("records with 'quotes'/drill-record.json", "rabbits with 'quotes'", ".") if inside else (OUTSIDE, OUTSIDE, ".")
    assert captured_paths == [expected]
    page = (repo / "docs" / "how.html").read_text(encoding="utf-8")
    assert str(tmp) not in page
