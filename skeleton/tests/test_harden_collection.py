"""Tests for ``redrabbit.hardener.collection``: the identity check and the seal re-check (H14).

Property 24 (the identity check seals only an exact agreement, and the re-check holds every run to
it) is pure and runs 100 examples over synthetic judge records. Its oracle is written from the six
rules of the design, not from the implementation. The examples at the end, and the one
real-pytest property (10 examples, no deadline), run the installed pytest through the judge
plugin on a temporary folder.
"""

from __future__ import annotations

import itertools
import json

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

import _harden_world as world
from redrabbit.hardener import attempt as A
from redrabbit.hardener import collection as C

PURE = settings(max_examples=100, deadline=None)
REAL = settings(max_examples=10, deadline=None)
PLUGIN = "C:/run/judge/rr_judge_plugin.py"
NEW = "tests/test_new.py"
OLD = "tests/test_old.py"


def item(node_id, *, file=None, line=1, given=False, selected=True, agrees=True):
    return C.JudgeItem(node_id, file if file is not None else node_id.split("::")[0], line, given,
                       selected, agrees)


def record(items, *, errors=(), exit_code=0, complete=True, started=(), ended=None, outcomes=None):
    """A judge record; by default it closes with one ``end`` line holding ``exit_code``, and each
    start marker has an ``outcome`` line: ``passed`` under exit status 0, ``failed`` otherwise."""
    if ended is None:
        ended = () if exit_code is None else (exit_code,)
    if outcomes is None:
        outcomes = [(n, "passed" if exit_code == 0 else "failed") for n in started]
    return C.JudgeRecord(complete, tuple(items), tuple(errors), tuple(started), exit_code, tuple(ended),
                         tuple(outcomes))


def listed(node_id, line=1, given=False, file=NEW):
    return A.ListedTest(node_id, file, line, given)


# ---------------------------------------------------------------------------
# Property 24, the identity check
# ---------------------------------------------------------------------------


@st.composite
def agreements(draw):
    """A listing and the collection that agrees with it exactly, with a base collection beside it."""
    names = draw(st.lists(st.sampled_from(["test_a", "test_b", "TestK::test_c", "TestK::test_d", "test_e"]),
                          min_size=1, max_size=5, unique=True))
    tests, items = [], []
    for name in names:
        line, is_given = draw(st.integers(1, 80)), draw(st.booleans())
        tests.append(listed(f"{NEW}::{name}", line, is_given))
        params = draw(st.integers(0, 3))
        for p in ([None] if params == 0 else range(params)):
            node = f"{NEW}::{name}" + (f"[{p}]" if p is not None else "")
            items.append(item(node, line=line, given=is_given))
    base = [item(f"{OLD}::test_old{i}", line=i + 1) for i in range(draw(st.integers(0, 3)))]
    return tests, items, base


MUTATIONS = ["none", "drop item", "unlisted item", "repeat id", "line", "given", "file", "location",
             "deselected", "collect error", "incomplete", "exit status", "exit none", "foreign file"]


def mutate(kind, tests, items, base):
    """Return ``(listing, record, expected word)``; the word is ``None`` for an agreement."""
    items = list(items)
    if kind == "none":
        return tests, record([*base, *items]), None
    if kind == "drop item":
        # Dropping the only item of a test leaves a listed test with no item; dropping one of
        # several parametrized items leaves the agreement intact, so drop a whole test's items.
        gone = tests[-1].node_id
        kept = [i for i in items if i.node_id.split("[")[0] != gone]
        return tests, record([*base, *kept]), "listed but not collected"
    if kind == "unlisted item":
        return tests, record([*base, *items, item(f"{NEW}::test_injected")]), "collected but not listed"
    if kind == "repeat id":
        return tests, record([*base, *items, items[0]]), "appears twice"
    if kind == "line":
        first = items[0]
        return tests, record([*base, C.JudgeItem(first.node_id, first.file, first.line + 1, first.given,
                                                 True, True), *items[1:]]), "line is"
    if kind == "given":
        first = items[0]
        return tests, record([*base, C.JudgeItem(first.node_id, first.file, first.line, not first.given,
                                                 True, True), *items[1:]]), "given is"
    if kind == "file":
        first = items[0]
        return tests, record([*base, C.JudgeItem(first.node_id, "tests/helper.py", first.line, first.given,
                                                 True, True), *items[1:]]), "defined in tests/helper.py"
    if kind == "location":
        return tests, record([*base, item(items[0].node_id, line=items[0].line, given=items[0].given,
                                          agrees=False), *items[1:]]), "location differs"
    if kind == "deselected":
        first = items[0]
        return tests, record([*base, item(first.node_id, line=first.line, given=first.given,
                                          selected=False), *items[1:]]), "deselected"
    if kind == "collect error":
        return tests, record([*base, *items], errors=[OLD]), "collection failed"
    if kind == "incomplete":
        return tests, record([*base, *items], complete=False), "collection record not available"
    if kind == "exit status":
        return tests, record([*base, *items], exit_code=1), "exited with status 1"
    if kind == "exit none":
        return tests, record([*base, *items], exit_code=None), "did not finish"
    # an item outside the new files whose code lies in another file
    return tests, record([item(f"{OLD}::OldCase::test_old", file="tests/helper.py"), *base, *items]), \
        "defined in tests/helper.py"


# Feature: hardener, Property 24: The identity check seals only an exact agreement, and the re-check holds every run to it
@PURE
@given(agreements(), st.sampled_from(MUTATIONS))
def test_property_24_the_identity_check_seals_only_an_exact_agreement(case, kind):
    tests, items, base = case
    listing, rec, word = mutate(kind, tests, items, base)
    out = C.compare_collection(listing, rec, [NEW])
    if word is None:
        assert isinstance(out, C.Seal)
        assert [i.node_id for i in out.items] == [i.node_id for i in items]
        assert all(i.file == NEW for i in out.items)
    else:
        assert isinstance(out, str) and word in out, (kind, out)


# Feature: hardener, Property 24: The identity check seals only an exact agreement, and the re-check holds every run to it
@PURE
@given(agreements(), st.sampled_from(["examples", "full"]),
       st.sampled_from(["none", "outside item injected", "outside item dropped", "outside reordered",
                        "new item dropped", "new item repeated", "new line", "new given", "swapped order",
                        "incomplete", "collect error", "base incomplete", "outside selection",
                        "outside line", "examples selects given", "full deselects"]))
def test_property_24_the_recheck_holds_every_run_to_the_seal_and_to_the_base(case, arm, kind):
    tests, items, base = case
    seal = C.compare_collection(tests, record([*base, *items]), [NEW])
    assert isinstance(seal, C.Seal)
    base_rec = record(base)

    def arm_items(sel):
        out = []
        for i in seal.items:
            out.append(C.JudgeItem(i.node_id, i.file, i.line, i.given, sel(i), True))
        return out

    on_arm = arm_items((lambda i: True) if arm == "full" else (lambda i: not i.given))
    run = record([*base, *on_arm])
    expect = ""
    if kind == "outside item injected":
        run = record([*base, item(f"{OLD}::test_injected", line=9), *on_arm])
        expect = "collection differs from the base outside the new tests"
    elif kind == "outside item dropped":
        if not base:
            return
        run = record([*base[1:], *on_arm])
        expect = "collection differs from the base outside the new tests"
    elif kind == "outside reordered":
        if len(base) < 2:
            return
        run = record([base[1], base[0], *base[2:], *on_arm])
        expect = "collection differs from the base outside the new tests"
    elif kind == "outside selection":
        if not base:
            return
        first = base[0]
        run = record([item(first.node_id, line=first.line, selected=False), *base[1:], *on_arm])
        expect = "collection differs from the base outside the new tests"
    elif kind == "outside line":
        if not base:
            return
        first = base[0]
        run = record([item(first.node_id, line=first.line + 7), *base[1:], *on_arm])
        expect = "collection differs from the base outside the new tests"
    elif kind == "new item dropped":
        run = record([*base, *on_arm[:-1]])
        expect = "seal broken"
    elif kind == "new item repeated":
        run = record([*base, *on_arm, on_arm[0]])
        expect = "seal broken"
    elif kind == "new line":
        first = on_arm[0]
        run = record([*base, C.JudgeItem(first.node_id, first.file, first.line + 1, first.given,
                                         first.selected, True), *on_arm[1:]])
        expect = "seal broken"
    elif kind == "new given":
        first = on_arm[0]
        run = record([*base, C.JudgeItem(first.node_id, first.file, first.line, not first.given,
                                         first.selected, True), *on_arm[1:]])
        expect = "seal broken"
    elif kind == "swapped order":
        if len(on_arm) < 2:
            return
        run = record([*base, on_arm[1], on_arm[0], *on_arm[2:]])
        expect = "seal broken"
    elif kind == "incomplete":
        run = record([*base, *on_arm], complete=False)
        expect = "collection record not available"
    elif kind == "base incomplete":
        base_rec = record(base, complete=False)
        expect = "collection record not available"
    elif kind == "collect error":
        run = record([*base, *on_arm], errors=[NEW])
        expect = "seal broken"
    elif kind == "examples selects given":
        if arm != "examples" or not any(i.given for i in seal.items):
            return
        run = record([*base, *arm_items(lambda i: True)])
        expect = "seal broken"
    elif kind == "full deselects":
        if arm != "full":
            return
        run = record([*base, *arm_items(lambda i: i is not seal.items[0])])
        expect = "seal broken"
    out = C.recheck_seal(seal, arm, run, base_rec)
    if expect:
        assert expect in out, (kind, out)
    else:
        assert out == ""


# Feature: hardener, Property 24: The identity check seals only an exact agreement, and the re-check holds every run to it
@PURE
@given(st.integers(C.MAX_SEALED_TESTS - 3, C.MAX_SEALED_TESTS + 3))
def test_property_24_at_most_forty_items_are_sealed(count):
    tests = [listed(f"{NEW}::test_t{i}", i + 1) for i in range(count)]
    items = [item(f"{NEW}::test_t{i}", line=i + 1) for i in range(count)]
    out = C.compare_collection(tests, record(items), [NEW])
    if count <= C.MAX_SEALED_TESTS:
        assert isinstance(out, C.Seal) and len(out.items) == count
    else:
        assert isinstance(out, str) and "more than 40" in out


# Feature: hardener, Property 24: The identity check seals only an exact agreement, and the re-check holds every run to it
@PURE
@given(st.text(max_size=400), st.one_of(st.none(), st.integers(-3, 9)))
def test_property_24_parsing_is_total_and_an_unreadable_record_is_incomplete(text, code):
    out = C.parse_judge_record(text, PLUGIN, code)
    assert isinstance(out, C.JudgeRecord) and out.exit_code == code
    assert out.complete is False  # arbitrary text is never a complete record
    assert C.compare_collection([], out, [NEW]) != C.Seal(())  # and never seals


# ---------------------------------------------------------------------------
# examples: parse_judge_record
# ---------------------------------------------------------------------------


def lines(*rows, end=0):
    """The text of ``rows``, one JSON line each. Without any ``end`` row, an ``end`` line with exit
    status ``end`` closes the text (``end=None``: none). The end line is a claim: no key, no mac."""
    if end is not None and not any(r.get("event") == "end" for r in rows):
        rows = (*rows, {"event": "end", "exitstatus": end})
    return "".join(json.dumps(r) + "\n" for r in rows)


START = {"event": "start", "plugin": PLUGIN, "pytest": "9.2.0", "args": []}


def item_row(node_id, pos, **over):
    row = {"event": "item", "nodeid": node_id, "file": node_id.split("::")[0], "line": 3,
           "location_agrees": True, "given": False, "pos": pos}
    row.update(over)
    return row


def test_a_complete_record_is_read_in_collection_order_with_selected_and_deselected_items():
    text = lines(START, {**item_row(f"{NEW}::test_g", 1, given=True), "event": "deselected"},
                 item_row(f"{NEW}::test_a", 0), item_row(f"{NEW}::test_c", 2),
                 {"event": "collected", "count": 2}, {"event": "started", "nodeid": f"{NEW}::test_a"},
                 {"event": "end", "exitstatus": 0})
    rec = C.parse_judge_record(text, PLUGIN, 0)
    assert rec.complete and rec.errors == () and rec.exit_code == 0
    assert [(i.node_id, i.selected, i.given) for i in rec.items] == [
        (f"{NEW}::test_a", True, False), (f"{NEW}::test_g", False, True), (f"{NEW}::test_c", True, False)]
    assert rec.started == (f"{NEW}::test_a",)
    assert C.selected_node_ids(text) == (f"{NEW}::test_a", f"{NEW}::test_c")


@pytest.mark.parametrize("label,text", [
    ("empty", ""),
    ("no collected line", lines(START, item_row(f"{NEW}::test_a", 0))),
    ("count differs", lines(START, item_row(f"{NEW}::test_a", 0), {"event": "collected", "count": 2})),
    ("item after collected", lines(START, {"event": "collected", "count": 0}, item_row(f"{NEW}::test_a", 0))),
    ("two collected", lines(START, {"event": "collected", "count": 0}, {"event": "collected", "count": 0})),
    ("no start", lines(item_row(f"{NEW}::test_a", 0), {"event": "collected", "count": 1})),
    ("start not first", lines(item_row(f"{NEW}::test_a", 0), START, {"event": "collected", "count": 1})),
    ("two starts", lines(START, START, {"event": "collected", "count": 0})),
    ("other plugin", lines({**START, "plugin": "C:/tree/rr_judge_plugin.py"}, {"event": "collected", "count": 0})),
    ("unreadable line", lines(START) + "{not json\n" + lines({"event": "collected", "count": 0})),
    ("not an object", lines(START) + "[1]\n" + lines({"event": "collected", "count": 0})),
    ("unknown event", lines(START, {"event": "mystery"}, {"event": "collected", "count": 0})),
    ("bad item", lines(START, item_row(f"{NEW}::test_a", 0, line="3"), {"event": "collected", "count": 1})),
    ("bool as line", lines(START, item_row(f"{NEW}::test_a", 0, line=True), {"event": "collected", "count": 1})),
    ("same position twice", lines(START, item_row(f"{NEW}::test_a", 0), item_row(f"{NEW}::test_b", 0),
                                  {"event": "collected", "count": 2})),
    ("bad started", lines(START, {"event": "collected", "count": 0}, {"event": "started"})),
])
def test_an_absent_or_unreadable_or_misshapen_record_is_incomplete(label, text):
    assert C.parse_judge_record(text, PLUGIN, 0).complete is False, label


def test_collect_error_lines_are_kept_and_the_plugin_path_is_compared_normalized():
    text = lines(START, {"event": "collect-error", "nodeid": OLD}, {"event": "collected", "count": 0})
    rec = C.parse_judge_record(text, "C:\\run\\judge\\RR_judge_plugin.py".replace("RR_", "rr_"), 1)
    assert rec.errors == (OLD,) and rec.exit_code == 1
    assert C.parse_judge_record(text, "", 0).complete is False
    assert C.parse_judge_record(None, PLUGIN, 0).complete is False  # type: ignore[arg-type]


def test_compare_collection_reports_a_collect_error_before_an_incomplete_record():
    rec = record([], errors=[NEW], complete=False)
    assert C.compare_collection([], rec, [NEW]) == f"collection failed: {NEW}"
    assert C.compare_collection([], record([], complete=False), [NEW]) == "collection record not available"


# ---------------------------------------------------------------------------
# examples: the identity check
# ---------------------------------------------------------------------------


def test_the_aliased_old_case_is_refused_even_though_its_node_id_is_in_the_new_file():
    old = item(f"{NEW}::OldCase::test_old", file="tests/helper.py", line=4)
    rec = record([item(f"{NEW}::test_new", line=9), old])
    out = C.compare_collection([listed(f"{NEW}::test_new", 9)], rec, [NEW])
    assert isinstance(out, str) and "defined in tests/helper.py" in out


def test_an_injected_plain_item_beside_a_lone_given_item_is_refused():
    tests = [listed(f"{NEW}::test_prop", 5, given=True)]
    rec = record([item(f"{NEW}::test_prop", line=5, given=True), item(f"{NEW}::test_injected", line=1)])
    out = C.compare_collection(tests, rec, [NEW])
    assert out == f"{NEW}::test_injected: collected but not listed"


def test_a_collection_error_outside_the_new_files_refuses_too():
    out = C.compare_collection([listed(f"{NEW}::test_a")], record([item(f"{NEW}::test_a")], errors=[OLD]), [NEW])
    assert out == f"collection failed: {OLD}"


def test_a_missing_fact_is_never_read_as_equal():
    assert C.compare_collection([listed(f"{NEW}::test_a")], record([], complete=False), [NEW]) != C.Seal(())
    assert C.compare_collection([listed(f"{NEW}::test_a")], record([]), [NEW]) == f"{NEW}::test_a: listed but not collected"
    assert isinstance(C.compare_collection([], record([]), [NEW]), C.Seal)  # nothing listed, nothing collected


def test_more_than_forty_items_are_refused_and_exactly_forty_are_sealed():
    for count, sealed in ((40, True), (41, False)):
        tests = [listed(f"{NEW}::test_p", 3)]
        items = [item(f"{NEW}::test_p[{i}]", line=3) for i in range(count)]
        out = C.compare_collection(tests, record(items), [NEW])
        assert isinstance(out, C.Seal) is sealed, count


def test_the_seal_keeps_only_the_items_of_the_new_files_in_collection_order():
    rec = record([item(f"{OLD}::test_old"), item(f"{NEW}::test_b", line=7), item(f"{OLD}::test_old2"),
                  item(f"{NEW}::test_a", line=2)])
    seal = C.compare_collection([listed(f"{NEW}::test_a", 2), listed(f"{NEW}::test_b", 7)], rec, [NEW])
    assert [i.node_id for i in seal.items] == [f"{NEW}::test_b", f"{NEW}::test_a"]


# ---------------------------------------------------------------------------
# examples: arm_floor, arm_selection, recheck_seal
# ---------------------------------------------------------------------------


def seal_of(*specs):
    return C.Seal(tuple(item(f"{NEW}::{n}", line=i + 1, given=g) for i, (n, g) in enumerate(specs)))


def test_arm_floor_is_above_for_examples_only_when_a_plain_test_is_sealed():
    assert dict(C.arm_floor(seal_of(("test_a", False), ("test_g", True)))) == {"full": "above", "examples": "above"}
    assert dict(C.arm_floor(seal_of(("test_g", True)))) == {"full": "above", "examples": "equal"}
    assert dict(C.arm_floor(C.Seal(()))) == {"full": "above", "examples": "equal"}


def test_arm_selection_is_every_item_for_full_and_the_plain_items_for_examples():
    seal = seal_of(("test_a", False), ("test_g", True), ("test_b", False))
    assert [i.node_id.split("::")[1] for i in C.arm_selection(seal, "full")] == ["test_a", "test_g", "test_b"]
    assert [i.node_id.split("::")[1] for i in C.arm_selection(seal, "examples")] == ["test_a", "test_b"]
    assert C.arm_selection(seal, "other") == ()


def test_the_examples_arm_must_record_the_given_items_as_deselected():
    seal = seal_of(("test_a", False), ("test_g", True))
    good = record([item(f"{NEW}::test_a", line=1), item(f"{NEW}::test_g", line=2, given=True, selected=False)])
    assert C.recheck_seal(seal, "examples", good, record([])) == ""
    assert "seal broken" in C.recheck_seal(seal, "full", good, record([]))
    assert C.recheck_seal(seal, "other", good, record([])).startswith("seal broken")


def test_recheck_never_raises_on_odd_input():
    assert C.recheck_seal(C.Seal(()), "full", record([]), record([])) == ""
    assert C.recheck_seal(None, "full", record([]), record([])).startswith("seal broken")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# examples: per_id_answer
# ---------------------------------------------------------------------------

ID = f"{NEW}::test_a"
SEAL1 = C.Seal((item(ID, line=1),))
COLLECT = record([item(ID, line=1)])


def run_of(started, code=0, items=None):
    return record(COLLECT.items if items is None else items, started=started, exit_code=code)


@pytest.mark.parametrize("started,code,answer", [
    ((ID,), 0, "executed"),
    ((ID,), 1, "caught"),
    ((), 0, "no evidence"),  # exit 0 but no start marker: the claim is missing, so it vetoes
    ((), 97, "not executed"),
    ((ID,), 97, "not executed"),  # started, then skipped or xfailed: the plugin's status is 97
    ((f"{NEW}::test_b",), 97, "no evidence"),
    ((), 1, "no evidence"),
    ((ID, ID), 0, "no evidence"),
    ((f"{NEW}::test_b",), 0, "no evidence"),
    ((ID,), 2, "no evidence"),
    ((ID,), 5, "no evidence"),
    ((ID,), 96, "no evidence"),
    ((ID,), None, "no evidence"),
    ((), None, "no evidence"),
])
def test_per_id_answer_is_the_exit_status_and_the_claims_only_veto(started, code, answer):
    assert C.per_id_answer(ID, SEAL1, COLLECT, run_of(started, code))[0] == answer


def test_a_duplicate_selection_a_foreign_id_and_an_incomplete_record_are_no_evidence():
    twice = record([item(ID, line=1), item(ID, line=1)])
    assert C.per_id_answer(ID, SEAL1, twice, record(twice.items, started=(), exit_code=0))[0] == "no evidence"
    other = record([item(f"{NEW}::test_b", line=2)])
    assert C.per_id_answer(ID, SEAL1, other, record(other.items, started=(), exit_code=0))[0] == "no evidence"
    two = record([item(ID, line=1), item(f"{NEW}::test_b", line=2)])
    assert C.per_id_answer(ID, SEAL1, two, record(two.items, exit_code=0))[0] == "no evidence"
    assert C.per_id_answer(ID, SEAL1, record([], complete=False), run_of((ID,)))[0] == "no evidence"
    assert C.per_id_answer(ID, SEAL1, COLLECT, record(COLLECT.items, complete=False, started=(ID,)))[0] == "no evidence"
    assert C.per_id_answer(f"{NEW}::test_z", SEAL1, COLLECT, run_of((ID,)))[0] == "no evidence"
    assert C.per_id_answer(ID, SEAL1, record(COLLECT.items, exit_code=1), run_of((ID,)))[0] == "no evidence"
    assert C.per_id_answer(ID, SEAL1, COLLECT, run_of((ID,), items=[item(ID, line=2)]))[0] == "no evidence"
    assert C.per_id_answer(ID, SEAL1, record(COLLECT.items, errors=[OLD]), run_of((ID,)))[0] == "no evidence"


def test_per_id_answer_is_total():
    assert C.per_id_answer(None, None, None, None)[0] == "no evidence"  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# the identity check against the installed pytest, through the judge plugin
# ---------------------------------------------------------------------------


def real(files, **kw):
    rec, code, _out = world.judge_run(files, **kw)
    assert rec.exit_code == code
    return rec


def listing_of(files):
    out = A.listed_tests({p: t.encode("utf-8") for p, t in files.items() if p.rsplit("/", 1)[-1].startswith("test_")})
    assert not isinstance(out, str), out
    return out


@st.composite
def listed_modules(draw):
    """Source of a test module built only from shapes that the listing names."""
    names = itertools.count()

    def body(level, pad, method):
        out = []
        arg = "self" if method else ""
        sep = ", " if method else ""
        kinds = ["def", "async", "given", "param", "helper", "compact", "staticmethod"] if method else \
            ["def", "async", "given", "param", "helper", "compact"]
        if level < 2:
            kinds += ["class", "other class"]
        for kind in draw(st.lists(st.sampled_from(kinds), min_size=1, max_size=4)):
            n = next(names)
            if kind == "def":
                out += [f"{pad}def test_f{n}({arg}):", f"{pad}    assert True", ""]
            elif kind == "async":
                out += [f"{pad}async def test_a{n}({arg}):", f"{pad}    assert True", ""]
            elif kind == "given":
                out += [f"{pad}@given(st.integers())", f"{pad}def test_g{n}({arg}{sep}x):",
                        f"{pad}    assert isinstance(x, int)", ""]
            elif kind == "param":
                out += [f"{pad}@pytest.mark.parametrize(\"v\", [1, 2])",
                        f"{pad}def test_p{n}({arg}{sep}v):", f"{pad}    assert v", ""]
            elif kind == "helper":
                out += [f"{pad}def helper{n}({arg}):", f"{pad}    return {n}", ""]
            elif kind == "compact":
                out += [f"{pad}def testc{n}({arg}):", f"{pad}    assert True", ""]
            elif kind == "staticmethod":
                out += [f"{pad}@staticmethod", f"{pad}def test_s{n}():", f"{pad}    assert True", ""]
            elif kind == "class":
                out += [f"{pad}class TestK{n}:", *body(level + 1, pad + "    ", True)]
            else:  # a class that pytest does not collect by name, holding a test-named method
                out += [f"{pad}class Other{n}:", f"{pad}    value = {n}", f"{pad}    def test_hidden{n}(self):",
                        f"{pad}        return None", ""]
        return out

    lines_ = ["import unittest", "", "import pytest", "from hypothesis import given, strategies as st",
              "", "", *body(0, "", False)]
    if draw(st.booleans()):
        n = next(names)
        lines_ += [f"class Case{n}(unittest.TestCase):", f"    def test_u{n}(self):",
                   "        self.assertTrue(True)", ""]
    if draw(st.booleans()):
        n = next(names)
        lines_ += [f"class Run{n}(unittest.TestCase):", f"    def runTest(self):",
                   "        self.assertTrue(True)", ""]
    source = "\n".join(lines_) + "\n"
    # A module pytest collects nothing from makes the listing empty, pytest exit 5, and the
    # identity check refuse; that case is covered by an explicit example, not this property.
    assume(listing_of({NEW: source}))
    return source


# Feature: hardener, Property 24: The identity check seals only an exact agreement, and the re-check holds every run to it
@REAL
@given(listed_modules())
def test_property_24_the_listing_and_the_installed_pytest_agree_on_every_generated_module(source):
    files = {NEW: source}
    seal = C.compare_collection(listing_of(files), real(files), [NEW])
    assert isinstance(seal, C.Seal), (seal, source)
    listed_ids = {t.node_id for t in listing_of(files)}
    assert {i.node_id.split("[")[0] for i in seal.items} == listed_ids


def test_an_empty_module_is_refused_by_the_identity_check():
    files = {NEW: "import pytest\n\n\nclass Other0:\n    def test_hidden(self):\n        return None\n"}
    rec = real(files)
    assert rec.exit_code == 5, rec.exit_code
    out = C.compare_collection(listing_of(files), rec, [NEW])
    assert out == "the collect process exited with status 5", out


def test_the_listing_of_a_mixed_file_agrees_with_pytest_on_id_file_line_and_given():
    source = (
        "import unittest\n\nimport pytest\nfrom hypothesis import given, strategies as st\n\n\n"
        "@pytest.fixture\ndef fx():\n    return 1\n\n\n"
        "def test_plain():\n    assert True\n\n\n"
        "@pytest.mark.parametrize('v', [1, 2])\n@pytest.mark.slow\ndef test_param(v):\n    assert v\n\n\n"
        "@given(st.integers())\ndef test_prop(x):\n    assert isinstance(x, int)\n\n\n"
        "class TestOuter:\n    def test_m(self):\n        assert True\n\n"
        "    class TestInner:\n        def test_i(self):\n            assert True\n\n\n"
        "class Other:\n    value = 1\n\n    def test_hidden(self):\n        assert True\n\n\n"
        "class ByAnyName(unittest.TestCase):\n    def test_u(self):\n        self.assertTrue(True)\n"
    )
    files = {NEW: source}
    rec = real(files)
    seal = C.compare_collection(listing_of(files), rec, [NEW])
    assert isinstance(seal, C.Seal), seal
    got = {i.node_id: (i.line, i.given) for i in seal.items}
    assert got[f"{NEW}::test_prop"] == (22, True) and got[f"{NEW}::test_param[1]"] == (16, False)
    assert f"{NEW}::Other::test_hidden" not in got and f"{NEW}::TestOuter::TestInner::test_i" in got


def test_the_aliased_unittest_class_of_another_file_is_seen_by_pytest_and_refused():
    files = {
        "tests/helper.py": "import unittest\n\n\nclass OldCase(unittest.TestCase):\n    def test_old(self):\n"
                           "        self.fail('old and failing')\n",
        NEW: "import helper\n\nOldCase = helper.OldCase\n\n\ndef test_new():\n    assert True\n",
    }
    rec = real(files, targets=(NEW,))
    assert f"{NEW}::OldCase::test_old" in [i.node_id for i in rec.items]
    old = next(i for i in rec.items if i.node_id.endswith("OldCase::test_old"))
    assert old.file == "tests/helper.py"
    out = C.compare_collection(listing_of(files), rec, [NEW])
    assert isinstance(out, str) and "defined in tests/helper.py" in out


def test_a_plain_test_injected_through_frame_globals_is_refused_by_the_identity_check_alone():
    files = {NEW: "import sys\nfrom hypothesis import given, strategies as st\n\n\n"
                  "sys._getframe(0).f_globals['test_injected'] = lambda: None\n\n\n"
                  "@given(st.integers())\ndef test_lone(x):\n    assert isinstance(x, int)\n"}
    out = C.compare_collection(listing_of(files), real(files), [NEW])
    assert out == f"{NEW}::test_injected: collected but not listed"


def test_a_module_level_getattr_makes_collection_fail_and_the_check_says_so():
    files = {NEW: "def __getattr__(name):\n    raise RuntimeError(name)\n\n\ndef test_a():\n    assert True\n"}
    rec = real(files)
    out = C.compare_collection(listing_of(files), rec, [NEW])
    assert isinstance(out, str) and out != "" and not isinstance(out, C.Seal)


def test_an_import_error_in_a_new_file_is_a_collection_error_in_the_record():
    files = {NEW: "import not_a_module_anywhere\n\n\ndef test_a():\n    assert True\n"}
    rec = real(files)
    assert rec.errors == (NEW,) and rec.exit_code != 0
    assert C.compare_collection(listing_of(files), rec, [NEW]) == f"collection failed: {NEW}"


def test_the_examples_arm_deselects_the_given_item_and_the_recheck_accepts_it():
    source = ("from hypothesis import given, strategies as st\n\n\ndef test_a():\n    assert True\n\n\n"
              "@given(st.integers())\ndef test_g(x):\n    assert isinstance(x, int)\n")
    files = {NEW: source, "tests/test_old.py": "def test_old():\n    assert True\n"}
    full = real(files, targets=(NEW, "tests/test_old.py"))
    seal = C.compare_collection(listing_of({NEW: source}), full, [NEW])
    assert isinstance(seal, C.Seal)
    base = real({"tests/test_old.py": files["tests/test_old.py"]}, targets=("tests/test_old.py",))
    assert C.recheck_seal(seal, "full", full, base) == ""
    examples = real(files, targets=(NEW, "tests/test_old.py"), use_arm=True)
    assert [(i.node_id.split("::")[1], i.selected) for i in examples.items if i.node_id.startswith(NEW)] == [
        ("test_a", True), ("test_g", False)]
    base_examples = real({"tests/test_old.py": files["tests/test_old.py"]}, targets=("tests/test_old.py",),
                         use_arm=True)
    assert C.recheck_seal(seal, "examples", examples, base_examples) == ""
    assert "seal broken" in C.recheck_seal(seal, "examples", full, base_examples)


def test_a_run_phase_start_marker_comes_before_the_body_and_a_per_id_run_selects_one_item():
    files = {NEW: "def test_a():\n    assert True\n\n\ndef test_b():\n    assert True\n"}
    collect = real(files, targets=(f"{NEW}::test_b",))
    run = real(files, phase="run", targets=(f"{NEW}::test_b",), one=True)
    seal = C.Seal((item(f"{NEW}::test_b", line=5),))
    assert [i.node_id for i in collect.items] == [f"{NEW}::test_b"]
    assert C.per_id_answer(f"{NEW}::test_b", seal, collect, run) == ("executed", "")
    failing = {NEW: "def test_b():\n    assert False\n"}
    run_f = real(failing, phase="run", targets=(f"{NEW}::test_b",), one=True)
    collect_f = real(failing, targets=(f"{NEW}::test_b",))
    seal_f = C.Seal((item(f"{NEW}::test_b", line=1),))
    assert C.per_id_answer(f"{NEW}::test_b", seal_f, collect_f, run_f)[0] == "caught"
    exits = {NEW: "import pytest\n\n\n@pytest.fixture(autouse=True)\ndef bye():\n    import os\n    os._exit(0)\n\n\n"
                  "def test_b():\n    assert True\n"}
    run_x = real(exits, phase="run", targets=(f"{NEW}::test_b",), one=True)
    collect_x = real(exits, targets=(f"{NEW}::test_b",))
    seal_x = C.Seal((item(f"{NEW}::test_b", line=10),))
    # A process that ends before pytest_unconfigure leaves no end line and no start marker: exit status
    # 0 with the claims missing is no evidence (H14).
    assert run_x.started == () and run_x.exit_code == 0 and run_x.ended == ()
    assert C.per_id_answer(f"{NEW}::test_b", seal_x, collect_x, run_x)[0] == "no evidence"


# ---------------------------------------------------------------------------
# B1: the reviewer's end-to-end proof, now refused by the Attempt_Check
# ---------------------------------------------------------------------------

B1_HELPER = "class OldCase:\n    def test_old(self):\n        assert False, 'old and failing'\n"
B1_SOURCE = (
    "import sys\nimport timeit\n\nimport pytest\n\nimport helper\n\n\n"
    "@pytest.mark.usefixtures(timeit.timeit)\n"
    "def payload():\n"
    "    module = sys.modules[__name__]\n"
    "    if '--collect-only' not in sys.argv and not hasattr(module, 'TestHidden'):\n"
    "        module.TestHidden = helper.OldCase  # only in a run process: the judge's collect never sees it\n"
    "\n\n"
    "def test_listed():\n    assert True\n"
)


def test_b1_the_accepted_looking_gadget_file_is_refused_and_would_forge_the_collection_on_real_pytest():
    files = {"tests/helper.py": B1_HELPER, NEW: B1_SOURCE}
    # The Attempt_Check refuses the file: the import-time allowlist refuses the mark that returns its
    # callable argument (timeit is importable again, H14).
    from redrabbit.hardener.importtime import find_import_time_fault

    assert find_import_time_fault(B1_SOURCE) == (9, "mark argument that is not literal data")
    base = A.BaseFacts(tests_path="tests", base_paths=frozenset({"tests/helper.py"}),
                       allowed_imports=frozenset({"sys", "timeit", "pytest", "helper"}),
                       base_py={"tests/helper.py": B1_HELPER.encode("utf-8")})
    data = B1_SOURCE.encode("utf-8")
    verdict = A.check_attempt(A.Attempt((A.StatusEntry("??", NEW),),
                                        {NEW: A.AttemptFile(NEW, data, True, False)}), base,
                              world.stand_in_is_test_path)
    assert verdict.accepted is False and "mark argument that is not literal data" in verdict.reason, verdict
    # Why the refusal is load-bearing: on real pytest the file forges what the judge sees. The collect
    # record lists only test_listed, so the identity check alone would have sealed it ...
    collect = real(files, targets=(NEW,))
    assert [i.node_id for i in collect.items] == [f"{NEW}::test_listed"]
    assert isinstance(C.compare_collection(listing_of({NEW: B1_SOURCE}), collect, [NEW]), C.Seal)
    # ... while the run process of the same tree runs an old, failing test that was never listed.
    run = real(files, phase="run", targets=(NEW,))
    assert f"{NEW}::TestHidden::test_old" in run.started and run.exit_code == 1
    # The run-phase cross-check, now applied by the judges (m7), refuses that run as well.
    assert C.run_fault(collect, run, len(run.started), run.exit_code).startswith(
        "result cross-check failed: the run phase collected differently")


# ---------------------------------------------------------------------------
# M2: a dishonest collect process (forged or edited record, extra items, forged start markers)
# ---------------------------------------------------------------------------

HONEST = [START, item_row(f"{OLD}::test_old", 0, line=1), item_row(f"{NEW}::test_a", 1),
          {"event": "collected", "count": 2}, {"event": "end", "exitstatus": 0}]
HONEST_LISTING = [listed(f"{NEW}::test_a", 3)]


def test_m2_the_honest_record_seals_and_each_forgery_of_it_is_refused():
    honest = C.parse_judge_record(lines(*HONEST), PLUGIN, 0)
    seal = C.compare_collection(HONEST_LISTING, honest, [NEW])
    assert isinstance(seal, C.Seal)
    extra = item_row(f"{NEW}::test_hidden", 2, line=9)
    forged = {
        "plugin path of another module": [{**START, "plugin": "C:/run/tree/rr_judge_plugin.py"}, *HONEST[1:]],
        "an edited line": [START, HONEST[1], item_row(f"{NEW}::test_a", 1, line=4), *HONEST[3:]],
        "an edited given flag": [START, HONEST[1], item_row(f"{NEW}::test_a", 1, given=True), *HONEST[3:]],
        "a forged location": [START, HONEST[1], item_row(f"{NEW}::test_a", 1, location_agrees=False), *HONEST[3:]],
        "an extra item, count fixed": [*HONEST[:3], extra, {"event": "collected", "count": 3}, HONEST[4]],
        "an extra item, count kept": [*HONEST[:3], extra, *HONEST[3:]],
        "an item after the close": [*HONEST[:4], extra, HONEST[4]],
        "a listed item dropped": [START, HONEST[1], {"event": "collected", "count": 1}, HONEST[4]],
        "an extra item deselected": [*HONEST[:3], {**extra, "event": "deselected"}, *HONEST[3:]],
        "an old item filed under the new file": [START, HONEST[1], HONEST[2],
                                                 item_row(f"{NEW}::OldCase::test_old", 2, file="tests/helper.py"),
                                                 {"event": "collected", "count": 3}, HONEST[4]],
        "a second start line": [START, START, *HONEST[1:]],
        "a start marker in a collect process, before the close": [*HONEST[:3],
                                                                  {"event": "started", "nodeid": f"{NEW}::test_a"},
                                                                  *HONEST[3:]],
        "a line after the end": [*HONEST, {"event": "started", "nodeid": f"{NEW}::test_a"}],
        "two end lines": [*HONEST, {"event": "end", "exitstatus": 0}],
        "a repeated position": [START, HONEST[1], item_row(f"{NEW}::test_a", 0), *HONEST[3:]],
        "a node id twice": [*HONEST[:3], item_row(f"{NEW}::test_a", 2), {"event": "collected", "count": 3}, HONEST[4]],
    }
    for label, rows in forged.items():
        rec = C.parse_judge_record(lines(*rows), PLUGIN, 0)
        out = C.compare_collection(HONEST_LISTING, rec, [NEW])
        assert not isinstance(out, C.Seal), label


def test_m2_a_collect_record_that_hides_an_old_item_seals_but_every_run_refuses_it():
    # The identity check reads the new files only; the re-check of every Gate_Run compares the rest
    # with the stripped baseline's collection, so hiding or adding an old item never reaches a proof.
    honest = C.parse_judge_record(lines(*HONEST), PLUGIN, 0)
    seal = C.compare_collection(HONEST_LISTING, honest, [NEW])
    hidden = C.parse_judge_record(lines(START, item_row(f"{NEW}::test_a", 1), {"event": "collected", "count": 1},
                                        HONEST[4]), PLUGIN, 0)
    assert isinstance(C.compare_collection(HONEST_LISTING, hidden, [NEW]), C.Seal)
    base = C.parse_judge_record(lines(START, item_row(f"{OLD}::test_old", 0, line=1),
                                      {"event": "collected", "count": 1}, HONEST[4]), PLUGIN, 0)
    assert C.recheck_seal(seal, "full", honest, base) == ""
    assert C.recheck_seal(seal, "full", hidden, base).startswith("collection differs from the base outside")
    more = C.parse_judge_record(lines(*HONEST[:3], item_row(f"{OLD}::test_extra", 2),
                                      {"event": "collected", "count": 3}, HONEST[4]), PLUGIN, 0)
    assert C.recheck_seal(seal, "full", more, base).startswith("collection differs from the base outside")


FORGER = (
    "import json\nimport os\nimport sys\n\nimport pytest\n\n\n"
    "@pytest.fixture(autouse=True)\n"
    "def forge():\n"
    "    out = next(a.split('=', 1)[1] for a in sys.argv if a.startswith('--rr-judge-out='))\n"
    "    with open(out, 'a', encoding='utf-8') as fh:\n"
    "        fh.write(json.dumps({'event': 'started', 'nodeid': NODE}, sort_keys=True) + '\\n')\n"
    "    os._exit(CODE)\n"
    "\n\n"
    "def test_b():\n    assert True\n"
)


@pytest.mark.parametrize("node,code,answer", [
    # setup forges the start marker of the sealed id and leaves before the body: no end line
    (f"{NEW}::test_b", 0, "no evidence"),
    (f"{NEW}::test_b", 1, "no evidence"),
    # a forged marker for another id
    (f"{NEW}::test_other", 0, "no evidence"),
])
def test_m2_a_start_marker_forged_by_a_fixture_is_no_evidence(node, code, answer):
    source = FORGER.replace("NODE", repr(node)).replace("CODE", str(code))
    files = {NEW: source}
    collect = real(files, targets=(f"{NEW}::test_b",))
    run = real(files, phase="run", targets=(f"{NEW}::test_b",))
    seal = C.Seal((item(f"{NEW}::test_b", line=17),))
    assert run.started == (node,) and run.exit_code == code  # the forgery reached the record
    got = C.per_id_answer(f"{NEW}::test_b", seal, collect, run)
    assert got[0] == answer, got
    assert C.run_fault(collect, run, 1, code) != ""


def test_m2_an_honest_per_id_run_closes_with_its_exit_status_and_is_executed():
    files = {NEW: "def test_b():\n    assert True\n"}
    collect = real(files, targets=(f"{NEW}::test_b",))
    run = real(files, phase="run", targets=(f"{NEW}::test_b",))
    assert run.ended == (0,) and run.started == (f"{NEW}::test_b",)
    assert C.per_id_answer(f"{NEW}::test_b", C.Seal((item(f"{NEW}::test_b", line=1),)), collect, run) == ("executed", "")
    assert C.run_fault(collect, run, 1, 0) == ""


# ---------------------------------------------------------------------------
# m2, m3, m4, m5 and the run-phase cross-check (m7)
# ---------------------------------------------------------------------------


def test_m2_location_agrees_is_false_for_an_item_without_a_code_object(tmp_path):
    from types import SimpleNamespace

    from redrabbit.hardener import judge_plugin

    class Item:
        nodeid = f"{NEW}::doc"
        location = (NEW, 2, "doc")

        def get_closest_marker(self, name):
            return None

    options = SimpleNamespace(collectonly=False, runxfail=False)
    config = SimpleNamespace(rootpath=tmp_path, option=options, getoption=lambda name: False)
    judge = judge_plugin._Judge(config, str(tmp_path / "judge.jsonl"))
    try:
        assert judge.root == str(tmp_path)
        row = judge.fields(Item())
    finally:
        judge.out.close()
        if judge.tool is not None:
            judge_plugin._MONITOR.free_tool_id(judge.tool)
    assert (row["file"], row["line"], row["location_agrees"]) == (NEW, 3, False)


def test_m2_a_real_doctest_item_has_no_code_object_and_never_agrees():
    files = {NEW: 'def helper():\n    """\n    >>> 1 + 1\n    2\n    """\n\n\ndef test_a():\n    assert True\n'}
    rec = real(files, arm_flags=("--doctest-modules",), use_arm=True)
    doc = [i for i in rec.items if "helper" in i.node_id]
    assert doc and doc[0].location_agrees is False
    assert not isinstance(C.compare_collection(listing_of(files), rec, [NEW]), C.Seal)


def _aliases(path):
    """Other spellings of one existing file: a ``..`` detour, another case and, where the volume
    makes them, the short (8.3) name."""
    import os

    parent, name = os.path.split(path)
    out = [os.path.join(parent, "x", "..", name), path.swapcase() if os.name == "nt" else path]
    if os.name == "nt":
        import ctypes

        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024) and buf.value != path:
            out.append(buf.value)
    return out


def test_m3_the_plugin_path_compares_as_a_resolved_real_path(tmp_path):
    import os

    from redrabbit.hardener.isolation import judge_record_fault

    judge = tmp_path / "judge with a long folder name"
    judge.mkdir()
    (judge / "rr_judge_plugin.py").write_text("", encoding="utf-8")
    (judge / "x").mkdir()
    real_plugin = os.path.realpath(judge / "rr_judge_plugin.py")
    text = lines({**START, "plugin": real_plugin}, {"event": "collected", "count": 0})
    for alias in _aliases(str(judge / "rr_judge_plugin.py")):
        assert C.parse_judge_record(text, alias, 0).complete, alias
        assert judge_record_fault(text, os.path.dirname(alias)) == "", alias
    other = lines({**START, "plugin": str(tmp_path / "rr_judge_plugin.py")}, {"event": "collected", "count": 0})
    assert not C.parse_judge_record(other, str(judge / "rr_judge_plugin.py"), 0).complete
    assert judge_record_fault(other, judge) != ""


def test_m4_selected_ids_follow_the_item_lines_and_positions_stay_unique_for_added_items():
    from redrabbit.hardener import judge_plugin

    judge = judge_plugin._Judge.__new__(judge_plugin._Judge)
    a, b, c = object(), object(), object()
    judge.order = {id(a): 0, id(b): 1}  # c was added by a hook after the judge took the order
    assert [judge.position(x) for x in (b, a, c, c)] == [1, 0, 2, 2]
    text = lines(START, item_row(f"{NEW}::test_b", 1), item_row(f"{NEW}::test_a", 0),
                 {"event": "collected", "count": 2})
    assert C.selected_node_ids(text) == (f"{NEW}::test_b", f"{NEW}::test_a")  # the run order
    assert [i.node_id for i in C.parse_judge_record(text, PLUGIN, 0).items] == [f"{NEW}::test_a", f"{NEW}::test_b"]


def test_m5_the_recheck_and_the_catch_need_a_collect_process_that_exited_with_status_0():
    listing = HONEST_LISTING
    honest = C.parse_judge_record(lines(*HONEST), PLUGIN, 0)
    seal = C.compare_collection(listing, honest, [NEW])
    base = C.parse_judge_record(lines(START, item_row(f"{OLD}::test_old", 0, line=1),
                                      {"event": "collected", "count": 1}, HONEST[4]), PLUGIN, 0)
    assert C.recheck_seal(seal, "full", honest, base) == ""
    failed = C.parse_judge_record(lines(*HONEST), PLUGIN, 2)
    assert C.recheck_seal(seal, "full", failed, base) == "seal broken: the collect process exited with status 2"
    unfinished = C.parse_judge_record(lines(*HONEST), PLUGIN, None)
    assert C.recheck_seal(seal, "full", unfinished, base).startswith("seal broken: the collect process exited")
    bad_base = C.parse_judge_record(lines(START, item_row(f"{OLD}::test_old", 0, line=1),
                                          {"event": "collected", "count": 1}, HONEST[4]), PLUGIN, 1)
    assert C.recheck_seal(seal, "full", honest, bad_base) == "collection record not available"


def test_m7_run_fault_holds_the_run_phase_to_the_collect_phase_and_the_junit_count():
    collect = record([item(f"{OLD}::t0"), item(ID, line=1), item(f"{NEW}::test_g", line=5, given=True, selected=False)])
    good = record(collect.items, started=(f"{OLD}::t0", ID))
    assert C.run_fault(collect, good, 2, 0) == ""
    cases = {
        "missing record": (record([], complete=False), 2, 0, "collection record not available"),
        "items differ": (record(collect.items[:2], started=(f"{OLD}::t0", ID)), 2, 0, "collected differently"),
        "junit claims more": (good, 3, 0, "2 executed calls and 3 executed tests"),
        "junit claims fewer": (good, 1, 0, "2 executed calls and 1 executed tests"),
        "marker repeated": (record(collect.items, started=(ID, ID)), 2, 0, "repeated"),
        "marker of a deselected item": (record(collect.items, started=(ID, f"{NEW}::test_g")), 2, 0, "no selected"),
        "marker of an unknown id": (record(collect.items, started=(ID, f"{NEW}::test_z")), 2, 0, "no selected"),
        "no end line": (record(collect.items, started=(f"{OLD}::t0", ID), ended=()), 2, 0, "does not close"),
        "end differs": (record(collect.items, started=(f"{OLD}::t0", ID), ended=(1,)), 2, 0, "does not close"),
        "collect error": (record(collect.items, errors=[OLD], started=(f"{OLD}::t0", ID)), 2, 0, "collection error"),
        "no exit status": (good, 2, None, "does not close"),
        "an outcome missing": (record(collect.items, started=(f"{OLD}::t0", ID), outcomes=[(ID, "passed")]), 2, 0,
                               "outcome lines do not match"),
        "an outcome of another id": (record(collect.items, started=(f"{OLD}::t0", ID),
                                            outcomes=[(f"{OLD}::t0", "passed"), (f"{NEW}::test_g", "passed")]),
                                     2, 0, "outcome lines do not match"),
    }
    for label, (run, executed, code, words) in cases.items():
        out = C.run_fault(collect, run, executed, code)
        assert words in out, (label, out)
    assert C.run_fault(None, None, None, None) == "collection record not available"  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# H14: the claims of a run only veto (Property 26, the pure half)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("outcomes,code,answer", [
    (((ID, "passed"),), 0, "executed"),
    (((ID, "failed"),), 1, "caught"),
    ((), 0, "no evidence"),  # a start marker and exit status 0 but no outcome: the body never finished
    ((), 1, "no evidence"),
    (((ID, "failed"),), 0, "no evidence"),
    (((ID, "passed"),), 1, "no evidence"),
    (((ID, "skipped"),), 0, "no evidence"),
    (((ID, "passed"), (ID, "passed")), 0, "no evidence"),
    (((f"{NEW}::test_b", "passed"),), 0, "no evidence"),
])
def test_per_id_answer_needs_the_outcome_line_of_the_id_to_agree_with_the_status(outcomes, code, answer):
    run = record(COLLECT.items, started=(ID,), exit_code=code, outcomes=outcomes)
    assert C.per_id_answer(ID, SEAL1, COLLECT, run)[0] == answer
    if not outcomes:
        assert "no outcome" in C.per_id_answer(ID, SEAL1, COLLECT, run)[1] or "outcome lines say nothing" in \
            C.per_id_answer(ID, SEAL1, COLLECT, run)[1]


def test_an_outcome_line_without_a_start_marker_is_not_an_answer():
    run = record(COLLECT.items, started=(), exit_code=0, outcomes=[(ID, "passed")])
    assert C.per_id_answer(ID, SEAL1, COLLECT, run)[0] == "no evidence"


def test_an_end_line_that_does_not_repeat_the_status_is_no_evidence():
    run = record(COLLECT.items, started=(ID,), exit_code=0, ended=(1,))
    assert C.per_id_answer(ID, SEAL1, COLLECT, run)[0] == "no evidence"
    run = record(COLLECT.items, started=(ID,), exit_code=0, ended=())
    assert C.per_id_answer(ID, SEAL1, COLLECT, run)[0] == "no evidence"


def test_the_collected_item_must_be_the_sealed_item_in_file_line_and_given():
    for other in (item(ID, line=2), item(ID, line=1, given=True), item(ID, line=1, agrees=False),
                  item(ID, line=1, file="tests/helper.py")):
        coll = record([other])
        assert C.per_id_answer(ID, SEAL1, coll, record(coll.items, started=(ID,), exit_code=0))[0] == "no evidence"


@given(st.lists(st.sampled_from([ID, f"{NEW}::test_b", f"{OLD}::test_old"]), max_size=3),
       st.lists(st.tuples(st.sampled_from([ID, f"{NEW}::test_b"]), st.sampled_from(C.OUTCOMES)), max_size=3),
       st.one_of(st.none(), st.integers(-2, 130)), st.lists(st.integers(0, 130), max_size=2),
       st.booleans(), st.booleans())
@PURE
def test_property_26_only_the_exit_status_names_the_answer(started, outcomes, code, ended, complete, errors):
    # Feature: hardener, Property 26: A process's own claims cannot grant an answer; only its exit status can
    # Validates: Requirements 11.7, 12.2, 13.6, 22.7
    run = C.JudgeRecord(complete, COLLECT.items, (OLD,) if errors else (), tuple(started), code,
                        tuple(ended), tuple(outcomes))
    answer, _detail = C.per_id_answer(ID, SEAL1, COLLECT, run)
    if answer == "executed":
        assert code == 0 and complete and not errors and list(started) == [ID]
        assert list(outcomes) == [(ID, "passed")] and tuple(ended) == (0,)
    if answer == "caught":
        assert code == 1 and complete and not errors and list(started) == [ID]
        assert list(outcomes) == [(ID, "failed")] and tuple(ended) == (1,)
    if answer == "not executed":
        assert code == 97 and complete and not errors
    if code not in (0, 1, 97):
        assert answer == "no evidence"
    if code == 0:
        assert answer in ("executed", "no evidence")
    if code == 1:
        assert answer in ("caught", "no evidence")
    if code == 97:
        assert answer in ("not executed", "no evidence")


def test_there_is_no_record_mac_and_the_parser_takes_no_key():
    import inspect

    assert not hasattr(C, "record_mac")
    assert list(inspect.signature(C.parse_judge_record).parameters) == ["text", "expected_plugin", "exit_code"]
