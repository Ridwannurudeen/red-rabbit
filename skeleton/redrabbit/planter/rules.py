"""The Test_Path_Rule and the Source_Rule: pure functions of one path."""

from __future__ import annotations

TEST_PATH_RULE_VERSION = "1"
SOURCE_RULE_VERSION = "1"

_TEST_DIRS = frozenset(
    {
        "tests", "test", "testing", "__tests__", ".hypothesis", ".pytest_cache",
        "fixtures", "testdata", "test_data", "snapshots", "__snapshots__",
    }
)
_TEST_STEMS = frozenset({"test", "tests", "conftest"})
_TEST_SUFFIXES = (".feature", ".snap")

_SOURCE_BAD_COMPONENTS = frozenset(
    {
        ".kiro", ".github", ".git", ".vscode", "docs", "doc", "build", "dist",
        "site-packages", ".rr-witness", ".red-rabbit-scratch",
    }
)
_SOURCE_BAD_NAMES = frozenset(
    {"setup.py", "conftest.py", "noxfile.py", "tox.py", "fabfile.py"}
)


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


def is_source_path(path: str) -> bool:
    """True when a rabbit may change the path."""
    if not isinstance(path, str) or not path:
        return False
    if path.startswith("/") or "\\" in path or ":" in path:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
        return False
    parts = path.split("/")
    if any(p == "" or p == ".." for p in parts):
        return False
    folded = [p.casefold() for p in parts]
    if not folded[-1].endswith(".py"):
        return False
    if is_test_path(path):
        return False
    if any(c in _SOURCE_BAD_COMPONENTS for c in folded):
        return False
    return folded[-1] not in _SOURCE_BAD_NAMES


def rule_text() -> dict[str, str]:
    return {
        "test_path_rule": (
            f"{TEST_PATH_RULE_VERSION}: backslash read as slash, case ignored; "
            "a directory component is tests, test, testing, __tests__, .hypothesis, "
            ".pytest_cache, fixtures, testdata, test_data, snapshots or __snapshots__; "
            "a file stem starts with test_ or test-, ends with _test or -test, or is "
            "test, tests or conftest; a file name ends in .feature or .snap; "
            "the path is .kiro/red-rabbit or lies under it"
        ),
        "source_rule": (
            f"{SOURCE_RULE_VERSION}: relative .py path with no .. or empty component, "
            "not a test path, no component .kiro, .github, .git, .vscode, docs, doc, "
            "build, dist, site-packages, .rr-witness or .red-rabbit-scratch, file name "
            "not setup.py, conftest.py, noxfile.py, tox.py or fabfile.py; case ignored"
        ),
    }
