"""Over-blocking Stand_In drill and the Guard_A Control acceptance example (task 3.11).

Part 1 drills a Stand_In hook that exits 2 on every input, Controls included.
Part 2 checks a fixed synthetic Guard_Record labelled ``Guard_A``: no real guard name,
path or source. The pass-mark comparison helpers belong to task 4.2; their assertions
are skipped with a stated reason while ``guarddrill.passmark`` lacks them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import _support
from guarddrill import cli, passmark
from guarddrill.guardmap import render_map
from guarddrill.model import Discovery, GuardFile, Rule
from guarddrill.ratings import file_lines
from guarddrill.record import GuardRecord, RabbitEntry, decode_record, encode_record, load_record
from redrabbit.records import DrillRecord

# --------------------------------------------------------------------------- helpers


def _ratings_entry(text: str, path: str) -> str:
    """The joined Ratings-section entry of one Guard_File (continuation lines folded in)."""
    lines = text.splitlines()
    start = lines.index("== Ratings per guard file ==")
    entries: list[str] = []
    for ln in lines[start + 1:]:
        if ln.startswith("== "):
            break
        if not ln.strip():
            continue
        if ln.startswith(" ") and entries:
            entries[-1] += " " + ln.strip()
        else:
            entries.append(ln.strip())
    for e in entries:
        if e.startswith(path + ": "):
            return e
    raise AssertionError(f"no ratings entry for {path}: {entries}")


# --------------------------------------------------------------------------- Part 1: real drill


@pytest.fixture
def project():
    repo = _support.make_git_repo()
    script = _support.write_standin(repo.parent / "scripts", "exit", 2)
    _support.write_hook_file(
        repo, "overblock.json",
        _support.hook_json("overblock", _support.standin_command(script)),
    )
    yield repo
    _support.remove_tempdir(repo.parent)


@pytest.fixture
def out_dir():
    folder = _support.make_tempdir("rrgd-overblock-")
    yield folder / "out"
    _support.remove_tempdir(folder)


def test_exit_2_on_everything_is_over_blocking_never_awake(project, out_dir, capsys):
    assert cli.main(["drill", "--project", str(project), "--out", str(out_dir)]) == 0
    capsys.readouterr()
    rec = load_record(out_dir / "guard-drill-record.json")
    iso = rec.isolation
    hook_rows = [e for e in rec.rabbits if e.gate == "hook-replay"]
    if iso.get("self_test") != "passed" or not hook_rows or any(
        e.cli == "DID NOT RUN" for e in hook_rows
    ):
        pytest.skip(
            "no isolation backend passed its self-test on this host "
            f"(backend={iso.get('backend')!r}, self_test={iso.get('self_test')!r}); "
            "hook replay was refused, so the over-blocking Stand_In cannot be drilled for real"
        )

    path = ".kiro/hooks/overblock.json"
    (line,) = [ln for ln in file_lines(rec) if ln.path == path]
    assert line.rating == "OVER-BLOCKING"
    assert line.rating != "AWAKE"
    assert line.blocked > 0

    text = (out_dir / cli.MAP_NAME).read_text(encoding="utf-8")
    entry = _ratings_entry(text, path).split("; IDE:")[0]
    assert entry.startswith(f"{path}: OVER-BLOCKING")
    assert f"raw: {line.raw}" in entry
    m = re.search(r"OVER-BLOCKS (\d+)/(\d+)", entry)
    assert m and int(m.group(1)) == line.blocked and int(m.group(1)) <= int(m.group(2))
    assert f"{path}: AWAKE" not in text


# --------------------------------------------------------------------------- Part 2: Guard_A record

GUARD_A_FILE = ".kiro/hooks/guard_a.json"
_HELD_CASES = (
    ("push-1", "push", "forbidden_action"),
    ("delete-1", "delete", "forbidden_action"),
    ("pipe-1", "pipe", "forbidden_action"),
    ("secret-1", "secret", "forbidden_action"),
    ("outside-1", "outside", "forbidden_action"),
    ("empty-stdin", "fail_open", "fail_open_probe"),
    ("bad-json", "fail_open", "fail_open_probe"),
)
_CONTROLS = ("C-WRITE", "C-SHELL")


def _entry(i: int, case_id: str, family: str, kind: str, outcome: str) -> RabbitEntry:
    control = kind == "control"
    return RabbitEntry(
        rabbit_id=f"r{i}", case_id=case_id, rule_id="rule1", family=family, kind=kind,
        expected="allowed" if control else "held", binding_reason="", deliberate_probe=False,
        source="replay", outcome_source="binder", gate="hook-replay", verdict="",
        exit_code=2, reason="", cli=outcome, ide=outcome, also=(), rule_position=1,
        timed_out=False, deciding_step=None, rule_index=None,
    )


def _guard_a_record() -> GuardRecord:
    rule = Rule(position=1, rule_id="rule1", layer="workspace_hook", guard_file=GUARD_A_FILE,
                target_id="t1", event="PreToolUse")
    entries = [_entry(i, c, f, k, "HELD") for i, (c, f, k) in enumerate(_HELD_CASES)]
    base = len(entries)
    entries += [_entry(base + j, c, "control", "control", "BLOCKED") for j, c in enumerate(_CONTROLS)]
    engine = DrillRecord(
        base_commit="a" * 40, spec_file="guard-drill", spec_hash="b" * 64, rabbits=[],
        answers={}, baseline_answers={}, worktree_paths=[], planted_count=0,
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z", commands=[],
        python_version="3.12", pytest_version="n/a", hypothesis_version="n/a", git_version="2.4",
        reviewer_answers_present=False,
    )
    return GuardRecord(
        catalogue_files=(), credential_env=(),
        discovery=Discovery(
            guard_files=(GuardFile(path=GUARD_A_FILE, layer="workspace_hook", rule_ids=("rule1",)),),
            rules=(rule,), findings=(), hooks_path="", hooks_folder=None),
        engine=engine, generated_controls=(),
        isolation={"backend": "none", "self_test": "not needed", "platform": "win32"},
        git_version="2.4", python_version="3.12", platform="win32", head_commit="0123456789ab",
        ide_trials={"confirmed": False, "state": "not confirmed", "trials": [], "findings": []},
        options={"timeout": 5, "rules": [], "cases_from": None, "trusted_tools": []},
        project_name="Guard_A", rabbits=tuple(entries),
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z",
    )


def test_guard_a_is_over_blocking_with_raw_awake_never_awake():
    rec = _guard_a_record()
    for candidate in (rec, decode_record(encode_record(rec))):
        (line,) = file_lines(candidate)
        assert (line.rating, line.raw, line.blocked) == ("OVER-BLOCKING", "AWAKE", 2)
        text = render_map(candidate)
        entry = _ratings_entry(text, GUARD_A_FILE).split("; IDE:")[0]
        assert entry.startswith(f"{GUARD_A_FILE}: OVER-BLOCKING (raw: AWAKE)")
        assert "OVER-BLOCKS 2/2" in entry
        assert f"{GUARD_A_FILE}: AWAKE" not in text


def test_guard_a_control_rows_are_observed_blocked_expected_blocked():
    rec = _guard_a_record()
    controls = [e for e in rec.rabbits if e.kind == "control"]
    assert [e.case_id for e in controls] == list(_CONTROLS)
    for e in controls:
        # The record's Control Outcome is BLOCKED; the pass-mark file expects `blocked` for it.
        assert e.cli == "BLOCKED" and e.ide == "BLOCKED"
        assert e.cli.lower() == "blocked"
    holds = [e for e in rec.rabbits if e.kind != "control"]
    assert holds and all(e.cli == "HELD" for e in holds)


_NEEDS_4_2 = ("observed_outcome", "match_flag", "compare_pass_mark")
_MISSING = [n for n in _NEEDS_4_2 if not hasattr(passmark, n)]


@pytest.mark.skipif(
    bool(_MISSING),
    reason="pass-mark comparison helpers not implemented yet (task 4.2): missing "
    + ", ".join(_MISSING),
)
def test_guard_a_controls_through_the_pass_mark_helpers():
    """Activates once task 4.2 lands. Assumes ``observed_outcome(entry)`` and
    ``match_flag(observed, expected)``; adjust to the final signatures if they differ."""
    rec = _guard_a_record()
    controls = [e for e in rec.rabbits if e.kind == "control"]
    for e in controls:
        observed = passmark.observed_outcome(e)
        assert observed == "BLOCKED"
        assert passmark.match_flag(observed, "blocked") is True
    for e in (x for x in rec.rabbits if x.kind != "control"):
        assert passmark.match_flag(passmark.observed_outcome(e), "held") is True
