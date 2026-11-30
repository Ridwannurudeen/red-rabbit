"""Repository-layout regressions for bounded report object reads."""

from __future__ import annotations

import hashlib
import os
import stat
import struct
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from _report_g3 import OPS_PATH, ops_text, spot_drill_dict, write_rabbit_folder
from _report_support import (drill_record_bytes, git_has_incremental_midx, git_has_reftable, make_repo,
                             run_git, temp_folder)
from redrabbit import _guard
from redrabbit.report import cli, gitblob
from test_report_g3_include_fixes import _trusted_read, _trusted_reads


@pytest.fixture
def tmp():
    with temp_folder("rr-g3-layout-") as path:
        yield path


def _directory_link(path, target):
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(path), str(target)],
                       check=True, capture_output=True, text=True)
    else:
        path.symlink_to(target, target_is_directory=True)


def _redirected(tmp, kind):
    text = ops_text().replace("return a + ", "return PRIVATE_VICTIM_CODE + ")
    victim = make_repo(tmp / "victim", {OPS_PATH: text})
    hostile = tmp / "hostile"
    hostile.mkdir()
    marker = hostile / ".git"
    if kind.startswith("gitfile"):
        target = str(victim.path / ".git") if kind == "gitfile-absolute" else os.path.relpath(victim.path / ".git", hostile)
        marker.write_text("gitdir: " + target + "\n", encoding="utf-8", newline="\n")
    elif kind == "git-dir-link":
        _directory_link(marker, victim.path / ".git")
    else:
        marker.mkdir()
        (marker / "HEAD").write_text(victim.base_commit + "\n", encoding="ascii")
        (marker / "refs").mkdir()
        if kind == "objects-link":
            _directory_link(marker / "objects", victim.path / ".git/objects")
        else:
            (marker / "objects/info").mkdir(parents=True)
            if kind == "commondir":
                (marker / "commondir").write_text(str(victim.path / ".git") + "\n", encoding="utf-8")
            else:
                ending = {"alternates-lf": "\n", "alternates-crlf": "\r\n", "alternates-no-lf": ""}[kind]
                (marker / "objects/info/alternates").write_bytes(
                    (str(victim.path / ".git/objects") + ending).encode("utf-8"))
    return hostile, victim


@pytest.mark.parametrize("kind", [
    "gitfile-absolute", "gitfile-relative", "commondir", "alternates-lf",
    "alternates-crlf", "alternates-no-lf", "git-dir-link", "objects-link",
])
def test_redirected_object_stores_are_refused_before_git_starts(tmp, monkeypatch, kind):
    hostile, victim = _redirected(tmp, kind)
    calls = []
    actual = subprocess.Popen

    def observed(*args, **kwargs):
        calls.append(args)
        return actual(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observed)
    done = _guard.run_git(["cat-file", "-t", victim.base_commit], str(hostile),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 128 and done.stdout == ""
    assert gitblob.read_blob(hostile, victim.base_commit, OPS_PATH) is None
    assert calls == []


@pytest.mark.parametrize("kind", ["gitfile-absolute", "commondir", "alternates-lf", "git-dir-link", "objects-link"])
def test_hostile_repository_cannot_publish_another_repository_on_spot(tmp, capsys, kind):
    hostile, victim = _redirected(tmp, kind)
    site = make_repo(tmp / "site")
    record = spot_drill_dict(victim.base_commit)
    drill = site.path / "drill.json"
    drill.write_bytes(drill_record_bytes(record))
    rabbits = write_rabbit_folder(site.path / "rabbits", record)
    out = site.path / "docs"
    code = cli.main(["--out", str(out), "--drill", str(drill), "--spot", str(drill),
                     "--rabbits", str(rabbits), "--repo", str(hostile)])
    assert code == 2, capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("relative", ["commondir", "objects/info/alternates", "objects/info/http-alternates"])
@pytest.mark.parametrize("payload", ["", "\n", "local-path\n"])
def test_even_empty_indirection_files_are_refused_before_git(tmp, monkeypatch, relative, payload):
    repo = make_repo(tmp)
    (repo.path / ".git" / relative).write_text(payload, encoding="utf-8", newline="\n")
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git started before layout refusal"))
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 128


@pytest.mark.parametrize("relative", ["objects/info", "objects/pack", "objects/ab"])
def test_links_inside_the_object_store_are_refused(tmp, monkeypatch, relative):
    repo = make_repo(tmp)
    path = repo.path / ".git" / relative
    if path.exists():
        path.rename(path.with_name(path.name + "-original"))
    target = tmp / "outside-objects"
    target.mkdir()
    _directory_link(path, target)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git followed an object-store link"))
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 128


def _linked_worktree(tmp):
    repo = make_repo(tmp / "main", {OPS_PATH: ops_text()})
    linked = tmp / "linked"
    run_git(repo.path, "worktree", "add", "--detach", str(linked), repo.base_commit)
    admin = Path((linked / ".git").read_text(encoding="utf-8").strip().removeprefix("gitdir: "))
    return repo, linked, admin


def test_genuine_linked_worktree_remains_readable_and_pinned(tmp, monkeypatch):
    repo, linked = _linked_worktree(tmp)[:2]
    calls = _trusted_reads(monkeypatch, repo.path, linked)
    assert gitblob.read_blob(linked, repo.base_commit, OPS_PATH) == ops_text()
    assert calls
    for kwargs in calls:
        env = kwargs["env"]
        assert Path(env["GIT_OBJECT_DIRECTORY"]) == repo.path / ".git/objects"
        assert "GIT_WORK_TREE" not in env and "GIT_COMMON_DIR" not in env


@pytest.mark.parametrize("fault", [
    "backpointer", "commondir", "common-alternates", "common-http-alternates",
    "common-commondir", "admin-link", "worktrees-link", "common-objects-link",
])
def test_linked_worktree_must_round_trip_through_its_plain_common_directory(tmp, monkeypatch, fault):
    repo, linked, admin = _linked_worktree(tmp)
    if fault == "backpointer":
        (admin / "gitdir").write_text(str(repo.path / ".git") + "\n", encoding="utf-8")
    elif fault == "commondir":
        other = make_repo(tmp / "unrelated")
        (admin / "commondir").write_text(str(other.path / ".git") + "\n", encoding="utf-8")
    elif fault.startswith("common-"):
        name = {"common-alternates": "objects/info/alternates",
                "common-http-alternates": "objects/info/http-alternates",
                "common-commondir": "commondir"}.get(fault)
        if name is not None:
            (repo.path / ".git" / name).write_text("", encoding="ascii")
        else:
            path = repo.path / ".git/objects"
            moved = path.with_name("saved-objects")
            path.rename(moved)
            _directory_link(path, moved)
    else:
        path = admin if fault == "admin-link" else admin.parent
        moved = path.with_name(path.name + "-saved")
        path.rename(moved)
        _directory_link(path, moved)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git started with an invalid linked worktree"))
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(linked),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 128


def test_git_dir_path_reparse_attributes_are_rejected_without_following(tmp, monkeypatch):
    repo = make_repo(tmp)
    path = repo.path / ".git/objects"
    actual = os.lstat

    def reparse(candidate, *args, **kwargs):
        info = actual(candidate, *args, **kwargs)
        if Path(candidate) == path:
            return SimpleNamespace(st_mode=info.st_mode,
                                   st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return info

    monkeypatch.setattr(os, "lstat", reparse)
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 128


def test_delimiter_in_parent_never_enables_repository_discovery(tmp, monkeypatch):
    delimiter = ";" if os.name == "nt" else ":"
    repo = make_repo(tmp / ("split" + delimiter + "parent"))
    sub = repo.path / "sub"
    (sub / ".git").mkdir(parents=True)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git discovered the parent repository"))
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(sub),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 128


def test_bare_repository_cannot_opt_in_by_naming_itself(tmp, monkeypatch):
    source = make_repo(tmp)
    bare = tmp / "bare"
    run_git(source.path, "clone", "--bare", str(source.path), str(bare))
    (bare / ".git").write_text("gitdir: .\n", encoding="ascii")
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git read the disguised bare repository"))
    done = _guard.run_git(["cat-file", "-t", source.base_commit], str(bare),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 128


def test_empty_cwd_is_refused_before_git(tmp, monkeypatch):
    repo = make_repo(tmp)
    monkeypatch.chdir(repo.path)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git used an implicit cwd"))
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], "",
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 128


def test_empty_literal_path_is_outside_bounded_query_contract(tmp):
    repo = make_repo(tmp)
    with pytest.raises(ValueError, match="object queries"):
        _guard.run_git(["ls-tree", "-z", "--full-tree", repo.base_commit, "--", ":(literal)"],
                       str(repo.path), timeout=5, max_output_bytes=131072)


def test_normal_worktree_is_pinned_and_all_trace2_targets_are_disabled(tmp, monkeypatch):
    repo = make_repo(tmp)
    calls = []
    actual = subprocess.Popen

    def observed(*args, **kwargs):
        calls.append(kwargs["env"])
        return actual(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observed)
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 0 and done.stdout == "commit\n"
    assert len(calls) == 1
    assert not Path(calls[0]["GIT_DIR"]).is_relative_to(tmp)
    assert Path(calls[0]["GIT_OBJECT_DIRECTORY"]) == repo.path / ".git/objects"
    assert "GIT_WORK_TREE" not in calls[0] and "GIT_COMMON_DIR" not in calls[0]
    for name in ("GIT_TRACE2", "GIT_TRACE2_EVENT", "GIT_TRACE2_PERF"):
        assert calls[0][name] == "0"


def test_overlong_gitfile_is_not_accepted_after_trimming_its_prefix(tmp, monkeypatch):
    repo, linked, admin = _linked_worktree(tmp)
    marker = linked / ".git"
    original = marker.read_text(encoding="utf-8")
    marker.rename(marker.with_name(".git-original"))
    marker.write_text(original + "\n" * 70000, encoding="utf-8")
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git read a truncated gitfile"))
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(linked),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 128


def test_object_info_link_is_refused_before_inspecting_any_child(tmp, monkeypatch):
    repo = make_repo(tmp)
    info = repo.path / ".git/objects/info"
    saved = info.with_name("saved-info")
    info.rename(saved)
    _directory_link(info, saved)
    actual = os.path.lexists

    def checked(path):
        if Path(path).parent == info:
            pytest.fail("inspected a path through an object-info link")
        return actual(path)

    monkeypatch.setattr(os.path, "lexists", checked)
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 128


@pytest.mark.parametrize("alias", ["root", "ancestor"])
def test_blob_reader_cannot_resolve_away_a_repository_path_link(tmp, monkeypatch, alias):
    victim = make_repo(tmp / "victim", {OPS_PATH: "PRIVATE_VICTIM_CODE\n"})
    link = tmp / "alias"
    target = victim.path if alias == "root" else victim.path.parent
    _directory_link(link, target)
    selected = link if alias == "root" else link / victim.path.name
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git started through a repository path link"))
    assert gitblob.read_blob(selected, victim.base_commit, OPS_PATH) is None


@pytest.mark.parametrize("part", ["worktrees root", "entry", "gitdir", "commondir"])
def test_worktree_metadata_links_are_refused_before_shared_preflight_follows_them(tmp, monkeypatch, part):
    repo = make_repo(tmp)
    worktrees = repo.path / ".git/worktrees"
    target = tmp / "external-admin"
    target.mkdir()
    if part == "worktrees root":
        _directory_link(worktrees, target)
    else:
        worktrees.mkdir()
        entry = worktrees / "other"
        if part == "entry":
            _directory_link(entry, target)
        else:
            entry.mkdir()
            link = entry / part
            _directory_link(link, target)
    actual = os.listdir

    def checked(path):
        if Path(path) == worktrees and part == "worktrees root":
            pytest.fail("shared preflight followed a worktrees-root link")
        return actual(path)

    monkeypatch.setattr(os, "listdir", checked)
    _trusted_read(monkeypatch, repo.path, repo.base_commit, repo.path / ".git")
    if part == "worktrees root":
        monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git started with linked worktree metadata"))
        done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path), timeout=5)
        assert isinstance(done, _guard.GitRefused) and "worktrees is a link out of the git dir" in done.stderr, done


@pytest.mark.parametrize("kind", ["loose object", "pack index"])
def test_object_store_leaf_reparse_points_are_refused(tmp, monkeypatch, kind):
    repo = make_repo(tmp)
    if kind == "loose object":
        oid = run_git(repo.path, "rev-parse", f"{repo.base_commit}:README.md").stdout.strip()
        leaf = repo.path / ".git/objects" / oid[:2] / oid[2:]
    else:
        leaf = repo.path / ".git/objects/pack" / ("pack-" + "a" * 40 + ".idx")
        leaf.write_bytes(b"index")
    actual = os.lstat

    def reparse(candidate, *args, **kwargs):
        info = actual(candidate, *args, **kwargs)
        if Path(candidate) == leaf:
            return SimpleNamespace(st_mode=info.st_mode,
                                   st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return info

    monkeypatch.setattr(os, "lstat", reparse)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git opened an object-store reparse leaf"))
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode == 128


def _pack_objects(index):
    """Every ``(oid bytes, offset)`` pair of a small version-2 pack index, in index order."""
    data = index.read_bytes()
    assert data[:8] == b"\xfftOc\x00\x00\x00\x02"
    count = struct.unpack(">256I", data[8:1032])[255]
    names = data[1032:1032 + 20 * count]
    offsets = data[1032 + 24 * count:1032 + 28 * count]
    return [(names[20 * i:20 * i + 20], struct.unpack(">I", offsets[4 * i:4 * i + 4])[0]) for i in range(count)]


def _multi_pack_index(pack_name, objects):
    """A version-1 SHA-1 multi-pack-index whose one pack is ``pack_name``, indexing ``objects``."""
    names = pack_name.encode("utf-8") + b"\0"
    names += b"\0" * (-len(names) % 4)
    chunks = [(b"PNAM", names),
              (b"OIDF", b"".join(struct.pack(">I", sum(1 for oid, _ in objects if oid[0] <= i)) for i in range(256))),
              (b"OIDL", b"".join(oid for oid, _ in objects)),
              (b"OOFF", b"".join(struct.pack(">II", 0, offset) for _, offset in objects))]
    header = b"MIDX" + struct.pack(">BBBBI", 1, 1, len(chunks), 0, 1)
    at = len(header) + 12 * (len(chunks) + 1)
    table, body = b"", b""
    for name, chunk in chunks:
        table += name + struct.pack(">Q", at)
        at += len(chunk)
        body += chunk
    table += b"\0\0\0\0" + struct.pack(">Q", at)
    payload = header + table + body
    return payload + hashlib.sha1(payload).digest()


MIDX_ROUTES = ["midx-posix",
               pytest.param("midx-backslash", marks=pytest.mark.skipif(
                   os.name != "nt", reason="a backslash separates path parts only on Windows")),
               pytest.param("midx-chain", marks=pytest.mark.skipif(
                   not git_has_incremental_midx(), reason="git < 2.47 cannot read multi-pack-index.d chains")),
               "linked-worktree", "config-override"]


def _midx_escape(tmp, route):
    """A plain hostile repository whose multi-pack-index reads another repository's pack.

    Returns the working tree to query and the victim. The escape is shown live with
    the test's own git before the guarded read runs, so a refusal cannot come from a
    malformed index.
    """
    text = ops_text().replace("return a + ", "return PRIVATE_MIDX_VICTIM + ")
    victim = make_repo(tmp / "victim", {OPS_PATH: text})
    run_git(victim.path, "repack", "-a", "-d")
    index = next((victim.path / ".git/objects/pack").glob("pack-*.idx"))
    hostile = make_repo(tmp / "hostile", {"dummy.txt": "hello\n"})
    pack = hostile.path / ".git/objects/pack"
    name = os.path.relpath(index, pack).replace("\\", "/")
    if route == "midx-backslash":
        name = name.replace("/", "\\")
    data = _multi_pack_index(name, _pack_objects(index))
    if route == "midx-chain":
        chain = pack / "multi-pack-index.d"
        chain.mkdir()
        (chain / f"multi-pack-index-{data[-20:].hex()}.midx").write_bytes(data)
        (chain / "multi-pack-index-chain").write_text(data[-20:].hex() + "\n", encoding="ascii", newline="\n")
    else:
        (pack / "multi-pack-index").write_bytes(data)
    target = hostile.path
    if route == "linked-worktree":
        target = tmp / "hostile-linked"
        run_git(hostile.path, "worktree", "add", "--detach", str(target), hostile.base_commit)
    if route == "config-override":
        with (hostile.path / ".git/config").open("a", encoding="utf-8", newline="\n") as config:
            config.write("[core]\n\tmultiPackIndex = true\n\tcommitGraph = true\n[feature]\n\texperimental = true\n")
    assert run_git(target, "cat-file", "-t", victim.base_commit).stdout == "commit\n"
    assert "PRIVATE_MIDX_VICTIM" in run_git(target, "cat-file", "blob", f"{victim.base_commit}:{OPS_PATH}").stdout
    return target, victim


CAPTURE_DISABLES = ("core.multiPackIndex=false", "core.commitGraph=false", "core.warnAmbiguousRefs=false")


@pytest.mark.parametrize("route", MIDX_ROUTES)
def test_multi_pack_index_cannot_read_another_repository_pack(tmp, monkeypatch, route):
    target, victim = _midx_escape(tmp, route)
    calls = []
    actual = subprocess.Popen

    def observed(*args, **kwargs):
        calls.append(list(args[0]))
        return actual(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observed)
    done = _guard.run_git(["cat-file", "-t", victim.base_commit], str(target),
                          timeout=5, max_output_bytes=131072)
    assert done.returncode != 0 and done.stdout == ""
    tree = _guard.run_git(["ls-tree", "-z", "--full-tree", victim.base_commit, "--", ":(literal)" + OPS_PATH],
                          str(target), timeout=5, max_output_bytes=131072)
    assert tree.returncode != 0 and tree.stdout == ""
    assert gitblob.read_blob(target, victim.base_commit, OPS_PATH) is None
    assert calls
    for argv in calls:
        values = [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == "-c"]
        for value in CAPTURE_DISABLES:
            assert value in values
            key = value.split("=", 1)[0].lower()
            assert [v for v in values if v.split("=", 1)[0].lower() == key][-1] == value


@pytest.mark.parametrize("route", MIDX_ROUTES)
def test_multi_pack_index_escape_cannot_publish_another_repository_on_spot(tmp, capsys, route):
    target, victim = _midx_escape(tmp, route)
    site = make_repo(tmp / "site")
    record = spot_drill_dict(victim.base_commit)
    drill = site.path / "drill.json"
    drill.write_bytes(drill_record_bytes(record))
    rabbits = write_rabbit_folder(site.path / "rabbits", record)
    out = site.path / "docs"
    code = cli.main(["--out", str(out), "--drill", str(drill), "--spot", str(drill),
                     "--rabbits", str(rabbits), "--repo", str(target)])
    captured = capsys.readouterr()
    published = "".join(page.read_text(encoding="utf-8") for page in out.rglob("*.html")) if out.exists() else ""
    assert "PRIVATE_MIDX_VICTIM" not in published + captured.out + captured.err
    assert code == 2, captured.err
    assert not out.exists()


@pytest.mark.parametrize("incremental", [
    False,
    pytest.param(True, marks=pytest.mark.skipif(
        not git_has_incremental_midx(), reason="multi-pack-index write --incremental needs git 2.47+")),
])
def test_repository_with_its_own_multi_pack_index_stays_readable(tmp, incremental):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    run_git(repo.path, "repack", "-d")
    (repo.path / "second.txt").write_text("second pack\n", encoding="utf-8", newline="\n")
    run_git(repo.path, "add", "-A")
    run_git(repo.path, "commit", "-q", "-m", "second")
    second = run_git(repo.path, "rev-parse", "HEAD").stdout.strip()
    run_git(repo.path, "repack", "-d")
    pack = repo.path / ".git/objects/pack"
    assert len(list(pack.glob("pack-*.idx"))) == 2
    run_git(repo.path, "multi-pack-index", "write", *(["--incremental"] if incremental else []))
    run_git(repo.path, "commit-graph", "write", "--reachable")
    run_git(repo.path, "prune-packed")
    assert (pack / "multi-pack-index.d" if incremental else pack / "multi-pack-index").exists()
    assert not list((repo.path / ".git/objects").glob("??/*"))
    for commit in (repo.base_commit, second):
        done = _guard.run_git(["cat-file", "-t", commit], str(repo.path), timeout=5, max_output_bytes=131072)
        assert (done.returncode, done.stdout) == (0, "commit\n")
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()
    assert gitblob.read_blob(repo.path, second, "second.txt") == "second pack\n"


def test_full_id_reads_never_consult_the_ref_store(tmp):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    packed = repo.path / ".git/packed-refs"
    packed.write_bytes(b"\0 not a packed-refs file\n../../../elsewhere\n")
    done = _guard.run_git(["cat-file", "-t", repo.base_commit], str(repo.path), timeout=5, max_output_bytes=131072)
    assert (done.returncode, done.stdout) == (0, "commit\n")
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()


def _reftable_repo(tmp):
    path = tmp / "reftable-repo"
    run_git(tmp, "init", "-q", "--ref-format=reftable", str(path))
    for key, value in (("user.name", "Red Rabbit Test"), ("user.email", "test@example.invalid"),
                       ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        run_git(path, "config", key, value)
    (path / "src").mkdir()
    (path / OPS_PATH).write_text(ops_text(), encoding="utf-8", newline="\n")
    run_git(path, "add", "-A")
    run_git(path, "commit", "-q", "-m", "init")
    return path, run_git(path, "rev-parse", "HEAD").stdout.strip()


@pytest.mark.skipif(not git_has_reftable(), reason="reftable needs git 2.45+")
def test_reftable_and_packed_refs_repositories_stay_readable(tmp):
    path, commit = _reftable_repo(tmp)
    assert (path / ".git/reftable/tables.list").is_file()
    assert gitblob.read_blob(path, commit, OPS_PATH) == ops_text()
    repo = make_repo(tmp / "packed", {OPS_PATH: ops_text()})
    run_git(repo.path, "tag", "v1")
    run_git(repo.path, "pack-refs", "--all")
    assert (repo.path / ".git/packed-refs").is_file()
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()


def _replace_with_link(path):
    moved = path.with_name(path.name + "-saved")
    path.rename(moved)
    _directory_link(path, moved)


@pytest.mark.parametrize("part", [
    "refs", "refs/heads", "refs/tags",
    pytest.param("reftable", marks=pytest.mark.skipif(
        not git_has_reftable(), reason="reftable needs git 2.45+")),
    "worktree refs", "worktree reftable",
])
def test_ref_store_directory_links_are_refused_before_git_starts(tmp, monkeypatch, part):
    if part == "reftable":
        root, commit = _reftable_repo(tmp)
        _replace_with_link(root / ".git/reftable")
    elif part.startswith("worktree"):
        repo, root, admin = _linked_worktree(tmp)
        commit = repo.base_commit
        path = admin / part.split()[1]
        if path.exists():
            _replace_with_link(path)
        else:
            outside = tmp / "outside-refs"
            outside.mkdir()
            _directory_link(path, outside)
    else:
        repo = make_repo(tmp, {OPS_PATH: ops_text()})
        root, commit = repo.path, repo.base_commit
        path = root / ".git" / part
        path.mkdir(exist_ok=True)
        _replace_with_link(path)
    common = repo.path / ".git" if part.startswith("worktree") else root / ".git"
    _trusted_read(monkeypatch, root, commit, common)
    assert gitblob.read_blob(root, commit, OPS_PATH) == ops_text()
    if part == "worktree reftable":
        monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Git started through a ref-store link"))
        done = _guard.run_git(["cat-file", "-t", commit], str(root), timeout=5)
        assert isinstance(done, _guard.GitRefused) and "reftable is a link out of the git dir" in done.stderr, done


@pytest.mark.parametrize("leaf", [
    "packed-refs", "loose ref", "shallow",
    pytest.param("reftable table", marks=pytest.mark.skipif(
        not git_has_reftable(), reason="reftable needs git 2.45+")),
    pytest.param("reftable list", marks=pytest.mark.skipif(
        not git_has_reftable(), reason="reftable needs git 2.45+")),
])
def test_ref_store_leaf_reparse_points_are_refused(tmp, monkeypatch, leaf):
    if leaf.startswith("reftable"):
        root, commit = _reftable_repo(tmp)
        folder = root / ".git/reftable"
        path = folder / "tables.list" if leaf == "reftable list" else next(folder.glob("*.ref"))
    else:
        repo = make_repo(tmp)
        root, commit = repo.path, repo.base_commit
        if leaf == "packed-refs":
            run_git(root, "pack-refs", "--all")
            path = root / ".git/packed-refs"
        elif leaf == "shallow":
            path = root / ".git/shallow"
            path.write_text(commit + "\n", encoding="ascii", newline="\n")
        else:
            path = root / ".git" / run_git(root, "symbolic-ref", "HEAD").stdout.strip()
    assert path.is_file()
    actual = os.lstat

    def reparse(candidate, *args, **kwargs):
        info = actual(candidate, *args, **kwargs)
        if Path(candidate) == path:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return info

    monkeypatch.setattr(os, "lstat", reparse)
    _trusted_read(monkeypatch, root, commit, root / ".git")
