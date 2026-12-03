"""The pure span code of the live drill (``redrabbit.livespan``).

The recorded rabbits are checked against the pinned parser when the pinned commit is in the
repository; the synthetic cases run everywhere.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit import livespan
from redrabbit.livespan import SpanError

ROOT = Path(__file__).resolve().parents[2]
EXHIBIT = ROOT / "apps" / "line" / "exhibit-self"
SAMPLE = '''"""Doc."""

import re

X = 1


def one(a, b=2):
    """One."""
    return a + b


def two(
    text: str,
) -> int:
    return len(text)


class K:
    def method(self):
        return 3


tail = 5
'''


def _pinned() -> str:
    pin = json.loads((EXHIBIT / "pin.json").read_text(encoding="utf-8"))["pin"]
    try:
        done = subprocess.run(
            ["git", "-c", "core.fsmonitor=", "show", f"{pin}:skeleton/redrabbit/parser.py"],
            cwd=ROOT, capture_output=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git is not available")
    if done.returncode != 0:
        pytest.skip("the pinned commit is not in this repository")
    return done.stdout.decode("utf-8")


def _diffs() -> dict[str, str]:
    data = json.loads((EXHIBIT / "rabbits.json").read_text(encoding="utf-8"))
    return {r["criterion"]: (EXHIBIT / r["diff"]).read_text(encoding="utf-8") for r in data["rabbits"]}


def test_top_level_function_span_and_text():
    span = livespan.top_level_function(SAMPLE, "two")
    assert (span.start, span.end) == (13, 16)
    assert span.text == "def two(\n    text: str,\n) -> int:\n    return len(text)\n"


def test_a_method_or_a_missing_name_is_not_a_top_level_function():
    with pytest.raises(SpanError):
        livespan.top_level_function(SAMPLE, "method")
    with pytest.raises(SpanError):
        livespan.top_level_function(SAMPLE, "absent")


def test_replace_span_changes_only_the_span():
    new = "def one(a, b=2):\n    return a - b\n"
    result = livespan.replace_span(SAMPLE, "one", new)
    before, after = SAMPLE.split("def one(")[0], "def two("
    assert result.startswith(before + "def one(a, b=2):\n    return a - b\n")
    assert result.endswith("\n\n\n" + after + SAMPLE.split(after, 1)[1])
    assert livespan.top_level_function(result, "one").text == new
    assert SAMPLE.split("def one(")[0] == result.split("def one(")[0]
    assert SAMPLE[SAMPLE.index("def two("):] == result[result.index("def two("):]
    assert SAMPLE.count("\n") - result.count("\n") == 1  # the docstring line is gone


def test_replace_span_keeps_a_crlf_file_in_crlf():
    text = SAMPLE.replace("\n", "\r\n")
    result = livespan.replace_span(text, "one", "def one(a, b=2):\n    return 0\n")
    assert "\n" not in result.replace("\r\n", "")
    assert "    return 0\r\n" in result


def test_replace_span_ends_with_one_line_end_and_refuses_empty_text():
    result = livespan.replace_span(SAMPLE, "one", "def one(a, b=2):\n    return 0\n\n\n\n")
    assert "    return 0\n\n\ndef two(" in result
    with pytest.raises(SpanError):
        livespan.replace_span(SAMPLE, "one", "\n\n")


def test_signature_key_ignores_the_body_and_sees_the_signature():
    keys = lambda src, name: livespan.signature_key(next(n for n, _a, _b in livespan.functions(src) if n.name == name))
    same = keys(SAMPLE, "one")
    assert same == keys(SAMPLE.replace("return a + b", "return 0"), "one")
    assert same != keys(SAMPLE.replace("def one(a, b=2)", "def one(a, b=3)"), "one")
    assert same != keys(SAMPLE.replace("def one(a, b=2)", "def one(a, c=2)"), "one")
    assert same != keys(SAMPLE.replace("def one(a, b=2)", "def one(a, b=2) -> int"), "one")
    assert keys(SAMPLE, "two") != keys(SAMPLE.replace("text: str", "text: bytes"), "two")


def test_split_lines_counts_lines_like_ast():
    assert livespan.split_lines("a\fb\n\u2028c\rd\r\ne") == ["a\fb\n", "\u2028c\r", "d\r\n", "e"]
    assert livespan.split_lines("") == []


def test_apply_unified_diff_checks_context():
    diff = "@@ -8,3 +8,3 @@\n def one(a, b=2):\n     \"\"\"One.\"\"\"\n-    return a + b\n+    return a * b\n"
    # Hunk counts: three old lines (context, context, removed), three new lines.
    assert livespan.apply_unified_diff(SAMPLE, diff).count("return a * b") == 1
    bad = diff.replace("return a + b", "return a + c")
    with pytest.raises(SpanError):
        livespan.apply_unified_diff(SAMPLE, bad)
    with pytest.raises(SpanError):
        livespan.apply_unified_diff(SAMPLE, "no hunk here")


def test_changed_function_names_the_one_function():
    patched = SAMPLE.replace("return len(text)", "return len(text) + 1")
    assert livespan.changed_function(SAMPLE, patched) == "two"


def test_a_change_in_two_functions_or_outside_one_is_refused():
    both = SAMPLE.replace("return a + b", "return 0").replace("return len(text)", "return 1")
    with pytest.raises(SpanError):
        livespan.changed_function(SAMPLE, both)
    with pytest.raises(SpanError):
        livespan.changed_function(SAMPLE, SAMPLE.replace("X = 1", "X = 2"))
    with pytest.raises(SpanError):
        livespan.changed_function(SAMPLE, SAMPLE)


@settings(max_examples=100, deadline=None)
@given(st.text(alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00\r\n"), max_size=40))
def test_property_replacing_a_span_leaves_every_other_line_byte_identical(message):
    new = f"def one(a, b=2):\n    return {message!r}\n"
    result = livespan.replace_span(SAMPLE, "one", new)
    old, got = livespan.split_lines(SAMPLE), livespan.split_lines(result)
    span = livespan.top_level_function(SAMPLE, "one")
    assert got[:span.start - 1] == old[:span.start - 1]
    assert got[len(got) - (len(old) - span.end):] == old[span.end:]
    assert livespan.top_level_function(result, "one").text == new


def test_each_recorded_rabbit_maps_to_one_function_of_the_pinned_parser():
    mapping = livespan.promise_functions(_pinned(), _diffs())
    assert mapping == {
        "AC-1": "_scan", "AC-2": "_legacy_id", "AC-3": "_scan",
        "AC-4": "_scan", "AC-6": "_scan", "AC-7": "parse_requirements",
    }


def test_each_recorded_diff_applies_and_replacing_the_function_equals_the_patched_file():
    original = _pinned()
    for key, diff in _diffs().items():
        patched = livespan.apply_unified_diff(original, diff)
        name = livespan.changed_function(original, patched)
        new_text = livespan.top_level_function(patched, name).text
        assert livespan.replace_span(original, name, new_text) == patched, key
