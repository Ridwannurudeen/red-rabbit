"""Regression cases for file reads reached by the v2 site command."""

import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from redrabbit.inputs import InputError
from redrabbit.report import cli, controls, generator, outdir, privacyfile, sources
from redrabbit.report.plan import SiteFiles


@pytest.mark.parametrize("mode", [stat.S_IFCHR, stat.S_IFLNK])
@pytest.mark.parametrize("reader", ["controls", "rabbits", "spot", "source", "sidecar", "generator"])
def test_nonregular_input_is_refused_before_read(tmp_path, monkeypatch, mode, reader):
    record = tmp_path / "record.json"
    path = privacyfile.sidecar_path(record, "run") if reader == "sidecar" else record
    path.write_bytes(b"{}")
    original = os.lstat

    def lstat(name, *args, **kwargs):
        if Path(name) == path:
            return SimpleNamespace(st_mode=mode)
        return original(name, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat)
    with pytest.raises(InputError, match="regular file"):
        if reader == "controls":
            controls._read(path)
        elif reader == "rabbits":
            cli._read_text(path, "--rabbits")
        elif reader == "spot":
            cli._spot_checks(str(path), str(tmp_path), str(tmp_path), ())
        elif reader == "source":
            sources.read_source("guard", path)
        elif reader == "sidecar":
            privacyfile.load_sidecar(record, "digest", "run")
        else:
            generator._strings_of([path])


def test_controls_enforce_byte_limit_even_when_stat_underreports(tmp_path, monkeypatch):
    path = tmp_path / "evidence.json"
    path.write_bytes(b"12345")
    monkeypatch.setattr(controls, "MAX_FILE_BYTES", 4)
    original = path.stat()
    reported = SimpleNamespace(st_size=0, st_mode=original.st_mode, st_dev=original.st_dev, st_ino=original.st_ino)
    real_stat, real_lstat = os.stat, os.lstat
    monkeypatch.setattr(os, "stat", lambda name, **kw: reported if name == path else real_stat(name, **kw))
    monkeypatch.setattr(os, "lstat", lambda name, **kw: reported if name == path else real_lstat(name, **kw))
    monkeypatch.setattr(os, "fstat", lambda fd: reported)
    with pytest.raises(InputError, match="4 bytes"):
        controls._read(path)


def test_directory_at_optional_sidecar_is_an_error(tmp_path):
    record = tmp_path / "record.json"
    privacyfile.sidecar_path(record, "run").mkdir()
    with pytest.raises(InputError, match="privacy sidecar.*regular file"):
        privacyfile.load_sidecar(record, "digest", "run")


def test_compare_oversized_output_without_reading_it_all(tmp_path, monkeypatch):
    page = tmp_path / "how.html"
    page.write_bytes(b"too long")

    def unbounded_read(self):
        pytest.fail("an output larger than the expected bytes was read in full")

    monkeypatch.setattr(Path, "read_bytes", unbounded_read)
    assert outdir.compare_site(tmp_path, SiteFiles({"how.html": b"short"})) == ["differs: how.html"]
