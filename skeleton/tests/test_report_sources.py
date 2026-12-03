"""Bounded source reads and honest provenance for aliased paths."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from redrabbit.inputs import InputError
from redrabbit.report import sources


def test_source_limit_is_sixty_four_mebibytes():
    assert sources.MAX_SOURCE_BYTES == 64 * 1024 * 1024


@pytest.mark.parametrize("kind", sources.KINDS)
def test_oversized_source_is_refused_before_open(tmp_path, monkeypatch, kind):
    path = tmp_path / "large.json"
    with path.open("wb") as stream:
        stream.truncate(64 * 1024 * 1024 + 1)
    original = os.open

    def no_read(self, *args, **kwargs):
        if self == path:
            raise AssertionError("an oversized source was opened")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(os, "open", no_read)
    with pytest.raises(InputError, match=rf"--{kind} large.json: .*67108864"):
        sources.read_source(kind, path)


def test_source_that_grows_after_stat_has_a_bounded_read(tmp_path, monkeypatch):
    path = tmp_path / "growing.json"
    path.write_bytes(b"{}")
    monkeypatch.setattr(sources, "MAX_SOURCE_BYTES", 16, raising=False)
    original_fdopen = os.fdopen
    reads = []

    class Reader:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self, size=-1):
            path.write_bytes(b"x" * 64)
            reads.append(size)
            assert size == 17
            return self.stream.read(size)

    def grow_before_read(fd, *args, **kwargs):
        return Reader(original_fdopen(fd, *args, **kwargs))

    monkeypatch.setattr(os, "fdopen", grow_before_read)
    with pytest.raises(InputError, match="--guard growing.json: .*16"):
        sources.read_source("guard", path)
    assert reads == [17]


def test_source_at_the_limit_is_accepted_with_its_original_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "MAX_SOURCE_BYTES", 16, raising=False)
    path = tmp_path / "record.json"
    data = b"x" * 16
    path.write_bytes(data)
    source = sources.read_source("guard", path)
    assert source.data == data
    assert source.sha256 == hashlib.sha256(data).hexdigest()
    assert source.run_id == source.sha256[:12]


@pytest.mark.parametrize("alias", ["record", "directory", "outside-to-tree"])
def test_aliased_source_never_claims_a_foreign_repository_path(tmp_path, monkeypatch, alias):
    local = tmp_path / "local"
    foreign = tmp_path / "foreign"
    for tree in (local, foreign):
        (tree / ".git").mkdir(parents=True)
    record = foreign / "records" / "original.json"
    record.parent.mkdir()
    data = b'{"version": 1}'
    record.write_bytes(data)
    path = {
        "record": local / "linked.json",
        "directory": local / "alias" / "records" / record.name,
        "outside-to-tree": tmp_path / "loose.json",
    }[alias]
    if os.name == "nt":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        original_resolve = Path.resolve

        def resolve_alias(self, *args, **kwargs):
            if self == path:
                return record.resolve()
            return original_resolve(self, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", resolve_alias)
    elif alias == "directory":
        (local / "alias").symlink_to(foreign, target_is_directory=True)
    else:
        path.symlink_to(record)
        with pytest.raises(InputError, match="regular file"):
            sources.read_source("guard", path)
        assert sources.repo_relative(path) is None
        return
    source = sources.read_source("guard", path)
    assert source.location == sources.OUTSIDE
    assert sources.repo_relative(path) is None
    assert source.name == path.name
    assert source.data == data
    assert source.sha256 == hashlib.sha256(data).hexdigest()


def test_a_lexically_normalized_source_keeps_its_repository_path(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "records").mkdir()
    record = tmp_path / "record.json"
    record.write_bytes(b"{}")
    path = tmp_path / "records" / ".." / "record.json"
    assert sources.read_source("guard", path).location == "record.json"


@pytest.mark.parametrize("alias", ["record", "directory", "repository"])
def test_same_repository_alias_keeps_the_resolved_repository_path(tmp_path, monkeypatch, alias):
    tree = tmp_path / "repository"
    (tree / ".git").mkdir(parents=True)
    record = tree / "records" / "original.json"
    record.parent.mkdir()
    data = b'{"version": 1}'
    record.write_bytes(data)
    path = {
        "record": tree / "linked.json",
        "directory": tree / "alias" / record.name,
        "repository": tmp_path / "repo-link" / "records" / record.name,
    }[alias]
    if os.name == "nt":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if alias == "repository":
            (tmp_path / "repo-link" / ".git").mkdir()
        original_resolve = Path.resolve

        def resolve_alias(self, *args, **kwargs):
            if self == path:
                return original_resolve(record, *args, **kwargs)
            if alias == "repository" and self == tmp_path / "repo-link":
                return original_resolve(tree, *args, **kwargs)
            return original_resolve(self, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", resolve_alias)
    elif alias == "directory":
        (tree / "alias").symlink_to(record.parent, target_is_directory=True)
    elif alias == "repository":
        (tmp_path / "repo-link").symlink_to(tree, target_is_directory=True)
    else:
        path.symlink_to(record)
        with pytest.raises(InputError, match="regular file"):
            sources.read_source("guard", path)
        assert sources.repo_relative(path) == "records/original.json"
        return
    source = sources.read_source("guard", path)
    assert source.location == "records/original.json"
    assert sources.repo_relative(path) == "records/original.json"
    assert source.name == path.name
    assert source.data == data
    assert source.sha256 == hashlib.sha256(data).hexdigest()


def test_short_repository_alias_resolves_both_the_record_and_root(tmp_path, monkeypatch):
    tree = tmp_path / "Long repository directory"
    short = tmp_path / "ALIAS~9"
    data = b"{}"
    for root in (tree, short):
        (root / ".git").mkdir(parents=True)
        (root / "records").mkdir()
        (root / "records" / "record.json").write_bytes(data)
    original_resolve = Path.resolve

    def resolve_short_path(self, *args, **kwargs):
        if self.is_relative_to(short):
            return original_resolve(tree / self.relative_to(short), *args, **kwargs)
        return original_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve_short_path)
    source = sources.read_source("guard", short / "records" / "record.json")
    assert source.location == "records/record.json"
    assert source.data == data
    assert source.sha256 == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("outside", [False, True])
@pytest.mark.parametrize("parents", [1, 3])
def test_link_with_parent_component_uses_the_actual_record_location(tmp_path, monkeypatch, outside, parents):
    tree = tmp_path / "repository"
    (tree / ".git").mkdir(parents=True)
    target = tmp_path / "outside" if outside else tree / "nested"
    linked = target.joinpath(*(f"child{i}" for i in range(parents)))
    linked.mkdir(parents=True)
    record = target / "record.json"
    data = b"OTHER"
    record.write_bytes(data)
    (tree / "record.json").write_bytes(b"LOCAL")
    alias = tree / "alias"
    path = alias.joinpath(*(".." for _ in range(parents)), "record.json")
    if os.name == "nt":
        alias.mkdir()
        original_read = sources.read_regular
        original_resolve = Path.resolve
        original_stat = Path.stat

        def read_link(source, limit):
            return original_read(record if source == path else source, limit)

        def resolve_link(self, *args, **kwargs):
            return original_resolve(record if self == path else self, *args, **kwargs)

        def stat_link(self, *args, **kwargs):
            return original_stat(record if self == path else self, *args, **kwargs)

        monkeypatch.setattr(sources, "read_regular", read_link)
        monkeypatch.setattr(Path, "resolve", resolve_link)
        monkeypatch.setattr(Path, "stat", stat_link)
    else:
        alias.symlink_to(linked, target_is_directory=True)
    source = sources.read_source("guard", path)
    assert source.location == (sources.OUTSIDE if outside else "nested/record.json")
    assert source.data == data
    assert source.sha256 == hashlib.sha256(data).hexdigest()
