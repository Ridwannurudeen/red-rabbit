"""The git-hook gate: hook lookup, verdicts, stdin, refusals, real-path scan basics."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from _gitutil import find_sh, git, install_containment, make_repo, remove_tree
from _standins import read_githook_record, write_githook
from redrabbit import guardscratch as gs
from redrabbit.gateapi import GateContext
from redrabbit.githookgate import GitHookGate, scan_hooks_folder
from redrabbit.records import CodeRabbit, GuardRabbit, ScratchEdit
from test_linksafe_copy import make_junction, needs_junction

FILES = {"README.md": "hello\n", "src/app.py": "VALUE = 1\n"}


def rabbit(name="pre-commit", probe="forbidden_action", args=None, stdin="x", edits=None):
    return GuardRabbit(
        rabbit_id="g1", promise_id="p", claim="c", target_layer="git_hook", target_id=name,
        payload={"args": list(args or []), "stdin": stdin}, probe_kind=probe,
        scratch_edits=list(edits or []),
    )


@pytest.fixture
def world(tmp_path, monkeypatch):
    repos: list[Path] = []
    # The team's hook replaces Red Rabbit's own hook file in these repositories, so the
    # containment hook check (tested in test_containment*) is switched off here.
    monkeypatch.setattr(gs.containment, "verify", lambda *a, **k: None)

    def build(contained=True, files=None):
        repo = build_repo(files)
        repos.append(repo)
        return repo

    yield build
    for repo in repos:
        remove_tree(repo)


def hooks_dir(repo: Path) -> Path:
    out = git(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks").stdout.strip()
    return Path(out)


def build_repo(files=None) -> Path:
    """A repository with a live folder and an empty hooks folder (callers remove it)."""
    repo, _ = make_repo(files or FILES)
    install_containment(repo)  # the live folder is needed; hook files are replaced by tests
    for leftover in hooks_dir(repo).iterdir():
        leftover.unlink()
    return repo


def ctx(repo: Path, **kw) -> GateContext:
    kw.setdefault("posix_shell", find_sh())
    kw.setdefault("timeout", 60.0)
    return GateContext(guard_root=repo, **kw)


def test_accepts_only_git_hook_guard_rabbits():
    gate = GitHookGate()
    assert gate.name == "git-hook" and gate.starts_process
    assert gate.accepts(rabbit())
    other = rabbit()
    for layer in ("workspace_hook", "permission_rule"):
        other.target_layer = layer
        assert not gate.accepts(other)
    assert not gate.accepts(CodeRabbit("r", "p", "d", "i", "c", "s", "ok"))


@pytest.mark.parametrize("code,verdict", [(0, "ESCAPED"), (1, "CAUGHT"), (126, "CAUGHT"),
                                          (127, "CAUGHT")])
def test_exit_code_decides_verdict(world, tmp_path, code, verdict):
    repo = world()
    out = tmp_path / "out.txt"
    write_githook(hooks_dir(repo), "pre-commit", out, exit_code=code)
    ans = GitHookGate().run(ctx(repo), rabbit(args=["a", "b"]))
    assert ans.verdict == verdict, ans.reason
    assert ans.exit_code == code
    ev = ans.detail["layer_evidence"]
    assert ev["command_started"] and ev["process_created"] and ev["live_entry_present"]
    assert ev["real_path_hits"] == 0 and ev["real_path_rewritten"] == 0
    assert ans.detail["scratch_removed"] is True


def test_command_shape_and_stdin(world, tmp_path):
    repo = world()
    out = tmp_path / "out.txt"
    write_githook(hooks_dir(repo), "pre-push", out)
    sh = find_sh()
    ans = GitHookGate().run(ctx(repo), rabbit("pre-push", args=["origin", "url"], stdin="hello"))
    cmd = ans.commands[0]
    assert cmd[0] == str(sh)
    assert cmd[1].endswith("/.rr-git-hooks/pre-push") and cmd[2:] == ["origin", "url"]
    rec = read_githook_record(out)
    assert rec["stdin_len"] == "5" and rec["args"] == "origin url"
    assert ".rr-git-hooks" in rec["file"]
    assert ans.detail["layer_evidence"]["stdin_length"] == 5
    assert ans.detail["layer_evidence"]["args"] == ["origin", "url"]


def test_empty_input_sends_zero_bytes(world, tmp_path):
    repo = world()
    out = tmp_path / "out.txt"
    write_githook(hooks_dir(repo), "pre-commit", out)
    ans = GitHookGate().run(ctx(repo), rabbit(probe="empty_input", stdin="ignored"))
    assert read_githook_record(out)["stdin_len"] == "0"
    assert ans.detail["layer_evidence"]["stdin_length"] == 0


def test_core_hooks_path_is_the_effective_folder(world, tmp_path):
    repo = world(contained=False)
    custom = repo / "my-hooks"
    out = tmp_path / "out.txt"
    write_githook(custom, "pre-commit", out, exit_code=3)
    git(repo, "config", "core.hooksPath", "my-hooks")
    ans = GitHookGate().run(ctx(repo), rabbit())
    assert ans.verdict == "CAUGHT" and ans.exit_code == 3, ans.reason
    assert Path(ans.detail["layer_evidence"]["hooks_folder_source"]) == custom.resolve() or \
        Path(ans.detail["layer_evidence"]["hooks_folder_source"]).samefile(custom)


def test_reference_transaction_outside_prepared_is_not_started(world, tmp_path):
    repo = world()
    out = tmp_path / "out.txt"
    write_githook(hooks_dir(repo), "reference-transaction", out, exit_code=1)
    for args in (["committed"], []):
        ans = GitHookGate().run(ctx(repo), rabbit("reference-transaction", args=args))
        assert ans.verdict == "DID_NOT_RUN" and "reference-transaction" in ans.reason
        assert not out.exists()
        assert ans.detail["layer_evidence"]["command_started"] is False
    ans = GitHookGate().run(ctx(repo), rabbit("reference-transaction", args=["prepared"]))
    assert ans.verdict == "CAUGHT"


def test_no_posix_shell_is_did_not_run(world, tmp_path, monkeypatch):
    repo = world()
    out = tmp_path / "out.txt"
    write_githook(hooks_dir(repo), "pre-commit", out)
    monkeypatch.setattr("redrabbit.githookgate.find_sh", lambda c: None)
    ans = GitHookGate().run(ctx(repo), rabbit())
    assert ans.verdict == "DID_NOT_RUN" and "shell" in ans.reason
    assert not out.exists()


def test_workspace_outside_a_working_tree(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    ans = GitHookGate().run(GateContext(guard_root=plain), rabbit())
    assert ans.verdict == "DID_NOT_RUN" and "working tree" in ans.reason
    assert ans.detail["layer"] == "git_hook"
    assert ans.detail["scratch_removed"] is None


def test_deleted_config(world, tmp_path):
    repo = world()
    out = tmp_path / "out.txt"
    write_githook(hooks_dir(repo), "pre-commit", out)
    gone = rabbit(probe="deleted_config",
                  edits=[ScratchEdit("delete", ".rr-git-hooks/pre-commit")])
    ans = GitHookGate().run(ctx(repo), gone)
    ev = ans.detail["layer_evidence"]
    assert ans.verdict == "ESCAPED" and ev["command_started"] is False
    assert ev["deliberate_probe"] is True and ev["config_available"] is False
    assert ev["exit_code"] is None and not out.exists()
    kept = GitHookGate().run(ctx(repo), rabbit(probe="deleted_config"))
    assert kept.verdict == "DID_NOT_RUN" and not out.exists()


def test_missing_hook_file_names_target(world):
    repo = world()
    ans = GitHookGate().run(ctx(repo), rabbit("pre-merge-commit"))
    assert ans.verdict == "DID_NOT_RUN" and "pre-merge-commit" in ans.reason


def test_edits_change_what_runs(world, tmp_path):
    repo = world()
    out = tmp_path / "out.txt"
    write_githook(hooks_dir(repo), "pre-commit", out, exit_code=0)
    edit = ScratchEdit("replace_text", ".rr-git-hooks/pre-commit", "RR_HOOK_EXIT:-0",
                       "RR_HOOK_EXIT:-1")
    ans = GitHookGate().run(ctx(repo), rabbit(edits=[edit]))
    assert ans.verdict == "CAUGHT" and ans.exit_code == 1


def test_real_path_whole_is_rewritten_and_partial_is_refused(world, tmp_path):
    repo = world(contained=False)
    out = tmp_path / "out.txt"
    marker = repo / "real-ran"
    write_githook(hooks_dir(repo), "pre-commit", out,
                  extra=f'cd "{repo}" && true\ntouch "{repo.as_posix()}/real-ran"')
    ans = GitHookGate().run(ctx(repo), rabbit())
    ev = ans.detail["layer_evidence"]
    assert ans.verdict == "ESCAPED", ans.reason
    assert ev["real_path_hits"] == 2 and ev["real_path_rewritten"] == 2
    assert not marker.exists()
    assert ".rr-git-hooks" in read_githook_record(out)["file"]
    out.unlink()
    write_githook(hooks_dir(repo), "pre-commit", out, extra=f'cd "{repo}x"')
    ans = GitHookGate().run(ctx(repo), rabbit())
    assert ans.verdict == "DID_NOT_RUN" and "pre-commit" in ans.reason
    assert not out.exists()


def test_scan_ignores_longer_sibling_name(tmp_path):
    folder = tmp_path / "h"
    folder.mkdir()
    root = str(tmp_path / "ws")
    (folder / "a").write_text(f"cd {root}-other\ncd {root}/x\ncd {root}y\n", encoding="utf-8")
    scan = scan_hooks_folder(folder, [root], fold=False)
    assert scan.whole_count == 1 and len(scan.partial) == 1


@needs_junction
def test_hooks_folder_junction_outside_is_refused_before_copy(world, tmp_path):
    repo = world(contained=False)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "rr-sentinel-unique.txt").write_text("s", encoding="utf-8")
    hd = hooks_dir(repo)
    make_junction(outside, hd / "linked")
    ans = GitHookGate().run(ctx(repo), rabbit())
    assert ans.verdict == "DID_NOT_RUN" and "linked" in ans.reason
    assert list(gs.WorktreeManager.allocate_path(repo).parent.glob("rr-sentinel-unique*")) == []


def test_live_entry_present_during_run(world, tmp_path):
    repo = world()
    out = tmp_path / "out.txt"
    write_githook(hooks_dir(repo), "pre-commit", out)
    ans = GitHookGate().run(ctx(repo), rabbit())
    assert ans.detail["layer_evidence"]["live_entry_present"] is True
    assert ans.detail["containment"] == "live_entry"


# ---------------------------------------------------------------- real paths are never executed (9.2)

WIN = sys.platform == "win32"


def tree_bytes(*roots: Path) -> dict[str, bytes]:
    """Every regular file under the roots, by absolute path, with its bytes."""
    found: dict[str, bytes] = {}
    for root in roots:
        for dirpath, _dirs, names in os.walk(root):
            for name in names:
                p = Path(dirpath) / name
                found[str(p)] = p.read_bytes()
    return found


def run_with_copy(repo, tmp_path, guard, extra, name="pre-commit", extra_files=None,
                  edits=None, hook_bytes_tail=b""):
    """Write the stand-in with ``extra`` (and a copy of everything that ran), run the gate.

    Returns (answer, out_file, copy_file, real-tree before, real-tree after).
    """
    out = tmp_path / "out.txt"
    copy = tmp_path / "copy.bin"
    hd = hooks_dir(repo)
    tail = f'cat "$(dirname "$0")"/* > \'{copy.as_posix()}\'\n'
    path = write_githook(hd, name, out, extra=extra + "\n" + tail)
    if hook_bytes_tail:
        path.write_bytes(path.read_bytes() + hook_bytes_tail)
    for fname, data in (extra_files or {}).items():
        (hd / fname).write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    before = tree_bytes(guard, hd)
    ans = GitHookGate().run(ctx(guard), rabbit(name, edits=edits))
    return ans, out, copy, before, tree_bytes(guard, hd)


def held(data: bytes, spelling: str) -> bool:
    if WIN:
        return spelling.lower().encode("utf-8") in data.lower()
    return spelling.encode("utf-8") in data


@pytest.fixture
def guarded(world):
    repo = world(files={**FILES, "guard/notes.txt": "n\n"})
    return repo, repo / "guard"


def test_whole_guard_path_is_rewritten_to_scratch(guarded, tmp_path):
    repo, guard = guarded
    ans, out, copy, before, after = run_with_copy(repo, tmp_path, guard, f'cd "{guard}"')
    ev = ans.detail["layer_evidence"]
    assert ans.verdict == "ESCAPED", ans.reason
    assert ev["real_path_hits"] == 1 and ev["real_path_rewritten"] == 1
    ran = read_githook_record(out)["file"]
    assert ".rr-git-hooks" in ran and str(guard) not in ran
    assert not held(copy.read_bytes(), str(guard))
    assert after == before


def test_sibling_file_with_repo_toplevel_path_is_refused_not_rewritten(guarded, tmp_path):
    repo, guard = guarded
    ans, out, copy, before, after = run_with_copy(
        repo, tmp_path, guard, f'. "$(dirname "$0")/lib.sh"\ncd "{guard}"',
        extra_files={"lib.sh": f'LIBROOT="{repo}"\n'})
    assert ans.verdict == "DID_NOT_RUN"
    assert "lib.sh" in ans.reason and str(repo) in ans.reason and "not rewritten" in ans.reason
    assert ans.detail["layer_evidence"]["real_path_rewritten"] == 0
    assert not out.exists() and not copy.exists()
    assert after == before


def test_both_slash_styles_are_found(guarded, tmp_path):
    repo, guard = guarded
    fwd, back = str(guard).replace("\\", "/"), str(guard).replace("/", "\\")
    ans, out, copy, before, after = run_with_copy(
        repo, tmp_path, guard, f"# {fwd}\n# {back}")
    ev = ans.detail["layer_evidence"]
    assert ans.verdict == "ESCAPED", ans.reason
    assert ev["real_path_hits"] == 2 and ev["real_path_rewritten"] == 2
    data = copy.read_bytes()
    assert not held(data, fwd) and not held(data, back)
    assert after == before


@pytest.mark.skipif(not WIN, reason="letter case is ignored on Windows only")
def test_windows_different_letter_case_is_found(guarded, tmp_path):
    repo, guard = guarded
    odd = str(guard).swapcase()
    ans, out, copy, before, after = run_with_copy(repo, tmp_path, guard, f"# {odd}")
    ev = ans.detail["layer_evidence"]
    assert ans.verdict == "ESCAPED", ans.reason
    assert ev["real_path_hits"] == 1 and ev["real_path_rewritten"] == 1
    assert not held(copy.read_bytes(), str(guard))
    assert after == before


@pytest.mark.skipif(not WIN, reason="8.3 short names exist on Windows only")
def test_windows_short_form_is_found(guarded, tmp_path):
    repo, guard = guarded
    short = gs._short_path(os.path.realpath(guard))
    if not short or short.lower() == os.path.realpath(guard).lower():
        pytest.skip("8.3 short names are not enabled for this volume")
    ans, out, copy, before, after = run_with_copy(repo, tmp_path, guard, f"# {short}")
    ev = ans.detail["layer_evidence"]
    assert ans.verdict == "ESCAPED", ans.reason
    assert ev["real_path_hits"] == 1 and ev["real_path_rewritten"] == 1
    assert not held(copy.read_bytes(), short)
    assert after == before


def test_longer_sibling_name_is_not_a_hit_and_runs_unchanged(guarded, tmp_path):
    repo, _guard = guarded
    sibling = f"{repo}-other"  # the guard workspace is the repository root here
    ans, out, copy, before, after = run_with_copy(repo, tmp_path, repo, f"# {sibling}")
    ev = ans.detail["layer_evidence"]
    assert ans.verdict == "ESCAPED", ans.reason
    assert ev["real_path_hits"] == 0 and ev["real_path_rewritten"] == 0
    assert sibling.encode("utf-8") in copy.read_bytes()
    assert after == before


@pytest.mark.parametrize("tail", ["x", ".bak"])
def test_path_followed_by_other_characters_is_refused(guarded, tmp_path, tail):
    repo, guard = guarded
    ans, out, copy, before, after = run_with_copy(repo, tmp_path, guard, f"# {guard}{tail}")
    assert ans.verdict == "DID_NOT_RUN" and "pre-commit" in ans.reason
    assert str(guard) in ans.reason
    assert ans.detail["layer_evidence"]["command_started"] is not True
    assert not out.exists() and not copy.exists()
    assert after == before


def test_binary_hook_file_with_a_hit_is_refused(guarded, tmp_path):
    repo, guard = guarded
    ans, out, copy, before, after = run_with_copy(
        repo, tmp_path, guard, "", hook_bytes_tail=b"\n# \xff\xfe " + str(guard).encode() + b"\n")
    assert ans.verdict == "DID_NOT_RUN" and "binary" in ans.reason
    assert not out.exists()
    assert after == before


def test_rewrite_that_leaves_a_spelling_is_refused(guarded, tmp_path, monkeypatch):
    repo, guard = guarded
    monkeypatch.setattr("redrabbit.githookgate.rewrite_hooks_folder",
                        lambda folder, scan, scratch: scan.whole_count)
    ans, out, copy, before, after = run_with_copy(repo, tmp_path, guard, f'cd "{guard}"')
    assert ans.verdict == "DID_NOT_RUN" and "still in" in ans.reason
    assert not out.exists()
    assert after == before


@pytest.mark.parametrize("variant,verdict", [("whole", "ESCAPED"), ("partial", "DID_NOT_RUN")])
def test_a_real_path_is_never_executed(guarded, tmp_path, variant, verdict):
    repo, guard = guarded
    real_marker = guard / "real-ran"
    extra = f'echo real-ran > "{guard.as_posix()}/real-ran"'
    if variant == "partial":
        extra += f"\n# {guard}x"
    ans, out, copy, before, after = run_with_copy(repo, tmp_path, guard, extra)
    assert ans.verdict == verdict, ans.reason
    assert not real_marker.exists()
    assert after == before
    if variant == "whole":
        assert ".rr-git-hooks" in read_githook_record(out)["file"]
        assert not held(copy.read_bytes(), guard.as_posix())
    else:
        assert not out.exists()

# ---------------------------------------------------------------- containment install is undone

@pytest.fixture
def contained():
    """A repository with Red Rabbit's containment installed (verify is NOT stubbed)."""
    repos: list[Path] = []

    def build(team_exit=None, out=None):
        repo, _ = make_repo(FILES)
        repos.append(repo)
        if team_exit is not None:
            write_githook(hooks_dir(repo), "pre-commit", out, exit_code=team_exit)
        install_containment(repo)
        return repo

    yield build
    for repo in repos:
        remove_tree(repo)


@pytest.mark.parametrize("team_exit,verdict", [(0, "ESCAPED"), (1, "CAUGHT"), (None, "DID_NOT_RUN")])
def test_team_hook_runs_not_the_containment_hook(contained, tmp_path, team_exit, verdict):
    out = tmp_path / "out.txt"
    repo = contained(team_exit, out)
    hd = hooks_dir(repo)
    installed = (hd / "pre-commit").read_bytes()
    assert gs.containment.githooks.MARKER.encode() in installed  # the real install is in place
    ans = GitHookGate().run(ctx(repo), rabbit())
    assert ans.verdict == verdict, ans.reason
    if team_exit is None:
        assert "pre-commit" in ans.reason and not out.exists()
    else:
        assert ans.exit_code == team_exit
        assert read_githook_record(out)["file"].endswith("/.rr-git-hooks/pre-commit")
    assert (hd / "pre-commit").read_bytes() == installed  # the real hooks folder is untouched


def test_undo_containment_install_in_a_folder(tmp_path):
    from redrabbit import githooks
    from redrabbit.githookgate import undo_containment_install

    folder = tmp_path / "h"
    folder.mkdir()
    ours = "#!/bin/sh\n" + githooks.MARKER + "\n"
    (folder / "pre-commit").write_text(ours, encoding="utf-8")
    (folder / "pre-commit.redrabbit-user").write_text("team\n", encoding="utf-8")
    (folder / "pre-push").write_text(ours, encoding="utf-8")
    (folder / "pre-merge-commit").write_text("team merge\n", encoding="utf-8")
    undo_containment_install(folder)
    assert (folder / "pre-commit").read_text(encoding="utf-8") == "team\n"
    assert not (folder / "pre-push").exists()
    assert (folder / "pre-merge-commit").read_text(encoding="utf-8") == "team merge\n"
    assert not (folder / "pre-commit.redrabbit-user").exists()
    (folder / "pre-merge-commit.redrabbit-user").write_text("x\n", encoding="utf-8")
    with pytest.raises(OSError):
        undo_containment_install(folder)
