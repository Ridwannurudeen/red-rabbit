"""Candidate slots, slot refusals and git-computed diffs of the planter."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _gitutil import make_repo, patch_id_of, remove_tree
from redrabbit.planter import candidates as cand
from redrabbit.planter.candidates import (
    build_candidates,
    collect_sources,
    compute_diff,
    normalise_edit,
    read_slots,
    seed_slots,
)
from redrabbit.planter.claims import Claim

BASE_A = "def a():\n    return 1\n"
BASE_B = "def b():\n    return 2\n"


def _claim(k: int) -> Claim:
    return Claim(f"candidate-{k}", "other", "reason", f"S1: situation {k}", "quote of words here")


@pytest.fixture
def world():
    made: list[Path] = []

    def make(files: dict[str, str | bytes], per_promise: int = 2):
        repo, _ = make_repo(files)
        store = Path(tempfile.mkdtemp(prefix="rr-test-store-"))
        scratch = Path(tempfile.mkdtemp(prefix="rr-test-scratch-"))
        made.extend([repo, store, scratch])
        copies = collect_sources(repo, store)
        seed_slots(scratch, copies, per_promise)
        return repo, copies, scratch

    yield make
    for p in made:
        remove_tree(p)


def _write(scratch: Path, slot: int, rel: str, data: str | bytes) -> None:
    target = scratch / f"candidate-{slot}" / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)


def _build(copies, scratch, claims=(), faults=None, per_promise=2):
    return build_candidates(1, "AC-1", copies, read_slots(scratch), list(claims), faults or {}, per_promise)


def test_sources_are_collected_and_slots_seeded_with_byte_copies(world):
    repo, copies, scratch = world(
        {"src/a.py": BASE_A.replace("\n", "\r\n"), "src/b.py": BASE_B, "tests/test_a.py": "x\n", "README.md": "r\n"},
        per_promise=3,
    )
    assert copies.seeded
    assert "src/a.py" in copies.paths and "src/b.py" in copies.paths
    assert "tests/test_a.py" not in copies.paths
    for k in (1, 2, 3):
        assert (scratch / f"candidate-{k}" / "src/a.py").read_bytes() == BASE_A.replace("\n", "\r\n").encode()
        assert not (scratch / f"candidate-{k}" / "tests").exists()
    assert _build(copies, scratch, per_promise=3) == []


def test_seed_too_large_seeds_nothing_and_whole_file_creation_still_works(world, monkeypatch):
    monkeypatch.setattr(cand, "SEED_LIMIT_BYTES", 10)
    repo, copies, scratch = world({"src/a.py": BASE_A})
    assert not copies.seeded
    assert not (scratch / "candidate-1").exists()
    _write(scratch, 1, "src/a.py", BASE_A.replace("1", "9"))
    result = _build(copies, scratch, [_claim(1)])
    assert len(result) == 1 and result[0].stage is None
    assert "+    return 9" in result[0].diff_text


def test_narrow_edit_gives_a_diff_that_applies_and_has_a_patch_id(world):
    repo, copies, scratch = world({"src/a.py": BASE_A})
    _write(scratch, 1, "src/a.py", BASE_A.replace("1", "2"))
    (c,) = _build(copies, scratch, [_claim(1)])
    assert c.stage is None and c.rabbit_id == "p1-AC-1-r1" and c.slot == "candidate-1"
    assert c.diff_text.startswith("diff --git a/src/a.py b/src/a.py\n")
    proc = subprocess.run(
        ["git", "apply", "--check", "-"], cwd=str(repo), input=c.diff_text.encode("utf-8"),
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert patch_id_of(c.diff_text)


def test_slot_above_the_cap_is_refused_with_its_files(world):
    repo, copies, scratch = world({"src/a.py": BASE_A})
    _write(scratch, 3, "src/a.py", "edited\n")
    (c,) = _build(copies, scratch, per_promise=2)
    assert (c.stage, c.fault) == ("slot", "over the per-promise cap")
    assert c.refused_files["src/a.py"] == b"edited\n"


@pytest.mark.parametrize(
    "path, suffix",
    [
        ("tests/test_new.py", " (test file)"),
        (".kiro/specs/x/requirements.md", ""),
        ("setup.cfg", ""),
        ("src/new_module.py", ""),
    ],
)
def test_created_file_is_refused(world, path, suffix):
    repo, copies, scratch = world({"src/a.py": BASE_A})
    _write(scratch, 1, path, "x = 1\n")
    _write(scratch, 1, "src/a.py", BASE_A.replace("1", "2"))
    (c,) = _build(copies, scratch, [_claim(1)])
    assert c.stage == "slot"
    assert c.fault == f"creates a file: {path}{suffix}"
    assert c.refused_files[path] == b"x = 1\n"
    assert "src/a.py" in c.refused_files


def test_file_over_the_size_cap_is_refused(world, monkeypatch):
    monkeypatch.setattr(cand, "MAX_SLOT_FILE_BYTES", 50)
    repo, copies, scratch = world({"src/a.py": BASE_A})
    _write(scratch, 1, "src/a.py", "x = 1\n" * 40)
    (c,) = _build(copies, scratch, [_claim(1)])
    assert (c.stage, c.fault) == ("slot", "slot file too large")


def test_changed_slot_without_claim_and_claim_without_change(world):
    repo, copies, scratch = world({"src/a.py": BASE_A})
    _write(scratch, 1, "src/a.py", BASE_A.replace("1", "2"))
    (c,) = _build(copies, scratch)
    assert (c.stage, c.fault) == ("slot", "no claim for this candidate")
    assert "src/a.py" in c.refused_files


def test_claim_on_unchanged_slot_is_no_change(world):
    repo, copies, scratch = world({"src/a.py": BASE_A})
    (c,) = _build(copies, scratch, [_claim(2)])
    assert (c.stage, c.fault, c.k) == ("slot", "no change", 2)


def test_crlf_base_overwritten_with_lf_text_keeps_crlf_and_stays_narrow(world):
    base = "one = 1\r\ntwo = 2\r\nthree = 3\r\n"
    repo, copies, scratch = world({"src/a.py": base})
    _write(scratch, 1, "src/a.py", "one = 1\ntwo = 5\nthree = 3\n")
    (c,) = _build(copies, scratch, [_claim(1)])
    assert c.stage is None
    body = c.diff_text.split("@@", 2)[2]
    assert "-two = 2\r\n" in body and "+two = 5\r\n" in body
    assert body.count("\n") <= 6
    # an LF rewrite with no real change is no change
    _write(scratch, 1, "src/a.py", "one = 1\ntwo = 2\nthree = 3\n")
    (d,) = _build(copies, scratch, [_claim(1)])
    assert (d.stage, d.fault) == ("slot", "no change")


def test_file_without_final_newline_stays_without_one(world):
    repo, copies, scratch = world({"src/a.py": "x = 1\ny = 2"})
    _write(scratch, 1, "src/a.py", "x = 1\ny = 3\n")
    (c,) = _build(copies, scratch, [_claim(1)])
    assert c.stage is None
    assert c.diff_text.count("\\ No newline at end of file") == 2


def test_normalise_edit_examples():
    assert normalise_edit(b"a\r\nb\r\n", b"a\nc\n") == b"a\r\nc\r\n"
    assert normalise_edit(b"a\nb\n", b"a\r\nc\r\n") == b"a\nc\n"
    assert normalise_edit(b"a\r\nb\n", b"a\nc\r\n") == b"a\nc\r\n"  # mixed base: endings untouched
    assert normalise_edit(b"a\nb", b"a\nc\n") == b"a\nc"
    assert normalise_edit(b"a\nb\n", b"a\nc") == b"a\nc\n"


def test_compute_diff_kinds():
    same = compute_diff({"x.py": (b"a\n", b"a\n")})
    assert same.kind == "no change"
    diff = compute_diff({"x.py": (b"a\n", b"b\n")})
    assert diff.kind == "diff" and diff.text.startswith("diff --git a/x.py b/x.py\n")


# Feature: planter, Property 21: A computed diff reproduces the edit
# **Validates: Requirements 9.17, 16.4**
_LINES = st.lists(st.text(alphabet="abc xyz=1_", min_size=0, max_size=8), min_size=1, max_size=6)


@settings(max_examples=10, deadline=None)
@given(
    base_lines=_LINES,
    edit_lines=_LINES,
    base_eol=st.sampled_from(["\n", "\r\n"]),
    edit_eol=st.sampled_from(["\n", "\r\n"]),
    base_final=st.booleans(),
    edit_final=st.booleans(),
)
def test_computed_diff_reproduces_the_normalised_edit(
    base_lines, edit_lines, base_eol, edit_eol, base_final, edit_final
):
    base = base_eol.join(base_lines).encode() + (base_eol.encode() if base_final else b"")
    edit = edit_eol.join(edit_lines).encode() + (edit_eol.encode() if edit_final else b"")
    normalised = normalise_edit(base, edit)
    work = Path(tempfile.mkdtemp(prefix="rr-test-p21-"))
    try:
        result = compute_diff({"f.txt": (base, normalised)}) if normalised != base else None
        if result is None:
            assert compute_diff({"f.txt": (base, normalised)}).kind == "no change"
            return
        assert result.kind == "diff"
        (work / "f.txt").write_bytes(base)
        proc = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "apply", "-"], cwd=str(work), input=result.text.encode("utf-8"), capture_output=True
        )
        assert proc.returncode == 0, proc.stderr
        assert (work / "f.txt").read_bytes() == normalised
    finally:
        remove_tree(work)


# Feature: planter, Property 11: The claim parser is total and fails closed (slot half)
# **Validates: Requirements 9.10, 9.16**
# Git computes each live diff, so this test uses max_examples=10 as the technology rules require.
_STATE = st.sampled_from(["unchanged", "edited", "created", "created_test"])


@settings(max_examples=10, deadline=None)
@given(
    slots=st.dictionaries(st.integers(1, 4), st.tuples(_STATE, st.booleans()), max_size=4),
    extra_claims=st.sets(st.integers(1, 4), max_size=2),
)
def test_slot_refusals_match_the_rules(slots, extra_claims):
    per_promise = 2
    repo, _ = make_repo({"src/a.py": BASE_A, "src/b.py": BASE_B})
    store = Path(tempfile.mkdtemp(prefix="rr-test-store-"))
    scratch = Path(tempfile.mkdtemp(prefix="rr-test-scratch-"))
    try:
        copies = collect_sources(repo, store)
        seed_slots(scratch, copies, per_promise)
        claims: dict[int, Claim] = {}
        expected: dict[int, tuple[str | None, str | None]] = {}
        for k in set(slots) | extra_claims:
            state, has_claim = slots.get(k, ("unchanged", False))
            if k in extra_claims:
                has_claim = True
            if k in slots:
                if k > per_promise:
                    _write(scratch, k, "src/a.py", "edited\n")
                elif state == "edited":
                    _write(scratch, k, "src/a.py", BASE_A.replace("1", "7"))
                elif state == "created":
                    _write(scratch, k, "src/new.py", "x\n")
                elif state == "created_test":
                    _write(scratch, k, "tests/test_n.py", "x\n")
            if has_claim:
                claims[k] = _claim(k)
            if k > per_promise:
                expected[k] = ("slot", "over the per-promise cap")
            elif state in ("created", "created_test") and k in slots:
                path = "src/new.py" if state == "created" else "tests/test_n.py"
                tail = " (test file)" if state == "created_test" else ""
                expected[k] = ("slot", f"creates a file: {path}{tail}")
            elif state == "edited" and k in slots:
                expected[k] = (None, None) if has_claim else ("slot", "no claim for this candidate")
            elif has_claim:
                expected[k] = ("slot", "no change")
        got = build_candidates(1, "AC-1", copies, read_slots(scratch), list(claims.values()), {}, per_promise)
        assert {c.k: (c.stage, c.fault) for c in got} == expected
        for c in got:
            if c.stage is None:
                assert c.diff_text and c.k <= per_promise
    finally:
        remove_tree(repo)
        remove_tree(store)
        remove_tree(scratch)
