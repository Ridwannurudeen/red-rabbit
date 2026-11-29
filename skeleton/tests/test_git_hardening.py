"""Every git call Red Rabbit makes runs hardened: planted repository content never starts a program.

Each vector is planted in a throwaway repository. The control runs the plain git
command Red Rabbit used to run and its marker fires; then every Red Rabbit entry
point that runs git is driven against the same repository and no marker fires.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from _gitutil import git, install_containment, make_repo, remove_tree
from redrabbit import _guard, agents, guardscratch, headcount, inputs, userreviewer
from redrabbit.inputs import InputError
from redrabbit.mcpserver import allowance, linetools
from redrabbit.planter import candidates, pipeline, session
from redrabbit.records import DrillRecord, Rabbit
from redrabbit.replay import _git_version, _patch_id, _resolve_commit
from redrabbit.worktree import WorktreeError, WorktreeManager

GIT_VERSION = tuple(
    int(part) for part in re.findall(r"\d+", git(Path.cwd(), "--version").stdout)[:2]
)
SPEC = "specs/s"
REQUIREMENTS = "# Requirements\n\n## Acceptance Criteria\n\n1. WHEN the value is read THEN the system SHALL give 1\n"
TASKS = "# Plan\n\n- [ ] 1.1 Read the value\n  - _Requirements: 1_\n"
PATCH = "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-one\n+two\n"
FILES = {
    "a.txt": "one\n",
    "b.md": "b\n",
    "mod.py": "VALUE = 1\n",
    f"{SPEC}/requirements.md": REQUIREMENTS,
    f"{SPEC}/tasks.md": TASKS,
    ".kiro/agents/r.json": json.dumps(
        {
            "name": "r",
            "tools": ["read"],
            "permissions": {
                "rules": [
                    {"capability": "fs_write", "match": ["**"], "effect": "deny"},
                    {"capability": "shell", "match": ["*"], "effect": "deny"},
                ]
            },
        }
    ),
}


@pytest.fixture
def repo():
    path, _sha = make_repo(FILES)
    install_containment(path)
    yield path
    for line in git(path, "worktree", "list", "--porcelain", check=False).stdout.splitlines()[1:]:
        if line.startswith("worktree "):
            remove_tree(line[len("worktree ") :])
    remove_tree(path)


def _script(marks: Path, name: str) -> str:
    """A program that writes ``marks/<name>.ran`` and succeeds."""
    path = marks / f"{name}.sh"
    path.write_text(
        f"#!/bin/sh\necho ran > '{(marks / name).as_posix()}.ran'\nexit 0\n",
        encoding="utf-8",
        newline="\n",
    )
    path.chmod(0o755)
    return path.as_posix()


def _ran(marks: Path) -> set[str]:
    return {path.stem for path in marks.glob("*.ran")}


def _append(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _touch(root: Path) -> None:
    """Give every work-tree file a new mtime, so git compares contents (and would run a clean filter)."""
    stamp = time.time() + 5
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in names:
            if name != ".git":
                os.utime(Path(folder) / name, (stamp, stamp))


def _plain_worktree(repo: Path, tmp_path: Path) -> None:
    target = tmp_path / "control-wt"
    git(repo, "worktree", "add", "--detach", str(target), "HEAD", check=False)
    git(repo, "worktree", "remove", "--force", str(target), check=False)
    shutil.rmtree(target, ignore_errors=True)


def _plain_status(repo: Path) -> None:
    _touch(repo)
    git(repo, "status", "--porcelain", check=False)


def _plain_diff(repo: Path) -> None:
    (repo / "a.txt").write_text("changed\n", encoding="utf-8", newline="\n")
    (repo / "b.md").write_text("changed\n", encoding="utf-8", newline="\n")
    git(repo, "diff", check=False)
    git(repo, "checkout", "--", "a.txt", "b.md", check=False)


def _commit_all(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


# The armour line each signature format starts with; git picks the verifying program by it.
SIGNATURES = {
    "openpgp": "PGP SIGNATURE",
    "ssh": "SSH SIGNATURE",
    "x509": "SIGNED MESSAGE",
}


def _signed_commit(repo: Path, kind: str = "openpgp") -> str:
    """A commit on HEAD whose ``gpgsig`` header holds a fake signature of ``kind``."""
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    armour = SIGNATURES[kind]
    body = (
        f"tree {tree}\nparent {head}\nauthor a <a@b> 1 +0000\ncommitter a <a@b> 1 +0000\n"
        f"gpgsig -----BEGIN {armour}-----\n \n xx\n -----END {armour}-----\n\nWIP on main\n"
    )
    return (
        subprocess.run(
            ["git", "hash-object", "-t", "commit", "-w", "--stdin"],
            cwd=repo,
            input=body.encode(),
            capture_output=True,
            check=True,
        )
        .stdout.decode()
        .strip()
    )


def _signed_stash(repo: Path, kind: str = "openpgp") -> None:
    """A ``refs/stash`` entry whose commit carries a ``gpgsig`` header of ``kind``."""
    sha = _signed_commit(repo, kind)
    git(repo, "update-ref", "--create-reflog", "-m", "WIP", "refs/stash", sha)


def _add_submodule(repo: Path, gitlink: str = "sm") -> None:
    """Commit a populated submodule at ``gitlink`` holding ``s.txt``."""
    source, _ = make_repo({"s.txt": "s\n"})
    try:
        git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), gitlink)
        _commit_all(repo, "submodule")
    finally:
        remove_tree(source)


VECTORS = [
    "post-checkout-hook",
    "config-hook",
    "smudge-clean",
    "process-filter",
    "worktree-include",
    "include-if",
    "textconv",
    "external-diff",
    "alias",
    "fsmonitor",
    "lazy-ext",
    "gpg-signature",
    "gpg-gitlink-openpgp",
    "gpg-gitlink-ssh",
    "gpg-gitlink-x509",
    "submodule-filter",
]


def _plant(
    repo: Path, marks: Path, tmp_path: Path, monkeypatch, vector: str
) -> tuple[object, set[str]]:
    """Plant ``vector``; return the plain git control that runs its program and the marks it writes."""
    config = repo / ".git" / "config"
    attributes = repo / ".git" / "info" / "attributes"
    if vector == "post-checkout-hook":
        hooks = marks / "hooks"
        hooks.mkdir()
        hook = _script(marks, "hook")
        for name in ("post-checkout", "reference-transaction", "post-index-change"):
            shutil.copyfile(hook, hooks / name)
            (hooks / name).chmod(0o755)
        _append(config, f"[core]\n\thooksPath = {hooks.as_posix()}\n")
        return (lambda: _plain_worktree(repo, tmp_path)), {"hook"}
    if vector == "config-hook":
        if GIT_VERSION < (2, 54):
            pytest.skip("config hooks need git 2.54")
        events = "".join(
            f"\tevent = {name}\n"
            for name in ("post-checkout", "reference-transaction", "post-index-change")
        )
        _append(config, f'[hook "rr"]\n{events}\tcommand = {_script(marks, "config-hook")}\n')
        return (lambda: _plain_worktree(repo, tmp_path)), {"config-hook"}
    if vector == "smudge-clean":
        _append(
            config,
            f'[filter "rr"]\n\tclean = {_script(marks, "clean")}\n\tsmudge = {_script(marks, "smudge")}\n',
        )
        _append(attributes, "*.txt filter=rr\n")
        return (lambda: (_plain_worktree(repo, tmp_path), _plain_status(repo))), {"smudge", "clean"}
    if vector == "process-filter":
        _append(config, f'[filter "rp"]\n\tprocess = {_script(marks, "process")}\n')
        _append(attributes, "*.md filter=rp\n")
        return (lambda: _plain_worktree(repo, tmp_path)), {"process"}
    if vector == "worktree-include":
        # Seen only in a linked worktree's own config context, never from the main checkout.
        included = marks / "worktree.cfg"
        included.write_text(
            f'[filter "wt"]\n\tsmudge = {_script(marks, "worktree-smudge")}\n'
            f"\tclean = {_script(marks, 'worktree-clean')}\n",
            encoding="utf-8",
            newline="\n",
        )
        _append(config, f'[includeIf "gitdir:**/worktrees/**"]\n\tpath = {included.as_posix()}\n')
        _append(attributes, "*.txt filter=wt\n")
        return (lambda: _plain_worktree(repo, tmp_path)), {"worktree-smudge"}
    if vector == "include-if":
        included = marks / "included.cfg"
        included.write_text(
            f'[filter "inc"]\n\tsmudge = {_script(marks, "include-smudge")}\n'
            f"\tclean = {_script(marks, 'include-clean')}\n",
            encoding="utf-8",
            newline="\n",
        )
        _append(
            config,
            f'[includeIf "gitdir/i:{repo.resolve().as_posix()}/"]\n\tpath = {included.as_posix()}\n',
        )
        _append(attributes, "*.txt filter=inc\n")
        return (lambda: (_plain_worktree(repo, tmp_path), _plain_status(repo))), {
            "include-smudge",
            "include-clean",
        }
    if vector == "textconv":
        _append(config, f'[diff "rr"]\n\ttextconv = {_script(marks, "textconv")}\n')
        _append(attributes, "*.txt diff=rr\n")
        return (lambda: _plain_diff(repo)), {"textconv"}
    if vector == "external-diff":
        _append(
            config,
            f"[diff]\n\texternal = {_script(marks, 'external-diff')}\n"
            f'[diff "rx"]\n\tcommand = {_script(marks, "driver-diff")}\n',
        )
        _append(attributes, "*.md diff=rx\n")
        return (lambda: _plain_diff(repo)), {"external-diff", "driver-diff"}
    if vector == "alias":
        program = _script(marks, "alias")
        names = (
            "status",
            "worktree",
            "apply",
            "reset",
            "read-tree",
            "show",
            "diff",
            "ls-tree",
            "patch-id",
            "rev-parse",
            "rev-list",
            "for-each-ref",
            "reflog",
            "stash",
            "config",
            "remote",
            "rrprobe",
        )
        _append(config, "[alias]\n" + "".join(f"\t{name} = !{program}\n" for name in names))
        return (lambda: git(repo, "rrprobe", check=False)), {"alias"}
    if vector == "fsmonitor":
        # The strict test profile masks a repository fsmonitor, so a later inherited value plants it.
        hostile = f"{os.environ.get('GIT_CONFIG_PARAMETERS', '')} 'core.fsmonitor={_script(marks, 'fsmonitor')}'"
        monkeypatch.setenv("GIT_CONFIG_PARAMETERS", hostile.strip())
        return (lambda: _plain_status(repo)), {"fsmonitor"}
    if vector == "lazy-ext":
        (repo / "gone.txt").write_text("gone\n", encoding="utf-8", newline="\n")
        _commit_all(repo, "gone")
        blob = git(repo, "rev-parse", "HEAD:gone.txt").stdout.strip()
        obj = repo / ".git" / "objects" / blob[:2] / blob[2:]
        obj.chmod(0o644)
        obj.unlink()
        _append(
            config,
            "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tpartialClone = origin\n"
            f'[remote "origin"]\n\turl = ext::sh {_script(marks, "lazy-ext")}\n\tpromisor = true\n'
            '[protocol "ext"]\n\tallow = always\n',
        )
        return (lambda: git(repo, "show", "HEAD:gone.txt", check=False)), {"lazy-ext"}
    if vector == "gpg-signature":
        _signed_stash(repo)
        _append(
            config, f"[log]\n\tshowSignature = true\n[gpg]\n\tprogram = {_script(marks, 'gpg')}\n"
        )
        return (lambda: git(repo, "stash", "list", "--format=%H", check=False)), {"gpg"}
    if vector.startswith("gpg-gitlink-"):
        # The files Red Rabbit reads at the base commit are gitlinks to a signed commit, and a
        # pretty format asks for its signature check: showing the "file" starts the program.
        kind = vector.rsplit("-", 1)[1]
        signed = _signed_commit(repo, kind)
        for name in (f"{SPEC}/requirements.md", ".kiro/agents/r.json"):
            git(repo, "rm", "-q", "--cached", name)
            git(repo, "update-index", "--add", "--cacheinfo", f"160000,{signed},{name}")
        git(repo, "commit", "-q", "-m", "gitlinks")
        signers = marks / "allowed-signers"
        signers.write_text("", encoding="utf-8")
        openpgp, x509, ssh = (_script(marks, f"gpg-{name}") for name in ("openpgp", "x509", "ssh"))
        _append(
            config,
            f"[format]\n\tpretty = format:%H %G?\n[gpg]\n\tprogram = {openpgp}\n"
            f'[gpg "openpgp"]\n\tprogram = {openpgp}\n[gpg "x509"]\n\tprogram = {x509}\n'
            f'[gpg "ssh"]\n\tprogram = {ssh}\n\tallowedSignersFile = {signers.as_posix()}\n',
        )
        return (lambda: git(repo, "show", f"HEAD:{SPEC}/requirements.md", check=False)), {f"gpg-{kind}"}
    assert vector == "submodule-filter"
    _add_submodule(repo)
    sub = Path(git(repo / "sm", "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip())
    _append(sub / "config", f'[filter "sv"]\n\tclean = {_script(marks, "submodule-clean")}\n')
    _append(sub / "info" / "attributes", "*.txt filter=sv\n")
    return (lambda: _plain_status(repo)), {"submodule-clean"}


def _drill(patch: str) -> DrillRecord:
    rabbit = Rabbit(
        rabbit_id="r1",
        promise_id="1",
        patch=patch,
        patch_id="0" * 40,
        claim="c",
        situation="s",
        status="planted",
    )
    return DrillRecord(
        base_commit="0" * 40,
        spec_file="",
        spec_hash="",
        rabbits=[rabbit],
        answers={},
        baseline_answers={},
        worktree_paths=[],
        planted_count=1,
        started_at="",
        ended_at="",
        commands=[],
        python_version="",
        pytest_version="",
        hypothesis_version="",
        git_version="",
        reviewer_answers_present=False,
    )


def _drive(repo: Path) -> list[str]:
    """Run every entry point that runs git against ``repo``; return the failures, which may be expected."""
    failures: list[str] = []
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()

    def attempt(name: str, call) -> object:
        try:
            return call()
        except (
            OSError,
            ValueError,
            InputError,
            headcount.HeadcountError,
            guardscratch.RepoStateError,
        ) as exc:
            failures.append(f"{name}: {type(exc).__name__}: {exc}")
            return None

    manager = WorktreeManager()
    path = attempt("worktree create", lambda: manager.create(repo, sha))
    if path is not None:
        attempt("clean tree check", lambda: agents._check_clean_tree(path, sha))
        attempt("worktree apply", lambda: manager.apply(path, PATCH))
        _touch(path)
        attempt("session status", lambda: session._status(path))
        attempt("line status", lambda: linetools._git_status_paths(path))
        attempt("worktree diff", lambda: _guard.run_git(["diff"], str(path), protected=True))
        attempt("worktree remove", lambda: manager.remove(path))
    attempt("headcount", lambda: headcount.run_headcount(repo, _drill(PATCH)))
    attempt("resolve commit", lambda: _resolve_commit(repo, "HEAD"))
    attempt("patch id", lambda: _patch_id(repo, PATCH, "r1.diff"))
    attempt("git version", lambda: _git_version(repo))
    attempt("resolve repo", lambda: inputs.resolve_repo(repo))
    attempt("requirements", lambda: inputs.read_requirements(repo, sha, Path(SPEC)))
    attempt(
        "user reviewer",
        lambda: userreviewer.load_user_reviewer(repo, sha, Path(".kiro/agents/r.json")),
    )
    _touch(repo)
    attempt("allowance", lambda: allowance.metadata_allowance(repo, SPEC, "1.1"))
    _touch(repo)
    attempt("repo line status", lambda: linetools._git_status_paths(repo))
    _touch(repo)
    attempt("repo session status", lambda: session._status(repo))
    (repo / "a.txt").write_text("changed\n", encoding="utf-8", newline="\n")
    (repo / "b.md").write_text("changed\n", encoding="utf-8", newline="\n")
    attempt("repo diff", lambda: _guard.run_git(["diff"], str(repo), protected=True))
    attempt("show commit", lambda: _guard.run_git(["show", "HEAD"], str(repo)))
    attempt("show tree entry", lambda: _guard.run_git(["show", f"HEAD:{SPEC}/requirements.md"], str(repo)))
    attempt("listing", lambda: pipeline._listing(repo, sha))
    attempt("source bytes", lambda: pipeline._source_bytes(repo, sha))
    attempt("candidate diff", lambda: candidates.compute_diff({"a.txt": (b"one\n", b"two\n")}))
    attempt("guard repo", lambda: guardscratch.guard_repo(repo))
    attempt("common dir", lambda: guardscratch.git_common_dir(repo))
    attempt("repo state", lambda: guardscratch.repo_state(repo))
    attempt("hooks folder", lambda: guardscratch._hooks_folder(repo))
    return failures


@pytest.mark.parametrize("vector", VECTORS)
def test_planted_vector_fires_for_plain_git_and_never_through_red_rabbit(
    repo, tmp_path, monkeypatch, vector
):
    marks = tmp_path / "marks"
    marks.mkdir()
    control, expected = _plant(repo, marks, tmp_path, monkeypatch, vector)
    control()
    assert expected <= _ran(marks), _ran(marks)
    for mark in marks.glob("*.ran"):
        mark.unlink()
    _drive(repo)
    assert _ran(marks) == set()


def test_every_entry_point_works_on_an_honest_repository(repo):
    assert _drive(repo) == []


def test_every_git_call_of_the_entry_points_is_hardened(repo, monkeypatch):
    calls: list[tuple[list[str], dict]] = []
    real_run = subprocess.run

    def spy(argv, *args, **kwargs):
        if isinstance(argv, list) and argv[:1] == ["git"]:
            calls.append((list(argv), kwargs))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    assert _drive(repo) == []
    assert len(calls) > 40
    for argv, kwargs in calls:
        assert argv[:2] == ["git", "--no-pager"], argv
        values = [argv[i + 1] for i, word in enumerate(argv) if word == "-c"]
        assert set(_guard.GIT_OVERRIDES) <= set(values), argv
        env = kwargs["env"]
        assert (env["GIT_NO_LAZY_FETCH"], env["GIT_ALLOW_PROTOCOL"], env["GIT_OPTIONAL_LOCKS"]) == (
            "1",
            "none",
            "0",
        )
        assert "input" in kwargs or kwargs["stdin"] == subprocess.DEVNULL


def _commands(calls: list[list[str]]) -> list[list[str]]:
    commands = []
    for argv in calls:
        i = 2
        while argv[i] == "-c":
            i += 2
        commands.append(argv[i:])
    return commands


def test_a_worktree_is_added_without_checkout_and_filled_in_its_own_context(repo, monkeypatch):
    calls: list[tuple[list[str], str]] = []
    real_run = subprocess.run

    def spy(argv, *args, **kwargs):
        if isinstance(argv, list) and argv[:1] == ["git"]:
            calls.append((list(argv), str(kwargs.get("cwd"))))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    manager = WorktreeManager()
    path = manager.create(repo, sha)
    try:
        writes = [
            (command, cwd)
            for command, cwd in zip(_commands([a for a, _ in calls]), [c for _, c in calls])
            if command[0] in ("worktree", "reset")
        ]
        assert writes == [
            (["worktree", "add", "--no-checkout", "--detach", str(path), sha], str(repo)),
            (["reset", "--hard", "--no-recurse-submodules", "--quiet"], str(path)),
        ]
        # Each write first listed the drivers git sees from the same folder.
        listings = [
            cwd
            for command, cwd in zip(_commands([a for a, _ in calls]), [c for _, c in calls])
            if command[:2] == ["config", "--null"]
        ]
        assert listings == [str(repo), str(path)]
    finally:
        manager.remove(path)


def test_a_hardened_worktree_matches_a_plain_one_byte_for_byte(tmp_path):
    files = {
        "crlf.txt": b"one\r\ntwo\r\n",
        "lf.txt": b"one\ntwo\n",
        "deep/x/y.py": b"X = 1\n",
        "bin.dat": b"\x00\xff",
    }
    repo, sha = make_repo(files)
    try:
        plain = tmp_path / "plain"
        git(repo, "worktree", "add", "--detach", str(plain), sha)
        manager = WorktreeManager()
        path = manager.create(repo, sha)
        try:
            for name, data in files.items():
                assert (path / name).read_bytes() == (plain / name).read_bytes() == data
            assert git(path, "status", "--porcelain").stdout == ""
            assert git(path, "rev-parse", "HEAD").stdout.strip() == sha
        finally:
            manager.remove(path)
        git(repo, "worktree", "remove", "--force", str(plain))
    finally:
        remove_tree(repo)


def test_a_filtered_file_is_checked_out_as_stored(repo, tmp_path):
    marks = tmp_path / "marks"
    marks.mkdir()
    _append(
        repo / ".git" / "config",
        f'[filter "rr"]\n\tsmudge = {_script(marks, "smudge")}\n\trequired = true\n',
    )
    _append(repo / ".git" / "info" / "attributes", "*.txt filter=rr\n")
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    manager = WorktreeManager()
    path = manager.create(repo, sha)
    try:
        assert (path / "a.txt").read_bytes() == b"one\n"
    finally:
        manager.remove(path)
    assert _ran(marks) == set()


def test_status_keeps_the_users_global_ignore_rules(repo, tmp_path, monkeypatch):
    ignore = tmp_path / "global-ignore"
    ignore.write_text("*.log\n", encoding="utf-8")
    config = tmp_path / "global.cfg"
    config.write_text(f"[core]\n\texcludesFile = {ignore.as_posix()}\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    (repo / "x.log").write_text("x\n", encoding="utf-8")
    (repo / "new.txt").write_text("n\n", encoding="utf-8")
    assert git(repo, "status", "--porcelain").stdout == "?? new.txt\n"
    assert linetools._git_status_paths(repo) == ["new.txt"]
    # The session check compares before and after, so no ignore rule hides a file from it.
    assert session._status(repo) == {("??", "new.txt"), ("??", "x.log")}


def test_a_drivers_only_another_context_sees_are_still_switched_off(repo, tmp_path):
    commented = tmp_path / "commented.cfg"
    commented.write_text('[filter "commented"]\n\tsmudge = x\n', encoding="utf-8")
    bom = tmp_path / "bom.cfg"
    bom.write_text('\ufeff[filter "bom"]\n\tsmudge = x\n', encoding="utf-8")
    included = tmp_path / "other.cfg"
    included.write_text(
        '[filter "only-there"]\n\tsmudge = x\n[Hook.Old]\n\tcommand = x\n'
        '[core] [filter "same-line"]\n\tsmudge = x\n'
        f"[include]\n\tpath = {commented.as_posix()} ; a comment\n\tpath = {bom.as_posix()}\n",
        encoding="utf-8",
    )
    _append(
        repo / ".git" / "config",
        f'[includeIf "onbranch:no-such-branch"]\n\tpath = {included.as_posix()}\n'
        '[hook "q\\"x"]\n\tcommand = x\n',
    )
    names = _guard._drivers(["git"], str(repo), dict(os.environ), _guard._Scan(None))
    assert {
        "filter.only-there",
        "hook.old",
        'hook.q"x',
        "filter.same-line",
        "filter.commented",
        "filter.bom",
    } <= names
    assert "only-there" not in git(repo, "config", "--get-regexp", "^filter\\.", check=False).stdout


@pytest.mark.skipif(GIT_VERSION < (2, 54), reason="config hooks need git 2.54")
def test_a_config_hook_whose_name_has_an_equals_sign_is_switched_off(repo, tmp_path):
    marks = tmp_path / "marks"
    marks.mkdir()
    _append(
        repo / ".git" / "config",
        f'[hook "a=b"]\n\tevent = post-index-change\n\tcommand = {_script(marks, "equals-hook")}\n',
    )
    index = tmp_path / "index"
    git(repo, "read-tree", "HEAD", env={"GIT_INDEX_FILE": str(index)})
    assert _ran(marks) == {"equals-hook"}
    (marks / "equals-hook.ran").unlink()
    proc = _guard.run_git_write(
        ["read-tree", "HEAD"], str(repo), index_file=str(tmp_path / "index2")
    )
    assert proc.returncode == 0, proc.stderr
    assert _ran(marks) == set()


@pytest.mark.parametrize(
    "args",
    [
        ["worktree", "add", "--detach", "x", "HEAD"],
        ["worktree", "list"],
        ["worktree"],
        ["apply", "--3way"],
        ["apply", "-3"],
        ["apply", "-R3"],
        ["apply", "--3w"],
        ["read-tree", "--recurse-submodules", "HEAD"],
        ["reset", "--soft"],
        ["reset"],
        ["checkout", "HEAD"],
        ["commit", "-m", "x"],
        ["status"],
        [],
    ],
)
def test_run_git_write_refuses_anything_but_its_writes(repo, args):
    with pytest.raises(ValueError, match="listed writes"):
        _guard.run_git_write(args, str(repo))


@pytest.mark.parametrize(
    "args",
    [
        ["diff", "--ext-diff"],
        ["diff", "--textconv"],
        ["show", "--submodule=diff", "HEAD"],
        ["status", "--porcelain", "--ignore-submodules=none"],
        ["status", "--porcelain", "--ignore-sub=all"],
        ["diff", "--no-index", "--textc", "a.txt", "b.md"],
        ["diff", "--ext"],
        ["stash", "list", "-p", "--textconv"],
        ["stash", "list", "--ext-diff"],
        ["reflog", "show", "--textconv"],
        ["diff", "--ignore-submodules"],
    ],
)
def test_run_git_refuses_an_option_that_would_undo_a_forced_one(repo, args):
    with pytest.raises(ValueError, match="sets"):
        _guard.run_git(args, str(repo))


def test_paths_after_the_separator_are_not_options(repo):
    proc = _guard.run_git(["diff", "--name-only", "--", "--textconv"], str(repo), protected=True)
    assert proc.returncode == 0, proc.stderr


def test_a_partial_clone_with_a_missing_object_fails_closed(repo, tmp_path, monkeypatch):
    marks = tmp_path / "marks"
    marks.mkdir()
    _plant(repo, marks, tmp_path, monkeypatch, "lazy-ext")
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    with pytest.raises(WorktreeError, match="checkout"):
        WorktreeManager().create(repo, sha)
    assert git(repo, "worktree", "list", "--porcelain").stdout.count("worktree ") == 1
    assert _ran(marks) == set()


# Files that may still name ``git`` as a program, each for a stated reason.
PLAIN_GIT_ALLOWED = {
    "redrabbit/_guard.py": "the hardened runner itself",
}
PLAIN_GIT_ALLOWED_DIRS = {
    "guarddrill/census": "the census builds its own environment from nothing, writes its own clone config "
    "and must fetch over https; it runs on Linux inside bwrap only",
}


def test_no_module_starts_git_outside_the_hardened_runner():
    root = Path(__file__).resolve().parents[2]
    pattern = re.compile(r"""\[\s*["']git(?:\.exe)?["']\s*[,\]]""")
    found = []
    for base in (root / "skeleton" / "redrabbit", root / "apps" / "guarddrill" / "guarddrill"):
        for path in base.rglob("*.py"):
            rel = path.relative_to(base.parent).as_posix()
            if rel in PLAIN_GIT_ALLOWED or any(
                rel.startswith(d + "/") for d in PLAIN_GIT_ALLOWED_DIRS
            ):
                continue
            if pattern.search(path.read_text(encoding="utf-8")):
                found.append(rel)
    assert found == []


# Every filesystem call in redrabbit/_guard.py must go through its access layer
# (the ``_fs_*`` / ``_length_problem`` / ``_checked`` functions), so the Windows
# length rule and the fail-closed rule apply in one place. Any direct use of a
# filesystem primitive outside that layer is a defect: it reads a path with a
# different length limit, or reads an error as "absent".
_FS_LAYER = frozenset({
    "_length_problem", "_checked", "_fs_stat", "_fs_lstat", "_fs_listdir", "_fs_scandir",
    "_fs_readlink", "_fs_realpath", "_fs_exists", "_fs_lexists", "_fs_isfile", "_fs_isdir",
    "_fs_isjunction", "_fs_islink", "_fs_samefile", "_fs_open_read", "_fs_open_text",
    "_fs_open_nofollow", "_fs_fstat", "_fs_makedirs", "_fs_replace", "_fs_unlink", "_fs_walk",
})
_OS_FS_FUNCS = {
    "stat", "lstat", "listdir", "scandir", "readlink", "open", "fdopen", "fstat", "walk",
    "makedirs", "mkdir", "remove", "rmdir", "unlink", "replace", "rename", "chdir", "symlink", "link",
}
_OS_PATH_FS_FUNCS = {
    "exists", "isfile", "isdir", "realpath", "lexists", "islink", "isjunction", "samefile",
}


def test_no_direct_filesystem_calls_outside_the_access_layer():
    import ast

    guard = Path(__file__).resolve().parent.parent / "redrabbit" / "_guard.py"
    tree = ast.parse(guard.read_text(encoding="utf-8"))

    def banned(node) -> str | None:
        if isinstance(node, ast.Name) and node.id == "open":
            return "open"
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id == "os" and node.attr in _OS_FS_FUNCS:
                return f"os.{node.attr}"
            if (isinstance(node.value, ast.Attribute)
                    and isinstance(node.value.value, ast.Name) and node.value.value.id == "os"
                    and node.value.attr == "path" and node.attr in _OS_PATH_FS_FUNCS):
                return f"os.path.{node.attr}"
        return None

    violations: list[tuple[int, str]] = []

    def visit(node, allowed: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            node_allowed = allowed or node.name in _FS_LAYER
            for child in ast.iter_child_nodes(node):
                visit(child, node_allowed)
            return
        label = banned(node)
        if label is not None and not allowed:
            violations.append((getattr(node, "lineno", 0), label))
        for child in ast.iter_child_nodes(node):
            visit(child, allowed)

    for stmt in tree.body:
        visit(stmt, False)

    assert not violations, (
        "filesystem calls outside the access layer in _guard.py: "
        + ", ".join(f"line {ln} {op}" for ln, op in sorted(violations))
    )


@pytest.mark.parametrize(
    "args",
    [
        ["status"],
        ["status", "--porcelain", "-v"],
        ["status", "--porcelain", "--verbose"],
        ["status", "--porcelain", "--verb"],
        ["status", "--porcelain", "-sv"],
        ["status", "--porcelain", "--long"],
        ["status", "--porcelain", "-s"],
        ["status", "--porcelain", "--short"],
        ["status", "--porcelain", "--no-porcelain"],
    ],
)
def test_status_runs_in_porcelain_form_only(repo, args):
    with pytest.raises(ValueError, match="porcelain"):
        _guard.run_git(args, str(repo), protected=True)


@pytest.mark.parametrize(
    "args",
    [
        ["diff", "--text"],
        ["diff", "--output-indicator-new=>"],
        ["show", "--text", "HEAD"],
        ["status", "--porcelain=v1", "-z", "-uall"],
        ["status", "--porcelain", "-uno"],
        ["stash", "list", "-p"],
    ],
)
def test_options_that_only_look_like_forced_ones_run(repo, args):
    proc = _guard.run_git(args, str(repo), protected=True)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("args", [["apply", "-p3"], ["apply", "-C3"], ["apply", "-p1", "-C3", "--check"]])
def test_apply_context_and_strip_counts_are_not_three_way(args):
    assert _guard._writes(args)


def _blind_checks(root: Path, sha: str, gitlink: str = "sm") -> list[str]:
    """The tamper and clean-tree checks that see no change under ``gitlink`` in ``root``."""
    blind = []
    status = session._status(root)
    if status is not None and not any(path.startswith(f"{gitlink}/") or path == gitlink for _, path in status):
        blind.append("session status")
    try:
        if not any(path.startswith(f"{gitlink}/") or path == gitlink for path in linetools._git_status_paths(root)):
            blind.append("line status")
    except linetools.ToolFault:
        pass
    try:
        agents._check_clean_tree(root, sha)
        blind.append("clean tree")
    except ValueError:
        pass
    return blind


def _assert_clean(root: Path, sha: str) -> None:
    assert session._status(root) == set()
    assert linetools._git_status_paths(root) == []
    agents._check_clean_tree(root, sha)


def test_an_edit_inside_a_populated_submodule_is_seen(repo):
    _add_submodule(repo)
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    _assert_clean(repo, sha)
    (repo / "sm" / "s.txt").write_text("changed\n", encoding="utf-8", newline="\n")
    assert git(repo, "status", "--porcelain").stdout == " M sm\n"
    assert _blind_checks(repo, sha) == []
    assert ("M", "sm/s.txt") in {(code.strip(), path) for code, path in session._status(repo)}


@pytest.mark.parametrize("started", ["git-init", "git-init-excluded", "plain-files"])
def test_a_write_into_an_unpopulated_submodule_folder_is_seen(repo, started):
    _add_submodule(repo)
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    manager = WorktreeManager()
    path = manager.create(repo, sha)
    try:
        assert (path / "sm").is_dir() and not any((path / "sm").iterdir())
        _assert_clean(path, sha)
        if started != "plain-files":
            git(path / "sm", "init", "-q")
        if started == "git-init-excluded":
            # The new repository's own excludes would hide everything from a status run there.
            _append(path / "sm" / ".git" / "info" / "exclude", "*\n")
        (path / "sm" / "x.txt").write_text("x\n", encoding="utf-8", newline="\n")
        assert _blind_checks(path, sha) == []
        assert ("??", "sm/x.txt") in session._status(path)
    finally:
        manager.remove(path)


def test_a_dirty_submodule_stops_the_checkbox_allowance(repo):
    _add_submodule(repo)
    tasks = repo / SPEC / "tasks.md"
    tasks.write_text(TASKS.replace("- [ ] 1.1", "- [x] 1.1"), encoding="utf-8", newline="\n")
    assert allowance.metadata_allowance(repo, SPEC, "1.1") is not None
    (repo / "sm" / "s.txt").write_text("changed\n", encoding="utf-8", newline="\n")
    assert allowance.metadata_allowance(repo, SPEC, "1.1") is None


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_a_junction_loop_in_a_submodule_folder_is_listed_not_followed(repo):
    _add_submodule(repo)
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    manager = WorktreeManager()
    path = manager.create(repo, sha)
    link = path / "sm" / "loop"
    try:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(path)], check=True, capture_output=True)
        assert _guard.submodule_changes(str(path)) == [("??", "sm/loop")]
    finally:
        if os.path.isjunction(link):
            os.rmdir(link)
        manager.remove(path)


def _counting_reads(monkeypatch) -> list[str]:
    reads: list[str] = []
    real = _guard._local_text

    def counted(path: str, *args, **kwargs):
        reads.append(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(_guard, "_local_text", counted)
    return reads


def test_a_looping_config_include_is_read_once(repo, monkeypatch):
    git_dir = repo / ".git"
    (git_dir / "loop.cfg").write_text("[include]\n\tpath = loop.cfg\n", encoding="utf-8")
    # Never matches the main checkout, so plain git there never follows the loop.
    _append(git_dir / "config", '[includeIf "gitdir:**/worktrees/**"]\n\tpath = loop.cfg\n')
    assert git(repo, "status", "--porcelain").returncode == 0
    reads = _counting_reads(monkeypatch)
    assert _guard.repo_network_problem(str(repo)) is None
    assert len(reads) <= 8, len(reads)
    reads.clear()
    assert _guard._drivers(["git", "--no-pager"], str(repo), dict(os.environ), _guard._Scan(60)) is not None
    assert len(reads) <= 8, len(reads)
    proc = _guard.run_git(["status", "--porcelain"], str(repo), protected=True)
    assert proc.returncode == 0, proc.stderr


def _deep_include(git_dir: Path, last: str) -> None:
    """``config`` reaches ``x.cfg`` at depth 10 through c1..c9 and again directly; x includes y (``last``)."""
    for i in range(1, 10):
        following = f"c{i + 1}.cfg" if i < 9 else "x.cfg"
        (git_dir / f"c{i}.cfg").write_text(f"[include]\n\tpath = {following}\n", encoding="utf-8")
    (git_dir / "x.cfg").write_text("[include]\n\tpath = y.cfg\n", encoding="utf-8")
    (git_dir / "y.cfg").write_text(last, encoding="utf-8")
    # Conditional both ways, so git itself never reads them from the main checkout.
    _append(
        git_dir / "config",
        '[includeIf "onbranch:no-such-branch"]\n\tpath = c1.cfg\n'
        '[includeIf "onbranch:no-such-branch-either"]\n\tpath = x.cfg\n',
    )


def test_an_include_first_met_at_the_depth_limit_is_still_followed(repo, tmp_path):
    _deep_include(repo / ".git", '[filter "deep"]\n\tsmudge = x\n')
    assert "filter.deep" in _guard._drivers(["git", "--no-pager"], str(repo), dict(os.environ), _guard._Scan(60))
    # A repository read as text only: git never runs on it, so the share is never opened.
    fake = tmp_path / "fake" / ".git"
    fake.mkdir(parents=True)
    (fake / "config").write_text("[core]\n\tbare = false\n", encoding="utf-8")
    _deep_include(fake, "[core]\n\tworktree = //rr-unc-host.invalid/share\n")
    assert "network" in (_guard.repo_network_problem(str(fake.parent)) or "")


def test_a_config_that_includes_too_many_files_is_refused(repo):
    git_dir = repo / ".git"
    for i in range(12):
        lines = "".join(f"\tpath = leaf{i}-{j}.cfg\n" for j in range(12))
        (git_dir / f"fan{i}.cfg").write_text(f"[include]\n{lines}", encoding="utf-8")
        for j in range(12):
            (git_dir / f"leaf{i}-{j}.cfg").write_text("[core]\n", encoding="utf-8")
    _append(git_dir / "config", "[include]\n" + "".join(f"\tpath = fan{i}.cfg\n" for i in range(12)))
    assert git(repo, "rev-parse", "HEAD").returncode == 0
    proc = _guard.run_git(["rev-parse", "HEAD"], str(repo))
    assert proc.returncode == 128 and "more than" in proc.stderr, proc.stderr
    with pytest.raises(ValueError, match="more than"):
        _guard._config_drivers(str(git_dir / "config"))


# Every config key that names a program (or a git child) and a read could reach, each set to its own marker.
PROGRAM_KEYS = (
    "core.pager", "pager.show", "pager.diff", "pager.status", "pager.log", "core.editor", "sequence.editor",
    "diff.external", "diff.rx.command", "diff.rx.textconv", "filter.rf.clean", "filter.rf.smudge",
    "filter.rf.process", "merge.rm.driver", "gpg.program", "gpg.openpgp.program", "gpg.x509.program",
    "gpg.ssh.program", "gpg.ssh.defaultKeyCommand", "credential.helper", "core.sshCommand", "core.askPass",
    "core.alternateRefsCommand", "uploadpack.packObjectsHook", "remote.origin.uploadpack",
    "remote.origin.receivepack", "interactive.diffFilter", "trailer.t.command", "trailer.t.cmd",
    "browser.x.cmd", "core.gitProxy", "core.fsmonitor", "credential.https://x.helper",
)
READS = (
    ["show", "HEAD"],
    ["show", "HEAD:signed"],
    ["show", "--stat", "HEAD"],
    ["show", "-p", "HEAD"],
    ["show", "--format=%G?", "HEAD:signed"],
    ["show", "--show-signature", "HEAD:signed"],
    ["rev-list", "--format=%G?", "-n", "1", "refs/stash"],
    ["reflog", "show", "--format=%G?", "refs/stash", "--"],
    ["reflog", "show", "-p", "refs/stash", "--"],
    ["stash", "list", "--format=%G?"],
    ["stash", "list", "--show-signature"],
    ["stash", "list", "-p"],
    ["diff"],
    ["diff", "HEAD"],
    ["diff", "--cached"],
    ["status", "--porcelain"],
    ["status", "--porcelain=v2", "-z"],
    ["reflog", "show", "--format=%H", "HEAD", "--"],
    ["rev-list", "-n", "1", "HEAD"],
    ["for-each-ref"],
    ["ls-tree", "-r", "HEAD"],
    ["ls-files", "-s", "-z"],
    ["cat-file", "blob", "HEAD:a.txt"],
    ["cat-file", "-t", "HEAD:signed"],
    ["config", "--get", "core.bare"],
    ["remote", "-v"],
    ["stash", "list"],
    ["worktree", "list"],
    ["rev-parse", "HEAD"],
)


@pytest.mark.parametrize("kind", sorted(SIGNATURES))
def test_no_config_that_names_a_program_starts_one_from_a_read(repo, tmp_path, kind):
    marks = tmp_path / "marks"
    marks.mkdir()
    _add_submodule(repo)
    signed = _signed_commit(repo, kind)
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{signed},signed")
    git(repo, "commit", "-q", "-m", "signed gitlink")
    git(repo, "notes", "add", "-m", "note", "HEAD")
    _signed_stash(repo, kind)
    signers = tmp_path / "allowed-signers"
    signers.write_text("", encoding="utf-8")
    (repo / "sm" / "s.txt").write_text("changed\n", encoding="utf-8", newline="\n")
    (repo / "a.txt").write_text("changed\n", encoding="utf-8", newline="\n")
    _touch(repo)
    lines = [f"\t{key.rpartition('.')[2]} = {_script(marks, key.replace('/', '_').replace(':', '_'))}"
             for key in PROGRAM_KEYS]
    sections = "".join(
        f"[{key.rpartition('.')[0].split('.', 1)[0]}"
        + (f' "{key.rpartition(".")[0].split(".", 1)[1]}"' if "." in key.rpartition(".")[0] else "")
        + f"]\n{line}\n"
        for key, line in zip(PROGRAM_KEYS, lines)
    )
    alias = _script(marks, "alias")
    _append(
        repo / ".git" / "config",
        sections
        + "[alias]\n" + "".join(f"\t{read[0]} = !{alias}\n" for read in READS)
        + f'[submodule "sm"]\n\tupdate = !{_script(marks, "submodule-update")}\n'
        + "[status]\n\tsubmoduleSummary = true\n[diff]\n\tsubmodule = log\n"
        + "[format]\n\tpretty = format:%H %G?\n[log]\n\tshowSignature = true\n"
        + "[notes]\n\tdisplayRef = refs/notes/*\n[color]\n\tui = always\n"
        + '[remote "origin"]\n\turl = ext::sh -c x\n'
        + f'[gpg "ssh"]\n\tallowedSignersFile = {signers.as_posix()}\n',
    )
    _append(repo / ".git" / "info" / "attributes", "* filter=rf diff=rx merge=rm\n")
    # The plain reads start these programs (the failing process filter stops plain diff
    # before textconv or a diff driver, which the textconv and external-diff vectors cover);
    # the hardened ones start none.
    for read in READS:
        git(repo, *read, check=False)
    signer = {"openpgp": "gpg.openpgp.program", "ssh": "gpg.ssh.program", "x509": "gpg.x509.program"}[kind]
    assert {signer, "filter.rf.process"} <= _ran(marks), _ran(marks)
    for mark in marks.glob("*.ran"):
        mark.unlink()
    for read in READS:
        for protected in (False, True):
            _guard.run_git(list(read), str(repo), protected=protected)
    assert _guard.submodule_changes(str(repo)) is not None
    assert _ran(marks) == set()
    # The default pretty format is git's own, not the repository's ``%G?`` one (the planted
    # ``color.ui`` still colours it, which starts nothing).
    shown = _guard.run_git(["show", "--no-patch", "HEAD"], str(repo)).stdout
    assert re.sub(r"\x1b\[[0-9;]*m", "", shown).startswith("commit "), shown


def test_stash_list_patches_run_no_textconv(repo, tmp_path):
    marks = tmp_path / "marks"
    marks.mkdir()
    (repo / "a.txt").write_text("changed\n", encoding="utf-8", newline="\n")
    git(repo, "stash", "-q")
    _append(repo / ".git" / "config", f'[diff "rr"]\n\ttextconv = {_script(marks, "textconv")}\n')
    _append(repo / ".git" / "info" / "attributes", "*.txt diff=rr\n")
    git(repo, "stash", "list", "-p", check=False)
    assert _ran(marks) == {"textconv"}
    (marks / "textconv.ran").unlink()
    proc = _guard.run_git(["stash", "list", "-p"], str(repo))
    assert proc.returncode == 0 and "+changed" in proc.stdout, proc.stderr
    assert _ran(marks) == set()


# ------------------------------------------------------------------ round 3


def _fake_repo(tmp_path: Path, config: bytes) -> Path:
    """The git dir of a repository read as text only: git never runs on it, so no share is opened."""
    git_dir = tmp_path / "fake" / ".git"
    git_dir.mkdir(parents=True)
    (git_dir / "config").write_bytes(config)
    return git_dir


NETWORK_WORKTREE = b"[core]\n\tworktree = //rr-unc-host.invalid/share\n"


@pytest.mark.parametrize(
    "config",
    [
        b"[include]\n\tpath = \rinc.cfg\n",
        b'[includeIf "gitdir:**/[!=]*/"] path = inc.cfg\n',
        b'[includeIf "hasconfig:remote.*.url:a=b"] path = inc.cfg\n[remote "o"]\n\turl = a=b\n',
    ],
    ids=["lone-cr", "equals-in-header", "hasconfig"],
)
def test_an_include_spelled_the_way_git_reads_it_is_followed(tmp_path, config):
    git_dir = _fake_repo(tmp_path, config)
    (git_dir / "inc.cfg").write_bytes(NETWORK_WORKTREE)
    # Git itself reads an include key there (listing the file opens nothing).
    listed = git(tmp_path, "config", "--file", str(git_dir / "config"), "--no-includes", "--name-only", "--list")
    assert re.search(r"^include(if\..*)?\.path$", listed.stdout, re.M), listed.stdout
    assert "network" in (_guard.repo_network_problem(str(git_dir.parent)) or "")


def test_a_worktree_value_behind_a_lone_cr_is_checked(tmp_path):
    git_dir = _fake_repo(tmp_path, b"[core]\n\tworktree = \r//rr-unc-host.invalid/share\n")
    assert git(tmp_path, "config", "--file", str(git_dir / "config"), "core.worktree").stdout.startswith("//")
    assert "network" in (_guard.repo_network_problem(str(git_dir.parent)) or "")


def test_a_driver_behind_a_lone_cr_include_is_still_found(tmp_path):
    git_dir = _fake_repo(tmp_path, b"[include]\n\tpath = \rinc.cfg\n")
    (git_dir / "inc.cfg").write_bytes(b'[filter "hidden"]\n\tclean = x\n')
    assert "filter.hidden" in _guard._config_drivers(str(git_dir / "config"))


CONFIG_FIXTURES = [
    b"[core]\n\tbare = false\n",
    b"[a]\r\n\tb = c\r\n\tc = d\r\n",
    b"[a] b = 1 ; c\n\tc = \"x y\" # z\n\td = x  \t\n",
    b"[a \"S\\\"q\"]\n\tK-1 = v\\\n w\n",
    b"\xef\xbb\xbf[a.B]\nflag\n[a \"B\"]\n\tx = y\n",
    b"[a]\n\tb = \r x\r\n\tc = \"q\\tr\\\\\"\n\te = \"\"\n",
    b"# c\n; d\n[a]b=c\n[x \"y\"]z\n[i]\tp = \r\r v \r\n",
    b'[includeIf "gitdir:**/[!=]*/"] path = inc.cfg\n[i "a=b"]k = a=b\n',
]


@pytest.mark.parametrize("data", CONFIG_FIXTURES, ids=range(len(CONFIG_FIXTURES)))
def test_the_config_reader_matches_git(tmp_path, data):
    path = tmp_path / "c.cfg"
    path.write_bytes(data)
    listed = git(tmp_path, "config", "--file", str(path), "--no-includes", "--list", "-z").stdout
    expected = []
    for chunk in listed.split("\0")[:-1]:
        name, sep, value = chunk.partition("\n")
        expected.append((name, value if sep else None))
    assert _guard._config_entries(data.decode("utf-8-sig")) == expected


def test_a_submodule_config_include_is_scanned_before_git_starts(repo, tmp_path, monkeypatch):
    _add_submodule(repo)
    marker = tmp_path / "marker-include.cfg"
    marker.write_text("[core]\n", encoding="utf-8")
    _append(repo / ".git" / "modules" / "sm" / "config", f"[include]\n\tpath = {marker.as_posix()}\n")
    reads = _counting_reads(monkeypatch)
    assert _guard.repo_network_problem(str(repo)) is None
    assert os.path.normcase(str(marker)) in {os.path.normcase(os.path.abspath(p)) for p in reads}, reads


def test_a_network_path_in_a_submodule_config_is_refused(tmp_path):
    git_dir = _fake_repo(tmp_path, b"[core]\n\tbare = false\n")
    (git_dir / "modules" / "vendor" / "sm").mkdir(parents=True)
    (git_dir / "modules" / "vendor" / "sm" / "config").write_bytes(NETWORK_WORKTREE)
    assert "network" in (_guard.repo_network_problem(str(git_dir.parent)) or "")


def test_a_gitlink_whose_gitfile_points_elsewhere_has_its_config_scanned(repo, tmp_path, monkeypatch):
    _add_submodule(repo)
    elsewhere = tmp_path / "elsewhere"
    shutil.copytree(repo / ".git" / "modules" / "sm", elsewhere)
    git(repo, "config", "--file", str(elsewhere / "config"), "core.worktree", (repo / "sm").as_posix())
    (repo / "sm" / ".git").unlink()  # hidden on Windows, so it cannot be opened for writing
    (repo / "sm" / ".git").write_text(f"gitdir: {elsewhere.as_posix()}\n", encoding="utf-8", newline="\n")
    marker = tmp_path / "marker-include.cfg"
    marker.write_text("[core]\n", encoding="utf-8")
    _append(elsewhere / "config", f"[include]\n\tpath = {marker.as_posix()}\n")
    assert git(repo, "status", "--porcelain").returncode == 0
    reads = _counting_reads(monkeypatch)
    proc = _guard.run_git(["status", "--porcelain"], str(repo), protected=True)
    assert proc.returncode == 0, proc.stderr
    assert os.path.normcase(str(marker)) in {os.path.normcase(os.path.abspath(p)) for p in reads}, reads


def _outside(tmp_path: Path) -> Path:
    outside = tmp_path / "outside"
    (outside / "sm" / "deep").mkdir(parents=True)
    (outside / "sm" / "deep" / "o.txt").write_text("o\n", encoding="utf-8")
    return outside


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
@pytest.mark.parametrize("gitlink", ["sm", "vendor/sm"])
def test_a_junction_at_or_above_a_gitlink_folder_is_a_change_never_walked(repo, tmp_path, gitlink):
    _add_submodule(repo, gitlink)
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    outside = _outside(tmp_path)
    manager = WorktreeManager()
    path = manager.create(repo, sha)
    top = gitlink.split("/")[0]
    link = path / top
    try:
        shutil.rmtree(link)
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside / "sm" if top == gitlink else outside)],
                       check=True, capture_output=True)
        assert _guard.submodule_changes(str(path)) == [(" T", gitlink)]
        assert _blind_checks(path, sha, gitlink) == []
    finally:
        if os.path.isjunction(link):
            os.rmdir(link)
        manager.remove(path)


def test_a_symlink_at_a_gitlink_folder_is_a_change(repo, tmp_path):
    _add_submodule(repo)
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    outside = _outside(tmp_path)
    manager = WorktreeManager()
    path = manager.create(repo, sha)
    link = path / "sm"
    try:
        os.rmdir(link)
        try:
            os.symlink(outside / "sm", link, target_is_directory=True)
        except OSError:
            pytest.skip("symlinks are not allowed on this host")
        assert _guard.submodule_changes(str(path)) == [(" T", "sm")]
        assert _blind_checks(path, sha) == []
    finally:
        if os.path.islink(link):
            os.unlink(link)
        manager.remove(path)


def test_a_submodule_folder_with_too_many_entries_fails_closed(repo, monkeypatch):
    _add_submodule(repo)
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    manager = WorktreeManager()
    path = manager.create(repo, sha)
    try:
        for i in range(12):
            (path / "sm" / f"f{i}.txt").write_text("x\n", encoding="utf-8")
        monkeypatch.setattr(_guard, "MAX_SUBMODULE_ENTRIES", 10, raising=False)
        assert _guard.submodule_changes(str(path)) is None
        monkeypatch.setattr(_guard, "MAX_SUBMODULE_ENTRIES", 100, raising=False)
        assert len(_guard.submodule_changes(str(path)) or []) == 12
    finally:
        manager.remove(path)


def test_submodule_changes_honours_its_timeout(repo):
    _add_submodule(repo)
    assert _guard.submodule_changes(str(repo), timeout=0) is None


def test_every_status_caller_passes_a_timeout(repo, monkeypatch):
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    timeouts: list[tuple[str, object]] = []
    real_run, real_inner = _guard.run_git, _guard.submodule_changes

    def run(args, *rest, **kwargs):
        if args[0] == "status":
            timeouts.append(("status", kwargs.get("timeout")))
        return real_run(args, *rest, **kwargs)

    def inner(cwd, **kwargs):
        timeouts.append(("inner", kwargs.get("timeout")))
        return real_inner(cwd, **kwargs)

    monkeypatch.setattr(_guard, "run_git", run)
    monkeypatch.setattr(_guard, "submodule_changes", inner)
    session._status(repo)
    linetools._git_status_paths(repo)
    agents._check_clean_tree(repo, sha)
    allowance.metadata_allowance(repo, SPEC, "1.1")
    assert [kind for kind, _ in timeouts] == ["status", "inner"] * 4, timeouts
    assert all(timeout is not None for _, timeout in timeouts), timeouts


def test_a_config_full_of_missing_includes_is_refused(repo):
    _append(repo / ".git" / "config", "[include]\n" + "".join(f"\tpath = missing/dir/n{i}\n" for i in range(150)))
    assert git(repo, "rev-parse", "HEAD").returncode == 0
    proc = _guard.run_git(["rev-parse", "HEAD"], str(repo))
    assert proc.returncode == 128 and "more than" in proc.stderr, proc.stderr
    with pytest.raises(ValueError, match="more than"):
        _guard.repo_network_problem(str(repo))


def test_alternate_refs_never_start_the_alternate_refs_command(repo, tmp_path, monkeypatch):
    marks = tmp_path / "marks"
    marks.mkdir()
    source, _ = make_repo({"s.txt": "s\n"})
    try:
        info = repo / ".git" / "objects" / "info"
        info.mkdir(parents=True, exist_ok=True)
        (info / "alternates").write_text((source / ".git" / "objects").as_posix() + "\n", encoding="utf-8",
                                         newline="\n")
        _append(repo / ".git" / "config", f"[core]\n\talternateRefsCommand = {_script(marks, 'alternate')}\n")
        git(repo, "rev-list", "--alternate-refs", "HEAD", check=False)
        assert _ran(marks) == {"alternate"}
        (marks / "alternate.ran").unlink()
        for args in (["rev-list", "--alternate-refs", "HEAD"], ["show", "-s", "--alternate-refs", "HEAD"],
                     ["diff", "--alternate-refs", "HEAD"], ["rev-list", "--alternate-ref", "HEAD"]):
            with pytest.raises(ValueError, match="alternate"):
                _guard.run_git(args, str(repo))
        # The alternates file alone is refused; past that refusal the command is still switched off.
        assert isinstance(_guard.run_git(["rev-list", "HEAD"], str(repo)), _guard.GitRefused)
        monkeypatch.setattr(_guard, "_alternates_problem", lambda git_dir: None)
        proc = _guard._run(["rev-list", "--alternate-refs", "HEAD"], str(repo), None, protected=False,
                           transport=False, timeout=60, config=(), binary=False, neutral=False)
        assert proc.returncode == 0, proc.stderr
        assert _ran(marks) == set()
    finally:
        remove_tree(source)


@pytest.mark.parametrize(
    "hide", ["info-exclude", "agent-gitignore", "excludes-file", "submodule-exclude", "ignored-folder", "new-folder"]
)
def test_an_ignore_rule_never_hides_a_new_file_from_the_session_check(repo, tmp_path, hide):
    if hide == "submodule-exclude":
        _add_submodule(repo)
    (repo / "pkg").mkdir()
    (repo / "pkg" / "a.py").write_text("a\n", encoding="utf-8", newline="\n")
    (repo / ".gitignore").write_text("build/\n", encoding="utf-8", newline="\n")
    _commit_all(repo, "ignore build")
    (repo / "build").mkdir()
    (repo / "build" / "old.o").write_text("o\n", encoding="utf-8")
    before = session._status(repo)
    planted = "pkg/conftest.py"
    if hide == "info-exclude":
        _append(repo / ".git" / "info" / "exclude", "*\n")
    elif hide == "agent-gitignore":
        (repo / "pkg" / ".gitignore").write_text("*\n", encoding="utf-8")
    elif hide == "excludes-file":
        excludes = tmp_path / "excludes"
        excludes.write_text("*\n", encoding="utf-8")
        git(repo, "config", "core.excludesFile", excludes.as_posix())
    elif hide == "submodule-exclude":
        _append(repo / ".git" / "modules" / "sm" / "info" / "exclude", "*\n")
        planted = "sm/planted.py"
    elif hide == "ignored-folder":
        planted = "build/conftest.py"
    else:
        _append(repo / ".git" / "info" / "exclude", "*\n")
        planted = "fresh/deep/conftest.py"
    (repo / planted).parent.mkdir(parents=True, exist_ok=True)
    (repo / planted).write_text("x\n", encoding="utf-8")
    if hide != "ignored-folder":
        assert planted.split("/")[0] not in git(repo, "status", "--porcelain").stdout
    after = session._status(repo)
    assert planted in session._changed_paths(before, after, ".kiro/agents/r.json"), (before, after)


def test_a_hardened_call_prints_no_graft_hint(repo):
    proc = _guard.run_git(["rev-list", "-n", "1", "HEAD"], str(repo))
    assert proc.returncode == 0 and "hint:" not in proc.stderr, proc.stderr


def test_a_blob_larger_than_the_cap_is_never_read(repo, monkeypatch):
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    tasks = repo / SPEC / "tasks.md"
    tasks.write_text(TASKS.replace("- [ ] 1.1", "- [x] 1.1"), encoding="utf-8", newline="\n")
    assert allowance.metadata_allowance(repo, SPEC, "1.1") is not None
    monkeypatch.setattr(_guard, "MAX_BLOB_BYTES", 16, raising=False)
    with pytest.raises(InputError, match="larger than"):
        inputs.read_requirements(repo, sha, Path(SPEC))
    with pytest.raises(InputError, match="larger than"):
        userreviewer.load_user_reviewer(repo, sha, Path(".kiro/agents/r.json"))
    assert allowance.metadata_allowance(repo, SPEC, "1.1") is None


# ------------------------------------------------------------------ round 4


def _bad_config(tmp_path: Path) -> Path:
    """A file git cannot parse: a command that reads it as config fails, naming it."""
    bad = tmp_path / "bad.cfg"
    bad.write_text("this is not config\n", encoding="utf-8")
    return bad


def _read_paths(reads: list[str]) -> set[str]:
    return {os.path.normcase(os.path.abspath(p)) for p in reads}


def test_a_prefix_include_is_resolved_the_way_git_resolves_it(repo, tmp_path, monkeypatch):
    bad = _bad_config(tmp_path)
    _append(repo / ".git" / "config", f"[include]\n\tpath = %(prefix)/{bad.as_posix()}\n")
    # Git reads ``%(prefix)/`` followed by an absolute path as that path.
    assert "bad.cfg" in git(repo, "status", "--porcelain", check=False).stderr
    reads = _counting_reads(monkeypatch)
    _guard.repo_network_problem(str(repo))
    assert os.path.normcase(str(bad)) in _read_paths(reads), reads
    fake = _fake_repo(tmp_path, b"[include]\n\tpath = %(prefix)///rr-unc-host.invalid/share/x\n")
    assert "network" in (_guard.repo_network_problem(str(fake.parent)) or "")


def test_a_prefix_include_with_a_relative_path_is_refused(tmp_path):
    fake = _fake_repo(tmp_path, b"[include]\n\tpath = %(prefix)/etc/x.cfg\n")
    with pytest.raises(ValueError, match="prefix"):
        _guard.repo_network_problem(str(fake.parent))


def test_a_home_include_is_resolved_under_home_as_git_does(repo, tmp_path, monkeypatch):
    home, profile = tmp_path / "home", tmp_path / "profile"
    home.mkdir()
    profile.mkdir()
    bad = _bad_config(tmp_path)
    shutil.copyfile(bad, home / "inc.cfg")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(profile))
    _append(repo / ".git" / "config", "[include]\n\tpath = ~/inc.cfg\n")
    # Git reads HOME, not USERPROFILE.
    assert "inc.cfg" in git(repo, "status", "--porcelain", check=False).stderr
    (home / "inc.cfg").write_bytes(NETWORK_WORKTREE)
    assert "network" in (_guard.repo_network_problem(str(repo)) or "")


def test_a_user_home_include_is_refused(tmp_path):
    fake = _fake_repo(tmp_path, b"[include]\n\tpath = ~someone/x.cfg\n")
    with pytest.raises(ValueError, match="~someone"):
        _guard.repo_network_problem(str(fake.parent))


def test_the_config_reader_matches_git_on_random_values(tmp_path):
    import random

    pieces = ["a", "b", " ", "\t", "\r", "\\", '"', "#", ";", "n", "t", "=", "\r\n", "\n", "\\\n", "\\\r\n", "[", "]"]
    rng = random.Random(20261128)
    path = tmp_path / "c.cfg"
    # Git 2.54 keeps the space inside a value as written; older git writes a plain space.
    path.write_bytes(b"[s]\n\tk = a\tb\n")
    verbatim = git(tmp_path, "config", "--file", str(path), "--get", "s.k").stdout == "a\tb\n"
    compared = 0
    for _ in range(400):
        value = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 12)))
        data = f"[s]\n\tk = {value}\n\tz = 1\n".encode("utf-8")
        path.write_bytes(data)
        # Bytes: a text read would turn the lone CR git prints into a newline.
        listed = subprocess.run(["git", "config", "--file", str(path), "--no-includes", "--list", "-z"],
                                cwd=tmp_path, capture_output=True)
        if listed.returncode != 0:
            continue
        expected = []
        for chunk in listed.stdout.decode("utf-8").split("\0")[:-1]:
            name, sep, found = chunk.partition("\n")
            expected.append((name, found if sep else None))
        assert _guard._config_entries(data.decode("utf-8"), verbatim) == expected, repr(value)
        compared += 1
    assert compared > 200


def test_an_include_is_followed_as_older_git_reads_the_space_in_it(tmp_path):
    # Git 2.43 opens "inc x.cfg" for an unquoted tab, git 2.54 "inc<TAB>x.cfg": both count.
    (tmp_path / "inc x.cfg").write_text("[core]\n\tworktree = //rr-unc-host.invalid/share\n", encoding="utf-8")
    main = tmp_path / "c.cfg"
    main.write_bytes(b"[include]\n\tpath = inc\tx.cfg\n")
    if os.name == "nt":  # no Windows file name holds a tab: the check fails closed
        with pytest.raises(OSError):
            _guard._config_problem(str(main))
    else:
        assert "network" in (_guard._config_problem(str(main)) or "")


def test_section_headers_and_long_values_are_read_in_linear_time(tmp_path):
    path = tmp_path / "c.cfg"
    path.write_bytes(b"[a" + b" " * 60_000 + b"x\n[s]\n\tk = " + b"a \t" * 70_000 + b"\n")
    start = time.monotonic()
    _guard._config_drivers(str(path))
    _guard._config_problem(str(path))
    assert time.monotonic() - start < 3, time.monotonic() - start


def _merge_repo(repo: Path, marks: Path) -> None:
    """A merge commit whose two sides conflict in ``a.txt``; the repository's merge driver is a marker."""
    git(repo, "checkout", "-q", "-b", "side")
    (repo / "a.txt").write_text("side\n", encoding="utf-8", newline="\n")
    _commit_all(repo, "side")
    git(repo, "checkout", "-q", "-")
    (repo / "a.txt").write_text("main\n", encoding="utf-8", newline="\n")
    _commit_all(repo, "main")
    git(repo, "merge", "-q", "side", check=False)
    (repo / "a.txt").write_text("resolved\n", encoding="utf-8", newline="\n")
    _commit_all(repo, "merge")
    _append(repo / ".git" / "info" / "attributes", "* merge=rm\n")
    _append(repo / ".git" / "config", f'[merge "rm"]\n\tdriver = {_script(marks, "merge")} %O %A %B\n'
                                      "[log]\n\tdiffMerges = remerge\n")


def test_no_read_runs_a_merge_driver(repo, tmp_path):
    marks = tmp_path / "marks"
    marks.mkdir()
    _merge_repo(repo, marks)
    git(repo, "show", "--remerge-diff", "HEAD", check=False)
    assert _ran(marks) == {"merge"}
    (marks / "merge.ran").unlink()
    for args in (["show", "--remerge-diff", "HEAD"], ["show", "--diff-merges=remerge", "HEAD"],
                 ["show", "--diff-merges", "r", "HEAD"], ["rev-list", "--remerge-diff", "-1", "HEAD"]):
        with pytest.raises(ValueError, match="never runs"):
            _guard.run_git(args, str(repo))
    # ``-m`` takes its format from ``log.diffMerges``, which the overrides pin.
    for args in (["show", "-m", "HEAD"], ["reflog", "show", "-m", "-1", "HEAD"]):
        proc = _guard.run_git(args, str(repo))
        assert proc.returncode == 0, proc.stderr
    assert _ran(marks) == set()


def test_no_read_writes_an_output_file(repo, tmp_path):
    out = tmp_path / "out.txt"
    for args in (["rev-list", f"--output={out}", "-1", "HEAD"], ["rev-list", "--output", str(out), "-1", "HEAD"],
                 ["rev-list", f"--outp={out}", "-1", "HEAD"], ["diff", f"--output={out}"]):
        with pytest.raises(ValueError, match="never runs"):
            _guard.run_git(args, str(repo))
    assert not out.exists()


def test_a_local_remote_has_its_repository_files_checked(tmp_path, monkeypatch):
    bad = _bad_config(tmp_path)
    target = tmp_path / "target.git"
    git(tmp_path, "init", "-q", "--bare", str(target))
    _append(target / "config", f"[include]\n\tpath = {bad.as_posix()}\n")
    # The file transport runs upload-pack there, which reads that config.
    assert "bad.cfg" in git(tmp_path, "ls-remote", "--", str(target), check=False).stderr
    for url in (str(target), target.as_uri()):
        reads = _counting_reads(monkeypatch)
        _guard.run_git(["ls-remote", "--", url], transport=True, timeout=60)
        assert os.path.normcase(str(bad)) in _read_paths(reads), (url, reads)


@pytest.mark.parametrize("url", ["//rr-unc-host.invalid/share/r", "\\\\rr-unc-host.invalid\\share\\r",
                                 "file:////rr-unc-host.invalid/share/r", "file://rr-unc-host.invalid/share/r",
                                 "file:///%2F%2Frr-unc-host.invalid/share/r"])
def test_a_network_remote_is_refused_before_git_starts(url, monkeypatch):
    def no_git(argv, *args, **kwargs):
        raise AssertionError(f"git started: {argv}")

    monkeypatch.setattr(subprocess, "run", no_git)
    proc = _guard.run_git(["ls-remote", "--", url], transport=True, timeout=60)
    assert proc.returncode == 128 and "refused" in proc.stderr, proc.stderr


def _dir_link(link: Path, target: Path) -> None:
    """A symbolic link at ``link`` to the folder ``target``, or a junction where symlinks are not allowed."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def _pretend_network(monkeypatch, link: Path) -> list[str]:
    """Make every path through ``link`` look like a share, and record each filesystem probe of one."""
    real = _guard.reaches_network
    prefix = os.path.normcase(str(link))
    touched: list[str] = []

    def through(path) -> bool:
        return os.path.normcase(os.path.abspath(path)).startswith(prefix)

    monkeypatch.setattr(_guard, "reaches_network", lambda path: through(path) or real(path))
    for name in ("lexists", "exists", "isdir", "isfile"):
        probe = getattr(os.path, name)
        monkeypatch.setattr(os.path, name, lambda path, probe=probe: (through(path) and touched.append(path), probe(path))[1])
    return touched


def test_a_gitlink_folder_that_leads_to_a_share_is_never_touched(repo, tmp_path, monkeypatch):
    _add_submodule(repo)
    outside = tmp_path / "outside"
    shutil.copytree(repo / "sm", outside)
    remove_tree(repo / "sm")
    _dir_link(repo / "sm", outside)
    # Only the gitfile then leads through the folder: the submodule config names no path there.
    git(repo, "config", "--file", str(repo / ".git" / "modules" / "sm" / "config"), "--unset", "core.worktree")
    touched = _pretend_network(monkeypatch, repo / "sm")
    proc = _guard.run_git(["status", "--porcelain"], str(repo), protected=True)
    assert proc.returncode == 128 and "network" in proc.stderr, proc.stderr
    assert touched == []


def test_a_repository_reached_through_a_share_is_never_touched(repo, tmp_path, monkeypatch):
    link = tmp_path / "linked"
    _dir_link(link, repo)
    touched = _pretend_network(monkeypatch, link)
    assert "network" in (_guard.repo_network_problem(str(link)) or "")
    assert touched == []


# ------------------------------------------------------------------ round 5


def _gitlinks(repo: Path, paths: list[str]) -> None:
    """Put a gitlink at each of ``paths`` in the index of ``repo``, at its HEAD commit."""
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    lines = "".join(f"160000 {head}\t{path}\n" for path in paths)
    subprocess.run(["git", "update-index", "--index-info"], cwd=repo, input=lines.encode(), check=True,
                   capture_output=True)


def _counting_listings(monkeypatch) -> list[str]:
    listed: list[str] = []
    for name in ("listdir", "scandir"):
        real = getattr(os, name)
        monkeypatch.setattr(os, name, lambda path=".", real=real: (listed.append(path), real(path))[1])
    return listed


def test_many_gitlinks_into_one_git_dir_walk_its_modules_once(repo, monkeypatch):
    # M gitlink folders whose gitfiles all name one git dir, which holds N folders in its own
    # modules tree: each check of that git dir walked the N folders again (M x N before git).
    m, n = 100, 2000
    shared = repo / ".git" / "modules" / "a"
    (shared / "modules").mkdir(parents=True)
    (shared / "config").write_text("[core]\n\tbare = false\n", encoding="utf-8")
    for i in range(n):
        (shared / "modules" / f"d{i}").mkdir()
    for i in range(m):
        (repo / f"s{i}").mkdir()
        (repo / f"s{i}" / ".git").write_text(f"gitdir: {shared.as_posix()}\n", encoding="utf-8")
    _gitlinks(repo, [f"s{i}" for i in range(m)])
    listed = _counting_listings(monkeypatch)
    start = time.monotonic()
    proc = _guard.run_git(["status", "--porcelain"], str(repo), protected=True, timeout=120)
    took = time.monotonic() - start
    assert proc.returncode == 0, proc.stderr
    assert len(listed) < n + 500, len(listed)
    assert took < 15, took


def test_the_checks_before_git_share_one_budget(repo, monkeypatch):
    # One folder of files under modules (the walk counted folders only) and many gitlinks: each
    # stays inside the budget alone, and together they pass it.
    monkeypatch.setattr(_guard, "MAX_SCAN_ENTRIES", 400, raising=False)
    files = repo / ".git" / "modules" / "x"
    files.mkdir(parents=True)
    for i in range(300):
        (files / f"f{i}").write_text("", encoding="utf-8")
    proc = _guard.run_git(["status", "--porcelain"], str(repo), protected=True)
    assert proc.returncode == 0, proc.stderr
    (repo / ".git" / "modules").rename(repo / ".git" / "modules-aside")
    _gitlinks(repo, [f"g{i}" for i in range(300)])
    proc = _guard.run_git(["status", "--porcelain"], str(repo), protected=True)
    assert proc.returncode == 0, proc.stderr
    (repo / ".git" / "modules-aside").rename(repo / ".git" / "modules")
    proc = _guard.run_git(["status", "--porcelain"], str(repo), protected=True)
    assert proc.returncode == 128 and "400" in proc.stderr, proc.stderr
    assert _guard.run_git(["rev-parse", "HEAD"], str(repo)).returncode == 0  # no gitlink check there


def test_the_checks_before_git_stop_at_the_deadline(repo, monkeypatch):
    # Each submodule config read "takes" a second on the clock the guard reads: the checks
    # stop at the deadline and refuse, and git never starts.
    for i in range(40):
        (repo / ".git" / "modules" / f"m{i}").mkdir(parents=True)
        (repo / ".git" / "modules" / f"m{i}" / "config").write_text("[core]\n\tbare = false\n", encoding="utf-8")
    skew = [0.0]
    real_monotonic, real_text, real_run = time.monotonic, _guard._local_text, subprocess.run
    started: list[list[str]] = []

    def slow(path, *args, **kwargs):
        if os.path.basename(path) == "config" and "modules" in path:
            skew[0] += 1
        return real_text(path, *args, **kwargs)

    def spy(argv, *args, **kwargs):
        started.append(list(argv))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(time, "monotonic", lambda: real_monotonic() + skew[0])
    monkeypatch.setattr(_guard, "_local_text", slow)
    monkeypatch.setattr(subprocess, "run", spy)
    proc = _guard.run_git(["status", "--porcelain"], str(repo), protected=True, timeout=10)
    assert proc.returncode == 128 and "timeout" in proc.stderr, proc.stderr
    assert 10 <= skew[0] < 15, skew
    # A caller that sets no timeout gets the default one.
    monkeypatch.setattr(_guard, "GIT_TIMEOUT_SECONDS", 20, raising=False)
    skew[0] = 0.0
    proc = _guard.run_git(["rev-parse", "HEAD"], str(repo))
    assert proc.returncode == 128 and "timeout" in proc.stderr, proc.stderr
    assert 20 <= skew[0] < 25, skew
    assert started == [], started


def test_every_hardened_git_run_has_a_timeout(repo, monkeypatch):
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    timeouts: list[tuple[str, object]] = []
    real_run = subprocess.run

    def spy(argv, *args, **kwargs):
        if argv[:2] == ["git", "--no-pager"]:
            timeouts.append((argv[-1], kwargs.get("timeout")))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    manager = WorktreeManager()
    path = manager.create(repo, sha)  # worktree add, then reset --hard in the new worktree
    manager.apply(path, PATCH)
    manager.remove(path)
    _guard.run_git(["rev-parse", "HEAD"], str(repo))
    assert len(timeouts) > 10, timeouts
    assert all(timeout is not None for _, timeout in timeouts), timeouts
    assert all(0 < timeout <= _guard.GIT_TIMEOUT_SECONDS for _, timeout in timeouts), timeouts


def test_a_git_run_past_its_timeout_is_refused_unless_the_caller_set_one(repo, monkeypatch):
    real_run = subprocess.run

    def stuck(argv, *args, **kwargs):
        if argv[-2:] == ["rev-parse", "HEAD"]:
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", stuck)
    proc = _guard.run_git(["rev-parse", "HEAD"], str(repo))
    assert proc.returncode == 128 and "timeout" in proc.stderr, proc.stderr
    with pytest.raises(subprocess.TimeoutExpired):
        _guard.run_git(["rev-parse", "HEAD"], str(repo), timeout=30)


def test_a_config_file_past_the_size_cap_is_refused(repo, monkeypatch):
    config = repo / ".git" / "config"
    _append(config, "[x]\n" + "\tk = v\n" * 2000)
    assert git(repo, "rev-parse", "HEAD").returncode == 0
    monkeypatch.setattr(_guard, "MAX_TEXT_BYTES", 8192, raising=False)
    proc = _guard.run_git(["rev-parse", "HEAD"], str(repo))
    assert proc.returncode == 128 and "larger than" in proc.stderr, proc.stderr
    with pytest.raises(ValueError, match="larger than"):
        _guard._local_text(str(config))


def _unlink_dir(link: Path) -> None:
    if os.name == "nt" and os.path.isjunction(link):
        os.rmdir(link)
    elif os.path.islink(link):
        os.unlink(link)


@pytest.mark.parametrize("name", ["worktrees", "refs"])
def test_a_worktrees_or_refs_link_out_of_the_git_dir_is_refused(repo, tmp_path, monkeypatch, name):
    outside = tmp_path / "outside"
    target = repo / ".git" / name
    if target.exists():
        shutil.move(target, outside)
    else:
        outside.mkdir()
    _dir_link(target, outside)
    try:
        assert git(repo, "rev-parse", "HEAD").returncode == 0  # git follows the link
        proc = _guard.run_git(["rev-parse", "HEAD"], str(repo))
        assert proc.returncode == 128 and name in proc.stderr, proc.stderr
        touched = _pretend_network(monkeypatch, target)
        proc = _guard.run_git(["rev-parse", "HEAD"], str(repo))
        assert proc.returncode == 128 and "network" in proc.stderr, proc.stderr
        assert touched == []
    finally:
        monkeypatch.undo()
        _unlink_dir(target)


# ------------------------------------------------------------------ round 6


def _refusing(real, budget: int = 0):
    """``real`` (``run_git`` or ``run_git_write``) run with a work budget of ``budget``: the guard refuses it."""

    def run(*args, **kwargs):
        saved = _guard.MAX_SCAN_ENTRIES
        _guard.MAX_SCAN_ENTRIES = budget
        try:
            return real(*args, **kwargs)
        finally:
            _guard.MAX_SCAN_ENTRIES = saved

    return run


def _plant_network_worktree_config(repo: Path, tmp_path: Path) -> Path:
    """A linked worktree entry whose ``config.worktree`` includes a share: only status, diff and writes read it."""
    admin = repo / ".git" / "worktrees" / "x"
    admin.mkdir(parents=True)
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    (admin / "HEAD").write_text(f"{sha}\n", encoding="utf-8", newline="\n")
    (admin / "commondir").write_text("../..\n", encoding="utf-8", newline="\n")
    (admin / "gitdir").write_text(f"{(tmp_path / 'gone' / '.git').as_posix()}\n", encoding="utf-8", newline="\n")
    (admin / "config.worktree").write_text("[include]\n\tpath = //192.0.2.1/share/x\n", encoding="utf-8",
                                           newline="\n")
    return admin


@pytest.fixture
def hc_repo():
    path, _sha = make_repo({"f.txt": "one\n"})
    install_containment(path)
    yield path
    remove_tree(path)


HC_PATCH = "--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-one\n+rabbit\n"


def _hc_drill():
    from test_headcount import make_drill, make_rabbit

    return make_drill([make_rabbit("rabbit-7", HC_PATCH)])


def _leak(repo: Path) -> None:
    base = git(repo, "branch", "--show-current").stdout.strip()
    git(repo, "checkout", "-q", "-b", "leak")
    (repo / "f.txt").write_text("rabbit\n", encoding="utf-8", newline="")
    _commit_all(repo, "rabbit")
    git(repo, "checkout", "-q", base)


def test_a_guard_refusal_never_reads_as_no_leaked_rabbit(hc_repo, tmp_path, monkeypatch):
    _leak(hc_repo)
    admin = _plant_network_worktree_config(hc_repo, tmp_path)
    # The plain reads still run; only the index writes (read-tree, apply) are refused.
    assert _guard.run_git(["for-each-ref"], str(hc_repo)).returncode == 0
    with pytest.raises(headcount.HeadcountError, match="refused"):
        headcount.run_headcount(hc_repo, _hc_drill())
    (admin / "config.worktree").unlink()
    with pytest.raises(headcount.HeadcountError, match="leak.*rabbit-7"):
        headcount.run_headcount(hc_repo, _hc_drill())
    # A refused ``apply --check`` alone is no miss either.
    real = _guard.run_git_write

    def write(args, *rest, **kwargs):
        return (_refusing(real) if args[0] == "apply" else real)(args, *rest, **kwargs)

    monkeypatch.setattr(_guard, "run_git_write", write)
    with pytest.raises(headcount.HeadcountError, match="refused"):
        headcount.run_headcount(hc_repo, _hc_drill())


def test_a_refused_apply_is_a_worktree_error_never_a_patch_that_does_not_apply(repo, tmp_path):
    from redrabbit.worktree import PatchApplyError

    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    manager = WorktreeManager()
    path = manager.create(repo, sha)
    admin = _plant_network_worktree_config(repo, tmp_path)
    try:
        with pytest.raises(WorktreeError, match="refused") as caught:
            manager.apply(path, PATCH)
        assert not isinstance(caught.value, PatchApplyError)
    finally:
        remove_tree(admin)
        manager.remove(path)


def test_a_refused_hooks_folder_read_is_a_problem_never_no_hooks(repo, monkeypatch):
    assert guardscratch._hooks_folder(repo) is not None
    monkeypatch.setattr(_guard, "MAX_SCAN_ENTRIES", 0, raising=False)
    with pytest.raises(guardscratch.RepoStateError, match="refused"):
        guardscratch._hooks_folder(repo)


def test_a_refused_listing_never_reads_as_no_files(repo, monkeypatch):
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    assert pipeline._listing(repo, sha) and pipeline._source_bytes(repo, sha) > 0
    monkeypatch.setattr(_guard, "MAX_SCAN_ENTRIES", 0, raising=False)
    with pytest.raises(RuntimeError, match="refused"):
        pipeline._listing(repo, sha)
    with pytest.raises(RuntimeError, match="refused"):
        pipeline._source_bytes(repo, sha)


def test_the_refusal_is_a_distinct_result(repo, monkeypatch):
    assert not isinstance(_guard.run_git(["rev-parse", "--verify", "-q", "nope"], str(repo)), _guard.GitRefused)
    monkeypatch.setattr(_guard, "MAX_SCAN_ENTRIES", 0, raising=False)
    for proc in (_guard.run_git(["rev-parse", "HEAD"], str(repo)), _guard.read_blob("HEAD:a.txt", str(repo)),
                 _guard.run_git_write(["read-tree", "HEAD"], str(repo))):
        assert isinstance(proc, _guard.GitRefused) and proc.returncode == 128, proc


def test_each_config_value_is_charged_to_the_budget(repo, monkeypatch):
    _append(repo / ".git" / "config", "[x]\n" + "".join(f"\tworktree = d/e/f/g/a{i}\n" for i in range(3000)))
    assert _guard.run_git(["rev-parse", "HEAD"], str(repo)).returncode == 0
    monkeypatch.setattr(_guard, "MAX_SCAN_ENTRIES", 1000, raising=False)
    proc = _guard.run_git(["rev-parse", "HEAD"], str(repo))
    assert proc.returncode == 128 and "1000" in proc.stderr, proc.stderr


def test_the_deadline_is_read_inside_one_config_file(repo, monkeypatch):
    # Each path a config value names "takes" 10 ms on the clock the guard reads.
    _append(repo / ".git" / "config", "[x]\n" + "".join(f"\tworktree = d/e/f/g/a{i}\n" for i in range(3000)))
    skew = [0.0]
    real_monotonic, real_reaches = time.monotonic, _guard.reaches_network

    def slow(path):
        if "a" in os.path.basename(str(path)):
            skew[0] += 0.01
        return real_reaches(path)

    monkeypatch.setattr(time, "monotonic", lambda: real_monotonic() + skew[0])
    monkeypatch.setattr(_guard, "reaches_network", slow)
    proc = _guard.run_git(["rev-parse", "HEAD"], str(repo), timeout=5)
    assert proc.returncode == 128 and "timeout" in proc.stderr, proc.stderr
    assert skew[0] < 6, skew


def _midx(pack_name: str, objects: list[tuple[bytes, int]]) -> bytes:
    """A version 1 multi-pack-index naming one pack, ``pack_name``, holding ``objects`` (id, offset)."""
    import hashlib
    import struct

    objects = sorted(objects)
    names = pack_name.encode() + b"\0"
    names += b"\0" * (-len(names) % 4)
    fanout = b"".join(struct.pack(">I", sum(oid[0] <= byte for oid, _ in objects)) for byte in range(256))
    chunks = [(b"PNAM", names), (b"OIDF", fanout), (b"OIDL", b"".join(oid for oid, _ in objects)),
              (b"OOFF", b"".join(struct.pack(">II", 0, offset) for _, offset in objects))]
    header = b"MIDX" + struct.pack(">BBBBI", 1, 1, len(chunks), 0, 1)
    offset, table, body = len(header) + (len(chunks) + 1) * 12, b"", b""
    for name, data in chunks:
        table += name + struct.pack(">Q", offset)
        offset += len(data)
        body += data
    data = header + table + b"\0" * 4 + struct.pack(">Q", offset) + body
    return data + hashlib.sha1(data).digest()


def _pack_offsets(idx: Path, oids: list[str]) -> list[tuple[bytes, int]]:
    """The offset of each of ``oids`` in the version 2 pack index ``idx``."""
    import struct

    data = idx.read_bytes()
    count = struct.unpack(">I", data[8 + 255 * 4 : 8 + 256 * 4])[0]
    listed = [data[1032 + i * 20 : 1052 + i * 20] for i in range(count)]
    offsets = 1032 + count * 24
    return [(oid, struct.unpack(">I", data[offsets + listed.index(oid) * 4 : offsets + listed.index(oid) * 4 + 4])[0])
            for oid in map(bytes.fromhex, oids)]


@pytest.fixture
def victim():
    path, sha = make_repo({"secret.txt": "VICTIM_SECRET\n"})
    git(path, "repack", "-ad", "-q")
    yield path, sha
    remove_tree(path)


@pytest.mark.parametrize("layout", ["single", "chain", "config-on"])
def test_a_multi_pack_index_naming_another_repositorys_pack_is_never_read(repo, victim, layout):
    victim_path, commit = victim
    idx = next((victim_path / ".git" / "objects" / "pack").glob("*.idx"))
    oids = [commit, *(git(victim_path, "rev-parse", f"{commit}{rev}").stdout.strip() for rev in ("^{tree}", ":secret.txt"))]
    pack = repo / ".git" / "objects" / "pack"
    data = _midx(os.path.relpath(idx, pack).replace("\\", "/"), _pack_offsets(idx, oids))
    if layout == "chain":
        chain = pack / "multi-pack-index.d"
        chain.mkdir()
        (chain / f"multi-pack-index-{data[-20:].hex()}.midx").write_bytes(data)
        (chain / "multi-pack-index-chain").write_text(data[-20:].hex() + "\n", encoding="ascii")
    else:
        (pack / "multi-pack-index").write_bytes(data)
    if layout == "config-on":
        _append(repo / ".git" / "config", "[core]\n\tmultiPackIndex = true\n")
    if git(repo, "cat-file", "-t", commit, check=False).stdout != "commit\n":  # the planted index works for plain git
        pytest.skip(f"this git does not read a {layout} multi-pack-index")
    assert _guard.run_git(["cat-file", "-t", commit], str(repo)).returncode != 0
    assert "VICTIM_SECRET" not in _guard.run_git(["show", f"{commit}:secret.txt"], str(repo)).stdout
    assert _guard.read_blob(f"{commit}:secret.txt", str(repo)).returncode != 0
    assert _guard.run_git(["rev-parse", "HEAD"], str(repo)).returncode == 0


def test_a_forged_commit_graph_never_changes_what_a_commit_holds(repo):
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    _commit_all(repo, "two")
    old, new = (git(repo, "rev-parse", f"{rev}^{{tree}}").stdout.strip() for rev in ("HEAD~1", "HEAD"))
    git(repo, "commit-graph", "write", "--reachable")
    graph = repo / ".git" / "objects" / "info" / "commit-graph"
    graph.chmod(0o644)
    data = graph.read_bytes()
    graph.write_bytes(data.replace(bytes.fromhex(new), bytes.fromhex(old)))
    if git(repo, "diff", "--name-only", "HEAD~1", "HEAD").stdout != "":  # plain git now sees no change
        pytest.skip("this git does not take a tree from the commit-graph")
    assert _guard.run_git(["diff", "--name-only", "HEAD~1", "HEAD"], str(repo)).stdout == "a.txt\n"
    assert _guard.run_git(["show", "-s", "--format=%T", "HEAD"], str(repo)).stdout.strip() == new


def _refused_link(repo: Path, tmp_path: Path, monkeypatch, name: str) -> None:
    """``<git dir>/<name>`` moved out and linked back: git follows it, and the guard refuses it, local or a share."""
    outside = tmp_path / "outside"
    target = repo / ".git" / name
    shutil.move(target, outside)
    _dir_link(target, outside)
    try:
        assert git(repo, "rev-parse", "HEAD").returncode == 0  # git follows the link
        proc = _guard.run_git(["rev-parse", "HEAD"], str(repo))
        assert proc.returncode == 128 and name in proc.stderr.replace("\\", "/"), proc.stderr
        touched = _pretend_network(monkeypatch, target)
        proc = _guard.run_git(["rev-parse", "HEAD"], str(repo))
        assert proc.returncode == 128 and "network" in proc.stderr, proc.stderr
        assert touched == []
    finally:
        monkeypatch.undo()
        _unlink_dir(target)


@pytest.mark.parametrize("name", ["objects", "objects/pack", "objects/info"])
def test_an_object_store_link_out_of_the_git_dir_is_refused(repo, tmp_path, monkeypatch, name):
    _refused_link(repo, tmp_path, monkeypatch, name)


def test_a_reftable_link_out_of_the_git_dir_is_refused(tmp_path, monkeypatch):
    repo = tmp_path / "rt"
    repo.mkdir()
    if git(repo, "init", "-q", "--ref-format=reftable", check=False).returncode != 0:
        pytest.skip("this git has no reftable")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@example.com", "-c", "user.name=T", "commit", "-q", "-m", "one")
    _refused_link(repo, tmp_path, monkeypatch, "reftable")


def test_a_loose_object_folder_link_out_of_the_git_dir_is_refused(repo, tmp_path, monkeypatch):
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    _refused_link(repo, tmp_path, monkeypatch, f"objects/{sha[:2]}")


def test_a_pack_file_link_out_of_the_git_dir_is_refused(repo, tmp_path):
    git(repo, "repack", "-ad", "-q")
    pack = repo / ".git" / "objects" / "pack"
    name = next(pack.glob("*.pack")).name
    shutil.move(pack / name, tmp_path / name)
    try:
        os.symlink(tmp_path / name, pack / name)
    except OSError:
        shutil.move(tmp_path / name, pack / name)
        pytest.skip("file symlinks need a privilege here")
    try:
        assert git(repo, "rev-parse", "HEAD^{tree}").returncode == 0  # git follows the link
        proc = _guard.run_git(["rev-parse", "HEAD^{tree}"], str(repo))
        assert proc.returncode == 128 and name in proc.stderr, proc.stderr
    finally:
        os.unlink(pack / name)


# ------------------------------------------------------------------ round 6b: no borrowed objects


def _borrowing_refused(cwd: Path, says: str = "re-clone") -> None:
    for proc in (_guard.run_git(["rev-parse", "HEAD"], str(cwd)), _guard.run_git_write(["read-tree", "HEAD"], str(cwd))):
        assert isinstance(proc, _guard.GitRefused) and proc.returncode == 128, proc
        assert "alternate" in proc.stderr.lower() and says in proc.stderr, proc.stderr


@pytest.mark.parametrize("how", ["--shared", "--reference"])
def test_a_clone_borrowing_another_repositorys_objects_is_refused(repo, tmp_path, how):
    clone = tmp_path / "clone"
    args = [how] if how == "--shared" else [how, str(repo)]
    git(tmp_path, "clone", "-q", *args, str(repo), str(clone))
    assert (clone / ".git" / "objects" / "info" / "alternates").is_file()  # git wrote the borrowing itself
    assert git(clone, "cat-file", "-t", "HEAD").stdout == "commit\n"
    _borrowing_refused(clone)


@pytest.mark.parametrize("name, text", [("alternates", ""), ("alternates", "# nothing\n"),
                                        ("http-alternates", ""), ("http-alternates", "http://192.0.2.1/objects\n")])
def test_any_alternates_file_is_refused_whatever_it_holds(repo, name, text):
    (repo / ".git" / "objects" / "info" / name).write_text(text, encoding="utf-8", newline="\n")
    assert git(repo, "rev-parse", "HEAD").returncode == 0
    _borrowing_refused(repo)


@pytest.mark.parametrize("where", ["common", "worktree git dir"])
def test_alternates_seen_from_a_linked_worktree_are_refused(repo, tmp_path, where):
    other, _sha = make_repo({"o.txt": "o\n"})
    target = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "--detach", str(target), "HEAD")
    try:
        assert _guard.run_git(["rev-parse", "HEAD"], str(target)).returncode == 0
        base = repo / ".git" if where == "common" else repo / ".git" / "worktrees" / "wt"
        info = base / "objects" / "info"
        info.mkdir(parents=True, exist_ok=True)
        (info / "alternates").write_text((other / ".git" / "objects").as_posix() + "\n", encoding="utf-8",
                                         newline="\n")
        _borrowing_refused(target)
    finally:
        remove_tree(other)


def test_an_alternate_object_directories_variable_is_refused(repo, tmp_path, monkeypatch):
    started: list[list[str]] = []
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda argv, *a, **k: (started.append(argv), real(argv, *a, **k))[1])
    for value in (str(tmp_path), ""):
        monkeypatch.setenv("GIT_ALTERNATE_OBJECT_DIRECTORIES", value)
        _borrowing_refused(repo, "GIT_ALTERNATE_OBJECT_DIRECTORIES")
    assert started == []  # git never started, so the variable never reached it
    monkeypatch.delenv("GIT_ALTERNATE_OBJECT_DIRECTORIES")
    assert _guard.run_git(["rev-parse", "HEAD"], str(repo)).returncode == 0
