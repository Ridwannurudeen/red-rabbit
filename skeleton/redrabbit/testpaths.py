"""The Test_Path_Rule: a pure function of one path."""

from __future__ import annotations

_TEST_DIRS = frozenset(
    {
        "tests", "test", "testing", "__tests__", ".hypothesis", ".pytest_cache",
        "fixtures", "testdata", "test_data", "snapshots", "__snapshots__",
    }
)
_TEST_STEMS = frozenset({"test", "tests", "conftest"})
_TEST_SUFFIXES = (".feature", ".snap")


def _components(path: str) -> list[str]:
    return [c for c in path.replace("\\", "/").casefold().split("/") if c]


def is_test_path(path: str) -> bool:
    """True when the path (a trailing "/" means a directory) is a test path."""
    is_dir = path.replace("\\", "/").endswith("/")
    comps = _components(path)
    if not comps:
        return False
    dir_comps = comps if is_dir else comps[:-1]
    if any(c in _TEST_DIRS for c in dir_comps):
        return True
    if len(comps) >= 2 and comps[0] == ".kiro" and comps[1] == "red-rabbit":
        return True
    if is_dir:
        return False
    name = comps[-1]
    if name.endswith(_TEST_SUFFIXES):
        return True
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return (
        stem.startswith(("test_", "test-"))
        or stem.endswith(("_test", "-test"))
        or stem in _TEST_STEMS
    )
