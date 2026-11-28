"""Fixtures of the Guard Drill test suite."""

from __future__ import annotations

import pytest

import _support


@pytest.fixture(autouse=True, scope="session")
def _scratch_integrity_records(tmp_path_factory):
    """Keep containment installs in this process and its children under scratch.

    The record override also survives dummy policies patching ``Path.home`` in-process.
    Children inherit the scratch home unless a census test gives them a Label home.
    """
    from redrabbit import githooks

    folder = tmp_path_factory.mktemp("githook-integrity")
    home = folder / "home"
    home.mkdir()
    real = githooks.integrity_record
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("HOME", str(home))
        patch.setenv("USERPROFILE", str(home))
        patch.setattr(githooks, "integrity_record", lambda repo: folder / real(repo).name)
        yield folder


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
