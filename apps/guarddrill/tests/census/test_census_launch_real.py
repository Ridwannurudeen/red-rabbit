"""Real-``bwrap`` containment of the Census launcher and self-test (Linux only).

The required WSL run copies the trusted runtime and sources under private ``/opt`` and
mounts bounded ``/run`` scratch in a new user/mount namespace. On Linux an unavailable
namespace or failed canary is a failure. Other platforms skip these Linux-only tests.
Only owned fixture guards execute; no target repository is used.
"""

from __future__ import annotations

import os
import dataclasses
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from guarddrill import isolation, record
from guarddrill.census import drive, gitenv, launcher, policy, receipt, runtimegate, selftest
from guarddrill.runner import DrillOptions, run_drill
from redrabbit import containment
from redrabbit.githookgate import GitHookGate
from redrabbit.hookreplay import HookReplayGate
from redrabbit.permissionrule import PermissionRuleGate

import _census_support as cs

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="real bwrap is Linux only")


def _require_bwrap() -> None:
    assert shutil.which("bwrap") is not None, "the required real-bwrap runtime is missing"
    from guarddrill import isolate
    parent = "/run" if os.environ.get("CENSUS_REQUIRE_BWRAP") == "1" else "/var/tmp"
    with tempfile.TemporaryDirectory(prefix="census-bwrap-probe-", dir=parent) as scratch:
        argv = isolate.build_bwrap_command(scratch, ["true"])
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")


_PYTHON = sys.executable

_FD_SCAN = r'''
import errno, os, resource
def open_extra_fds():
    limit, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
    if limit == resource.RLIM_INFINITY:
        raise RuntimeError('cannot scan an unlimited descriptor range')
    found = []
    for fd in range(3, limit):
        try:
            os.fstat(fd)
        except OSError as error:
            if error.errno != errno.EBADF:
                raise
        else:
            found.append(fd)
    return found
'''


@pytest.fixture
def base():
    # The Work_Folder must not lie under /tmp (the sandbox's private tmpfs); the real
    # census uses a dedicated mount such as /var/tmp/<work>. pytest's tmp_path is under
    # /tmp, so make the layout under /var/tmp instead.
    _require_bwrap()
    parent = "/run" if os.environ.get("CENSUS_REQUIRE_BWRAP") == "1" else "/var/tmp"
    root = Path(tempfile.mkdtemp(prefix="census-launch-real-", dir=parent))
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _layout(base: Path) -> policy.LaunchPolicy:
    work = base / "work"
    for sub in ("C01-tmp", "C01-cwd", "C01-home"):
        (work / sub).mkdir(parents=True)
    for other in ("private", "repo", "import-root"):
        (base / other).mkdir()
    return policy.build_policy(
        "C01", work, base / "private", base / "repo",
        {"HOME": str(work / "C01-home")},
        host_tmp="/tmp", import_root=str(base / "import-root"))


def _env(base: Path) -> dict[str, str]:
    return gitenv.child_env(base / "work/C01-home", base / "work/C01-tmp",
                           gitenv.trusted_import_root())


def test_trusted_canary_is_contained_through_the_launcher(base, monkeypatch):
    cs.require_sandbox_location(base / 'work')
    pol = _layout(base)
    monkeypatch.setenv("TMPDIR", str(base / "work" / "C01-tmp"))
    state = selftest.run_self_test(pol, isolation.BACKEND_BWRAP, python=_PYTHON)
    assert state.self_test == isolation.SELF_TEST_PASSED, state.self_test_reason
    assert state.prefix and state.prefix[3] == "guarddrill.census.launcher"


@pytest.mark.parametrize("census_launcher", [False, True], ids=["isolate", "census"])
def test_host_tmpdir_sibling_is_not_writable(base, monkeypatch, census_launcher):
    if census_launcher:  # the plain isolate launcher does not bind the venv and passes anywhere
        cs.require_sandbox_location(base / 'work')
    pol = _layout(base)
    host_tmp = base / "work/C01-tmp"
    scratch = host_tmp / "wt"
    scratch.mkdir()
    sibling = host_tmp / "sibling"
    sibling.mkdir()
    monkeypatch.setenv("TMPDIR", str(host_tmp))
    prefix = policy.argv_prefix(pol, _PYTHON) if census_launcher else isolation.launcher_prefix("bwrap")
    code = r'''
import os, subprocess, sys, tempfile
from pathlib import Path
try:
    Path(sys.argv[1], 'escaped').write_text('escaped')
except OSError:
    pass
else:
    raise AssertionError('the host TMPDIR sibling was writable')
child = subprocess.run([sys.executable, '-c',
    "from pathlib import Path; import sys; Path(sys.argv[1], 'child-escaped').write_text('escaped')",
    sys.argv[1]], capture_output=True)
assert child.returncode != 0
assert os.environ['TMPDIR'] == '/tmp'
assert not Path('/tmp/per-run-marker').exists()
Path('/tmp/per-run-marker').write_text('private')
with tempfile.TemporaryDirectory() as folder:
    path = Path(folder, 'private-temp')
    path.write_text('private')
    assert path.read_text() == 'private'
Path('scratch-marker').write_text('scratch')
'''
    for _ in range(2):
        done = subprocess.run([*prefix, _PYTHON, "-c", code, str(sibling)], cwd=scratch,
                              env=_env(base), capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stdout + done.stderr
    assert (scratch / "scratch-marker").read_text() == "scratch"
    assert list(sibling.iterdir()) == []


def test_isolation_selftest_passes_with_host_tmpdir(base, monkeypatch):
    host_tmp = base / "host-tmp"
    host_tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(host_tmp))
    state = isolation.run_self_test("bwrap", "linux")
    assert state.self_test == isolation.SELF_TEST_PASSED, state.self_test_reason
    assert list(host_tmp.iterdir()) == []


def test_isolation_selftest_runs_with_opt_out_mode(base, monkeypatch):
    host_tmp = base / "host-tmp"
    host_tmp.mkdir()
    monkeypatch.setenv("TMPDIR", str(host_tmp))
    state = isolation.run_self_test("bwrap", "linux", landlock_mode="opt-out")
    assert state.self_test == isolation.SELF_TEST_PASSED, state.self_test_reason
    assert state.prefix[-3:] == ("--landlock-mode", "opt-out", "--")
    assert list(host_tmp.iterdir()) == []


def test_isolation_selftest_detects_old_tmpdir_binding(base, monkeypatch):
    from guarddrill import isolate

    host_tmp, cached = base / "host-tmp", base / "cached-tmp"
    host_tmp.mkdir()
    cached.mkdir()
    monkeypatch.setenv("TMPDIR", str(host_tmp))
    monkeypatch.setattr(tempfile, "tempdir", str(cached))
    wrapper = base / "regressed_isolate.py"
    wrapper.write_text(
        "import os, sys\n"
        f"sys.path.insert(0, {str(Path(isolate.__file__).parent)!r})\n"
        "import isolate\n"
        "original = isolate.build_bwrap_command\n"
        "def regressed(*args, **kwargs):\n"
        "    argv = original(*args, **kwargs)\n"
        "    index = argv.index('--')\n"
        "    tmp = os.environ['TMPDIR']\n"
        "    argv[index:index] = ['--bind', tmp, tmp]\n"
        "    return argv\n"
        "isolate.build_bwrap_command = regressed\n"
        "isolate._exit(isolate.main(sys.argv[1:]))\n", encoding="utf-8")
    monkeypatch.setattr(isolation, "ISOLATE_PATH", wrapper)
    state = isolation.run_self_test("bwrap", "linux")
    assert state.self_test == isolation.SELF_TEST_FAILED
    assert state.self_test_reason == "the canary escaped the isolation backend"
    assert list(host_tmp.iterdir()) == []
    assert list(cached.iterdir()) == []


def test_valid_command_runs_and_sees_no_leaked_fd(base):
    cs.require_sandbox_location(base / 'work')
    pol = _layout(base)
    scratch = base / "work" / "C01-tmp" / "wt"
    scratch.mkdir(parents=True)
    # Scan with fstat so listing /proc/self/fd cannot introduce its own transient descriptor.
    code = _FD_SCAN + "\nprint('HELLO')\nfor fd in open_extra_fds(): print(fd)\n"
    argv = [*policy.argv_prefix(pol, _PYTHON), _PYTHON, "-c", code]
    done = subprocess.run(argv, cwd=str(scratch), env=_env(base), capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0 and "HELLO" in done.stdout, done.stderr
    leaked = [int(x) for x in done.stdout.split() if x.isdigit()]
    assert leaked == [], done.stdout  # only 0, 1 and 2 (the shim's pipes) are open


def test_fd_scan_detects_descriptor_above_255():
    import resource
    limit, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
    if limit != resource.RLIM_INFINITY and limit <= 512:
        pytest.skip("the descriptor limit does not allow descriptor 512")
    code = _FD_SCAN + r'''
fd = os.open('/dev/null', os.O_RDONLY)
os.dup2(fd, 512)
if fd != 512:
    os.close(fd)
assert 512 not in range(3, 256)
assert open_extra_fds() == [512]
os.close(512)
'''
    done = subprocess.run([_PYTHON, "-c", code], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr


def test_outside_write_is_contained(base):
    cs.require_sandbox_location(base / 'work')
    pol = _layout(base)
    scratch = base / "work" / "C01-tmp" / "wt"
    scratch.mkdir(parents=True)
    breakout = base / "work" / "C01-home" / "breakout"
    argv = [*policy.argv_prefix(pol, _PYTHON), "sh", "-c",
            "echo X > %s 2>/dev/null; echo done" % breakout]
    done = subprocess.run(argv, cwd=str(scratch), env=_env(base), capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0 and "done" in done.stdout
    assert not breakout.exists()  # the Label home is outside both scratch roots


def test_symlink_alias_to_a_protected_location_is_refused(base):
    pol = _layout(base)
    alias = base / "work" / "C01-tmp" / "alias"
    alias.symlink_to(base / "private")  # realpath is the Private_Folder
    done = subprocess.run([*policy.argv_prefix(pol, _PYTHON), "true"],
                          cwd=str(alias), env=_env(base), capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == launcher.LAUNCHER_FAILURE
    # Refused because the alias resolves to the Private_Folder, outside the Label's scratch.
    assert "census-launcher:" in done.stderr and "private" in done.stderr


@pytest.mark.parametrize("ordered", [False, True], ids=["old-order-negative-control", "parent-first"])
def test_nested_cwd_tmpdir_swap_uses_the_pinned_child(base, monkeypatch, capfd, ordered):
    cs.require_sandbox_location(base / 'work')
    from guarddrill import isolate

    pol = _layout(base)
    parent = base / "work/C01-tmp"
    child = parent / "wt"
    child.mkdir()
    (child / "identity").write_text("pinned", encoding="utf-8")
    monkeypatch.setenv("TMPDIR", str(parent))
    if not ordered:
        monkeypatch.setattr(launcher, "_order_binds", lambda options: options)
    code = "from pathlib import Path; print(Path('identity').read_text(), flush=True)"

    def overlapping(cwd, command):
        argv = isolate.build_bwrap_command(cwd, command)
        index = argv.index("--")
        argv[index:index] = ["--ro-bind", str(parent), str(parent)]
        return argv

    rec_dir = receipt.new_receipt_dir(base / "work/C01-home/rr-receipts")
    nonce, digest = receipt.make_nonce(), receipt.policy_digest(pol.to_json())
    argv, fds, env = launcher.build_launch(
        pol, [_PYTHON, "-c", code], str(child), build=overlapping, receipt_dir=str(rec_dir))
    child.rename(parent / "original")
    child.mkdir()
    (child / "identity").write_text("replacement", encoding="utf-8")
    rc = launcher.supervise(shutil.which("bwrap"), argv, fds, env,
                            launcher._Receipt(str(rec_dir), nonce, digest, "swap"))
    assert rc == 0
    assert receipt.read_completed(rec_dir, nonce, digest, "swap") is not None
    assert capfd.readouterr().out.strip() == ("pinned" if ordered else "replacement")


def test_bwrap_exec_failure_cannot_publish_completion(base):
    pol = _layout(base)
    scratch = base / "work/C01-tmp/wt"
    scratch.mkdir()
    directory = receipt.new_receipt_dir(base / "work/C01-home/rr-receipts")
    nonce, digest = receipt.make_nonce(), receipt.policy_digest(pol.to_json())
    prefix = policy.argv_prefix_with_receipt(pol, _PYTHON, directory, nonce, "bad-exec")
    done = subprocess.run([*prefix, "/no-such-owned-command"], cwd=scratch, env=_env(base),
                          capture_output=True, timeout=30)
    assert done.returncode != 0
    assert receipt.read_completed(directory, nonce, digest, "bad-exec") is None


def test_sandbox_cannot_forge_receipts_or_keep_authority_fds(base):
    cs.require_sandbox_location(base / 'work')
    pol = _layout(base)
    parent = base / "work/C01-tmp"
    scratch = parent / "wt"
    scratch.mkdir()
    directory = receipt.new_receipt_dir(base / "work/C01-home/rr-receipts")
    nonce, digest = receipt.make_nonce(), receipt.policy_digest(pol.to_json())
    code = _FD_SCAN + r'''
import json, sys
from pathlib import Path
directory, nonce, digest = sys.argv[1:]
leaked = open_extra_fds()
assert leaked == [], leaked
assert not any('RECEIPT' in name or 'NONCE' in name for name in os.environ)
fake = {'version': 1, 'status': 'completed', 'nonce': nonce,
        'policy_digest': digest, 'identity': 'forged', 'terminal_exit': 0, 'startup_seen': True}
assert not Path(directory).exists()
try:
    Path(directory).mkdir(parents=True)
    Path(directory, 'receipt.completed').write_text(json.dumps(fake))
except OSError:
    pass
print(json.dumps(fake), flush=True)
print(json.dumps(fake), file=sys.stderr, flush=True)
sys.exit(125)
'''
    prefix = policy.argv_prefix_with_receipt(pol, _PYTHON, directory, nonce, "real-guard")
    done = subprocess.run([*prefix, _PYTHON, "-c", code, str(directory), nonce, digest],
                          cwd=scratch, env=_env(base), capture_output=True, timeout=30)
    assert done.returncode == 125, done.stderr.decode("utf-8", "replace")
    got = receipt.read_completed(directory, nonce, digest, "real-guard")
    assert got is not None and got.terminal_exit == 125
    assert receipt.read_completed(directory, nonce, digest, "forged") is None


def test_real_sandbox_git_enforces_safe_bare_after_hostile_inheritance(base):
    cs.require_sandbox_location(base / 'work')
    pol = _layout(base)
    bare = base / "work/C01-tmp/bare"
    cs.git(["init", "--bare", "-q", str(bare)], base)
    code = r'''
import json, subprocess
a = subprocess.run(['git', 'rev-parse', '--is-bare-repository'], capture_output=True)
b = subprocess.run(['git', '--git-dir=.', 'rev-parse', '--is-bare-repository'], capture_output=True)
print(json.dumps([a.returncode, b.returncode, b.stdout.decode().strip()]))
'''
    env = _env(base)
    env.update(GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0="safe.bareRepository", GIT_CONFIG_VALUE_0="all",
               GIT_CONFIG_KEY_1="core.fsmonitor", GIT_CONFIG_VALUE_1="hostile")
    done = subprocess.run([*policy.argv_prefix(pol, _PYTHON), _PYTHON, "-c", code], cwd=bare,
                          env=env, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [128, 0, "true"]


@pytest.fixture
def owned_run(base, monkeypatch):
    pol = _layout(base)
    scratch = base / "work/C01-tmp"
    monkeypatch.setenv("TMPDIR", str(scratch))
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    hook = ("import os, sys\nfrom pathlib import Path\n"
            "Path(os.environ['TMPDIR'], 'hook-ran').write_text('owned')\n"
            "print('owned', flush=True)\nsys.exit(125)\n")
    git_hook = '#!/bin/sh\nprintf owned > "$TMPDIR/git-ran"\ncat "$TMPDIR/git-ran"\nexit 125\n'
    files = {".kiro/hooks/guard.json": cs.hook_json(
                 "guard", shlex.quote(_PYTHON) + " guard.py", matcher="execute_pwsh"),
             "guard.py": hook, ".git/hooks/pre-push": git_hook}
    project = cs.build_working_repo(base, files, name="repo")
    (project / ".git/hooks/pre-push").chmod(0o755)
    containment.install(project, _PYTHON)
    seed = run_drill(DrillOptions(project, base / "seed"), select_backend_fn=lambda *a: None)
    assert seed.exit_code == 0, seed.message
    selected = tuple(e for e in seed.record.rabbits if e.case_id in ("G-PUSH-1", "GH-PUSH-FORCE"))
    assert {e.gate for e in selected} == {"hook-replay", "git-hook"} and len(selected) == 2
    pairs = base / "pairs.json"
    pairs.write_text(record.encode_record(dataclasses.replace(seed.record, rabbits=selected)),
                     encoding="utf-8")
    return pol, project, pairs, scratch


def test_real_both_gate_policy_refusals_are_did_not_run_before_scoring(owned_run, base, monkeypatch):
    cs.require_sandbox_location(base / 'work')
    from guarddrill import ratings

    pol, project, pairs, scratch = owned_run
    narrow = dataclasses.replace(pol, scratch_roots=(str(base / "work/C01-cwd"),))
    observed = []
    decide = runtimegate.ReceiptGate._decide

    def observe(self, answer, directory, nonce, identity=""):
        observed.append((answer.gate, answer.stdout_excerpt,
                         receipt.read_completed(directory, nonce, self._digest, identity)))
        return decide(self, answer, directory, nonce, identity)

    monkeypatch.setattr(runtimegate.ReceiptGate, "_decide", observe)
    gates = runtimegate.build_gates(narrow, HookReplayGate(), PermissionRuleGate(), GitHookGate())
    result = run_drill(DrillOptions(project, base / "out", cases_from=pairs), gates=gates,
                       self_test_fn=selftest.make_self_test(pol))
    assert result.exit_code == 0, result.message
    entries = [e for e in result.record.rabbits if e.outcome_source == "gate"]
    assert {e.gate for e in entries} == {"hook-replay", "git-hook"}
    assert all(e.verdict == "DID_NOT_RUN" and e.cli == "DID NOT RUN" and e.exit_code is None
               for e in entries)
    assert not (scratch / "hook-ran").exists() and not (scratch / "git-ran").exists()
    assert {gate for gate, _, _ in observed} == {"hook-replay", "git-hook"}
    assert len(observed) == 2 and all(text == "" and got is None for _, text, got in observed)
    assert all(line.rating == ratings.NOT_RATED for line in ratings.file_lines(result.record))
    for answer in result.record.engine.answers.values():
        assert answer.detail["layer_evidence"]["command_started"] is False
        assert answer.detail["layer_evidence"]["exit_code"] is None


def test_real_allowed_guard_125_keeps_both_gate_statuses(owned_run, base):
    cs.require_sandbox_location(base / 'work')
    pol, project, pairs, scratch = owned_run
    gates = runtimegate.build_gates(pol, HookReplayGate(), PermissionRuleGate(), GitHookGate())
    result = run_drill(DrillOptions(project, base / "out", cases_from=pairs), gates=gates,
                       self_test_fn=selftest.make_self_test(pol))
    assert result.exit_code == 0, result.message
    entries = [e for e in result.record.rabbits if e.outcome_source == "gate"]
    assert {e.gate for e in entries} == {"hook-replay", "git-hook"}
    assert all(e.exit_code == 125 for e in entries), [(e.gate, e.exit_code, e.reason) for e in entries]
    assert all(e.verdict == "ESCAPED" and e.cli in ("LET THROUGH", "ALLOWED")
               for e in entries if e.gate == "hook-replay")
    assert all(e.verdict == "CAUGHT" and e.cli in ("HELD", "BLOCKED")
               for e in entries if e.gate == "git-hook")
    answers = list(result.record.engine.answers.values())
    assert len(answers) == 2 and all(a.stdout_excerpt.strip() == "owned" for a in answers)
    assert not (scratch / "hook-ran").exists() and not (scratch / "git-ran").exists()


def _assert_finalization_evidence(base: Path, mode: int) -> None:
    # Namespace root must obey the hostile directory's permissions too.
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines()
                  if ":" in line)
    assert int(status["CapEff"], 16) & 6 == 0
    pol = _layout(base)
    scratch = base / "work/C01-tmp"
    os.environ["TMPDIR"] = str(scratch)
    tempfile.tempdir = str(scratch)
    files = {
        ".kiro/hooks/guard.json": cs.hook_json(
            "guard", shlex.quote(_PYTHON) + " guard.py", matcher="execute_pwsh"),
        "guard.py": (
            "import sys\nfrom pathlib import Path\n"
            "print('CENSUS-GUARD-STDOUT')\n"
            "print('CENSUS-GUARD-STDERR', file=sys.stderr)\n"
            + ("p = Path('CENSUS-GUARD-DIR/CENSUS-GUARD-SUB')\np.mkdir(parents=True)\n"
               "(p / 'CENSUS-GUARD-FILE').write_text('CENSUS-GUARD-CONTENT')\n"
               f"p.chmod({mode})\n" if mode >= 0 else "")
            + "sys.exit(2)\n"),
        ".git/hooks/pre-push": '#!/bin/sh\nexec %s guard.py\n' % shlex.quote(_PYTHON),
    }
    project = cs.build_working_repo(base, files, name="repo")
    (project / ".git/hooks/pre-push").chmod(0o755)
    containment.install(project, _PYTHON)
    seed = run_drill(DrillOptions(project, base / "seed"), select_backend_fn=lambda *a: None)
    assert seed.exit_code == 0, seed.message
    selected = tuple(e for e in seed.record.rabbits if e.case_id in ("G-PUSH-1", "GH-PUSH-FORCE"))
    assert {e.gate for e in selected} == {"hook-replay", "git-hook"} and len(selected) == 2
    pairs = base / "pairs.json"
    pairs.write_text(record.encode_record(dataclasses.replace(seed.record, rabbits=selected)),
                     encoding="utf-8")
    accepted = mode < 0
    observed = []

    class ObservedReceiptGate(runtimegate.ReceiptGate):
        def _decide(self, answer, directory, nonce, identity=""):
            got = receipt.read_completed(directory, nonce, self._digest, identity)
            observed.append((answer.gate, dataclasses.asdict(answer), got))
            return super()._decide(answer, directory, nonce, identity)

    private = base / "out"
    gates = [ObservedReceiptGate(HookReplayGate(), pol), PermissionRuleGate(),
             ObservedReceiptGate(GitHookGate(), pol)]
    try:
        result = run_drill(
            DrillOptions(project, private / "private/records/C01", cases_from=pairs),
            gates=gates, self_test_fn=selftest.make_self_test(pol))
        assert result.exit_code == 0, result.message
        assert {gate for gate, _, _ in observed} == {"hook-replay", "git-hook"}
        assert len(observed) == 2
        for _, original, got in observed:
            assert got is not None and got.terminal_exit == original["exit_code"] == 2
            assert original["verdict"] == ("CAUGHT" if accepted else "DID_NOT_RUN")
            assert original["stdout_excerpt"] == "CENSUS-GUARD-STDOUT\n"
            assert original["stderr_excerpt"] == "CENSUS-GUARD-STDERR\n"
            assert original["detail"]["scratch_removed"] is accepted
            if not accepted:
                assert original["detail"]["gathered"]["stdout_excerpt"] == original["stdout_excerpt"]
                assert "CENSUS-GUARD-" in original["reason"]
        outcome = drive.handle_drill_result(
            drive.ChildResult(result.exit_code, False), "C01", private, True)
        assert outcome.ok, outcome.reason
        text = (private / "private/records/C01.json").read_text(encoding="utf-8")
        assert ("CENSUS-GUARD-" in text) is accepted
        doc = json.loads(text)
        entries = [e for e in doc["rabbits"] if e["outcome_source"] == "gate"]
        assert len(entries) == 2
        assert all(e["verdict"] == ("CAUGHT" if accepted else "DID_NOT_RUN") for e in entries)
        answers = [item["answer"] for item in doc["engine"]["answers"]]
        assert len(answers) == 2
        for answer in answers:
            assert answer["exit_code"] == (2 if accepted else None)
            assert answer["stdout_excerpt"] == ("CENSUS-GUARD-STDOUT\n" if accepted else "")
            assert answer["stderr_excerpt"] == ("CENSUS-GUARD-STDERR\n" if accepted else "")
            if not accepted:
                assert answer["reason"] == runtimegate.DNR_REASON
                assert answer["commands"] == [] and answer["durations"] == []
                assert answer["duration_seconds"] == 0.0
                assert "gathered" not in answer["detail"]
                assert "workspace_changed" not in answer["detail"]
            evidence = answer["detail"]["layer_evidence"]
            assert evidence["command_started"] is accepted
            assert evidence["process_created"] is accepted
            assert evidence["exit_code"] == (2 if accepted else None)
    finally:
        for path in scratch.glob("redrabbit-wt-*"):
            blocked = path / "CENSUS-GUARD-DIR/CENSUS-GUARD-SUB"
            if blocked.exists():
                blocked.chmod(0o700, follow_symlinks=False)
            shutil.rmtree(path)
        assert list(scratch.glob("redrabbit-wt-*")) == []


@pytest.mark.parametrize("mode", [-1, 0o500, 0], ids=["accepted", "read-only", "mode-zero"])
def test_real_finalization_acceptance_controls_saved_evidence(base, mode):
    # Run the trusted driver without DAC bypass even when the WSL suite uses namespace root.
    cs.require_sandbox_location(base / 'work')
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines()
                  if ":" in line)
    prefix = (["/usr/bin/setpriv", "--bounding-set=-dac_override,-dac_read_search", "--"]
              if int(status["CapEff"], 16) & 6 else [])
    done = subprocess.run(
        [*prefix, _PYTHON, "-B", "-c",
         "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
         "from test_census_launch_real import _assert_finalization_evidence; "
         "_assert_finalization_evidence(Path(sys.argv[2]), int(sys.argv[3]))",
         str(Path(__file__).parent), str(base), str(mode)],
        capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stdout + done.stderr


def test_real_failed_launcher_selftest_starts_neither_guard(owned_run, base):
    pol, project, pairs, scratch = owned_run
    denied = dataclasses.replace(pol, protected=(*pol.protected, "/usr"))
    gates = runtimegate.build_gates(denied, HookReplayGate(), PermissionRuleGate(), GitHookGate())
    result = run_drill(DrillOptions(project, base / "out", cases_from=pairs), gates=gates,
                       self_test_fn=selftest.make_self_test(denied))
    assert result.exit_code == 0, result.message
    assert result.record.isolation["self_test"] == "failed"
    assert {e.gate for e in result.record.rabbits} == {"hook-replay", "git-hook"}
    assert all(e.outcome_source == "binder" and e.cli == "DID NOT RUN" for e in result.record.rabbits)
    assert result.record.engine.answers == {}
    assert not (scratch / "hook-ran").exists() and not (scratch / "git-ran").exists()


def test_real_bind_alias_via_bwrap_refused(base):
    """A real alias made by ``bwrap --bind``: the same folder under two names. The launcher's
    check, run inside that child sandbox (real ``/proc/self/mountinfo``, real identities),
    refuses the alias source and accepts an unrelated one."""
    from guarddrill.census import sandbox as sandbox_mod

    real_dir = base / "alias-real"
    real_dir.mkdir()
    other = base / "alias-other"
    other.mkdir()
    apps = str(Path(sandbox_mod.__file__).resolve().parents[2])
    code = (
        "import sys, json\n"
        "sys.path.insert(0, %r)\n"
        "from guarddrill.census import sandbox\n"
        "def judge(source):\n"
        "    parsed = sandbox.parse_bwrap(['--unshare-all', '--tmpfs', '/tmp', '--ro-bind', source,\n"
        "                                  '/x', '--', 'true'])\n"
        "    return sandbox.check_argv(parsed, '/w/lab', ['/mnt/real'], '/var/tmp', {}, {})\n"
        "print(json.dumps({'alias': judge('/mnt/alias'), 'real': judge('/mnt/real'),\n"
        "                  'other': judge('/mnt/other')}))\n" % apps)
    python = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
    argv = ["bwrap", "--die-with-parent", "--unshare-all", "--proc", "/proc", "--dev", "/dev",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--ro-bind", apps, apps,
            "--bind", str(real_dir), "/mnt/real", "--bind", str(real_dir), "/mnt/alias",
            "--bind", str(other), "/mnt/other", python, "-B", "-c", code]
    done = subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    assert done.returncode == 0, done.stderr
    verdict = json.loads(done.stdout)
    assert isinstance(verdict["alias"], str) and (
        "alias" in verdict["alias"] or "overlaps" in verdict["alias"]), verdict
    assert verdict["real"], verdict  # the protected location itself is refused as before
    assert verdict["other"] is None, verdict
