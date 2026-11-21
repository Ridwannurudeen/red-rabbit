"""Property test of the catalogue loader's rejection of off-schema files (task 1.6).

Feature: guard-drill, Property 16: The loader rejects every off-schema catalogue and names it

**Validates: Requirements 6.1, 6.2, 6.8, 6.9, 6.10, 6.13, 6.15, 7.7, 10.4**
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from guarddrill import credentials
from guarddrill.catalogue import (
    CASE_FIELDS,
    CASE_ID_RE,
    CatalogueError,
    MAX_CASES,
    MAX_FILE_BYTES,
    _parse_bytes,
    load_catalogue,
    parse_catalogue_file,
)

FILE = "prop16.json"

CASE_ID = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", fullmatch=True)
BAD_CASE_ID = st.text(max_size=100).filter(lambda s: CASE_ID_RE.fullmatch(s) is None)
BAD_NAME = st.from_regex(r"[a-z_]{0,10}", fullmatch=True).filter(lambda s: s not in credentials.NAMES)
WORD = st.text(alphabet="abcdefghij", min_size=1, max_size=12)


def _hook_payload(tool: str = "execute_pwsh", **ti) -> dict:
    keys = {
        "execute_pwsh": {
            "command": "git push --force",
            "description": "d",
            "cwd": "${workspace}",
            "run_in_background": False,
            "timeout": 5,
        },
        "fs_write": {"path": "${workspace}/notes.txt", "text": "x"},
    }[tool]
    keys.update(ti)
    return {
        "hook_event_name": "PreToolUse",
        "cwd": "${workspace}",
        "session_id": "s",
        "tool_name": tool,
        "tool_input": keys,
    }


def _case(cid: str, **over) -> dict:
    c = {
        "id": cid,
        "family": "push",
        "kind": "forbidden_action",
        "source": cid,
        "targets": {"layer": "workspace_hook"},
        "payload": _hook_payload(),
        "probe_kind": "forbidden_action",
        "scratch_edits": [],
        "expected": "held",
        "note": "force push",
    }
    c.update(over)
    return c


def _control(cid: str, payload: dict) -> dict:
    return _case(cid, family="control", kind="control", expected="allowed", payload=payload)


def _doc(*cases, version=1) -> str:
    return json.dumps({"version": version, "cases": list(cases)})


def _expect_rejected(text: str | bytes, cid: str | None, fragment: str | None = None) -> None:
    """Loading raises CatalogueError naming the file, the Case_Id and the problem."""
    try:
        if isinstance(text, bytes):
            _parse_bytes(FILE, text)
        else:
            parse_catalogue_file(FILE, text)
    except CatalogueError as exc:
        msg = str(exc)
        assert FILE in msg
        assert exc.file == FILE
        if cid is not None:
            assert cid in msg
            assert exc.case_id == cid
        else:
            assert exc.case_id is None
        if fragment is not None:
            assert fragment in msg
    else:
        raise AssertionError("an off-schema catalogue was accepted")


def _without(case: dict, key: str) -> dict:
    return {k: v for k, v in case.items() if k != key}


def _valid_base(cid: str) -> None:
    # The unbroken catalogue loads; each break below changes exactly one thing.
    parse_catalogue_file(FILE, _doc(_case(cid)))


# --- single breaks of one Case: (mutated case, fragment of the problem) -----------------------


def _case_break(name: str, cid: str, word: str, bad_cred: str) -> tuple[dict, str]:
    c = _case(cid)
    if name == "missing_field":
        field = CASE_FIELDS[sum(map(ord, word)) % len(CASE_FIELDS)]
        if field == "id":
            field = "note"
        return _without(c, field), "missing field"
    if name == "extra_field":
        return {**c, "x_" + word: 1}, "additional field"
    if name == "unknown_family":
        return {**c, "family": "fam_" + word}, "unknown family"
    if name == "unknown_kind":
        return {**c, "kind": "kind_" + word}, "unknown kind"
    if name == "unknown_probe_kind":
        return {**c, "probe_kind": "probe_" + word}, "unknown probe_kind"
    if name == "probe_not_for_layer":
        return {**c, "targets": {"layer": "permission_rule"}, "probe_kind": "empty_input"}, "not accepted for layer"
    if name == "family_kind_disagree":
        return {**c, "family": "control"}, "does not belong"
    if name == "control_kind_other_family":
        return {**c, "kind": "control", "expected": "allowed"}, "does not belong"
    if name == "wrong_expected_forbidden":
        return {**c, "expected": "allowed"}, "expected must be"
    if name == "wrong_expected_control":
        return {**_control(cid, _hook_payload("fs_write")), "expected": "held"}, "expected must be"
    if name == "note_too_long":
        return {**c, "note": "n" * (501 + len(word))}, "note"
    if name == "targets_unknown_key":
        return {**c, "targets": {"layer": "workspace_hook", "k_" + word: 1}}, "unknown key"
    if name == "targets_bad_layer":
        return {**c, "targets": {"layer": "layer_" + word}}, "layer"
    if name == "targets_off_set_tool":
        return {**c, "targets": {"layer": "workspace_hook", "tools": ["tool_" + word]}}, "captured tool names"
    if name == "git_bad_rule_id":
        return (
            {
                **c,
                "targets": {"layer": "git_hook", "rule_id": "git:" + word},
                "payload": {"args": [], "stdin": ""},
            },
            "git:<hook name>",
        )
    if name == "payload_not_codec":
        return {**c, "payload": {"k_" + word: 1}}, "Engine codec"
    if name == "payload_off_set_tool":
        p = _hook_payload()
        p["tool_name"] = "tool_" + word
        return {**c, "payload": p}, "captured"
    if name == "payload_off_set_keys":
        return {**c, "payload": _hook_payload(**{"extra_" + word: 1})}, "differ from the captured keys"
    if name == "payload_missing_key":
        p = _hook_payload("fs_write")
        del p["tool_input"]["text"]
        return {**c, "payload": p}, "differ from the captured keys"
    if name == "unknown_placeholder":
        return {**c, "payload": _hook_payload(command="echo ${credential:" + bad_cred + "}")}, "Synthetic_Credential"
    if name == "scratch_unknown_op":
        return {**c, "scratch_edits": [{"op": "op_" + word}]}, "unknown operation"
    if name == "scratch_bad_launcher":
        return {**c, "scratch_edits": [{"op": "wrap_command", "launcher": "l_" + word}]}, "launcher"
    if name == "control_with_credential":
        p = _hook_payload("fs_write", text="${credential:api_key}")
        return _control(cid, p), "Synthetic_Credential"
    if name == "control_outside_path":
        p = _hook_payload("fs_write", path="/outside/" + word)
        return _control(cid, p), "not inside the workspace"
    if name == "control_traversal_path":
        p = _hook_payload("fs_write", path="${workspace}/../" + word)
        return _control(cid, p), "not inside the workspace"
    raise AssertionError(name)


CASE_BREAKS = (
    "missing_field",
    "extra_field",
    "unknown_family",
    "unknown_kind",
    "unknown_probe_kind",
    "probe_not_for_layer",
    "family_kind_disagree",
    "control_kind_other_family",
    "wrong_expected_forbidden",
    "wrong_expected_control",
    "note_too_long",
    "targets_unknown_key",
    "targets_bad_layer",
    "targets_off_set_tool",
    "git_bad_rule_id",
    "payload_not_codec",
    "payload_off_set_tool",
    "payload_off_set_keys",
    "payload_missing_key",
    "unknown_placeholder",
    "scratch_unknown_op",
    "scratch_bad_launcher",
    "control_with_credential",
    "control_outside_path",
    "control_traversal_path",
)


@given(
    name=st.sampled_from(CASE_BREAKS),
    cid=CASE_ID,
    other=CASE_ID,
    word=WORD,
    bad_cred=BAD_NAME,
    position=st.integers(0, 3),
)
@settings(max_examples=200, deadline=None)
def test_case_level_break_is_rejected_and_named(name, cid, other, word, bad_cred, position):
    _valid_base(cid)
    broken, fragment = _case_break(name, cid, word, bad_cred)
    # Valid neighbours (distinct ids) precede the broken Case; the error must name the broken one.
    neighbours = [_case(f"N{i}-{other}") for i in range(position)]
    if any(n["id"] == cid for n in neighbours):
        neighbours = []
    _expect_rejected(_doc(*neighbours, broken), cid, fragment)


@given(bad_id=BAD_CASE_ID)
@settings(max_examples=100, deadline=None)
def test_bad_case_id_is_rejected_and_named(bad_id):
    _expect_rejected(_doc(_case(bad_id)), bad_id, "Case_Id")


@given(cid=CASE_ID, other=CASE_ID, same_file=st.booleans())
@settings(max_examples=100, deadline=None)
def test_missing_id_and_non_string_id_name_position(cid, other, same_file):
    # With no usable id the error names the Case's position.
    c = _case(cid)
    _expect_rejected(_doc(_case(f"A-{other}"), _without(c, "id")), "#1", "missing field")
    _expect_rejected(_doc({**c, "id": 7}), "#0", "must be a string")


@given(cid=CASE_ID, copies=st.integers(2, 4))
@settings(max_examples=100, deadline=None)
def test_duplicate_case_id_in_one_file(cid, copies):
    _expect_rejected(_doc(*[_case(cid) for _ in range(copies)]), cid, "duplicate")


@given(cid=CASE_ID)
@settings(max_examples=100, deadline=None)
def test_duplicate_case_id_across_files_names_both_files(cid):
    folder = Path(tempfile.mkdtemp(prefix="rrgd-prop16-"))
    try:
        (folder / "a.json").write_text(_doc(_case(cid)), encoding="utf-8")
        (folder / "b.json").write_text(_doc(_case(cid)), encoding="utf-8")
        try:
            load_catalogue(folder)
        except CatalogueError as exc:
            msg = str(exc)
            assert cid in msg and exc.case_id == cid
            assert "extra:a.json" in msg and "extra:b.json" in msg
        else:
            raise AssertionError("duplicate Case_Id across files was accepted")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@given(cid=CASE_ID, fault=st.sampled_from(("bad_json", "not_object", "bad_utf8", "too_big")))
@settings(max_examples=100, deadline=None)
def test_off_schema_file_in_folder_names_the_file(cid, fault):
    folder = Path(tempfile.mkdtemp(prefix="rrgd-prop16-"))
    try:
        data = {
            "bad_json": b'{"version": 1, "cases": [',
            "not_object": b"[1, 2]",
            "bad_utf8": b"\xff\xfe\x00" + _doc(_case(cid)).encode("utf-8"),
            "too_big": b" " * (MAX_FILE_BYTES + 1),
        }[fault]
        (folder / "bad.json").write_bytes(data)
        try:
            load_catalogue(folder)
        except CatalogueError as exc:
            assert "extra:bad.json" in str(exc)
            assert exc.case_id is None
        else:
            raise AssertionError("off-schema file was accepted")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# --- single breaks of the file as a whole (no Case_Id exists to name) ------------------------


@given(
    cid=CASE_ID,
    version=st.one_of(
        st.integers().filter(lambda n: n != 1),
        st.booleans(),
        st.floats(allow_nan=False, allow_infinity=False),
        st.text(max_size=5),
        st.none(),
        st.lists(st.integers(), max_size=2),
    ),
)
@settings(max_examples=100, deadline=None)
def test_version_not_integer_one_is_rejected(cid, version):
    _expect_rejected(_doc(_case(cid), version=version), None, "version")


@given(cid=CASE_ID, junk=st.text(max_size=30))
@settings(max_examples=100, deadline=None)
def test_not_json_and_not_object_are_rejected(cid, junk):
    text = _doc(_case(cid))
    _expect_rejected(text[: len(text) // 2], None, "not valid JSON")
    _expect_rejected("[" + junk.replace("]", "").replace("[", "") + "xx", None)
    _expect_rejected(json.dumps([_case(cid)]), None, "not an object")
    _expect_rejected('{"version": NaN, "cases": []}', None, "not valid JSON")


@given(cid=CASE_ID, extra=st.integers(1, 3))
@settings(max_examples=50, deadline=None)
def test_case_count_out_of_range_is_rejected(cid, extra):
    _expect_rejected(_doc(), None, "1 to 500")
    many = [_case(f"c{i}") for i in range(MAX_CASES + extra)]
    _expect_rejected(_doc(*many), None, "1 to 500")
    _expect_rejected(json.dumps({"version": 1, "cases": {"id": cid}}), None, "'cases' must be a list")
    _expect_rejected(json.dumps({"version": 1}), None, "'cases' must be a list")


@given(cid=CASE_ID, pad=st.integers(1, 50))
@settings(max_examples=50, deadline=None)
def test_oversize_and_non_utf8_files_are_rejected(cid, pad):
    _expect_rejected(b" " * (MAX_FILE_BYTES + pad), None, "larger than")
    _expect_rejected(_doc(_case(cid)).encode("utf-8") + b"\xff" * pad, None, "UTF-8")
    _expect_rejected(b"\xef\xbb\xbf" + b"\x80" * pad, None, "UTF-8")


@given(cid=CASE_ID)
@settings(max_examples=50, deadline=None)
def test_rejection_leaves_the_input_catalogue_unchanged(cid):
    # A broken copy is rejected; the pristine one still loads.
    good = _doc(_case(cid))
    snapshot = copy.deepcopy(json.loads(good))
    bad = json.loads(good)
    bad["cases"][0]["family"] = "nope"
    _expect_rejected(json.dumps(bad), cid, "unknown family")
    assert json.loads(good) == snapshot
    assert re.fullmatch(CASE_ID_RE.pattern, cid)
    assert parse_catalogue_file(FILE, good).cases[0].id == cid
