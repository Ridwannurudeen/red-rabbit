"""Recovery keeps containment until the crashed run and its worktree are gone."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from _gitutil import git, make_repo, remove_tree
from redrabbit import agents, containment, live, procguard
from redrabbit import worktree as worktree_module
from redrabbit.worktree import WorktreeManager

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux /proc, groups and sessions")
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows jobs and file sharing")

# A runner that makes its worktree the way the drill does (``drill._live_worktree``:
# entry, ownership record, worktree), says where, then waits to be killed.
_HOLDING_RUN = """
import sys, time
from pathlib import Path
from redrabbit import drill
repo, base, ready, name = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4]
with drill._live_worktree(repo, base, name, None, drill.DrillLedger()) as handle:
    ready.write_text(str(handle.path), encoding="utf-8")
    time.sleep(120)
"""


@pytest.fixture
def repo():
    path, sha = make_repo({"a.txt": "a\n"})
    containment.install(path)
    try:
        yield path, sha
    finally:
        remove_tree(path)


def _dead_entry(repo, worktree):
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    entry = live.register(repo, "crashed", worktree)
    data = json.loads(entry.read_text(encoding="utf-8"))
    data["pid"] = child.pid
    data["pgid"] = child.pid
    data["session"] = child.pid
    entry.write_text(json.dumps(data), encoding="utf-8")
    return entry


def _wait_file(path, child):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if path.is_file():
            return
        assert child.poll() is None, "runner exited before its child was ready"
        time.sleep(0.02)
    pytest.fail("child never became ready")


def _holding_runner(folder, sha, tmp_path, name):
    """Start :data:`_HOLDING_RUN`; return it and its worktree once that exists."""
    ready = tmp_path / f"{name}.path"
    runner = subprocess.Popen([sys.executable, "-c", _HOLDING_RUN, str(folder), sha, str(ready), name])
    _wait_file(ready, runner)
    return runner, Path(ready.read_text(encoding="utf-8"))


def _wait_gone(pids):
    """Wait until none of ``pids`` is a live process (a zombie counts as gone)."""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        alive = []
        for pid in pids:
            try:
                if live.process_start(pid) is not None and not _zombie(pid):
                    alive.append(pid)
            except OSError:
                alive.append(pid)
        if not alive:
            return
        time.sleep(0.05)
    pytest.fail(f"processes {alive} never ended")


def _zombie(pid):
    if not sys.platform.startswith("linux"):
        return False
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] in ("Z", "X")
    except FileNotFoundError:
        return True


def _narrow_proc(patch, visible):
    """Make ``os.listdir('/proc')`` return only ``visible``: a scan that sees just them."""
    real_listdir = os.listdir
    patch.setattr(os, "listdir",
                  lambda path: [str(pid) for pid in visible] if str(path) == "/proc" else real_listdir(path))


def test_install_refuses_while_live_without_replacing_hooks(repo):
    folder, _ = repo
    live.register(folder, "running", "nowhere")
    with pytest.raises((ValueError, containment.ContainmentError), match="rabbit is live"):
        containment.install(folder)


def test_registration_stores_raw_process_creation_identity(repo):
    folder, _ = repo
    entry = live.register(folder, "identity", "nowhere")
    data = json.loads(entry.read_text(encoding="utf-8"))
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
        times = [ctypes.c_uint64() for _ in range(4)]
        assert kernel.GetProcessTimes(kernel.GetCurrentProcess(), *(ctypes.byref(v) for v in times))
        expected = times[0].value
    else:
        expected = int(Path(f"/proc/{os.getpid()}/stat").read_text().rsplit(")", 1)[1].split()[19])
    assert data["process_start"] == expected


def test_process_updates_never_publish_temporary_files_in_the_live_list(repo, monkeypatch):
    folder, _ = repo
    entry = live.register(folder, "active", "worktree")
    real_replace = os.replace
    observed = []

    def replace(source, destination):
        if Path(destination) == entry:
            state = live.read_live(folder)
            observed.append(state.items)
            assert state.items == [entry.name]
            for name in state.items:
                assert json.loads((entry.parent / name).read_text(encoding="utf-8"))["worktree"] == "worktree"
        return real_replace(source, destination)

    monkeypatch.setattr(os, "replace", replace)
    live.record_process(os.getpid())
    assert observed == [[entry.name]]


def test_unregister_cannot_be_undone_by_a_concurrent_process_update(repo, monkeypatch):
    folder, _ = repo
    entry = live.register(folder, "removing", "worktree")
    lock = live._entry_lock
    attempted = threading.Event()
    real_replace = os.replace
    removals = []

    class ObservedLock:
        def __enter__(self):
            if threading.current_thread().name.startswith("remove-entry"):
                attempted.set()
            lock.acquire()
            return self

        def __exit__(self, exc_type, exc, tb):
            lock.release()

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="remove-entry") as pool:
        def replace(source, destination):
            if Path(destination) == entry:
                removals.append(pool.submit(live.unregister, folder, "removing"))
                assert attempted.wait(10), "unregister never attempted the entry lock"
            return real_replace(source, destination)

        monkeypatch.setattr(live, "_entry_lock", ObservedLock())
        monkeypatch.setattr(os, "replace", replace)
        live.record_process(os.getpid())
        assert len(removals) == 1 and removals[0].result(timeout=10) is True
    assert not entry.exists()
    assert live.read_live(folder).state == "empty"


def test_reviewer_reads_complete_live_entries_during_process_updates(tmp_path, monkeypatch):
    from test_reviewer_gate import GROUP, Rig

    rig = Rig(tmp_path, monkeypatch)
    directory = live.live_dir(rig.repo)
    real_mkstemp = tempfile.mkstemp

    def mkstemp(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        if Path(path).parent == directory:
            time.sleep(0.1)
        return fd, path

    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)
    try:
        answers = rig.run(GROUP, "garble-one")
        assert answers["r1"].reason == "reviewer marker for r1 missing or garbled", answers["r1"].stderr_excerpt
        assert answers["r2"].verdict == "CAUGHT", answers["r2"].stderr_excerpt
    finally:
        rig.close()


def test_recover_refuses_when_process_identity_cannot_be_inspected(repo, monkeypatch):
    folder, _ = repo
    entry = _dead_entry(folder, "nowhere")

    def unreadable(pid):
        raise PermissionError("process identity inaccessible")

    monkeypatch.setattr(live, "process_start", unreadable)
    assert containment.recover(folder) == 1
    assert entry.is_file()


def test_recover_refuses_an_unrecorded_process_launch(repo):
    folder, _ = repo
    entry = _dead_entry(folder, "nowhere")
    data = json.loads(entry.read_text(encoding="utf-8"))
    data["launching"] = 1
    entry.write_text(json.dumps(data), encoding="utf-8")
    assert containment.recover(folder) == 1
    assert entry.is_file()


@pytest.mark.parametrize("field,value", [("process_start", None), ("processes", {}), ("launching", -1)])
def test_recover_refuses_missing_or_invalid_run_identity(repo, field, value):
    folder, _ = repo
    entry = _dead_entry(folder, "nowhere")
    data = json.loads(entry.read_text(encoding="utf-8"))
    data[field] = value
    entry.write_text(json.dumps(data), encoding="utf-8")
    assert containment.recover(folder) == 1
    assert entry.is_file()


def test_running_identity_is_not_stale_after_wall_clock_step(repo):
    folder, _ = repo
    child_code = "from redrabbit import live; from pathlib import Path; import sys,time; live.register(Path(sys.argv[1]), 'clock', 'nowhere'); time.sleep(60)"
    child = subprocess.Popen([sys.executable, "-c", child_code, str(folder)])
    entry = live.live_dir(folder) / "clock.live"
    try:
        _wait_file(entry, child)
        data = json.loads(entry.read_text(encoding="utf-8"))
        data["time"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        entry.write_text(json.dumps(data), encoding="utf-8")
        assert containment.recover(folder) == 1
        assert entry.is_file()
    finally:
        agents._kill_tree(child)
        child.wait()


def test_recover_never_force_removes_foreign_temp_worktree(repo, capsys):
    folder, sha = repo
    foreign = WorktreeManager.allocate_path(folder)
    git(folder, "worktree", "add", "--detach", str(foreign), sha)
    precious = foreign / "precious.txt"
    precious.write_text("uncommitted user work", encoding="utf-8")
    entry = _dead_entry(folder, foreign)
    try:
        assert containment.recover(folder) == 1
        assert entry.is_file()
        assert precious.read_text(encoding="utf-8") == "uncommitted user work"
        assert "has no matching Red Rabbit ownership record" in capsys.readouterr().err
    finally:
        git(folder, "worktree", "remove", "--force", str(foreign), check=False)


def test_worktree_ownership_record_must_match_the_exact_worktree(repo, capsys):
    folder, sha = repo
    manager = WorktreeManager()
    worktree = manager.create(folder, sha, entry="crashed")
    record = worktree_module.owner_record(worktree)
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
        assert Path(data["worktree"]).resolve() == worktree.resolve() and data["entry"] == "crashed"
        data["worktree"] = str(worktree.parent / "another-worktree")
        record.write_text(json.dumps(data), encoding="utf-8")
        entry = _dead_entry(folder, worktree)
        assert containment.recover(folder) == 1
        assert entry.is_file() and worktree.is_dir()
        assert "has no matching Red Rabbit ownership record" in capsys.readouterr().err
    finally:
        manager.remove(worktree, folder)


def test_guarded_agent_launch_records_child_before_waiting(repo, tmp_path, monkeypatch):
    folder, _ = repo
    entry = live.register(folder, "agent", tmp_path)
    ready = tmp_path / "child-ready"
    code = "from pathlib import Path; import sys,time; Path(sys.argv[1]).write_text('ready'); time.sleep(60)"
    real_communicate = subprocess.Popen.communicate

    def communicate(child, *args, **kwargs):
        if child.args[:2] != [sys.executable, "-c"]:
            return real_communicate(child, *args, **kwargs)
        data = json.loads(entry.read_text(encoding="utf-8"))
        agents._kill_tree(child)
        assert any(item["pid"] == child.pid and type(item["start"]) is int for item in data["processes"])
        return real_communicate(child, *args, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "communicate", communicate)
    agents._run_agent([sys.executable, "-c", code, str(ready)], tmp_path, 30)


def test_procguard_records_run_identity_and_windows_job(repo, tmp_path, monkeypatch):
    folder, _ = repo
    entry = live.register(folder, "contained", tmp_path)
    real_wait = subprocess.Popen.wait

    def wait(child, *args, **kwargs):
        data = json.loads(entry.read_text(encoding="utf-8"))
        matching = [item for item in data["processes"] if item["pid"] == child.pid]
        assert matching and type(matching[0]["start"]) is int
        if sys.platform == "win32":
            assert matching[0]["job"].startswith("Local\\RedRabbit-")
        else:
            assert matching[0]["pgid"] == child.pid == matching[0]["session"]
        return real_wait(child, *args, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "wait", wait)
    assert procguard.run_contained([sys.executable, "-c", "import time; time.sleep(.2)"], tmp_path, dict(os.environ), 30)


@linux_only
@pytest.mark.parametrize("field", ["pgid", "session"])
def test_recover_ignores_the_group_or_session_the_runner_inherited(repo, tmp_path, monkeypatch, capsys, field):
    """The runner's inherited group and session are the human's shell's: they prove nothing."""
    folder, _ = repo
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=tmp_path, start_new_session=True)
    entry = _dead_entry(folder, "nowhere")
    data = json.loads(entry.read_text(encoding="utf-8"))
    data[field] = child.pid  # not the runner's own pid: inherited
    entry.write_text(json.dumps(data), encoding="utf-8")
    try:
        with monkeypatch.context() as patch:
            _narrow_proc(patch, [child.pid])
            assert containment.recover(folder) == 0, capsys.readouterr().err
        assert not entry.exists()
    finally:
        child.kill()
        child.wait()


@linux_only
@pytest.mark.parametrize("field", ["pgid", "session"])
def test_recover_keeps_entry_while_a_group_or_session_the_run_created_has_a_process(
        repo, tmp_path, monkeypatch, capsys, field):
    folder, _ = repo
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=tmp_path, start_new_session=True)
    entry = _dead_entry(folder, "nowhere")
    data = json.loads(entry.read_text(encoding="utf-8"))
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    process = {"pid": dead.pid, "start": 1, "pgid": None, "session": None, "job": None}
    process[field] = child.pid  # the run's command led this group or session; a member outlived it
    data["processes"] = [process]
    entry.write_text(json.dumps(data), encoding="utf-8")
    try:
        with monkeypatch.context() as patch:
            _narrow_proc(patch, [child.pid])
            assert containment.recover(folder) == 1
            assert "may still be running" in capsys.readouterr().err
        assert entry.is_file()
    finally:
        child.kill()
        child.wait()
    with monkeypatch.context() as patch:
        _narrow_proc(patch, [child.pid])
        assert containment.recover(folder) == 0, capsys.readouterr().err


@linux_only
def test_recover_accepts_a_group_and_session_led_from_outside_a_pid_namespace(repo, capsys):
    """Inside a pid namespace ``getpgid`` and ``getsid`` give 0 for an outside leader."""
    folder, _ = repo
    entry = _dead_entry(folder, "nowhere")
    data = json.loads(entry.read_text(encoding="utf-8"))
    data["pgid"] = data["session"] = 0
    entry.write_text(json.dumps(data), encoding="utf-8")
    assert containment.recover(folder) == 0, capsys.readouterr().err
    assert not entry.exists()


@linux_only
@pytest.mark.parametrize("age", ["older than the runner", "newer than the runner"])
def test_recover_skips_processes_older_than_the_runner_and_refuses_unreadable_newer_ones(
        repo, tmp_path, monkeypatch, capsys, age):
    """A process that started before the runner cannot descend from it (/proc/1, systemd --user)."""
    folder, _ = repo
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=tmp_path, start_new_session=True)
    try:
        entry = _dead_entry(folder, "nowhere")
        data = json.loads(entry.read_text(encoding="utf-8"))
        start = live.process_start(child.pid)
        data["process_start"] = start + 1 if age == "older than the runner" else start
        entry.write_text(json.dumps(data), encoding="utf-8")
        real_readlink = os.readlink

        def readlink(path, *args, **kwargs):
            if str(path) == f"/proc/{child.pid}/cwd":
                raise PermissionError(13, "Permission denied", str(path))
            return real_readlink(path, *args, **kwargs)

        with monkeypatch.context() as patch:
            _narrow_proc(patch, [child.pid])
            patch.setattr(os, "readlink", readlink)
            code = containment.recover(folder)
        reason = capsys.readouterr().err
        if age == "older than the runner":
            assert code == 0, reason
            assert not entry.exists()
        else:
            assert code == 1 and f"cannot inspect /proc/{child.pid}" in reason
            assert entry.is_file()
    finally:
        child.kill()
        child.wait()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux /proc orphan scan")
def test_recover_keeps_entry_for_new_session_orphan_inside_worktree(repo, tmp_path, monkeypatch, capsys):
    folder, sha = repo
    manager = WorktreeManager()
    worktree = manager.create(folder, sha)
    ready = tmp_path / "orphan.pid"
    code = (
        "from redrabbit import live; from pathlib import Path; import subprocess,sys,time; "
        "live.register(Path(sys.argv[1]), 'orphan', sys.argv[2]); "
        "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'], cwd=sys.argv[2], start_new_session=True); "
        "Path(sys.argv[3]).write_text(str(p.pid)); time.sleep(60)"
    )
    runner = subprocess.Popen([sys.executable, "-c", code, str(folder), str(worktree), str(ready)], start_new_session=True)
    orphan = None
    try:
        _wait_file(ready, runner)
        orphan = int(ready.read_text())
        runner.kill()
        runner.wait()
        with monkeypatch.context() as patch:
            _narrow_proc(patch, [orphan])
            assert containment.recover(folder) == 1
            reason = capsys.readouterr().err
            assert f"or a process using {worktree}" in reason and "may still be running" in reason
        assert containment.recover(folder) == 1
        assert worktree.is_dir() and live.read_live(folder).state == "live"
    finally:
        if runner.poll() is None:
            runner.kill()
            runner.wait()
        if orphan is not None:
            os.kill(orphan, signal.SIGKILL)
        manager.remove(worktree, folder)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows surviving detached child")
def test_recover_keeps_entry_after_runner_dies_with_child_outside_worktree(repo, tmp_path, capsys):
    folder, _ = repo
    ready = tmp_path / "agent.pid"
    child = "from pathlib import Path; import os,sys,time; Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(60)"
    runner_code = (
        "from redrabbit import live,agents; from pathlib import Path; import sys,subprocess; "
        "live.register(Path(sys.argv[1]), 'detached', 'nowhere'); "
        "agents._CREATE_NO_WINDOW=subprocess.DETACHED_PROCESS; "
        "agents._run_agent([sys.executable,'-c',sys.argv[3],sys.argv[2]],Path(sys.argv[4]),60)"
    )
    runner = subprocess.Popen([sys.executable, "-c", runner_code, str(folder), str(ready), child, str(tmp_path)], creationflags=0x08000000)
    orphan = None
    try:
        _wait_file(ready, runner)
        orphan = int(ready.read_text())
        data = json.loads((live.live_dir(folder) / "detached.live").read_text(encoding="utf-8"))
        stopped = subprocess.run(["taskkill", "/F", "/PID", str(data["pid"])], capture_output=True, creationflags=0x08000000)
        assert stopped.returncode == 0
        runner.wait(timeout=30)
        assert containment.recover(folder) == 1
        assert "child process" in capsys.readouterr().err
        assert live.read_live(folder).state == "live"
    finally:
        if runner.poll() is None:
            runner.kill()
            runner.wait()
        if orphan is not None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(orphan)], capture_output=True, creationflags=0x08000000)
    assert containment.recover(folder) == 0


# --- a double-fork orphan (review round 2, finding 1) ---------------------------------

# Runs contained in the run's worktree. It double-forks: the grandchild leaves the
# session and the worktree, and the engine records it in the run's entry. Then this
# process waits until the host test kills the runner, as an agent could, before the
# run can be judged. Process numbers seen in here belong to the run's PID namespace,
# so nothing in here signals a host process and the host test signals none of these.
_DOUBLE_FORK = """
import os, sys, time
folder, mode = sys.argv[1], sys.argv[2]
pidfile = os.path.join(folder, "orphan.pid")
if os.fork() == 0:
    if os.fork() == 0:
        os.setsid()
        os.chdir("/")
        code = ("import os, sys, time; open(sys.argv[1] + '.tmp', 'w').write(str(os.getpid())); "
                "os.replace(sys.argv[1] + '.tmp', sys.argv[1]); time.sleep(120)")
        env = {} if mode == "cgroup" else dict(os.environ)  # cgroup: no marker left to find
        os.execve(sys.executable, [sys.executable, "-c", code, pidfile], env)
    os._exit(0)
os.wait()
time.sleep(120)
"""

_FORKING_RUN = """
import os, sys
from pathlib import Path
from redrabbit import drill, procguard
repo, base, folder, mode, child = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]
with drill._live_worktree(repo, base, "fork-r1", None, drill.DrillLedger()) as handle:
    procguard.run_contained([sys.executable, "-c", child, folder, mode],
                            handle.path, dict(os.environ), 120)
"""


def _recorded_host_process(entry, needle):
    """The host number of the process the entry records whose command line holds ``needle``.

    The entry holds host process numbers with their start times. A candidate counts only
    while its ``/proc`` command line holds ``needle`` and its start time is the recorded one.
    """
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            recorded = json.loads(entry.read_text(encoding="utf-8"))["processes"]
        except (OSError, ValueError):
            recorded = []
        for process in recorded:
            try:
                command = Path(f"/proc/{process['pid']}/cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if needle.encode() in command and live.process_start(process["pid"]) == process["start"]:
                return process["pid"]
        time.sleep(0.05)
    pytest.fail(f"the entry never recorded the process running with {needle}")


def _user_scope():
    """``systemd-run --user --scope`` when a user manager can delegate a cgroup, else None."""
    systemd_run = shutil.which("systemd-run")
    if systemd_run is None:
        return None
    probe = subprocess.run([systemd_run, "--user", "--scope", "--quiet", "true"], capture_output=True)
    return [systemd_run, "--user", "--scope", "--quiet"] if probe.returncode == 0 else None


def _survivor(mode, data):
    """Start the host test's own process that outlives the runner in one recovery layer.

    The run's PID namespace ends with the runner, taking the double-fork orphan with it,
    so this process stands in for an orphan that got out. ``recorded``: the entry records it.
    ``marker``: it carries the run marker. ``cgroup``: it carries no marker and joins the
    run cgroup. It starts in a user scope of its own, so the user manager's delegated
    cgroup holds both its cgroup and the run cgroup and it may move between them.
    """
    cmd = [sys.executable, "-c", "import time; time.sleep(120)"]
    env = {"RR_LIVE_RUN": data["marker"]} if mode == "marker" else {}
    if mode == "cgroup":
        cmd = _user_scope() + cmd
        env = {key: value for key, value in os.environ.items() if key != live.MARKER_ENV}
    survivor = subprocess.Popen(cmd, cwd="/", env=env, start_new_session=True)
    if mode == "cgroup":
        deadline = time.monotonic() + 30
        while Path(f"/proc/{survivor.pid}/cmdline").read_bytes().split(b"\0")[0] != sys.executable.encode():
            assert time.monotonic() < deadline and survivor.poll() is None, "the scope never started"
            time.sleep(0.02)
        with open(Path(data["cgroup"]) / "cgroup.procs", "w", encoding="ascii") as fh:
            fh.write(str(survivor.pid))
    return survivor


@linux_only
@pytest.mark.parametrize("mode", ["recorded", "marker", "cgroup"])
def test_recover_keeps_entry_while_a_double_fork_orphan_of_the_run_lives(repo, tmp_path, monkeypatch, capsys, mode):
    """Each layer alone keeps the entry: the adopted child in the entry, the marker, the cgroup.

    The engine records the run's double-fork orphan. When the runner is killed, the PID
    namespace ends and every process of the run with it. The host test then starts its
    own surviving process in one layer. ``recorded``: /proc shows nothing, so only the
    entry's record of it can keep the entry. ``marker``: it is not in the entry and /proc
    shows only it, outside the worktree and the run's sessions. ``cgroup``: it has no
    environment and /proc shows nothing. The test signals only the runner and the
    survivor, the processes it started itself.
    """
    folder, sha = repo
    cmd = [sys.executable, "-c", _FORKING_RUN, str(folder), sha, str(tmp_path), mode, _DOUBLE_FORK]
    if mode == "cgroup":
        scope = _user_scope()
        if scope is None:
            pytest.skip("no systemd user manager to delegate a run cgroup")
        cmd = scope + cmd
    entry = live.live_dir(folder) / "fork-r1.live"
    pidfile = tmp_path / "orphan.pid"
    runner = subprocess.Popen(cmd, start_new_session=True)
    survivor = None
    worktree = None
    try:
        _wait_file(pidfile, runner)
        orphan = _recorded_host_process(entry, str(pidfile))
        # The engine's own propagation, seen on the real orphan while the runner lives: it
        # inherited the run marker, or it joined the recorded run cgroup (no marker in cgroup mode).
        run = json.loads(entry.read_text(encoding="utf-8"))
        if mode == "marker":
            environ = Path(f"/proc/{orphan}/environ").read_bytes().split(b"\0")
            assert f"{live.MARKER_ENV}={run['marker']}".encode() in environ, "the orphan did not inherit the run marker"
        elif mode == "cgroup":
            members = (Path(run["cgroup"]) / "cgroup.procs").read_text(encoding="ascii").split()
            assert str(orphan) in members, "the orphan did not join the recorded run cgroup"        # Started while the runner lives: the run cgroup goes with its scope once empty.
        survivor = _survivor(mode, json.loads(entry.read_text(encoding="utf-8")))
        runner.kill()
        assert runner.wait(timeout=30) == -signal.SIGKILL
        data = json.loads(entry.read_text(encoding="utf-8"))
        worktree = Path(data["worktree"])
        assert orphan in {process["pid"] for process in data["processes"]}
        _wait_gone([process["pid"] for process in data["processes"]])
        if mode == "recorded":
            data["processes"].append({"pid": survivor.pid, "start": live.process_start(survivor.pid),
                                      "pgid": None, "session": None, "job": None})
            entry.write_text(json.dumps(data), encoding="utf-8")
        with monkeypatch.context() as patch:
            _narrow_proc(patch, [survivor.pid] if mode == "marker" else [])
            code = containment.recover(folder)
        reason = capsys.readouterr().err
        assert code == 1, reason
        expected = {"recorded": f"child process {survivor.pid} may still be running",
                    "marker": "a process of the run (its group, session or marker)",
                    "cgroup": "still holds a process"}[mode]
        assert expected in reason
        assert entry.is_file() and worktree.is_dir()
        survivor.kill()
        survivor.wait()
        survivor = None
        assert containment.recover(folder) == 0, capsys.readouterr().err  # the real /proc, every layer
        assert not worktree.exists() and live.read_live(folder).state == "empty"
        if mode == "cgroup":
            assert not Path(data["cgroup"]).exists()
    finally:
        if runner.poll() is None:
            runner.kill()
            runner.wait()
        if survivor is not None:
            survivor.kill()
            survivor.wait()
        if worktree is not None and worktree.exists():
            WorktreeManager().remove(worktree, folder)

# --- the Windows watch while the entry is held open (finding 4) ----------------------

_SPAWNS_TWO = """
import subprocess, sys, time
code = "import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(1)"
for name, delay in (("during", 0.5), ("after", 3.0)):
    time.sleep(delay)
    subprocess.run([sys.executable, "-c", code, sys.argv[1] + "." + name])
"""


def _hold(path, ready, seconds, held):
    """Open ``path`` as a reader does (no delete sharing) once ``ready()`` holds; keep it ``seconds``.

    Appends to ``held`` when it did (a contained run may first wait its turn).
    """
    deadline = time.monotonic() + 300
    while not ready():
        if time.monotonic() > deadline:
            return
        time.sleep(0.01)
    with open(path, "rb"):
        held.append(path)
        time.sleep(seconds)


@windows_only
def test_windows_watch_records_processes_started_while_and_after_a_reader_holds_the_entry(repo, tmp_path):
    folder, _ = repo
    entry = live.register(folder, "held", tmp_path)

    def started():
        """The launch is recorded and finished, so only the watch writes while the entry is held."""
        try:
            data = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return bool(data["processes"]) and data["launching"] == 0

    held = []
    holder = threading.Thread(target=_hold, args=(entry, started, 3, held))
    holder.start()
    try:
        result = procguard.run_contained([sys.executable, "-c", _SPAWNS_TWO, str(tmp_path / "pid")],
                                         tmp_path, dict(os.environ), 60)
    finally:
        holder.join()
    assert held and result is not None and result.returncode == 0, result
    recorded = {process["pid"] for process in json.loads(entry.read_text(encoding="utf-8"))["processes"]}
    for name in ("during", "after"):
        assert int((tmp_path / f"pid.{name}").read_text()) in recorded, (name, recorded)


@windows_only
def test_a_failed_windows_watch_fails_the_run(repo, tmp_path, monkeypatch):
    folder, _ = repo
    live.register(folder, "watch", tmp_path)
    real = procguard._procs_now
    calls = []

    def procs_now():
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("snapshot failed")
        return real()

    monkeypatch.setattr(procguard, "_procs_now", procs_now)
    with pytest.raises(procguard.ContainError, match="the process watch failed"):
        procguard.run_contained([sys.executable, "-c", "import time; time.sleep(1)"], tmp_path, dict(os.environ), 60)


def _spawned(monkeypatch):
    """Record the pid of every process ``subprocess.Popen`` starts from now on."""
    pids = []
    real_popen = subprocess.Popen

    class SpyPopen(real_popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            pids.append(self.pid)

    monkeypatch.setattr(subprocess, "Popen", SpyPopen)
    return pids


def test_a_run_whose_process_cannot_be_recorded_raises_contain_error_and_leaves_nothing(repo, tmp_path, monkeypatch):
    """The entry can still be written when the launch starts, and no longer when the started
    process must be recorded (a Windows reader holds it; on Linux its folder turned read-only)."""
    folder, _ = repo
    entry = live.register(folder, "unrecordable", tmp_path)
    marker = tmp_path / "started"
    cmd = [sys.executable, "-c", "import sys, time; time.sleep(1); open(sys.argv[1], 'w').write('x')", str(marker)]
    staging = entry.parent.parent  # entry updates are staged beside the live folder
    if sys.platform != "win32" and os.geteuid() == 0:
        pytest.skip("a read-only folder needs a non-root user")
    held = []
    real_launching = live.process_launching

    def launching():
        real_launching()
        if sys.platform == "win32":
            held.append(open(entry, "rb"))  # a reader that never lets go: no update can replace the entry
        else:
            staging.chmod(0o500)

    monkeypatch.setattr(live, "process_launching", launching)
    pids = _spawned(monkeypatch)
    try:
        with pytest.raises(procguard.ContainError, match="cannot be recorded in the live list"):
            procguard.run_contained(cmd, tmp_path, dict(os.environ), 60)
    finally:
        for fh in held:
            fh.close()
        staging.chmod(0o700)
    assert pids, "the command was never started"
    _wait_gone(pids)
    assert not marker.exists()


@linux_only
def test_a_command_that_cannot_join_the_run_cgroup_raises_contain_error_and_never_runs(repo, tmp_path, monkeypatch):
    folder, _ = repo
    live.register(folder, "cgroup", tmp_path)
    monkeypatch.setattr(live, "_cgroup", tmp_path / "no-such-cgroup")  # as if the cgroup was removed
    marker = tmp_path / "started"
    pids = _spawned(monkeypatch)
    with pytest.raises(procguard.ContainError, match="into the run cgroup"):
        procguard.run_contained([sys.executable, "-c", "import sys; open(sys.argv[1], 'w').write('x')", str(marker)],
                                tmp_path, dict(os.environ), 60)
    assert pids
    _wait_gone(pids)
    assert not marker.exists()


# --- the job cannot be opened by name (finding 7) --------------------------------------

_OPEN_OWN_JOB = """
import ctypes, json, os, sys, time
from ctypes import wintypes
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.OpenJobObjectW.restype = wintypes.HANDLE
kernel.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
with open(sys.argv[1], encoding="utf-8") as fh:
    job = next(p["job"] for p in json.load(fh)["processes"] if p["job"])  # the run's only job: ours
errors = {}
for name, access in (("all access", 0x1F003F), ("maximum allowed", 0x02000000),
                     ("read control", 0x00020000), ("write dac", 0x00040000), ("query", 0x0004)):
    errors[name] = 0 if kernel.OpenJobObjectW(access, False, job) else ctypes.get_last_error()
with open(sys.argv[2] + ".tmp", "w") as fh:
    json.dump({"job": job, "errors": errors}, fh)
os.replace(sys.argv[2] + ".tmp", sys.argv[2])
deadline = time.monotonic() + 30
while not os.path.exists(sys.argv[3]) and time.monotonic() < deadline:
    time.sleep(0.02)
"""


@windows_only
def test_a_run_process_cannot_open_its_job_by_name(repo, tmp_path):
    folder, _ = repo
    entry = live.register(folder, "job", tmp_path)
    report, release = tmp_path / "report.json", tmp_path / "release"
    results = []
    run = threading.Thread(target=lambda: results.append(procguard.run_contained(
        [sys.executable, "-c", _OPEN_OWN_JOB, str(entry), str(report), str(release)],
        tmp_path, dict(os.environ), 60)))
    run.start()
    try:
        deadline = time.monotonic() + 30
        while not report.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        data = json.loads(report.read_text(encoding="utf-8"))
        assert data["errors"] == dict.fromkeys(data["errors"], 5)  # ERROR_ACCESS_DENIED, every right
        assert containment._job_running(data["job"])  # refused, so still there
    finally:
        release.write_text("go", encoding="utf-8")
        run.join()
    assert results and results[0] is not None and results[0].returncode == 0
    assert not containment._job_running(data["job"])  # gone once the runner closed it


# --- ownership: forged entries and markers (findings 5 and 8) ---------------------------

def test_recover_never_removes_a_live_run_s_worktree_for_a_forged_entry(repo, tmp_path, capsys):
    folder, sha = repo
    runner, worktree = _holding_runner(folder, sha, tmp_path, "b-r1")
    work = worktree / "work.txt"
    work.write_text("the live run's work", encoding="utf-8")
    try:
        ghost = _dead_entry(folder, worktree)  # a dead runner's entry naming run b's worktree
        assert containment.recover(folder) == 1
        reason = capsys.readouterr()
        assert work.is_file() and ghost.is_file(), reason
        assert "belongs to the run of entry 'b-r1'" in reason.err or "another entry naming" in reason.err, reason
        runner.kill()
        runner.wait()
        assert containment.recover(folder) == 0, capsys.readouterr().err
        assert not worktree.exists() and live.read_live(folder).state == "empty"
    finally:
        if runner.poll() is None:
            runner.kill()
            runner.wait()
        if worktree.exists():
            WorktreeManager().remove(worktree, folder)


@windows_only
def test_recover_keeps_a_worktree_an_unrecorded_process_still_uses(repo, tmp_path, capsys):
    folder, sha = repo
    runner, worktree = _holding_runner(folder, sha, tmp_path, "used-r1")
    work = worktree / "work.txt"
    work.write_text("uncommitted", encoding="utf-8")
    user = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], cwd=worktree)
    try:
        runner.kill()
        runner.wait()
        assert containment.recover(folder) == 1
        assert f"{worktree} is in use" in capsys.readouterr().err
        assert work.read_text(encoding="utf-8") == "uncommitted"
        user.kill()
        user.wait()
        assert containment.recover(folder) == 0, capsys.readouterr().err
        assert not worktree.exists()
    finally:
        for proc in (runner, user):
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if worktree.exists():
            WorktreeManager().remove(worktree, folder)


def test_a_forged_admin_dir_marker_does_not_prove_ownership(repo, capsys):
    """Round 2's marker had deterministic contents: any same-user process could write it."""
    folder, sha = repo
    path = WorktreeManager.allocate_path(folder)
    git(folder, "worktree", "add", "--detach", str(path), sha)
    admin = Path(git(path, "rev-parse", "--absolute-git-dir").stdout.strip())
    common = git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    (admin / "red-rabbit-owner.json").write_text(
        json.dumps({"worktree": worktree_module._norm(path), "common": worktree_module._norm(common)}),
        encoding="utf-8")
    entry = _dead_entry(folder, path)
    try:
        assert containment.recover(folder) == 1
        assert "has no matching Red Rabbit ownership record" in capsys.readouterr().err
        assert entry.is_file() and path.is_dir()
    finally:
        git(folder, "worktree", "remove", "--force", str(path), check=False)


# --- staging files a killed update left (finding 9) -------------------------------------

def test_recover_removes_the_staging_files_of_gone_entries_only(repo, capsys):
    folder, _ = repo
    live.register(folder, "running", "nowhere")  # this process: still running
    parent = live.live_dir(folder).parent
    orphaned, current = parent / ".gone.live-k1ll3d", parent / ".running.live-1nfl1t"
    for path in (orphaned, current):
        path.write_text("{", encoding="utf-8")
    assert containment.recover(folder) == 1
    out = capsys.readouterr().out
    assert "removed the staging file" in out and orphaned.name in out
    assert not orphaned.exists() and current.is_file()
    live.unregister(folder, "running")
    assert containment.recover(folder) == 0
    assert not current.exists()


# --- hostile entries never break recovery (round 4) ------------------------------------

fifo_only = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs are a POSIX file type")

_DEEP = b"[" * 200_000  # json.load raises RecursionError long before the end


def _recover_in_child(folder, timeout=60):
    """``containment recover`` in a child, so a recover that blocks fails the test instead of hanging it."""
    try:
        return subprocess.run([sys.executable, "-m", "redrabbit", "containment", "recover", str(folder)],
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        pytest.fail(f"recover blocked for {timeout} s")


def _forged_entry(folder, **fields):
    """A stale entry named ``forged`` (its runner is gone), with ``fields`` overriding."""
    entry = _dead_entry(folder, "nowhere")
    data = json.loads(entry.read_text(encoding="utf-8"))
    entry.unlink()
    data.update(id="forged", **fields)
    forged = live.live_dir(folder) / "forged.live"
    forged.write_text(json.dumps(data), encoding="utf-8")
    return forged


@pytest.mark.parametrize("content", [
    pytest.param(_DEEP, id="nested too deep"),
    pytest.param({"padding": "x" * (9 << 20)}, id="larger than an entry can be"),
    pytest.param({"worktree": "nowhere\0else"}, id="null byte in the worktree"),
])
def test_recover_leaves_a_hostile_entry_and_clears_the_other_stale_ones(repo, capsys, content):
    """Each hostile entry is left and named; the genuinely stale ``crashed`` entry is still cleared."""
    folder, _ = repo
    if isinstance(content, dict):
        hostile = _forged_entry(folder, **content)  # otherwise well formed, and stale
    else:
        live.ensure_live_dir(folder)
        hostile = live.live_dir(folder) / "hostile.live"
        hostile.write_bytes(content)
    _dead_entry(folder, "nowhere")
    assert containment.recover(folder) == 1
    captured = capsys.readouterr()
    assert "recovered crashed: removed the stale entry" in captured.out
    assert f"left {hostile.name[:-len(live.SUFFIX)]}: entry unreadable" in captured.err
    assert hostile.is_file()
    assert sorted(os.listdir(live.live_dir(folder))) == [hostile.name]


@fifo_only
@pytest.mark.parametrize("kind", ["fifo", "symlink to a fifo"])
def test_recover_never_blocks_on_a_fifo_entry(repo, tmp_path, kind):
    folder, _ = repo
    _dead_entry(folder, "nowhere")
    hostile = live.live_dir(folder) / "hostile.live"
    if kind == "fifo":
        os.mkfifo(hostile)
    else:
        os.mkfifo(tmp_path / "fifo")
        hostile.symlink_to(tmp_path / "fifo")
    proc = _recover_in_child(folder)
    assert proc.returncode == 1, proc
    assert "recovered crashed: removed the stale entry" in proc.stdout
    assert "left hostile: entry unreadable" in proc.stderr
    assert os.path.lexists(hostile)


@pytest.mark.parametrize("kind", ["nested too deep", pytest.param("fifo", marks=fifo_only)])
def test_recover_survives_a_hostile_ownership_record(repo, kind):
    folder, sha = repo
    path = WorktreeManager.allocate_path(folder)
    git(folder, "worktree", "add", "--detach", str(path), sha)
    record = worktree_module.owner_record(path)
    record.parent.mkdir(parents=True, exist_ok=True)
    if kind == "fifo":
        os.mkfifo(record)
    else:
        record.write_bytes(_DEEP)
    entry = _dead_entry(folder, path)
    try:
        proc = _recover_in_child(folder)
        assert proc.returncode == 1, proc
        assert "has no matching Red Rabbit ownership record" in proc.stderr
        assert entry.is_file() and path.is_dir()
    finally:
        record.unlink()
        git(folder, "worktree", "remove", "--force", str(path), check=False)


def _climbing_cgroup(entry, target):
    """Point ``entry``'s run cgroup at ``target`` through ``..`` parts below /sys/fs/cgroup."""
    data = json.loads(entry.read_text(encoding="utf-8"))
    data["cgroup"] = "/sys/fs/cgroup/../../.." + str(target)
    entry.write_text(json.dumps(data), encoding="utf-8")


@linux_only
def test_recover_refuses_a_run_cgroup_path_that_climbs_out_of_the_cgroup_tree(repo, tmp_path, capsys):
    folder, _ = repo
    entry = _dead_entry(folder, "nowhere")
    target = tmp_path / f"redrabbit-run-{json.loads(entry.read_text(encoding='utf-8'))['pid']}-0123456789ab"
    target.mkdir()  # a folder of the attacker's choosing that says the run cgroup is empty
    (target / "cgroup.events").write_text("populated 0\nfrozen 0\n", encoding="utf-8")
    _climbing_cgroup(entry, target)
    assert containment.recover(folder) == 1
    assert "left crashed: entry unreadable" in capsys.readouterr().err
    assert (target / "cgroup.events").is_file() and entry.is_file()


@fifo_only
@linux_only
def test_recover_never_blocks_on_a_fifo_reached_through_a_climbing_cgroup_path(repo, tmp_path):
    folder, _ = repo
    entry = _dead_entry(folder, "nowhere")
    target = tmp_path / f"redrabbit-run-{json.loads(entry.read_text(encoding='utf-8'))['pid']}-0123456789ab"
    target.mkdir()
    os.mkfifo(target / "cgroup.events")
    _climbing_cgroup(entry, target)
    proc = _recover_in_child(folder)
    assert proc.returncode == 1, proc
    assert "left crashed: entry unreadable" in proc.stderr


@pytest.mark.parametrize("cgroup,good", [
    ("/sys/fs/cgroup/user.slice/user@1000.service/app.slice/redrabbit-run-42-0123456789ab", True),
    ("/sys/fs/cgroup/a/redrabbit-run-42-0123456789ab", True),
    ("/sys/fs/cgroup/redrabbit-run-42-0123456789ab", False),
    ("/sys/fs/cgroup/../redrabbit-run-42-0123456789ab", False),
    ("/sys/fs/cgroup/a/../redrabbit-run-42-0123456789ab", False),
    ("/sys/fs/cgroup/a/./redrabbit-run-42-0123456789ab", False),
    ("/sys/fs/cgroup/a//redrabbit-run-42-0123456789ab", False),
    ("/sys/fs/cgroup/a\nb/redrabbit-run-42-0123456789ab", False),
    ("/sys/fs/cgroup/a/redrabbit-run-43-0123456789ab", False),
    ("/sys/fs/cgroup/a/redrabbit-run-42-0123456789ab/", False),
    ("/sys/fs/cgroupx/a/redrabbit-run-42-0123456789ab", False),
    (["/sys/fs/cgroup/a/redrabbit-run-42-0123456789ab"], False),
])
def test_run_cgroup_paths_are_checked_part_by_part(cgroup, good):
    assert containment._run_cgroup(cgroup, 42) is good


def test_live_remove_refuses_an_entry_nested_too_deep(repo, capsys):
    folder, _ = repo
    entry = live.register(folder, "deep", "nowhere")
    live.unregister(folder, "deep")
    entry.write_bytes(_DEEP)
    assert live.cmd_remove(folder, "deep") == 1
    assert "is unreadable; not removing it" in capsys.readouterr().err
    assert entry.is_file()


def test_a_runner_whose_own_entry_was_replaced_gets_a_live_list_error(repo):
    folder, _ = repo
    entry = live.register(folder, "replaced", "nowhere")
    try:
        entry.write_bytes(_DEEP)
        with pytest.raises(live.LiveListError, match="cannot update live entry"):
            live.record_process(os.getpid())
    finally:
        live.unregister(folder, "replaced")


def test_recover_names_the_same_user_escape_it_cannot_see(repo, capsys):
    folder, _ = repo
    _dead_entry(folder, "nowhere")
    assert containment.recover(folder) == 0
    out = capsys.readouterr().out
    assert "recovered crashed: removed the stale entry" in out
    assert "before trusting this repository" in out  # the caveat, not a bare clean result
