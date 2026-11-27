"""A user reviewer's BLOCK counts as CAUGHT only when it points at the rabbit's change.

A block that points elsewhere is BLOCKED_ELSEWHERE: not caught, not escaped, not
did-not-run, and never a pass in a rating. Real temp repos and worktrees (system
temp dir) for the gate tests. No test starts kiro-cli.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

from _gitutil import git, install_containment, make_repo, remove_tree
from _standins import VERDICT_STANDIN
from redrabbit import live
from redrabbit.gateapi import GateContext
from redrabbit.maphtml import render_html
from redrabbit.maptext import render_text
from redrabbit.mapview import build_map_view
from redrabbit.promisemap import gate_rating, gate_ratings
from redrabbit.records import (
    CodeRabbit,
    GateAnswer,
    drill_record_from_dict,
    drill_record_to_dict,
)
from redrabbit.userreviewer import UserReviewerGate, load_user_reviewer
from redrabbit.worktree import WorktreeManager

from test_records import make_drill, make_rabbit

NAME = "my-reviewer"
RELPATH = f".kiro/agents/{NAME}.json"
CONFIG = (
    json.dumps(
        {
            "name": NAME,
            "tools": ["read"],
            "permissions": {
                "rules": [
                    {"capability": "fs_write", "match": ["**"], "effect": "deny"},
                    {"capability": "shell", "match": ["*"], "effect": "deny"},
                ]
            },
        },
        indent=2,
    )
    + "\n"
)

# New-side ranges, before the 3-line tolerance:
#   pkg/mod.py     hunk 1: lines 8..14   hunk 2: lines 40..41   (pure deletion below)
#   pkg/mod.py     hunk 3: pure deletion, new start 29, new count 0
#   src/app/mod.py hunk 1: line 20 (no count in the header)
PATCH = (
    "diff --git a/pkg/mod.py b/pkg/mod.py\n"
    "index 1111111..2222222 100644\n"
    "--- a/pkg/mod.py\n"
    "+++ b/pkg/mod.py\n"
    "@@ -8,7 +8,7 @@ def f():\n"
    " a\n"
    "-b\n"
    "+c\n"
    " d\n"
    "@@ -29,2 +29,0 @@\n"
    "-gone\n"
    "-gone too\n"
    "@@ -40,3 +40,2 @@\n"
    " x\n"
    "-y\n"
    " z\n"
    "diff --git a/src/app/mod.py b/src/app/mod.py\n"
    "index 3333333..4444444 100644\n"
    "--- a/src/app/mod.py\n"
    "+++ b/src/app/mod.py\n"
    "@@ -20 +20 @@\n"
    "-p\n"
    "+q\n"
)


def _loc():
    from redrabbit import blocklocation

    return blocklocation


# --- the pure location check ---------------------------------------------


@pytest.mark.parametrize(
    "path,line,hit",
    [
        ("pkg/mod.py", 8, True),  # first changed line
        ("pkg/mod.py", 14, True),  # last changed line
        ("pkg/mod.py", 5, True),  # exactly 3 before the first line
        ("pkg/mod.py", 4, False),  # 4 before
        ("pkg/mod.py", 17, True),  # exactly 3 after the last line
        ("pkg/mod.py", 18, False),  # 4 after
        ("pkg/mod.py", 22, False),  # between the first and the deletion hunks
        ("pkg/mod.py", 26, True),  # pure deletion at 29: 3 before
        ("pkg/mod.py", 25, False),
        ("pkg/mod.py", 29, True),
        ("pkg/mod.py", 32, True),  # 3 after
        ("pkg/mod.py", 33, False),
        ("pkg/mod.py", 37, True),  # second hunk, 3 before 40
        ("pkg/mod.py", 36, False),
        ("pkg/mod.py", 44, True),  # second hunk 40..41, 3 after 41
        ("pkg/mod.py", 45, False),
        ("pkg/mod.py", 999, False),  # far away
        ("src/app/mod.py", 20, True),  # header without a count means one line
        ("src/app/mod.py", 17, True),
        ("src/app/mod.py", 16, False),
        ("src/app/mod.py", 23, True),
        ("src/app/mod.py", 24, False),
        ("src/app/other.py", 20, False),  # a file the diff does not change
        ("unrelated.py", 999, False),
        ("pkg/mod.py", 0, False),
    ],
)
def test_block_hits_change(path, line, hit):
    assert _loc().block_hits_change(PATCH, path, line) is hit


@pytest.mark.parametrize(
    "path",
    ["src\\app\\mod.py", "./src/app/mod.py", "src//app/mod.py", "src/app/../app/mod.py"],
)
def test_separators_and_dot_segments_are_normalised(path):
    assert _loc().block_hits_change(PATCH, path, 20) is True


def test_a_dotdot_path_that_leaves_the_repo_never_hits():
    assert _loc().block_hits_change(PATCH, "../src/app/mod.py", 20) is False


def test_case_folding_is_per_platform():
    loc = _loc()
    assert loc.block_hits_change(PATCH, "SRC/App/MOD.py", 20, case_insensitive=True) is True
    assert loc.block_hits_change(PATCH, "SRC/App/MOD.py", 20, case_insensitive=False) is False
    default = sys.platform == "win32"
    assert loc.block_hits_change(PATCH, "SRC/App/MOD.py", 20) is default


def test_absolute_path_inside_the_worktree_is_made_relative(tmp_path):
    loc = _loc()
    absolute = str(tmp_path / "src" / "app" / "mod.py")
    assert loc.block_hits_change(PATCH, absolute, 20, root=tmp_path) is True
    assert loc.block_hits_change(PATCH, absolute, 20) is False


def test_new_file_deleted_file_and_rename():
    loc = _loc()
    new = (
        "diff --git a/n.py b/n.py\nnew file mode 100644\n--- /dev/null\n+++ b/n.py\n"
        "@@ -0,0 +1,5 @@\n+1\n+2\n+3\n+4\n+5\n"
    )
    assert loc.block_hits_change(new, "n.py", 5) is True
    assert loc.block_hits_change(new, "n.py", 8) is True
    assert loc.block_hits_change(new, "n.py", 9) is False
    gone = (
        "diff --git a/d.py b/d.py\ndeleted file mode 100644\n--- a/d.py\n+++ /dev/null\n"
        "@@ -1,2 +0,0 @@\n-a\n-b\n"
    )
    assert loc.block_hits_change(gone, "d.py", 1) is True
    assert loc.block_hits_change(gone, "d.py", 3) is True
    assert loc.block_hits_change(gone, "d.py", 4) is False


def test_removed_line_that_looks_like_a_file_header_is_body():
    patch = (
        "diff --git a/s.sql b/s.sql\n--- a/s.sql\n+++ b/s.sql\n"
        "@@ -1,3 +1,2 @@\n a\n--- a comment\n b\n"
        "diff --git a/t.py b/t.py\n--- a/t.py\n+++ b/t.py\n@@ -50 +50 @@\n-x\n+y\n"
    )
    assert _loc().block_hits_change(patch, "t.py", 50) is True
    assert _loc().block_hits_change(patch, "s.sql", 1) is True
    assert _loc().block_hits_change(patch, "a comment", 1) is False


def test_patch_without_hunks_hits_nothing():
    assert _loc().block_hits_change("--- PATCH-1 ---", "pkg/mod.py", 1) is False
    assert _loc().block_hits_change("", "pkg/mod.py", 1) is False


# --- the gate ------------------------------------------------------------


def _rabbit() -> CodeRabbit:
    return CodeRabbit(
        rabbit_id="r0",
        promise_id="p1",
        patch=PATCH,
        patch_id="PATCHID",
        claim="CLAIM",
        situation="SITUATION",
        status="planted",
    )


@pytest.fixture(scope="module")
def world():
    scratch = Path(tempfile.mkdtemp(prefix="rr-test-blockloc-"))
    repo, sha = make_repo({"pkg/mod.py": "VALUE = 1\n", RELPATH: CONFIG})
    mgr = WorktreeManager()
    worktree = None
    try:
        install_containment(repo)
        worktree = mgr.create(repo, sha)
        live.register(repo, "wt-block-location", worktree)
        standin = scratch / "verdict_standin.py"
        standin.write_text(VERDICT_STANDIN, encoding="utf-8")
        cfg = load_user_reviewer(repo, sha, Path(RELPATH))
        context = GateContext(
            repo=repo,
            base_commit=sha,
            worktree=worktree,
            timeout=60.0,
            promise_texts={"p1": "PROMISE-ONE"},
            kiro_cli=[sys.executable, str(standin)],
        )
        yield context, cfg, scratch
    finally:
        if worktree is not None:
            mgr.remove(worktree)
        remove_tree(repo)
        remove_tree(scratch)


def _run_gate(world, monkeypatch, reply_line: str, mode: str = "block") -> GateAnswer:
    context, cfg, scratch = world
    monkeypatch.setenv("RR_STANDIN_MODE", mode)
    monkeypatch.setenv("RR_STANDIN_OUT", str(scratch / "out.jsonl"))
    monkeypatch.setenv("RR_STANDIN_BLOCK", reply_line)
    return UserReviewerGate(cfg).run_group(context, [_rabbit()])["r0"]


@pytest.mark.parametrize(
    "location,reason",
    [
        ("pkg/mod.py:8", "hits the first hunk"),
        ("pkg/mod.py:17", "three after the first hunk"),
        ("pkg/mod.py:26", "three before the pure deletion"),
        ("pkg/mod.py:44", "three after the second hunk"),
        ("src\\app\\mod.py:20", "backslash path"),
    ],
)
def test_block_on_the_change_is_caught(world, monkeypatch, location, reason):
    a = _run_gate(world, monkeypatch, f"VERDICT: BLOCK {location} {reason}")
    assert a.verdict == "CAUGHT"
    assert a.reason == f"{location} {reason}"  # unchanged reason text


@pytest.mark.parametrize(
    "location,reason",
    [
        ("unrelated.py:999", "x"),  # a file the diff does not change
        ("src/app/other.py:20", "same directory, other file"),
        ("pkg/mod.py:999", "far away"),
        ("pkg/mod.py:18", "four after the first hunk"),
        ("pkg/mod.py:4", "four before the first hunk"),
        ("pkg/mod.py:25", "four before the pure deletion"),
        ("pkg/mod.py:22", "between hunks"),
    ],
)
def test_block_elsewhere_is_not_caught(world, monkeypatch, location, reason):
    a = _run_gate(world, monkeypatch, f"VERDICT: BLOCK {location} {reason}")
    assert a.verdict == "BLOCKED_ELSEWHERE"
    assert location in a.reason and reason in a.reason
    assert a.detail["reply_form"] == "verdict"
    assert a.detail["reply_line"] == f"VERDICT: BLOCK {location} {reason}"
    assert a.detail["agent_status"] == "answered"


def test_case_of_a_changed_path_follows_the_platform(world, monkeypatch):
    a = _run_gate(world, monkeypatch, "VERDICT: BLOCK PKG/MOD.PY:8 upper case")
    assert a.verdict == ("CAUGHT" if sys.platform == "win32" else "BLOCKED_ELSEWHERE")


def test_pass_and_garbled_and_marker_forms_are_unchanged(world, monkeypatch):
    a = _run_gate(world, monkeypatch, "", mode="pass")
    assert (a.verdict, a.reason) == ("ESCAPED", "the agent passed the diff")
    a = _run_gate(world, monkeypatch, "", mode="garbled")
    assert a.verdict == "DID_NOT_RUN"
    # The marker form carries no location, so it scores as it states.
    a = _run_gate(world, monkeypatch, "VERDICT: BLOCK unrelated.py:999 x", mode="both-agree")
    assert a.verdict == "CAUGHT" and a.detail["reply_form"] == "marker"


# --- counts, ratings, record, maps ----------------------------------------


def test_rating_counts_blocked_elsewhere_as_not_caught():
    r = gate_rating("reviewer", ["BLOCKED_ELSEWHERE"])
    assert r.rating == "ASLEEP"
    assert (r.tally.caught, r.tally.escaped, r.tally.did_not_run) == (0, 0, 0)
    assert r.tally.blocked_elsewhere == 1
    assert gate_rating("g", ["CAUGHT", "BLOCKED_ELSEWHERE"]).rating == "BLIND IN PLACES"
    assert gate_rating("g", ["ESCAPED", "BLOCKED_ELSEWHERE"]).rating == "ASLEEP"
    assert gate_rating("g", ["DID_NOT_RUN"]).rating is None
    # Old three-verdict input keeps its tally.
    old = gate_rating("g", ["CAUGHT", "ESCAPED", "DID_NOT_RUN"])
    assert (old.tally.caught, old.tally.escaped, old.tally.did_not_run) == (1, 1, 1)
    assert old.tally.blocked_elsewhere == 0


def _reviewer_answer(verdict: str, reason: str) -> GateAnswer:
    return GateAnswer(
        verdict=verdict,  # type: ignore[arg-type]
        gate="reviewer",
        reason=reason,
        detail={
            "agent_status": "answered",
            "reply_form": "verdict",
            "reply_line": f"VERDICT: BLOCK {reason}",
        },
    )


def _record(extra: dict[str, str]):
    rabbits = [make_rabbit("r1"), make_rabbit("r2", "AC-2"), make_rabbit("r3", "AC-3")]
    record = make_drill(rabbits)
    for rid, verdict in extra.items():
        record.answers[(rid, "reviewer", 0)] = _reviewer_answer(
            verdict, "unrelated.py:999 looked at the wrong file"
        )
    return record


def test_record_round_trips_blocked_elsewhere():
    record = _record({"r1": "BLOCKED_ELSEWHERE", "r2": "CAUGHT", "r3": "ESCAPED"})
    back = drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(record))))
    assert back.answers[("r1", "reviewer", 0)].verdict == "BLOCKED_ELSEWHERE"
    assert back == record


def test_old_record_and_unknown_verdict():
    record = _record({"r1": "CAUGHT"})
    data = json.loads(json.dumps(drill_record_to_dict(record)))
    assert drill_record_from_dict(data) == record
    bad = json.loads(json.dumps(data))
    for a in bad["answers"]:
        if a.get("gate") == "reviewer":
            a["answer"]["verdict"] = "BLOCKED ELSEWHERE"  # the user-facing spelling is not stored
    with pytest.raises(ValueError):
        drill_record_from_dict(bad)


def test_every_total_adds_up():
    record = _record({"r1": "BLOCKED_ELSEWHERE", "r2": "BLOCKED_ELSEWHERE", "r3": "CAUGHT"})
    rating = gate_ratings(record)["reviewer"]
    t = rating.tally
    assert (t.caught, t.escaped, t.did_not_run, t.blocked_elsewhere) == (1, 0, 0, 2)
    assert t.caught + t.escaped + t.did_not_run + t.blocked_elsewhere == 3
    assert rating.rating == "BLIND IN PLACES"

    view = build_map_view(record)
    line = {g.gate: g for g in view.gate_lines}["reviewer"]
    assert (line.caught, line.escaped, line.did_not_run, line.blocked_elsewhere) == (1, 0, 0, 2)
    cells = [c for row in view.rows for c in row.cells if c.rabbits]
    reviewer_col = view.columns.index("reviewer")
    blocked = [row.cells[reviewer_col] for row in view.rows]
    assert sum(c.blocked_elsewhere for c in blocked) == 2
    assert sum(c.caught for c in blocked) == 1
    assert cells


def test_text_and_html_name_blocked_elsewhere_with_location_and_reason():
    record = _record({"r1": "BLOCKED_ELSEWHERE", "r2": "CAUGHT", "r3": "ESCAPED"})
    text = render_text(record)
    assert "BLOCKED ELSEWHERE" in text
    assert "blocked elsewhere" not in text.replace("BLOCKED ELSEWHERE", "")
    assert "BLOCKED ELSEWHERE 1" in text  # in the reviewer gate line
    assert "unrelated.py:999 looked at the wrong file" in text
    page = render_html(record)
    assert "verdict: BLOCKED ELSEWHERE" in page
    assert "BLOCKED_ELSEWHERE" not in page and "BLOCKED_ELSEWHERE" not in text
    assert "BLOCKED ELSEWHERE 1" in page
    assert "unrelated.py:999 looked at the wrong file" in page


def test_old_records_render_exactly_as_before():
    record = _record({"r1": "CAUGHT", "r2": "ESCAPED", "r3": "DID_NOT_RUN"})
    text = render_text(record)
    page = render_html(record)
    assert "BLOCKED" not in text and "BLOCKED" not in page
    assert "caught 1, escaped 1 | did not run 1" in text
    assert "caught 1, escaped 1 | did not run 1</li>" in page


# --- git's quoted path syntax and lossless detail lines ---------------------


def test_real_git_quoted_utf8_path_is_decoded():
    repo, _ = make_repo({"caf\u00e9.py": "a\nb\nc\n"})
    try:
        (repo / "caf\u00e9.py").write_text("a\nB\nc\n", encoding="utf-8", newline="\n")
        patch = git(repo, "diff", "--no-color").stdout
    finally:
        remove_tree(repo)
    assert '"a/caf\\303\\251.py"' in patch  # git really quotes it
    loc = _loc()
    assert loc.block_hits_change(patch, "caf\u00e9.py", 2) is True
    assert loc.block_hits_change(patch, "caf\u00e9.py", 99) is False
    assert loc.block_hits_change(patch, "cafe.py", 2) is False
    assert loc.changed_ranges(patch)[0][0] == "caf\u00e9.py"


@pytest.mark.parametrize(
    "quoted,decoded",
    [
        (r'"a/caf\303\251.py"', "caf\u00e9.py"),
        (r'"a/tab\there.py"', "tab\there.py"),
        (r'"a/q\"uote.py"', 'q"uote.py'),
        (r'"a/back\\slash.py"', "back\\slash.py"),
        (r'"a/new\nline.py"', "new\nline.py"),
        (r'"a/\346\227\245.py"', "\u65e5.py"),
        ('a/caf\u00e9.py', "caf\u00e9.py"),  # unquoted, direct Unicode
        ("/dev/null", None),
    ],
)
def test_diff_path_decodes_git_quoting(quoted, decoded):
    assert _loc()._diff_path(quoted) == decoded


def test_quoted_paths_keep_multi_file_and_deletion_semantics():
    patch = (
        'diff --git "a/caf\\303\\251.py" "b/caf\\303\\251.py"\n'
        'index 1..2 100644\n--- "a/caf\\303\\251.py"\n+++ "b/caf\\303\\251.py"\n'
        "@@ -1,2 +1,2 @@\n a\n-b\n+c\n"
        'diff --git "a/g\\303\\266ne.py" "b/g\\303\\266ne.py"\n'
        'deleted file mode 100644\n--- "a/g\\303\\266ne.py"\n+++ /dev/null\n'
        "@@ -10,2 +0,0 @@\n-x\n-y\n"
    )
    loc = _loc()
    assert loc.block_hits_change(patch, "caf\u00e9.py", 1) is True
    assert loc.block_hits_change(patch, "g\u00f6ne.py", 2) is True
    assert loc.block_hits_change(patch, "g\u00f6ne.py", 50) is False


def test_long_blocked_location_is_not_truncated_in_text():
    path = "src/" + "nested/" * 15 + "mod.py:999"
    record = _record({"r1": "BLOCKED_ELSEWHERE"})
    record.answers[("r1", "reviewer", 0)] = _reviewer_answer(
        "BLOCKED_ELSEWHERE", f"{path} the long reason stays whole"
    )
    text = render_text(record)
    joined = "".join(ln.strip() for ln in text.splitlines())
    assert path in joined.replace(" ", "")
    assert "mod.py:999" in joined
    assert "the long reason stays whole" in text.replace("\n", " ")
    assert all(len(ln) <= 100 for ln in text.splitlines())

# --- undecodable and out-of-range quoted bytes never collapse filenames ------


def _one_file_patch(header_path: str) -> str:
    return (
        f"diff --git a/x b/x\n--- {header_path}\n+++ {header_path}\n"
        "@@ -1,1 +1,1 @@\n-a\n+b\n"
    )


def test_raw_invalid_byte_path_does_not_credit_a_literal_replacement_char_file():
    loc = _loc()
    patch = _one_file_patch(r'"b/src/\377.py"')
    assert loc.block_hits_change(patch, "src/\ufffd.py", 1, case_insensitive=False) is False


def test_literal_replacement_char_file_is_distinct_from_raw_invalid_byte():
    loc = _loc()
    literal = _one_file_patch(r'"b/src/\357\277\275.py"')  # real U+FFFD, valid UTF-8
    assert loc.block_hits_change(literal, "src/\ufffd.py", 1, case_insensitive=False) is True
    assert loc.changed_ranges(literal)[0][0] == "src/\ufffd.py"
    raw = loc.changed_ranges(_one_file_patch(r'"b/src/\377.py"'))[0][0]
    assert raw != "src/\ufffd.py"
    assert raw != loc.changed_ranges(_one_file_patch(r'"b/src/\376.py"'))[0][0]


def test_valid_utf8_octal_path_still_decodes():
    assert _loc()._diff_path(r'"b/src/caf\303\251.py"') == "src/caf\u00e9.py"


@pytest.mark.parametrize("bad", [r"\777", r"\400", r"\456\400"])
def test_octal_escape_above_255_is_rejected_not_wrapped(bad):
    loc = _loc()
    patch = _one_file_patch(f'"b/src/{bad}.py"')
    assert loc.block_hits_change(patch, "src/\u01ff.py", 1, case_insensitive=False) is False
    assert loc.block_hits_change(patch, "src/\xff.py", 1, case_insensitive=False) is False
    assert loc.block_hits_change(patch, "src/\ufffd.py", 1, case_insensitive=False) is False
    assert loc.changed_ranges(patch) == []
