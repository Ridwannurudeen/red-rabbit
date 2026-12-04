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

    def session(self):  # no session lookup on the host: the job record needs a number
        return 1

    def inspect(self, path):  # a plain object that nothing changes (the real reads are tested elsewhere)
        return "plain"

    def inspect_root(self, path):
        return "plain"

    def identity(self, path):
        return ("canned", path)

    def hold(self, path):
        import contextlib

        return contextlib.nullcontext()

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
    assert granted[:2] == [VENV, BASE]  # SITE and BASE_LIB lie inside a granted root (Requirement 23.10)

def test_the_venv_is_granted_read_once_and_nothing_wider(tmp_path):
    layer = _CannedLayer(_acls())
    plan = _plan(tmp_path)
    grants = wn.grant_list(plan, layer)
    assert grants == [(VENV, wn.RIGHTS_READ),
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
    assert (code, errors, facts["grants"]) == (0, [], 4)
    assert [s[-1] for s in seen][:1] == [VENV]  # written before the grant is made
    assert layer.live == {} and journal.runs() == {}
    assert sorted(c[1] for c in layer.calls if c[0] == "grant") == sorted(c[1] for c in layer.calls
                                                                         if c[0] == "revoke")


# --- the self-test reason explains a probe that did not report ----------------------------------------

@pytest.fixture(autouse=True)
def _split_roots_allowed(monkeypatch):
    """These tests run the gate on this interpreter, a venv with a left-out base site-packages, and the explicit
    child grants around it. The shipped default refuses such a root (``wn.SPLIT_ROOTS`` is False until inheritance is
    secured through the mutation); that default is tested in ``test_harden_win_boundary8.py``."""
    monkeypatch.setattr(wn, "SPLIT_ROOTS", True)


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


# --- the stderr hint is a fixed phrase or nothing (Requirement 23.3, task 7.6) ------------------------
#
# Scrubbing free text lost to every new quoting trick (round 2 and round 3 reviews). The hint is now one
# phrase of a fixed allowlist of interpreter start-up messages, written by the gate, never text copied
# from standard error. Every hostile input of both reviews must give a fixed phrase or no hint at all.

PHRASES = (
    "No pyvenv.cfg file",
    "Fatal Python error: init_fs_encoding",
    "ModuleNotFoundError: No module named 'encodings'",
    "Access is denied",
    "The system cannot find the path specified",
)
HINTS = {"; stderr: " + phrase for phrase in PHRASES}
FAKE_USER = "zqxjv-qwvzt"
FAKE_HOME = "C:\\Users\\" + FAKE_USER


@pytest.fixture
def fake_identity(monkeypatch):
    for key in ("USERNAME", "USER", "LOGNAME"):
        monkeypatch.setenv(key, FAKE_USER)
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, FAKE_HOME)


def _expected(stderr: object) -> str:
    """The reference rule: the phrase whose occurrence ends last in the last 4000 characters, or ``""``."""
    if not isinstance(stderr, str):
        return ""
    window = stderr[-4000:]
    best, best_end = "", -1
    for phrase in PHRASES:
        at = window.rfind(phrase)
        if at >= 0 and at + len(phrase) > best_end:
            best, best_end = phrase, at + len(phrase)
    return "; stderr: " + best if best else ""


def test_the_allowlist_is_the_fixed_list_of_the_requirement():
    assert tuple(isolation._STDERR_HINTS) == PHRASES


def test_the_path_scrub_of_the_old_tail_is_gone():
    from redrabbit.hardener import output

    for name in ("_QUOTED", "_BETWEEN", "_PATH_END", "_SEPARATED", "_HOME_REST", "_CONTROL", "_quoted_path",
                 "_TAIL_LIMIT"):
        assert not hasattr(isolation, name), name
    for name in ("scrub_identity", "holds_private"):
        assert not hasattr(output, name) and name not in output.__all__, name
    assert isolation._no_paths("C:\\x\\y") == "<path>"  # the record path scrub stays, for other reasons


def test_a_probe_that_did_not_report_shows_the_fixed_phrase(area, fake_identity):
    stderr = ("noise " * 400 + "\r\n" + FAKE_HOME + "\\.venv\\Scripts\\python.exe\r\nstarted by " + FAKE_USER
              + "\r\nNo pyvenv.cfg file\r\n")
    iso = _boundary(_runner(106, stderr)).start("base", area, SimpleNamespace(promise=SimpleNamespace(id="P1")))
    facts = iso.finish(_answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable"
    assert facts.self_test.endswith("the probe did not report (exit status 106); stderr: No pyvenv.cfg file")
    assert FAKE_USER not in facts.self_test and ".venv" not in facts.self_test and "noise" not in facts.self_test
    with pytest.raises(RuntimeError, match="No pyvenv.cfg file"):
        iso.wrap_command(["python", "-m", "pytest"], "run")  # still fail closed, and the reason says why


def test_a_probe_without_stderr_keeps_the_old_reason(area):
    iso = _boundary(_runner(3, "")).start("base", area, SimpleNamespace(promise=SimpleNamespace(id="P1")))
    facts = iso.finish(_answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable"
    assert facts.self_test.endswith("the probe did not report (exit status 3)")


@pytest.mark.parametrize("phrase", PHRASES)
def test_each_phrase_gives_exactly_that_phrase(fake_identity, phrase):
    stderr = "Python path configuration:\n  home = 'D:\\Acme Corp\\x'\n" + phrase + ": 'D:\\Acme Corp\\y'\n"
    assert isolation._stderr_tail(stderr) == "; stderr: " + phrase


@pytest.mark.parametrize("stderr", [
    None, 3, b"No pyvenv.cfg file", "", "   \n", "\r\n\t",
    "no pyvenv.cfg file\n",  # another case: not the fixed message
    "Access is\ndenied\n",  # split over two lines
    "ACCESS IS DENIED\n",
    "No pyvenv.cfg\u00a0file\n",  # an NBSP where the message has a space
    "Fatal Python error: init_import_size\n",  # a different fatal error
    "No pyvenv.cfg file\n" + "x" * 4000,  # the phrase lies before the window
])
def test_anything_else_gives_no_hint(fake_identity, stderr):
    assert isolation._stderr_tail(stderr) == ""


# Every hostile input of the round 2 and round 3 reviews (the home folder is fake, the cloud-sync folder
# is named ``Sync - Contoso Ltd``).
HOSTILE = [
    # round 2 review, blocker 1: spaced paths, quoted and unquoted
    '  File "' + FAKE_HOME + '\\Sync - Contoso Ltd\\proj\\x.py", line 3',
    "  File " + FAKE_HOME + "\\Sync - Contoso Ltd\\proj\\x.py, line 3",
    "D:\\Projects\\Project Falcon Secret\\venv",
    "Access is denied: 'D:\\\\Clients\\\\Acme Corp Merger\\\\venv'",
    "Access is denied: 'D:\\Clients\\Acme Corp Merger\\venv'",
    'cannot open "D:/Projects/Project Falcon Secret/venv/pyvenv.cfg"',
    "started by " + FAKE_USER,
    FAKE_HOME + "\\.venv\\Scripts\\python.exe",
    "\\\\server\\share\\Acme Corp\\venv",
    "C:\\PROGRA~1\\ACMECO~1\\venv",
    "file:///C:/Acme Corp/Merger Plans/venv",
    "can't open file 'D:\\Acme Corp\\x.py'",
    # round 3 review, blocker 1: a quote that closes inside a path
    "open 'D:\\Clients\\Acme\\O'Brien Holdings'",
    "  sys.prefix = 'D:\\Clients\\O\\'Brien Holdings'",
    "  home = 'D:\\Acme\\Men\\'s Team'",
    '"D:\\Acme" Corp Secret\\venv',
    "'D:\\Acme Corp\\x' Merger Holdings\\y",
    # round 3 review, checked cases
    "\\\\server\\share name\\Acme Corp Merger\\venv",
    "unclosed 'D:\\Clients\\Acme Corp\\venv",
    'unclosed "D:\\Clients\\Acme Corp\\venv',
    "x'D:\\Acme Corp Merger\\venv'",
    "b'D:\\Acme Corp Merger\\venv'",
    "D:\\Acme\u00a0Corp\u00a0Merger\\venv",
    "D:\\Acme\u2003Corp\u2003Merger\\venv",
    "D:\\Acme\u200bCorp Merger\\venv",
    "D:\\Acme(Corp) Merger\\venv",
    "D:\\Acme,Corp Merger\\venv",
    "D:\\Acme;Corp Merger\\venv",
    "D:\\Acme[Corp] Merger\\venv",
    "D:\\Acme{Corp} Merger\\venv",
    "first D:\\Acme Corp\nsecond Merger Holdings\\venv\nthird line",
    "%USERPROFILE%\\Acme Corp Merger\\venv",
    "~\\Acme Corp Merger\\venv",
    "cannot read ~\\Project Falcon",
    "cannot read .venv\\Project Falcon\\venv",
    "Acme Corp\\venv",
    "C:\\x\\Acme Corp.py:3: SyntaxWarning: invalid escape sequence",
    FAKE_HOME + " Falcon .venv\\x",
]
SECRETS = ["Sync", "Contoso", "Falcon", "Secret", "Clients", "Acme", "Corp", "Merger", "Brien", "Holdings",
           "Team", "server", "share", "PROGRA", "USERPROFILE", "Projects", "venv", "proj", "Warning", "line",
           FAKE_USER, "Users", "\\", "/", '"', "~", "%", "\u00a0", "\u2003", "\u200b"]
ENDINGS = [
    "\n",
    "\nNo pyvenv.cfg file\n",
    "\r\nFatal Python error: init_fs_encoding: failed to get the Python codec of the filesystem encoding\r\n",
    "\nModuleNotFoundError: No module named 'encodings'\n",
    "\nThe system cannot find the path specified.\n",
]


@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize("hostile", HOSTILE)
def test_no_hostile_input_reaches_the_hint(fake_identity, hostile, ending):
    stderr = hostile + ending
    tail = isolation._stderr_tail(stderr)
    assert tail == _expected(stderr)
    assert tail == "" or tail in HINTS  # a fixed phrase or nothing, never text of the input
    for word in SECRETS:
        if word not in "".join(PHRASES):
            assert word not in tail, word


@pytest.mark.parametrize("hostile", HOSTILE)
def test_a_hostile_input_alone_keeps_the_old_reason(area, fake_identity, hostile):
    iso = _boundary(_runner(106, hostile + "\n")).start("base", area,
                                                         SimpleNamespace(promise=SimpleNamespace(id="P1")))
    facts = iso.finish(_answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable"
    assert facts.self_test.endswith("the probe did not report (exit status 106)" + _expected(hostile))
    for word in SECRETS:
        if word not in "".join(PHRASES):
            assert word not in facts.self_test, word


def test_access_is_denied_inside_a_spaced_path_gives_only_the_phrase(fake_identity):
    stderr = "PermissionError: [WinError 5] Access is denied: 'D:\\Clients\\O\\'Brien Holdings\\venv'\n"
    assert isolation._stderr_tail(stderr) == "; stderr: Access is denied"


def test_the_phrase_that_ends_last_wins(fake_identity):
    assert isolation._stderr_tail("Access is denied\nNo pyvenv.cfg file\n") == "; stderr: No pyvenv.cfg file"
    stderr = "No pyvenv.cfg file\nD:\\Acme Corp\\x: Access is denied\nmore D:\\Acme Corp text\n"
    assert isolation._stderr_tail(stderr) == "; stderr: Access is denied"


def test_a_window_cut_inside_a_line_gives_only_the_phrase(fake_identity):
    head = "x" * 50 + " Acme Corp Merger\\venv'"
    stderr = head + "\nD:\\" + "a" * 3950 + "\nNo pyvenv.cfg file\n"
    assert 1 <= len(stderr) - 4000 < 50  # the window starts inside the x's of the first line
    assert isolation._stderr_tail(stderr) == "; stderr: No pyvenv.cfg file"


_WORD = st.text(alphabet="bcdfghjklmnpqrstvwxz", min_size=3, max_size=8).map(lambda w: "Qz" + w)


@given(start=st.sampled_from(["D:\\", "D:/", "\\\\srv\\", "/srv/", FAKE_HOME + "\\", ".venv\\", "~/", "file:///C:/"]),
       words=st.lists(_WORD, min_size=1, max_size=4), rest=st.lists(_WORD, min_size=0, max_size=2),
       sep=st.sampled_from(["\\", "/"]), quote=st.sampled_from(["", '"', "'", "\\'"]),
       space=st.sampled_from([" ", "\u00a0", "\u2003", "\u200b", "\t"]),
       before=st.sampled_from(["", "Access is denied: ", "  File ", "  sys.prefix = "]),
       noise=st.text(max_size=40),
       after=st.sampled_from(["\n", ", line 3\n", "' started\n", *("\n" + p + "\n" for p in PHRASES)]))
@settings(max_examples=200, deadline=None)
def test_the_hint_is_a_fixed_phrase_or_nothing(start, words, rest, sep, quote, space, before, noise, after):
    path = start + "Dir" + sep + space.join(words) + "".join(sep + r for r in rest) + sep + "v.py"
    stderr = noise + before + quote + path + quote + after
    tail = isolation._stderr_tail(stderr)
    assert tail == _expected(stderr)
    assert tail == "" or tail in HINTS
    for word in [*words, *rest, FAKE_USER]:
        assert word not in tail


@given(st.text(max_size=300), st.lists(st.sampled_from(PHRASES), max_size=3), st.text(max_size=300))
@settings(max_examples=200, deadline=None)
def test_any_text_gives_the_reference_hint(head, phrases, rest):
    stderr = head + "\n".join(phrases) + rest
    tail = isolation._stderr_tail(stderr)
    assert tail == _expected(stderr)
    assert tail == "" or tail in HINTS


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


# --- a killed launch leaves no grant and no profile (Requirement 23.7) --------------------------------
#
# The runner plays a launcher that made its profile and its grants and was then killed with its job: no
# ``finally`` of the launcher ran and no marker was written. The gate must remove what the journal holds.

class _GateLayer:
    """A fake OS layer for the gate's own cleanup; records every effect, touches nothing."""

    def __init__(self, *, fail_revoke=(), sticky=()):
        self.calls: list[tuple] = []
        self.live: dict[str, str] = {}
        self.profiles: set[str] = set()
        self.fail_revoke = set(fail_revoke)
        self.sticky = set(sticky)

    def app_packages_can_read(self, path):
        return False

    def list_dir(self, path):
        return []

    def inspect(self, path):
        return "plain"

    def pid_alive(self, pid):
        return True

    def create_profile(self, name):
        self.profiles.add(name)
        return "S-1-15-2-4242"

    def delete_profile(self, name):
        self.calls.append(("delete_profile", name))
        self.profiles.discard(name)

    def grant(self, path, sid, rights):
        self.live[path] = sid

    def revoke(self, path, sid):
        self.calls.append(("revoke", path))
        if os.path.basename(path) in self.fail_revoke:
            raise OSError("access denied")
        if os.path.basename(path) not in self.sticky:
            self.live.pop(path, None)

    def grant_present(self, path, sid):
        self.calls.append(("grant_present", path))
        return path in self.live

    def kill_tree(self):
        self.calls.append(("kill_tree",))


class _NoLayer:
    def __getattr__(self, name):
        raise AssertionError("the OS layer must not be used: " + name)


def _killed_launcher(layer, outcome):
    seen: dict = {}

    def run(cmd, cwd, env, limit):
        seen["limit"] = limit
        plan = json.loads(Path(cmd[cmd.index("--plan") + 1]).read_text(encoding="utf-8"))
        seen["plan"] = plan
        journal = wn.Journal(plan["journal"])
        profile = wn.profile_name(plan["run_id"])
        journal.open_run(profile)
        sid = layer.create_profile(profile)
        journal.set_sid(profile, sid)
        for path, rights in wn.grant_list(plan, layer):
            journal.record_grant(profile, path)  # journalled before the grant, as the launcher does
            layer.grant(path, sid, rights)
        seen["journalled"] = journal.outstanding(profile)
        seen["calls_at_kill"] = len(layer.calls)
        if outcome == "timeout":
            return None  # run_contained killed the job: the launcher's finally never ran
        if outcome == "raise":
            raise RuntimeError("the wait ran out")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")  # killed, no marker
    return run, seen


def _gate_boundary(runner, layer, tmp_path, **over):
    return isolation.OsBoundary(origin_check_required=False, protect_supervisor=False,
                                platform_probe=lambda: ("appcontainer", "", "win32 test"), runner=runner,
                                platform_name="windows", windows_layer=layer,
                                grant_journal=str(tmp_path / "grants.json"), **over)


def _self_test(boundary, area):
    iso = boundary.start("base", area, SimpleNamespace(promise=SimpleNamespace(id="P1")))
    return iso, iso.finish(_answer(), SimpleNamespace(fault=""))


TIMED_OUT = r"failed: the probe timed out after \d+ s \(start-up budget {} s\)"


@pytest.mark.parametrize("outcome, reason", [
    ("timeout", TIMED_OUT.format(180) + r"\Z"),
    ("raise", r"failed: the probe could not run \(RuntimeError\)\Z"),
    ("no marker", r"failed: the launcher did not report \(self-test\)\Z"),
])
def test_a_killed_self_test_launch_leaves_no_grant_and_no_profile(area, tmp_path, monkeypatch, outcome, reason):
    import re

    monkeypatch.delenv(isolation.SELF_TEST_BUDGET_ENV, raising=False)
    layer = _GateLayer()
    run, seen = _killed_launcher(layer, outcome)
    iso, facts = _self_test(_gate_boundary(run, layer, tmp_path), area)
    assert seen["journalled"] and set(seen["plan"]["read_roots"]) <= set(seen["journalled"])
    assert facts.result == "unavailable" and re.fullmatch(reason, facts.self_test), facts.self_test
    after = layer.calls[seen["calls_at_kill"]:]
    revoked = sorted(c[1] for c in after if c[0] == "revoke")
    assert revoked == sorted(seen["journalled"])  # every journalled grant, after the kill
    assert ("delete_profile", wn.profile_name(seen["plan"]["run_id"])) in after
    assert sorted(c[1] for c in after if c[0] == "grant_present") == revoked  # checked after
    assert layer.live == {} and layer.profiles == set()
    assert wn.Journal(str(tmp_path / "grants.json")).runs() == {}
    with pytest.raises(RuntimeError):
        iso.wrap_command(["python", "-m", "pytest"], "run")  # still fail closed


@pytest.mark.parametrize("layer_args", [{"fail_revoke": {"judge"}}, {"sticky": {"judge"}}])
def test_a_grant_the_gate_cannot_remove_stays_in_the_journal_and_the_reason_has_no_path(area, tmp_path, layer_args):
    layer = _GateLayer(**layer_args)
    run, seen = _killed_launcher(layer, "timeout")
    _iso, facts = _self_test(_gate_boundary(run, layer, tmp_path), area)
    assert facts.result == "unavailable"
    assert facts.self_test.endswith("; the grants of the run could not all be removed (1 left)")
    assert "\\" not in facts.self_test and "/" not in facts.self_test and "judge" not in facts.self_test
    left = wn.Journal(str(tmp_path / "grants.json")).runs()
    assert [os.path.basename(p) for p in left[wn.profile_name(seen["plan"]["run_id"])]["grants"]] == ["judge"]


def test_the_gate_removes_the_grants_of_a_killed_gate_run_launch(area, tmp_path):
    layer = _GateLayer()
    boundary = _gate_boundary(None, layer, tmp_path)
    dirs = isolation._Dirs(run_root=Path(area.run_root), label=area.label, tree=Path(area.tree),
                           scratch=Path(area.scratch), private=Path(area.private), judge=Path(area.judge))
    plan, interp = boundary._make_plan(dirs)
    iso = isolation._BoundaryIsolation(boundary, "self-test", None, dirs, plan, interp, "appcontainer",
                                       "win32 test", "", None)
    command = iso.launch(["python", "-c", "pass"], "run")
    run, seen = _killed_launcher(layer, "timeout")
    assert run(command, area.tree, {}, 1.0) is None and layer.live
    from redrabbit import procguard

    procguard._note_tree(True)  # ``run_contained`` killed the job and confirmed it empty
    errors = iso.mechanism_errors()
    assert "the launcher did not report (run)" in errors
    assert layer.live == {} and layer.profiles == set() and wn.Journal(str(tmp_path / "grants.json")).runs() == {}
    assert iso.mechanism_errors() == "the launcher did not report (run)"  # the second call removes nothing more


def test_a_run_that_the_journal_does_not_name_never_uses_the_os_layer(area, tmp_path):
    _iso, facts = _self_test(_gate_boundary(_runner(3, ""), _NoLayer(), tmp_path), area)
    assert facts.self_test.endswith("the probe did not report (exit status 3)")


# --- the start-up budget (Requirement 23.9) ------------------------------------------------------------

def test_the_budget_is_a_named_constant_with_an_override_for_the_driver():
    assert isolation.SELF_TEST_BUDGET_SECONDS == 180.0
    assert isolation.SELF_TEST_BUDGET_ENV == "RR_SELF_TEST_BUDGET_SECONDS"
    assert isolation.self_test_budget({}) == 180.0
    for text, value in (("45", 45.0), ("10", 10.0), ("3600", 3600.0), ("600", 600.0), ("90.5", 90.5),
                        ("120.125", 120.125)):
        assert isolation.self_test_budget({"RR_SELF_TEST_BUDGET_SECONDS": text}) == value


@pytest.mark.parametrize("text", ["", " ", "abc", "nan", "inf", "-inf", "-5", "0", "9.9", "3601", "1e9", "0x10",
                                  "45s", "4\u0665", "\u00a045", " 45", "45 ", "45\n", "\t45", " 600 ", "5", "+45",
                                  "45.", ".5", "12345", "\u0664\u0665", "\uff14\uff15", "45\u200b", "3600.0000000000000001", "09.9999999999999999"])
def test_any_other_override_leaves_the_constant(text):
    assert isolation.self_test_budget({"RR_SELF_TEST_BUDGET_SECONDS": text}) == 180.0


@pytest.mark.parametrize("override, budget", [(None, 180), ("45", 45), ("junk", 180)])
def test_the_runner_waits_the_budget_and_the_reason_says_it(area, tmp_path, monkeypatch, override, budget):
    import re

    if override is None:
        monkeypatch.delenv(isolation.SELF_TEST_BUDGET_ENV, raising=False)
    else:
        monkeypatch.setenv(isolation.SELF_TEST_BUDGET_ENV, override)
    layer = _GateLayer()
    run, seen = _killed_launcher(layer, "timeout")
    _iso, facts = _self_test(_gate_boundary(run, layer, tmp_path), area)
    assert seen["limit"] == float(budget)
    assert re.fullmatch(TIMED_OUT.format(budget), facts.self_test), facts.self_test


def test_the_timed_out_reason_holds_no_stderr_text(area, tmp_path, fake_identity):
    layer = _GateLayer()
    run, _seen = _killed_launcher(layer, "timeout")
    _iso, facts = _self_test(_gate_boundary(run, layer, tmp_path), area)
    assert "stderr" not in facts.self_test and FAKE_USER not in facts.self_test


# --- the base site-packages that a venv does not read (Requirement 23.10) -------------------------------

def test_the_unused_base_site_packages_is_left_out_only_when_nothing_needs_it(tmp_path):
    base, venv = tmp_path / "base", tmp_path / "venv"
    site = base / "Lib" / "site-packages"
    unused = isolation.unused_base_site
    assert unused(str(venv), str(base), [str(site)], keep=[str(venv), str(base / "Lib")]) == [str(site)]
    assert unused(str(base), str(base), [str(site)], keep=[]) == []  # not a venv
    assert unused(str(venv), str(base), [str(site)], keep=[str(site)]) == []  # a root or on sys.path
    assert unused(str(venv), str(base), [str(site)], keep=[str(site / "pkg")]) == []  # holds a root
    assert unused(str(venv), str(base), [str(site), str(site)], keep=[]) == [str(site)]
    assert unused(str(venv), str(base), ["", None], keep=[]) == []


def test_the_plan_carries_the_left_out_folders_on_windows_only(area, tmp_path):
    skip = str(tmp_path / "base" / "Lib" / "site-packages")
    layer = _GateLayer()
    run, seen = _killed_launcher(layer, "timeout")
    _self_test(_gate_boundary(run, layer, tmp_path, interpreter_skip=[skip]), area)
    assert seen["plan"]["interpreter_skip"] == [skip]
    assert isolation.OsBoundary(platform_name="linux", interpreter_skip=[skip])._interpreter_skip_list([]) == []


@pytest.mark.parametrize("budget", [None, "30"])
def test_a_grant_the_gate_cannot_remove_after_a_timeout_keeps_the_numbers(area, tmp_path, monkeypatch, budget):
    import re

    if budget is None:
        monkeypatch.delenv(isolation.SELF_TEST_BUDGET_ENV, raising=False)
    else:
        monkeypatch.setenv(isolation.SELF_TEST_BUDGET_ENV, budget)
    layer = _GateLayer(fail_revoke={"judge"})
    run, _seen = _killed_launcher(layer, "timeout")
    _iso, facts = _self_test(_gate_boundary(run, layer, tmp_path), area)
    expected = TIMED_OUT.format(budget or 180) + re.escape("; the grants of the run could not all be removed (1 left)")
    assert re.fullmatch(expected, facts.self_test), facts.self_test


# --- the gate leaves a run whose tree did not end alone (Requirement 23.13) ------------------------------

def _gate_iso(area, tmp_path, layer):
    boundary = _gate_boundary(None, layer, tmp_path)
    dirs = isolation._Dirs(run_root=Path(area.run_root), label=area.label, tree=Path(area.tree),
                           scratch=Path(area.scratch), private=Path(area.private), judge=Path(area.judge))
    plan, interp = boundary._make_plan(dirs)
    iso = isolation._BoundaryIsolation(boundary, "self-test", None, dirs, plan, interp, "appcontainer",
                                       "win32 test", "", None)
    iso.launch(["python", "-c", "pass"], "run")
    return iso


def test_the_gate_never_revokes_a_run_whose_tree_did_not_end(area, tmp_path):
    iso = _gate_iso(area, tmp_path, _NoLayer())
    journal = wn.Journal(str(tmp_path / "grants.json"))
    profile = wn.profile_name(iso._run_id)
    journal.open_run(profile)
    journal.set_sid(profile, "S-1-15-2-4242")
    for path in ("D:\\a", "D:\\b"):
        journal.record_grant(profile, path)
    journal.mark_compromised(profile)
    assert iso.release_grants() == 2  # the OS layer was not used (``_NoLayer`` raises)
    assert iso.mechanism_errors().startswith("the process tree of the run did not end; its grants are kept (2 left)")
    assert journal.outstanding(profile) == ["D:\\a", "D:\\b"]


def test_a_journal_the_gate_cannot_read_is_a_grant_left_never_a_clean_run(area, tmp_path):
    iso = _gate_iso(area, tmp_path, _NoLayer())
    (tmp_path / "grants.json").write_text("not json", encoding="utf-8")
    assert iso.release_grants() == 1
    assert "the grants of the run could not all be removed (1 left)" in iso.mechanism_errors()


# --- no revoke without a positive confirmation that the process tree ended (Requirement 23.13) -------------

def _journalled_run(iso, tmp_path, *, flagged=False):
    journal = wn.Journal(str(tmp_path / "grants.json"))
    profile = wn.profile_name(iso._run_id)
    journal.open_run(profile)
    journal.set_sid(profile, "S-1-15-2-4242")
    for path in ("D:\\a", "D:\\b"):
        journal.record_grant(profile, path)
    if flagged:
        journal.mark_compromised(profile)
    return journal, profile


@pytest.mark.parametrize("state", ["never recorded", "not drained", "one run not drained"])
def test_unknown_tree_state_never_authorizes_revoke(area, tmp_path, state):
    from redrabbit import procguard

    layer = _GateLayer()
    iso = _gate_iso(area, tmp_path, layer)
    journal, profile = _journalled_run(iso, tmp_path)  # no mark at all: the inner kill and the mark both failed
    layer.live.update({"D:\\a": "S-1-15-2-4242", "D:\\b": "S-1-15-2-4242"})
    if state == "not drained":
        procguard._note_tree(False)  # the outer job query failed, or it still held a process at the deadline
    elif state == "one run not drained":
        procguard._note_tree(False)
        procguard._note_tree(True)  # a later confirmed run does not wipe out an earlier unconfirmed one
    assert iso.release_grants() == 2
    assert "was not confirmed to have ended; its grants are kept (2 left)" in iso.mechanism_errors()
    assert [c for c in layer.calls if c[0] in ("revoke", "delete_profile")] == []
    assert journal.outstanding(profile) == ["D:\\a", "D:\\b"] and layer.live


def test_a_confirmed_empty_tree_lets_the_gate_revoke_and_delete(area, tmp_path):
    from redrabbit import procguard

    layer = _GateLayer()
    iso = _gate_iso(area, tmp_path, layer)
    journal, profile = _journalled_run(iso, tmp_path)
    layer.live.update({"D:\\a": "S-1-15-2-4242", "D:\\b": "S-1-15-2-4242"})
    procguard._note_tree(True)
    assert iso.release_grants() == 0
    assert sorted(c[1] for c in layer.calls if c[0] == "revoke") == ["D:\\a", "D:\\b"]
    assert [c for c in layer.calls if c[0] == "delete_profile"] == [("delete_profile", profile)]
    assert journal.runs() == {}


def test_a_confirmed_empty_tree_does_not_release_a_run_the_launcher_marked_compromised(area, tmp_path):
    from redrabbit import procguard

    iso = _gate_iso(area, tmp_path, _NoLayer())
    journal, profile = _journalled_run(iso, tmp_path, flagged=True)
    procguard._note_tree(True)
    assert iso.release_grants() == 2 and journal.outstanding(profile) == ["D:\\a", "D:\\b"]


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows job container")
@pytest.mark.parametrize("query", ["fails", "never zero", "zero"])
def test_a_failed_job_query_is_not_zero_processes(monkeypatch, query):
    from redrabbit import procguard

    calls = []

    class K32:
        def QueryInformationJobObject(self, job, klass, info, size, ret):
            calls.append("query")
            if query == "fails":
                return 0
            info._obj.ActiveProcesses = 3 if query == "never zero" else 0
            return 1

        def TerminateJobObject(self, job, code):
            return 1

        def CloseHandle(self, job):
            return 1

    monkeypatch.setattr(procguard, "_k32", K32())
    monkeypatch.setattr(procguard, "JOB_KILL_WAIT_SECONDS", 0.05)
    box = procguard._WindowsContainer(SimpleNamespace(wait=lambda *a: 0), 1)
    assert box._active() == (-1 if query == "fails" else (3 if query == "never zero" else 0))
    box.kill()
    assert box.drained is (query == "zero")
    procguard.reset_tree_state()
    procguard._note_tree(box.drained)
    assert procguard.tree_confirmed() is (query == "zero")


# --- every exception path of a Gate_Run still finishes and releases (Requirement 23.13) ------------------

class _RecIso:
    judge = None

    def __init__(self, fail_finish=False):
        self.calls: list[tuple] = []
        self.fail_finish = fail_finish

    def finish(self, answer, prep):
        self.calls.append(("finish", getattr(answer, "verdict", None)))
        if self.fail_finish == "interrupt":
            raise KeyboardInterrupt
        if self.fail_finish:
            raise RuntimeError("finish broke")
        return None

    def release_grants(self):
        self.calls.append(("release_grants",))
        return 0


class _Gate:
    fail = True

    def __init__(self, isolation):
        self.isolation = isolation

    def _answer(self):
        if self.fail:
            raise RuntimeError("the gate broke")
        from redrabbit.records import GateAnswer

        return GateAnswer(verdict="ESCAPED", gate="full", commands=[], exit_code=0, detail={})

    def run(self, *a, **k):
        return self._answer()

    def collect(self, *a, **k):
        return self._answer()


@pytest.mark.parametrize("where", ["gate", "finish", "gate then interrupted finish", "interrupted finish"])
@pytest.mark.parametrize("path", ["gate run", "per id", "collect"])
def test_a_gate_exception_still_calls_finish_and_the_grant_release(tmp_path, monkeypatch, where, path):
    import redrabbit.gate
    from redrabbit.hardener import gateruns

    gate = type("G", (_Gate,), {"fail": where.startswith("gate")})
    monkeypatch.setattr(redrabbit.gate, "SeededPytestGate", gate)
    interrupted = "interrupted" in where
    iso = _RecIso(fail_finish="interrupt" if interrupted else where == "finish")
    world = SimpleNamespace(boundary=SimpleNamespace(start=lambda proof, area, hole=None: iso), hole=None)
    area = SimpleNamespace(tree=tmp_path, new_scratch=lambda: SimpleNamespace(tree=tmp_path))
    prep = SimpleNamespace(role="base", fault="")
    if interrupted:  # an interrupt of ``finish`` goes up, and the grants are released exactly once on the way
        seal = SimpleNamespace(items=(SimpleNamespace(node_id="tests/test_a.py::test_a"),))
        call = {
            "gate run": lambda: gateruns._gate_runs(world, area, prep, "L1", "full", 0, "base", "base", None, (), None),
            "per id": lambda: gateruns._one_id_run(world, area, prep, "base", "base", None, "full", 0, seal,
                                                   "tests/test_a.py::test_a"),
            "collect": lambda: gateruns._collect_runs(world, area, prep, "L1", (), (), None, gate, lambda *a: None),
        }[path]
        with pytest.raises(KeyboardInterrupt):
            call()
        stood = "DID_NOT_RUN" if where.startswith("gate") else "ESCAPED"
        assert iso.calls == [("finish", stood), ("release_grants",)]
        return
    if path == "gate run":
        record, _runs = gateruns._gate_runs(world, area, prep, "L1", "full", 0, "base", "base", None, (), None)
        assert record.verdict == "DID_NOT_RUN" and record.isolation.result == "compromised"
    elif path == "per id":
        seal = SimpleNamespace(items=(SimpleNamespace(node_id="tests/test_a.py::test_a"),))
        one = gateruns._one_id_run(world, area, prep, "base", "base", None, "full", 0, seal, "tests/test_a.py::test_a")
        assert one.answer == "no evidence"
    else:
        out = gateruns._collect_runs(world, area, prep, "L1", (), (), None, gate, lambda *a: None)
        assert out.outcome == "isolation" and out.seal is None
    expected = [("finish", "DID_NOT_RUN" if where == "gate" else "ESCAPED"), ("release_grants",)]
    assert iso.calls == expected


def test_a_start_that_raises_has_nothing_to_finish(tmp_path):
    from redrabbit.hardener import gateruns

    def start(proof, area, hole=None):
        raise RuntimeError("no boundary")

    world = SimpleNamespace(boundary=SimpleNamespace(start=start), hole=None)
    record, _runs = gateruns._gate_runs(world, SimpleNamespace(tree=tmp_path), SimpleNamespace(role="base"), "L1",
                                        "full", 0, "base", "base", None, (), None)
    assert record.verdict == "DID_NOT_RUN" and record.isolation.result == "compromised"


# --- a compromised run's reason is fixed wording, never exception text (Requirement 23.15) --------------

_SECRET = "C:\\Users\\Some Body\\Work Files\\x y"


@pytest.mark.parametrize("stage", ["start", "gate", "finish"])
@pytest.mark.parametrize("path", ["gate run", "per id", "collect"])
def test_compromised_gate_reasons_are_fixed_in_records(tmp_path, monkeypatch, stage, path):
    import redrabbit.gate
    from redrabbit.hardener import gateruns, pipeline

    class Iso(_RecIso):
        def finish(self, answer, prep):
            if stage == "finish" and not self.calls:
                self.calls.append(("finish",))
                raise OSError(_SECRET)
            return super().finish(answer, prep)

    class Gate(_Gate):
        fail = False

        def _answer(self):
            if stage == "gate":
                raise OSError(_SECRET)
            return super()._answer()

    monkeypatch.setattr(redrabbit.gate, "SeededPytestGate", Gate)
    iso = Iso()

    def start(proof, area, hole=None):
        if stage == "start":
            raise OSError(_SECRET)
        return iso

    world = SimpleNamespace(boundary=SimpleNamespace(start=start), hole=None)
    area = SimpleNamespace(tree=tmp_path, new_scratch=lambda: SimpleNamespace(tree=tmp_path))
    prep = SimpleNamespace(role="base", fault="")
    seal = SimpleNamespace(items=(SimpleNamespace(node_id="tests/test_a.py::test_a"),))
    if path == "gate run":
        record, _runs = gateruns._gate_runs(world, area, prep, "L1", "full", 0, "base", "base", None, (), None)
        shown = [record.reason, record.isolation.reason, pipeline._wt_entry(record.isolation, None).proof_isolation.reason]
    elif path == "per id":
        one = gateruns._one_id_run(world, area, prep, "base", "base", None, "full", 0, seal, "tests/test_a.py::test_a")
        shown = [one.detail, one.run.reason, one.run.isolation.reason]
    else:
        out = gateruns._collect_runs(world, area, prep, "L1", (), (), None, Gate, lambda *a: None)
        shown = [out.reason, out.run.reason, out.facts.reason, pipeline._wt_entry(out.facts, None).proof_isolation.reason]
    fixed = {"start": "the isolation could not be started", "gate": "the gate raised an error",
             "finish": "the isolation could not be finished"}[stage]
    for text in shown:
        assert "Some Body" not in text and "Work Files" not in text and "OSError" not in text, text
        assert fixed in text, text


def test_a_tree_export_or_cleanup_failure_is_fixed_wording(tmp_path, monkeypatch):
    from redrabbit.hardener import forbidden, gateruns, proofarea

    handle = SimpleNamespace(path=tmp_path)
    monkeypatch.setattr(forbidden, "prepare_worktree", lambda *a: SimpleNamespace(fault="", role="base"))

    def export(*a):
        raise OSError(_SECRET)

    monkeypatch.setattr(proofarea, "export_tree", export)
    world = SimpleNamespace(run_root=tmp_path, material=None)
    record, _ = gateruns._run_in_worktree(world, handle, "L1", "full", 0, "base", "base", None, (), None)
    assert "Some Body" not in record.reason and "OSError" not in record.reason
    assert "tree export refused" in record.reason

    class Area:
        tree = tmp_path

        def cleanup(self):
            raise OSError(_SECRET)

    monkeypatch.setattr(proofarea, "export_tree", lambda *a: Area())
    ok = gateruns.GateRunRecord(arm="full", seed=0, label="L1", verdict="CAUGHT", exit_code=1, tests_executed=1,
                                failing_test_ids=(), reason="")
    monkeypatch.setattr(gateruns, "_gate_runs", lambda *a, **k: (ok, ()))
    record, _ = gateruns._run_in_worktree(world, handle, "L1", "full", 0, "base", "base", None, (), None)
    assert record.reason == "proof area cleanup failed"


# --- a completed self-test keeps the first grant-release failure (Requirement 23.7) ---------------------

class _FlakyLayer(_GateLayer):
    """Every revoke fails once, then works: the gate's first release leaves a grant, its retry removes it."""

    def revoke(self, path, sid):
        if ("failed", path) not in self.calls:
            self.calls.append(("failed", path))
            raise OSError("access denied")
        super().revoke(path, sid)


def test_completed_self_test_keeps_first_release_failure(area, tmp_path):
    layer = _FlakyLayer()
    run, _seen = _killed_launcher(layer, "no marker")  # the probe ends (it did not time out), nothing reported
    iso, facts = _self_test(_gate_boundary(run, layer, tmp_path), area)
    assert facts.result == "unavailable"
    assert "the grants of the run could not all be removed" in facts.self_test, facts.self_test


# --- the gate copies only fixed marker texts (Requirement 23.15) ------------------------------------------

def _marker_runner(marker):
    def run(cmd, cwd, env, limit):
        Path(cmd[cmd.index("--marker") + 1]).write_text(json.dumps(marker), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
    return run


@pytest.mark.parametrize("marker, kept, gone", [
    ({"ok": False, "error": "cannot grant the package SID on secretname: OSError"},
     "failed: the sandbox was not applied: no detail", "secretname"),
    ({"ok": False, "error": "cannot grant the package SID (2 of 9 granted)"},
     "failed: the sandbox was not applied: cannot grant the package SID (2 of 9 granted)", "\\"),
    ({"ok": True, "cleanup_errors": ["could not remove the grant on secretname: OSError"]},
     "failed: cleanup: an error without a fixed text", "secretname"),
    ({"ok": True, "cleanup_errors": ["2 grants could not be removed"]},
     "failed: cleanup: 2 grants could not be removed", "\\"),
])
def test_a_windows_marker_text_reaches_the_reason_only_when_it_is_fixed(area, tmp_path, marker, kept, gone):
    _iso, facts = _self_test(_gate_boundary(_marker_runner(marker), _NoLayer(), tmp_path), area)
    assert facts.self_test == kept and gone not in facts.self_test, facts.self_test
