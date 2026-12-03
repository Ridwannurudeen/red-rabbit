"""Startup boundary regression: Work ancestors must not refuse the probe's own folders.

A valid Work_Folder such as ``/var/tmp/red-rabbit-census-work-<x>`` has the ancestors
``/var/tmp`` and ``/var``. ``sandbox.protected_locations`` lists them (Requirement 3.9 (d)),
and ``sandbox.check_argv`` once refused the probe's own ``C01-cwd`` folder as "inside"
``/var/tmp``. Every census run then stopped at the gate.

These tests use the ACTUAL ``sandbox.protected_locations`` and the ACTUAL
``isolate.build_bwrap_command``, not a hand-written protected list. Only host facts are
fixed: which system paths exist, the interpreter prefix, and the seams of ``real_gate`` that
would start a process. A ``SpawnRecorder`` blocks and records every ``subprocess.Popen``, so
each gate test also asserts that no process started. No ``bwrap`` runs here and nothing in
this module proves isolation; it only judges argument lists.
"""

from __future__ import annotations

import posixpath
import types
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from guarddrill import isolate
from guarddrill.census import cli, sandbox

from _census_support import SpawnRecorder, require_sandbox_location

WORK = PurePosixPath("/var/tmp/red-rabbit-census-work-uncreated")
OUT = PurePosixPath("/var/tmp/red-rabbit-census-private-uncreated")
REPO = PurePosixPath("/srv/elsewhere/red-rabbit")
ENVIRON = {"HOME": "/home/drill", "TMPDIR": "/tmp"}


def _posix_realpath(path) -> str:
    return posixpath.normpath(str(path).replace("\\", "/"))


@pytest.fixture(autouse=True)
def posix_bwrap_paths(monkeypatch):
    """Make ``isolate.build_bwrap_command`` resolve its synthetic POSIX paths as Linux does.

    On Windows ``os.path.realpath("/var/tmp")`` becomes ``C:\\var\\tmp``, which would hide a
    refusal. Only ``realpath`` inside the ``isolate`` module is replaced. The function under
    test, ``build_bwrap_command``, still runs unchanged.
    """
    shim = types.SimpleNamespace(path=types.SimpleNamespace(realpath=_posix_realpath))
    monkeypatch.setattr(isolate, "os", shim)


def real_build(prefixes=("/usr",)):
    """The real ``isolate.build_bwrap_command`` with fixed host facts."""

    def build(cwd, command):
        return isolate.build_bwrap_command(
            str(cwd), list(command),
            prefixes=tuple(str(p) for p in prefixes), exists=lambda p: True,
            islink=lambda p: False, readlink=lambda p: p)

    return build


def with_extra(argv: list[str], *extra: str) -> list[str]:
    index = argv.index("--")
    return argv[:index] + list(extra) + argv[index:]


class GateRun(SimpleNamespace):
    pass


def run_gate(monkeypatch, *, work=WORK, out=OUT, repo=REPO, environ=None, prefixes=("/usr",),
             interpreter_prefixes=None) -> GateRun:
    """Run ``cli.real_gate`` with the real protected set and the real argument-list builder.

    The seams that would touch the host or start a process are fixed: platform, backend
    selection, engine prefix, the scratch filesystem check and the self-test. The real
    ``protected_locations``, ``check_argv`` and ``check_interpreter_prefix`` run.
    """
    recorder = SpawnRecorder()
    recorder.patch_popen(monkeypatch, block=True)
    selftests: list[str | None] = []
    argvs: list[list[str]] = []
    build = real_build(prefixes)

    def recording_build(cwd, command):
        argvs.append(build(cwd, command))
        return argvs[-1]

    def prefix_check(protected):
        return sandbox.check_interpreter_prefix(
            protected, real_build(interpreter_prefixes or prefixes))

    def self_test(backend):
        selftests.append(backend)
        return SimpleNamespace(self_test="passed", self_test_reason="")

    args = cli.CensusArgs(Path("census.json"), work, out, ())
    result = cli.real_gate(
        args, platform_fn=lambda: "linux", which=lambda name: "/usr/bin/bwrap",
        engine_prefix_fn=lambda: True, scratch_fn=lambda w, o, q: None,
        build=recording_build, prefix_check=prefix_check, self_test_fn=self_test,
        environ=dict(ENVIRON if environ is None else environ), repo_root=repo)
    return GateRun(result=result, selftests=selftests, argvs=argvs, spawns=recorder.spawns)


def judge(argv: list[str], *, work=WORK, out=OUT, repo=REPO, environ=None, exempt=True):
    """``check_argv`` over the actual protected set, with or without the scratch exception."""
    environ = dict(ENVIRON if environ is None else environ)
    protected = sandbox.protected_locations(work, out, repo, environ)
    extra = {}
    if exempt:
        extra = dict(scratch_roots=[work / "C01-cwd", work / "C01-tmp"],
                     ancestor_only=sandbox.ancestor_only_locations(work, out, repo, environ))
    return sandbox.check_argv(sandbox.parse_bwrap(argv), work, protected, "/tmp", {}, {}, **extra)


def probe_argv(prefixes=("/usr",), work=WORK) -> list[str]:
    return real_build(prefixes)(work / "C01-cwd", ["true"])


# ---------------------------------------------------------------- the defect


def test_work_ancestors_are_protected_and_were_the_cause() -> None:
    got = {sandbox._norm(p) for p in sandbox.protected_locations(WORK, OUT, REPO, ENVIRON)}
    assert {"/var/tmp", "/var"} <= got
    # without the scratch exception the probe's own folder is refused (default fails closed)
    reason = judge(probe_argv(), exempt=False)
    assert reason is not None and "/var/tmp" in reason and "C01-cwd" in reason


def test_valid_nested_work_layout_reaches_the_self_test_and_is_accepted(monkeypatch) -> None:
    run = run_gate(monkeypatch)
    assert run.result.ok, run.result.reason
    assert run.result.backend == "bwrap" and run.result.self_test == "passed"
    assert run.selftests == ["bwrap"], "the gate must reach the self-test seam exactly once"
    assert run.spawns == [], "no process may start"
    binds = [b for b in sandbox.parse_bwrap(run.argvs[0]).binds if b.writable]
    assert [b.source for b in binds] == [str(WORK / "C01-cwd")]


def test_scratch_exception_reaches_descendants_of_the_scratch_roots_only() -> None:
    cwd, tmp = str(WORK / "C01-cwd"), str(WORK / "C01-tmp")
    for source in (cwd, cwd + "/inner/deeper", tmp, tmp + "/inner"):
        argv = with_extra(probe_argv(), "--ro-bind", source, "/m")
        assert judge(argv) is None, source
    for source in (str(WORK / "C01-clone"), str(WORK / "C01-hooks"), str(WORK / "C01-home"),
                   str(WORK / "C01-cwdx"), str(WORK / "C01-tmpx"), str(WORK / "C02-cwd"),
                   str(WORK / "elsewhere"), str(WORK)):
        argv = with_extra(probe_argv(), "--ro-bind", source, "/m")
        assert judge(argv) is not None, source


# ---------------------------------------------------------------- refusals that must stay


@pytest.mark.parametrize("source", [
    "/var/tmp",                                    # the direct ancestor
    "/var",                                        # a further ancestor
    "/var/tmp/ancestor-own-sentinel",              # content of the ancestor outside Work
    "/var/tmp/red-rabbit-census-work-uncreated",   # the whole Work_Folder
    "/var/tmp/red-rabbit-census-work-uncreated/C01-clone",   # a Work folder that is no scratch root
    "/var/tmp/red-rabbit-census-work-uncreated/C01-cwdx",    # a lookalike of a scratch root
    "/var/tmp/red-rabbit-census-private-uncreated",          # the Private_Folder
])
def test_gate_still_refuses_binds_outside_the_scratch_roots(monkeypatch, source) -> None:
    run = run_gate(monkeypatch, prefixes=(source,))
    assert not run.result.ok
    # the argument-list check refuses it, not only the interpreter check behind it
    assert run.result.reason.startswith("bind source "), run.result.reason
    assert "protected location" in run.result.reason, run.result.reason
    assert run.selftests == [] and run.spawns == []


def test_root_bind_is_refused_by_the_allowlist() -> None:
    argv = with_extra(probe_argv(), "--ro-bind", "/", "/m")
    assert "/" in judge(argv)


@pytest.mark.parametrize("role", ["home", "repo", "private", "ssh_socket"])
@pytest.mark.parametrize("folder", ["/var/tmp", "/var"])
def test_a_work_ancestor_with_a_hard_role_stays_hard(monkeypatch, role, folder) -> None:
    """The same folder is a Work ancestor and a hard Protected_Location: no exception."""
    environ = dict(ENVIRON)
    repo, out = REPO, OUT
    if role == "home":
        environ["HOME"] = folder
    elif role == "repo":
        repo = PurePosixPath(folder)
    elif role == "private":
        out = PurePosixPath(folder)
    else:
        environ["SSH_AUTH_SOCK"] = folder + "/agent.sock"
    run = run_gate(monkeypatch, environ=environ, repo=repo, out=out)
    assert not run.result.ok
    assert run.result.reason.startswith("bind source "), run.result.reason
    assert "protected location %s" % folder in run.result.reason, run.result.reason
    assert run.selftests == [] and run.spawns == []
    ancestors = {sandbox._norm(p) for p in sandbox.ancestor_only_locations(
        WORK, out, repo, environ)}
    assert folder not in ancestors
    assert ({"/var/tmp", "/var"} - {folder}) <= ancestors


@pytest.mark.parametrize("role", ["home", "repo", "private"])
def test_work_inside_a_hard_root_is_refused(monkeypatch, role) -> None:
    root = PurePosixPath("/srv/hard-root")
    work = root / "work"
    environ = dict(ENVIRON)
    repo, out = REPO, OUT
    if role == "home":
        environ["HOME"] = str(root)
    elif role == "repo":
        repo = root
    else:
        out = root
    run = run_gate(monkeypatch, work=work, out=out, repo=repo, environ=environ)
    assert not run.result.ok and "protected location %s" % root in run.result.reason
    assert run.selftests == [] and run.spawns == []


def test_ancestor_only_locations_excludes_every_hard_role() -> None:
    environ = {"HOME": "/home/drill", "SSH_AUTH_SOCK": "/var/agent.sock"}
    got = {sandbox._norm(p) for p in sandbox.ancestor_only_locations(
        WORK, PurePosixPath("/var/tmp"), REPO, environ)}
    assert got == set()  # /var/tmp is the Private_Folder, /var holds the SSH socket
    got = {sandbox._norm(p) for p in sandbox.ancestor_only_locations(WORK, OUT, REPO, ENVIRON)}
    assert {"/var/tmp", "/var"} <= got
    assert sandbox._norm(OUT) not in got and "/home/drill" not in got
    assert sandbox._norm(REPO) not in got


def test_host_temporary_folder_is_still_refused(monkeypatch) -> None:
    run = run_gate(monkeypatch, environ={"HOME": "/home/drill", "TMPDIR": "/hosttmp"},
                   prefixes=("/hosttmp/lib",))
    assert not run.result.ok and "host temporary folder" in run.result.reason
    assert run.selftests == [] and run.spawns == []


def test_a_bind_onto_tmp_is_still_refused() -> None:
    for dest in ("/tmp", "/tmp/x"):
        reason = judge(with_extra(probe_argv(), "--ro-bind", str(WORK / "C01-cwd"), dest))
        assert reason is not None and "/tmp" in reason, dest


def test_a_writable_bind_outside_the_label_is_still_refused() -> None:
    reason = judge(with_extra(probe_argv(), "--bind", "/var/tmp/other", "/var/tmp/other"))
    assert reason is not None and "writable bind" in reason


def test_interpreter_prefix_check_keeps_the_full_protection_set(monkeypatch) -> None:
    protected = sandbox.protected_locations(WORK, OUT, REPO, ENVIRON)
    assert sandbox.check_interpreter_prefix(protected, real_build(("/usr",))) is None
    for prefix in ("/var/tmp", "/var", str(WORK), str(WORK / "C01-cwd")):
        reason = sandbox.check_interpreter_prefix(protected, real_build((prefix,)))
        assert reason is not None and "interpreter bind source" in reason, prefix
    # through the gate: a prefix inside a scratch root passes the argv check (it is below
    # the scratch exception) and the interpreter check still refuses it
    run = run_gate(monkeypatch, prefixes=("/usr",),
                   interpreter_prefixes=(str(WORK / "C01-cwd" / "lib"),))
    assert not run.result.ok and "interpreter bind source" in run.result.reason
    assert run.selftests == [] and run.spawns == []


def test_protected_interpreter_prefix_in_the_argument_list_is_refused(monkeypatch) -> None:
    for prefix in ("/home/drill/.venv", "/srv/elsewhere/red-rabbit/lib"):
        run = run_gate(monkeypatch, prefixes=(prefix,))
        assert not run.result.ok and "protected location" in run.result.reason, prefix
        assert run.selftests == []


def test_exception_needs_an_ancestor_only_root_and_a_scratch_root_below_the_label() -> None:
    argv = probe_argv()
    protected = sandbox.protected_locations(WORK, OUT, REPO, ENVIRON)
    ancestors = sandbox.ancestor_only_locations(WORK, OUT, REPO, ENVIRON)

    def check(**kw):
        return sandbox.check_argv(sandbox.parse_bwrap(argv), WORK, protected, "/tmp", {}, {}, **kw)

    roots = [WORK / "C01-cwd", WORK / "C01-tmp"]
    assert check(scratch_roots=roots, ancestor_only=ancestors) is None
    assert check() is not None                                     # default: closed
    assert check(scratch_roots=roots) is not None                  # no ancestor-only roots
    assert check(ancestor_only=ancestors) is not None              # no scratch roots
    # the whole Work_Folder, a folder outside it and "/" never count as scratch roots
    for bad in (WORK, WORK.parent, PurePosixPath("/")):
        assert check(scratch_roots=[bad], ancestor_only=ancestors) is not None, bad
    # a root that is not named ancestor-only is never excused
    assert check(scratch_roots=roots, ancestor_only=[Path("/var")]) is not None
    # a root that is protected for another reason is never excused, even below a scratch root
    hard = protected + [Path(str(WORK / "C01-cwd" / "secret"))]
    assert sandbox.check_argv(sandbox.parse_bwrap(argv), WORK, hard, "/tmp", {}, {},
                              scratch_roots=roots, ancestor_only=ancestors) is not None


def test_other_label_folder_is_refused_and_the_current_probe_is_accepted(
        tmp_path, monkeypatch) -> None:
    """Real folders: a Work_Folder that already holds another Label's folders."""
    require_sandbox_location(tmp_path, interpreter=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/home/drill")))
    work = tmp_path / "work"
    others = ("C02-cwd", "C02-clone", "C02-tmp")
    for name in others:
        (work / name).mkdir(parents=True)
    out = tmp_path / "private"
    protected = {sandbox._norm(p) for p in sandbox.protected_locations(work, out, REPO, ENVIRON)}
    ancestors = {sandbox._norm(p) for p in sandbox.ancestor_only_locations(
        work, out, REPO, ENVIRON)}
    assert sandbox._real(work.parent) in ancestors
    for name in others:
        assert sandbox._real(work / name) in protected
        assert sandbox._real(work / name) not in ancestors
    assert judge(probe_argv(work=work), work=work, out=out) is None
    for name in others:
        for source in (work / name, work / name / "deeper"):
            argv = with_extra(probe_argv(work=work), "--ro-bind", str(source), "/m")
            assert judge(argv, work=work, out=out) is not None, source
    # an other-Label folder is a hard root: listing it as a scratch root excuses nothing
    protected_list = sandbox.protected_locations(work, out, REPO, ENVIRON)
    argv = with_extra(probe_argv(work=work), "--ro-bind", str(work / "C02-cwd"), "/m")
    reason = sandbox.check_argv(
        sandbox.parse_bwrap(argv), work, protected_list, "/tmp", {}, {},
        scratch_roots=[work / "C01-cwd", work / "C01-tmp", work / "C02-cwd"],
        ancestor_only=sandbox.ancestor_only_locations(work, out, REPO, ENVIRON))
    assert reason is not None and "C02-cwd" in reason


# ---------------------------------------------------------------- top-level Work: no ancestor to lean on

RUN = PurePosixPath("/cwork")
RUN_OUT = PurePosixPath("/var/tmp/private")
RUN_REPO = PurePosixPath("/srv/repo")
RUN_ENVIRON = {"HOME": "/home/drill", "TMPDIR": "/tmp"}
RUN_SOURCES = ("/cwork", "/cwork/C02-cwd", "/cwork/arbitrary", "/cwork/C01-clone", "/cwork/C01-cwdx",
               "/cwork/C01-cwd/../C02-cwd")


def run_judge(argv):
    return judge(argv, work=RUN, out=RUN_OUT, repo=RUN_REPO, environ=RUN_ENVIRON)


def test_top_level_work_has_no_ancestor_to_protect_it() -> None:
    got = {sandbox._norm(p) for p in sandbox.protected_locations(
        RUN, RUN_OUT, RUN_REPO, RUN_ENVIRON)}
    assert "/cwork" not in got
    assert sandbox.ancestor_only_locations(RUN, RUN_OUT, RUN_REPO, RUN_ENVIRON) == []


def test_top_level_work_probe_and_scratch_descendants_are_accepted() -> None:
    base = probe_argv(work=RUN)
    assert run_judge(base) is None
    for option in ("--bind", "--ro-bind"):
        for source in ("/cwork/C01-cwd", "/cwork/C01-cwd/inner/deeper", "/cwork/C01-tmp",
                       "/cwork/C01-tmp/inner"):
            assert run_judge(with_extra(base, option, source, source)) is None, (option, source)


@pytest.mark.parametrize("option", ["--bind", "--ro-bind", "--bind-try", "--ro-bind-try",
                                    "--dev-bind"])
@pytest.mark.parametrize("source", RUN_SOURCES)
def test_top_level_work_binds_outside_the_scratch_roots_are_refused(option, source) -> None:
    """The folders need not exist: the decision is on the path alone."""
    for argv in (
            with_extra(probe_argv(work=RUN), option, source, source),
            ["bwrap", "--unshare-all", "--tmpfs", "/tmp", "--bind", "/cwork/C01-cwd",
             "/cwork/C01-cwd", option, source, source, "--", "true"]):
        reason = run_judge(argv)
        assert reason is not None, (option, source)


def test_top_level_work_gate_is_accepted_and_starts_nothing(monkeypatch) -> None:
    run = run_gate(monkeypatch, work=RUN, out=RUN_OUT, repo=RUN_REPO, environ=RUN_ENVIRON)
    assert run.result.ok, run.result.reason
    assert run.selftests == ["bwrap"] and run.spawns == []


@pytest.mark.parametrize("source", RUN_SOURCES[:4])
def test_top_level_work_gate_refuses_other_work_content(monkeypatch, source) -> None:
    run = run_gate(monkeypatch, work=RUN, out=RUN_OUT, repo=RUN_REPO, environ=RUN_ENVIRON,
                   prefixes=(source,))
    assert not run.result.ok and run.result.reason.startswith("bind source "), run.result.reason
    assert run.selftests == [] and run.spawns == []


def test_invalid_scratch_declarations_fail_closed() -> None:
    argv = probe_argv(work=RUN)
    protected = sandbox.protected_locations(RUN, RUN_OUT, RUN_REPO, RUN_ENVIRON)
    good = [RUN / "C01-cwd", RUN / "C01-tmp"]

    def check(roots):
        return sandbox.check_argv(sandbox.parse_bwrap(argv), RUN, protected, "/tmp", {}, {},
                                  scratch_roots=roots)

    assert check(good) is None
    for bad in (RUN, PurePosixPath("/"), PurePosixPath("/elsewhere"), "", RUN / ".." / "x"):
        reason = check([*good, bad])
        assert reason is not None and "scratch" in reason, repr(bad)
        reason = check([bad])
        assert reason is not None and "scratch" in reason, repr(bad)
