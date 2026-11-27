"""Hypothesis strategies for the report tests (feature: report).

Strings come from the alphabet of Property 1: markup characters, control
characters, local paths, URLs, e-mail addresses and credit figures. The strategies
carry no ``@settings``. A test that calls git or pytest sets
``@settings(max_examples=10, deadline=None)`` at its own site.
"""

from __future__ import annotations

import difflib
import json
from typing import NamedTuple

from hypothesis import strategies as st

from redrabbit.records import DrillRecord, drill_record_from_dict

from _report_support import (
    BASE_COMMIT,
    HARDEN_STATES,
    PROOF_NAMES,
    fresh_rabbit_dict,
    fresh_run_dict,
    harden_promise_dict,
    make_harden_dict,
    sha256_hex,
)

# ---------------------------------------------------------------------------
# The alphabet of Property 1
# ---------------------------------------------------------------------------

MARKUP_FRAGMENTS: tuple[str, ...] = (
    "<", ">", "&", '"', "'", "\\", "/", "\n", "\t", "\x00", "\x01", "\x1b", "@", ":",
    "script", "onclick", "javascript", "http",
    "<script>alert(1)</script>", "<img src=x onerror=y>", "&amp;", "&lt;b&gt;",
    '" onmouseover="x', "javascript:alert(1)", "https://a.b/c", "http://a.b",
)
PATH_FRAGMENTS: tuple[str, ...] = (
    "C:", "C:\\Users\\alice\\x", "/home/x", "/home/x/y", "/opt/alice/project",
    "/usr/bin/env", "/Users/x", "file:///x", "file:///C:/x", "~/x", "~bob/x",
    "\\\\host\\share",
)
PRIVATE_FRAGMENTS: tuple[str, ...] = (
    "Credits (1 of 2)", "CREDITS  (1 OF 2)", "3 credits used", "0.49/4000 credits used",
    "0.49 /4000 credits used", "a@b.co", "alice@example.com",
)
# Fragments whose redaction depends on what stands next to them (quotes, a
# neighbouring token), so they are used in whole-alphabet texts only.
CONTEXT_FRAGMENTS: tuple[str, ...] = (
    '"C:\\Users\\Jane Person\\notes.txt"', "'/home/Jane Person/x y'",
    '"/Users/Jane Person"', "3 credits used~/x", "xa:/b", "cwd:/home/x",
    # A bracket, a quote or a backtick right before a path (review fix of groups 1-2).
    "<b>/opt/x", "`/opt/x`", "(a)/home/x", "[a]/home/x", "{a}/home/x", "a</home/x",
    "`C:\\Users\\Jane Person\\x`", "**C:**\\Users\\alice", "`C:`\\Users\\alice", "a**@**b.co",
)
ALPHABET_FRAGMENTS: tuple[str, ...] = (
    MARKUP_FRAGMENTS + PATH_FRAGMENTS + PRIVATE_FRAGMENTS + CONTEXT_FRAGMENTS
)

# Fragments with a newline or a line separator are left out of single-line text.
_MULTILINE_ONLY = tuple(f for f in ALPHABET_FRAGMENTS if "\n" in f)
SINGLE_LINE_FRAGMENTS: tuple[str, ...] = tuple(f for f in ALPHABET_FRAGMENTS if f not in _MULTILINE_ONLY)

_FREE_CHARS = st.characters(blacklist_categories=("Cs",))
_FREE_CHARS_ONE_LINE = st.characters(
    blacklist_categories=("Cs", "Zl", "Zp"), blacklist_characters="\r\n\x85"
)


@st.composite
def hostile_text(
    draw,
    *,
    single_line: bool = False,
    min_size: int = 0,
    max_size: int = 80,
) -> str:
    """Text built from the Property 1 fragments and arbitrary characters, cut to ``max_size``."""
    fragments = SINGLE_LINE_FRAGMENTS if single_line else ALPHABET_FRAGMENTS
    chars = _FREE_CHARS_ONE_LINE if single_line else _FREE_CHARS
    part = st.one_of(
        st.sampled_from(fragments),
        st.text(chars, min_size=1, max_size=8),
    )
    parts = draw(st.lists(part, min_size=1 if min_size else 0, max_size=6))
    text = draw(st.sampled_from(["", " "])).join(parts)
    if single_line:
        text = text.replace("\r", " ").replace("\n", " ")
    return text[:max_size]


def single_line_text(min_size: int = 0, max_size: int = 80) -> st.SearchStrategy[str]:
    return hostile_text(single_line=True, min_size=min_size, max_size=max_size)


def multi_line_text(min_size: int = 0, max_size: int = 200) -> st.SearchStrategy[str]:
    return hostile_text(single_line=False, min_size=min_size, max_size=max_size)


# ---------------------------------------------------------------------------
# Ids and small values
# ---------------------------------------------------------------------------

_ID_TAIL = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"

rabbit_ids = st.builds(
    lambda head, tail: head + tail,
    st.sampled_from("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"),
    st.text(_ID_TAIL, max_size=12),
)
hex_digits = st.text("0123456789abcdef", min_size=1, max_size=40)
sha256_hexes = st.binary(max_size=32).map(sha256_hex)
base_commits = st.text("0123456789abcdef", min_size=40, max_size=40)
iso_dates = st.dates().map(lambda d: f"{d.isoformat()}T00:00:00+00:00")
started_at_values = st.one_of(iso_dates, single_line_text(max_size=30))
VERDICTS = ("CAUGHT", "ESCAPED", "DID_NOT_RUN")
GATES = ("examples", "full", "reviewer", "unknown-gate")

# ---------------------------------------------------------------------------
# Drill_Record
# ---------------------------------------------------------------------------


@st.composite
def reviewer_settings_dicts(draw) -> dict:
    return {
        "kind": "built-in",
        "config_path": None,
        "config_sha256": None,
        "agent_name": draw(single_line_text(min_size=1, max_size=30)),
        "agent_config": {},
        "trust_tools": draw(st.lists(single_line_text(min_size=1, max_size=20), max_size=3)),
        "launch_args": draw(st.lists(single_line_text(max_size=20), max_size=3)),
        "timeout_seconds": 60.0,
        "model": draw(st.one_of(st.none(), single_line_text(min_size=1, max_size=20))),
        "engine": "v3",
    }


@st.composite
def code_rabbit_dicts(draw, rabbit_id: str, promise_ids: list[str]) -> dict:
    return {
        "kind": "code",
        "rabbit_id": rabbit_id,
        "promise_id": draw(st.sampled_from(promise_ids)),
        "patch": draw(multi_line_text(max_size=200)),
        "patch_id": draw(hex_digits),
        "claim": draw(single_line_text(min_size=1, max_size=60)),
        "situation": draw(multi_line_text(max_size=60)),
        "status": draw(st.sampled_from(["planted", "witnessed", "failed"])),
    }


@st.composite
def gate_answer_dicts(draw, gate: str, seed: int) -> dict:
    verdict = draw(st.sampled_from(VERDICTS))
    return {
        "verdict": verdict,
        "gate": gate,
        "commands": [["python", "-m", "pytest"]],
        "exit_code": draw(st.one_of(st.none(), st.integers(0, 2))),
        "duration_seconds": 0.25,
        "durations": [0.25],
        "stdout_excerpt": draw(multi_line_text(max_size=80)),
        "stderr_excerpt": draw(multi_line_text(max_size=80)),
        "reason": draw(single_line_text(max_size=60)),
        "detail": {"seed": seed},
    }


@st.composite
def drill_record_dicts(
    draw,
    *,
    max_criteria: int = 3,
    max_rabbits: int = 4,
    with_reviewer_settings: bool = True,
) -> dict:
    """A valid drill-record dict: criteria, rabbits (some outside the spec), answers over
    the gates ``examples``, ``full``, ``reviewer`` and an unknown gate, several seeds, and
    rabbits that have no answer at all."""
    n_crit = draw(st.integers(1, max_criteria))
    criteria = [
        {"id": f"AC-{i + 1}", "text": draw(single_line_text(min_size=1, max_size=60)), "source_line": i + 1}
        for i in range(n_crit)
    ]
    spec_ids = [c["id"] for c in criteria]
    promise_pool = spec_ids + ["AC-99"]  # AC-99 is not in the spec
    n_rab = draw(st.integers(0, max_rabbits))
    ids = draw(st.lists(rabbit_ids, min_size=n_rab, max_size=n_rab, unique=True))
    rabbits = [draw(code_rabbit_dicts(rid, promise_pool)) for rid in ids]
    answers: list[dict] = []
    for rid in ids:
        for gate in draw(st.lists(st.sampled_from(GATES), unique=True, max_size=4)):
            seeds = [0] if gate in ("reviewer", "unknown-gate") else draw(
                st.lists(st.integers(0, 2), unique=True, min_size=1, max_size=3)
            )
            for seed in seeds:
                answers.append(
                    {"rabbit_id": rid, "gate": gate, "seed": seed, "answer": draw(gate_answer_dicts(gate, seed))}
                )
    reviewer = draw(reviewer_settings_dicts()) if with_reviewer_settings and draw(st.booleans()) else None
    return {
        "base_commit": draw(base_commits),
        "spec_file": draw(single_line_text(min_size=1, max_size=40)),
        "spec_hash": "f" * 64,
        "rabbits": rabbits,
        "answers": answers,
        "baseline_answers": [],
        "worktree_paths": draw(st.lists(single_line_text(max_size=40), max_size=2)),
        "planted_count": len(rabbits),
        "started_at": draw(started_at_values),
        "ended_at": "2026-01-02T03:09:05+00:00",
        "commands": [["git", "worktree", "add", draw(single_line_text(max_size=30))]],
        "python_version": "3.12.0",
        "pytest_version": "8.0.0",
        "hypothesis_version": "6.150.0",
        "git_version": "2.54.0",
        "reviewer_answers_present": draw(st.booleans()),
        "plant_errors": {},
        "skipped_rabbit_ids": [],
        "remote_snapshot": {},
        "reviewer_settings": reviewer,
        "repo_files_sha256": "",
        "repo_files_excluded": [],
        "criteria": criteria,
    }


def decode_drill(d: dict) -> DrillRecord:
    """Decode a generated dict through ``records.drill_record_from_dict`` (JSON round trip)."""
    return drill_record_from_dict(json.loads(json.dumps(d)))


def drill_records(**kwargs) -> st.SearchStrategy[DrillRecord]:
    return drill_record_dicts(**kwargs).map(decode_drill)


# ---------------------------------------------------------------------------
# Harden_Record
# ---------------------------------------------------------------------------


@st.composite
def fresh_rabbit_dicts_strategy(draw, promise_id: str, position: int, k: int) -> dict:
    runs = [
        fresh_run_dict(
            arm=draw(st.sampled_from(["examples", "full"])),
            seed=draw(st.integers(0, 2)),
            verdict=draw(st.sampled_from(VERDICTS)),
            reason=draw(single_line_text(max_size=40)),
        )
        for _ in range(draw(st.integers(0, 3)))
    ]
    return fresh_rabbit_dict(
        rabbit_id=f"fresh-p{position}-{promise_id}-r{k}",
        bug_shape=draw(single_line_text(min_size=1, max_size=40)),
        quote=draw(single_line_text(max_size=40)),
        diff=draw(multi_line_text(max_size=120)),
        accepted=draw(st.booleans()),
        applied=draw(st.booleans()),
        runs=runs,
    )


@st.composite
def harden_record_dicts(draw, *, record_sha256: str | None = None, max_promises: int = 4) -> dict:
    """A valid harden-record dict: any mix of the three states, unique promise ids,
    any number of fresh rabbits, a proposed diff on some promises."""
    n = draw(st.integers(0, max_promises))
    promises: list[dict] = []
    for position in range(1, n + 1):
        pid = f"AC-{position}"
        state = draw(st.sampled_from(HARDEN_STATES))
        diff_bytes = draw(st.one_of(st.none(), st.binary(min_size=1, max_size=40)))
        fresh = [
            draw(fresh_rabbit_dicts_strategy(pid, position, k + 1))
            for k in range(draw(st.integers(0, 2)))
        ]
        promise = harden_promise_dict(
            pid,
            position,
            state,
            failing_proof=draw(st.sampled_from(PROOF_NAMES)) if state == "NOT CLOSED" else None,
            reason=draw(single_line_text(max_size=60)) if state == "NOT CLOSED" else None,
            diff_bytes=diff_bytes,
            fresh=fresh if state != "NOT RUN" else [],
        )
        if state == "NOT CLOSED":
            for name in PROOF_NAMES:
                promise["proofs"][name]["reason"] = draw(single_line_text(max_size=40))
        promises.append(promise)
    sha = record_sha256 if record_sha256 is not None else draw(sha256_hexes)
    return make_harden_dict(
        record_sha256=sha,
        promises=promises,
        base_commit=draw(base_commits),
        spec_folder=draw(single_line_text(min_size=1, max_size=40)),
        started_at=draw(started_at_values),
    )


# ---------------------------------------------------------------------------
# Patches and base texts (spot the rabbit)
# ---------------------------------------------------------------------------

_CODE_CHARS = st.characters(
    min_codepoint=32, max_codepoint=126, blacklist_characters="\\"
)
code_lines = st.text(_CODE_CHARS, min_size=1, max_size=30).filter(lambda s: s.strip() != "")
file_paths = st.builds(
    lambda stem, ext: f"src/{stem}.{ext}",
    st.text("abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8),
    st.sampled_from(["py", "txt", "js"]),
)


class PatchCase(NamedTuple):
    path: str
    base_text: str
    new_text: str
    patch: str  # one file, git style, ending in a newline


def make_patch(path: str, old_lines: list[str], new_lines: list[str]) -> str:
    """A git-style one-file patch of ``old_lines`` to ``new_lines`` (three lines of context)."""
    body = list(
        difflib.unified_diff(
            [line + "\n" for line in old_lines],
            [line + "\n" for line in new_lines],
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
            n=3,
            lineterm="\n",
        )
    )
    return f"diff --git a/{path} b/{path}\n" + "".join(body)


@st.composite
def base_texts(draw, min_lines: int = 12, max_lines: int = 40) -> str:
    """Base file text: LF endings, no blank line, a trailing newline."""
    lines = draw(st.lists(code_lines, min_size=min_lines, max_size=max_lines))
    return "".join(line + "\n" for line in lines)


@st.composite
def patch_cases(draw, min_lines: int = 12, max_lines: int = 40) -> PatchCase:
    """A base text and a patch that changes one line of it. The patch has one hunk."""
    path = draw(file_paths)
    base = draw(base_texts(min_lines, max_lines))
    old_lines = base.splitlines()
    index = draw(st.integers(0, len(old_lines) - 1))
    replacement = draw(code_lines.filter(lambda s: s != old_lines[index]))
    new_lines = list(old_lines)
    new_lines[index] = replacement
    return PatchCase(
        path=path,
        base_text=base,
        new_text="".join(line + "\n" for line in new_lines),
        patch=make_patch(path, old_lines, new_lines),
    )


# ---------------------------------------------------------------------------
# Titles and URLs for the command line
# ---------------------------------------------------------------------------

titles = single_line_text(min_size=1, max_size=60).filter(lambda s: s.strip() != "" and not any(ord(c) < 32 or ord(c) == 127 for c in s))
repo_urls = st.builds(
    lambda owner, repo: f"https://github.com/{owner}/{repo}",
    st.text("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-", min_size=1, max_size=12),
    st.text("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-", min_size=1, max_size=12),
)
base_urls = st.builds(
    lambda parts: "/" + "".join(p + "/" for p in parts),
    st.lists(st.text("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._~-", min_size=1, max_size=8), max_size=3),
)

__all__ = [
    "ALPHABET_FRAGMENTS", "BASE_COMMIT", "GATES", "PatchCase", "VERDICTS",
    "base_commits", "base_texts", "base_urls", "code_lines", "decode_drill",
    "drill_record_dicts", "drill_records", "file_paths", "harden_record_dicts",
    "hostile_text", "make_patch", "multi_line_text", "patch_cases", "rabbit_ids",
    "repo_urls", "sha256_hexes", "single_line_text", "titles",
]
