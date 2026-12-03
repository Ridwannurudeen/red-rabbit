"""Tests for ``redrabbit.hardener.cli`` (task 5.3) and the Engine edit of ``__main__`` (task 5.2).

Validates: Requirements 1.1 to 1.15, 2.10, 3.1, 3.4 to 3.7, 4.1, 8.1, 15.4, 15.7, 17.3.

Input faults are tested on a small real repository with a real drill record file. No test starts kiro-cli: a
fault test reaches no step that starts anything, and the run tests replace ``pipeline.run``, the boundary and
the breeder by doubles (``tripwire``) or use the stand-in executables of ``_harden_standins``. A closed
outcome that the honesty tests reuse is built by hand (``canned_outcome``). The one real run through this command\nis in ``test_harden_unselected.py``.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import _harden_world as world
import test_harden_pipeline as tp
from _harden_world import no_real_kiro  # noqa: F401 - fixture
from redrabbit import __main__ as entry_point
from redrabbit.hardener import caps, cli, hardenrecord, output, pipeline
from redrabbit.records import DrillRecord, drill_record_to_dict
from redrabbit.replay import main as replay_main

SPEC = ".kiro/specs/x"
REQUIREMENTS = (
    "# Requirements\n\n## Acceptance Criteria\n\n"
    + "".join(f"{i}. [{p.id}] {p.text}\n" for i, p in enumerate(tp.PROMISES, 1))
)
SKELETON = str(Path(__file__).resolve().parents[1])


# ---------------------------------------------------------------------------------------------
# a repository, a drill record and a way to call the command
# ---------------------------------------------------------------------------------------------


@dataclasses.dataclass
class CliWorld:
    repo: Path
    base: str
    tmp: Path
    record: Path
    out: Path
    patches: dict


def _files(tests_dir: str | None) -> dict:
    files = {k: v for k, v in tp.FILES.items() if not k.startswith("tests/")}
    if tests_dir:
        files[f"{tests_dir}/test_app.py"] = tp.EXISTING.encode("utf-8")
    files[f"{SPEC}/requirements.md"] = REQUIREMENTS.encode("utf-8")
    return files


CLAIMS = {"r1": "double gives three times", "r3": "triple adds nothing", "r2": "value is two"}


def drill_record_for(base: str, patches: dict, escaped, caught=(), outside=()) -> DrillRecord:
    names = {"AC-1": "r1", "AC-2": "r2", "AC-3": "r3"}
    rabbits, answers = [], {}
    for pid in (*escaped, *caught):
        rid, verdict = names[pid], ("ESCAPED" if pid in escaped else "CAUGHT")
        rabbits.append(tp._rabbit(rid, pid, patches[rid], CLAIMS[rid]))
        answers.update(tp._answers(rid, verdict))
    for k, pid in enumerate(outside):
        rid = f"o{k}"
        rabbits.append(tp._rabbit(rid, pid, patches["r1"], f"{rid} claim"))
        answers.update(tp._answers(rid, "ESCAPED"))
    return DrillRecord(
        base_commit=base, spec_file=f"{SPEC}/requirements.md",
        spec_hash=hashlib.sha256(REQUIREMENTS.encode("utf-8")).hexdigest(), rabbits=rabbits, answers=answers,
        baseline_answers={}, worktree_paths=[], planted_count=len(rabbits), started_at="t0", ended_at="t1",
        commands=[], python_version=sys.version.split()[0], pytest_version="9", hypothesis_version="6",
        git_version="2", reviewer_answers_present=False, criteria=list(tp.PROMISES))


def write_record(path: Path, rec: DrillRecord, **raw) -> Path:
    data = drill_record_to_dict(rec)
    data.update(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def _patch(repo: Path, rel: str, old: str, new: str) -> str:
    """``tp._patch`` limited to ``rel`` and cloned without line-ending conversion. The Windows default
    (``core.autocrlf=true``) would turn every file of the clone into a diff, spec text included."""
    scratch = Path(tempfile.mkdtemp(prefix="rr-harden-cli-"))
    try:
        subprocess.run(["git", *world.GIT_SAFETY, "-c", "core.autocrlf=false", "clone", "-q", "--no-hardlinks",
                        str(repo), str(scratch / "c")], capture_output=True, check=True, encoding="utf-8",
                       errors="replace")
        target = scratch / "c" / rel
        text = target.read_text(encoding="utf-8")
        assert old in text
        target.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
        return subprocess.run(["git", *world.GIT_SAFETY, "-c", "core.autocrlf=false", "diff", "--no-color", "--",
                               rel], cwd=str(scratch / "c"), capture_output=True, check=True,
                              encoding="utf-8").stdout
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def make_world(tmp: Path, *, tests_dir: str | None = "tests", escaped=("AC-1", "AC-3"), caught=("AC-2",),
               contained: bool = False, outside=()) -> CliWorld:
    files = _files(tests_dir)
    repo, base = world.make_sample_repo(files) if contained else world.make_repo(files)
    patches = {
        "r1": _patch(repo, "app.py", "return x * 2", "return x * 3"),
        "r3": _patch(repo, "app.py", "return x * 3", "return x * 3 + 0"),
        "r2": _patch(repo, "app.py", "VALUE = 1", "VALUE = 2"),
    }
    rec = write_record(tmp / "drill" / "drill-record.json", drill_record_for(base, patches, escaped, caught, outside))
    return CliWorld(repo, base, tmp, rec, tmp / "out", patches)


@pytest.fixture(scope="module")
def plain(tmp_path_factory):
    """One repository for the tests that only read it (no containment installed)."""
    w = make_world(tmp_path_factory.mktemp("cli-plain"))
    try:
        yield w
    finally:
        with contextlib.suppress(Exception):
            world.drop_repo(w.repo)


@pytest.fixture
def run_cli():
    def call(w: CliWorld, *extra: str, repo=None, spec=SPEC, record=None, out=None, confirm=False) -> int:
        argv = ["--repo", str(repo or w.repo), "--spec", str(spec), "--record", str(record or w.record),
                "--out", str(out or w.out), *extra]
        if confirm:
            argv.append("--confirm-credits")
        return cli.run_harden(argv)

    return call


@pytest.fixture(autouse=True)
def _no_kiro(no_real_kiro):
    return no_real_kiro


class Tripwire:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.caps_result: list[str] = []
        self.verify_error: Exception | None = None
        self.outcome = None
        self.real_run = False


@pytest.fixture
def tripwire(monkeypatch):
    """Replace every step that starts something. Each call is noted; ``pipeline.run`` fails unless an
    ``outcome`` was given."""
    t = Tripwire()

    def check():
        t.calls.append("caps.check")
        return list(t.caps_result)

    def verify(repo):
        t.calls.append("containment.verify")
        if t.verify_error is not None:
            raise t.verify_error

    real = cli.pipeline.run

    def run(plan, breeder, boundary, limits=None):
        if t.real_run:  # the empty run: it starts nothing, so it is not a start
            return real(plan, breeder=breeder, boundary=boundary, limits=limits)
        t.calls.append("pipeline.run")
        if t.outcome is None:
            raise AssertionError("pipeline.run was called")
        return t.outcome(plan) if callable(t.outcome) else t.outcome

    def breeder(plan):
        t.calls.append("PlanterBreeder")
        return object()

    def boundary(**kwargs):
        t.calls.append("OsBoundary")
        return object()

    monkeypatch.setattr(cli.caps, "check", check)
    monkeypatch.setattr(cli.containment, "verify", verify)
    monkeypatch.setattr(cli.pipeline, "run", run)
    monkeypatch.setattr(cli.planterbridge, "PlanterBreeder", breeder)
    monkeypatch.setattr(cli.isolation, "OsBoundary", boundary)
    return t


def nothing_created(w: CliWorld, out: Path | None = None) -> bool:
    folder = out or w.out
    worktrees = world.git(w.repo, "worktree", "list", "--porcelain").stdout.count("worktree ")
    live = w.repo / ".git" / "red-rabbit" / "live"
    return (not folder.exists()) and worktrees == 1 and not (live.exists() and any(live.iterdir()))


def stderr_of(capsys) -> str:
    return capsys.readouterr().err


# ---------------------------------------------------------------------------------------------
# step 1: arguments
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["--repo", "--spec", "--record", "--out"])
def test_each_required_argument_is_required(plain, tripwire, capsys, missing):
    argv = ["--repo", str(plain.repo), "--spec", SPEC, "--record", str(plain.record), "--out", str(plain.out)]
    at = argv.index(missing)
    del argv[at:at + 2]
    assert cli.run_harden(argv) == 2
    assert missing in capsys.readouterr().err
    assert tripwire.calls == [] and not plain.out.exists()


@pytest.mark.parametrize("value", ["0", "6", "-1", "x", "1.5", "", "٣", "01x"])
def test_fresh_outside_one_to_five_exits_2_naming_the_value(plain, tripwire, capsys, run_cli, value, tmp_path):
    assert run_cli(plain, "--fresh", value, out=tmp_path / "o") == 2
    err = stderr_of(capsys)
    assert "--fresh" in err and repr(value) in err
    assert tripwire.calls == []


@pytest.mark.parametrize("value", ["1", "3", "5"])
def test_fresh_from_one_to_five_is_accepted_and_default_is_one(plain, value, tmp_path):
    plan = cli.prepare(_args(plain, tmp_path, "--fresh", value))
    assert plan.fresh == int(value)
    assert cli.prepare(_args(plain, tmp_path)).fresh == 1


def _args(w: CliWorld, tmp: Path, *extra: str, record=None):
    parser = cli._build_parser()
    return parser.parse_args(["--repo", str(w.repo), "--spec", SPEC, "--record", str(record or w.record),
                              "--out", str(tmp / "o"), *extra])


def test_kiro_cli_defaults_and_is_read_like_the_drill_command(plain, tmp_path):
    assert cli.prepare(_args(plain, tmp_path)).kiro_cli == ("kiro-cli",)
    assert cli.prepare(_args(plain, tmp_path, "--kiro-cli", "py", "run")).kiro_cli == ("py", "run")


@pytest.mark.parametrize("extra", [["--kiro-cli"], ["--kiro-cli", ""], ["--kiro-cli", "py", ""]])
def test_empty_kiro_cli_exits_2_naming_it(plain, tripwire, capsys, run_cli, extra, tmp_path):
    assert run_cli(plain, *extra, out=tmp_path / "o") == 2
    assert "--kiro-cli" in stderr_of(capsys)
    assert tripwire.calls == []


def test_there_is_no_apply_option(plain, tripwire, capsys, run_cli, tmp_path):
    assert "--apply" not in cli._build_parser().format_help()
    assert run_cli(plain, "--apply", out=tmp_path / "o") == 2
    assert tripwire.calls == []


def test_an_abbreviated_option_is_refused(plain, tripwire, capsys, run_cli, tmp_path):
    assert run_cli(plain, "--confirm", out=tmp_path / "o") == 2


def test_harden_help_exits_0(capsys):
    assert cli.run_harden(["--help"]) == 0
    assert "--confirm-credits" in capsys.readouterr().out


# ---------------------------------------------------------------------------------------------
# step 2: the Record_File
# ---------------------------------------------------------------------------------------------


def test_a_missing_record_exits_2_with_the_path(plain, tripwire, capsys, run_cli, tmp_path):
    missing = tmp_path / "nope" / "drill-record.json"
    assert run_cli(plain, record=missing, out=tmp_path / "o") == 2
    assert str(missing) in stderr_of(capsys)


def test_a_record_that_is_not_json_exits_2_with_the_path(plain, tripwire, capsys, run_cli, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert run_cli(plain, record=bad, out=tmp_path / "o") == 2
    err = stderr_of(capsys)
    assert str(bad) in err and "not a JSON drill record" in err


def test_a_record_the_loader_rejects_exits_2_with_the_loader_message(plain, tripwire, capsys, run_cli, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{}\n", encoding="utf-8")
    assert run_cli(plain, record=bad, out=tmp_path / "o") == 2
    err = stderr_of(capsys)
    assert str(bad) in err and "not a valid drill record" in err


@pytest.mark.parametrize("value", [["a"], {"AC-1": 1}, "text"])
def test_a_raw_not_tested_that_is_not_a_string_map_exits_2_naming_the_key(plain, tripwire, capsys, run_cli,
                                                                         tmp_path, value):
    data = json.loads(plain.record.read_text(encoding="utf-8"))
    data["not_tested"] = value
    bad = tmp_path / "raw.json"
    bad.write_text(json.dumps(data), encoding="utf-8")
    assert run_cli(plain, record=bad, out=tmp_path / "o") == 2
    assert "not_tested" in stderr_of(capsys)


def test_a_record_that_changes_while_it_is_read_exits_2(plain, tripwire, capsys, tmp_path, monkeypatch):
    from redrabbit import rendercmd

    target = tmp_path / "moving.json"
    target.write_bytes(plain.record.read_bytes())
    real = rendercmd.load_record

    def load_then_change(path):
        loaded = real(path)
        Path(path).write_bytes(Path(path).read_bytes() + b" ")
        return loaded

    monkeypatch.setattr(cli.rendercmd, "load_record", load_then_change)
    with pytest.raises(cli.InputError, match="changed while reading"):
        cli.prepare(_args(plain, tmp_path, record=target))


def test_the_record_sha256_is_the_hash_of_the_bytes_read(plain, tmp_path):
    plan = cli.prepare(_args(plain, tmp_path))
    assert plan.record_sha256 == hashlib.sha256(plain.record.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------------------------
# step 3 and 4: the Base_Commit and the spec
# ---------------------------------------------------------------------------------------------


def test_a_base_commit_that_is_not_in_the_repo_exits_2_naming_both(plain, tripwire, capsys, run_cli, tmp_path):
    ghost = "ab" * 20
    data = json.loads(plain.record.read_text(encoding="utf-8"))
    data["base_commit"] = ghost
    bad = tmp_path / "ghost.json"
    bad.write_text(json.dumps(data), encoding="utf-8")
    assert run_cli(plain, record=bad, out=tmp_path / "o") == 2
    err = stderr_of(capsys)
    assert ghost in err and str(plain.repo) in err


def test_a_repo_that_is_not_a_git_tree_exits_2(plain, tripwire, capsys, run_cli, tmp_path):
    folder = tmp_path / "plain-folder"
    folder.mkdir()
    assert run_cli(plain, repo=folder, out=tmp_path / "o") == 2
    assert "not a git working tree" in stderr_of(capsys)


def test_a_spec_folder_without_requirements_exits_2(plain, tripwire, capsys, run_cli, tmp_path):
    assert run_cli(plain, spec=".kiro/specs/none", out=tmp_path / "o") == 2
    assert "has no requirements.md" in stderr_of(capsys)


def test_a_spec_folder_outside_the_repo_exits_2(plain, tripwire, capsys, run_cli, tmp_path):
    assert run_cli(plain, spec=tmp_path, out=tmp_path / "o") == 2
    assert "outside the repo" in stderr_of(capsys)


def test_a_spec_with_no_criteria_or_a_repeated_id_exits_2_like_the_drill_command(tmp_path, capsys, tripwire):
    for text, needle in (("# Requirements\n", "no acceptance criteria"),
                         ("# R\n\n## Acceptance Criteria\n\n1. [A] x\n2. [A] y\n", "is repeated")):
        w = make_world(tmp_path / needle.split()[0])
        try:
            (w.repo / SPEC / "requirements.md").write_text(text, encoding="utf-8", newline="\n")
            world.git(w.repo, "-c", "core.autocrlf=false", "commit", "-q", "-am", "spec")
            head = world.git(w.repo, "rev-parse", "HEAD").stdout.strip()
            data = json.loads(w.record.read_text(encoding="utf-8"))
            data["base_commit"] = head
            w.record.write_text(json.dumps(data), encoding="utf-8")
            assert cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record),
                                   "--out", str(w.out)]) == 2
            assert needle in stderr_of(capsys)
        finally:
            world.drop_repo(w.repo)


def test_a_spec_hash_that_differs_exits_2_naming_both_hashes(plain, tripwire, capsys, run_cli, tmp_path):
    data = json.loads(plain.record.read_text(encoding="utf-8"))
    data["spec_hash"] = "1" * 64
    bad = tmp_path / "hash.json"
    bad.write_text(json.dumps(data), encoding="utf-8")
    assert run_cli(plain, record=bad, out=tmp_path / "o") == 2
    err = stderr_of(capsys)
    assert "1" * 64 in err and hashlib.sha256(REQUIREMENTS.encode("utf-8")).hexdigest() in err


# ---------------------------------------------------------------------------------------------
# step 5: --promise
# ---------------------------------------------------------------------------------------------


def test_a_promise_named_twice_exits_2_naming_it(plain, tripwire, capsys, run_cli, tmp_path):
    assert run_cli(plain, "--promise", "AC-1", "--promise", "AC-1", out=tmp_path / "o") == 2
    assert "'AC-1'" in stderr_of(capsys)


@pytest.mark.parametrize("pid, reason", [
    ("AC-2", "caught by"), ("AC-9", "not in the spec"), ("", "not in the spec")])
def test_a_promise_that_is_not_a_hole_exits_2_with_the_reason_and_the_holes(plain, tripwire, capsys, run_cli,
                                                                           tmp_path, pid, reason):
    assert run_cli(plain, "--promise", pid, out=tmp_path / "o") == 2
    err = stderr_of(capsys)
    assert repr(pid) in err and reason in err and "AC-1, AC-3" in err


def test_a_not_tested_promise_is_refused_with_its_reason(plain, tripwire, capsys, run_cli, tmp_path):
    data = json.loads(plain.record.read_text(encoding="utf-8"))
    data["not_tested"] = {"AC-3": "no witness"}
    rec = tmp_path / "nt.json"
    rec.write_text(json.dumps(data), encoding="utf-8")
    assert run_cli(plain, "--promise", "AC-3", record=rec, out=tmp_path / "o") == 2
    err = stderr_of(capsys)
    assert "NOT TESTED" in err and "the holes are: AC-1" in err


def test_a_promise_with_no_rabbit_is_refused_with_its_reason(tmp_path, tripwire, capsys):
    w = make_world(tmp_path, escaped=("AC-1",), caught=())
    try:
        assert cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record),
                               "--out", str(w.out), "--promise", "AC-3"]) == 2
        assert "no rabbit" in stderr_of(capsys)
    finally:
        world.drop_repo(w.repo)


def test_without_promise_every_hole_is_selected_and_with_it_only_the_named(plain, tmp_path):
    every = cli.prepare(_args(plain, tmp_path))
    assert [h.promise.id for h in every.selected] == ["AC-1", "AC-3"] and every.unselected == ()
    one = cli.prepare(_args(plain, tmp_path, "--promise", "AC-3"))
    assert [h.promise.id for h in one.selected] == ["AC-3"]
    assert [h.promise.id for h in one.unselected] == ["AC-1"]


# ---------------------------------------------------------------------------------------------
# step 6 and 7: the Out_Folder and the Tests_Path
# ---------------------------------------------------------------------------------------------


def test_a_non_empty_out_folder_exits_2_naming_it(plain, tripwire, capsys, run_cli, tmp_path):
    out = tmp_path / "full"
    out.mkdir()
    (out / "x.txt").write_text("x", encoding="utf-8")
    assert run_cli(plain, out=out, confirm=True) == 2
    err = stderr_of(capsys)
    assert str(out) in err and "new or empty folder" in err and tripwire.calls == []
    assert [p.name for p in out.iterdir()] == ["x.txt"]


def test_an_out_that_is_a_file_exits_2(plain, tripwire, capsys, run_cli, tmp_path):
    out = tmp_path / "file"
    out.write_text("x", encoding="utf-8")
    assert run_cli(plain, out=out) == 2
    assert str(out) in stderr_of(capsys)


def test_an_empty_existing_out_folder_is_accepted(plain, tmp_path):
    out = tmp_path / "empty"
    out.mkdir()
    cli.prepare(_args(plain, tmp_path))
    parser = cli._build_parser()
    args = parser.parse_args(["--repo", str(plain.repo), "--spec", SPEC, "--record", str(plain.record),
                              "--out", str(out)])
    assert cli.prepare(args).out == out


@pytest.mark.parametrize("where", ["repo", "inside repo", "planter out", "inside planter out", "link"])
def test_an_out_folder_in_the_repo_or_the_planter_out_exits_2_naming_both(plain, tripwire, capsys, run_cli,
                                                                         tmp_path, where):
    planter = tmp_path / "po"
    planter.mkdir()
    out = {"repo": plain.repo, "inside repo": plain.repo / "new-out", "planter out": planter,
           "inside planter out": planter / "sub"}.get(where)
    if where == "link":
        if sys.platform == "win32":
            pytest.skip("a symlink needs a privilege on Windows")
        out = tmp_path / "linked"
        os.symlink(plain.repo, out)
    assert run_cli(plain, "--planter-out", str(planter), out=out) == 2
    err = stderr_of(capsys)
    assert tripwire.calls == []
    if where == "link":
        assert str(out) in err
    else:
        assert str(out) in err and (str(plain.repo) in err if "repo" in where else str(planter) in err)
    assert not (plain.repo / "new-out").exists() and not (planter / "sub").exists()


def test_the_planter_out_defaults_to_the_folder_of_the_record(plain, tripwire, capsys, run_cli):
    inside = plain.record.parent / "out-inside"
    assert run_cli(plain, out=inside) == 2
    assert str(plain.record.parent) in stderr_of(capsys) and not inside.exists()

def test_the_planter_out_option_moves_the_planter_out_check(plain, tripwire, capsys, run_cli, tmp_path):
    other = tmp_path / "other-planter"
    other.mkdir()
    assert run_cli(plain, "--planter-out", str(other), out=other / "inside") == 2
    assert str(other) in stderr_of(capsys)


def test_the_tests_path_is_tests_else_test(tmp_path, tripwire):
    for name in ("tests", "test"):
        w = make_world(tmp_path / name, tests_dir=name)
        try:
            args = cli._build_parser().parse_args(
                ["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record), "--out", str(w.out)])
            assert cli.prepare(args).tests_path == name
        finally:
            world.drop_repo(w.repo)


def test_a_missing_tests_folder_exits_2_naming_both_folders(tmp_path, tripwire, capsys):
    w = make_world(tmp_path, tests_dir=None)
    try:
        assert cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record),
                               "--out", str(w.out), "--confirm-credits"]) == 2
        err = capsys.readouterr().err
        assert "'tests'" in err and "'test'" in err and tripwire.calls == [] and not w.out.exists()
    finally:
        world.drop_repo(w.repo)


# ---------------------------------------------------------------------------------------------
# the order of Requirement 1.15
# ---------------------------------------------------------------------------------------------


def _full_out(tmp_path: Path) -> Path:
    out = tmp_path / "full"
    out.mkdir()
    (out / "x.txt").write_text("x", encoding="utf-8")
    return out


def test_two_faults_at_once_report_the_earlier_step(tmp_path, tripwire, capsys):
    w = make_world(tmp_path, tests_dir=None)
    try:
        ghost = tmp_path / "ghost.json"
        full = _full_out(tmp_path)
        ghost_commit = json.loads(w.record.read_text(encoding="utf-8"))
        ghost_commit["base_commit"] = "cd" * 20
        ghost_path = tmp_path / "ghost-commit.json"
        ghost_path.write_text(json.dumps(ghost_commit), encoding="utf-8")
        spec_hash = json.loads(w.record.read_text(encoding="utf-8"))
        spec_hash["spec_hash"] = "2" * 64
        hash_path = tmp_path / "hash.json"
        hash_path.write_text(json.dumps(spec_hash), encoding="utf-8")
        base = ["--repo", str(w.repo), "--spec", SPEC]

        cases = [
            # (extra arguments, text that must be reported, text that must not)
            (["--record", str(ghost), "--out", str(full), "--fresh", "9"], "--fresh", "ghost.json"),
            (["--record", str(ghost), "--out", str(full)], "ghost.json", "not empty"),
            (["--record", str(ghost_path), "--out", str(full), "--promise", "AC-9"], "is not a commit", "AC-9"),
            (["--record", str(hash_path), "--out", str(full), "--promise", "AC-9"], "2" * 64, "AC-9"),
            (["--record", str(w.record), "--out", str(full), "--promise", "AC-9"], "'AC-9'", "not empty"),
            (["--record", str(w.record), "--out", str(full)], "not empty", "'tests'"),
            (["--record", str(w.record), "--out", str(w.out)], "'tests'", "costs credits"),
        ]
        for extra, wanted, unwanted in cases:
            assert cli.run_harden([*base, *extra]) == 2
            err = capsys.readouterr().err
            assert wanted in err, (extra, err)
            assert unwanted not in err and unwanted not in capsys.readouterr().out, (extra, err)
        assert tripwire.calls == []
    finally:
        world.drop_repo(w.repo)


def test_the_credits_gate_comes_after_the_tests_path_and_before_the_capability_check(plain, tripwire, capsys,
                                                                                     run_cli, tmp_path):
    tripwire.caps_result = ["a missing thing"]
    assert run_cli(plain, out=tmp_path / "o") == 2
    out = capsys.readouterr()
    assert cli.CREDITS_LINE in out.out and "missing capability" not in out.err
    assert tripwire.calls == []


# ---------------------------------------------------------------------------------------------
# the credits gate leaves nothing
# ---------------------------------------------------------------------------------------------


def test_the_credits_gate_prints_the_plan_and_creates_nothing(tmp_path, tripwire, capsys, monkeypatch):
    w = make_world(tmp_path, contained=True)
    try:
        before = (w.repo / ".git" / "config").read_bytes()
        code = cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record),
                               "--out", str(w.out), "--kiro-cli", "my-kiro", "sub", "--fresh", "2"])
        out = capsys.readouterr().out
        assert code == 2 and cli.CREDITS_LINE in out
        assert f"base commit: {w.base[:12]}" in out and f"spec folder: {SPEC}" in out
        assert "selected holes: AC-1 AC-3" in out and "tests path: tests" in out
        assert "fresh candidates per hole: 2" in out and "kiro-cli: my-kiro sub" in out
        assert "at most 4 Kiro sessions" in out and "2 Credit_Readings" in out
        assert str(w.record) in out and str(w.repo) in out
        assert tripwire.calls == [] and nothing_created(w)
        assert (w.repo / ".git" / "config").read_bytes() == before
    finally:
        world.drop_repo(w.repo)


def test_plan_text_names_the_unselected_holes(plain, tmp_path):
    text = cli.plan_text(cli.prepare(_args(plain, tmp_path, "--promise", "AC-1")))
    assert "selected holes: AC-1" in text and "not selected: AC-3" in text and "at most 2 Kiro sessions" in text


# ---------------------------------------------------------------------------------------------
# no holes
# ---------------------------------------------------------------------------------------------


def test_no_holes_prints_the_line_writes_an_empty_record_and_starts_nothing(tmp_path, tripwire, capsys):
    w = make_world(tmp_path, escaped=(), caught=("AC-1", "AC-2", "AC-3"), contained=True)
    tripwire.real_run = True
    try:
        code = cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record),
                               "--out", str(w.out)])
        captured = capsys.readouterr()
        assert code == 0 and cli.NO_HOLES_LINE in captured.out and cli.NO_HOLES_LINE == "no holes: nothing to harden"
        assert captured.err == "" and tripwire.calls == []
        loaded = hardenrecord.load_file(w.out / output.RECORD_NAME)
        assert loaded.promises == [] and loaded.sessions_started["total"] == 0
        assert loaded.headcount["result"] == "not run" and loaded.stopped is None
        assert [p.name for p in w.out.iterdir()] == [output.RECORD_NAME]
        assert world.git(w.repo, "worktree", "list", "--porcelain").stdout.count("worktree ") == 1
    finally:
        world.drop_repo(w.repo)


def test_no_holes_still_refuses_an_out_folder_that_is_not_empty(tmp_path, tripwire, capsys):
    w = make_world(tmp_path, escaped=(), caught=("AC-1", "AC-2", "AC-3"))
    try:
        full = _full_out(tmp_path)
        assert cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record),
                               "--out", str(full)]) == 2
        assert cli.NO_HOLES_LINE not in capsys.readouterr().out
    finally:
        world.drop_repo(w.repo)


def test_no_holes_with_no_tests_folder_records_a_null_tests_path(tmp_path, tripwire, capsys):
    w = make_world(tmp_path, tests_dir=None, escaped=(), caught=("AC-1", "AC-2", "AC-3"))
    tripwire.real_run = True
    try:
        assert cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record),
                               "--out", str(w.out)]) == 0
        assert hardenrecord.load_file(w.out / output.RECORD_NAME).tests_path is None
    finally:
        world.drop_repo(w.repo)


# ---------------------------------------------------------------------------------------------
# step 9 and 10: capabilities and containment
# ---------------------------------------------------------------------------------------------


def test_a_missing_capability_exits_1_and_starts_nothing(tmp_path, tripwire, capsys):
    w = make_world(tmp_path, contained=True)
    try:
        tripwire.caps_result = ["drill.live_worktree", "AgentRun.launched"]
        code = cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record),
                               "--out", str(w.out), "--confirm-credits"])
        err = capsys.readouterr().err
        assert code == 1
        assert "missing capability: drill.live_worktree" in err and "missing capability: AgentRun.launched" in err
        assert caps.MISSING_SENTENCE in err and "merge the planter spec first" in err
        assert tripwire.calls == ["caps.check"] and nothing_created(w)
    finally:
        world.drop_repo(w.repo)


def test_a_containment_error_exits_1_and_starts_nothing(tmp_path, tripwire, capsys):
    w = make_world(tmp_path, contained=False)
    try:
        tripwire.verify_error = cli.containment.ContainmentError("containment is missing or invalid: x")
        code = cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record),
                               "--out", str(w.out), "--confirm-credits"])
        assert code == 1 and "containment is missing or invalid" in capsys.readouterr().err
        assert tripwire.calls == ["caps.check", "containment.verify"] and nothing_created(w)
    finally:
        world.drop_repo(w.repo)


def test_a_containment_error_from_the_pipeline_exits_1(tmp_path, tripwire, capsys):
    w = make_world(tmp_path, contained=True)
    try:
        def boom(plan):
            raise cli.containment.ContainmentError("containment changed")

        tripwire.outcome = boom
        assert cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record),
                               "--out", str(w.out), "--confirm-credits"]) == 1
        assert "containment changed" in capsys.readouterr().err and not w.out.exists()
    finally:
        world.drop_repo(w.repo)


def test_an_unexpected_error_from_the_pipeline_exits_1_and_claims_nothing(tmp_path, tripwire, capsys):
    w = make_world(tmp_path, contained=True)
    try:
        def boom(plan):
            raise RuntimeError("kaput")

        tripwire.outcome = boom
        assert cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record),
                               "--out", str(w.out), "--confirm-credits"]) == 1
        captured = capsys.readouterr()
        assert "kaput" in captured.err and "no promise was closed" in captured.err
        assert "CLOSED" not in captured.out and not w.out.exists()
    finally:
        world.drop_repo(w.repo)


def test_the_run_is_built_with_the_planter_breeder_and_the_os_boundary(tmp_path, tripwire, capsys):
    w = make_world(tmp_path, contained=True)
    try:
        tripwire.outcome = lambda plan: (_ for _ in ()).throw(RuntimeError("stop here"))
        cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record), "--out", str(w.out),
                        "--confirm-credits"])
        assert tripwire.calls == ["caps.check", "containment.verify", "OsBoundary", "PlanterBreeder",
                                  "pipeline.run"]
    finally:
        world.drop_repo(w.repo)


# ---------------------------------------------------------------------------------------------
# the Engine edit (task 5.2)
# ---------------------------------------------------------------------------------------------


def _python(*args: str, cwd: Path | None = None):
    env = {**os.environ, "PYTHONPATH": SKELETON + os.pathsep + os.environ.get("PYTHONPATH", ""),
           "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, "-m", "redrabbit", *args], capture_output=True, encoding="utf-8",
                          errors="replace", env=env, cwd=str(cwd) if cwd else None, timeout=120)


def test_python_m_redrabbit_help_lists_harden_next_to_the_other_commands():
    for flag in ("--help", "-h"):
        proc = _python(flag)
        assert proc.returncode == 0, proc.stderr
        for name in ("replay", "drill", "render"):
            assert name in proc.stdout
        assert "harden" in proc.stdout and "prove and propose tests that close the holes of a drill" in proc.stdout


def test_main_help_is_printed_in_full_before_the_harden_block(capsys):
    with pytest.raises(SystemExit):
        replay_main(["--help"])
    plain_help = capsys.readouterr().out
    assert entry_point._dispatch(["--help"]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith(plain_help) and printed[len(plain_help):].count("harden") == 1


def test_other_arguments_behave_as_before(capsys):
    with pytest.raises(SystemExit) as direct:
        replay_main(["drill", "--help"])
    expected = capsys.readouterr().out
    with pytest.raises(SystemExit) as routed:
        entry_point._dispatch(["drill", "--help"])
    assert capsys.readouterr().out == expected and direct.value.code == routed.value.code
    with pytest.raises(SystemExit):
        entry_point._dispatch(["--help", "extra"])
    assert "harden" not in capsys.readouterr().out


def test_harden_is_routed_to_run_harden(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "run_harden", lambda argv: seen.append(list(argv)) or 7)
    assert entry_point._dispatch(["harden", "--x", "y"]) == 7 and seen == [["--x", "y"]]


def test_harden_through_the_module_entry_exits_2_for_a_missing_argument():
    proc = _python("harden")
    assert proc.returncode == 2 and "--repo" in proc.stderr


def test_harden_help_through_the_module_entry_has_no_apply_option():
    proc = _python("harden", "--help")
    assert proc.returncode == 0 and "--confirm-credits" in proc.stdout and "--apply" not in proc.stdout


# ---------------------------------------------------------------------------------------------
# the table and the honesty of the output
# ---------------------------------------------------------------------------------------------


NODE_ID = f"{tp.NEW}::test_double"
DIFF_TEXT = (f"diff --git a/{tp.NEW} b/{tp.NEW}\nnew file mode 100644\n--- /dev/null\n+++ b/{tp.NEW}\n"
             "@@ -0,0 +1,2 @@\n+def test_double():\n+    assert True\n")


def _run_dict(arm: str, seed: int, label: str) -> dict:
    return {"arm": arm, "seed": seed, "label": label, "verdict": "ESCAPED", "exit_code": 0, "tests_executed": 1,
            "failing_test_ids": [], "reason": ""}


def _proof(result: str, **extra) -> dict:
    return {"result": result, "reason": "" if result == "passed" else "did not pass", "cause": "", "runs": [],
            **extra}


def _worktree(role: str) -> hardenrecord.WorktreeEntry:
    iso = hardenrecord.ProofIsolationEntry(
        mechanism="test-double", platform=sys.platform, result="enforced", reason="", self_test="passed",
        readable_forbidden_paths=[], writable_paths=["scratch"], canary_result="unchanged")
    return hardenrecord.WorktreeEntry(role=role, required=True, path=f"<{role}>", deleted_count=0,
                                      deleted_paths=[], leak_scan="clean", isolation_notes="", proof_isolation=iso)


def canned_entry(hole, *, closed: bool) -> hardenrecord.PromiseEntry:
    """A selected entry that the loader accepts: CLOSED, or NOT CLOSED at the escape proof. Built by hand, so
    no real run is needed for the presentation tests."""
    prompt = "the prompt"
    per_id = [{"node_id": NODE_ID, "answer": "executed", "detail": "",
               "run": _run_dict(arm, seed, f"{arm}-{seed}")} for seed in (0, 1, 2) for arm in ("examples", "full")]
    base = _proof("passed", baseline_runs=[], arm_floor={"full": "above", "examples": "above"},
                  added_test_ids=[NODE_ID],
                  seal=[{"node_id": NODE_ID, "file": tp.NEW, "line": 1, "given": False}], collect_run=None,
                  per_id_runs=per_id, per_id_form=hardenrecord.PER_ID_FORM)
    later = "passed" if closed else "did not run"
    proofs = {
        "base": base,
        "escape": _proof("passed" if closed else "failed", rabbits=[], catches=[]),
        "fresh": _proof(later, catches=[], not_applied=[]),
        "collateral": _proof(later, reruns=[]),
    }
    roles = ("base", "escape", "fresh", "collateral") if closed else ("base", "escape")
    data = DIFF_TEXT.encode("utf-8")
    base_entry = pipeline.unselected_entry(hole)
    return dataclasses.replace(
        base_entry, selected=True, files_written=[tp.NEW], diff_path=f"p{hole.position}-{hole.promise.id}/"
        f"{output.DIFF_NAME}", diff={"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "files": 1},
        session={"ran": True, "reason": "", "launched": True, "duration_seconds": 1, "launch_args": [],
                 "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                 "prompt_length": len(prompt), "prompt_text": prompt, "exit_code": 0, "output_excerpt": ""},
        attempt={"accepted": True, "reason": "", "paths": [tp.NEW]}, proofs=proofs,
        isolation=hardenrecord.IsolationEntry(worktrees=[_worktree(r) for r in roles]),
        state="CLOSED" if closed else "NOT CLOSED", failing_proof=None if closed else "escape",
        reason="" if closed else "an escaped rabbit was not caught")


def canned_outcome(plan) -> pipeline.HardenOutcome:
    """AC-1 CLOSED and AC-3 NOT CLOSED at ``escape``, as a clean run would hand them over."""
    first, second = plan.selection.holes
    entries = [canned_entry(first, closed=True), canned_entry(second, closed=False)]
    stamp = "2026-01-01T00:00:00+00:00"
    record = hardenrecord.HardenRecord(
        version=hardenrecord.VERSION, repo=str(plan.repo), base_commit=plan.base_commit, spec_folder=SPEC,
        record_file=str(plan.record_path), record_sha256=plan.record_sha256, planter_out=str(plan.planter_out),
        fresh_requested=plan.fresh, tests_path=plan.tests_path, started_at=stamp, ended_at=stamp,
        kiro_cli_prefix=list(plan.kiro_cli), sessions_started={"hardener": 2, "planter": 1, "total": 3},
        usage={"before": None, "after": None, "by_name": {}, "credits_used": None, "reason": "no session started"},
        headcount={"result": "passed", "planted_count": 3, "counted_back_count": 3, "message": ""},
        escapes=[], isolation_notes="", stopped=None, promises=entries)
    diffs = {e.promise_id: DIFF_TEXT.encode("utf-8") for e in entries}
    return pipeline.HardenOutcome(record=record, diffs=diffs, exit_code=0, errors=())


@pytest.fixture
def real_outcome(plain, tmp_path):
    """The canned outcome of a clean mixed run, and the plan it belongs to."""
    plan = cli.prepare(_args(plain, tmp_path))
    return canned_outcome(plan), plan

def _loaded(outcome, tmp: Path):
    output.write_out_folder(tmp / "table", outcome.record, dict(outcome.diffs))
    return hardenrecord.load_file(tmp / "table" / output.RECORD_NAME)


def test_a_closed_selected_hole_prints_the_presentation_text_and_stores_plain_closed(real_outcome, tmp_path):
    outcome, _plan = real_outcome
    loaded = _loaded(outcome, tmp_path)
    ac1 = next(p for p in loaded.promises if p.promise_id == "AC-1")
    assert ac1.state == "CLOSED"
    table = cli.promise_table(loaded, tmp_path / "table")
    line = next(t for t in table.splitlines() if t.startswith("AC-1"))
    assert "CLOSED (machine-proved, person sign-off pending)" in line and ac1.diff_path in line.replace("\\", "/")
    assert cli.CLOSED_TEXT == "CLOSED (machine-proved, person sign-off pending)"
    assert hardenrecord.load_file(tmp_path / "table" / output.RECORD_NAME).promises[0].state == "CLOSED"


def test_a_not_closed_hole_prints_its_failing_proof(real_outcome, tmp_path):
    outcome, _plan = real_outcome
    loaded = _loaded(outcome, tmp_path)
    ac3 = next(p for p in loaded.promises if p.promise_id == "AC-3")
    line = next(t for t in cli.promise_table(loaded).splitlines() if t.startswith("AC-3"))
    assert ac3.state == "NOT CLOSED" and "NOT CLOSED  failing proof: escape" in line and "machine-proved" not in line


def test_an_unselected_hole_prints_not_run_not_selected_and_no_path(real_outcome, tmp_path):
    outcome, plan = real_outcome
    loaded = _loaded(outcome, tmp_path)
    hole = next(h for h in plan.selection.holes if h.promise.id == "AC-3")
    canned = dataclasses.replace(loaded, promises=[loaded.promises[0], pipeline.unselected_entry(hole)])
    lines = cli.promise_table(canned, tmp_path).splitlines()
    assert lines[1] == "AC-3  NOT RUN  not selected"
    assert "NOT RUN  not selected" in lines[1] and "proposed-tests.diff" not in lines[1]


def test_one_line_per_hole_in_position_order(real_outcome, tmp_path):
    outcome, _plan = real_outcome
    lines = cli.promise_table(_loaded(outcome, tmp_path)).splitlines()
    assert [ln.split()[0] for ln in lines] == ["AC-1", "AC-3"]


def test_the_final_line_holds_the_three_counts_and_the_sessions(real_outcome, tmp_path):
    outcome, plan = real_outcome
    loaded = _loaded(outcome, tmp_path)
    hole = next(h for h in plan.selection.holes if h.promise.id == "AC-3")
    canned = dataclasses.replace(loaded, promises=[loaded.promises[0], loaded.promises[1],
                                                   pipeline.unselected_entry(hole)])
    # one CLOSED, one NOT CLOSED, one NOT RUN (the same Hole listed as unselected in a canned copy)
    line = cli._final_line(canned, tmp_path)
    assert "CLOSED: 1" in line and "NOT CLOSED: 1" in line and "NOT RUN: 1" in line
    assert f"Kiro sessions started: {loaded.sessions_started['total']}" in line and str(tmp_path) in line


def _closed_ids(text: str) -> list[str]:
    return [ln.split()[0] for ln in text.splitlines() if "CLOSED (machine-proved" in ln]


def _run_with(outcome_fn, w: CliWorld, tripwire, capsys):
    tripwire.outcome = outcome_fn
    code = cli.run_harden(["--repo", str(w.repo), "--spec", SPEC, "--record", str(w.record), "--out", str(w.out),
                           "--confirm-credits"])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture
def run_world(tmp_path):
    w = make_world(tmp_path, contained=True)
    try:
        yield w
    finally:
        world.drop_repo(w.repo)


def test_a_clean_run_prints_the_table_the_apply_lines_and_exits_0(run_world, real_outcome, tripwire, capsys):
    outcome, _plan = real_outcome
    code, out, err = _run_with(outcome, run_world, tripwire, capsys)
    assert code == 0 and err == ""
    assert _closed_ids(out) == ["AC-1"] and "NOT CLOSED  failing proof: escape" in out
    lines = out.splitlines()
    apply = [ln for ln in lines if ln.startswith("git -C ")]
    assert len(apply) == 1 and "p1-AC-1" in apply[0] and "AC-3" not in apply[0]
    assert output.POSIX_NOTE in lines
    assert lines[-1].startswith("out folder: ") and "CLOSED: 1  NOT CLOSED: 1  NOT RUN: 0" in lines[-1]
    assert hardenrecord.load_file(run_world.out / output.RECORD_NAME).promises[0].state == "CLOSED"
    assert (run_world.out / "p1-AC-1" / output.DIFF_NAME).is_file()


def _variant(outcome, *, errors=(), exit_code=None, **record_changes):
    def make(plan):
        record = dataclasses.replace(outcome.record, **record_changes)
        return dataclasses.replace(outcome, record=record, errors=tuple(errors),
                                   exit_code=outcome.exit_code if exit_code is None else exit_code)

    return make


UNCLEAN = {
    "removal failure": dict(errors=("could not remove X: boom",)),
    "headcount failed": dict(errors=("rabbit count mismatch",), headcount={
        "result": "failed", "planted_count": 3, "counted_back_count": 2, "message": "rabbit count mismatch"}),
    "stopped": dict(stopped="escaped process"),
    "an escape and nothing else": dict(escapes=["pid 41 survived"]),
    "headcount not run": dict(headcount={"result": "not run", "planted_count": 0, "counted_back_count": None,
                                         "message": "no hole selected"}),
    "pipeline exit code 1": dict(exit_code=1),
}


@pytest.mark.parametrize("name", sorted(UNCLEAN))
def test_an_unclean_run_exits_1_and_reports_no_closed_promise(run_world, real_outcome, tripwire, capsys, name):
    outcome, _plan = real_outcome
    code, out, err = _run_with(_variant(outcome, **UNCLEAN[name]), run_world, tripwire, capsys)
    assert code == 1, (out, err)
    assert "did not finish cleanly" in err and "no promise was closed" in err
    assert "CLOSED (machine" not in out and "git -C" not in out and "hardened" not in (out + err)
    assert "CLOSED: 0" in out.splitlines()[-1]
    loaded = hardenrecord.load_file(run_world.out / output.RECORD_NAME)
    assert all(p.state != "CLOSED" and p.diff_path is None for p in loaded.promises)
    assert sorted(p.name for p in run_world.out.iterdir()) == [output.RECORD_NAME]


def test_a_record_the_loader_rejects_is_never_printed_as_closed(run_world, real_outcome, tripwire, capsys,
                                                                monkeypatch):
    outcome, _plan = real_outcome

    def reject(path):
        raise hardenrecord.RecordError("promises[0].state: not acceptable today")

    monkeypatch.setattr(cli.hardenrecord, "load_file", reject)
    code, out, err = _run_with(outcome, run_world, tripwire, capsys)
    assert code == 1 and "rejected by the loader" in err and "no promise is reported as closed" in err
    assert "CLOSED" not in out and "git -C" not in out


def test_a_record_that_cannot_be_written_exits_1_and_prints_no_table(run_world, real_outcome, tripwire, capsys,
                                                                     monkeypatch):
    outcome, _plan = real_outcome

    def refuse(out, record, diffs):
        raise ValueError("refused: link")

    monkeypatch.setattr(cli.output, "write_out_folder", refuse)
    code, out, err = _run_with(outcome, run_world, tripwire, capsys)
    assert code == 1 and "could not be written" in err and "CLOSED" not in out


def test_a_completed_run_that_closed_nothing_says_so_and_prints_no_apply_line(run_world, real_outcome,
                                                                              tripwire, capsys):
    outcome, _plan = real_outcome

    def nothing_closed(plan):
        promises = [dataclasses.replace(p, state="NOT CLOSED", failing_proof="hardener session",
                                        reason="session did not run", diff_path=None, diff=None)
                    for p in outcome.record.promises]
        return dataclasses.replace(outcome, record=dataclasses.replace(outcome.record, promises=promises),
                                   diffs={})

    code, out, err = _run_with(nothing_closed, run_world, tripwire, capsys)
    assert code == 0 and err == ""
    assert "no promise was closed; there is nothing to apply" in out
    assert "git -C" not in out and "CLOSED (machine" not in out and "hardened" not in out
    assert "CLOSED: 0  NOT CLOSED: 2  NOT RUN: 0" in out.splitlines()[-1]


def test_the_cli_does_not_depend_on_the_loader_for_a_closed_state(run_world, real_outcome, tripwire, capsys,
                                                                   monkeypatch):
    """Even a loader that accepts everything cannot make an unclean run print CLOSED."""
    outcome, _plan = real_outcome
    monkeypatch.setattr(cli.hardenrecord, "validate", lambda data: data)
    code, out, err = _run_with(_variant(outcome, **UNCLEAN["an escape and nothing else"]), run_world, tripwire,
                               capsys)
    assert code == 1 and "CLOSED (machine" not in out and "git -C" not in out
