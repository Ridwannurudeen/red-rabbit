"""Command-construction tests for the ``bwrap`` argument list (task 5.5).

Uses the non-executing observer only: no ``bwrap`` is started and no hook runs. The
argument list comes from ``isolate.build_bwrap_command`` and is judged by the census
allowlist (``sandbox.parse_bwrap`` and ``sandbox.check_argv``, Requirement 3.9).

Every path is a real folder under a throwaway root in the user's home (never under /tmp,\nwhich the Isolation_Gate keeps private), so the tests behave the
same on Windows and Linux. The interpreter prefixes are passed explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import sandbox
from guarddrill.linuxiso import landlock, supervisor

from _census_support import BwrapObserver, home_folder, make_protected_stand_ins


@pytest.fixture
def home_tmp():
    with home_folder() as folder:
        yield folder


@dataclass
class Layout:
    root: Path
    scratch: Path
    cwd: Path
    tmp: Path
    host_tmp: Path
    elsewhere: Path
    protected: list[Path]
    stand_ins: object


def _layout(root: Path) -> Layout:
    scratch = root / "scratch"
    cwd = scratch / "C01-cwd"
    tmp = scratch / "C01-tmp"
    host_tmp = root / "host-tmp"
    elsewhere = root / "elsewhere"
    for folder in (cwd, tmp, host_tmp / "x", elsewhere / "x", scratch / "C02"):
        folder.mkdir(parents=True, exist_ok=True)
    stand_ins = make_protected_stand_ins(root)
    protected = [stand_ins.home, stand_ins.home / ".ssh", stand_ins.home / ".aws",
                 stand_ins.home / ".config" / "git", scratch / "C02"]
    return Layout(root, scratch, cwd, tmp, host_tmp, elsewhere, protected, stand_ins)


def _judge(lay: Layout, argv: list[str]) -> str | None:
    parsed = sandbox.parse_bwrap(argv)
    return sandbox.check_argv(parsed, lay.scratch, lay.protected, lay.host_tmp, {},
                              {"TMPDIR": str(lay.host_tmp)})


def _with_extra(argv: list[str], *extra: str) -> list[str]:
    """Insert extra options before the ``--`` that starts the command."""
    index = argv.index("--")
    return argv[:index] + list(extra) + argv[index:]


def _observe(lay: Layout, prefixes: tuple[str, ...] | None = None) -> list[str]:
    observer = BwrapObserver()
    chosen = (str(lay.elsewhere / "x"),) if prefixes is None else prefixes
    return observer.observe(str(lay.cwd), ["true"], chosen)


def test_bwrap_unshares_everything(home_tmp):
    lay = _layout(home_tmp)
    argv = _observe(lay)
    assert "--unshare-all" in argv
    assert _judge(lay, argv) is None
    without = [a for a in argv if a != "--unshare-all"]
    reason = _judge(lay, without)
    assert reason is not None and "--unshare-all" in reason


def test_opt_out_drops_proc(home_tmp):
    lay = _layout(home_tmp)
    base = lambda cwd, command: _observe(lay)
    required = supervisor.make_path_builder(base, {}, "required")(str(lay.cwd), ["true"])
    opt_out = supervisor.make_path_builder(base, {}, "opt-out")(str(lay.cwd), ["true"])
    index = required.index("--proc")
    assert required[index:index + 2] == ["--proc", "/proc"]
    assert opt_out == required[:index] + required[index + 2:]
    assert "--unshare-all" in opt_out


@pytest.mark.parametrize("abi", range(7))
@pytest.mark.parametrize("requested", ["required", "opt-out"])
def test_unshare_all_stays_for_every_abi(home_tmp, abi, requested):
    decision = landlock.decide(abi, requested)
    if decision == "refuse":
        return
    lay = _layout(home_tmp)
    mode = "opt-out" if decision == "opt-out" else "required"
    build = supervisor.make_path_builder(lambda cwd, command: _observe(lay), {}, mode)
    argv = build(str(lay.cwd), ["true"])
    assert sandbox.parse_bwrap(argv).unshare_all


def test_only_the_scratch_folder_is_writable(home_tmp):
    lay = _layout(home_tmp)
    argv = _observe(lay)
    parsed = sandbox.parse_bwrap(argv)
    writable = [b for b in parsed.binds if b.writable]
    assert writable, "the working folder must be bound writable"
    scratch = str(lay.scratch).replace("\\", "/")
    for bind in writable:
        assert bind.source.startswith(scratch + "/"), bind
    # the interpreter prefix is read-only
    assert any(not b.writable and b.source.endswith("/elsewhere/x") for b in parsed.binds)
    # a writable bind outside the scratch folder is refused
    outside = _with_extra(argv, "--bind", str(lay.elsewhere), str(lay.elsewhere))
    reason = _judge(lay, outside)
    assert reason is not None and "writable bind" in reason
    # Reintroducing the old host temporary bind must still be refused.
    reason = _judge(lay, _with_extra(argv, "--bind", str(lay.host_tmp), str(lay.host_tmp)))
    assert reason is not None and "writable bind" in reason


def test_tmp_stays_the_private_tmpfs(home_tmp):
    lay = _layout(home_tmp)
    argv = _observe(lay)
    parsed = sandbox.parse_bwrap(argv)
    assert "/tmp" in parsed.tmpfs
    for bind in parsed.binds:
        assert bind.dest != "/tmp" and not bind.dest.startswith("/tmp/"), bind
    assert _judge(lay, argv) is None
    # a bind onto /tmp is refused
    reason = _judge(lay, _with_extra(argv, "--ro-bind", str(lay.cwd), "/tmp/x"))
    assert reason is not None and "/tmp" in reason
    # no private tmpfs is refused
    index = argv.index("--tmpfs")
    reason = _judge(lay, argv[:index] + argv[index + 2:])
    assert reason is not None and "tmpfs" in reason


def test_no_host_tmpdir_is_bound(home_tmp, monkeypatch):
    lay = _layout(home_tmp)
    monkeypatch.setenv("TMPDIR", str(lay.host_tmp))
    argv = _observe(lay)
    assert ("TMPDIR", "/tmp") in sandbox.parse_bwrap(argv).setenv
    host = str(lay.host_tmp).replace("\\", "/")
    for bind in sandbox.parse_bwrap(argv).binds:
        assert not bind.source.startswith(host), bind
        assert not bind.dest.startswith(host), bind
    assert _judge(lay, argv) is None
    # an interpreter prefix inside the inherited host TMPDIR is refused
    leaky = _observe(lay, prefixes=(str(lay.host_tmp / "x"),))
    reason = _judge(lay, leaky)
    assert reason is not None and "host temporary folder" in reason


def test_no_protected_location_is_bound(home_tmp):
    lay = _layout(home_tmp)
    argv = _observe(lay)
    protected = [str(p).replace("\\", "/") for p in lay.protected]
    for bind in sandbox.parse_bwrap(argv).binds:
        for root in protected:
            assert not sandbox._overlaps(bind.source, root), (bind, root)
    assert _judge(lay, argv) is None
    for hidden in (lay.stand_ins.home, lay.stand_ins.home / ".ssh", lay.scratch / "C02"):
        reason = _judge(lay, _observe(lay, prefixes=(str(hidden),)))
        assert reason is not None and "protected" in reason, hidden
    # a bind of an ancestor of a protected location is refused as well
    reason = _judge(lay, _observe(lay, prefixes=(str(lay.stand_ins.home.parent),)))
    assert reason is not None and "protected" in reason


# Feature: census, Property 5: The bwrap argument list is accepted only when the allowlist holds
# **Validates: Requirements 3.9**
@settings(max_examples=10, deadline=None)
@given(
    option=st.sampled_from(["--bind", "--ro-bind"]),
    source=st.sampled_from(["inside", "host_tmp", "protected", "protected_ssh", "elsewhere"]),
    dest=st.sampled_from(["/work", "/tmp/x"]),
    keep_unshare=st.booleans(),
    keep_tmpfs=st.booleans(),
)
def test_argv_accepted_only_when_the_allowlist_holds(option, source, dest, keep_unshare,
                                                     keep_tmpfs):
    with home_folder() as raw:
        lay = _layout(raw)
        sources = {
            "inside": lay.scratch / "inside",
            "host_tmp": lay.host_tmp / "x",
            "protected": lay.stand_ins.home,
            "protected_ssh": lay.stand_ins.home / ".ssh",
            "elsewhere": lay.elsewhere / "x",
        }
        argv = _observe(lay)
        if not keep_unshare:
            argv = [a for a in argv if a != "--unshare-all"]
        if not keep_tmpfs:
            index = argv.index("--tmpfs")
            argv = argv[:index] + argv[index + 2:]
        argv = _with_extra(argv, option, str(sources[source]), dest)
        expected_ok = (
            keep_unshare and keep_tmpfs
            and dest == "/work"
            and source in ("inside", "elsewhere")
            and not (option == "--bind" and source != "inside")
        )
        assert (_judge(lay, argv) is None) == expected_ok
