"""The pure boundary planner takes only fully qualified, canonical path spellings.

The planner stays pure: these cases never touch the disk. Whether a path really is what
it says (links, junctions, identity) is checked at the I/O boundary, not here. Spellings that
``normpath`` keeps but that are aliases on the platform (a POSIX leading ``//``; on Windows a
component ending in a dot or space, device names, streams, device and UNC namespaces) are
refused as well; normal fully qualified paths stay accepted.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from redrabbit.hardener.isolation import plan_boundary

WIN = sys.platform == "win32"
ANCHOR = Path(Path.cwd().anchor)
GOOD = str(ANCHOR / "run")


def _plan(**over):
    base = dict(interpreter_roots=[], system_roots=[], tree=str(ANCHOR / "run" / "tree"),
                scratch=str(ANCHOR / "run" / "scratch"), private=str(ANCHOR / "run" / "private"),
                forbidden_locations=[])
    base.update(over)
    return plan_boundary(**base)


def _bad_spellings():
    sep = os_sep = "\\" if WIN else "/"
    bad = [
        "relative" + sep + "tree",
        "tree",
        "." + sep + "tree",
        GOOD + sep + ".." + sep + "other",
        GOOD + sep + "." + sep + "tree",
        GOOD + sep + sep + "tree",
        GOOD + sep + "tree" + sep,
    ]
    if WIN:
        bad += ["C:relative", "C:tree\\x", "\\rooted\\without\\drive", "C:/forward/slash", "C:\\mixed/slash"]
        # Spellings that normpath keeps but that name another file or a device: a component
        # ending in a dot or a space (Windows drops them), DOS device names, a stream name, the
        # device namespaces, malformed UNC roots, and characters Windows refuses. An ordinary
        # canonical UNC share path (\\server\share\x, also \\server\share$\x) is NOT here: it is
        # accepted (see ``_unc_good``); whether it is the same place as a drive path is for the I/O boundary.
        bad += [
            GOOD + "\\tree.", GOOD + "\\tree ", GOOD + "\\tree.\\x", GOOD + "\\tree \\x", GOOD + "\\tree..",
            GOOD + "\\NUL", GOOD + "\\con.txt", GOOD + "\\COM1", GOOD + "\\lpt9.log", GOOD + "\\CONIN$",
            GOOD + "\\aux .d", GOOD + "\\COM\u00b9", GOOD + "\\tree:stream", GOOD + "\\tree::$DATA",
            GOOD + "\\a*b", GOOD + "\\a?b", GOOD + '\\a"b', GOOD + "\\a<b", GOOD + "\\a>b", GOOD + "\\a|b",
            GOOD + "\\a\x01b", "\\\\?\\C:\\run\\tree", "\\\\.\\C:\\run\\tree", "\\\\?\\UNC\\server\\share\\run",
            "\\\\?\\Volume{00000000-0000-0000-0000-000000000000}\\run",
            "\\\\.\\pipe\\name", "C:", "1:\\run",
        ] + _unc_bad()
    else:
        # POSIX leaves a leading "//" implementation-defined, and normpath keeps exactly two.
        bad += ["//run/tree", "//" + "run"]
    return bad


def _unc_good():
    """Ordinary, fully qualified, canonical UNC share paths (accepted on Windows)."""
    return [
        "\\\\server\\share\\python", "\\\\server\\share\\", "\\\\server\\share\\a\\b c\\d.e", "\\\\SERVER\\Share\\Py",
        "\\\\server.example.com\\share\\x", "\\\\10.0.0.5\\share\\x", "\\\\srv\\share$\\x", "\\\\srv\\C$\\run",
        "\\\\localhost\\C$\\run", "\\\\srv\\share-1\\v1.2\\.venv", "\\\\srv\\na\u00efve\\x",
    ]


def _unc_bad():
    """Device namespaces, malformed roots and ambiguous UNC spellings (refused on Windows)."""
    return [
        "\\\\server", "\\\\server\\", "\\\\server\\share", "\\\\\\server\\share\\x", "\\\\server\\\\share\\x",
        "\\\\server\\share\\\\x", "\\\\server\\share\\x\\", "\\\\server\\share\\..\\x", "\\\\server\\share\\.\\x",
        "//server/share/x", "\\\\server/share\\x", "\\\\server\\share/x", "\\\\server.\\share\\x", "\\\\server \\share\\x",
        "\\\\server\\share.\\x", "\\\\server\\share \\x", "\\\\server\\share\\x.", "\\\\server\\share\\x ",
        "\\\\server\\sh*are\\x", "\\\\ser?ver\\share\\x", "\\\\server\\C:\\x", "\\\\server\\share\\NUL",
        "\\\\server\\share\\x:stream", "\\\\?\\server\\share\\x", "\\\\?\\\\share\\x", "\\\\.\\share\\x",
        "\\\\..\\share\\x", "\\\\.\\C:\\x", "\\\\?\\C:\\x", "\\\\?\\UNC\\server\\share\\x", "\\\\.\\UNC\\server\\share\\x",
        "\\\\?\\GLOBALROOT\\Device\\x", "\\\\.\\pipe\\x",
    ]


def _good_spellings():
    if WIN:
        return [
            "C:\\Program Files\\Python312", "C:\\Users\\me\\AppData\\Local\\Temp\\rr-proof-ab_12\\p1\\tree",
            "c:\\run\\lower-case-drive", "C:\\run\\v1.2\\x", "C:\\run\\.venv", "C:\\run\\ leading space",
            "C:\\run\\console", "C:\\run\\nul2", "C:\\run\\COM10", "C:\\run\\auxiliary.d", "C:\\run\\na\u00efve",
            "C:\\", "D:\\data\\x",
        ] + _unc_good()
    return [
        "/usr/lib/python3.12", "/tmp/rr-proof-ab_12/p1/tree", "/home/u/.venv", "/run/tree.", "/run/tree ",
        "/run/a:b", "/run/NUL", "/run/con.txt", "/run/na\u00efve", "/",
    ]


@pytest.mark.parametrize("field", ["tree", "scratch", "private"])
@pytest.mark.parametrize("bad", _bad_spellings())
def test_scalar_paths_must_be_canonical_and_absolute(field, bad):
    plan = _plan(**{field: bad})
    assert plan.refused.startswith("invalid path in boundary plan")
    assert plan.read_roots == () and plan.rw_roots == ()


@pytest.mark.parametrize("field", ["interpreter_roots", "system_roots", "forbidden_locations"])
@pytest.mark.parametrize("bad", _bad_spellings())
def test_list_paths_must_be_canonical_and_absolute(field, bad):
    plan = _plan(**{field: [GOOD + "x", bad]})
    assert plan.refused.startswith("invalid path in boundary plan")
    assert plan.read_roots == () and plan.rw_roots == ()


@pytest.mark.parametrize("field", ["interpreter_roots", "system_roots", "forbidden_locations", "tree", "scratch", "private"])
@pytest.mark.parametrize("good", _good_spellings())
def test_legitimate_fully_qualified_spellings_stay_accepted(field, good):
    plan = _plan(**{field: [good] if field.endswith(("_roots", "_locations")) else good})
    assert not plan.refused.startswith("invalid path"), plan.refused


def test_fully_qualified_canonical_paths_are_accepted():
    plan = _plan(interpreter_roots=[str(ANCHOR / "opt" / "py")], system_roots=[str(ANCHOR / "usr")])
    assert plan.refused == ""


def test_repo_local_interpreter_stays_refused():
    repo = ANCHOR / "work" / "repo"
    plan = _plan(interpreter_roots=[str(repo / ".venv")], forbidden_locations=[str(repo)])
    assert plan.refused.startswith("read root holds forbidden location")


def test_planner_does_not_look_at_the_disk(tmp_path, monkeypatch):
    import os

    def boom(*a, **k):
        raise AssertionError("the pure planner touched the disk")

    for name in ("stat", "lstat", "scandir", "listdir", "open"):
        monkeypatch.setattr(os, name, boom)
    monkeypatch.setattr(os.path, "realpath", boom)
    assert _plan().refused == ""


# --- ordinary canonical UNC share paths ---------------------------------------------------------
# An earlier planner (the hardener-judges worktree) accepted \\server\share\python. A UNC path is a
# fully qualified, canonical path; only device namespaces, malformed roots and ambiguous spellings
# are refused. Whether a UNC path and a drive path or a mapped drive are one place is a question
# for the I/O boundary, which has to refuse what it cannot prove; the pure planner only reads text.

windows_only = pytest.mark.skipif(not WIN, reason="UNC share paths are a Windows spelling")
SHARE = "\\\\srv\\share"


@windows_only
@pytest.mark.parametrize("unc", _unc_good())
@pytest.mark.parametrize("field", ["tree", "scratch", "private"])
def test_a_canonical_unc_path_is_accepted_as_a_scalar(field, unc):
    plan = _plan(**{field: unc})
    assert not plan.refused.startswith("invalid path"), plan.refused


@windows_only
@pytest.mark.parametrize("unc", _unc_good())
@pytest.mark.parametrize("field", ["interpreter_roots", "system_roots", "forbidden_locations"])
def test_a_canonical_unc_path_is_accepted_in_a_list(field, unc):
    plan = _plan(**{field: [GOOD + "x", unc]})
    assert not plan.refused.startswith("invalid path"), plan.refused


@windows_only
def test_a_plan_made_only_of_unc_paths_is_accepted_with_the_scratch_alone_writable():
    plan = _plan(interpreter_roots=[SHARE + "\\python"], system_roots=[SHARE + "\\sys"],
                 tree=SHARE + "\\run\\tree", scratch=SHARE + "\\run\\scratch", private=SHARE + "\\run\\private",
                 forbidden_locations=[SHARE + "\\home"])
    assert plan.refused == ""
    assert plan.rw_roots == (Path(SHARE + "\\run\\scratch"),)
    assert Path(SHARE + "\\python") in plan.read_roots and Path(SHARE + "\\home") in plan.forbidden_locations


@windows_only
@pytest.mark.parametrize("child,parent", [
    (SHARE + "\\work\\repo\\.venv", SHARE + "\\work"),
    ("\\\\SRV\\SHARE\\Work\\Repo\\.venv", SHARE + "\\work"),  # the case of server, share and names is ignored
    (SHARE + "\\work\\repo\\.venv", "\\\\Srv\\Share\\WORK\\REPO"),
    (SHARE + "\\work", SHARE + "\\"),  # a path below the share root
])
def test_unc_parent_and_child_overlap_is_found_without_regard_to_case(child, parent):
    assert _plan(interpreter_roots=[child], forbidden_locations=[parent]).refused.startswith(
        "read root holds forbidden location")
    assert _plan(interpreter_roots=[parent], forbidden_locations=[child]).refused.startswith(
        "read root holds forbidden location")


@windows_only
def test_a_unc_scratch_inside_the_tree_or_a_forbidden_location_is_refused():
    assert _plan(tree=SHARE + "\\run\\tree", scratch=SHARE + "\\RUN\\Tree\\scratch").refused.startswith(
        "scratch is not private")
    assert _plan(scratch=SHARE + "\\run\\scratch", forbidden_locations=[SHARE + "\\RUN"]).refused.startswith(
        "scratch is not private")
    assert _plan(scratch=SHARE + "\\run\\scratch", private=SHARE + "\\run\\scratch").refused.startswith(
        "scratch is not private")


@windows_only
def test_unc_siblings_and_other_shares_do_not_overlap():
    assert _plan(interpreter_roots=[SHARE + "\\a"], forbidden_locations=[SHARE + "\\b"]).refused == ""
    assert _plan(interpreter_roots=[SHARE + "\\a"], forbidden_locations=[SHARE + "\\ab"]).refused == ""
    assert _plan(interpreter_roots=["\\\\srv\\other\\a"], forbidden_locations=[SHARE + "\\a"]).refused == ""
    assert _plan(interpreter_roots=["\\\\srv2\\share\\a"], forbidden_locations=[SHARE + "\\a"]).refused == ""
    assert _plan(interpreter_roots=["C:\\a"], forbidden_locations=[SHARE + "\\a"]).refused == ""  # equivalence: later


@windows_only
@pytest.mark.parametrize("bad", _unc_bad())
def test_malformed_or_ambiguous_unc_and_device_spellings_stay_refused(bad):
    for plan in (_plan(tree=bad), _plan(system_roots=[bad]), _plan(forbidden_locations=[bad])):
        assert plan.refused.startswith("invalid path in boundary plan")
        assert plan.read_roots == () and plan.rw_roots == ()


@windows_only
def test_a_unc_plan_does_not_look_at_the_disk(monkeypatch):
    import os

    def boom(*a, **k):
        raise AssertionError("the pure planner touched the disk")

    with monkeypatch.context() as mp:  # patched only while the planner runs, so a failure can be reported
        for name in ("stat", "lstat", "scandir", "listdir", "open"):
            mp.setattr(os, name, boom)
        mp.setattr(os.path, "realpath", boom)
        plan = _plan(tree=SHARE + "\\run\\tree", scratch=SHARE + "\\run\\scratch", private=SHARE + "\\run\\private")
    assert plan.refused == ""


def _as_windows(monkeypatch):
    """Let the planner's path rules run as on Windows, whatever the host (text only, no disk)."""
    import ntpath
    import os
    from types import SimpleNamespace

    from redrabbit.hardener import isolation

    monkeypatch.setattr(isolation, "os", SimpleNamespace(name="nt", path=ntpath, fspath=os.fspath))
    return isolation


@pytest.mark.parametrize("good", _unc_good() + ["C:\\run", "C:\\", "d:\\x\\y"])
def test_the_windows_rules_accept_drive_and_ordinary_unc_paths_on_any_host(monkeypatch, good):
    isolation = _as_windows(monkeypatch)
    assert str(isolation._path(good)) == good


@pytest.mark.parametrize("bad", _unc_bad() + [
    "C:run", "C:", "\\run", "run", "C:\\run\\", "C:/run", "\\\\?\\C:\\run", "C:\\run\\tree.", "C:\\run\\NUL"])
def test_the_windows_rules_refuse_malformed_and_ambiguous_paths_on_any_host(monkeypatch, bad):
    isolation = _as_windows(monkeypatch)
    with pytest.raises(ValueError):
        isolation._path(bad)
