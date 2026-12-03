"""A venv interpreter inside the Windows boundary (Requirement 23, task 7.1).

Fakes only. ``NativeLayer._icacls`` is replaced by canned ``icacls`` text and every effect of the
layer by a recorder, and the self-test runs with a fake runner. Nothing here creates an AppContainer
profile, runs ``icacls`` or reads ``RR_NATIVE_WINDOWS_ISOLATION``; the real run is a Driver step. The
gate of the real-boundary tests (Requirement 23.6) is checked by reading their source with ``ast``:
neither file is imported or run here.

The canned paths are invented (``D:\\proj``, ``D:\\py``) and no real user name is written here.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.hardener import isolation, proofarea
from redrabbit.hardener import isolation_windows as wn

VENV = "D:\\proj\\.venv"
SITE = "D:\\proj\\.venv\\Lib\\site-packages"
BASE = "D:\\py\\Python312"
BASE_LIB = "D:\\py\\Python312\\Lib"

# A venv folder as the driver found it: stale package SIDs of earlier runs, one of them starting
# with ``S-1-15-2-1``, an inherited deny of delete-child for Everyone, and no ALL APPLICATION PACKAGES.
STALE = (
    VENV + " S-1-15-2-1427316528-1239183412-2390815126-3393913371-2512314112-3118162937-4097225381:(OI)(CI)(RX)\n"
    "              S-1-15-2-2870021771-3518340318-1220153217-3123104155-1735161214-2187004518-2221231131:(OI)(CI)(M)\n"
    "              Everyone:(I)(CI)(DENY)(DC)\n"
    "              NT AUTHORITY\\SYSTEM:(I)(OI)(CI)(F)\n"
    "              BUILTIN\\Administrators:(I)(OI)(CI)(F)\n"
    "              DESKTOP-X\\owner:(I)(OI)(CI)(F)\n"
    "\n"
    "Successfully processed 1 files; Failed processing 0 files\n"
)

# An interpreter under Program Files: the folder itself and, inherit-only, everything below it.
PROGRAM_FILES = (
    BASE + " NT SERVICE\\TrustedInstaller:(I)(F)\n"
    "                 NT AUTHORITY\\SYSTEM:(I)(OI)(CI)(IO)(F)\n"
    "                 APPLICATION PACKAGE AUTHORITY\\ALL APPLICATION PACKAGES:(I)(RX)\n"
    "                 APPLICATION PACKAGE AUTHORITY\\ALL APPLICATION PACKAGES:(I)(OI)(CI)(IO)(GR,GE)\n"
    "\n"
    "Successfully processed 1 files; Failed processing 0 files\n"
)


def _acl(*entries: str, path: str = VENV) -> str:
    lines = [path + " " + entries[0], *("    " + e for e in entries[1:])]
    return "\n".join([*lines, "", "Successfully processed 1 files; Failed processing 0 files", ""])


# --- the grant decision counts only ALL APPLICATION PACKAGES ------------------------------------------

def test_a_stale_package_sid_that_starts_with_the_all_packages_sid_does_not_count():
    assert wn.app_packages_can_read_text(STALE, is_dir=True, path=VENV) is False


SPACED = "C:\\Program Files\\Python312"


@pytest.mark.parametrize("text, path", [
    (PROGRAM_FILES, BASE),
    (PROGRAM_FILES.replace(BASE + " ", SPACED + " "), SPACED),  # a path with a space on the first line
    (_acl("APPLICATION PACKAGE AUTHORITY\\ALL APPLICATION PACKAGES:(I)(OI)(CI)(RX)", path=SPACED), SPACED),
    (_acl("APPLICATION PACKAGE AUTHORITY\\ALL APPLICATION PACKAGES:(I)(OI)(CI)(RX)"), VENV),
    (_acl("ALL APPLICATION PACKAGES:(OI)(CI)(F)"), VENV),
    (_acl("S-1-15-2-1:(OI)(CI)(RX)"), VENV),
    (_acl("S-1-15-2-1:(RX)", "S-1-15-2-1:(OI)(CI)(IO)(GA)"), VENV),
])
def test_an_exact_all_packages_entry_that_reaches_the_folder_and_everything_below_counts(text, path):
    assert wn.app_packages_can_read_text(text, is_dir=True, path=path) is True


# The hostile entries of the round 3 review: a deny inside the rights group, a word the parse does not
# know, and a principal that only ends in the name. Each is tried as the first entry (after the path)
# and as an indented entry below another principal.
HOSTILE_ENTRIES = [
    "ALL APPLICATION PACKAGES:(OI)(CI)(DENY,RX)",
    "ALL APPLICATION PACKAGES:(OI)(CI)(RX,DENY)",
    "APPLICATION PACKAGE AUTHORITY\\ALL APPLICATION PACKAGES:(OI)(CI)(DENY,RX)",
    "ALL APPLICATION PACKAGES:(OI)(CI)(DENY)",
    "ALL APPLICATION PACKAGES:(OI)(CI)(RX,QQ)",
    "ALL APPLICATION PACKAGES:(OI)(CI)(ZZ)(RX)",
    "ALL APPLICATION PACKAGES:(OI,CI)(RX)",
    "ALL APPLICATION PACKAGES:(OI)(CI)(RX)(F)",
    "EVIL\\ALL APPLICATION PACKAGES:(OI)(CI)(RX)",
    "DOM\\x ALL APPLICATION PACKAGES:(OI)(CI)(RX)",
    "xAPPLICATION PACKAGE AUTHORITY\\ALL APPLICATION PACKAGES:(OI)(CI)(RX)",
    "EVIL\\APPLICATION PACKAGE AUTHORITY\\ALL APPLICATION PACKAGES:(OI)(CI)(RX)",
    "EVIL\\S-1-15-2-1:(OI)(CI)(RX)",
    "x S-1-15-2-1:(OI)(CI)(RX)",
]


@pytest.mark.parametrize("entry", HOSTILE_ENTRIES)
def test_a_hostile_entry_alone_does_not_count(entry):
    assert wn.app_packages_can_read_text(_acl(entry), is_dir=True, path=VENV) is False
    assert wn.app_packages_can_read_text(_acl("NT AUTHORITY\\SYSTEM:(OI)(CI)(F)", entry),
                                         is_dir=True, path=VENV) is False
    assert wn.app_packages_can_read_text(_acl(entry), is_dir=False, path=VENV) is False


@pytest.mark.parametrize("entry", HOSTILE_ENTRIES)
def test_a_hostile_entry_next_to_a_good_one_ends_the_check(entry):
    good = "APPLICATION PACKAGE AUTHORITY\\ALL APPLICATION PACKAGES:(OI)(CI)(RX)"
    assert wn.app_packages_can_read_text(_acl(good, entry), is_dir=True, path=VENV) is False
    assert wn.app_packages_can_read_text(_acl(entry, good), is_dir=True, path=VENV) is False


def test_the_first_line_must_start_with_the_path_that_was_asked_about():
    text = _acl("ALL APPLICATION PACKAGES:(OI)(CI)(RX)", path="D:\\other")
    assert wn.app_packages_can_read_text(text, is_dir=True, path=VENV) is False
    # without the path, the first entry cannot be told apart from a principal that ends in the name
    assert wn.app_packages_can_read_text("ALL APPLICATION PACKAGES:(OI)(CI)(RX)\n", is_dir=True,
                                         path=VENV) is False


@pytest.mark.parametrize("text", [
    _acl("S-1-15-2-12:(OI)(CI)(RX)"),  # another package SID
    _acl("APPLICATION PACKAGE AUTHORITY\\ALL APPLICATION PACKAGES:(OI)(CI)(DENY)(RX)"),
    _acl("ALL APPLICATION PACKAGES:(OI)(CI)(RX)", "ALL APPLICATION PACKAGES:(OI)(CI)(DENY)(R)"),
    _acl("ALL APPLICATION PACKAGES:(OI)(CI)(IO)(RX)"),  # not the folder itself
    _acl("ALL APPLICATION PACKAGES:(RX)"),  # the folder only, nothing below
    _acl("ALL APPLICATION PACKAGES:(CI)(RX)"),  # no file below
    _acl("ALL APPLICATION PACKAGES:(OI)(CI)(NP)(RX)"),  # one level only
    _acl("ALL APPLICATION PACKAGES:(OI)(CI)(R)"),  # no execute
    _acl("ALLE ANWENDUNGSPAKETE:(OI)(CI)(RX)"),  # a localized name is not known: grant
    _acl("Everyone:(OI)(CI)(RX)"),
    "",
    "garbage without an entry\n",
])
def test_any_other_entry_does_not_count_and_the_root_is_granted(text):
    assert wn.app_packages_can_read_text(text, is_dir=True, path=VENV) is False


def test_a_file_needs_only_the_entry_on_itself():
    assert wn.app_packages_can_read_text(_acl("ALL APPLICATION PACKAGES:(I)(RX)"), is_dir=False,
                                         path=VENV) is True
    assert wn.app_packages_can_read_text(STALE, is_dir=False, path=VENV) is False


class _CannedLayer(wn.NativeLayer):
    """The real ``NativeLayer`` decision on canned ``icacls`` text; every effect is recorded instead."""

    def __init__(self, acls: dict[str, str]):
        super().__init__()
        self.acls = acls
        self.calls: list[tuple] = []
        self.live: dict[str, str] = {}

    def _icacls(self, args):  # the instance attribute shadows the static method
        if len(args) != 1:
            raise AssertionError("only a read of the ACL may reach icacls here")
        return self.acls.get(args[0], _acl("Everyone:(OI)(CI)(RX)", path=args[0]))

    def create_profile(self, name):
        self.calls.append(("create_profile", name))
        return "S-1-15-2-777"

    def delete_profile(self, name):
        self.calls.append(("delete_profile", name))

    def grant(self, path, sid, rights):
        self.calls.append(("grant", path, rights))
        self.live[path] = rights

    def revoke(self, path, sid):
        self.calls.append(("revoke", path))
        self.live.pop(path, None)

    def pid_alive(self, pid):
        return False

    def create_process(self, command, cwd, sid):
        self.calls.append(("create_process", list(command), cwd))
        return 0


def _plan(tmp_path):
    return {"run_id": "venv1", "interpreter_roots": [VENV, SITE, BASE, BASE_LIB], "system_roots": [],
            "read_roots": [str(tmp_path / "tree"), str(tmp_path / "judge")],
            "scratch": str(tmp_path / "scratch"), "cwd": str(tmp_path / "tree")}


def _acls():
    pf = PROGRAM_FILES.replace(BASE + " ", "{} ")
    return {VENV: STALE, SITE: STALE.replace(VENV + " ", SITE + " "),
            BASE: pf.format(BASE), BASE_LIB: pf.format(BASE_LIB)}


def test_the_native_layer_does_not_skip_a_venv_with_stale_package_entries():
    layer = _CannedLayer(_acls())
    assert layer.app_packages_can_read(VENV) is False
    assert layer.app_packages_can_read(BASE) is True


def test_the_native_layer_grants_a_root_whose_only_entry_is_a_look_alike_or_a_deny(tmp_path):
    acls = _acls()
    acls[BASE] = _acl("EVIL\\ALL APPLICATION PACKAGES:(OI)(CI)(RX)", path=BASE)
    acls[BASE_LIB] = _acl("ALL APPLICATION PACKAGES:(OI)(CI)(RX,DENY)", path=BASE_LIB)
    layer = _CannedLayer(acls)
    assert layer.app_packages_can_read(BASE) is False and layer.app_packages_can_read(BASE_LIB) is False
    granted = [path for path, _ in wn.grant_list(_plan(tmp_path), layer)]
    assert granted[:4] == [VENV, SITE, BASE, BASE_LIB]

def test_the_venv_and_its_site_packages_are_granted_read_and_nothing_wider(tmp_path):
    layer = _CannedLayer(_acls())
    plan = _plan(tmp_path)
    grants = wn.grant_list(plan, layer)
    assert grants == [(VENV, wn.RIGHTS_READ), (SITE, wn.RIGHTS_READ),
                      (str(tmp_path / "tree"), wn.RIGHTS_READ), (str(tmp_path / "judge"), wn.RIGHTS_READ),
                      (str(tmp_path / "scratch"), wn.RIGHTS_MODIFY)]
    roots = {*plan["interpreter_roots"], *plan["read_roots"], plan["scratch"]}
    assert {path for path, _ in grants} <= roots  # no parent, no home folder, no sync root
    assert [path for path, rights in grants if rights != wn.RIGHTS_READ] == [plan["scratch"]]


def test_every_venv_grant_is_journalled_and_removed(tmp_path):
    layer = _CannedLayer(_acls())
    journal = wn.Journal(str(tmp_path / "grants.json"))
    seen: list[list[str]] = []
    original = layer.grant

    def grant(path, sid, rights):
        seen.append(journal.outstanding("redrabbit-proof-venv1"))
        original(path, sid, rights)

    layer.grant = grant
    code, errors, facts = wn.run_sandboxed(_plan(tmp_path), ["python", "-c", "pass"], layer, journal)
    assert (code, errors, facts["grants"]) == (0, [], 5)
    assert [s[-1] for s in seen][:2] == [VENV, SITE]  # written before the grant is made
    assert layer.live == {} and journal.runs() == {}
    assert sorted(c[1] for c in layer.calls if c[0] == "grant") == sorted(c[1] for c in layer.calls
                                                                         if c[0] == "revoke")


# --- the self-test reason explains a probe that did not report ----------------------------------------

@pytest.fixture
def area():
    try:
        root = proofarea.new_run_root()
    except proofarea.ProofAreaError as exc:  # temp folder under OneDrive
        pytest.skip(str(exc))
    work = Path(tempfile.mkdtemp(prefix="rr-wt-winvenv-"))
    (work / "tests").mkdir()
    (work / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    try:
        yield proofarea.export_tree(root, work, proofarea.opaque_label())
    finally:
        proofarea.cleanup_run_root(root)
        shutil.rmtree(work, ignore_errors=True)


def _runner(returncode, stderr, stdout=""):
    def run(cmd, cwd, env, limit):
        marker = Path(cmd[cmd.index("--marker") + 1])
        marker.write_text(json.dumps({"ok": True, "cleanup_errors": []}), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr=stderr)
    return run


def _boundary(runner):
    return isolation.OsBoundary(origin_check_required=False, protect_supervisor=False,
                                platform_probe=lambda: ("appcontainer", "", "win32 test"),
                                runner=runner, platform_name="windows")


def _answer():
    from redrabbit.records import GateAnswer

    return GateAnswer(verdict="ESCAPED", gate="full", commands=[], exit_code=0, detail={})


def test_a_probe_that_did_not_report_shows_a_scrubbed_stderr_tail(area, monkeypatch):
    user = "zqxjv-qwvzt"
    monkeypatch.setenv("USERNAME", user)
    monkeypatch.setenv("USER", user)
    home = os.path.expanduser("~")
    stderr = ("noise " * 400 + "\r\n" + home + "\\.venv\\Scripts\\python.exe\r\nstarted by " + user
              + "\r\nNo pyvenv.cfg file\r\n")
    iso = _boundary(_runner(106, stderr)).start("base", area, SimpleNamespace(promise=SimpleNamespace(id="P1")))
    facts = iso.finish(_answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable"
    assert "the probe did not report (exit status 106)" in facts.self_test
    assert "No pyvenv.cfg file" in facts.self_test
    assert user not in facts.self_test and home not in facts.self_test
    assert ".venv" not in facts.self_test  # the rest of a path below the home folder goes too
    assert "\n" not in facts.self_test and "\r" not in facts.self_test
    tail = facts.self_test.split("stderr: ", 1)[1]
    assert len(tail) <= 160
    with pytest.raises(RuntimeError, match="No pyvenv.cfg file"):
        iso.wrap_command(["python", "-m", "pytest"], "run")  # still fail closed, and the reason says why


def test_a_probe_without_stderr_keeps_the_old_reason(area):
    iso = _boundary(_runner(3, "")).start("base", area, SimpleNamespace(promise=SimpleNamespace(id="P1")))
    facts = iso.finish(_answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable"
    assert facts.self_test.endswith("the probe did not report (exit status 3)")


@pytest.mark.parametrize("stderr", [
    "Cannot read 'Scripts\\pyvenv.cfg' below .venv/Lib\nNo pyvenv.cfg file\n",
    "a cut path: Last\\.venv\\Scripts\\python.exe\nNo pyvenv.cfg file",
])
def test_a_relative_or_cut_path_in_the_tail_is_replaced(stderr):
    tail = isolation._stderr_tail(stderr)
    assert tail.startswith("; stderr: ") and tail.endswith("No pyvenv.cfg file")
    assert "\\" not in tail and "/" not in tail and ".venv" not in tail


def test_a_tail_that_still_holds_a_user_name_is_left_out(monkeypatch):
    monkeypatch.setenv("USERNAME", "zqxjv-qwvzt")
    monkeypatch.setattr("redrabbit.hardener.output.scrub_identity", lambda text: text)  # a scrub that missed it
    assert isolation._stderr_tail("No pyvenv.cfg file for zqxjv-qwvzt\n") == ""
    assert isolation._stderr_tail("   \n") == "" and isolation._stderr_tail(None) == ""


# --- a path with spaces never leaks its plain words (round 3 review, blocker 1) ----------------------

FAKE_USER = "zqxjv-qwvzt"
FAKE_HOME = "C:\\Users\\" + FAKE_USER


@pytest.fixture
def fake_identity(monkeypatch):
    for key in ("USERNAME", "USER", "LOGNAME"):
        monkeypatch.setenv(key, FAKE_USER)
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, FAKE_HOME)


# A quoted string that holds a path is one path: the tail stays, without any word of the path.
@pytest.mark.parametrize("stderr, kept, secret", [
    ('  File "' + FAKE_HOME + '\\Sync - Contoso Ltd\\proj\\x.py", line 3\nNo pyvenv.cfg file\n',
     "No pyvenv.cfg file", ["Sync", "Contoso", "Ltd", "proj", FAKE_USER]),
    ("Access is denied: 'D:\\\\Clients\\\\Acme Corp Merger\\\\venv'\n", "Access is denied",
     ["Clients", "Acme", "Corp", "Merger", "venv"]),
    ("Access is denied: 'D:\\Clients\\Acme Corp Merger\\venv'\n", "Access is denied",
     ["Clients", "Acme", "Corp", "Merger", "venv"]),
    ('cannot open "D:/Projects/Project Falcon Secret/venv/pyvenv.cfg"\n', "cannot open",
     ["Projects", "Falcon", "Secret", "venv"]),
])
def test_a_quoted_path_with_spaces_is_one_path(fake_identity, stderr, kept, secret):
    tail = isolation._stderr_tail(stderr)
    assert tail.startswith("; stderr: ") and kept in tail and "<path>" in tail
    for word in secret:
        assert word not in tail


# An unquoted path that a space cuts, or a word between two path parts: the whole tail is left out.
@pytest.mark.parametrize("stderr", [
    '  File ' + FAKE_HOME + '\\Sync - Contoso Ltd\\proj\\x.py, line 3\nNo pyvenv.cfg file\n',
    "D:\\Projects\\Project Falcon Secret\\venv\nNo pyvenv.cfg file\n",
    "Access is denied: D:\\\\Clients\\\\Acme Corp Merger\\\\venv\n",
    "\\\\server\\share\\Acme Corp\\venv\n",
    "/srv/Acme Corp/venv\n",
    "cannot read .venv\\Project Falcon\\venv\n",
    "cannot read ~\\Project Falcon\n",
    "D:\\Clients\\Acme(Corp) Merger\\venv\n",
    "D:\\Clients\\Acme;Corp Merger\\venv\n",
    "unclosed 'D:\\Clients\\Acme Corp\\venv\n",
    'unclosed "D:\\Clients\\Acme Corp\\venv\n',
    FAKE_HOME + " Falcon .venv\\x\n",  # home, a word, then a second path part
])
def test_a_path_cut_by_a_space_leaves_the_whole_tail_out(fake_identity, stderr):
    assert isolation._stderr_tail(stderr) == ""


def test_a_cut_path_keeps_the_old_reason_in_the_self_test(area, fake_identity):
    stderr = "D:\\Projects\\Project Falcon Secret\\venv\nNo pyvenv.cfg file\n"
    iso = _boundary(_runner(106, stderr)).start("base", area, SimpleNamespace(promise=SimpleNamespace(id="P1")))
    facts = iso.finish(_answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable"
    assert facts.self_test.endswith("the probe did not report (exit status 106)")
    assert "Falcon" not in facts.self_test


def test_a_window_cut_inside_a_line_drops_that_line(fake_identity):
    head = "x" * 50 + " Acme Corp Merger\\venv'"
    stderr = head + "\nD:\\" + "a" * 3950 + "\nNo pyvenv.cfg file\n"  # the long path shrinks to <path>
    assert 1 <= len(stderr) - 4000 < 50  # the window starts inside the x's of the first line
    tail = isolation._stderr_tail(stderr)
    assert "Corp" not in tail and "Acme" not in tail and "Merger" not in tail


_WORD = st.text(alphabet="bcdfghjklmnpqrstvwxz", min_size=3, max_size=8).map(lambda w: "Qz" + w)


@given(start=st.sampled_from(["D:\\", "D:/", "\\\\srv\\", "/srv/", FAKE_HOME + "\\", ".venv\\", "~/"]),
       words=st.lists(_WORD, min_size=2, max_size=4), rest=st.lists(_WORD, min_size=0, max_size=2),
       sep=st.sampled_from(["\\", "/"]), quote=st.sampled_from(["", '"', "'"]),
       before=st.sampled_from(["", "Access is denied: ", "  File "]),
       after=st.sampled_from(["\n", ", line 3\n", " started\n", "\nNo pyvenv.cfg file\n"]))
@settings(max_examples=200, deadline=None)
def test_no_word_of_a_path_with_spaces_reaches_the_tail(start, words, rest, sep, quote, before, after):
    path = start + "Dir" + sep + " ".join(words) + "".join(sep + r for r in rest) + sep + "v.py"
    stderr = before + quote + path + quote + after
    with pytest.MonkeyPatch.context() as mp:
        for key in ("USERNAME", "USER", "LOGNAME"):
            mp.setenv(key, FAKE_USER)
        for key in ("HOME", "USERPROFILE"):
            mp.setenv(key, FAKE_HOME)
        tail = isolation._stderr_tail(stderr)
    for word in [*words, *rest, FAKE_USER]:
        assert word not in tail

# --- the real-boundary tests skip on Windows without the owner's switch (Requirement 23.6) -------------

TESTS = Path(__file__).resolve().parent


def test_the_gate_skips_only_on_windows_without_the_owner_switch():
    import _harden_world as world

    skipped = world.real_windows_boundary_skipped
    assert skipped("win32", {}) is True
    assert skipped("win32", {"RR_NATIVE_WINDOWS_ISOLATION": "0"}) is True
    assert skipped("win32", {"RR_NATIVE_WINDOWS_ISOLATION": "yes"}) is True
    assert skipped("win32", {"RR_NATIVE_WINDOWS_ISOLATION": "1"}) is False
    for platform in ("linux", "darwin"):
        assert skipped(platform, {}) is False
        assert skipped(platform, {"RR_NATIVE_WINDOWS_ISOLATION": "1"}) is False
    mark = world.needs_native_windows.mark
    assert mark.name == "skipif"
    assert bool(mark.args[0]) == skipped(sys.platform, os.environ)
    assert "RR_NATIVE_WINDOWS_ISOLATION=1" in mark.kwargs["reason"]


def _module(name: str) -> ast.Module:
    return ast.parse((TESTS / name).read_text(encoding="utf-8"))  # read only: never imported, never run


def _is_gate(node: ast.expr, local: str) -> bool:
    return ((isinstance(node, ast.Name) and node.id == local)
            or (isinstance(node, ast.Attribute) and node.attr == "needs_native_windows"
                and isinstance(node.value, ast.Name) and node.value.id == "world"))


def test_every_malicious_test_carries_the_gate():
    tree = _module("test_harden_isolation_malicious.py")
    local = next((alias.asname or alias.name for node in tree.body if isinstance(node, ast.ImportFrom)
                  and node.module == "_harden_world" for alias in node.names
                  if alias.name == "needs_native_windows"), None)
    assert local is not None, "needs_native_windows is not imported from _harden_world"
    marks = [node.value for node in tree.body if isinstance(node, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets)]
    assert len(marks) == 1, "one module-level pytestmark"
    value = marks[0]
    items = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
    assert any(_is_gate(item, local) for item in items)


def test_the_real_boundary_pipeline_test_carries_the_gate():
    tree = _module("test_harden_pipeline.py")
    found = [node for node in tree.body if isinstance(node, ast.FunctionDef)
             and node.name == "test_end_to_end_with_the_real_boundary_and_a_valid_stand_in_test"]
    assert len(found) == 1
    assert any(_is_gate(d, "needs_native_windows") for d in found[0].decorator_list)
