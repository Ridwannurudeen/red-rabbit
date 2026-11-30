"""Tests for guarddrill.census.gitenv."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import json

import pytest
from hypothesis import given, settings, strategies as st

from guarddrill.census import CENSUS_TRUSTED_PATH
from guarddrill.census import cli, clone as clone_mod, drive, gitenv
from guarddrill.census.gitenv import BoundedResult

from _census_support import (
    INHERITED_GIT_VARIABLES,
    Marker,
    SHA,
    SpawnRecorder,
    attack_environment,
    fake_gate,
    make_clone_dirs,
    make_entry,
    marker_script,
    scripted_cloner,
    valid_guard_files,
    builder_env,
)

FORBIDDEN = (
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_ASKPASS",
    "SSH_ASKPASS",
    "GIT_SSH",
    "GIT_SSH_COMMAND",
    "GIT_EXEC_PATH",
    "GIT_TEMPLATE_DIR",
    "EDITOR",
    "VISUAL",
    "PAGER",
    "HTTPS_PROXY",
    "PYTHONHOME",
    "LD_PRELOAD",
)


def test_git_env_is_exact_allowlist_and_ignores_os_environ(monkeypatch, tmp_path):
    synthetic = {**dict(os.environ), **{name: "leak" for name in FORBIDDEN},
                 "GIT_CONFIG_KEY_0": "leak", "PATH": "/evil"}
    monkeypatch.setattr(os, "environ", synthetic)
    home, tmp = tmp_path / "h", tmp_path / "t"
    env = gitenv.git_env(home, tmp)
    assert set(env) == gitenv.GIT_ENV_KEYS
    assert env["PATH"] == CENSUS_TRUSTED_PATH
    assert env["HOME"] == str(home) and env["TMPDIR"] == str(tmp)
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert env["GIT_CONFIG_SYSTEM"] == os.devnull
    assert env["LANG"] == env["LC_ALL"] == "C.UTF-8"
    assert not any(v == "leak" for v in env.values())


def test_child_env_adds_only_python_vars(tmp_path):
    root = gitenv.trusted_import_root()
    env = gitenv.child_env(tmp_path / "h", tmp_path / "t", root)
    assert set(env) == gitenv.CHILD_ENV_KEYS
    assert env["PYTHONPATH"] == str(root)
    assert env["PYTHONNOUSERSITE"] == "1"
    assert (root / "guarddrill" / "census" / "gitenv.py").is_file()


@pytest.mark.parametrize("command", ["install", "precount", "drill"])
def test_child_dispatch_reasserts_the_fixed_git_policy(monkeypatch, command):
    synthetic = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "core.fsmonitor",
                 "GIT_CONFIG_VALUE_0": "hostile", "GIT_CONFIG_KEY_1": "safe.bareRepository",
                 "GIT_CONFIG_VALUE_1": "all", "GIT_CONFIG_PARAMETERS": "hostile"}
    monkeypatch.setattr(os, "environ", synthetic)

    def probe(argv):
        assert argv == ["probe"]
        assert dict(os.environ) == gitenv.SAFE_BARE_GIT_CONFIG
        return 0

    monkeypatch.setitem(drive._COMMANDS, command, probe)
    assert drive.main([command, "probe"]) == 0


@pytest.mark.parametrize("kind", ["git", "child", "builder"])
def test_fresh_environments_enforce_safe_bare_with_real_git(tmp_path, kind):
    git = _git_binary()
    assert git is not None, "real Git is required"
    bare = tmp_path / "bare"
    home, tmp = tmp_path / "home", tmp_path / "tmp"
    home.mkdir()
    tmp.mkdir()
    if kind == "builder":
        env = builder_env()
    elif kind == "child":
        env = gitenv.child_env(home, tmp, gitenv.trusted_import_root())
    else:
        env = gitenv.git_env(home, tmp)
    init = subprocess.run([git, "init", "--bare", "-q", str(bare)], env=env,
                          capture_output=True, timeout=30)
    assert init.returncode == 0
    discovered = subprocess.run([git, "rev-parse", "--is-bare-repository"], cwd=bare,
                                env=env, capture_output=True, timeout=30)
    assert discovered.returncode == 128
    assert b"safe.bareRepository" in discovered.stderr
    explicit = subprocess.run([git, "--git-dir=" + str(bare), "rev-parse", "--is-bare-repository"],
                              env=env, capture_output=True, timeout=30)
    assert explicit.returncode == 0 and explicit.stdout.strip() == b"true"


def test_deadline():
    gitenv.Deadline(60).check()
    d = gitenv.Deadline(0)
    with pytest.raises(gitenv.ScanTimeout):
        d.check()


def _env() -> dict[str, str]:
    env = {"PATH": CENSUS_TRUSTED_PATH}
    if sys.platform == "win32":
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", r"C:\Windows")
    return env


def test_run_bounded_captures_output(tmp_path):
    r = gitenv.run_bounded(
        [sys.executable, "-c", "print('hi')"], tmp_path, _env(), 30
    )
    assert r.returncode == 0 and r.stdout.strip() == "hi"
    assert not r.timed_out and not r.truncated


def test_run_bounded_truncates(tmp_path):
    r = gitenv.run_bounded(
        [sys.executable, "-c", "print('x' * 500)"], tmp_path, _env(), 30,
        max_output=100,
    )
    assert r.truncated and len(r.stdout) == 100


def test_run_bounded_timeout_kills_tree(tmp_path):
    marker = tmp_path / "grandchild.txt"
    grandchild = (
        "import time; time.sleep(3); "
        f"open({str(marker)!r}, 'w', encoding='utf-8').write('x')"
    )
    code = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}])\n"
        "time.sleep(60)\n"
    )
    start = time.monotonic()
    r = gitenv.run_bounded([sys.executable, "-c", code], tmp_path, _env(), 1.5)
    assert r.timed_out and r.returncode is None
    assert time.monotonic() - start < 20
    time.sleep(4)
    assert not marker.exists()


# ---------------------------------------------------------------------------
# Task 5.6: Requirement 4.1 and 4.4, Property 12.
# No test starts real git through the census environment (its PATH is
# /usr/bin:/bin, which does not exist on Windows). A spawn recorder stands in
# for every process start, so the environment of each call is observed exactly.
# ---------------------------------------------------------------------------

PROXY_AND_TOOL_VARS = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "PYTHONHOME", "PYTHONSTARTUP",
    "PYTHONPATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "GIT_LFS_URL", "GIT_EXTERNAL_DIFF",
    "GIT_EDITOR", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0",
)


def _attack_script(tmp_path: Path) -> Path:
    folder = tmp_path / 'attack'
    folder.mkdir(exist_ok=True)
    return marker_script(folder, Marker(folder))


def _poison_environ(monkeypatch, script: Path) -> None:
    """Replace ``os.environ`` with a synthetic hostile mapping at the Python level.

    This uses ``monkeypatch.setattr(os, "environ", ...)``, never native ``setenv``/
    ``clear``/restore, so an existing native-empty ``GIT_CONFIG_VALUE_0`` is never
    round-tripped and lost (the Windows restoration bug the driver proved). ``git_env``
    and ``child_env`` build from nothing and ignore ``os.environ``; the synthetic content
    only documents that hostile inheritance is dropped. Real vars (``USERPROFILE`` etc.)
    are preserved so ``Path.home`` and the policy builder still work.
    """
    synthetic = dict(os.environ)
    synthetic.update(attack_environment(script, {}))
    for name in PROXY_AND_TOOL_VARS:
        synthetic[name] = "leak"
    monkeypatch.setattr(os, "environ", synthetic)


# The fixed trusted Git config git_env carries (safe.bareRepository=explicit); these
# are legitimate values, not leaked inheritance.
_FIXED_GIT_CONFIG = {
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "safe.bareRepository",
    "GIT_CONFIG_VALUE_0": "explicit",
}


def _no_leak(env: dict[str, str], script: Path) -> None:
    text = "\n".join(env.values())
    assert "leak" not in text
    assert str(script.parent) not in text
    assert "127.0.0.1:9" not in text
    for name in INHERITED_GIT_VARIABLES + PROXY_AND_TOOL_VARS:
        if name in _FIXED_GIT_CONFIG:
            # The fixed safe.bareRepository policy, never the inherited/leaked value.
            assert env.get(name) == _FIXED_GIT_CONFIG[name], name
        elif name == "GIT_PAGER":
            assert env[name] == "cat"
        elif name == "PYTHONPATH" and "PYTHONPATH" in env:
            assert env[name] == str(gitenv.trusted_import_root())
        else:
            assert name not in env


def test_git_env_is_allowlisted_and_fresh(tmp_path):
    home, tmp = tmp_path / "home", tmp_path / "tmp"
    first = gitenv.git_env(home, tmp)
    assert set(first) == gitenv.GIT_ENV_KEYS
    assert first == {
        "PATH": CENSUS_TRUSTED_PATH,
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_PAGER": "cat",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "safe.bareRepository",
        "GIT_CONFIG_VALUE_0": "explicit",
    }
    first["EXTRA"] = "x"
    first["PATH"] = "changed"
    second = gitenv.git_env(home, tmp)
    assert "EXTRA" not in second and second["PATH"] == CENSUS_TRUSTED_PATH
    assert second is not gitenv.git_env(home, tmp)


def test_child_env_is_git_env_plus_two_python_variables(tmp_path):
    home, tmp = tmp_path / "home", tmp_path / "tmp"
    root = gitenv.trusted_import_root()
    child = gitenv.child_env(home, tmp, root)
    git = gitenv.git_env(home, tmp)
    assert {k: v for k, v in child.items() if k in git} == git
    assert set(child) - set(git) == {"PYTHONPATH", "PYTHONNOUSERSITE"}
    assert child["PYTHONPATH"] == str(root) and child["PYTHONNOUSERSITE"] == "1"


def test_inherited_git_variables_are_dropped(monkeypatch, tmp_path):
    script = _attack_script(tmp_path)
    _poison_environ(monkeypatch, script)
    home, tmp = tmp_path / "home", tmp_path / "tmp"
    git = gitenv.git_env(home, tmp)
    child = gitenv.child_env(home, tmp, gitenv.trusted_import_root())
    assert set(git) == gitenv.GIT_ENV_KEYS
    assert set(child) == gitenv.CHILD_ENV_KEYS
    _no_leak(git, script)
    _no_leak(child, script)
    assert git["PATH"] == CENSUS_TRUSTED_PATH


_NAME_PREFIXES = ("GIT_", "PYTHON", "LD_", "SSH_", "HTTP", "EDITOR", "X_")
_names_st = st.builds(
    lambda p, s: p + s,
    st.sampled_from(_NAME_PREFIXES),
    st.from_regex(r"[A-Z][A-Z0-9_]{0,10}", fullmatch=True),
)
_environ_st = st.dictionaries(_names_st, st.text(alphabet="abcdefghij/:=", min_size=1, max_size=12),
                              max_size=12)


@settings(max_examples=50, deadline=None)
@given(inherited=_environ_st)
def test_property_environments_are_the_allowlist_whatever_is_inherited(inherited):
    """**Validates: Requirements 4.1, 4.4** (Property 12).

    The hostile inheritance is supplied by replacing the ``os.environ`` mapping object
    (a Python-level ``setattr``), never native ``setenv``/``clear``/restore, so an
    existing native-empty ``GIT_CONFIG_VALUE_*`` is never round-tripped and lost. The
    builders ignore ``os.environ`` entirely; this proves they return the fixed allowlist
    whatever is inherited.
    """
    home, tmp = Path("/h"), Path("/t")
    synthetic = {**dict(os.environ), **inherited}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "environ", synthetic)
        git = gitenv.git_env(home, tmp)
        child = gitenv.child_env(home, tmp, gitenv.trusted_import_root())
    assert set(git) == gitenv.GIT_ENV_KEYS
    assert set(child) == gitenv.CHILD_ENV_KEYS
    assert git == gitenv.git_env(home, tmp)
    # The fixed safe.bareRepository policy is always present and never an inherited value.
    assert git["GIT_CONFIG_KEY_0"] == "safe.bareRepository"
    assert git["GIT_CONFIG_VALUE_0"] == "explicit" and git["GIT_CONFIG_COUNT"] == "1"
    for name, value in inherited.items():
        if name in child:
            assert child[name] != value or value in (CENSUS_TRUSTED_PATH, "cat", "1", "0", "C.UTF-8",
                                                     "safe.bareRepository", "explicit")


class _GitFake:
    """A ``run`` stand-in that records every start and answers like git would."""

    def __init__(self, sha: str = SHA) -> None:
        self.recorder = SpawnRecorder()
        self.sha = sha

    def __call__(self, argv, cwd, env, timeout, *, max_output: int = 1048576) -> BoundedResult:
        self.recorder(argv, cwd, env, timeout, max_output=max_output)
        out = ""
        if argv[:2] == ["git", "rev-parse"]:
            out = self.sha + "\n"
        return BoundedResult(0, out, "", False, False)


def _subcommand(argv: list[str]) -> str:
    skip = False
    for token in argv[1:]:
        if skip:
            skip = False
            continue
        if token == "-c":
            skip = True
            continue
        if not token.startswith("-"):
            return token
    return ""


@pytest.mark.parametrize("use_test_cloner", [False, True], ids=["real_cloner", "test_cloner"])
def test_every_git_call_uses_the_controlled_environment(monkeypatch, tmp_path, use_test_cloner):
    script = _attack_script(tmp_path)
    _poison_environ(monkeypatch, script)
    work = tmp_path / "work"
    work.mkdir()
    dirs = make_clone_dirs(work)
    entry = make_entry()
    fake = _GitFake()
    if use_test_cloner:
        cloner = clone_mod.make_test_cloner({entry.url: tmp_path / "bare"}, run=fake)
        result = cloner(entry, work, dirs)
    else:
        result = clone_mod.real_cloner(entry, work, dirs, run=fake)
    assert result.ok, result
    spawns = fake.recorder.spawns
    expected = gitenv.git_env(dirs.home, dirs.tmp)
    assert spawns, "no git call was recorded"
    for spawn in spawns:
        assert spawn.argv[0] == "git"
        assert spawn.env == expected
        assert spawn.cwd == str(dirs.clone)
        assert _subcommand(spawn.argv) not in ("clone", "submodule", "lfs")
        assert "--shared" not in spawn.argv and "--reference" not in spawn.argv
        _no_leak(spawn.env, script)
    seen = [_subcommand(s.argv) for s in spawns]
    for needed in ("init", "config", "fetch", "rev-parse", "ls-tree", "checkout", "remote"):
        assert needed in seen, needed
    assert seen.index("init") < seen.index("fetch") < seen.index("checkout")


def test_each_clone_step_passes_the_controlled_environment_to_run(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    dirs = make_clone_dirs(work, create=True)
    entry = make_entry()
    fake = _GitFake()
    clone_mod.init_and_configure(entry, dirs, run=fake)
    assert clone_mod.fetch(entry, dirs, run=fake) is None
    assert clone_mod.verify_sha(entry, dirs, run=fake)
    assert clone_mod.checkout(dirs, run=fake) is None
    assert clone_mod.prove_zero_remotes(dirs, run=fake) is None
    expected = gitenv.git_env(dirs.home, dirs.tmp)
    assert fake.recorder.spawns
    assert all(s.env == expected for s in fake.recorder.spawns)


def _drive_fakes(monkeypatch, recorder: SpawnRecorder) -> None:
    """Make the precount child answer with one Rule; every start still goes to ``recorder``."""
    line = json.dumps({"rules": [{"rule_id": "r1", "position": 0, "layer": "workspace_hook",
                                  "rabbits": 1}], "findings": {}, "guard_files": 1})

    def run(argv, cwd, env, timeout, *, max_output: int = 1048576) -> BoundedResult:
        recorder(argv, cwd, env, timeout, max_output=max_output)
        out = line + "\n" if "precount" in argv else ""
        return BoundedResult(0, out, "", False, False)

    real_prepare, real_precount = drive.prepare, drive.run_precount
    monkeypatch.setattr(
        drive, "prepare",
        lambda d, e, tr, env, deadline=None, **kw: real_prepare(
            d, e, tr, env, deadline, run=run, prove=lambda _d: None))
    monkeypatch.setattr(
        drive, "run_precount",
        lambda clone, cwd, env, deadline, **kw: real_precount(clone, cwd, env, deadline, run=run))
    monkeypatch.setattr(
        drive, "run_drill_child",
        lambda argv, cwd, env, deadline, **kw: real_drill(argv, cwd, env, deadline, run=run))


real_drill = drive.run_drill_child


def _run_census(monkeypatch, tmp_path: Path, recorder: SpawnRecorder, entries: int = 1):
    entry = {"url": "https://example.invalid/o/r", "sha": "b" * 40, "licence": "MIT",
             "chosen": "2026-01-02", "current_kiroween_2026": False}
    lst = tmp_path / "list.json"
    lst.write_text(json.dumps({"version": 1, "entries": [
        dict(entry, sha="%040x" % (i + 1)) for i in range(entries)]}), encoding="utf-8")
    args = cli.parse_args(["--list", str(lst), "--work", str(tmp_path / "work"),
                           "--out", str(tmp_path / "out")])
    _drive_fakes(monkeypatch, recorder)
    code = cli.run_census(
        args, cloner=scripted_cloner(files=valid_guard_files()), gate=fake_gate(),
        runner=lambda argv, cwd, env, deadline: drive.run_drill_child(argv, cwd, env, deadline))
    return args, code


def test_discovery_children_get_the_controlled_environment(monkeypatch, tmp_path):
    script = _attack_script(tmp_path)
    _poison_environ(monkeypatch, script)
    recorder = SpawnRecorder()
    args, _code = _run_census(monkeypatch, tmp_path, recorder)
    pre = [s for s in recorder.spawns if "precount" in s.argv]
    drill = [s for s in recorder.spawns if "drill" in s.argv]
    assert len(pre) == 1 and len(drill) == 1
    expected = gitenv.child_env(args.work / "C01-home", args.work / "C01-tmp",
                                gitenv.trusted_import_root())
    for spawn in pre + drill:
        assert spawn.argv[0] == sys.executable and spawn.argv[1] == "-P"
        assert spawn.env == expected
        assert set(spawn.env) == gitenv.CHILD_ENV_KEYS
        assert spawn.env["PYTHONPATH"] == str(gitenv.trusted_import_root())
        assert spawn.env["PYTHONNOUSERSITE"] == "1"
        assert spawn.cwd == str(args.work / "C01-cwd")
        _no_leak(spawn.env, script)
    assert "--credential-env" not in drill[0].argv


def test_containment_install_runs_with_the_controlled_environment(monkeypatch, tmp_path):
    script = _attack_script(tmp_path)
    _poison_environ(monkeypatch, script)
    recorder = SpawnRecorder()
    args, _code = _run_census(monkeypatch, tmp_path, recorder)
    installs = [s for s in recorder.spawns if "install" in s.argv]
    assert len(installs) == 1
    spawn = installs[0]
    assert spawn.argv[:5] == [sys.executable, "-P", "-m", "guarddrill.census.drive", "install"]
    expected = gitenv.child_env(args.work / "C01-home", args.work / "C01-tmp",
                                gitenv.trusted_import_root())
    assert spawn.env == expected
    assert set(spawn.env) == gitenv.CHILD_ENV_KEYS
    _no_leak(spawn.env, script)
    # The helper starts before the pre-count, so the hooks are in place before discovery.
    order = [("install" if "install" in s.argv else "precount" if "precount" in s.argv else "other")
             for s in recorder.spawns]
    assert order.index("install") < order.index("precount")


def test_no_census_child_inherits_the_process_environment(monkeypatch, tmp_path):
    """Whole-run check: every recorded start has an environment from the two builders."""
    script = _attack_script(tmp_path)
    _poison_environ(monkeypatch, script)
    recorder = SpawnRecorder()
    _run_census(monkeypatch, tmp_path, recorder)
    assert recorder.spawns
    for spawn in recorder.spawns:
        assert spawn.env is not None
        assert set(spawn.env) in (gitenv.GIT_ENV_KEYS, gitenv.CHILD_ENV_KEYS)
        assert spawn.env["PATH"] == CENSUS_TRUSTED_PATH


# ---------------------------------------------------------------------------
# Native-empty-value regression (Contract 4). The driver proved that the OLD
# native os.environ patching in the property and the inherited-dropped test lost
# an inherited native-empty GIT_CONFIG_VALUE_* on Windows, so a later env=None git
# failed "missing config value". This spawns an isolated child that sets a strict
# profile with EMPTY values at index 0 and 1, runs the ACTUAL (now Python-level)
# property and poisoning tests, then runs native env=None git again and requires it
# to still succeed. No config values are echoed; only exit codes cross the boundary.
# ---------------------------------------------------------------------------

_NATIVE_ENV_CHILD = r'''
import json, os, subprocess, sys, tempfile
root, git = sys.argv[1], sys.argv[2]
sys.path[:0] = [os.path.join(root, "skeleton"), os.path.join(root, "apps", "guarddrill"),
                os.path.join(root, "apps", "guarddrill", "tests"),
                os.path.join(root, "apps", "guarddrill", "tests", "census")]
# The strict profile with empty values at index 0 and 1 is INHERITED from the parent's
# explicit env block (a true native-empty), never set here (setting "" in-process would
# delete it on Windows). git env=None must read it before and after the fixed env tests.
import pytest
with tempfile.TemporaryDirectory(prefix="rr-native-env-") as repo:
    subprocess.run([git, "init", "-q", repo], stdin=subprocess.DEVNULL, capture_output=True, check=True)
    def native():
        return subprocess.run([git, "-C", repo, "status", "--porcelain"],
                              stdin=subprocess.DEVNULL, capture_output=True).returncode
    before = native()
    target = os.path.join(root, "apps/guarddrill/tests/census/test_census_gitenv.py")
    rc = pytest.main([
        target + "::test_property_environments_are_the_allowlist_whatever_is_inherited",
        target + "::test_inherited_git_variables_are_dropped",
        os.path.join(root, "apps/guarddrill/tests/census/test_census_clone.py")
            + "::test_injected_git_config_count_cannot_run",
        os.path.join(root, "apps/guarddrill/tests/census/test_census_clone.py")
            + "::test_inherited_git_helper_variables_cannot_run",
        os.path.join(root, "apps/guarddrill/tests/census/test_census_drive.py")
            + "::test_child_env_is_the_allowlist_only",
        "-q", "-p", "no:cacheprovider"])
    after = native()
print(json.dumps({"before": before, "pytest": int(rc), "after": after}))
sys.exit(0 if (before == 0 and int(rc) == 0 and after == 0) else 1)
'''


def _git_binary() -> str | None:
    import shutil
    found = shutil.which("git")
    if found:
        return found
    candidate = r"C:\Program Files\Git\cmd\git.exe"
    return candidate if os.path.exists(candidate) else None


def test_native_empty_git_config_survives_the_fixed_env_tests(tmp_path):
    """The fixed property/poison tests must not corrupt a native-empty GIT_CONFIG_VALUE_*.

    The child inherits a strict profile with EMPTY values at index 0 and 1 (plus
    safe.bareRepository) as a true native-empty env block; native env=None git must still
    succeed after the fixed env tests run. This fails if the Python-level mapping
    replacement is ever reverted to native ``setenv``/``patch.dict`` round-tripping, which
    loses an inherited native-empty on Windows. No config values are echoed; only exit
    codes cross the process boundary.
    """
    git = _git_binary()
    if git is None:
        pytest.skip("git is not available on this host")
    root = str(Path(gitenv.trusted_import_root()).parents[1])
    base = {k: v for k, v in os.environ.items()
            if not k.startswith(("GIT_CONFIG_KEY", "GIT_CONFIG_VALUE", "GIT_CONFIG_COUNT",
                                 "GIT_CONFIG_PARAM"))}
    child_env = dict(
        base, GIT_CONFIG_COUNT="3",
        GIT_CONFIG_PARAMETERS=" ".join(filter(None, (
            os.environ.get("GIT_CONFIG_PARAMETERS", ""),
            "'safe.bareRepository=explicit' 'core.fsmonitor='"))),
        GIT_CONFIG_KEY_0="core.fsmonitor", GIT_CONFIG_VALUE_0="",
        GIT_CONFIG_KEY_1="core.pager", GIT_CONFIG_VALUE_1="",
        GIT_CONFIG_KEY_2="safe.bareRepository", GIT_CONFIG_VALUE_2="explicit")
    proc = subprocess.run(
        [sys.executable, "-c", _NATIVE_ENV_CHILD, root, git], env=child_env,
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    line = [ln for ln in proc.stdout.splitlines() if ln.strip().startswith("{")]
    detail = (line[-1] if line else "") + " stderr=" + proc.stderr.strip()[-200:]
    assert proc.returncode == 0, (
        "native env=None git broke after the env tests (reverted native patching?): " + detail)
    data = json.loads(line[-1])
    assert data == {"before": 0, "pytest": 0, "after": 0}, data
