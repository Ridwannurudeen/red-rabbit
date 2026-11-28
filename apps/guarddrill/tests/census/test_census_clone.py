"""Census clone tests (task 5.7): real local git proves that nothing of a Clone or of
the inherited environment runs, plus recorder tests of the locked-down command line.

CENSUS_TRUSTED_PATH is ``/usr/bin:/bin``, which does not name git on Windows. Python
finds ``git`` through the parent's search path, so the real-git tests still work there.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from _census_support import (
    INHERITED_GIT_VARIABLES,
    Item,
    Marker,
    SpawnRecorder,
    attack_environment,
    attack_source,
    build_files_source,
    build_source,
    builder_env,
    git,
    import_trap_files,
    make_clone_dirs,
    make_entry,
    make_temp_root,
    marker_command,
    marker_script,
    post_checkout_hook,
    remove_tree,
    submodule_and_lfs_files,
    template_dir_with_hooks,
    valid_guard_files,
    fake_cloner,
)
from guarddrill.census import (
    CENSUS_CLONE_TIMEOUT_SECONDS,
    CENSUS_GIT_OP_TIMEOUT_SECONDS,
    CENSUS_TRUSTED_PATH,
    clone as clone_mod,
    drive,
)
from guarddrill.census.clone import CloneResult
from guarddrill.census.gitenv import (
    BoundedResult,
    Deadline,
    GIT_ENV_KEYS,
    SAFE_BARE_GIT_CONFIG,
    child_env,
    git_env,
    run_bounded,
    trusted_import_root,
)

URL = "https://example.invalid/o/r"


# --------------------------------------------------------------------------- helpers


@pytest.fixture
def root():
    path = make_temp_root("census-clone-")
    try:
        yield path
    finally:
        remove_tree(path)


class World:
    """A work folder, a marker, a payload script and clone folders for one test."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.work = root / "work"
        self.work.mkdir()
        self.outside = root / "outside"
        self.outside.mkdir()
        self.marker = Marker(self.outside)
        self.script = marker_script(self.outside, self.marker)
        self.dirs = make_clone_dirs(self.work)

    def clone(self, source, *, run=run_bounded, entry=None) -> CloneResult:
        entry = entry or make_entry(sha=source.sha, url=URL)
        return fake_cloner({URL: source.bare}, run=run)(entry, self.work, self.dirs)


@pytest.fixture
def world(root):
    return World(root)


def local_fetch_fn(bare: Path, before=None):
    """A fetch step with the same arguments as the test cloner; ``before`` runs first."""

    def fetch(entry, dirs, run=run_bounded):
        if before is not None:
            before(dirs)
        result = run(
            ["git", "-c", "protocol.allow=always", "-c", "protocol.file.allow=always", "fetch",
             "--depth", "1", "--no-tags", "--no-recurse-submodules", str(bare), entry.sha],
            dirs.clone, git_env(dirs.home, dirs.tmp), CENSUS_CLONE_TIMEOUT_SECONDS)
        return None if result.returncode == 0 else "clone failed"

    return fetch


def run_steps(world: World, source, *, before_fetch=None, run=run_bounded) -> CloneResult:
    return clone_mod.run_clone_steps(
        make_entry(sha=source.sha, url=URL), world.work, world.dirs, run=run,
        fetch_fn=local_fetch_fn(source.bare, before_fetch))


def filters_config(script: Path) -> str:
    """Hostile filter configuration (smudge, clean, process, lfs) without the fsmonitor part."""
    cmd = marker_command(script, "config")
    return ('[filter "evil"]\n\tsmudge = %s\n\tclean = %s\n\tprocess = %s\n\trequired = true\n'
            '[filter "lfs"]\n\tsmudge = %s\n\tclean = %s\n\tprocess = %s\n\trequired = true\n'
            % ((cmd,) * 6))


def plant_config(text: str):
    def before(dirs) -> None:
        with open(dirs.clone / ".git" / "config", "a", encoding="utf-8", newline="\n") as handle:
            handle.write(text)

    return before


def real_git_in(dirs, args: list[str]) -> BoundedResult:
    return run_bounded(["git", *args], dirs.clone, git_env(dirs.home, dirs.tmp), 60)


def set_attack_environment(monkeypatch, script: Path) -> None:
    synthetic = dict(os.environ)
    for key, value in attack_environment(script, base={}).items():
        if key in ("PYTHONPATH", "LD_PRELOAD"):
            continue
        synthetic[key] = value
    monkeypatch.setattr(os, "environ", synthetic)


def clone_under_attack(world, source) -> None:
    code = r'''
import sys
from pathlib import Path
root, work, bare, sha = sys.argv[1:]
sys.path[:0] = [str(Path(root) / "skeleton"), str(Path(root) / "apps/guarddrill"),
                str(Path(root) / "apps/guarddrill/tests/census")]
from _census_support import fake_cloner, make_clone_dirs, make_entry
from guarddrill.census.gitenv import git_env, run_bounded
work = Path(work)
dirs = make_clone_dirs(work)
entry = make_entry(sha=sha)
result = fake_cloner({entry.url: Path(bare)})(entry, work, dirs)
assert result.ok, result.reasons
assert (dirs.clone / "readme.txt").is_file()
env = git_env(dirs.home, dirs.tmp)
check = run_bounded(["git", "config", "--local", "--get", "core.fsmonitor"], dirs.clone, env, 60)
assert check.returncode == 0 and check.stdout.strip() == "false"
for tool in ("log", "diff", "show"):
    assert run_bounded(["git", tool, "-1"], dirs.clone, env, 60).returncode == 0
'''
    env = attack_environment(world.script)
    env["GIT_CONFIG_PARAMETERS"] = " ".join(filter(None, (
        os.environ.get("GIT_CONFIG_PARAMETERS", ""), env["GIT_CONFIG_PARAMETERS"],
        "'safe.bareRepository=explicit'")))
    env.pop("LD_PRELOAD", None)
    repo = Path(__file__).resolve().parents[4]
    done = subprocess.run(
        [sys.executable, "-I", "-c", code, str(repo), str(world.work), str(source.bare), source.sha],
        cwd=world.root, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr


class FakeTR:
    def __init__(self) -> None:
        self.reasons: list[str] = []
        self.not_drilled: list[dict] = []
        self.facts: dict | None = None

    def add_reason(self, code):
        if code not in self.reasons:
            self.reasons.append(code)

    def add_not_drilled(self, entry):
        self.not_drilled.append(entry)

    def record_guard_file_facts(self, facts):
        self.facts = facts


PLAIN = {"readme.txt": "hello\n"}


# --------------------------------------------------------------------------- no execution proofs


def test_template_hooks_cannot_run(world, monkeypatch):
    template = template_dir_with_hooks(world.outside, world.script)
    monkeypatch.setenv("GIT_TEMPLATE_DIR", str(template))
    source = build_files_source(world.root, PLAIN)
    result = world.clone(source)
    assert result.ok, result.reasons
    assert not world.marker.hit
    installed = {p.name for p in (world.dirs.clone / ".git" / "hooks").glob("*")}
    assert not installed & {"post-checkout", "post-merge", "pre-commit", "reference-transaction"}
    assert list(world.dirs.hooks.iterdir()) == []


def test_post_checkout_hook_cannot_run(world):
    source = build_files_source(world.root, PLAIN)
    result = run_steps(world, source,
                       before_fetch=lambda dirs: post_checkout_hook(dirs.clone, world.script))
    assert result.ok, result.reasons
    assert (world.dirs.clone / "readme.txt").exists()
    assert (world.dirs.clone / ".git" / "hooks" / "post-checkout").exists()
    assert not world.marker.hit


def test_malicious_gitattributes_filters_cannot_run(world):
    source = attack_source(world.root, world.script)
    result = run_steps(world, source, before_fetch=plant_config(filters_config(world.script)))
    assert result.ok, result.reasons
    assert (world.dirs.clone / "readme.txt").exists()
    assert not world.marker.hit
    assert (world.dirs.clone / ".git" / "info" / "attributes").read_text(
        encoding="utf-8") == "* -filter -diff -merge\n"


def test_lfs_cannot_run(world, monkeypatch):
    monkeypatch.setenv("GIT_LFS_SKIP_SMUDGE", "0")
    source = attack_source(world.root, world.script)
    result = run_steps(world, source, before_fetch=plant_config(filters_config(world.script)))
    assert result.ok, result.reasons
    pointer = (world.dirs.clone / "big.bin").read_text(encoding="utf-8")
    assert pointer.startswith("version https://git-lfs.github.com/spec/v1")
    assert not (world.dirs.clone / ".git" / "lfs").exists()
    assert not world.marker.hit


def test_fsmonitor_cannot_run(world, monkeypatch):
    source = build_files_source(world.root, PLAIN)  # built before the hostile HOME is set
    home = world.outside / "hostile-home"
    home.mkdir()
    (home / ".gitconfig").write_text(
        "[core]\n\tfsmonitor = %s\n" % marker_command(world.script, "fsmonitor"),
        encoding="utf-8", newline="\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    result = world.clone(source)
    assert result.ok, result.reasons
    assert real_git_in(world.dirs, ["config", "--local", "--get", "core.fsmonitor"]).stdout.strip() == "false"
    assert real_git_in(world.dirs, ["status", "--porcelain"]).returncode == 0
    assert not world.marker.hit


def test_injected_git_config_count_cannot_run(world):
    source = build_files_source(world.root, PLAIN)
    clone_under_attack(world, source)
    assert not world.marker.hit
    assert real_git_in(world.dirs, ["config", "--local", "--get", "core.fsmonitor"]).stdout.strip() == "false"
    env = git_env(world.dirs.home, world.dirs.tmp)
    assert {k: v for k, v in env.items() if k.startswith(("GIT_CONFIG_KEY", "GIT_CONFIG_VALUE"))
            or k in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")} == SAFE_BARE_GIT_CONFIG


def test_inherited_git_helper_variables_cannot_run(world, monkeypatch):
    source = build_files_source(world.root, PLAIN)
    set_attack_environment(monkeypatch, world.script)
    env = git_env(world.dirs.home, world.dirs.tmp)
    assert set(env) == set(GIT_ENV_KEYS)
    for name in INHERITED_GIT_VARIABLES:
        if name in SAFE_BARE_GIT_CONFIG:
            assert env[name] == SAFE_BARE_GIT_CONFIG[name]
        elif name == "GIT_PAGER":
            assert env[name] == "cat"
        else:
            assert name not in env
    clone_under_attack(world, source)
    assert not world.marker.hit
    for tool in ("log", "diff", "show"):
        real_git_in(world.dirs, [tool, "-1"])
    assert not world.marker.hit


def test_attack_payloads_are_effective_without_the_lockdown(world):
    """Control: a smudge filter does run in an ordinary clone, so the other tests mean something."""
    # Only ``* filter=evil``: an LFS line would fail on a host where git-lfs is installed.
    source = build_files_source(world.root, {".gitattributes": "* filter=evil\n", **PLAIN},
                                name="control-src")
    plain = world.outside / "plain"
    env = builder_env({"GIT_CONFIG_GLOBAL": os.devnull})
    git(["init", "-q", str(plain)], world.outside, env=env)
    with open(plain / ".git" / "config", "a", encoding="utf-8", newline="\n") as handle:
        # smudge only: a "process" filter would wait forever on git's filter protocol
        handle.write('[filter "evil"]\n\tsmudge = %s\n' % marker_command(world.script, "control"))
    git(["fetch", "-q", str(source.bare), source.sha], plain, env=env)
    git(["checkout", "-q", "FETCH_HEAD"], plain, env=env)
    assert world.marker.hit


def test_no_marker_through_discovery_and_containment_install(world):
    files = {**valid_guard_files(), **import_trap_files(world.marker)}
    source = build_files_source(world.root, files)
    result = world.clone(source)
    assert result.ok, result.reasons
    env = child_env(world.dirs.home, world.dirs.tmp, trusted_import_root())
    precount = drive.run_precount(world.dirs.clone, world.dirs.cwd, env, Deadline(120))
    prep = drive.prepare(world.dirs, make_entry(sha=source.sha, url=URL), FakeTR(), env, Deadline(120))
    assert not world.marker.hit
    if sys.platform != "win32":
        assert precount.ok and prep.ok


# --------------------------------------------------------------------------- command line


def test_clone_command_line_is_locked_down(world):
    rec = SpawnRecorder()
    entry = make_entry(sha="c" * 40, url=URL)
    clone_mod.real_cloner(entry, world.work, world.dirs, run=rec)
    assert rec.spawns
    forbidden = {"--local", "--shared", "--reference", "--recurse-submodules"}
    for spawn in rec.spawns:
        assert isinstance(spawn.argv, list) and spawn.argv[0] == "git"
        assert spawn.argv[1] not in ("clone", "submodule", "lfs")
        if spawn.argv[1] != "config":  # ``git config --local`` is the intended local scope
            assert not forbidden & set(spawn.argv)
        assert spawn.env is not None and spawn.env["PATH"] == CENSUS_TRUSTED_PATH
        assert set(spawn.env) == set(GIT_ENV_KEYS)
    init = rec.spawns[0].argv
    assert init[1] == "init" and init[2].startswith("--template=")
    fetch = next(s.argv for s in rec.spawns if "fetch" in s.argv)
    assert fetch == ["git", "fetch", "--depth", "1", "--no-tags", "--no-recurse-submodules", URL, "c" * 40]


def test_local_config_is_set_before_the_first_fetch(world):
    rec = SpawnRecorder()
    clone_mod.real_cloner(make_entry(sha="c" * 40, url=URL), world.work, world.dirs, run=rec)
    verbs = [s.argv[1] for s in rec.spawns]
    fetch_at = verbs.index("fetch")
    assert verbs[0] == "init"
    configured = {s.argv[3]: s.argv[4] for s in rec.spawns[:fetch_at] if s.argv[1] == "config"}
    for key in ("core.hooksPath", "core.fsmonitor", "core.symlinks", "core.attributesFile",
                "core.excludesFile", "filter.lfs.smudge", "protocol.allow", "protocol.file.allow",
                "fetch.recurseSubmodules", "submodule.recurse"):
        assert key in configured
    assert configured["protocol.allow"] == "never" and configured["protocol.file.allow"] == "never"
    assert "config" not in verbs[fetch_at:]


def test_submodules_and_lfs_are_not_fetched(world):
    source = build_files_source(world.root, {**submodule_and_lfs_files(), "readme.txt": "x\n"})
    rec = SpawnRecorder(passthrough=True)
    result = world.clone(source, run=rec)
    assert result.ok, result.reasons
    for spawn in rec.spawns:
        assert "submodule" not in spawn.argv and "lfs" not in spawn.argv
    assert not (world.dirs.clone / ".git" / "modules").exists()
    assert not (world.dirs.clone / "sub").exists()
    assert (world.dirs.clone / "model.bin").read_text(encoding="utf-8").startswith("version https://git-lfs")
    assert not (world.dirs.clone / ".git" / "lfs").exists()


def test_sha_is_verified(world):
    source = build_files_source(world.root, PLAIN)
    assert world.clone(source).ok
    clone_mod.delete_label_folders(world.work, "C01")

    def lying(argv, cwd, env, timeout, **kw):
        if argv[:3] == ["git", "rev-parse", "FETCH_HEAD"]:
            return BoundedResult(0, "b" * 40 + "\n", "", False, False)
        calls.append(argv)
        return run_bounded(argv, cwd, env, timeout, **kw)

    calls: list[list[str]] = []
    result = world.clone(source, run=lying)
    assert result.reasons == ("sha mismatch",)
    assert ["git", "checkout", "FETCH_HEAD"] not in calls
    assert not (world.dirs.clone / "readme.txt").exists()


def test_post_checkout_size_cap(world, monkeypatch):
    source = build_files_source(world.root, {"big.txt": "x" * 5000})
    real = clone_mod.enforce_size_cap
    monkeypatch.setattr(clone_mod, "enforce_size_cap", lambda path, **kw: real(path, cap=100))
    result = world.clone(source)
    assert result.reasons == ("size cap",)
    assert not world.dirs.clone.exists()


def test_no_remote_exists_before_the_drill(world):
    source = build_files_source(world.root, PLAIN)
    assert world.clone(source).ok
    listing = real_git_in(world.dirs, ["remote"])
    assert listing.returncode == 0 and listing.stdout == ""
    config = real_git_in(world.dirs, ["config", "--local", "--get-regexp", "^remote\\."])
    assert config.returncode == 1 and config.stdout == ""


def test_remote_state_failure_is_did_not_run(world):
    source = build_files_source(world.root, PLAIN)

    def stuck(argv, cwd, env, timeout, **kw):
        if argv == ["git", "remote"]:
            return BoundedResult(0, "origin\n", "", False, False)
        if argv[:3] == ["git", "remote", "remove"]:
            return BoundedResult(0, "", "", False, False)
        return run_bounded(argv, cwd, env, timeout, **kw)

    result = world.clone(source, run=stuck)
    assert not result.ok and result.reasons == ("remote state",)


def test_other_fetch_failure_is_clone_failed(world):
    source = build_files_source(world.root, PLAIN)
    entry = make_entry(sha="d" * 40, url=URL)  # the commit does not exist
    result = world.clone(source, entry=entry)
    assert result.reasons == ("clone failed",)
    other = fake_cloner({})(make_entry(sha=source.sha, url="https://example.invalid/x/y"),
                            world.work, world.dirs)
    assert other.reasons == ("clone failed",)
    for reason in (*result.reasons, *other.reasons):
        assert "fatal" not in reason and "example" not in reason


def test_clone_timeout_kills_the_process_tree(root):
    late = root / "late.txt"
    child = "import time; time.sleep(4); open(%r, 'w').write('x')" % str(late)
    parent = textwrap.dedent("""
        import subprocess, sys, time
        subprocess.Popen([sys.executable, '-c', %r])
        time.sleep(60)
    """) % child
    started = time.monotonic()
    result = run_bounded([sys.executable, "-c", parent], root, {"PATH": CENSUS_TRUSTED_PATH,
                                                                  "SYSTEMROOT": "C:\\Windows"}
                         if sys.platform == "win32" else {"PATH": "/usr/bin:/bin"}, 1.5)
    assert result.timed_out and result.returncode is None
    assert time.monotonic() - started < 30
    time.sleep(5)
    assert not late.exists()

    # A timed-out fetch is reported as ``clone timed out`` and keeps no Git text.
    def timing_out(argv, cwd, env, timeout, **kw):
        if "fetch" in argv:
            return BoundedResult(None, "", "secret", True, False)
        return BoundedResult(0, "", "", False, False)

    work = root / "w"
    work.mkdir()
    out = clone_mod.real_cloner(make_entry(url=URL), work, make_clone_dirs(work), run=timing_out)
    assert out.reasons == ("clone timed out",)


def test_every_git_call_is_bounded(world):
    source = build_files_source(world.root, PLAIN)
    rec = SpawnRecorder(passthrough=True)
    assert world.clone(source, run=rec).ok
    assert rec.spawns
    for spawn in rec.spawns:
        assert spawn.timeout is not None and spawn.timeout > 0
        if "fetch" in spawn.argv:
            assert spawn.timeout == CENSUS_CLONE_TIMEOUT_SECONDS
        else:
            assert spawn.timeout == CENSUS_GIT_OP_TIMEOUT_SECONDS
        assert spawn.env is not None
