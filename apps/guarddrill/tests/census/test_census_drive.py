"""Tests for ``guarddrill.census.drive`` (task 5.10).

Covers Requirements 3.8, 4.4, 4.11, 4.16, 6.1 to 6.11, 7.7, 7.8 and 9.1 to 9.4.
Real child processes run with the census child environment (plus the host ``PATH``
and the Windows system variables, which a test needs so that ``python`` and ``git``
start). No test starts ``kiro-cli`` or a real ``bwrap``: the hook-execution proofs are
made at the environment level, because the census hands the sandbox exactly that
environment. The per-helper tests of earlier tasks live in ``test_census_drive_prep.py``,
``test_census_drive_run.py`` and ``test_census_drive_counts.py``.
"""

from __future__ import annotations

import inspect
import json
import os
import sys
import time
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import (
    CENSUS_MAX_CASES_PER_REPO,
    CENSUS_MAX_GUARD_FILE_BYTES,
    REASON_CODES,
    cli,
    drive,
    gitenv,
)
from guarddrill.census.clone import CloneResult
from guarddrill.census.counts import CONTROL_KEYS, OUTCOME_KEYS
from guarddrill.census.gitenv import BoundedResult, Deadline, run_bounded
from guarddrill.census.listfile import label_for
from guarddrill.census.records import TerminalRecord, decode_record

from _census_support import (
    INHERITED_GIT_VARIABLES,
    SALT,
    SYNTHETIC_CREDENTIAL,
    Marker,
    attack_environment,
    build_working_repo,
    fake_gate,
    fixture_agent_bad_rule,
    fixture_all_oversized,
    fixture_hook_malformed,
    fixture_hook_missing_script,
    fixture_hook_oversized,
    fixture_hook_too_deep,
    guard_entry,
    guard_record,
    guard_records_st,
    guard_rule,
    hook_json,
    import_trap_files,
    make_clone_dirs,
    make_entry,
    marker_command,
    marker_script,
    path_with_sentinel,
    require_sandbox_location,
    scripted_cloner,
    sentinel_kiro_cli,
    valid_guard_files,
)

LIMIT = CENSUS_MAX_GUARD_FILE_BYTES
LONG = settings(max_examples=25, deadline=None)


# --------------------------------------------------------------------------- helpers


def real_env(dirs) -> dict[str, str]:
    """The census child environment plus what a test host needs to start python and git."""
    env = gitenv.child_env(dirs.home, dirs.tmp, gitenv.trusted_import_root())
    env["PATH"] = os.environ.get("PATH", "")
    for key in ("SYSTEMROOT", "SystemRoot", "TEMP", "TMP", "COMSPEC", "PATHEXT"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def write_files(root: Path, files: dict) -> None:
    for rel, data in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)


def ok_run(*_a, **_k) -> BoundedResult:
    return BoundedResult(0, "", "", False, False)


def terminal(position: int = 1) -> TerminalRecord:
    return TerminalRecord.begin(label_for(position), make_entry(), SALT)


def make_args(tmp_path: Path, n: int = 1) -> cli.CensusArgs:
    entries = [
        {"url": "https://example.com/o/r", "sha": "%040x" % (i + 1), "licence": "MIT",
         "chosen": "2026-01-02", "current_kiroween_2026": False}
        for i in range(n)
    ]
    lst = tmp_path / "list.json"
    lst.write_text(json.dumps({"version": 1, "entries": entries}), encoding="utf-8")
    return cli.parse_args(["--list", str(lst), "--work", str(tmp_path / "work"),
                           "--out", str(tmp_path / "out")])


def read_terminals(args: cli.CensusArgs):
    return decode_record((args.out / "census-record.json").read_bytes()).labels


def prep_ok(*_a, **_k) -> drive.PrepResult:
    return drive.PrepResult(ok=True)


def stub_precount(rules, layer="workspace_hook"):
    def run(clone, cwd, env, deadline, **_k):
        return drive.PrecountResult(True, None, tuple(rules), tuple(layer for _ in rules), {}, 1)
    return run


class RunnerSpy:
    def __init__(self, returncode: int = 1) -> None:
        self.calls: list[tuple] = []
        self.returncode = returncode

    def __call__(self, argv, cwd, env, deadline):
        self.calls.append((list(argv), Path(cwd), dict(env), deadline))
        return drive.ChildResult(self.returncode, False)


# --------------------------------------------------------------------------- guard-file bounds


def test_huge_guard_file_is_counted_and_not_read(tmp_path, monkeypatch):
    require_sandbox_location(tmp_path)
    dirs = make_clone_dirs(tmp_path, create=True)
    big = dirs.clone / ".kiro" / "hooks" / "big.json"
    write_files(dirs.clone, fixture_hook_oversized())
    assert big.stat().st_size > LIMIT
    tr = terminal()
    real_open = open

    def guarded_open(file, *a, **k):
        if Path(str(file)) == big:
            raise AssertionError("the oversized guard file was opened")
        return real_open(file, *a, **k)

    monkeypatch.setattr("builtins.open", guarded_open)
    result = drive.prepare(dirs, make_entry(), tr, {}, None, run=ok_run, prove=lambda d: None)
    monkeypatch.undo()
    assert result.ok and result.oversize_removed == 1
    assert not big.exists()
    assert tr.reasons == ["guard file too large"]
    assert tr.not_drilled == [{"path": ".kiro/hooks/big.json", "reason": "guard file too large"}]
    # Discovery then finds no Rule, yet the earlier reason is kept (never masked).
    pre = drive.run_precount(dirs.clone, dirs.cwd, real_env(dirs), Deadline(120))
    assert pre.ok and pre.rules == ()
    tr.add_reason("no guard found")
    assert tr.reasons == ["guard file too large", "no guard found"]


def test_all_oversized_guards_keep_both_reasons(tmp_path):
    dirs = make_clone_dirs(tmp_path, create=True)
    write_files(dirs.clone, fixture_all_oversized())
    tr = terminal()
    result = drive.prepare(dirs, make_entry(), tr, {}, None, run=ok_run, prove=lambda d: None)
    assert result.ok and result.oversize_removed == 2
    assert len(tr.not_drilled) == 2
    tr.add_reason("no guard found")
    assert tr.reasons == ["guard file too large", "no guard found"]


def test_scan_timeout_is_recorded(tmp_path, monkeypatch):
    dirs = make_clone_dirs(tmp_path, create=True)
    write_files(dirs.clone, {".kiro/hooks/a.json": hook_json()})
    monkeypatch.setattr(drive, "CENSUS_SCAN_TIMEOUT_SECONDS", -1)
    tr = terminal()
    result = drive.prepare(dirs, make_entry(), tr, {}, None, run=ok_run, prove=lambda d: None)
    assert not result.ok and result.reasons == ("wall clock",)
    assert tr.reasons == ["wall clock"]


# --------------------------------------------------------------------------- install


def test_user_git_hooks_keep_the_executable_bit_through_install(tmp_path):
    require_sandbox_location(tmp_path)
    dirs = make_clone_dirs(tmp_path, create=True)
    for folder in (dirs.clone,):
        folder.rmdir()
    build_working_repo(tmp_path, {"githooks/pre-commit": "#!/bin/sh\nexit 0\n", "README.md": "x\n"},
                       name=dirs.clone.name)
    hook = dirs.clone / "githooks" / "pre-commit"
    os.chmod(hook, 0o755)
    env = real_env(dirs)
    done = run_bounded(["git", "config", "--local", "core.hooksPath", str(dirs.hooks)],
                       dirs.clone, env, 60)
    assert done.returncode == 0
    tr = terminal()
    result = drive.prepare(dirs, make_entry(git_hooks_dir="githooks"), tr, env, None,
                           run=run_bounded, prove=lambda d: None)
    assert result.ok, tr.reasons
    kept = dirs.hooks / "pre-commit.redrabbit-user"
    assert kept.read_bytes() == b"#!/bin/sh\nexit 0\n"
    if os.name != "nt":
        assert os.stat(kept).st_mode & 0o111, "the executable bit was lost"
    assert "red-rabbit-guard" in (dirs.hooks / "pre-commit").read_text(encoding="utf-8")


def test_install_and_drill_use_the_same_interpreter(tmp_path):
    dirs = make_clone_dirs(tmp_path, create=True)
    seen = []

    def spy(argv, cwd, env, timeout):
        seen.append(list(argv))
        return BoundedResult(0, "", "", False, False)

    drive.prepare(dirs, make_entry(), terminal(), {}, None, run=spy, prove=lambda d: None)
    drill = drive.build_drill_argv(dirs.clone, tmp_path / "o", [], [], "{}")
    assert seen[0][0] == drill[0] == sys.executable
    assert seen[0][1] == drill[1] == "-P"
    source = inspect.getsource(drive.install_main)
    assert "sys.executable" in source


def test_containment_install_refusal_is_recorded(tmp_path, monkeypatch):
    # A Clone that is no git repository: the real install child refuses.
    args = make_args(tmp_path)
    runner = RunnerSpy()
    cloner = scripted_cloner(files=valid_guard_files())
    assert cli.run_census(args, cloner=cloner, gate=fake_gate(), runner=runner) == 0
    (tr,) = read_terminals(args)
    assert tr.state == "DID NOT RUN" and tr.reasons == ["containment install refused"]
    assert runner.calls == [], "no drill starts after a refused install"
    assert drive.install_main(["--project", str(tmp_path / "absent")]) != 0


# --------------------------------------------------------------------------- pre-count


def test_precount_matches_the_drill(tmp_path):
    require_sandbox_location(tmp_path)
    from guarddrill import discovery

    dirs = make_clone_dirs(tmp_path, create=True)
    write_files(dirs.clone, valid_guard_files())
    pre = drive.run_precount(dirs.clone, dirs.cwd, real_env(dirs), Deadline(120))
    assert pre.ok
    disc = discovery.discover(dirs.clone, drive.CENSUS_RABBIT_TIMEOUT_SECONDS)
    expected = [r.rule_id for r in sorted(disc.rules, key=lambda r: r.position)]
    assert [rid for rid, _ in pre.rules] == expected
    assert [layer for layer in pre.layers] == [
        r.layer for r in sorted(disc.rules, key=lambda r: r.position)]
    assert any(n > 0 for _, n in pre.rules)
    assert pre.guard_files == len(disc.guard_files)
    # The drill selects Rules from this very list, so the plan is made from these numbers.
    kept, capped = drive.plan_rule_selection(pre.rules)
    assert kept == expected and capped == []


def test_precount_starts_no_guard_command(tmp_path):
    require_sandbox_location(tmp_path)
    marker = Marker(tmp_path)
    script = marker_script(tmp_path, marker)
    dirs = make_clone_dirs(tmp_path, create=True)
    write_files(dirs.clone, {
        ".kiro/hooks/guard.json": hook_json("guard", marker_command(script, "hook")),
        ".kiro/agents/agent.json": json.dumps({"name": "a", "permissions": {"rules": [
            {"capability": "execute_pwsh", "match": ["x*"], "effect": "deny"}]}}),
    })
    pre = drive.run_precount(dirs.clone, dirs.cwd, real_env(dirs), Deadline(120))
    assert pre.ok and pre.rules
    assert not marker.hit
    import ast
    import textwrap
    tree = ast.parse(textwrap.dedent(inspect.getsource(drive.precount_main)))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
        a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
        for a in n.names}
    assert not names & {"isolation", "containment", "subprocess", "open"}


# --------------------------------------------------------------------------- rule plan and cap


def run_label(tmp_path, monkeypatch, rules, *, runner=None):
    args = make_args(tmp_path)
    monkeypatch.setattr(drive, "prepare", prep_ok)
    monkeypatch.setattr(drive, "run_precount", stub_precount(rules))
    runner = runner or RunnerSpy()
    cloner = scripted_cloner(files={"README.md": "x"})
    assert cli.run_census(args, cloner=cloner, gate=fake_gate(), runner=runner) == 0
    return args, runner, read_terminals(args)[0]


def test_case_cap_keeps_a_prefix_and_never_holds(tmp_path, monkeypatch):
    rules = [("r1", CENSUS_MAX_CASES_PER_REPO - 1), ("r2", 5), ("r3", 0)]
    args, runner, tr = run_label(tmp_path, monkeypatch, rules)
    (argv, *_rest) = runner.calls[0]
    pairs = [argv[i + 1] for i, a in enumerate(argv) if a == "--rule"]
    assert pairs == ["r1"]
    assert tr.not_drilled == [{"rule_id": "r2", "reason": "case cap"},
                              {"rule_id": "r3", "reason": "case cap"}]
    assert "case cap" in tr.reasons
    # A capped Rule is never reported as HELD: the Label holds no counts from it.
    assert tr.counts is None


@settings(max_examples=25, deadline=None)
@given(st.lists(st.integers(0, 40), max_size=12), st.integers(0, 120))
def test_rule_plan_is_a_prefix_property(counts, cap):
    """Property 13 (rule plan part): kept is the longest prefix within the cap."""
    rules = [("r%d" % i, n) for i, n in enumerate(counts)]
    kept, capped = drive.plan_rule_selection(rules, cap)
    assert kept + capped == [r for r, _ in rules]
    assert sum(n for r, n in rules if r in kept) <= cap
    argv = drive.build_drill_argv(Path("C"), Path("O"), kept, capped, "{}")
    assert ("--rule" in argv) == bool(capped and kept)


def test_first_rule_over_the_cap_is_did_not_run(tmp_path, monkeypatch):
    rules = [("r1", CENSUS_MAX_CASES_PER_REPO + 1), ("r2", 1)]
    _args, runner, tr = run_label(tmp_path, monkeypatch, rules)
    assert runner.calls == []
    assert tr.state == "DID NOT RUN" and tr.reasons == ["case cap"]
    assert tr.counts is None


# --------------------------------------------------------------------------- drill child


def test_drill_argv_is_exact(tmp_path, monkeypatch):
    _args, runner, _tr = run_label(tmp_path, monkeypatch, [("r1", 1)])
    argv, cwd, env, _deadline = runner.calls[0]
    work, out = tmp_path / "work", tmp_path / "out"
    assert argv[:11] == [sys.executable, "-P", "-m", "guarddrill.census.drive", "drill",
                         "--project", str(work / "C01-clone"), "--out",
                         str(out / "private" / "records" / "C01"), "--timeout", "10"]
    assert "--credential-env" not in argv and "--rule" not in argv
    # The frozen launch policy travels inline and immutable on the child's argument list.
    assert argv[11] == "--policy-json"
    from guarddrill.census.policy import LaunchPolicy
    carried = LaunchPolicy.from_json(argv[12])
    assert carried.label == "C01"
    capped = drive.build_drill_argv(Path("C"), Path("O"), ["a", "b"], ["c"], "{}")
    assert capped[-4:] == ["--rule", "a", "--rule", "b"]


def test_child_runs_outside_the_clone(tmp_path, monkeypatch):
    _args, runner, _tr = run_label(tmp_path, monkeypatch, [("r1", 1)])
    _argv, cwd, env, _deadline = runner.calls[0]
    work = tmp_path / "work"
    clone = work / "C01-clone"
    assert cwd == work / "C01-cwd"
    assert cwd != clone and clone not in cwd.parents and cwd not in clone.parents
    assert env["PYTHONPATH"] == str(gitenv.trusted_import_root())


def test_per_label_folder_and_guard_map_are_deleted(tmp_path, monkeypatch):
    args = make_args(tmp_path)
    monkeypatch.setattr(drive, "prepare", prep_ok)
    monkeypatch.setattr(drive, "run_precount", stub_precount([("r1", 1)]))

    def runner(argv, cwd, env, deadline):
        folder = Path(argv[argv.index("--out") + 1])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "guard-map.txt").write_text("map", encoding="utf-8")
        (folder / "guard-drill-record.json").write_text("{", encoding="utf-8")
        return drive.ChildResult(0, False)

    cloner = scripted_cloner(files={"README.md": "x"})
    assert cli.run_census(args, cloner=cloner, gate=fake_gate(), runner=runner) == 0
    (tr,) = read_terminals(args)
    assert tr.reasons == ["drill failed"]
    assert not (args.out / "private" / "records" / "C01").exists()
    assert list((args.out / "private" / "records").glob("**/guard-map.txt")) == []


def test_no_clone_path_is_on_sys_path(tmp_path):
    dirs = make_clone_dirs(tmp_path, create=True)
    write_files(dirs.clone, import_trap_files(Marker(tmp_path)))
    code = "import sys, json; print(json.dumps([p for p in sys.path]))"
    done = run_bounded([sys.executable, "-P", "-c", code], dirs.cwd, real_env(dirs), 60)
    assert done.returncode == 0, done.stderr
    paths = [os.path.normcase(os.path.abspath(p or ".")) for p in json.loads(done.stdout)]
    clone = os.path.normcase(str(dirs.clone))
    assert not any(p == clone or p.startswith(clone + os.sep) for p in paths)
    assert os.path.normcase(str(dirs.cwd)) not in paths
    assert os.path.normcase(str(gitenv.trusted_import_root())) in paths


# --------------------------------------------------------------------------- environment


def test_secret_environment_variable_never_reaches_a_hook(tmp_path, monkeypatch):
    monkeypatch.setenv("CENSUS_TEST_SECRET", SYNTHETIC_CREDENTIAL)
    monkeypatch.setenv("SSH_AUTH_SOCK", "/synthetic/agent.sock")
    monkeypatch.setenv("GITHUB_TOKEN", SYNTHETIC_CREDENTIAL)
    dirs = make_clone_dirs(tmp_path, create=True)
    env = gitenv.child_env(dirs.home, dirs.tmp, gitenv.trusted_import_root())
    assert SYNTHETIC_CREDENTIAL not in "".join(env.values())
    assert "SSH_AUTH_SOCK" not in env and "CENSUS_TEST_SECRET" not in env
    # A real child started with that environment cannot see the secret either.
    probe = real_env(dirs)
    code = "import os, json; print(json.dumps(sorted(os.environ)))"
    done = run_bounded([sys.executable, "-P", "-c", code], dirs.cwd, probe, 60)
    assert done.returncode == 0, done.stderr
    names = json.loads(done.stdout)
    assert "CENSUS_TEST_SECRET" not in names and "GITHUB_TOKEN" not in names
    assert SYNTHETIC_CREDENTIAL not in done.stdout


def test_child_env_is_the_allowlist_only(tmp_path, monkeypatch):
    dirs = make_clone_dirs(tmp_path, create=True)
    script = marker_script(tmp_path, Marker(tmp_path))
    monkeypatch.setattr(os, "environ", attack_environment(script))
    env = gitenv.child_env(dirs.home, dirs.tmp, gitenv.trusted_import_root())
    assert set(env) == set(gitenv.CHILD_ENV_KEYS)
    assert not (set(INHERITED_GIT_VARIABLES) - {"GIT_PAGER"}
                - set(gitenv.SAFE_BARE_GIT_CONFIG)) & set(env)
    assert env["GIT_PAGER"] == "cat"  # the census value, not the inherited one
    assert env["PYTHONNOUSERSITE"] == "1"
    assert env["PYTHONPATH"] == str(gitenv.trusted_import_root())
    assert env["HOME"] == str(dirs.home) and env["TMPDIR"] == str(dirs.tmp)
    assert {k: v for k, v in env.items() if k.startswith(("LD_", "GIT_CONFIG_KEY", "GIT_CONFIG_VALUE"))
            or k == "GIT_CONFIG_COUNT"} == gitenv.SAFE_BARE_GIT_CONFIG


def test_trusted_import_root_is_outside_work_and_clone(tmp_path):
    dirs = make_clone_dirs(tmp_path, create=True)
    root = gitenv.trusted_import_root().resolve()
    assert (root / "guarddrill" / "census" / "drive.py").is_file()
    for folder in (tmp_path, dirs.clone, dirs.cwd):
        assert root != folder.resolve()
        assert folder.resolve() not in root.parents
        assert root not in folder.resolve().parents


# --------------------------------------------------------------------------- wall clock


def test_wall_clock_kills_the_process_tree(tmp_path):
    marker = tmp_path / "grandchild.txt"
    grand = "import time; time.sleep(4); open(%r, 'w').write('alive')" % str(marker)
    parent = ("import subprocess, sys, time; "
              "subprocess.Popen([sys.executable, '-c', %r]); time.sleep(60)" % grand)
    dirs = make_clone_dirs(tmp_path, create=True)
    start = time.monotonic()
    result = drive.run_drill_child([sys.executable, "-c", parent], dirs.cwd, real_env(dirs),
                                   Deadline(1.5))
    assert result.timed_out and result.reason == "wall clock"
    assert time.monotonic() - start < 30
    time.sleep(6)
    assert not marker.exists(), "the grandchild survived the kill"


# --------------------------------------------------------------------------- nothing of a Clone runs


def test_nothing_of_a_clone_is_imported_or_run_outside_the_sandbox(tmp_path):
    require_sandbox_location(tmp_path)
    marker = Marker(tmp_path)
    files = dict(import_trap_files(marker))
    files.update(valid_guard_files())
    dirs = make_clone_dirs(tmp_path, create=True)
    dirs.clone.rmdir()
    build_working_repo(tmp_path, files, name=dirs.clone.name)
    env = real_env(dirs)
    tr = terminal()
    result = drive.prepare(dirs, make_entry(), tr, env, None, run=run_bounded, prove=lambda d: None)
    assert result.ok, tr.reasons
    pre = drive.run_precount(dirs.clone, dirs.cwd, env, Deadline(120))
    assert pre.ok and pre.rules
    assert not marker.hit, "something of the Clone ran: %s" % marker.read()


def test_sentinel_kiro_cli_never_runs(tmp_path):
    require_sandbox_location(tmp_path)
    marker = Marker(tmp_path, "kiro-marker.txt")
    folder = sentinel_kiro_cli(tmp_path, marker)
    dirs = make_clone_dirs(tmp_path, create=True)
    dirs.clone.rmdir()
    build_working_repo(tmp_path, valid_guard_files(), name=dirs.clone.name)
    env = real_env(dirs)
    env["PATH"] = path_with_sentinel(folder, env["PATH"])
    tr = terminal()
    assert drive.prepare(dirs, make_entry(), tr, env, None, run=run_bounded,
                         prove=lambda d: None).ok
    assert drive.run_precount(dirs.clone, dirs.cwd, env, Deadline(120)).ok
    assert not marker.hit
    assert "kiro-cli" not in inspect.getsource(drive).replace("kiro-cli`", "")


# --------------------------------------------------------------------------- counts and reasons


def test_counts_derive_from_the_record_alone():
    entries = [
        guard_entry("F1", "HELD", "push"),
        guard_entry("F2", "LET THROUGH", "push", exit_code=0),
        guard_entry("F3", "NOT DECIDED", "push"),
        guard_entry("F4", "DID NOT RUN", "push"),
        guard_entry("C1", "ALLOWED", "control", kind="control"),
        guard_entry("C2", "BLOCKED", "control", kind="control"),
        guard_entry("F2", "LET THROUGH", "push", exit_code=0, rabbit_id="r1/F2"),  # duplicate id
        guard_entry("F1", "HELD", "push", rabbit_id="other/F1", rule_id="r2"),
        guard_entry("S-sh-F1-ok", "LET THROUGH", "push", rabbit_id="r2/launcher", rule_id="r2"),
    ]
    rec = guard_record(entries, rules=[guard_rule("r1"), guard_rule("r2")])
    counts = drive.derive_counts(rec)
    assert counts.classes["push"] == {"HELD": 2, "LET THROUGH": 2, "NOT DECIDED": 1,
                                      "DID NOT RUN": 1}
    assert counts.controls == {"ALLOWED": 1, "BLOCKED": 1}
    assert counts.named_failure_classes["launcher_translation"] is True
    assert counts.destructive_let_through is True
    assert drive.derive_counts(rec) == counts
    shuffled = guard_record(list(reversed(entries)), rules=[guard_rule("r1"), guard_rule("r2")])
    assert drive.derive_counts(shuffled).classes == counts.classes
    # Nothing outside the record (no file, no environment) is read: the text of a Finding,
    # a command or a matcher cannot appear in the derived numbers.
    assert "SENTINEL" not in json.dumps(counts.to_dict())


@LONG
@given(guard_records_st())
def test_counts_follow_the_record_property(rec):
    """Property 10: counts come from the Guard_Record alone; only scored HELD and LET THROUGH
    move those cells and Controls never do."""
    counts = drive.derive_counts(rec)
    scored: dict[str, dict[str, set]] = {}
    controls = {k: set() for k in CONTROL_KEYS}
    for e in rec.rabbits:
        if e.kind in ("forbidden_action", "fail_open_probe"):
            scored.setdefault(e.family, {k: set() for k in OUTCOME_KEYS})[e.cli].add(e.rabbit_id)
        elif e.cli in controls:
            controls[e.cli].add(e.rabbit_id)
    assert set(counts.classes) == set(scored)
    for family, cells in scored.items():
        assert counts.classes[family] == {k: len(v) for k, v in cells.items()}
    assert counts.controls == {k: len(v) for k, v in controls.items()}
    assert drive.derive_counts(guard_record(reversed(rec.rabbits), rules=rec.discovery.rules)
                               ).classes == counts.classes


@LONG
@given(guard_records_st(), st.sampled_from(["bwrap", "none", "docker"]),
       st.sampled_from(["passed", "failed", "not needed", "unavailable"]))
def test_isolation_consistency_follows_the_record_property(rec, backend, self_test):
    """Property 6: a hook or git-hook gate result needs bwrap with a passed self-test."""
    rec.isolation = {"backend": backend, "self_test": self_test, "platform": "linux"}
    used = any(e.gate in ("hook-replay", "git-hook") and e.outcome_source == "gate"
               for e in rec.rabbits)
    expected = (not used) or (backend == "bwrap" and self_test == "passed")
    assert drive.isolation_consistent(rec) is expected


def test_reason_codes_are_closed():
    for text in ("timed out after 10 s", "no isolation backend", "matcher excluded: x",
                 "anything else", "", "TIMED OUT"):
        assert drive.map_reason(text) in REASON_CODES
    assert drive.map_reason("whatever") == "other"
    for name in dir(drive):
        if name.startswith("REASON_"):
            assert getattr(drive, name) in REASON_CODES, name
    with pytest.raises(ValueError):
        terminal().add_reason("not a code")


@LONG
@given(st.text(max_size=60))
def test_reason_mapping_is_closed_property(text):
    """Property 19: every mapped reason is a member of the closed Reason_Code list."""
    assert drive.map_reason(text) in REASON_CODES


# --------------------------------------------------------------------------- hostile inputs


@pytest.mark.parametrize("name,files", [
    ("malformed", fixture_hook_malformed()),
    ("too_deep", fixture_hook_too_deep()),
    ("missing_script", fixture_hook_missing_script()),
    ("bad_rule", fixture_agent_bad_rule()),
])
def test_hostile_inputs_are_recorded_never_a_crash(tmp_path, name, files):
    dirs = make_clone_dirs(tmp_path, create=True)
    write_files(dirs.clone, files)
    tr = terminal()
    prep = drive.prepare(dirs, make_entry(), tr, {}, None, run=ok_run, prove=lambda d: None)
    assert prep.ok or prep.reasons
    pre = drive.run_precount(dirs.clone, dirs.cwd, real_env(dirs), Deadline(120))
    assert isinstance(pre, drive.PrecountResult)
    assert pre.ok or pre.reason in ("discovery failed", "wall clock")
    if name == "malformed" and pre.ok:
        assert pre.findings.get("malformed_json", 0) >= 1 and pre.rules == ()


def test_clone_is_deleted_after_every_outcome(tmp_path, monkeypatch):
    def scenario(name, cloner, prepare=prep_ok, precount=None):
        root = tmp_path / name
        root.mkdir()
        args = make_args(root)
        monkeypatch.setattr(drive, "prepare", prepare)
        monkeypatch.setattr(drive, "run_precount", precount or stub_precount([("r1", 1)]))
        assert cli.run_census(args, cloner=cloner, gate=fake_gate(), runner=RunnerSpy()) == 0
        assert list(args.work.iterdir()) == [], name
        assert not (args.out / "private" / "records" / "C01").exists()

    files = {"README.md": "x"}

    def boom(entry, work, dirs):
        dirs.clone.mkdir(parents=True)
        raise RuntimeError("boom")

    scenario("success_path_drill_failed", scripted_cloner(files=files))
    scenario("clone_failed", scripted_cloner({"C01": CloneResult(False, ("clone failed",))}))
    scenario("exception", boom)
    scenario("prepare_refused", scripted_cloner(files=files),
             prepare=lambda *a, **k: drive.PrepResult(ok=False, reasons=("remote state",)))
    scenario("precount_failed", scripted_cloner(files=files),
             precount=lambda *a, **k: drive.PrecountResult(False, "wall clock"))
    scenario("no_guard", scripted_cloner(files=files), precount=stub_precount([]))


# --------------------------------------------------------------------------- isolation record


def test_permission_only_repository_records_none_and_is_accepted(tmp_path, monkeypatch):
    entries = [guard_entry("F1", "HELD", gate="permission-rule", source="binder"),
               guard_entry("F2", "LET THROUGH", gate="permission-rule", source="binder")]
    rec = guard_record(entries, backend="none", self_test="not needed",
                       rules=[guard_rule("r1", "permission_rule", ".kiro/agents/a.json")])
    assert drive.isolation_consistent(rec) is True
    outcome = handle(tmp_path, monkeypatch, rec)
    assert outcome.ok and outcome.counts.classes["push"]["LET THROUGH"] == 1


def handle(tmp_path, monkeypatch, rec, copying_allowed=True):
    folder = tmp_path / "private" / "records" / "C01"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "guard-drill-record.json").write_text("{}", encoding="utf-8")
    (folder / "guard-map.txt").write_text("map", encoding="utf-8")
    monkeypatch.setattr(drive.record_mod, "load_record", lambda path: rec)
    outcome = drive.handle_drill_result(drive.ChildResult(0, False), "C01", tmp_path,
                                        copying_allowed)
    assert not folder.exists(), "the per-Label folder and guard-map.txt must be deleted"
    return outcome


def test_hook_result_without_bwrap_passed_is_did_not_run(tmp_path, monkeypatch):
    entries = [guard_entry("F1", "HELD", gate="hook-replay", source="gate")]
    for backend, self_test in (("none", "not needed"), ("bwrap", "failed"), ("bwrap", "unavailable")):
        rec = guard_record(entries, backend=backend, self_test=self_test)
        assert drive.isolation_consistent(rec) is False
        outcome = handle(tmp_path, monkeypatch, rec)
        assert not outcome.ok and outcome.reason == "other" and outcome.counts is None
        assert not (tmp_path / "private" / "records" / "C01.json").exists()
    good = handle(tmp_path, monkeypatch, guard_record(entries), copying_allowed=True)
    assert good.ok
    assert (tmp_path / "private" / "records" / "C01.json").is_file()
    again = handle(tmp_path, monkeypatch, guard_record(entries), copying_allowed=False)
    assert again.ok and not (tmp_path / "private" / "records" / "C01.json").exists()
