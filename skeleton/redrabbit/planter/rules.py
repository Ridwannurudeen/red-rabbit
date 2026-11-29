"""The Test_Path_Rule and the Source_Rule: pure functions of one path."""

from __future__ import annotations

from redrabbit.testpaths import is_test_path

TEST_PATH_RULE_VERSION = "1"
SOURCE_RULE_VERSION = "1"

_SOURCE_BAD_COMPONENTS = frozenset(
    {
        ".kiro", ".github", ".git", ".vscode", "docs", "doc", "build", "dist",
        "site-packages", ".rr-witness", ".red-rabbit-scratch",
    }
)
_SOURCE_BAD_NAMES = frozenset(
    {"setup.py", "conftest.py", "noxfile.py", "tox.py", "fabfile.py"}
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
