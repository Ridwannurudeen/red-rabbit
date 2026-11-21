"""Example tests for launcher wrapping: one per quoting shape and launcher.

These pin the shapes the property test may not draw. Pure string work: no shell is
started. ``cmd`` and ``powershell`` are read back by the Windows argv rule on every
host (and, on Windows, also by the real ``CommandLineToArgvW``); ``sh`` by POSIX
``shlex``.
"""

from __future__ import annotations

import shlex
import sys

import pytest

from guarddrill import scratchops

_FLAGS = {
    "cmd": ["cmd", "/c"],
    "powershell": ["powershell", "-NoProfile", "-Command"],
    "sh": ["sh", "-c"],
}

SHAPES = {
    "single trailing backslash": "\\",
    "path with trailing backslash": "dir C:\\temp\\",
    "run of trailing backslashes": "echo x\\\\\\",
    "backslashes in the middle only": "type a\\\\b\\c",
    "one backslash before a quote": "echo a\\\"b",
    "two backslashes before a quote": "echo a\\\\\"b",
    "three backslashes before a quote": "echo a\\\\\\\"b",
    "backslashes after a quote": "echo \"\\\\",
    "embedded quotes": "echo \"x\" \"y z\"",
    "only a quote": "\"",
    "ends with a quote": "say \"hi\"",
    "ends with backslash and quote": "say \"C:\\dir\\\"",
    "spaces": "echo a   b\tc",
    "leading and trailing spaces": "  echo a  ",
    "caret": "echo a^b ^& c^",
    "percent": "echo %PATH% %%i %",
    "ampersand": "a & b && c &",
    "pipe and redirect": "a | b > c < d",
    "single quote": "echo it's 'x'",
    "mixed": "cmd /c \"a^&b\" & echo %X%\\",
}


def _windows_split(wrapped: str) -> list[str]:
    parts = [value for value, _s, _e in scratchops.split_command(wrapped, windows=True)]
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        fn = ctypes.windll.shell32.CommandLineToArgvW  # type: ignore[attr-defined]
        fn.restype = ctypes.POINTER(wintypes.LPWSTR)
        fn.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
        count = ctypes.c_int(0)
        argv = fn(wrapped, ctypes.byref(count))
        real = [argv[i] for i in range(count.value)]
        ctypes.windll.kernel32.LocalFree(argv)  # type: ignore[attr-defined]
        assert real == parts, "the in-package splitter disagrees with CommandLineToArgvW"
    return parts


def _split(wrapped: str, launcher: str) -> list[str]:
    if launcher == "sh":
        return shlex.split(wrapped, posix=True)
    return _windows_split(wrapped)


@pytest.mark.parametrize("launcher", ["cmd", "powershell", "sh"])
@pytest.mark.parametrize("command", list(SHAPES.values()), ids=list(SHAPES))
def test_shape_round_trips(command: str, launcher: str) -> None:
    wrapped = scratchops.wrap_command(command, launcher)
    assert _split(wrapped, launcher) == [*_FLAGS[launcher], command]


@pytest.mark.parametrize("launcher", ["cmd", "powershell"])
def test_trailing_backslash_is_doubled_before_the_closing_quote(launcher: str) -> None:
    wrapped = scratchops.wrap_command("\\", launcher)
    assert wrapped.endswith(" \"\\\\\"")


@pytest.mark.parametrize("launcher", ["cmd", "powershell"])
def test_backslashes_before_an_embedded_quote_double_and_escape(launcher: str) -> None:
    wrapped = scratchops.wrap_command("a\\\\\"b", launcher)
    assert wrapped.endswith(" \"a\\\\\\\\\\\"b\"")


@pytest.mark.parametrize("launcher", ["cmd", "powershell"])
def test_backslashes_not_before_a_quote_stay_literal(launcher: str) -> None:
    wrapped = scratchops.wrap_command("a\\\\b", launcher)
    assert wrapped.endswith(" \"a\\\\b\"")
