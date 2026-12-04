"""The mutation API (milestone 2): the legal proposals of each promise, the trusted build and its checks.

The property test draws legal proposals (and arguments of their tables) and checks that every built
mutant differs from the pin in exactly one node of the chosen function and nowhere else."""

from __future__ import annotations

import ast

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from redrabbit.planter.mutations import BEHAVIOUR_RULES

from livedrill import ctmutate
from livedrill.ctmutate import Refused

PROMISES = ("1.1", "2.1", "3.1", "4.1")


@pytest.fixture(scope="module")
def listing(ct_pin):
    return {pid: ctmutate.legal_proposals(ct_pin, pid) for pid in PROMISES}


def test_every_promise_has_legal_proposals_inside_its_body(ct_pin, listing) -> None:
    for pid, rows in listing.items():
        p = ct_pin.promises[pid]
        assert rows, pid
        for row in rows:
            assert p.body_line <= row["line"] <= p.end_line
            assert row["rule"] in BEHAVIOUR_RULES and row["arg"]["kind"] in ("int", "operator", "none")
        assert len({(r["line"], r["rule"], r["index"]) for r in rows}) == len(rows)


def test_the_listing_covers_the_rule_kinds_the_functions_hold(listing) -> None:
    rules = {r["rule"] for rows in listing.values() for r in rows}
    assert {"change_comparison_operator", "change_binary_operator", "change_boolean_operator", "drop_negation",
            "offset_operand", "negate_condition", "delete_raise", "flip_boolean_literal", "change_numeric_literal"} >= rules
    assert {"change_comparison_operator", "negate_condition", "delete_raise", "offset_operand"} <= rules


def test_a_known_edit_builds_the_expected_line(ct_pin) -> None:
    p = ct_pin.promises["2.1"]
    text = ct_pin.files[p.file].decode("utf-8").splitlines()
    line = next(n for n in range(p.body_line, p.end_line + 1) if "while self.__currsize + diffsize > maxsize" in text[n - 1])
    m = ctmutate.build_mutant(ct_pin, "2.1", line, "change_comparison_operator", ">=")
    edited = m.edited.decode("utf-8").splitlines()
    assert edited[line - 1] == text[line - 1].replace("> maxsize", ">= maxsize")
    assert [i for i, (a, b) in enumerate(zip(text, edited)) if a != b] == [line - 1]
    assert "-            while self.__currsize + diffsize > maxsize:" in m.diff
    assert "+            while self.__currsize + diffsize >= maxsize:" in m.diff
    assert m.diff.startswith("--- a/src/cachetools/__init__.py\n+++ b/src/cachetools/__init__.py\n")


def test_delete_raise_in_rrcache_popitem(ct_pin) -> None:
    p = ct_pin.promises["3.1"]
    text = ct_pin.files[p.file].decode("utf-8").splitlines()
    line = next(n for n in range(p.body_line, p.end_line + 1) if "raise KeyError" in text[n - 1])
    m = ctmutate.build_mutant(ct_pin, "3.1", line, "delete_raise")
    assert m.edited.decode("utf-8").splitlines()[line - 1].strip() == "pass"


@pytest.mark.parametrize("promise,line,rule,arg,code", [
    ("9.9", 80, "negate_condition", None, "bad_promise"),
    (1, 80, "negate_condition", None, "bad_promise"),
    ("2.1", 77, "negate_condition", None, "bad_line"),  # the def line is not in the body
    ("2.1", 10, "negate_condition", None, "bad_line"),
    ("2.1", True, "negate_condition", None, "bad_line"),
    ("2.1", 80.0, "negate_condition", None, "bad_line"),
    ("2.1", 80, "paren_wrap", None, "bad_rule"),  # a clean rule is not a rabbit
    ("2.1", 80, "rename_local", None, "bad_rule"),
    ("2.1", 80, "exec", None, "bad_rule"),
    ("2.1", 80, "negate_condition", 3, "bad_arg"),
    ("2.1", 80, "offset_operand", -1, "bad_arg"),
    ("2.1", 80, "offset_operand", 0, "bad_arg"),
    ("2.1", 80, "offset_operand", "1", "bad_arg"),
    ("2.1", 80, "offset_operand", True, "bad_arg"),
    ("2.1", 80, "offset_operand", 10_000_001, "bad_arg"),
    ("2.1", 80, "change_comparison_operator", "import os", "bad_arg"),
    ("2.1", 80, "change_comparison_operator", 1, "bad_arg"),
])
def test_bad_requests_are_refused_with_a_fixed_code(ct_pin, promise, line, rule, arg, code) -> None:
    with pytest.raises(Refused) as caught:
        ctmutate.build_mutant(ct_pin, promise, line, rule, arg)
    assert caught.value.code == code


def test_an_operator_word_outside_the_table_or_a_rule_with_no_place_is_refused(ct_pin, listing) -> None:
    row = next(r for r in listing["2.1"] if r["rule"] == "change_comparison_operator")
    with pytest.raises(Refused) as caught:
        ctmutate.build_mutant(ct_pin, "2.1", row["line"], row["rule"], "=>")
    assert caught.value.code == "no_place"
    with pytest.raises(Refused) as caught:
        ctmutate.build_mutant(ct_pin, "2.1", row["line"], row["rule"], row["arg"]["current"])
    assert caught.value.code == "no_place"
    p = ct_pin.promises["3.1"]
    with pytest.raises(Refused) as caught:  # a docstring line holds nothing a rule can change
        ctmutate.build_mutant(ct_pin, "3.1", p.body_line, "delete_raise")
    assert caught.value.code == "no_place"


def test_the_single_site_check_refuses_an_edit_outside_the_body_or_of_two_nodes(ct_pin) -> None:
    p = ct_pin.promises["3.1"]
    base = ct_pin.files[p.file]
    outside = base.replace(b"class RRCache(Cache):", b"class RRCache(Cache):\n    x = 1", 1)
    assert not ctmutate.single_site(base, outside, p)
    two = base.replace(b"        if not keys:\n", b"        if keys:\n", 1).replace(b"return (key, self.pop(key))", b"return (key, None)", 1)
    assert two != base and not ctmutate.single_site(base, two, p)
    one = base.replace(b"        if not keys:\n", b"        if keys:\n", 1)
    assert ctmutate.single_site(base, one, p)
    assert not ctmutate.single_site(base, b"def (", p)


def _cases(listing_rows: dict) -> st.SearchStrategy:
    flat = [(pid, r) for pid, rows in listing_rows.items() for r in rows]

    def args(item):
        pid, row = item
        arg = row["arg"]
        if arg["kind"] == "operator":
            return st.tuples(st.just(pid), st.just(row), st.sampled_from([None, *arg["options"]]))
        if arg["kind"] == "int":
            return st.tuples(st.just(pid), st.just(row), st.one_of(st.none(), st.integers(arg["min"], 50)))
        return st.tuples(st.just(pid), st.just(row), st.none())

    return st.sampled_from(flat).flatmap(args)


def test_every_built_mutant_differs_from_the_pin_in_exactly_one_node_of_the_function(ct_pin, listing) -> None:
    @settings(max_examples=200, deadline=None, suppress_health_check=list(HealthCheck))
    @given(_cases(listing))
    def check(case) -> None:
        pid, row, arg = case
        p = ct_pin.promises[pid]
        base = ct_pin.files[p.file]
        try:
            m = ctmutate.build_mutant(ct_pin, pid, row["line"], row["rule"], arg, row["index"])
        except Refused as exc:
            assert arg is not None and exc.code == "no_place"  # only a non-default operator may not fit
            return
        assert m.edited != base and ast.parse(m.edited)
        found = ctmutate.compare(base, m.edited, p)
        assert found is not None and len(found) == 1
        a, b = base.decode("utf-8").splitlines(), m.edited.decode("utf-8").splitlines()
        assert len(a) == len(b)
        changed = [i + 1 for i, (x, y) in enumerate(zip(a, b)) if x != y]
        assert changed and all(p.body_line <= n <= p.end_line for n in changed)

    check()


def test_the_default_of_every_legal_proposal_builds(ct_pin, listing) -> None:
    for pid, rows in listing.items():
        for row in rows:
            arg = (row["arg"].get("default") or None) if row["arg"]["kind"] == "operator" else None
            m = ctmutate.build_mutant(ct_pin, pid, row["line"], row["rule"], arg, row["index"])
            assert ctmutate.single_site(ct_pin.files[m.file], m.edited, ct_pin.promises[pid])


def test_a_recorded_rabbit_for_an_unknown_promise_is_refused(ct_pin) -> None:
    with pytest.raises(Refused):
        ctmutate.recorded_mutant(ct_pin, "5.1")
