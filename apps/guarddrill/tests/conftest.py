"""Fixtures of the Guard Drill test suite."""

from __future__ import annotations

import pytest

import _support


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
