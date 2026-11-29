"""Property and example tests for ``redrabbit.hardener.holes`` (hole selection, pure).

Property 2 of the hardener design. The oracle below is written independently of ``holes.py``:
it reads the rules of Requirements 2.2-2.9 and 2.11 straight from the record.

The record loader of this tree accepts only CAUGHT, ESCAPED and DID_NOT_RUN. ``GateAnswer`` is a
plain dataclass that does not check ``verdict``, so the tests build real ``GateAnswer`` objects
holding the fourth word ``BLOCKED_ELSEWHERE`` or an unknown word directly, with no patching.
"""

from __future__ import annotations

import random

from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.hardener import holes as H
from redrabbit.records import CodeRabbit, DrillRecord, GateAnswer, GuardRabbit, Promise

SPEC_POOL = ["AC-1", "AC-2", "AC-3", "AC-4", "AC-5"]
OUTSIDE_POOL = ["X-1", "X-2"]
GATES = ("examples", "full", "reviewer")
WORDS = [
    "ESCAPED", "ESCAPED", "ESCAPED", "ESCAPED",
    "CAUGHT", "DID_NOT_RUN", "BLOCKED_ELSEWHERE", "escaped", "WEIRD", "",
]
FIXED_REASONS = {
    H.REASON_NOT_IN_SPEC, H.REASON_NOT_TESTED, H.REASON_NO_RABBIT, H.REASON_GATE_DID_NOT_RUN,
    H.REASON_BLOCKED_ELSEWHERE, H.REASON_UNRECOGNISED, H.REASON_NO_ANSWER,
}


# ---------------------------------------------------------------------------
# builders
# ---------------------------------------------------------------------------


def code(rabbit_id: str, promise_id: str) -> CodeRabbit:
    return CodeRabbit(
        rabbit_id=rabbit_id, promise_id=promise_id, patch="", patch_id="ab",
        claim="c", situation="s", status="witnessed",
    )


def guard(rabbit_id: str, promise_id: str) -> GuardRabbit:
    return GuardRabbit(
        rabbit_id=rabbit_id, promise_id=promise_id, claim="c", target_layer="workspace_hook",
        target_id="t", payload={}, probe_kind="forbidden_action",
    )


def answer(word: str, gate: str) -> GateAnswer:
    return GateAnswer(verdict=word, gate=gate)  # type: ignore[arg-type]


def make_record(rabbits, answers, not_tested=None) -> DrillRecord:
    """``answers`` is a list of ``(rabbit_id, gate, seed, word)``."""
    return DrillRecord(
        base_commit="0" * 40, spec_file="s", spec_hash="h", rabbits=list(rabbits),
        answers={(r, g, s): answer(w, g) for r, g, s, w in answers},
        baseline_answers={}, worktree_paths=[], planted_count=len(rabbits),
        started_at="", ended_at="", commands=[], python_version="", pytest_version="",
        hypothesis_version="", git_version="", reviewer_answers_present=False,
        not_tested=dict(not_tested or {}),
    )


def spec(ids) -> list[Promise]:
    return [Promise(id=i, text=f"text {i}", source_line=n + 1) for n, i in enumerate(ids)]


# ---------------------------------------------------------------------------
# independent oracle
# ---------------------------------------------------------------------------


def oracle(record: DrillRecord, raw: dict, promises: list[Promise]):
    """``[(promise_id, position, [escaped rabbit ids], [did_not_run rabbit ids])]`` of the holes."""
    spec_ids = [p.id for p in promises]
    blocked = set(record.not_tested) | set(raw)
    out = []
    for position, pid in enumerate(spec_ids, start=1):
        if pid in blocked:
            continue
        escaped, dnr = [], []
        for r in record.rabbits:
            if not isinstance(r, CodeRabbit) or r.promise_id != pid:
                continue
            words = [a.verdict for k, a in record.answers.items() if k[0] == r.rabbit_id]
            if words and all(w == "ESCAPED" for w in words):
                escaped.append(r.rabbit_id)
            if "DID_NOT_RUN" in words:
                dnr.append(r.rabbit_id)
        if escaped:
            out.append((pid, position, escaped, dnr))
    return out


def summary(selection: H.HoleSelection):
    return [
        (h.promise.id, h.position, [r.rabbit_id for r in h.escaped], list(h.gate_did_not_run))
        for h in selection.holes
    ]


# ---------------------------------------------------------------------------
# strategy
# ---------------------------------------------------------------------------


@st.composite
def scenarios(draw):
    spec_ids = draw(st.lists(st.sampled_from(SPEC_POOL), unique=True, max_size=5))
    promise_pool = SPEC_POOL + OUTSIDE_POOL
    n = draw(st.integers(0, 8))
    rabbits, answers = [], []
    for i in range(n):
        rid = f"r{i}"
        pid = draw(st.sampled_from(promise_pool))
        rabbits.append(guard(rid, pid) if draw(st.booleans()) and draw(st.booleans()) else code(rid, pid))
        words = draw(st.lists(st.sampled_from(WORDS), max_size=4))
        answers += [(rid, GATES[j % 3], j // 3, w) for j, w in enumerate(words)]
    raw = {p: "x" for p in draw(st.lists(st.sampled_from(promise_pool), unique=True, max_size=2))}
    rec_nt = {p: "x" for p in draw(st.lists(st.sampled_from(promise_pool), unique=True, max_size=2))}
    return rabbits, answers, rec_nt, raw, spec(spec_ids)


# ---------------------------------------------------------------------------
# Property 2
# ---------------------------------------------------------------------------


# Feature: hardener, Property 2: Hole selection is exact, ordered and deterministic
# **Validates: Requirements 1.13, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.9**
@settings(max_examples=100)
@given(scenarios())
def test_selection_is_exactly_the_expected_set(sc):
    rabbits, answers, rec_nt, raw, promises = sc
    record = make_record(rabbits, answers, rec_nt)
    selection = H.select_holes(record, raw, promises)
    assert summary(selection) == oracle(record, raw, promises)

    holes = {h.promise.id for h in selection.holes}
    spec_ids = [p.id for p in promises]
    for pid, st_ in selection.status.items():
        assert st_.promise_id == pid
        assert st_.is_hole == (pid in holes)
        if st_.is_hole:
            assert st_.reason == ""
        else:
            assert st_.reason in FIXED_REASONS or st_.reason.startswith("caught by ")
        if pid not in spec_ids:
            assert pid not in holes and st_.reason == H.REASON_NOT_IN_SPEC
        elif pid in set(record.not_tested) | set(raw):
            assert st_.reason == H.REASON_NOT_TESTED
    assert set(spec_ids) <= set(selection.status)
    # Reason words follow the results that are on record, never a guessed one.
    for pid, st_ in selection.status.items():
        words = [
            a.verdict for k, a in record.answers.items()
            for r in record.rabbits
            if isinstance(r, CodeRabbit) and r.rabbit_id == k[0] and r.promise_id == pid
        ]
        if st_.reason == H.REASON_GATE_DID_NOT_RUN:
            assert "DID_NOT_RUN" in words
        if st_.reason.startswith("caught by "):
            assert "CAUGHT" in words
        if st_.reason == H.REASON_BLOCKED_ELSEWHERE:
            assert "BLOCKED_ELSEWHERE" in words
        if st_.reason in (H.REASON_NO_RABBIT, H.REASON_NO_ANSWER):
            assert not words


# Feature: hardener, Property 2: Hole selection is exact, ordered and deterministic
# **Validates: Requirements 2.2, 2.4, 2.9**
@settings(max_examples=100)
@given(scenarios())
def test_escape_needs_a_nonempty_all_escaped_answer_list(sc):
    rabbits, answers, rec_nt, raw, promises = sc
    record = make_record(rabbits, answers, rec_nt)
    for r in rabbits:
        words = [w for rid, _g, _s, w in answers if rid == r.rabbit_id]
        expected = isinstance(r, CodeRabbit) and bool(words) and all(w == "ESCAPED" for w in words)
        assert H.is_escaped(record, r.rabbit_id) is expected
    # a promise holding only rabbits that are not escaped is never a hole
    selection = H.select_holes(record, raw, promises)
    for h in selection.holes:
        assert h.escaped and all(H.is_escaped(record, r.rabbit_id) for r in h.escaped)


# Feature: hardener, Property 2: Hole selection is exact, ordered and deterministic
# **Validates: Requirements 2.8**
@settings(max_examples=100)
@given(scenarios(), st.randoms(use_true_random=False))
def test_order_and_determinism(sc, rnd: random.Random):
    rabbits, answers, rec_nt, raw, promises = sc
    record = make_record(rabbits, answers, rec_nt)
    selection = H.select_holes(record, raw, promises)

    positions = [h.position for h in selection.holes]
    assert positions == sorted(set(positions))
    spec_ids = [p.id for p in promises]
    for h in selection.holes:
        assert spec_ids[h.position - 1] == h.promise.id
        order = [r.rabbit_id for r in rabbits]
        idx = [order.index(r.rabbit_id) for r in h.escaped]
        assert idx == sorted(idx)

    shuffled_answers = list(answers)
    rnd.shuffle(shuffled_answers)
    other = H.select_holes(make_record(rabbits, shuffled_answers, rec_nt), raw, promises)
    assert other.holes == selection.holes
    assert dict(other.status) == dict(selection.status)
    again = H.select_holes(record, raw, promises)
    assert again.holes == selection.holes and dict(again.status) == dict(selection.status)


# Feature: hardener, Property 2: Hole selection is exact, ordered and deterministic
# **Validates: Requirements 1.14, 2.11**
@settings(max_examples=100)
@given(scenarios(), st.data())
def test_partition_is_a_partition_of_the_holes(sc, data):
    rabbits, answers, rec_nt, raw, promises = sc
    selection = H.select_holes(make_record(rabbits, answers, rec_nt), raw, promises)
    named = data.draw(st.lists(st.sampled_from(SPEC_POOL + OUTSIDE_POOL), unique=True, max_size=7))
    selected, unselected = H.partition(selection, named)
    ids = [h.promise.id for h in selection.holes]
    if not named:
        assert [h.promise.id for h in selected] == ids and unselected == ()
    else:
        assert [h.promise.id for h in selected] == [i for i in ids if i in named]
        assert [h.promise.id for h in unselected] == [i for i in ids if i not in named]
    sel_ids = {h.promise.id for h in selected}
    uns_ids = {h.promise.id for h in unselected}
    assert not (sel_ids & uns_ids)
    assert len(selected) + len(unselected) == len(selection.holes)
    assert sel_ids | uns_ids == set(ids)
    for part in (selected, unselected):
        assert [h.position for h in part] == sorted(h.position for h in part)


# ---------------------------------------------------------------------------
# Examples
# ---------------------------------------------------------------------------


def test_did_not_run_rabbit_is_noted_and_never_escaped():
    # AC-1: r1 escaped, r2 has a DID_NOT_RUN answer next to an ESCAPED one.
    record = make_record(
        [code("r1", "AC-1"), code("r2", "AC-1")],
        [("r1", "examples", 0, "ESCAPED"), ("r2", "examples", 0, "ESCAPED"),
         ("r2", "full", 0, "DID_NOT_RUN")],
    )
    sel = H.select_holes(record, {}, spec(["AC-1"]))
    (hole,) = sel.holes
    assert [r.rabbit_id for r in hole.escaped] == ["r1"]
    assert hole.gate_did_not_run == ("r2",)
    # Alone, a DID_NOT_RUN rabbit gives no hole and the note "a gate did not run".
    only = make_record([code("r2", "AC-1")], [("r2", "full", 0, "DID_NOT_RUN")])
    sel = H.select_holes(only, {}, spec(["AC-1"]))
    assert sel.holes == ()
    assert sel.status["AC-1"].reason == "a gate did not run"


def test_not_tested_promise_is_never_a_hole():
    rabbits = [code("r1", "AC-1"), code("r2", "AC-2")]
    answers = [("r1", "examples", 0, "ESCAPED"), ("r2", "examples", 0, "ESCAPED")]
    sel = H.select_holes(make_record(rabbits, answers, {"AC-1": "why"}), {}, spec(["AC-1", "AC-2"]))
    assert [h.promise.id for h in sel.holes] == ["AC-2"]
    assert sel.status["AC-1"].reason == "NOT TESTED"
    sel = H.select_holes(make_record(rabbits, answers), {"AC-2": "raw"}, spec(["AC-1", "AC-2"]))
    assert [h.promise.id for h in sel.holes] == ["AC-1"]
    assert sel.status["AC-2"].reason == "NOT TESTED"


def test_id_outside_the_spec_is_never_a_hole():
    record = make_record([code("r1", "GONE")], [("r1", "examples", 0, "ESCAPED")])
    sel = H.select_holes(record, {}, spec(["AC-1"]))
    assert sel.holes == ()
    assert sel.status["GONE"].reason == "not in the spec"
    assert sel.status["AC-1"].reason == "no rabbit"


def test_caught_and_guard_rabbits_do_not_make_holes():
    record = make_record(
        [code("r1", "AC-1"), code("r2", "AC-1"), guard("g1", "AC-2")],
        [("r1", "examples", 0, "ESCAPED"), ("r1", "full", 0, "CAUGHT"),
         ("r2", "examples", 0, "CAUGHT"), ("g1", "examples", 0, "ESCAPED")],
    )
    sel = H.select_holes(record, {}, spec(["AC-1", "AC-2"]))
    assert sel.holes == ()
    assert sel.status["AC-1"].reason == "caught by examples"
    assert sel.status["AC-2"].reason == "no rabbit"


def test_empty_answer_list_is_never_escaped():
    record = make_record([code("r1", "AC-1")], [])
    assert H.is_escaped(record, "r1") is False
    sel = H.select_holes(record, {}, spec(["AC-1"]))
    assert sel.holes == () and sel.status["AC-1"].reason == "no gate answer"


def test_fourth_and_unknown_words_are_never_escaped_caught_or_did_not_run():
    for word in ("BLOCKED_ELSEWHERE", "WEIRD", "escaped", "Caught", ""):
        record = make_record([code("r1", "AC-1")], [("r1", "reviewer", 0, word)])
        sel = H.select_holes(record, {}, spec(["AC-1"]))
        assert sel.holes == ()
        reason = sel.status["AC-1"].reason
        assert reason not in ("a gate did not run", "NOT TESTED", "no rabbit")
        assert not reason.startswith("caught by ")
        assert H.is_escaped(record, "r1") is False
    blocked = make_record([code("r1", "AC-1")], [("r1", "reviewer", 0, "BLOCKED_ELSEWHERE")])
    assert H.select_holes(blocked, {}, spec(["AC-1"])).status["AC-1"].reason == "blocked elsewhere"
    # an escaped rabbit next to a fourth-word answer is still not escaped
    mixed = make_record(
        [code("r1", "AC-1")],
        [("r1", "examples", 0, "ESCAPED"), ("r1", "reviewer", 0, "BLOCKED_ELSEWHERE")],
    )
    assert H.select_holes(mixed, {}, spec(["AC-1"])).holes == ()


def test_holes_come_in_promise_position_order_not_record_order():
    rabbits = [code("r1", "AC-3"), code("r2", "AC-1"), code("r3", "AC-1")]
    answers = [(r.rabbit_id, "examples", 0, "ESCAPED") for r in rabbits]
    sel = H.select_holes(make_record(rabbits, answers), {}, spec(["AC-1", "AC-2", "AC-3"]))
    assert [(h.promise.id, h.position) for h in sel.holes] == [("AC-1", 1), ("AC-3", 3)]
    assert [r.rabbit_id for r in sel.holes[0].escaped] == ["r2", "r3"]


def _three_hole_selection() -> H.HoleSelection:
    rabbits = [code(f"r{i}", f"AC-{i}") for i in (1, 2, 3)]
    answers = [(r.rabbit_id, "examples", 0, "ESCAPED") for r in rabbits]
    return H.select_holes(make_record(rabbits, answers), {}, spec(["AC-1", "AC-2", "AC-3"]))


def test_partition_empty_one_and_all_but_one_named():
    sel = _three_hole_selection()
    ids = lambda part: [h.promise.id for h in part]  # noqa: E731

    selected, unselected = H.partition(sel, [])
    assert ids(selected) == ["AC-1", "AC-2", "AC-3"] and unselected == ()

    selected, unselected = H.partition(sel, ["AC-2"])
    assert ids(selected) == ["AC-2"] and ids(unselected) == ["AC-1", "AC-3"]

    selected, unselected = H.partition(sel, ["AC-3", "AC-1"])
    assert ids(selected) == ["AC-1", "AC-3"] and ids(unselected) == ["AC-2"]
    assert not set(ids(selected)) & set(ids(unselected))
    assert set(ids(selected)) | set(ids(unselected)) == set(ids(sel.holes))
