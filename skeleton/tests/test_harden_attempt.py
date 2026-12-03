"""Tests for ``redrabbit.hardener.attempt``: the Attempt_Check, the status parser, the diff paths.

Property 3 (the Attempt_Check accepts only new test file paths and never raises) is pure and runs
100 examples. Property 16 (the status parser reads every path git reports) builds a real
temporary repository, so it runs 10 examples with no deadline. Both oracles are written from the
requirements (8.2 to 8.9), not from the implementation.
"""

from __future__ import annotations

import itertools
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import _gitutil
import _harden_world as world
from _harden_world import stand_in_is_test_path
from redrabbit.hardener import attempt as A

PURE = settings(max_examples=100, deadline=None)
REAL_GIT = settings(max_examples=10, deadline=None)

ALLOWED = frozenset({"os", "sys", "json", "re", "pytest", "app", "importlib"})
BASE = A.BaseFacts(
    tests_path="tests",
    base_paths=frozenset({"tests/test_old.py", "tests/helpers/util.py", "src/app.py", "readme.md"}),
    allowed_imports=ALLOWED,
    base_py={},
)
VALID = b"import os\n\n\ndef test_ok():\n    assert os.sep\n"


def f(path, data=VALID, regular=True, link=False):
    return A.AttemptFile(path=path, data=data, is_regular=regular, is_symlink=link)


def entry(path, code="??", orig=None):
    return A.StatusEntry(code, path, orig)


def attempt(*paths, data=VALID):
    return A.Attempt(tuple(entry(p) for p in paths), {p: f(p, data) for p in paths})


def check(a, base=BASE):
    return A.check_attempt(a, base, stand_in_is_test_path)


# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------

GOOD_PATHS = ["tests/test_new.py", "tests/sub/test_deep_one.py", "tests/test_A1_b.py"]
BAD_PATHS = [
    "tests/../test_x.py", "tests/./test_x.py", "tests//test_x.py", "tests\\test_x.py",
    "/tests/test_x.py", "test_x.py", "src/test_x.py", "Tests/test_x.py", "tests/test_x.txt",
    "tests/conftest.py", "tests/__init__.py", "tests/helper.py", "tests/test_.py",
    "tests/test_x.py ", "tests/test_x.py.", "tests/sub./test_x.py", "tests/con/test_x.py",
    "tests/test_x.pyc", "tests/test-x.py", "tests/test_x\n.py", "tests/test_é.py",
    "tests/witnesses/test_x.py", "tests/Rejected/test_x.py", "tests/controls/sub/test_x.py",
    "tests/test_old.py", "tests/TEST_OLD.py", "tests/helpers/util.py/test_x.py",
    "tests/a:b/test_x.py", "tests/test_x.py:stream", "", "tests/",
]


@pytest.mark.parametrize("path", GOOD_PATHS)
def test_good_paths(path):
    assert A.new_test_file_path_ok(path, BASE, stand_in_is_test_path)


@pytest.mark.parametrize("path", BAD_PATHS)
def test_bad_paths(path):
    assert not A.new_test_file_path_ok(path, BASE, stand_in_is_test_path)


def test_a_folder_that_the_base_holds_files_under_is_not_a_new_file():
    base = A.BaseFacts("tests", frozenset({"tests/helpers/util.py"}), ALLOWED)
    assert not A.new_test_file_path_ok("tests/helpers", base, lambda p: True)  # no .py name anyway
    base2 = A.BaseFacts("tests", frozenset({"tests/test_x.py/y.py"}), ALLOWED)
    assert not A.new_test_file_path_ok("tests/test_x.py", base2, stand_in_is_test_path)


def test_the_test_path_rule_is_injected_and_a_failing_rule_never_raises():
    assert not A.new_test_file_path_ok("tests/test_new.py", BASE, lambda p: False)

    def boom(_p):
        raise RuntimeError("rule failed")

    assert not A.new_test_file_path_ok("tests/test_new.py", BASE, boom)
    assert A.check_attempt(attempt("tests/test_new.py"), BASE, boom).accepted is False
    bad_base = A.BaseFacts("", frozenset(), ALLOWED)
    assert not A.new_test_file_path_ok("tests/test_new.py", bad_base, stand_in_is_test_path)
    assert not A.new_test_file_path_ok("tests/test_new.py", A.BaseFacts("tests/", frozenset(), ALLOWED),
                                       stand_in_is_test_path)


def test_stand_in_rule_matches_the_planters_rule():
    rules = pytest.importorskip("redrabbit.planter.rules")
    for path in [*GOOD_PATHS, *BAD_PATHS, "docs/x.md", "src/app.py", "a/test/b.py", "x_test.py",
                 ".kiro/red-rabbit/x", "tests/", "T/"]:
        assert stand_in_is_test_path(path) == rules.is_test_path(path), path


def test_forbidden_names_match_forbidden_py_once_it_exists():
    try:
        from redrabbit.hardener import forbidden
    except ImportError:
        pytest.skip("forbidden.py is built by task 3.1; this pin test compares with it then")
    assert A.FORBIDDEN_FILE_NAMES == forbidden.FORBIDDEN_FILE_NAMES
    assert A.FORBIDDEN_DIR_NAMES == forbidden.FORBIDDEN_DIR_NAMES
    assert A.FORBIDDEN_TREES == forbidden.FORBIDDEN_TREES


_HIDDEN_PLANTER_CHILD = r"""
import importlib.abc, sys
from pathlib import Path

class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "redrabbit.planter" or name.startswith("redrabbit.planter."):
            raise ImportError("planter hidden: " + name)
        return None

sys.meta_path.insert(0, Blocker())
sys.modules["redrabbit.planter"] = None
import redrabbit
assert Path(sys.argv[1]).resolve() in Path(redrabbit.__file__).resolve().parents
for name in ("redrabbit.hardener.states", "redrabbit.hardener.gateruns",
             "redrabbit.hardener.attempt", "redrabbit.hardener.imports",
             "redrabbit.hardener.proofs", "redrabbit.hardener.prompt",
             "redrabbit.hardener.importtime", "redrabbit.hardener.collection"):
    __import__(name)
from redrabbit.hardener import attempt as A
v = A.check_attempt(A.Attempt((A.StatusEntry("??", "tests/test_a.py"),), {}),
                    A.BaseFacts("tests", frozenset(), frozenset(), base_py={}))
assert not v.accepted and "planter not merged" in v.reason, v
assert A.check_diff_paths("diff --git a/x b/x\n", A.BaseFacts("tests", frozenset(), frozenset(), base_py={})) \
    == "test path rule not available"
loaded = [m for m, v in sys.modules.items() if m.startswith("redrabbit.planter") and v is not None]
assert not loaded, loaded
print("OK")
"""


def test_group2_pure_modules_import_with_the_planter_hidden_and_refuse_without_a_rule():
    skeleton = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(skeleton)
    proc = subprocess.run([sys.executable, "-c", _HIDDEN_PLANTER_CHILD, str(skeleton)],
                          capture_output=True, encoding="utf-8", errors="replace", env=env,
                          cwd=str(skeleton))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "OK"


# ---------------------------------------------------------------------------
# check_attempt, examples
# ---------------------------------------------------------------------------


def test_empty_attempt():
    v = check(A.Attempt((), {}))
    assert (v.accepted, v.empty, v.reason) == (False, True, "no test written")


def test_one_good_file_is_accepted_with_its_listing():
    v = check(attempt("tests/test_new.py"))
    assert v.accepted and not v.empty and v.reason == "" and v.first_path is None
    assert v.new_files == ("tests/test_new.py",)
    assert v.listed == (A.ListedTest("tests/test_new.py::test_ok", "tests/test_new.py", 4, False),)


@pytest.mark.parametrize("code", [" M", "M ", " D", "D ", "R ", "C ", "A ", "!!", "UU", "H", "MALFORMED", "?"])
def test_any_status_but_untracked_is_refused(code):
    a = A.Attempt((entry("tests/test_new.py", code),), {"tests/test_new.py": f("tests/test_new.py")})
    v = check(a)
    assert not v.accepted and v.first_path == "tests/test_new.py"


def test_a_rename_entry_is_refused_and_h_names_the_recreated_path():
    a = A.Attempt((entry("tests/test_new.py", "R ", "tests/test_old.py"),), {})
    assert not check(a).accepted
    h = check(A.Attempt((entry("x/y.py", "H"),), {}))
    assert h.reason == "recreated a deleted path: x/y.py"


def test_first_offending_path_in_status_order_is_named():
    a = A.Attempt(
        (entry("tests/test_a.py"), entry("src/app.py"), entry("tests/conftest.py")),
        {p: f(p) for p in ("tests/test_a.py", "src/app.py", "tests/conftest.py")})
    v = check(a)
    assert v.first_path == "src/app.py" and v.reason.startswith("src/app.py:")


def test_missing_link_and_non_regular_files_are_refused():
    p = "tests/test_new.py"
    assert not check(A.Attempt((entry(p),), {})).accepted
    assert "symbolic link" in check(A.Attempt((entry(p),), {p: f(p, link=True)})).reason
    assert not check(A.Attempt((entry(p),), {p: f(p, regular=False)})).accepted
    assert not check(A.Attempt((entry(p),), {p: A.AttemptFile(p, None, True, False)})).accepted


def test_paths_that_differ_only_in_case_are_one_file_on_windows_and_are_refused():
    a = attempt("tests/test_a.py", "tests/test_A.py")
    v = check(a)
    assert not v.accepted and v.first_path == "tests/test_A.py"


def test_more_than_five_files_is_refused_with_the_count():
    paths = [f"tests/test_n{i}.py" for i in range(6)]
    v = check(attempt(*paths))
    assert not v.accepted and "6 files" in v.reason
    assert check(attempt(*paths[:5])).accepted


@pytest.mark.parametrize("data,why", [
    (b"x" * 65_537, "larger than"),
    (b"\xff\xfe\x00def test_a(): pass\n", "UTF-8"),
    (b"def test_a(:\n", "does not parse"),
    (b"def test_a():\n    pass\n\x00", "does not parse"),
    (b"x = 1\n", "no top-level test_"),
    (b"def helper():\n    pass\n", "no top-level test_"),
    (b"class Helper:\n    def test_a(self): pass\n", "no top-level test_"),
])
def test_content_refusals_name_the_file_and_the_check(data, why):
    v = check(attempt("tests/test_new.py", data=data))
    assert not v.accepted and why in v.reason and v.reason.startswith("tests/test_new.py")


def test_size_limit_is_inclusive_and_a_test_class_counts():
    body = b"def test_a():\n    pass\n"
    pad = b"#" * (65_536 - len(body) - 1) + b"\n"
    assert check(attempt("tests/test_new.py", data=pad + body)).accepted
    assert check(attempt("tests/test_new.py", data=b"class TestA:\n    def test_a(self):\n        pass\n")).accepted


def test_forbidden_constructs_name_file_line_and_construct():
    src = b"import time\n\n\ndef test_a():\n    time.sleep(1)\n"
    v = check(attempt("tests/test_new.py", data=src))
    assert not v.accepted and v.reason == "tests/test_new.py:5: forbidden construct time.sleep"


def test_import_rule_names_file_line_and_module():
    src = b"import os\nimport numpy\n\n\ndef test_a():\n    pass\n"
    v = check(attempt("tests/test_new.py", data=src))
    assert v.reason == "tests/test_new.py:2: import of numpy is not allowed"
    nl = b"import importlib\n\n\ndef test_a():\n    importlib.import_module(NAME)\n"
    assert "non-literal" in check(attempt("tests/test_new.py", data=nl)).reason


def test_relative_imports_are_the_projects_own_package():
    src = b"from . import helper\nfrom .sub import thing\n\n\ndef test_a():\n    pass\n"
    sources = {"tests/helper.py": b"", "tests/sub.py": b"def thing():\n    return 1\n"}
    base = A.BaseFacts("tests", BASE.base_paths | sources.keys(), ALLOWED, base_py=sources)
    assert check(attempt("tests/test_new.py", data=src), base).accepted
    # No dependency source is needed for the allowlist: a relative import only binds a name, and the
    # identity check refuses a collection that the listing did not predict.
    assert check(attempt("tests/test_new.py", data=src)).accepted


def test_hypothesis_only_when_the_base_allows_it():
    src = b"from hypothesis import given, strategies as st\n\n\n@given(st.integers())\ndef test_a(x):\n    pass\n"
    assert not check(attempt("tests/test_new.py", data=src)).accepted
    with_h = A.BaseFacts("tests", BASE.base_paths, ALLOWED | {"hypothesis"}, base_py={})
    v = check(attempt("tests/test_new.py", data=src), with_h)
    assert v.accepted and [(t.node_id, t.given) for t in v.listed] == [("tests/test_new.py::test_a", True)]


def test_the_default_rule_comes_from_the_planter_when_none_is_injected():
    pytest.importorskip("redrabbit.planter.rules")
    assert A.check_attempt(attempt("tests/test_new.py"), BASE).accepted


def test_check_attempt_never_raises_on_garbage():
    for bad in (None, 5, "x"):
        v = A.check_attempt(bad, BASE, stand_in_is_test_path)  # type: ignore[arg-type]
        assert v.accepted is False
    v = A.check_attempt(A.Attempt((entry("tests/test_new.py"),), None), BASE, stand_in_is_test_path)  # type: ignore[arg-type]
    assert not v.accepted


# ---------------------------------------------------------------------------
# Property 3
# ---------------------------------------------------------------------------

CODES = ["??"] * 12 + [" M", "R ", "D ", "H", "MALFORMED", "A "]
PATH_POOL = GOOD_PATHS + [f"tests/test_p{i}.py" for i in range(4)] + [
    "tests/../x.py", "tests\\test_w.py", "src/app.py", "tests/conftest.py", "tests/__init__.py",
    "tests/test_old.py", "tests/data.json", "tests/witnesses/test_w.py", "docs/test_x.py",
    "tests/test_z.py/", "tests/test_é.py",
]
CONTENTS = [VALID] * 6 + [
    b"x" * 70_000, b"\xff\xfe", b"def (:", b"x = 1\n", b"import numpy\n\n\ndef test_a(): pass\n",
    b"import time\n\n\ndef test_a():\n    time.sleep(0)\n", b"",
]


@st.composite
def attempts(draw):
    n = draw(st.integers(0, 7))
    entries, files = [], {}
    for _ in range(n):
        path = draw(st.sampled_from(PATH_POOL))
        code = draw(st.sampled_from(CODES))
        orig = draw(st.sampled_from([None] * 8 + ["tests/test_old.py"]))
        entries.append(A.StatusEntry(code, path, orig))
        kind = draw(st.sampled_from(["file"] * 10 + ["link", "dir", "missing"]))
        if kind == "file":
            files[path] = f(path, draw(st.sampled_from(CONTENTS)))
        elif kind == "link":
            files[path] = f(path, link=True)
        elif kind == "dir":
            files[path] = f(path, regular=False)
    return A.Attempt(tuple(entries), files)


def entry_fault(e, files, seen):
    """Requirement 8.2 and 8.4 restated for one entry (path rule, kind, case collisions)."""
    if e.code != "??" or e.orig_path is not None:
        return True
    if not A.new_test_file_path_ok(e.path, BASE, stand_in_is_test_path):
        return True
    if e.path.casefold() in seen:
        return True
    af = files.get(e.path)
    return af is None or not af.is_regular or af.is_symlink or af.data is None


# Feature: hardener, Property 3: The Attempt_Check accepts only new test file paths and never raises
@PURE
@given(attempts())
def test_property_3_accepts_only_new_test_file_paths_and_never_raises(a):
    v = A.check_attempt(a, BASE, stand_in_is_test_path)
    assert v == A.check_attempt(a, BASE, stand_in_is_test_path)  # same input, same answer
    if not a.entries:
        assert v.empty and not v.accepted and v.reason == "no test written"
        return
    assert not v.empty
    first_bad, seen = None, set()
    for e in a.entries:
        if entry_fault(e, a.files, seen):
            first_bad = e
            break
        seen.add(e.path.casefold())
    if first_bad is not None:
        assert not v.accepted
        assert v.first_path == first_bad.path
        assert v.reason.startswith(first_bad.path) or first_bad.code in ("H",)
        return
    if v.accepted:
        assert len(a.entries) <= 5
        assert v.new_files == tuple(e.path for e in a.entries)
        for e in a.entries:
            assert e.code == "??" and A.new_test_file_path_ok(e.path, BASE, stand_in_is_test_path)
            data = a.files[e.path].data
            assert len(data) <= 65_536
            data.decode("utf-8")
        assert v.reason == "" and v.first_path is None
    else:
        assert v.reason


@PURE
@given(st.lists(st.sampled_from(PATH_POOL), min_size=1, max_size=5, unique_by=str.casefold))
def test_property_3_all_new_good_files_are_accepted(paths):
    if not all(A.new_test_file_path_ok(p, BASE, stand_in_is_test_path) for p in paths):
        return
    assert check(attempt(*paths)).accepted


# ---------------------------------------------------------------------------
# parse_status_z
# ---------------------------------------------------------------------------


def test_parse_status_z_forms():
    assert A.parse_status_z(b"") == []
    assert A.parse_status_z(b"?? tests/test_a.py\0 M src/x.py\0") == [
        A.StatusEntry("??", "tests/test_a.py"), A.StatusEntry(" M", "src/x.py")]
    assert A.parse_status_z(b"R  new.py\0old.py\0?? a b.py\0") == [
        A.StatusEntry("R ", "new.py", "old.py"), A.StatusEntry("??", "a b.py")]
    assert A.parse_status_z(b" R new.py\0old.py\0")[0].orig_path == "old.py"
    assert A.parse_status_z("?? tests/tést.py\0".encode("utf-8"))[0].path == "tests/tést.py"
    # a path with a newline or a quote needs no unquoting under -z
    assert A.parse_status_z(b'?? we"ird\nname.py\0')[0].path == 'we"ird\nname.py'


def test_parse_status_z_keeps_every_malformed_record_visible_and_never_raises():
    for data in (b"x", b"??\0", b"\0\0", b"??x\0", b"R  new.py\0", b"\xff\xfe\0"):
        out = A.parse_status_z(data)
        assert out and all(isinstance(e, A.StatusEntry) for e in out)
    assert A.parse_status_z(b"R  new.py\0")[0].code == "MALFORMED"
    assert A.parse_status_z(None) == []  # type: ignore[arg-type]
    raw = b"?? tests/\xff.py\0"
    assert A.parse_status_z(raw)[0].path.encode("utf-8", "surrogateescape") == b"tests/\xff.py"
    assert not check(A.Attempt(tuple(A.parse_status_z(raw)), {})).accepted


# ---------------------------------------------------------------------------
# Property 16: real git
# ---------------------------------------------------------------------------

NAME_CHARS = st.characters(
    whitelist_categories=("Ll", "Lu", "Nd"), whitelist_characters=" '-_.,;=+@#$%&()[]{}~!^")
SEGMENT = st.text(NAME_CHARS, min_size=1, max_size=24).filter(
    lambda s: s not in (".", "..") and not s.endswith((".", " ")) and not s.startswith(" ")
    and s.split(".")[0].strip().casefold() not in {"con", "prn", "aux", "nul", "com1", "lpt1"}
    and s.casefold() != ".git")


@st.composite
def new_file_names(draw):
    names = []
    for _ in range(draw(st.integers(1, 5))):
        depth = draw(st.integers(0, 2))
        parts = [draw(SEGMENT) for _ in range(depth)] + [draw(SEGMENT)]
        name = "/".join(parts)
        if len(name) < 140:
            names.append(name)
    out, seen = [], set()
    for n in names:
        parts = n.split("/")
        prefixes = {"/".join(parts[:i]).casefold() for i in range(1, len(parts) + 1)}
        if prefixes & seen or any(s.startswith(n.casefold() + "/") for s in seen):
            continue
        seen |= prefixes
        out.append(n)
    return out


def _git_bytes(repo: Path, *args: str) -> bytes:
    """git output as bytes again. The drawn names are valid Unicode, so the UTF-8 text that
    ``world.git`` reads (errors="replace") re-encodes to the exact bytes git wrote."""
    out = world.git(repo, *args).stdout
    assert "\ufffd" not in out
    return out.encode("utf-8")


# Feature: hardener, Property 16: The status parser reads every path git reports
@REAL_GIT
@given(new_file_names())
def test_property_16_status_parser_reads_every_path_git_reports(names):
    repo, _sha = world.make_repo({"README.md": b"x\n"})
    try:
        for n in names:
            target = repo / n
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"x = 1\n")
        raw = _git_bytes(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all")
        got = A.parse_status_z(raw)
        assert sorted(e.path for e in got) == sorted(names)
        assert {e.code for e in got} == {"??"}
        assert all(e.orig_path is None for e in got)
    finally:
        _gitutil.remove_tree(repo)


def test_property_16_example_rename_is_read_with_its_original():
    repo, _sha = world.make_repo({"old name.py": b"x = 1\n"})
    try:
        world.git(repo, "mv", "old name.py", "new name.py")
        raw = _git_bytes(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all")
        assert A.parse_status_z(raw) == [A.StatusEntry("R ", "new name.py", "old name.py")]
    finally:
        _gitutil.remove_tree(repo)


# ---------------------------------------------------------------------------
# check_diff_paths
# ---------------------------------------------------------------------------


def real_diff(files):
    """The diff git itself computes for new files, in a throwaway repository."""
    repo, _sha = world.make_repo({"readme.md": b"x\n"})
    try:
        for name, data in files.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_bytes(data)
        world.git(repo, "add", "--intent-to-add", "--", *files)
        return world.git(repo, "-c", "core.autocrlf=false", "diff", "--no-color", "--no-ext-diff",
                         "--no-textconv", "HEAD", "--", *files).stdout
    finally:
        _gitutil.remove_tree(repo)


def test_check_diff_paths_accepts_what_git_computes():
    text = real_diff({"tests/test_new.py": VALID, "tests/sub/test_two.py": b"def test_b():\n    pass\n"})
    assert "new file mode 100644" in text
    assert A.check_diff_paths(text, BASE, stand_in_is_test_path) is None


def test_check_diff_paths_refuses_other_header_kinds_and_bad_paths():
    good = real_diff({"tests/test_new.py": VALID})
    refuse = lambda t: A.check_diff_paths(t, BASE, stand_in_is_test_path)  # noqa: E731
    assert refuse("") == "no file in the diff"
    assert refuse("junk\n" + good).startswith("text before")
    assert "unexpected header line" in refuse(good.replace("new file mode 100644", "new file mode 100755"))
    assert "unexpected header line" in refuse(good.replace("new file mode 100644", "deleted file mode 100644"))
    assert "unexpected header line" in refuse(good.replace(
        "new file mode 100644\n", "new file mode 100644\nrename from x\n"))
    assert "missing" in refuse(good.replace("new file mode 100644\n", ""))
    assert "outside the tests folder" in refuse(good.replace("tests/test_new.py", "src/app.py"))
    assert "rename or copy" in refuse(good.replace("a/tests/test_new.py", "a/tests/test_old.py", 1))
    assert "unexpected diff header" in refuse(good.replace("diff --git a/tests/test_new.py", 'diff --git "a/tests/test_new.py"', 1))
    assert "exists in the base commit" in refuse(good.replace("test_new", "test_old"))
    assert "unexpected header line" in refuse(good.replace("--- /dev/null", "GIT binary patch"))
    assert "repeated" in refuse(good + good)
    assert "conftest" in refuse(good.replace("tests/test_new.py", "tests/conftest.py"))
    assert A.check_diff_paths(good, BASE, lambda p: False) == "tests/test_new.py: not a test path"
    assert A.check_diff_paths(None, BASE, stand_in_is_test_path) == "no file in the diff"  # type: ignore[arg-type]




# ---------------------------------------------------------------------------
# the dependency source, the import-time allowlist and the static listing (design H14)
# ---------------------------------------------------------------------------


def test_an_unset_dependency_source_refuses_the_attempt_and_is_never_read_as_nothing():
    base = A.BaseFacts("tests", BASE.base_paths, ALLOWED)  # base_py defaults to None
    assert base.base_py is None
    v = check(attempt("tests/test_new.py"), base)
    assert (v.accepted, v.empty, v.reason) == (False, False, "dependency source not available")
    # "no test written" still comes first: with no entry there is nothing to read the source for.
    assert check(A.Attempt((), {}), base).reason == "no test written"


@pytest.mark.parametrize("source,line,construct", [
    ("import os\nx = os.getcwd()\n\n\ndef test_a():\n    assert True\n", 2, "call of os.getcwd"),
    ("import os\n\n\ndef test_a(*, d=os.getcwd()):\n    assert True\n", 4, "default value"),
    ("def __getattr__(name):\n    return 1\n\n\ndef test_a():\n    assert True\n", 1, "dunder name"),
    ("if True:\n    pass\n\n\ndef test_a():\n    assert True\n", 1, "if statement"),
])
def test_the_import_time_allowlist_refusal_names_file_line_and_construct(source, line, construct):
    v = check(attempt("tests/test_new.py", data=source.encode("utf-8")))
    assert not v.accepted and v.first_path == "tests/test_new.py"
    assert v.reason.startswith(f"tests/test_new.py:{line}: ")
    assert construct in v.reason and "import-time allowlist" in v.reason


def test_function_bodies_are_judged_by_the_body_allowlist_and_the_forbidden_constructs_and_imports_apply():
    body = "import os\n\n\ndef test_a():\n    print(os.getcwd())\n    assert len([1]) == 1\n"
    assert check(attempt("tests/test_new.py", data=body.encode("utf-8"))).accepted
    # Requirement 22.13 (round 4): code given as a string, in a body, is the capability that no check inside
    # the test process can decide (the copy a test writes itself), so the body allowlist refuses it before a run.
    string_code = "def test_a():\n    assert eval('1+1') == 2\n".replace("'","'")
    refused = check(attempt("tests/test_new.py", data=string_code.encode("utf-8")))
    assert not refused.accepted and "body allowlist" in refused.reason
    skip = "import pytest\n\n\ndef test_a():\n    pytest.skip('x')\n"
    assert "forbidden construct" in check(attempt("tests/test_new.py", data=skip.encode("utf-8"))).reason
    bad = "def test_a():\n    import notallowed\n"
    assert "not allowed" in check(attempt("tests/test_new.py", data=bad.encode("utf-8"))).reason


LISTED = """\
import unittest

import pytest
from hypothesis import given, strategies as st


def helper():
    return 1


@pytest.fixture
def fx():
    return 1


def test_plain():
    assert helper()


@pytest.mark.parametrize("v", [1, 2])
def test_param(v):
    assert v


@given(st.integers())
def test_prop(x):
    assert isinstance(x, int)


async def test_async():
    assert True


class TestOuter:
    def test_method(self):
        assert True

    class TestInner:
        def test_inner(self):
            assert True


class TestWithInit:
    def __init__(self):
        pass

    def test_never_collected(self):
        assert True


class Other:
    def test_hidden(self):
        assert True


class CaseByAnyName(unittest.TestCase):
    def test_u(self):
        self.assertTrue(True)


class OnlyRunTest(unittest.TestCase):
    def runTest(self):
        self.assertTrue(True)
"""


def test_the_listing_names_node_id_file_line_and_given_of_every_collectable_test():
    out = A.listed_tests({"tests/test_x.py": LISTED.encode("utf-8")})
    got = {t.node_id: (t.line, t.given) for t in out}
    assert got == {
        "tests/test_x.py::test_plain": (16, False),
        "tests/test_x.py::test_param": (20, False),  # the first decorator's line
        "tests/test_x.py::test_prop": (25, True),
        "tests/test_x.py::test_async": (30, False),
        "tests/test_x.py::TestOuter::test_method": (35, False),
        "tests/test_x.py::TestOuter::TestInner::test_inner": (39, False),
        "tests/test_x.py::CaseByAnyName::test_u": (57, False),
        "tests/test_x.py::OnlyRunTest::runTest": (62, False),
    }
    assert all(t.file == "tests/test_x.py" for t in out)


def test_the_listing_resolves_given_through_the_files_own_imports_and_a_fixture_is_not_a_test():
    src = ("import hypothesis as h\nimport hypothesis.strategies as s\nimport pytest as pt\n\n\n"
           "@pt.fixture\ndef test_fixture():\n    return 1\n\n\n"
           "@h.given(s.integers())\ndef test_a(x):\n    assert True\n")
    out = A.listed_tests({"tests/test_x.py": src.encode("utf-8")})
    # pytest never collects a fixture, even one named test_*, so the listing does not hold it (H14)
    assert [(t.node_id, t.line, t.given) for t in out] == [("tests/test_x.py::test_a", 11, True)]
    fixture = "import pytest as pt\n\n\n@pt.fixture\ndef fx():\n    return 1\n\n\ndef test_a(fx):\n    assert fx\n"
    verdict = check(attempt("tests/test_new.py", data=fixture.encode("utf-8")))
    assert verdict.accepted is True, verdict
    assert [x.node_id for x in verdict.listed] == ["tests/test_new.py::test_a"]


def test_listed_tests_returns_a_reason_for_a_file_it_cannot_read():
    assert "not valid UTF-8" in A.listed_tests({"tests/test_x.py": b"\xff"})
    assert "does not parse" in A.listed_tests({"tests/test_x.py": b"def ("})
    assert A.listed_tests({}) == ()


def test_a_file_whose_tests_the_listing_cannot_name_is_refused_with_no_test_listed():
    src = "class Other:\n    value = 1\n\n\ndef test_x():\n    pass\n"
    only_class = "class TestEmpty:\n    value = 1\n"
    v = check(attempt("tests/test_new.py", data=only_class.encode("utf-8")))
    assert (v.accepted, v.reason) == (False, "no test listed")
    assert check(attempt("tests/test_new.py", data=src.encode("utf-8"))).accepted