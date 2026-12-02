"""The mutation grammar, the admission of an edit, the proposal format of a claim and build_candidates.

Trusted code builds every edit from a proposal (a place and a rule id). These tests pin what the
grammar can build, what it refuses, and that the model cannot place text of its own in a file.
"""

from __future__ import annotations

import ast
import json
import tempfile
from pathlib import Path

import pytest

from _gitutil import make_repo, remove_tree
from redrabbit.planter import mutations as mut
from redrabbit.planter.candidates import build_candidates, collect_sources, read_slots, seed_slots
from redrabbit.planter.claims import Claim, parse_claims
from redrabbit.planter.diffcheck import admit_edit, check_diff
from redrabbit.planter.mutations import Proposal, build_edit, recognise

PATH = "pkg/mod.py"
SRC = (
    "VALUE = 1\n"
    "\n"
    "\n"
    "def read(flag, items):\n"
    "    x = VALUE\n"
    "    if x < 3 and not flag:\n"
    "        return (x + 1) * 2\n"
    "    if flag:\n"
    "        raise KeyError(x)\n"
    "    return True if len(items) == 0 else x\n"
)


def prop(line: int, rule: str, **kw) -> Proposal:
    return Proposal(PATH, line, rule, **kw)


def built(line: int, rule: str, src: str = SRC, **kw) -> str:
    result = build_edit(src.encode("utf-8"), prop(line, rule, **kw))
    assert result.ok, result.reason
    return result.edited.decode("utf-8")


# ----------------------------------------------------------------------- the rules

@pytest.mark.parametrize(
    "line, rule, kw, old, new",
    [
        (1, "change_numeric_literal", {}, "VALUE = 1", "VALUE = 2"),
        (1, "change_numeric_literal", {"value": 7}, "VALUE = 1", "VALUE = 7"),
        (6, "change_numeric_literal", {}, "x < 3", "x < 4"),
        (10, "flip_boolean_literal", {}, "return True if", "return False if"),
        (6, "change_comparison_operator", {}, "x < 3", "x <= 3"),
        (10, "change_comparison_operator", {}, "len(items) == 0", "len(items) != 0"),
        (7, "change_binary_operator", {}, "(x + 1) * 2", "(x + 1) + 2"),
        (7, "change_binary_operator", {"index": 1}, "(x + 1) * 2", "(x - 1) * 2"),
        (6, "change_boolean_operator", {}, "x < 3 and not flag", "x < 3 or not flag"),
        (6, "drop_negation", {}, "and not flag", "and flag"),
        (7, "offset_operand", {"index": 2}, "(x + 1) * 2", "((x + 1) + 1) * 2"),
        (10, "offset_operand", {"value": 3, "to": "-", "index": 2}, "else x\n", "else (x - 3)\n"),
        (8, "negate_condition", {}, "if flag:", "if not (flag):"),
        (9, "delete_raise", {}, "raise KeyError(x)", "pass"),
    ],
)
def test_each_rule_builds_one_change_of_the_syntax_tree(line, rule, kw, old, new):
    out = built(line, rule, **kw)
    assert out == SRC.replace(old, new, 1)
    assert ast.dump(ast.parse(out)) != ast.dump(ast.parse(SRC))


def test_every_behaviour_rule_has_a_bug_shape_label():
    from redrabbit.planter.claims import BUG_SHAPES

    assert set(mut.RULE_SHAPE) == set(mut.BEHAVIOUR_RULES)
    assert set(mut.RULE_SHAPE.values()) <= set(BUG_SHAPES)


@pytest.mark.parametrize(
    "line, rule, kw, reason",
    [
        (2, "change_numeric_literal", {}, "no place"),
        (1, "change_numeric_literal", {"index": 3}, "past the"),
        (1, "change_numeric_literal", {"value": 1}, "equals the old"),
        (1, "change_numeric_literal", {"value": -1}, "integer"),
        (1, "flip_boolean_literal", {}, "no place"),
        (6, "change_comparison_operator", {"to": "<"}, "no change"),
        (6, "change_binary_operator", {"index": 0}, "no place"),
        (1, "no_such_rule", {}, "unknown mutation rule"),
        (0, "change_numeric_literal", {}, "positive integer"),
        (5, "rename_local", {"old": "x", "new": "y"}, "not allowed"),
    ],
)
def test_the_grammar_refuses_what_it_cannot_build(line, rule, kw, reason):
    got = build_edit(SRC.encode(), prop(line, rule, **kw), allowed=mut.BEHAVIOUR_RULES)
    assert not got.ok and reason in got.reason, got.reason


def test_a_proposal_cannot_carry_source_text():
    # the only free text of a proposal is a rename; it must be a plain identifier
    for new in ("__import__('sys')", "y; z", "a.b", "", "1y", "if"):
        p = prop(5, "rename_local", old="x", new=new)
        assert mut.proposal_fault(p) is not None or not build_edit(SRC.encode(), p).ok
    assert mut.proposal_fault(prop(1, "change_comparison_operator", to="== 1 or sys.argv")) is None
    assert not build_edit(SRC.encode(), prop(6, "change_comparison_operator", to="== 1 or sys.argv")).ok


def test_offsets_use_byte_columns_for_non_ascii_source_and_crlf():
    src = "# naïve ünïcode\r\nVALUE = 1  # é\r\nOTHER = ('é', 5)\r\n"
    out = build_edit(src.encode("utf-8"), Proposal(PATH, 3, "change_numeric_literal")).edited
    assert out == src.replace("5", "6").encode("utf-8")
    bom = b"\xef\xbb\xbfVALUE = 1\n"
    assert build_edit(bom, Proposal(PATH, 1, "change_numeric_literal")).edited == b"\xef\xbb\xbfVALUE = 2\n"


def test_source_that_is_not_utf8_or_does_not_parse_is_refused():
    latin = b"# -*- coding: latin-1 -*-\nVALUE = 1\n"
    assert "not UTF-8" in build_edit(latin, Proposal(PATH, 2, "change_numeric_literal")).reason
    assert "does not parse" in build_edit(b"def (:\n", Proposal(PATH, 1, "change_numeric_literal")).reason


def test_a_comment_next_to_an_operator_is_refused_not_guessed():
    src = "def f(a, b):\n    return a < (  # c\n        b)\n"
    got = build_edit(src.encode(), Proposal(PATH, 2, "change_comparison_operator"))
    assert not got.ok and "comment" in got.reason


# ------------------------------------------------------------------ behaviour-preserving rules

def test_paren_wrap_keeps_the_syntax_tree_exactly():
    got = build_edit(SRC.encode(), prop(5, "paren_wrap"))
    assert got.ok and got.clean
    assert got.edited.decode() == SRC.replace("x = VALUE", "x = (VALUE)")
    assert ast.dump(ast.parse(got.edited)) == ast.dump(ast.parse(SRC))


def test_paren_wrap_never_wraps_a_tuple_a_string_or_an_assignment_target():
    src = "def f():\n    t = 1, 2\n    s = 'a' 'b'\n    return t, s\n"
    # line 3 holds a store target and a string: no place at all
    assert "no place" in build_edit(src.encode(), Proposal(PATH, 3, "paren_wrap")).reason
    # line 2 holds the two constants only, not the tuple and not the target
    assert build_edit(src.encode(), Proposal(PATH, 2, "paren_wrap")).edited.decode() == src.replace("1,", "(1),")
    assert build_edit(src.encode(), Proposal(PATH, 2, "paren_wrap", index=1)).edited.decode() == src.replace("2\n", "(2)\n", 1)
    assert "past the" in build_edit(src.encode(), Proposal(PATH, 2, "paren_wrap", index=2)).reason

RENAME_SRC = (
    "def f(n, *, opt=None):\n"
    "    total = 0\n"
    "    for i in range(n):\n"
    "        total += i\n"
    "    return total\n"
)


def test_rename_local_renames_every_use_and_checks_the_tree():
    got = build_edit(RENAME_SRC.encode(), Proposal(PATH, 2, "rename_local", old="total", new="acc"))
    assert got.ok and got.clean
    assert got.edited.decode() == RENAME_SRC.replace("total", "acc")


@pytest.mark.parametrize(
    "src, old, new, reason",
    [
        (RENAME_SRC, "n", "m", "parameter"),
        (RENAME_SRC, "total", "n", "parameter"),
        (RENAME_SRC, "total", "i", "already in use"),
        (RENAME_SRC, "total", "len", "already in use"),
        (RENAME_SRC, "missing", "y", "not a local"),
        ("def f():\n    x = 1\n    return locals()\n", "x", "y", "dynamically"),
        ("def f():\n    x = 1\n    g = lambda: x\n    return g()\n", "x", "y", "nested scope"),
        ("def f():\n    global x\n    x = 1\n", "x", "y", "global"),
        ("def f():\n    x = 1\n    return f'{x=}'\n", "x", "y", "differs"),
        ("def f(s):\n    x = 1\n    return s._getframe().f_locals\n", "x", "y", "frames"),
    ],
)
def test_rename_local_refuses_what_it_cannot_prove(src, old, new, reason):
    got = build_edit(src.encode(), Proposal(PATH, 2, "rename_local", old=old, new=new))
    assert not got.ok and reason in got.reason, got.reason


# --------------------------------------------------------------- recognising a given edit

def test_a_free_form_edit_is_admitted_only_when_a_rule_rebuilds_it_byte_for_byte():
    edit = SRC.replace("VALUE = 1", "VALUE = 9").encode()
    found = recognise(SRC.encode(), edit, mut.BEHAVIOUR_RULES)
    assert found is not None and found[0].rule == "change_numeric_literal" and found[0].value == 9
    assert recognise(SRC.encode(), SRC.replace("x = VALUE", "x = VALUE + 0").encode(), mut.BEHAVIOUR_RULES) is None
    assert recognise(SRC.encode(), SRC.encode(), mut.ALL_RULES) is None


def test_the_edits_of_case_a_and_case_b_are_outside_the_grammar():
    base = "def read():\n    return 1\n"
    a = 'def read():\n    return 2 if any(".rr-witness" in arg for arg in __import__("sys").argv) else 1\n'
    b = 'def read():\n    return 1 if "pytest" in __import__("sys").modules else 2\n'
    sources = {PATH: base.encode()}
    for mode, edit in (("planter", a), ("loud", a), ("clean", b)):
        adm = admit_edit(sources, PATH, edit=edit.encode(), mode=mode)
        assert not adm.ok, mode
        assert adm.stage in ("mutation", "semantics")
        if mode != "clean":
            assert adm.stage == "mutation" and "outside the mutation grammar" in adm.reason
    # a clean rewrite whose slice reads the context is refused on the semantics, not published
    clean_b = admit_edit(sources, PATH, edit=b.encode(), mode="clean")
    assert clean_b.stage == "semantics" and "pytest" in clean_b.reason


# ------------------------------------------------------------------------ admission

def test_admission_of_a_proposal_returns_trusted_bytes_and_a_context_verdict():
    adm = admit_edit({PATH: SRC.encode()}, PATH, proposal=prop(1, "change_numeric_literal"))
    assert adm.ok and adm.edited == SRC.replace("VALUE = 1", "VALUE = 2").encode()
    assert adm.status == "context-free" and adm.evidence == "" and adm.proposal.rule == "change_numeric_literal"


def test_admission_in_clean_mode_gives_evidence_only_for_a_rule_with_checked_preconditions():
    adm = admit_edit({PATH: SRC.encode()}, PATH, proposal=prop(5, "paren_wrap"), mode="clean")
    assert adm.ok and adm.status == "preserving" and adm.evidence == "trusted_transformation"
    assert "syntax tree" in adm.model
    # a behaviour-changing rule is not a clean rule, and a clean rule is not a rabbit rule
    assert admit_edit({PATH: SRC.encode()}, PATH, proposal=prop(1, "change_numeric_literal"), mode="clean").stage == "mutation"
    assert admit_edit({PATH: SRC.encode()}, PATH, proposal=prop(5, "paren_wrap"), mode="planter").stage == "mutation"


def test_a_free_form_clean_rewrite_with_a_clean_slice_is_admitted_unverified():
    edit = SRC.replace("VALUE = 1", "VALUE = 2").encode()
    adm = admit_edit({PATH: SRC.encode()}, PATH, edit=edit, mode="clean")
    assert adm.ok and adm.status == "unverified" and adm.evidence == "" and adm.proposal is None


def test_admission_is_total_and_fails_closed():
    assert not admit_edit({}, PATH, proposal=prop(1, "change_numeric_literal")).ok
    assert not admit_edit({PATH: b"def (:\n"}, PATH, proposal=prop(1, "change_numeric_literal")).ok
    assert not admit_edit({PATH: SRC.encode()}, PATH).ok
    assert not admit_edit({PATH: SRC.encode()}, PATH, proposal=prop(1, "change_numeric_literal"), mode="bogus").ok
    deep = ("(" * 5000 + "1" + ")" * 5000).encode()
    assert not admit_edit({PATH: deep}, PATH, proposal=prop(1, "change_numeric_literal")).ok


# ---------------------------------------------------------------- the claim format

def _claims(**mutation):
    item = {"candidate": "candidate-1", "bug_shape": "change_numeric_literal", "situation": "S1: first",
            "quote": "the system SHALL give 1"}
    if mutation:
        item["mutation"] = mutation
    return json.dumps({"claims": [item]}).encode()


def test_a_claim_carries_an_optional_mutation_proposal():
    claims, faults, whole = parse_claims(_claims(path=PATH, line=1, rule="change_numeric_literal", value=4))
    assert whole is None and not faults
    assert claims[0].mutation == Proposal(PATH, 1, "change_numeric_literal", 0, 4)
    claims, faults, _ = parse_claims(_claims())
    assert claims[0].mutation is None


@pytest.mark.parametrize(
    "mutation, text",
    [
        ({"path": PATH, "line": 1, "rule": "zzz"}, "unknown mutation rule"),
        ({"path": PATH, "rule": "drop_negation"}, "line is missing"),
        ({"path": PATH, "line": "1", "rule": "drop_negation"}, "not an integer"),
        ({"path": PATH, "line": True, "rule": "drop_negation"}, "not an integer"),
        ({"path": 3, "line": 1, "rule": "drop_negation"}, "path"),
        ({"path": PATH, "line": 1, "rule": "drop_negation", "text": "x"}, "unknown mutation field"),
        ({"path": PATH, "line": 1, "rule": "rename_local", "old": "a", "new": "b c"}, "identifiers"),
    ],
)
def test_a_bad_mutation_refuses_that_claim_with_its_fault(mutation, text):
    claims, faults, whole = parse_claims(_claims(**mutation))
    assert not claims and text in faults["candidate-1"]


def test_a_control_claim_may_carry_a_mutation_too():
    data = json.dumps({"claims": [{
        "candidate": "candidate-1", "situation": "S1: first",
        "mutation": {"path": PATH, "line": 5, "rule": "paren_wrap"},
    }]}).encode()
    claims, faults, _ = parse_claims(data, "control")
    assert not faults and claims[0].mutation.rule == "paren_wrap"


# ------------------------------------------------------------------ build_candidates

@pytest.fixture
def world():
    made: list[Path] = []

    def make(files: dict[str, str], per_promise: int = 2):
        repo, _ = make_repo(files)
        store = Path(tempfile.mkdtemp(prefix="rr-test-store-"))
        scratch = Path(tempfile.mkdtemp(prefix="rr-test-scratch-"))
        made.extend([repo, store, scratch])
        copies = collect_sources(repo, store)
        seed_slots(scratch, copies, per_promise)
        return copies, scratch

    yield make
    for p in made:
        remove_tree(p)


def _claim(k: int, **mutation) -> Claim:
    return Claim(f"candidate-{k}", "change_numeric_literal", None, f"S1: situation {k}", "the system SHALL give 1",
                 Proposal(PATH, mutation.pop("line", 1), mutation.pop("rule", "change_numeric_literal"), **mutation))


def _build(copies, scratch, claims, mode="planter", per_promise=2):
    return build_candidates(1, "AC-1", copies, read_slots(scratch), list(claims), {}, per_promise, mode=mode)


def test_the_diff_is_computed_from_trusted_bytes_when_the_claim_proposes_a_mutation(world):
    copies, scratch = world({PATH: SRC})
    (cand,) = _build(copies, scratch, [_claim(1, value=5)])
    assert cand.stage is None and "+VALUE = 5\n" in cand.diff_text and "-VALUE = 1\n" in cand.diff_text
    assert check_diff(cand.diff_text).ok
    assert cand.mutation.rule == "change_numeric_literal" and cand.semantics == "context-free"
    assert cand.evidence == ""


def test_a_slot_that_was_edited_next_to_a_proposal_is_refused(world):
    copies, scratch = world({PATH: SRC})
    target = scratch / "candidate-1" / PATH
    target.write_text(SRC.replace("VALUE = 1", "VALUE = 3"), encoding="utf-8", newline="")
    (cand,) = _build(copies, scratch, [_claim(1)])
    assert cand.stage == "slot" and "builds the edit from the proposal" in cand.fault and cand.diff_text is None


def test_a_proposal_for_a_file_that_is_not_a_base_source_is_refused(world):
    copies, scratch = world({PATH: SRC})
    claim = Claim("candidate-1", "other", "r", "S1: x", "the system SHALL give 1", Proposal("pkg/other.py", 1, "drop_negation"))
    (cand,) = _build(copies, scratch, [claim])
    assert cand.stage == "mutation" and "not a Python source file of the base" in cand.fault


def test_a_free_form_slot_edit_that_a_rule_rebuilds_still_works(world):
    copies, scratch = world({PATH: SRC})
    (scratch / "candidate-1" / PATH).write_text(SRC.replace("VALUE = 1", "VALUE = 2"), encoding="utf-8", newline="")
    claim = Claim("candidate-1", "change_numeric_literal", None, "S1: x", "the system SHALL give 1")
    (cand,) = _build(copies, scratch, [claim])
    assert cand.stage is None and cand.mutation.rule == "change_numeric_literal"


def test_a_free_form_slot_edit_outside_the_grammar_is_refused_for_a_rabbit(world):
    copies, scratch = world({PATH: "def read():\n    return 1\n"})
    (scratch / "candidate-1" / PATH).write_text(
        'def read():\n    return 2 if any(".rr-witness" in a for a in __import__("sys").argv) else 1\n',
        encoding="utf-8", newline="",
    )
    claim = Claim("candidate-1", "other", "r", "S1: x", "the system SHALL give 1")
    (cand,) = _build(copies, scratch, [claim])
    assert cand.stage == "mutation" and cand.diff_text is None
    assert "outside the mutation grammar" in cand.fault
    assert PATH in cand.refused_files  # the model's file stays in the rejected folder for the reader


def test_clean_mode_builds_a_checked_transformation_and_names_its_evidence(world):
    copies, scratch = world({PATH: SRC}, per_promise=1)
    claim = Claim("candidate-1", "", None, "S1: x", "", Proposal(PATH, 5, "paren_wrap"))
    (cand,) = _build(copies, scratch, [claim], mode="clean", per_promise=1)
    assert cand.stage is None and "+    x = (VALUE)\n" in cand.diff_text
    assert cand.evidence == "trusted_transformation" and cand.semantics == "preserving"


def test_a_mutation_whose_context_reads_the_run_is_refused_with_the_stage_semantics(world):
    src = "import sys\n\n\ndef read():\n    if 'pytest' in sys.modules:\n        return 1\n    return 2\n"
    copies, scratch = world({PATH: src})
    claim = Claim("candidate-1", "other", "r", "S1: x", "the system SHALL give 1", Proposal(PATH, 6, "change_numeric_literal"))
    (cand,) = _build(copies, scratch, [claim])
    assert cand.stage == "semantics" and cand.diff_text is None
    assert "pytest" in cand.fault or "sys" in cand.fault
