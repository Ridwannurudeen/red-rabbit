"""Scrubbing and shaping the container's answer (task 2.4; requirements 8.1 and 7.6)."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from livedrill import config
from livedrill.scrub import BadResult, scrub_text, shape_result, timeout_result


def gate(gid: str, name: str, **over) -> dict:
    base = {"id": gid, "name": name, "verdict": "ESCAPED", "reason": "", "failing": [], "first_error": "",
            "selected": 28, "executed": 28, "exit_code": 0, "seconds": 0.5}
    base.update(over)
    return base


def line(**over) -> bytes:
    data = {"ok": True, "layers": {"landlock": "applied, ABI 3, 12 rules", "seccomp": "applied, x86_64"},
            "gates": [gate("before", "Tests before"), gate("after", "Tests after", selected=42, executed=42)]}
    data.update(over)
    return json.dumps(data).encode("utf-8") + b"\n"


def test_control_characters_become_spaces_except_newline() -> None:
    assert scrub_text("a\x00b\x07c\x1bd\te\rf\ng\x7fh\x85i") == "a b c d e f\ng h i"


def test_text_is_capped_at_2048_characters() -> None:
    assert len(scrub_text("x" * 5000)) == 2048
    assert scrub_text("x" * 5000, 10) == "x" * 10
    assert config.MAX_TEXT_CHARS == 2048


def test_the_container_tree_and_host_prefixes_become_tokens() -> None:
    text = "File /tmp/w/before/skeleton/a.py and /tmp/w/after/b.py, /opt/rr/tree/x, /home/someone/x, /root/y, /Users/z, C:\\q, /mnt/c/x"
    out = scrub_text(text)
    for leaked in ("/tmp/w", "/opt/rr", "/home/", "/root/", "/Users/", "C:\\", "/mnt/"):
        assert leaked not in out
    assert "<tree>/skeleton/a.py" in out and "<path>/someone/x" in out


def test_a_non_string_scrubs_to_empty() -> None:
    for value in (None, 5, [], {}, b"x"):
        assert scrub_text(value) == ""


@settings(max_examples=100, deadline=None)
@given(st.text(max_size=3000))
def test_property_scrubbed_text_has_no_control_and_is_short(text: str) -> None:
    out = scrub_text(text)
    assert len(out) <= 2048
    assert all(ch == "\n" or (ord(ch) >= 32 and ord(ch) != 127 and not 0x80 <= ord(ch) <= 0x9F) for ch in out)


def test_a_good_line_is_shaped() -> None:
    shaped = shape_result(line())
    assert set(shaped) == {"layers", "gates"}
    assert [g["id"] for g in shaped["gates"]] == ["before", "after"]
    assert shaped["layers"]["landlock"].startswith("applied")


def test_unknown_keys_are_dropped() -> None:
    bad = gate("before", "Tests before", evil="<script>", extra=[1])
    shaped = shape_result(line(gates=[bad, gate("after", "Tests after", selected=42, executed=42)]))
    assert "evil" not in shaped["gates"][0] and "extra" not in shaped["gates"][0]
    shaped = shape_result(line(extra="x"))
    assert set(shaped) == {"layers", "gates"}


def test_every_text_is_cleaned_and_capped() -> None:
    noisy = gate("before", "Tests before", verdict="CAUGHT", exit_code=1, reason="r\x00" * 500,
                 failing=["t\x1b" * 400] * 100, first_error="E" * 9000 + "/tmp/w/before/x")
    shaped = shape_result(line(gates=[noisy, gate("after", "Tests after", selected=42, executed=42)]))
    first = shaped["gates"][0]
    assert first["reason"] == "the run did not report"  # not a fixed reason: replaced
    assert len(first["failing"]) == config.MAX_FAILING_TESTS
    assert all(len(i) <= 300 and "\x1b" not in i for i in first["failing"])
    assert first["first_error"] == "The test failed on this submission."


CANARIES = ("SRC-CANARY-7f3a", "/home/alice/x.py", "Traceback (most recent", "AssertionError: secret", "rrdrill-" + "c" * 32)


@pytest.mark.parametrize("verdict,failing", [("CAUGHT", ["skeleton/tests/test_parser.py::test_x"]), ("ESCAPED", []),
                                             ("DID_NOT_RUN", [])])
def test_no_worker_string_or_assertion_text_reaches_the_answer(verdict: str, failing: list) -> None:
    hostile = gate("before", "Tests before", verdict=verdict, exit_code=1 if failing else 0, failing=failing,
                   reason=" ".join(CANARIES), first_error=" ".join(CANARIES))
    shaped = shape_result(line(gates=[hostile, gate("after", "Tests after", selected=42, executed=42)]))
    text = json.dumps(shaped)
    for canary in CANARIES:
        assert canary not in text, canary
    assert shaped["gates"][0]["first_error"] == ("The test failed on this submission." if failing else "")


@pytest.mark.parametrize("data", [
    b"", b"\n", b"{}", b"[]\n", b"null\n", b"not json\n", b'{"ok": true}\n', b"\xff\xfe\n",
    line().rstrip(b"\n"), line() + line(), b"x\n" + line(),
    line(ok=False), line(ok=1), line(gates=[]), line(gates="x"), line(layers=[]),
    line(gates=[gate("after", "Tests after"), gate("before", "Tests before")]),
    line(gates=[gate("before", "Tests before")]),
    line(gates=[gate("before", "Tests before", verdict="MAYBE"), gate("after", "Tests after")]),
    line(gates=[gate("before", "Tests before", verdict=None), gate("after", "Tests after")]),
    line(gates=[gate("before", "Tests before", failing="x"), gate("after", "Tests after")]),
    line(gates=[gate("before", "Tests before", failing=[1]), gate("after", "Tests after")]),
    line(gates=[gate("before", "Tests before", selected=-1), gate("after", "Tests after")]),
    line(gates=[gate("before", "Tests before", selected=True), gate("after", "Tests after")]),
    line(gates=[gate("before", "Tests before", selected="28"), gate("after", "Tests after")]),
    line(gates=[gate("before", "Tests before", seconds="x"), gate("after", "Tests after")]),
    line(gates=[gate("before", "Tests before", seconds=-1), gate("after", "Tests after")]),
    line(gates=[gate("before", "Tests before", exit_code="1"), gate("after", "Tests after")]),
    line(gates=[gate("before", "Tests before", exit_code=10**6), gate("after", "Tests after")]),
    line(gates=["x", "y"]),
    b"[" * 5000 + b"\n",
])
def test_a_bad_line_is_refused(data: bytes) -> None:
    with pytest.raises(BadResult):
        shape_result(data)


def test_the_timeout_result_has_both_gates_did_not_run() -> None:
    shaped = timeout_result("timeout")
    assert [g["verdict"] for g in shaped["gates"]] == ["DID_NOT_RUN", "DID_NOT_RUN"]
    assert [g["reason"] for g in shaped["gates"]] == ["timeout", "timeout"]
    assert [g["id"] for g in shaped["gates"]] == ["before", "after"]
    assert shaped["layers"] == {"landlock": "", "seccomp": ""}


@settings(max_examples=100, deadline=None)
@given(st.binary(max_size=400))
def test_property_random_output_never_gives_anything_but_a_shape_or_a_refusal(data: bytes) -> None:
    try:
        shaped = shape_result(data)
    except BadResult:
        return
    assert set(shaped) == {"layers", "gates"}
