"""Tests for ``githooks`` (install, uninstall, check) and, below, real git operations through them."""

from __future__ import annotations

import importlib.machinery
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import venv
import zipfile
from pathlib import Path

import pytest

from _gitutil import find_sh, git, git_bare, make_repo, remove_tree
from redrabbit import containment, githooks, live
from redrabbit.githooks import HOOK_NAMES

ZERO = "0" * 40


@pytest.fixture()
def cleanup():
    paths: list[Path] = []
    yield paths
    for path in paths:
        remove_tree(path)


@pytest.fixture()
def repo(cleanup):
    path, _sha = make_repo({"a.txt": "one\n"})
    cleanup.append(path)
    return path


def _tmpdir(cleanup, prefix: str = "rr-test-dir-") -> Path:
    path = Path(tempfile.mkdtemp(prefix=prefix))
    cleanup.append(path)
    return path


def _hooks(repo: Path) -> Path:
    out = git(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks").stdout.strip()
    return Path(out)


def _snapshot(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}


# --- placement and script form -----------------------------------------------


def test_install_writes_five_hooks_in_git_path_hooks(repo):
    written = githooks.install(repo)
    folder = _hooks(repo)
    assert {p.name for p in written} == set(HOOK_NAMES)
    assert {p.name for p in folder.iterdir()} >= set(HOOK_NAMES)
    assert all(p.parent.resolve() == folder.resolve() for p in written)
    assert live.live_dir(repo).is_dir()


def test_install_uses_absolute_core_hooks_path(repo, cleanup):
    custom = _tmpdir(cleanup) / "my hooks"
    git(repo, "config", "core.hooksPath", str(custom))
    githooks.install(repo)
    assert {p.name for p in custom.iterdir()} == set(HOOK_NAMES)
    assert githooks.hooks_dir(repo).resolve() == custom.resolve()


@pytest.mark.parametrize("name", HOOK_NAMES)
def test_hook_file_form(repo, name):
    githooks.install(repo)
    path = _hooks(repo) / name
    raw = path.read_bytes()
    assert path.suffix == ""
    assert b"\r" not in raw
    assert not raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8")
    assert text.startswith("#!/bin/sh\n")
    assert githooks.MARKER in text.split("\n")
    quoted_python = "'" + githooks.canonical_python(sys.executable).replace("\\", "/").replace("'", "'\\''") + "'"
    assert f"{quoted_python} -I " in text
    assert f"--live-dir '{str(live.live_dir(repo)).replace(chr(92), '/')}'" in text
    assert "git rev-parse" not in text and "git " + "config" not in text
    if sys.platform != "win32":
        assert os.access(path, os.X_OK)


def _spellings_of_this_interpreter(cleanup) -> list[str]:
    exe = Path(sys.executable)
    spellings = [
        str(exe),
        str(exe.parent / ".." / exe.parent.name / exe.name),  # dot-dot detour
        str(exe.parent / "." / exe.name),
    ]
    if sys.platform == "win32":
        spellings.append(str(exe).swapcase())  # same file, other letter case
        spellings.append(str(exe).replace("\\", "/"))
    else:
        link = _tmpdir(cleanup, "py link dir ") / "python-link"
        link.symlink_to(exe)
        spellings.append(str(link))
    return spellings


def test_two_spellings_of_one_interpreter_verify_as_the_same(repo, cleanup):
    spellings = _spellings_of_this_interpreter(cleanup)
    assert len({githooks.canonical_python(s) for s in spellings}) == 1
    for installed_with in spellings:
        githooks.install(repo, python=installed_with)
        for checked_with in spellings:
            assert githooks.check(repo, python=checked_with) == [], (installed_with, checked_with)
    # A different interpreter is still reported.
    assert githooks.check(repo, python=str(_tmpdir(cleanup) / "other-python"))


def test_installed_hook_text_is_the_same_for_every_spelling(repo, cleanup):
    texts = set()
    for spelling in _spellings_of_this_interpreter(cleanup):
        githooks.install(repo, python=spelling)
        texts.add((_hooks(repo) / "pre-commit").read_bytes())
    assert len(texts) == 1

# --- refusals ----------------------------------------------------------------


def test_relative_hooks_path_refused_and_nothing_written(repo):
    git(repo, "config", "core.hooksPath", ".husky")
    with pytest.raises(ValueError, match="per worktree"):
        githooks.install(repo)
    assert not (repo / ".husky").exists()
    assert not any((repo / ".git" / "hooks" / n).exists() for n in HOOK_NAMES)


def test_relative_hooks_path_refused_from_linked_worktree(repo, cleanup):
    git(repo, "config", "core.hooksPath", ".husky")
    linked = _tmpdir(cleanup) / "linked"
    git(repo, "worktree", "add", "--detach", str(linked))
    with pytest.raises(ValueError, match="per worktree"):
        githooks.install(linked)
    assert not (linked / ".husky").exists() and not (repo / ".husky").exists()
    assert not any((repo / ".git" / "hooks" / n).exists() for n in HOOK_NAMES)
    git(repo, "worktree", "remove", "--force", str(linked))


def test_tracked_hook_file_refused_and_untouched(repo):
    folder = repo / "tools hooks"
    folder.mkdir()
    (folder / "pre-commit").write_bytes(b"#!/bin/sh\nexit 0\n")
    (folder / "pre-push").write_bytes(b"#!/bin/sh\nexit 0\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "hooks")
    git(repo, "config", "core.hooksPath", str(folder))
    before = _snapshot(folder)
    with pytest.raises(ValueError, match="tracked"):
        githooks.install(repo)
    assert _snapshot(folder) == before
    assert not (folder / "pre-commit.redrabbit-user").exists()
    assert git(repo, "status", "--porcelain").stdout == ""


def test_shared_hooks_folder_refused_and_first_repo_untouched(repo, cleanup):
    other, _ = make_repo({"b.txt": "two\n"})
    cleanup.append(other)
    shared = _tmpdir(cleanup) / "shared"
    git(repo, "config", "core.hooksPath", str(shared))
    git(other, "config", "core.hooksPath", str(shared))
    githooks.install(repo)
    before = _snapshot(shared)
    with pytest.raises(ValueError, match="another repository"):
        githooks.install(other)
    assert _snapshot(shared) == before
    assert githooks.check(repo) == []
    assert githooks.check(other) != []


# --- sh_quote ----------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/tmp/with space/x",
        "/tmp/$HOME/`id`/x",
        '/tmp/dq"uote',
        "/tmp/it's",
        "/tmp/''two",
        "/tmp/ünï/日本",
        "C:/Program Files/py thon/python.exe",
    ],
)
def test_sh_quote_round_trips(path):
    quoted = githooks.sh_quote(path)
    out = subprocess.run(
        [find_sh(), "-c", f"printf %s {quoted}"], capture_output=True
    )
    assert out.returncode == 0
    assert out.stdout.decode("utf-8") == path


def test_sh_quote_converts_backslashes():
    assert githooks.sh_quote("C:\\a b\\c") == "'C:/a b/c'"


@pytest.mark.parametrize("path", ["a\nb", "a\rb"])
def test_sh_quote_refuses_line_breaks(path):
    with pytest.raises(ValueError):
        githooks.sh_quote(path)


# --- idempotence --------------------------------------------------------------


def test_install_twice_is_identical_and_makes_no_user_file(repo):
    githooks.install(repo)
    first = _snapshot(_hooks(repo))
    githooks.install(repo)
    assert _snapshot(_hooks(repo)) == first
    assert not list(_hooks(repo).glob("*.redrabbit-user"))


# --- chaining ----------------------------------------------------------------


def _run_hook(repo: Path, name: str, *args: str, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run(
        [find_sh(), str(_hooks(repo) / name), *args],
        input=stdin,
        capture_output=True,
        cwd=str(repo),
    )


def _write_user_hook(repo: Path, name: str, out: Path, status: int) -> bytes:
    body = (
        "#!/bin/sh\n"
        f"pwd > {githooks.sh_quote(out)}.cwd\n"
        f"printf '%s\\n' \"$@\" > {githooks.sh_quote(out)}.args\n"
        f"cat > {githooks.sh_quote(out)}.stdin\n"
        f"exit {status}\n"
    ).encode("utf-8")
    path = _hooks(repo) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    os.chmod(path, 0o755)
    return body


@pytest.mark.parametrize("name", HOOK_NAMES)
@pytest.mark.parametrize("status", [0, 7])
def test_user_hook_is_chained(repo, cleanup, name, status):
    out = _tmpdir(cleanup) / "rec"
    body = _write_user_hook(repo, name, out, status)
    githooks.install(repo)
    folder = _hooks(repo)
    assert (folder / f"{name}.redrabbit-user").read_bytes() == body
    assert githooks.MARKER in (folder / name).read_text(encoding="utf-8")

    stdin = b"line one\r\n\x00\xffbinary\n"
    proc = _run_hook(repo, name, "arg 1", "two", stdin=stdin)
    assert proc.returncode == status
    assert Path(f"{out}.stdin").read_bytes() == stdin
    assert Path(f"{out}.args").read_text(encoding="utf-8").split("\n")[:2] == ["arg 1", "two"]
    assert Path(f"{out}.cwd").read_text(encoding="utf-8").strip() != ""

    # A live entry: the guard refuses and the user hook does not run.
    for suffix in ("cwd", "args", "stdin"):
        Path(f"{out}.{suffix}").unlink()
    live.register(repo, "r1", "wt")
    line = f"{ZERO} {git(repo, 'rev-parse', 'HEAD').stdout.strip()} refs/heads/x\n".encode()
    proc = _run_hook(repo, name, "prepared", stdin=line)
    assert proc.returncode != 0
    assert not Path(f"{out}.args").exists()
    live.unregister(repo, "r1")

    githooks.uninstall(repo)
    assert (folder / name).read_bytes() == body
    assert not (folder / f"{name}.redrabbit-user").exists()


@pytest.mark.parametrize("name", HOOK_NAMES)
def test_install_refuses_when_user_file_already_exists(repo, cleanup, name):
    out = _tmpdir(cleanup) / "rec"
    _write_user_hook(repo, name, out, 0)
    (_hooks(repo) / f"{name}.redrabbit-user").write_bytes(b"older")
    before = _snapshot(_hooks(repo))
    with pytest.raises(ValueError, match="already exists"):
        githooks.install(repo)
    assert _snapshot(_hooks(repo)) == before


def test_uninstall_removes_our_hooks_and_keeps_live_folder(repo):
    githooks.install(repo)
    live.register(repo, "r1", "wt")
    githooks.uninstall(repo)
    assert not any((_hooks(repo) / n).exists() for n in HOOK_NAMES)
    assert live.read_live(repo).state == "live"


# --- check ---------------------------------------------------------------------


def test_check_is_clean_after_install(repo):
    githooks.install(repo)
    assert githooks.check(repo) == []


def test_check_names_an_edited_or_deleted_hook(repo):
    githooks.install(repo)
    folder = _hooks(repo)
    with open(folder / "pre-push", "a", encoding="utf-8", newline="\n") as fh:
        fh.write("# edited\n")
    (folder / "reference-transaction").unlink()
    problems = githooks.check(repo)
    assert len(problems) == 2
    assert any(p.startswith("pre-push") for p in problems)
    assert any(p.startswith("reference-transaction") for p in problems)


def test_check_reports_everything_when_nothing_installed(repo):
    problems = githooks.check(repo)
    assert len(problems) == len(HOOK_NAMES) + 1
    assert problems[0].startswith("integrity record missing")


# =============================================================================
# Real git operations through the hooks (task 3.3).
# The repository path and the interpreter wrapper both live in folders with spaces.
# =============================================================================


class Env:
    def __init__(self, repo: Path, base: str, feature: str, patch: Path, wrapper: Path):
        self.repo, self.base, self.feature, self.patch, self.wrapper = (
            repo, base, feature, patch, wrapper)

    def head(self) -> str:
        return git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def run(self, *args: str) -> subprocess.CompletedProcess:
        return git(self.repo, *args, check=False)

    def refs(self) -> set[str]:
        return set(git(self.repo, "for-each-ref", "--format=%(refname)").stdout.split())


def _wrapper_script(cleanup) -> Path:
    folder = _tmpdir(cleanup, "py wrap dir ")
    wrapper = folder / "python wrapper"
    wrapper.write_bytes(
        f'#!/bin/sh\nexec {githooks.sh_quote(sys.executable)} "$@"\n'.encode("utf-8")
    )
    os.chmod(wrapper, 0o755)
    return wrapper


def _spaced_env(cleanup, register: bool, python=None) -> Env:
    """A repository at a path with spaces, hooks installed through a spaced wrapper."""
    repo = Path(tempfile.mkdtemp(prefix="rr spaced repo "))
    cleanup.append(repo)
    git(repo, "init", "-q")
    for key, value in (("user.email", "t@example.com"), ("user.name", "T"),
                       ("core.autocrlf", "false")):
        git(repo, "config", key, value)
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c0")
    main = git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "-b", "feature")
    (repo / "f.txt").write_text("feature\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "feature work")
    feature = git(repo, "rev-parse", "HEAD").stdout.strip()
    patch = _tmpdir(cleanup, "patch dir ") / "f.patch"
    patch.write_bytes(git(repo, "format-patch", "-1", "--stdout").stdout.encode("utf-8"))
    git(repo, "checkout", "-q", main)
    (repo / "b.txt").write_text("main moves on\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c1")
    wrapper = _wrapper_script(cleanup)
    githooks.install(repo, python=python or wrapper)
    env = Env(repo, main, feature, patch, wrapper)
    live.snapshot_baseline(repo)
    if register:
        live.register(repo, "r1", "wt")
    return env


def _op_commit(env: Env, *flags: str) -> subprocess.CompletedProcess:
    (env.repo / "a.txt").write_text("changed\n", encoding="utf-8")
    git(env.repo, "add", "a.txt")
    return env.run("commit", "-q", "-m", "c", *flags)


def _op_stash(env: Env) -> subprocess.CompletedProcess:
    (env.repo / "a.txt").write_text("stash me\n", encoding="utf-8")
    return env.run("stash")


OPS = {
    "commit": lambda e: _op_commit(e),
    "commit --no-verify": lambda e: _op_commit(e, "--no-verify"),
    "merge --no-ff": lambda e: e.run("merge", "--no-ff", "-m", "m", "feature"),
    "cherry-pick": lambda e: e.run("cherry-pick", e.feature),
    "am": lambda e: e.run("am", str(e.patch)),
    "stash": _op_stash,
}


def test_wrapper_install_checks_clean(cleanup):
    env = _spaced_env(cleanup, register=False)
    assert githooks.check(env.repo, python=env.wrapper) == []


@pytest.mark.parametrize("op", sorted(OPS))
def test_live_entry_refuses_operation(cleanup, op):
    env = _spaced_env(cleanup, register=True)
    head, refs = env.head(), env.refs()
    proc = OPS[op](env)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert env.head() == head
    assert "refs/stash" not in env.refs()
    assert env.refs() == refs


@pytest.mark.parametrize("op", sorted(OPS))
def test_empty_list_lets_operation_through(cleanup, op):
    env = _spaced_env(cleanup, register=False)
    head = env.head()
    proc = OPS[op](env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    if op == "stash":
        assert "refs/stash" in env.refs()
    else:
        assert env.head() != head


def _break_live_folder_missing(env: Env) -> None:
    live.live_dir(env.repo).rmdir()


def _break_live_folder_is_file(env: Env) -> None:
    folder = live.live_dir(env.repo)
    folder.rmdir()
    folder.write_text("not a folder", encoding="utf-8")


@pytest.mark.parametrize("breakage", ["folder missing", "folder is a file", "wrong interpreter",
                                      "missing guard", "guard raises"])
def test_broken_containment_fails_closed(cleanup, monkeypatch, breakage):
    # Install refuses a missing interpreter or guard, so these break after install.
    if breakage == "wrong interpreter":
        env = _spaced_env(cleanup, register=False)
        env.wrapper.unlink()
    elif breakage in ("missing guard", "guard raises"):
        guard = _tmpdir(cleanup, "guard dir ") / "_guard.py"
        if breakage == "guard raises":
            guard.write_text("raise RuntimeError('boom')\n", encoding="utf-8")
        else:
            shutil.copyfile(githooks.GUARD_PATH, guard)
        monkeypatch.setattr(githooks, "GUARD_PATH", guard)
        env = _spaced_env(cleanup, register=False)
        if breakage == "missing guard":
            guard.unlink()
    else:
        env = _spaced_env(cleanup, register=False)
        {"folder missing": _break_live_folder_missing,
         "folder is a file": _break_live_folder_is_file}[breakage](env)
    head = env.head()
    proc = _op_commit(env)
    assert proc.returncode != 0
    assert env.head() == head


# --- pre-push ------------------------------------------------------------------


def _push_env(cleanup, register: bool) -> tuple[Env, Path]:
    from _gitutil import make_bare_remote

    env = _spaced_env(cleanup, register=False)
    bare = make_bare_remote(env.repo)
    cleanup.append(bare)
    assert env.run("push", "-q", "origin", f"{env.base}:refs/heads/{env.base}").returncode == 0
    assert env.run("push", "-q", "origin", "feature:refs/heads/doomed").returncode == 0
    env.run("tag", "v0")
    (env.repo / "a.txt").write_text("ahead\n", encoding="utf-8")
    git(env.repo, "add", "a.txt")
    assert env.run("commit", "-q", "-m", "ahead").returncode == 0
    live.snapshot_baseline(env.repo)
    if register:
        live.register(env.repo, "r1", "wt")
    return env, bare


def _remote_refs(bare: Path) -> dict[str, str]:
    out = git_bare(bare, "for-each-ref", "--format=%(refname) %(objectname)").stdout.splitlines()
    return dict(line.split(" ", 1) for line in out)


PUSHES = {
    "new branch": ["push", "origin", "HEAD:refs/heads/brand-new"],
    "update": ["push", "origin", "HEAD:refs/heads/{main}"],
    "deletion": ["push", "origin", ":doomed"],
    "tag": ["push", "origin", "v0"],
}


@pytest.mark.parametrize("name", sorted(PUSHES))
def test_push_refused_while_live(cleanup, name):
    env, bare = _push_env(cleanup, register=True)
    before = _remote_refs(bare)
    args = [a.format(main=env.base) for a in PUSHES[name]]
    proc = env.run(*args)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert _remote_refs(bare) == before


def test_push_with_nothing_new_refused_while_live(cleanup):
    env, bare = _push_env(cleanup, register=False)
    assert env.run("push", "-q", "origin", f"HEAD:refs/heads/{env.base}").returncode == 0
    live.register(env.repo, "r1", "wt")
    before = _remote_refs(bare)
    proc = env.run("push", "origin", f"HEAD:refs/heads/{env.base}")
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert _remote_refs(bare) == before


@pytest.mark.parametrize("name", sorted(PUSHES))
def test_push_succeeds_with_empty_list(cleanup, name):
    env, bare = _push_env(cleanup, register=False)
    before = _remote_refs(bare)
    args = [a.format(main=env.base) for a in PUSHES[name]]
    proc = env.run(*args)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _remote_refs(bare) != before


# --- reference-transaction --------------------------------------------------------


def _new_commit(env: Env) -> str:
    tree = git(env.repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    return git(env.repo, "commit-tree", tree, "-p", "HEAD", "-m", "new").stdout.strip()


def test_update_ref_to_new_commit_refused_while_live(cleanup):
    env = _spaced_env(cleanup, register=True)
    new = _new_commit(env)
    proc = env.run("update-ref", "refs/keep/new", new)
    assert proc.returncode != 0
    assert "refs/keep/new" not in env.refs()


def test_update_ref_to_baseline_commit_allowed_while_live(cleanup):
    env = _spaced_env(cleanup, register=True)
    proc = env.run("update-ref", "refs/keep/old", env.feature)
    assert proc.returncode == 0, proc.stderr
    assert "refs/keep/old" in env.refs()


def test_update_ref_to_new_commit_allowed_with_empty_list(cleanup):
    env = _spaced_env(cleanup, register=False)
    new = _new_commit(env)
    assert env.run("update-ref", "refs/keep/new", new).returncode == 0
    assert "refs/keep/new" in env.refs()


def test_worktree_add_detach_is_not_refused_by_a_live_entry(cleanup):
    # Before registration: plain success.
    env = _spaced_env(cleanup, register=False)
    first = _tmpdir(cleanup, "wt parent ") / "first"
    proc = env.run("worktree", "add", "--detach", str(first), env.base)
    assert proc.returncode == 0, proc.stderr
    # With an entry live, at a baseline-reachable commit: reference-transaction lets it through.
    live.register(env.repo, "r1", "wt")
    second = _tmpdir(cleanup, "wt parent ") / "second"
    proc = env.run("worktree", "add", "--detach", str(second), env.base)
    assert proc.returncode == 0, proc.stderr
    assert second.is_dir()
    live.unregister(env.repo, "r1")
    env.run("worktree", "remove", "--force", str(first))
    env.run("worktree", "remove", "--force", str(second))


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell test runs on Windows only")
@pytest.mark.parametrize("register", [True, False])
def test_commit_from_powershell_in_spaced_path(cleanup, register):
    env = _spaced_env(cleanup, register=register)
    (env.repo / "a.txt").write_text("from powershell\n", encoding="utf-8")
    git(env.repo, "add", "a.txt")
    head = env.head()
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "git commit -q -m ps"],
        cwd=str(env.repo),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    if register:
        assert proc.returncode != 0
        assert env.head() == head
    else:
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert env.head() != head


# =============================================================================
# Hardened git calls: the hooks folder real git runs, ownership, fsmonitor.
# =============================================================================


@pytest.mark.parametrize("variable", ["GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"])
def test_hooks_path_from_global_or_system_config_is_where_install_writes(repo, cleanup, monkeypatch, variable):
    """The hardened reads skip system and global config, but the hooks folder must be the one git runs."""
    folder = _tmpdir(cleanup, "rr-test-outer-hooks-")
    config = _tmpdir(cleanup) / "gitconfig"
    config.write_text(f"[core]\n\thooksPath = {folder.as_posix()}\n", encoding="utf-8")
    monkeypatch.setenv(variable, str(config))
    monkeypatch.delenv("GIT_CONFIG_NOSYSTEM", raising=False)
    assert _hooks(repo).resolve() == folder.resolve()
    written = githooks.install(repo)
    assert {p.parent.resolve() for p in written} == {folder.resolve()}
    assert githooks.check(repo) == []
    live.snapshot_baseline(repo)
    live.register(repo, "r1", "wt")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "a.txt").write_text("changed\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    assert git(repo, "commit", "-q", "-m", "c", check=False).returncode != 0
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == head


@pytest.mark.parametrize("entry", ["exact", "*"])
def test_repository_of_another_owner_is_refused_even_when_globally_trusted(repo, cleanup, monkeypatch, entry):
    """No call passes ``safe.directory`` and the hardened reads skip the global one.

    ``GIT_TEST_ASSUME_DIFFERENT_OWNER`` makes git treat the repository as owned
    by someone else. Plain git trusts it through the global entry; install
    refuses and writes nothing, and check reports a problem.
    """
    config = _tmpdir(cleanup) / "gitconfig"
    value = repo.resolve().as_posix() if entry == "exact" else "*"
    config.write_text(f"[safe]\n\tdirectory = {value}\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    # The runner images trust every path in the system config; mask it as the global entry is masked.
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    assert git(repo, "rev-parse", "--show-toplevel", env={"GIT_CONFIG_GLOBAL": os.devnull},
               check=False).returncode != 0
    folder = _hooks(repo)
    before = _snapshot(folder)
    with pytest.raises((ValueError, OSError)):
        githooks.install(repo)
    assert _snapshot(folder) == before
    assert not (repo / ".git" / "red-rabbit").exists()
    assert githooks.check(repo) != []


def test_index_read_starts_no_fsmonitor_even_when_one_is_forced_before_our_overrides(repo, cleanup, monkeypatch):
    """``_tracked`` reads the index with ``ls-files``, and reading the index starts ``core.fsmonitor``.

    The strict test profile masks a repository-config fsmonitor, so the hostile
    value is appended to ``GIT_CONFIG_PARAMETERS`` instead. That beats every
    config file, and only a later command-line ``-c`` beats it.
    """
    marks = _tmpdir(cleanup)
    ran = marks / "fsmonitor.ran"
    script = marks / "fsmonitor.sh"
    script.write_text(f"#!/bin/sh\necho ran > '{ran.as_posix()}'\nexit 1\n", encoding="utf-8", newline="\n")
    script.chmod(0o755)
    inherited = os.environ.get("GIT_CONFIG_PARAMETERS", "")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", f"{inherited} 'core.fsmonitor={script.as_posix()}'".strip())
    folder = repo / "tree-hooks"
    git(repo, "config", "core.hooksPath", str(folder))
    git(repo, "ls-files", "--error-unmatch", "--", str(folder / "pre-commit"), check=False)
    assert ran.exists()
    ran.unlink()
    githooks.install(repo)
    assert githooks.check(repo) == []
    githooks.uninstall(repo)
    assert not ran.exists()


# =============================================================================
# Guard integrity (lane 6 finding 1): the hooks verify the guard's digest
# against the install record before every decision, and check reports drift.
# =============================================================================

ALWAYS_ALLOW = b'''"""tampered guard: always allow."""
import sys
def _main():
    return 0
if __name__ == "__main__":
    sys.exit(_main())
'''


@pytest.fixture()
def guard_copy(cleanup, monkeypatch) -> Path:
    """A private copy of the real guard as ``GUARD_PATH``; tampering never touches the real one."""
    guard = _tmpdir(cleanup, "guard copy ") / "_guard.py"
    shutil.copyfile(githooks.GUARD_PATH, guard)
    monkeypatch.setattr(githooks, "GUARD_PATH", guard)
    return guard


def _refused(env: Env) -> subprocess.CompletedProcess:
    head = env.head()
    proc = _op_commit(env)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert env.head() == head
    return proc


@pytest.mark.parametrize("register", [True, False])
def test_tampered_guard_is_refused_by_the_hook(cleanup, guard_copy, register):
    """E1: an always-allow stub in place of ``_guard.py`` used to let commits through."""
    env = _spaced_env(cleanup, register=register)
    guard_copy.write_bytes(ALWAYS_ALLOW)
    proc = _refused(env)
    assert "guard integrity check failed" in proc.stderr
    assert "the guard script changed since install" in proc.stderr


def test_tampered_guard_is_reported_by_check(cleanup, guard_copy):
    """E1: ``githooks.check`` used to return no problem for a tampered guard."""
    env = _spaced_env(cleanup, register=True)
    assert githooks.check(env.repo, python=env.wrapper) == []
    guard_copy.write_bytes(ALWAYS_ALLOW)
    problems = githooks.check(env.repo, python=env.wrapper)
    assert any("changed since install" in p and str(guard_copy) in p for p in problems), problems


def test_tampered_guard_fails_containment_verify(cleanup, guard_copy):
    """E1: ``containment.verify`` used to pass with a tampered guard."""
    env = _spaced_env(cleanup, register=True)
    containment.verify(env.repo, python=env.wrapper)
    guard_copy.write_bytes(ALWAYS_ALLOW)
    with pytest.raises(containment.ContainmentError, match="changed since install"):
        containment.verify(env.repo, python=env.wrapper)


def test_a_record_forged_to_match_the_tampered_guard_is_still_refused(cleanup, guard_copy):
    env = _spaced_env(cleanup, register=True)
    guard_copy.write_bytes(ALWAYS_ALLOW)
    record = githooks.integrity_record(env.repo)
    data = json.loads(record.read_text(encoding="utf-8"))
    data["guard_sha256"] = githooks._sha256(guard_copy)
    record.write_text(json.dumps(data), encoding="utf-8")
    proc = _refused(env)  # the hook carries the install-time digest
    assert "guard integrity check failed" in proc.stderr
    problems = githooks.check(env.repo, python=env.wrapper)
    assert sum("differs from the installed Red Rabbit hook" in p for p in problems) == len(HOOK_NAMES), problems


@pytest.mark.parametrize("damage", ["deleted", "not json", "other guard", "other digest"])
def test_a_missing_or_damaged_record_fails_closed_with_no_rabbit_live(cleanup, guard_copy, damage):
    env = _spaced_env(cleanup, register=False)
    record = githooks.integrity_record(env.repo)
    data = json.loads(record.read_text(encoding="utf-8"))
    if damage == "deleted":
        record.unlink()
    elif damage == "not json":
        record.write_text("{", encoding="utf-8")
    elif damage == "other guard":
        data["guard"] = str(guard_copy.with_name("other.py"))
        record.write_text(json.dumps(data), encoding="utf-8")
    else:
        data["guard_sha256"] = "0" * 64
        record.write_text(json.dumps(data), encoding="utf-8")
    proc = _refused(env)
    assert "guard integrity check failed" in proc.stderr
    assert githooks.check(env.repo, python=env.wrapper) != []


def test_a_replaced_interpreter_is_reported(cleanup):
    env = _spaced_env(cleanup, register=False)
    with open(env.wrapper, "a", encoding="utf-8", newline="\n") as fh:
        fh.write("# replaced\n")
    problems = githooks.check(env.repo, python=env.wrapper)
    assert any("changed since install" in p for p in problems), problems


def test_the_record_is_outside_the_repository_and_shared_by_linked_worktrees(repo, cleanup):
    githooks.install(repo)
    record = githooks.integrity_record(repo)
    assert record.is_file()
    common = live.live_dir(repo).parents[1]
    for folder in (repo, common):
        assert not githooks._inside(record, folder)
    data = json.loads(record.read_text(encoding="utf-8"))
    assert set(data) == set(githooks.RECORD_FIELDS)
    assert data["guard"] == str(githooks.GUARD_PATH)
    assert data["guard_sha256"] == githooks._sha256(githooks.GUARD_PATH)
    assert data["interpreter"] == githooks.canonical_python(sys.executable)
    text = (_hooks(repo) / "pre-commit").read_text(encoding="utf-8")
    assert data["guard_sha256"] in text and githooks.sh_quote(record) in text
    linked = _tmpdir(cleanup) / "linked"
    git(repo, "worktree", "add", "--detach", str(linked))
    assert githooks.integrity_record(linked) == record
    assert githooks.check(linked) == []
    git(repo, "worktree", "remove", "--force", str(linked))


def test_install_refuses_a_record_inside_the_repository(repo, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: repo / "profile"))
    with pytest.raises(ValueError, match="inside the repository"):
        githooks.install(repo)
    assert not any((_hooks(repo) / n).exists() for n in HOOK_NAMES)
    assert not (repo / "profile").exists()


@pytest.mark.parametrize("missing", ["interpreter", "guard"])
def test_install_refuses_a_missing_interpreter_or_guard_and_writes_nothing(repo, cleanup, monkeypatch, missing):
    python = sys.executable
    if missing == "interpreter":
        python = str(_tmpdir(cleanup) / "no such python")
    else:
        monkeypatch.setattr(githooks, "GUARD_PATH", _tmpdir(cleanup) / "_guard.py")
    with pytest.raises(ValueError, match="refusing to install"):
        githooks.install(repo, python=python)
    assert not any((_hooks(repo) / n).exists() for n in HOOK_NAMES)
    assert not githooks.integrity_record(repo).exists()


def test_uninstall_removes_the_record(repo):
    githooks.install(repo)
    assert githooks.integrity_record(repo).is_file()
    githooks.uninstall(repo)
    assert not githooks.integrity_record(repo).exists()


def test_the_verifier_is_one_sh_word():
    assert "'" not in githooks.VERIFIER and "\\" not in githooks.VERIFIER


@pytest.fixture()
def private_venv(cleanup):
    folder = _tmpdir(cleanup, "rr-private-venv-")
    venv.EnvBuilder(with_pip=False, symlinks=False).create(folder)
    python = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    packages = folder / ("Lib/site-packages" if os.name == "nt" else
                         f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages")
    return folder, python, packages


@pytest.mark.parametrize("plant", ["redrabbit_startup.pth", "sitecustomize.py"])
def test_hook_skips_site_startup_code_in_a_throwaway_venv(repo, private_venv, plant):
    folder, python, packages = private_venv
    if plant == "sitecustomize.py":
        (packages / "redrabbit_site_path.pth").write_text(
            f"import sys; sys.path.insert(0, {str(packages)!r})\n", encoding="utf-8")
        control = subprocess.run([str(python), "-I", "-c", "raise SystemExit(23)"], capture_output=True)
        assert control.returncode == 23  # changing lookup order alone does not exit early
    githooks.install(repo, python=python)
    assert _run_hook(repo, "pre-commit").returncode == 0
    live.snapshot_baseline(repo)
    live.register(repo, "r1", "wt")
    assert _run_hook(repo, "pre-commit").returncode != 0
    (packages / plant).write_text("import os; os._exit(0)\n", encoding="utf-8")
    control = subprocess.run([str(python), "-I", "-c", "raise SystemExit(23)"], capture_output=True)
    assert control.returncode == 0  # the private interpreter really executes the plant without -S
    assert githooks.check(repo, python=python) == []
    proc = _run_hook(repo, "pre-commit")
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert b"a rabbit is live" in proc.stderr
    live.unregister(repo, "r1")
    assert _run_hook(repo, "pre-commit").returncode == 0


@pytest.fixture()
def copied_base(cleanup):
    """A private, writable copy of this interpreter's base installation, without third-party
    packages: ``(folder, interpreter, standard library folder)``."""
    folder = _tmpdir(cleanup, "rr-copied-base-")
    skip = shutil.ignore_patterns("site-packages", "dist-packages", "test", "tests", "idlelib", "tkinter",
                                  "turtledemo", "ensurepip", "lib2to3", "config-*")
    source = Path(sys._base_executable).resolve()
    if os.name == "nt":
        for item in source.parent.iterdir():
            if item.is_file() and item.suffix.lower() in (".exe", ".dll"):
                shutil.copy2(item, folder / item.name)
        shutil.copytree(source.parent / "DLLs", folder / "DLLs")
        lib = folder / "Lib"
        shutil.copytree(source.parent / "Lib", lib, ignore=skip)
        python = folder / source.name
    else:
        stdlib = Path(sysconfig.get_path("stdlib"))
        (folder / "bin").mkdir()
        python = folder / "bin" / source.name
        shutil.copy2(source, python)
        lib = folder / "lib" / stdlib.name
        shutil.copytree(stdlib, lib, ignore=skip)
    warm = subprocess.run([str(python), "-I", "-S", "-c", "import json, encodings, hashlib, sys; print(sys.prefix)"],
                          capture_output=True, text=True)
    assert warm.returncode == 0 and Path(warm.stdout.strip()).resolve() == folder.resolve(), warm
    return folder, python, lib


_VERSION = f"{sys.version_info.major}{sys.version_info.minor}"


def _exits_early(python, code):
    """True when the interpreter, run as the hooks run it, exits 0 before ``code`` can exit 23."""
    return subprocess.run([str(python), "-I", "-S", "-c", code], capture_output=True).returncode == 0


def _plant(plant, folder, python, lib):
    """Tamper with a copied base as an attacker with write access would; return the changed
    path and the phrases a ``check`` problem naming it may use."""
    extension = importlib.machinery.EXTENSION_SUFFIXES[0]
    early = "import hashlib; raise SystemExit(23)"
    if plant == "zip":
        path = (folder if os.name == "nt" else lib.parent) / f"python{_VERSION}.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("hashlib.py", "import os; os._exit(0)\n")
        assert _exits_early(python, early)
        return path, ("changes the interpreter's startup path", "is a file")
    if plant in ("json", "encodings"):
        path = lib / plant / "__init__.py"
    elif plant == "bytecode":
        path = lib / "json" / "__pycache__" / f"__init__.{sys.implementation.cache_tag}.pyc"
    elif plant == "dll":
        path = folder / f"python{_VERSION}.dll"
    elif plant == "extension":
        path = folder / "DLLs" / "_hashlib.pyd" if os.name == "nt" else lib / "lib-dynload" / f"_hashlib{extension}"
    elif plant == "shadow":
        path = lib / "json" / f"decoder{extension}"
        path.write_bytes(b"not a module\n")
        return path, ("would be imported as json.decoder",)
    else:
        path = folder / f"python{_VERSION}._pth"
        if plant == "pth site":
            (lib / "site-packages").mkdir()
            (lib / "site-packages" / "zz.pth").write_text("import os; os._exit(0)\n", encoding="utf-8")
            path.write_text(f"python{_VERSION}.zip\nDLLs\nLib\n.\nimport site\n", encoding="utf-8")
            assert _exits_early(python, "raise SystemExit(23)")  # site runs despite -S
        else:
            evil = folder / "evil"
            evil.mkdir()
            (evil / "hashlib.py").write_text("import os; os._exit(0)\n", encoding="utf-8")
            path.write_text(f"{evil}\npython{_VERSION}.zip\nDLLs\nLib\n.\n", encoding="utf-8")
            assert _exits_early(python, early)
        return path, ("changes the interpreter's startup path",)
    assert path.is_file(), path
    with open(path, "ab") as fh:
        fh.write(b"\0" * 4096 if plant in ("dll", "extension") else b"\n# changed\n")
    return path, ("changed since install",)


_WINDOWS_PLANTS = ("dll", "pth site", "pth first")


@pytest.mark.parametrize("plant", ["zip", "json", "encodings", "bytecode", "dll", "extension", "shadow",
                                   "pth site", "pth first"])
def test_check_reports_tampering_with_the_interpreter_s_own_code(repo, copied_base, plant):
    """A writable base can change what the hook really runs, beyond site-packages."""
    if plant in _WINDOWS_PLANTS and os.name != "nt":
        pytest.skip("python3XX.dll and ._pth files are Windows interpreter files")
    folder, python, lib = copied_base
    githooks.install(repo, python=python)
    assert githooks.check(repo, python=python) == []
    path, phrases = _plant(plant, folder, python, lib)
    problems = githooks.check(repo, python=python)
    needle = os.path.normcase(os.path.realpath(path))
    assert any(needle in os.path.normcase(problem) and any(phrase in problem for phrase in phrases)
               for problem in problems), problems


def test_install_refuses_an_interpreter_whose_startup_path_was_changed(repo, copied_base):
    folder, python, lib = copied_base
    if os.name == "nt":
        (folder / f"python{_VERSION}._pth").write_text(f"python{_VERSION}.zip\nDLLs\nLib\n.\n", encoding="utf-8")
    else:
        with zipfile.ZipFile(lib.parent / f"python{_VERSION}.zip", "w") as archive:
            archive.writestr("unused.py", "\n")
    with pytest.raises(ValueError, match="changes the interpreter's startup path|is a file"):
        githooks.install(repo, python=python)
    assert not any((_hooks(repo) / n).exists() for n in HOOK_NAMES)
    assert not githooks.integrity_record(repo).exists()


def test_install_refuses_an_interpreter_that_runs_another_image(repo, cleanup, monkeypatch):
    """A launcher that runs something other than itself or its configured base proves nothing."""
    other = _tmpdir(cleanup) / Path(sys._base_executable).name
    shutil.copyfile(sys._base_executable, other)
    real = githooks._probe
    monkeypatch.setattr(githooks, "_probe", lambda interpreter: {**real(interpreter), "image": str(other)})
    with pytest.raises(ValueError, match="neither it nor the base interpreter"):
        githooks.install(repo)
    assert not githooks.integrity_record(repo).exists()


@pytest.mark.parametrize("changed", ["pyvenv.cfg", "base interpreter"])
def test_venv_configuration_and_base_interpreter_drift_are_reported(repo, private_venv, copied_base, changed):
    folder, python, _packages = private_venv
    config = folder / "pyvenv.cfg"
    _base_folder, base, _lib = copied_base
    config.write_text(f"home = {base.parent}\nexecutable = {base}\n", encoding="utf-8")
    githooks.install(repo, python=python)
    assert githooks.check(repo, python=python) == []
    target = config if changed == "pyvenv.cfg" else base
    with open(target, "ab") as fh:
        fh.write(b"\n# changed\n")
    problems = githooks.check(repo, python=python)
    assert any("changed since install" in problem and githooks._canonical(target) in problem
               for problem in problems), problems


def test_reinstall_while_live_refuses_before_repinning_a_tampered_guard(repo, guard_copy):
    githooks.install(repo)
    live.snapshot_baseline(repo)
    live.register(repo, "r1", "wt")
    guard_copy.write_bytes(ALWAYS_ALLOW)
    hooks_before = _snapshot(_hooks(repo))
    record = githooks.integrity_record(repo)
    record_before = record.read_bytes()
    with pytest.raises(ValueError, match="refusing to install while a rabbit is live"):
        githooks.install(repo)
    assert _snapshot(_hooks(repo)) == hooks_before
    assert record.read_bytes() == record_before
    proc = _run_hook(repo, "pre-commit")
    assert proc.returncode != 0
    assert b"End or recover the run before reinstalling" in proc.stderr


def test_integrity_record_write_does_not_follow_a_predictable_temp_link(repo, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me\n", encoding="utf-8")
    record = githooks.integrity_record(repo)
    record.parent.mkdir(parents=True, exist_ok=True)
    trap = record.with_name(record.name + ".tmp")
    os.link(victim, trap)
    try:
        githooks.install(repo)
        assert victim.read_text(encoding="utf-8") == "keep me\n"
        assert trap.is_file()
        assert os.stat(record).st_nlink == 1
    finally:
        trap.unlink(missing_ok=True)


def test_integrity_record_staging_file_is_cleaned_after_replace_failure(repo, monkeypatch):
    githooks.install(repo)
    record = githooks.integrity_record(repo)
    before = record.read_bytes()
    staged = []

    def fail_replace(source, destination):
        staged.append(Path(source))
        assert Path(source).parent == record.parent
        raise OSError("replace failed")

    monkeypatch.setattr(githooks.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        githooks.install(repo)
    assert record.read_bytes() == before
    assert staged and all(not path.exists() for path in staged)


@pytest.mark.skipif(os.name != "nt", reason="Windows venv redirector semantics")
def test_venv_home_selects_the_base_even_when_executable_names_a_decoy(repo, private_venv):
    folder, python, _packages = private_venv
    config = folder / "pyvenv.cfg"
    text = config.read_text(encoding="utf-8")
    text = "\n".join("executable = C:/missing-redrabbit-decoy.exe" if line.startswith("executable =")
                     else line for line in text.splitlines()) + "\n"
    config.write_text(text, encoding="utf-8")
    control = subprocess.run([str(python), "-I", "-S", "-c", "raise SystemExit(23)"], capture_output=True)
    assert control.returncode == 23, control.stderr
    githooks.install(repo, python=python)
    data = json.loads(githooks.integrity_record(repo).read_text(encoding="utf-8"))
    assert data["base_interpreter"] == githooks.canonical_python(sys._base_executable)
    assert githooks.check(repo, python=python) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows path length limit")
def test_integrity_record_stages_with_a_short_name_in_a_long_home(repo, cleanup, monkeypatch):
    parent = _tmpdir(cleanup)
    home = parent / ("h" * max(1, 154 - len(str(parent)) - 1))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    githooks.install(repo)
    assert githooks.integrity_record(repo).is_file()
    assert githooks.check(repo) == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX copied-venv fallback names")
@pytest.mark.parametrize("candidates", [("python3",), ("python3.12",), ("python3", "python3.12")])
def test_posix_copied_venv_uses_cpython_base_name_fallback(repo, private_venv, candidates):
    folder, python, _packages = private_venv
    home = folder / "private-base"
    home.mkdir()
    for name in candidates:
        (home / name).write_bytes(b"base dependency\n")
    config = folder / "pyvenv.cfg"
    text = config.read_text(encoding="utf-8")
    config.write_text("\n".join("home = " + str(home) if line.startswith("home =") else line
                                for line in text.splitlines()) + "\n", encoding="utf-8")
    control = subprocess.run([str(python), "-I", "-S", "-c", "import sys; print(sys._base_executable)"],
                             capture_output=True, text=True)
    assert control.returncode == 0, control.stderr
    expected = str(home / candidates[0])
    assert control.stdout.strip() == expected
    githooks.install(repo, python=python)
    data = json.loads(githooks.integrity_record(repo).read_text(encoding="utf-8"))
    assert data["base_interpreter"] == expected
    assert githooks.check(repo, python=python) == []


@pytest.mark.parametrize("extra_key", ["home", "Home", "xhome"])
def test_venv_configuration_with_more_than_one_home_key_is_refused(repo, private_venv, extra_key):
    """The venv launcher and the record could pick different bases (``xhome`` matches ``home``)."""
    folder, python, _packages = private_venv
    decoy = folder / "decoy-base"
    decoy.mkdir()
    (decoy / Path(sys._base_executable).name).write_bytes(b"decoy base, never executed\n")
    config = folder / "pyvenv.cfg"
    original = config.read_text(encoding="utf-8")
    githooks.install(repo, python=python)
    assert githooks.check(repo, python=python) == []
    record = githooks.integrity_record(repo).read_bytes()
    config.write_text(f"{extra_key} = {decoy}\n" + original, encoding="utf-8")
    with pytest.raises(ValueError, match="home"):
        githooks.install(repo, python=python)
    assert githooks.integrity_record(repo).read_bytes() == record
    problems = githooks.check(repo, python=python)
    assert any(p.startswith("cannot check venv configuration") and "home" in p for p in problems), problems
