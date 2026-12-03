"""The Harden_Record reader (tasks 3.1 and 3.4).

The reader checks the keys of the hardener data model that the hardener page uses and names the
first fault as a key path. The records here are built by ``_report_support`` from the hardener
data model, version 1 (``hardenrecord`` itself is not in this workspace, so the reader is built
against that format and these stored dicts; a conditional test compares it with the hardener's
loader once that module exists).
"""

from __future__ import annotations

import ast
import copy
import importlib.util
import json
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from _report_strategies import harden_record_dicts
from _report_support import (
    PRIVATE_HARDEN_KEYS,
    PROOF_NAMES,
    fresh_rabbit_dict,
    fresh_run_dict,
    harden_promise_dict,
    harden_record_bytes,
    make_harden_dict,
    temp_folder,
)
from redrabbit.inputs import InputError
from redrabbit.report import hardenread
from redrabbit.report.hardenread import HardenError, HardenView, load_harden

DIFF = b"diff --git a/t b/t\n+x\n"


def full_record() -> dict:
    """One record with all three states, a fresh rabbit with two runs and a proposed diff."""
    fresh = fresh_rabbit_dict(
        "fresh-1", bug_shape="shape", quote="quote", diff="a diff",
        runs=[fresh_run_dict("examples", 0, "CAUGHT", "why"), fresh_run_dict("full", 2, "ESCAPED", "other")],
    )
    return make_harden_dict(
        record_sha256="c" * 64,
        promises=[
            harden_promise_dict("AC-1", 1, "CLOSED", diff_bytes=DIFF, fresh=[fresh]),
            harden_promise_dict("AC-2", 2, "NOT CLOSED", failing_proof="escape", reason="still escapes",
                                diff_bytes=DIFF),
            harden_promise_dict("AC-3", 3, "NOT RUN"),
        ],
    )


def load(d: dict) -> HardenView:
    return load_harden(harden_record_bytes(d))


# ---------------------------------------------------------------------------
# What the reader returns
# ---------------------------------------------------------------------------


def assert_view_matches(view: HardenView, d: dict) -> None:
    assert (view.version, view.spec_folder, view.base_commit) == (d["version"], d["spec_folder"], d["base_commit"])
    assert (view.record_sha256, view.started_at, view.ended_at) == (d["record_sha256"], d["started_at"], d["ended_at"])
    assert [h.promise_id for h in view.holes] == [p["promise_id"] for p in d["promises"]]
    for hole, p in zip(view.holes, d["promises"]):
        assert (hole.position, hole.selected, hole.state) == (p["promise_position"], p["selected"], p["state"])
        assert (hole.failing_proof, hole.reason, hole.diff_path) == (p["failing_proof"], p["reason"], p["diff_path"])
        assert hole.diff_sha256 == (None if p["diff"] is None else p["diff"]["sha256"])
        assert [(x.name, x.result, x.reason) for x in hole.proofs] == [
            (name, p["proofs"][name]["result"], p["proofs"][name]["reason"]) for name in PROOF_NAMES
        ]
        assert len(hole.fresh) == len(p["fresh_rabbits"])
        for fresh, f in zip(hole.fresh, p["fresh_rabbits"]):
            assert (fresh.rabbit_id, fresh.bug_shape, fresh.quote, fresh.diff) == (
                f["rabbit_id"], f["bug_shape"], f["quote"], f["diff"])
            assert (fresh.accepted, fresh.applied) == (f["accepted"], f["applied"])
            assert [(r.arm, r.seed, r.verdict, r.reason) for r in fresh.runs] == [
                (r["arm"], r["seed"], r["verdict"], r["reason"]) for r in f["runs"]]


def test_a_valid_record_is_read_into_views_in_order():
    d = full_record()
    view = load(d)
    assert_view_matches(view, d)
    assert [h.state for h in view.holes] == ["CLOSED", "NOT CLOSED", "NOT RUN"]
    assert view.holes[0].fresh[0].runs[1].seed == 2


def test_a_record_with_no_promise_is_valid():
    assert load(make_harden_dict(promises=[])).holes == ()


def test_views_are_frozen():
    view = load(full_record())
    with pytest.raises(Exception):
        view.holes[0].state = "NOT RUN"  # type: ignore[misc]


def test_the_reader_is_an_input_error_with_a_key_path():
    d = full_record()
    del d["promises"][1]["proofs"]["escape"]["result"]
    with pytest.raises(InputError) as caught:
        load(d)
    assert isinstance(caught.value, HardenError)
    assert caught.value.path == "promises[1].proofs.escape.result"
    assert "promises[1].proofs.escape.result" in str(caught.value)


def test_the_reader_imports_nothing_from_the_hardener():
    tree = ast.parse(Path(hardenread.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
            [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
        assert not any(name.startswith("redrabbit.hardener") for name in names), names


# ---------------------------------------------------------------------------
# Faults
# ---------------------------------------------------------------------------

TOP = {"version": "version", "spec_folder": "text", "base_commit": "text", "record_sha256": "text",
       "started_at": "text", "ended_at": "text", "promises": "list"}
PROMISE = {"promise_id": "text", "promise_position": "int", "selected": "bool", "state": "text",
           "failing_proof": "text_or_null", "reason": "text", "proofs": "object", "diff_path": "text_or_null",
           "diff": "object_or_null", "fresh_rabbits": "list"}
FRESH = {"rabbit_id": "text", "bug_shape": "text", "quote": "text", "diff": "text", "accepted": "bool",
         "applied": "bool", "runs": "list"}
RUN = {"arm": "text", "seed": "int", "verdict": "text", "reason": "text"}
WRONG = {"text": 5, "int": "5", "bool": 1, "list": "x", "object": "x", "text_or_null": 5,
         "object_or_null": "x", "version": 1, "sha": 5}


def used_keys(d: dict) -> list[tuple[tuple, str]]:
    """Every key that the page uses in ``d``: (path as a tuple of keys and indices, kind)."""
    out: list[tuple[tuple, str]] = [((k,), kind) for k, kind in TOP.items()]
    for i, p in enumerate(d["promises"]):
        out += [(("promises", i, k), kind) for k, kind in PROMISE.items()]
        for name in PROOF_NAMES:
            out.append((("promises", i, "proofs", name), "object"))
            out += [(("promises", i, "proofs", name, k), "text") for k in ("result", "reason")]
        if isinstance(p["diff"], dict):
            out.append((("promises", i, "diff", "sha256"), "sha"))
        for j, f in enumerate(p["fresh_rabbits"]):
            out += [(("promises", i, "fresh_rabbits", j, k), kind) for k, kind in FRESH.items()]
            for m in range(len(f["runs"])):
                out += [(("promises", i, "fresh_rabbits", j, "runs", m, k), kind) for k, kind in RUN.items()]
    return out


def path_text(path: tuple) -> str:
    text = ""
    for part in path:
        text += f"[{part}]" if isinstance(part, int) else ("." if text else "") + part
    return text


def mutate(d: dict, path: tuple, *, remove: bool, value=None) -> dict:
    out = copy.deepcopy(d)
    node = out
    for part in path[:-1]:
        node = node[part]
    if remove:
        del node[path[-1]]
    else:
        node[path[-1]] = value
    return out


def test_every_used_key_is_named_when_missing_or_of_the_wrong_type():
    d = full_record()
    keys = used_keys(d)
    assert len(keys) > 60
    for path, kind in keys:
        for broken in (mutate(d, path, remove=True), mutate(d, path, remove=False, value=WRONG[kind])):
            with pytest.raises(HardenError) as caught:
                load(broken)
            assert caught.value.path == path_text(path), (path, caught.value)


def test_a_bool_is_not_an_integer_and_an_integer_is_not_a_bool():
    d = full_record()
    for path, value in ((("promises", 0, "promise_position"), True), (("promises", 0, "selected"), 0),
                        (("promises", 0, "fresh_rabbits", 0, "runs", 0, "seed"), False)):
        with pytest.raises(HardenError) as caught:
            load(mutate(d, path, remove=False, value=value))
        assert caught.value.path == path_text(path)


@pytest.mark.parametrize("version", ["2", "", "1.0", 1, None, ["1"]])
def test_a_wrong_version_is_named(version):
    d = full_record()
    d["version"] = version
    with pytest.raises(HardenError) as caught:
        load(d)
    assert caught.value.path == "version" and repr(version) in str(caught.value)


def test_a_missing_version_is_named():
    d = full_record()
    del d["version"]
    with pytest.raises(HardenError, match="version"):
        load(d)


@pytest.mark.parametrize("state", ["closed", "CLOSED ", "OPEN", "", "NOT_CLOSED"])
def test_an_unknown_state_names_the_promise_id(state):
    d = full_record()
    d["promises"][1]["state"] = state
    with pytest.raises(HardenError) as caught:
        load(d)
    assert "'AC-2'" in caught.value.message and caught.value.path == "promises[1].state"


def test_a_repeated_promise_id_is_named():
    d = full_record()
    d["promises"][2]["promise_id"] = "AC-1"
    with pytest.raises(HardenError) as caught:
        load(d)
    assert "'AC-1'" in caught.value.message and caught.value.path == "promises[2].promise_id"


@pytest.mark.parametrize("proof", PROOF_NAMES)
@pytest.mark.parametrize("result", ["failed", "did not run", "", "PASSED"])
def test_a_closed_promise_with_a_proof_that_is_not_passed_is_refused(proof, result):
    d = full_record()
    d["promises"][0]["proofs"][proof]["result"] = result
    with pytest.raises(HardenError) as caught:
        load(d)
    assert "'AC-1'" in caught.value.message and caught.value.path == f"promises[0].proofs.{proof}.result"


def test_a_not_closed_or_not_run_promise_may_hold_a_proof_that_did_not_pass():
    d = full_record()
    assert load(d).holes[1].proofs[1].result == "failed"
    assert load(d).holes[2].proofs[0].result == "did not run"


@pytest.mark.parametrize("sha", ["", "A" * 64, "a" * 63, "g" * 64])
def test_a_diff_hash_must_be_64_lower_case_hex_characters(sha):
    d = full_record()
    d["promises"][0]["diff"]["sha256"] = sha
    with pytest.raises(HardenError) as caught:
        load(d)
    assert caught.value.path == "promises[0].diff.sha256"


@pytest.mark.parametrize("data", [b"", b"not json", b"[]", b"null", b"\xff\xfe", b'{"version": "1"', b"[" * 100000])
def test_bytes_that_are_not_a_json_object_are_refused(data):
    with pytest.raises(HardenError) as caught:
        load_harden(data)
    assert caught.value.path == "$"


def test_a_promise_that_is_not_an_object_is_named_by_index():
    d = full_record()
    d["promises"][1] = "x"
    with pytest.raises(HardenError) as caught:
        load(d)
    assert caught.value.path == "promises[1]"


# ---------------------------------------------------------------------------
# Private keys are never read
# ---------------------------------------------------------------------------


def test_private_keys_may_be_missing_or_hold_any_value_and_never_reach_a_view():
    d = full_record()
    reference = load(d)
    for p in d["promises"]:
        p["session"] = {"prompt_text": "SECRET-PROMPT"}
        p["guard_refusals"] = "not even an object"
        p["isolation"] = 5
        p["files_written"] = None
        p["attempt"] = ["x"]
    for key in PRIVATE_HARDEN_KEYS:
        d[key] = ["SECRET-" + key, {"x": 1}]
    d["remote_snapshot"] = {"origin": "SECRET-REMOTE"}
    d["unknown_future_key"] = "future"
    changed = load(d)
    assert changed == reference
    assert "SECRET" not in repr(changed)
    stripped = full_record()
    for key in (*PRIVATE_HARDEN_KEYS, "sessions_started", "headcount", "fresh_requested", "tests_path", "stopped"):
        stripped.pop(key, None)
    for p in stripped["promises"]:
        for key in ("session", "guard_refusals", "isolation", "files_written", "attempt", "escaped_rabbit_ids"):
            p.pop(key, None)
    assert load(stripped) == reference


def test_a_stored_record_file_loads():
    with temp_folder("rr-hread-") as tmp:
        path = tmp / "harden-record.json"
        path.write_bytes(harden_record_bytes(full_record()))
        assert json.loads(path.read_text(encoding="utf-8"))["version"] == "1"
        assert len(load_harden(path.read_bytes()).holes) == 3


@pytest.mark.skipif(importlib.util.find_spec("redrabbit.hardener") is None, reason="hardener not merged")
def test_every_record_that_the_hardener_loader_accepts_is_accepted_here():
    spec = importlib.util.find_spec("redrabbit.hardener.hardenrecord")
    if spec is None:
        pytest.skip("hardener not merged: no hardenrecord module")
    module = importlib.import_module("redrabbit.hardener.hardenrecord")
    loader = getattr(module, "load_file", None)
    assert callable(loader), "hardenrecord has no callable load_file"
    # The records come from the hardener's own test cases, so they follow its current schema.
    from test_harden_record import record as hardener_case
    with temp_folder("rr-hread-") as tmp:
        for d in (hardener_case(), hardener_case(promises=[])):
            path = tmp / "harden-record.json"
            path.write_bytes(harden_record_bytes(d))
            loader(path)
            load_harden(path.read_bytes())


# ---------------------------------------------------------------------------
# Property 13
# ---------------------------------------------------------------------------


@given(harden_record_dicts())
@settings(max_examples=100, deadline=None)
def test_property_13_a_valid_record_is_read_in_order(d):
    # Feature: report, Property 13: The Harden_Record reader accepts what it should and names what it rejects
    assert_view_matches(load(d), d)


@given(data=st.data(), d=harden_record_dicts(max_promises=3).filter(lambda x: len(x["promises"]) > 0))
@settings(max_examples=100, deadline=None)
def test_property_13_a_broken_used_key_is_named(data, d):
    # Feature: report, Property 13: The Harden_Record reader accepts what it should and names what it rejects
    path, kind = data.draw(st.sampled_from(used_keys(d)))
    remove = data.draw(st.booleans())
    broken = mutate(d, path, remove=remove, value=None if remove else WRONG[kind])
    with pytest.raises(HardenError) as caught:
        load(broken)
    assert caught.value.path == path_text(path)


@given(d=harden_record_dicts(), junk=st.dictionaries(st.sampled_from(PRIVATE_HARDEN_KEYS + ("extra",)), st.none() | st.text() | st.integers()))
@settings(max_examples=100, deadline=None)
def test_property_13_keys_that_the_page_does_not_use_may_hold_anything(d, junk):
    # Feature: report, Property 13: The Harden_Record reader accepts what it should and names what it rejects
    reference = load(d)
    d.update(junk)
    assert load(d) == reference
