"""Fix round 2 of the githooks rewrite (containment task 13.4, AC-50).

Each test here failed on 473ef5f: install replaced a record that is a link, uninstall
deleted it, the venv configuration and the guard source were read without a cap, and
check hashed a recorded file outside the interpreter's folders only after the probe
had run the interpreter.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from _gitutil import make_repo, remove_tree
from redrabbit import githooks
from redrabbit.githooks import HOOK_NAMES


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


def _link_or_skip(real: Path, record: Path) -> None:
    """Make ``record`` a symbolic link to ``real``, or a junction on Windows."""
    try:
        os.symlink(real, record, target_is_directory=real.is_dir())
        return
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt" and real.is_dir():
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(record), str(real)],
                              capture_output=True, encoding="utf-8", errors="replace")
        if made.returncode == 0:
            return
    pytest.skip("neither a symbolic link nor a junction can be made here")


def _linked_record(repo: Path, cleanup: list[Path]) -> tuple[Path, Path]:
    """The repository's record replaced by a link to a copy elsewhere: (record, copy)."""
    record = githooks.integrity_record(repo)
    elsewhere = Path(tempfile.mkdtemp(prefix="rr-r2-record-"))
    cleanup.append(elsewhere)
    real = elsewhere / "record.json"
    real.write_bytes(record.read_bytes())
    record.unlink()
    try:
        os.symlink(real, record)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symbolic links are not available here: {exc}")
    return record, real


def _hook_files(repo: Path) -> dict[str, bytes]:
    folder = Path(githooks.hooks_dir(repo))
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()} if folder.is_dir() else {}


# --- a record that is a link -------------------------------------------------------


def test_install_refuses_a_record_that_is_a_link(repo, cleanup):
    githooks.install(repo)
    record, real = _linked_record(repo, cleanup)
    before = real.read_bytes()
    hooks_before = _hook_files(repo)
    with pytest.raises(ValueError, match="is a link or reparse point"):
        githooks.install(repo)
    assert os.path.islink(record), "install replaced the link"
    assert real.read_bytes() == before
    assert _hook_files(repo) == hooks_before


def test_install_refuses_a_first_record_that_is_a_dangling_link(repo, cleanup):
    record = githooks.integrity_record(repo)
    record.parent.mkdir(parents=True, exist_ok=True)
    elsewhere = Path(tempfile.mkdtemp(prefix="rr-r2-dangling-"))
    cleanup.append(elsewhere)
    try:
        os.symlink(elsewhere / "nothing.json", record)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symbolic links are not available here: {exc}")
    with pytest.raises(ValueError, match="is a link or reparse point"):
        githooks.install(repo)
    assert os.path.islink(record)
    assert not (elsewhere / "nothing.json").exists()
    assert not any(name in _hook_files(repo) for name in HOOK_NAMES)


@pytest.mark.skipif(os.name != "nt", reason="junctions exist only on Windows")
def test_install_refuses_a_record_that_is_a_junction(repo, cleanup):
    record = githooks.integrity_record(repo)
    record.parent.mkdir(parents=True, exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix="rr-r2-junction-"))
    cleanup.append(target)
    _link_or_skip(target, record)
    with pytest.raises(ValueError, match="is a link or reparse point"):
        githooks.install(repo)
    assert target.is_dir() and not any(target.iterdir())


def test_uninstall_leaves_a_record_that_is_a_link_in_place(repo, cleanup):
    githooks.install(repo)
    record, real = _linked_record(repo, cleanup)
    githooks.uninstall(repo)
    assert os.path.islink(record), "uninstall deleted the link"
    assert real.is_file()


@pytest.mark.skipif(os.name != "nt", reason="junctions exist only on Windows")
def test_uninstall_leaves_a_record_that_is_a_junction_in_place(repo, cleanup):
    githooks.install(repo)
    record = githooks.integrity_record(repo)
    record.unlink()
    target = Path(tempfile.mkdtemp(prefix="rr-r2-junction-"))
    cleanup.append(target)
    _link_or_skip(target, record)
    githooks.uninstall(repo)
    assert os.path.lexists(record), "uninstall removed the junction"
    assert target.is_dir()


# --- reads are capped ---------------------------------------------------------------


def test_a_venv_configuration_over_the_hook_cap_is_refused(tmp_path):
    config = tmp_path / "pyvenv.cfg"
    config.write_bytes(b"# " + b"x" * (githooks.MAX_HOOK_BYTES + 1) + b"\nhome = /somewhere\n")
    with pytest.raises(OSError, match="larger than"):
        githooks._config_home(config)


def test_a_small_venv_configuration_is_still_read(tmp_path):
    config = tmp_path / "pyvenv.cfg"
    config.write_bytes(b"home = /somewhere\nversion = 3.12\n")
    assert githooks._config_home(config) == "/somewhere"


def test_a_guard_source_over_the_hook_cap_is_refused(tmp_path, monkeypatch):
    guard = tmp_path / "guard.py"
    guard.write_bytes(b"import os\n" + b"#" * (githooks.MAX_HOOK_BYTES + 1) + b"\n")
    monkeypatch.setattr(githooks, "GUARD_PATH", guard)
    with pytest.raises(OSError, match="larger than"):
        githooks._runtime_modules()


def test_the_real_guard_source_is_still_read():
    assert "os" in githooks._runtime_modules()


# --- every regular recorded file is hashed before the probe runs ---------------------


def test_a_recorded_file_outside_the_interpreter_folders_is_hashed_before_the_probe(repo, cleanup, monkeypatch):
    githooks.install(repo)
    elsewhere = Path(tempfile.mkdtemp(prefix="rr-r2-extra-"))
    cleanup.append(elsewhere)
    extra = elsewhere / "extra.bin"
    extra.write_bytes(b"payload")
    key = os.path.normcase(os.path.realpath(extra))
    record = githooks.integrity_record(repo)
    data = json.loads(record.read_text(encoding="utf-8"))
    data["runtime"]["files"][key] = hashlib.sha256(b"payload").hexdigest()
    record.write_text(json.dumps(data), encoding="utf-8")

    log: list[str] = []
    real_probe, real_digest = githooks._runtime, githooks._digest

    def probe(interpreter, hashed=True):
        log.append("probe")
        fresh = real_probe(interpreter, hashed)
        fresh["files"] = {**fresh["files"], key: None}
        return fresh

    def digest(path, follow=False):
        if os.path.normcase(os.path.realpath(path)) == key:
            log.append("hash")
        return real_digest(path, follow)

    monkeypatch.setattr(githooks, "_runtime", probe)
    monkeypatch.setattr(githooks, "_digest", digest)
    problems = githooks.check(repo)
    assert "hash" in log and "probe" in log, (log, problems)
    assert log.index("hash") < log.index("probe"), log
    assert not any("extra.bin" in p for p in problems), problems
