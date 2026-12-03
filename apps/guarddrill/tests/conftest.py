"""Fixtures of the Guard Drill test suite."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

import _support


@pytest.fixture(autouse=True, scope="session")
def _scratch_integrity_records():
    """Keep containment installs in this process and its children under a scratch home.

    The scratch sits under the real home, never under /tmp: census tests build their
    work folders under ``Path.home()``, and the Isolation_Gate refuses any bind below
    /tmp. The record override puts in-process records (also for the Kiro hook, and
    under dummy policies patching ``Path.home``) exactly where a child with the scratch
    home looks for them. Children inherit it unless a census test gives them a Label home.
    """
    from redrabbit import githooks

    folder = Path(tempfile.mkdtemp(prefix=".rr-test-home-", dir=str(Path.home()))).resolve()
    # Not "home": the home folder name is a Login_Name, and "home" is a word that the how pages print.
    home = folder / "home0"
    home.mkdir()
    real = githooks.integrity_record_for_common
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("HOME", str(home))
            patch.setenv("USERPROFILE", str(home))
            patch.setattr(githooks, "integrity_record_for_common",
                          lambda common: home.joinpath(*githooks.INTEGRITY_DIR, real(common).name))
            yield folder
    finally:
        _support.remove_tempdir(folder)


@pytest.fixture
def tmp_folder():
    """A Throwaway_Folder under the system temp directory, removed after the test."""
    folder = _support.make_tempdir()
    try:
        yield folder
    finally:
        _support.remove_tempdir(folder)


@pytest.fixture
def git_repo(tmp_folder):
    """A real git repository with the Engine's containment installed."""
    return _support.make_git_repo(tmp_folder, install_containment=True)


@pytest.fixture
def sentinel_kiro_cli(tmp_folder):
    """``(bin_folder, marker_path)`` of the sentinel kiro-cli executable."""
    return _support.make_sentinel_kiro_cli(tmp_folder)
