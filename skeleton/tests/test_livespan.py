"""Tests of ``redrabbit.livespan`` (live-drill task 1.2; requirements 1.1, 1.2, 3.1, 3.2).

The pinned ``parser.py`` is read from the object store of the repository at the pin of the
self-drill exhibit. Where the repository has no ``.git`` (a ``git archive`` copy), the tests that
need it skip with that reason.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit import livespan
from redrabbit.livespan import SpanError

REPO = Path(__file__).resolve().parents[2]
EXHIBIT = REPO / "apps" / "line" / "exhibit-self"
PARSER = "skeleton/redrabbit/parser.py"


def _pinned() -> str:
    pin = json.loads((EXHIBIT / "pin.json").read_text(encoding="utf-8"))
    done = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "cat-file", "blob", f"{pin['pin']}:{PARSER}"],
        cwd=str(REPO), capture_output=True, check=False,
    )
    if done.returncode != 0:
        pytest.skip("the repository has no git object store holding the pinned commit")
    assert hashlib.sha256(done.stdout).hexdigest() == pin["files"][PARSER]
    return done.stdout.decode("utf-8")


def _diffs() -> dict[str, str]:
    manifest = json.loads((EXHIBIT / "rabbits.json").read_text(encoding="utf-8"))
    return {entry["criterion"]: (EXHIBIT / entry["diff"]).read_text(encoding="utf-8")
            for entry in manifest["rabbits"]}


@pytest.fixture(scope="module")
def pinned() -> str:
    return _pinned()


# --- pure unit tests (no repository) ---------------------------------------------------------

SMALL = "import re\n\nX = 1\n\n\ndef a(x):\n    return x\n\n\ndef b(y):\n    return y + 1\n\n\nZ = 2\n"


def test_split_lines_follows_ast_line_ends() -> None:
    assert livespan.split_lines("a\r\nb\rc\nd") == ["a\r\n", "b\r", "c\n", "d"]
    assert livespan.split_lines("a\x0cb\u2028c\n") == ["a\x0cb\u2028c\n"]
    assert livespan.split_lines("") == []


def test_top_level_function_span() -> None:
    span = livespan.top_level_function(SMALL, "b")
    assert (span.start, span.end) == (10, 11)
    assert span.text == "def b(y):\n    return y + 1\n"


def test_decorators_belong_to_the_span() -> None:
    text = "@d\ndef f():\n    pass\n"
    assert livespan.top_level_function(text, "f").start == 1


@pytest.mark.parametrize("name", ["missing", "X"])
def test_no_single_function_is_refused(name: str) -> None:
    with pytest.raises(SpanError):
        livespan.top_level_function(SMALL, name)


def test_two_functions_of_one_name_are_refused() -> None:
    with pytest.raises(SpanError):
        livespan.top_level_function("def f():\n    pass\n\n\ndef f():\n    pass\n", "f")


def test_nested_function_is_not_top_level() -> None:
    with pytest.raises(SpanError):
        livespan.top_level_function("def f():\n    def g():\n        pass\n", "g")


def test_unparsable_text_is_refused() -> None:
    with pytest.raises(SpanError):
        livespan.top_level_function("def f(:\n", "f")


def test_replace_span_changes_only_the_span() -> None:
    out = livespan.replace_span(SMALL, "a", "def a(x):\n    return x * 2")
    assert out == SMALL.replace("    return x\n", "    return x * 2\n", 1)
    lines_before = livespan.split_lines(SMALL)
    lines_after = livespan.split_lines(out)
    assert lines_before[:5] == lines_after[:5]
    assert lines_before[7:] == lines_after[7:]


def test_replace_span_keeps_crlf_endings() -> None:
    crlf = SMALL.replace("\n", "\r\n")
    out = livespan.replace_span(crlf, "a", "def a(x):\n    return 0\n")
    assert "\n" not in out.replace("\r\n", "")
    assert out.count("\r\n") == crlf.count("\r\n")


def test_replace_span_at_end_of_file_without_newline() -> None:
    text = "def f():\n    return 1"
    assert livespan.replace_span(text, "f", "def f():\n    return 2\n") == "def f():\n    return 2"


def test_replace_span_refuses_empty_text() -> None:
    with pytest.raises(SpanError):
        livespan.replace_span(SMALL, "a", "\n\n")


def test_replace_span_may_change_the_line_count() -> None:
    out = livespan.replace_span(SMALL, "a", "def a(x):\n    y = x\n    z = y\n    return z\n")
    assert livespan.top_level_function(out, "b").start == 12


def test_signature_key_ignores_the_body_only() -> None:
    import ast

    def key(src: str) -> str:
        return livespan.signature_key(ast.parse(src).body[0])  # type: ignore[arg-type]

    base = key("def f(a, b=1, *c, d: int = 2, **e) -> int:\n    return 1\n")
    assert base == key("def f(a, b=1, *c, d: int = 2, **e) -> int:\n    return 2\n")
    assert base != key("def g(a, b=1, *c, d: int = 2, **e) -> int:\n    return 1\n")
    assert base != key("def f(a, b=2, *c, d: int = 2, **e) -> int:\n    return 1\n")
    assert base != key("def f(a, b=1, *c, d: str = 2, **e) -> int:\n    return 1\n")
    assert base != key("def f(a, b=1, *c, d: int = 2, **e) -> str:\n    return 1\n")
    assert base != key("def f(a, b=1, *c, d: int = 2, **e):\n    return 1\n")
    assert base != key("def f(a, b=1, *c, d: int = 2):\n    return 1\n")
    assert key("def f(a, /, b):\n    pass\n") != key("def f(a, b):\n    pass\n")


def test_signature_key_covers_type_parameters() -> None:
    import ast

    def key(src: str) -> str:
        return livespan.signature_key(ast.parse(src).body[0])  # type: ignore[arg-type]

    plain = key("def f(x):\n    return x\n")
    generic = key("def f[T](x):\n    return x\n")
    assert plain != generic
    assert generic == key("def f[T](x):\n    return 1\n")  # the body only
    assert generic != key("def f[U](x):\n    return x\n")  # a renamed parameter
    assert key("def f[T, U](x):\n    pass\n") != key("def f[U, T](x):\n    pass\n")  # the order
    assert key("def f[T: int](x):\n    pass\n") != key("def f[T: str](x):\n    pass\n")  # the bound
    assert key("def f[T: int](x):\n    pass\n") != generic


def test_apply_unified_diff_small() -> None:
    diff = "@@ -6,2 +6,2 @@ def a(x):\n def a(x):\n-    return x\n+    return x + 5\n"
    assert livespan.apply_unified_diff(SMALL, diff) == SMALL.replace("return x\n", "return x + 5\n", 1)


@pytest.mark.parametrize("diff", [
    "no hunk here\n",
    "@@ -6,2 +6,2 @@\n def a(x):\n-    return WRONG\n+    return x\n",
    "@@ -6,2 +6,3 @@\n def a(x):\n-    return x\n+    return x + 5\n",
    "@@ -6,1 +6,1 @@\n?bad\n",
    "@@ -6,1 +6,1 @@\n-def zzz(x):\n+def a(x):\n",
])
def test_apply_unified_diff_refuses_a_diff_that_does_not_fit(diff: str) -> None:
    with pytest.raises(SpanError):
        livespan.apply_unified_diff(SMALL, diff)


def test_overlapping_hunks_are_refused() -> None:
    diff = ("@@ -6,2 +6,2 @@\n def a(x):\n-    return x\n+    return 1\n"
            "@@ -6,2 +6,2 @@\n def a(x):\n-    return x\n+    return 1\n")
    with pytest.raises(SpanError):
        livespan.apply_unified_diff(SMALL, diff)


def test_changed_function_names_the_one_function() -> None:
    patched = livespan.replace_span(SMALL, "b", "def b(y):\n    return y - 1\n")
    assert livespan.changed_function(SMALL, patched) == "b"


def test_a_diff_that_changes_two_functions_is_refused() -> None:
    patched = livespan.replace_span(SMALL, "a", "def a(x):\n    return 0\n")
    patched = livespan.replace_span(patched, "b", "def b(y):\n    return 0\n")
    with pytest.raises(SpanError):
        livespan.changed_function(SMALL, patched)


def test_a_diff_outside_every_function_is_refused() -> None:
    with pytest.raises(SpanError):
        livespan.changed_function(SMALL, SMALL.replace("X = 1", "X = 2"))


def test_a_diff_across_a_function_and_module_code_is_refused() -> None:
    patched = SMALL.replace("X = 1", "X = 2").replace("return x\n", "return 0\n")
    with pytest.raises(SpanError):
        livespan.changed_function(SMALL, patched)


def test_an_empty_diff_is_refused() -> None:
    with pytest.raises(SpanError):
        livespan.changed_function(SMALL, SMALL)


def test_a_removed_function_is_refused() -> None:
    patched = livespan.replace_span(SMALL, "a", "def zzz(x):\n    return x\n")
    with pytest.raises(SpanError):
        livespan.changed_function(SMALL, patched)


@settings(max_examples=10, deadline=None)
@given(st.integers(min_value=-50, max_value=50), st.sampled_from(["\n", "\r\n"]))
def test_property_replacement_is_local(value: int, ending: str) -> None:
    original = SMALL.replace("\n", ending)
    out = livespan.replace_span(original, "a", f"def a(x):\n    return x + ({value})\n")
    before, after = livespan.split_lines(original), livespan.split_lines(out)
    assert before[:5] == after[:5]
    assert before[7:] == after[-len(before[7:]):]
    assert livespan.top_level_function(out, "a").text.endswith(ending)


# --- the pinned file and the six recorded diffs ----------------------------------------------

EXPECTED = {"AC-1": "_scan", "AC-2": "_legacy_id", "AC-3": "_scan", "AC-4": "_scan",
            "AC-6": "_scan", "AC-7": "parse_requirements"}


def test_the_six_recorded_diffs_map_to_their_functions(pinned: str) -> None:
    assert livespan.promise_functions(pinned, _diffs()) == EXPECTED


def test_each_recorded_diff_changes_only_inside_its_span(pinned: str) -> None:
    for promise, diff in _diffs().items():
        name = EXPECTED[promise]
        patched = livespan.apply_unified_diff(pinned, diff)
        span = livespan.top_level_function(pinned, name)
        new_span = livespan.top_level_function(patched, name)
        before, after = livespan.split_lines(pinned), livespan.split_lines(patched)
        assert before[:span.start - 1] == after[:new_span.start - 1]
        assert before[span.end:] == after[new_span.end:]
        assert span.text != new_span.text
        # the server's own replacement of the recorded function reproduces the recorded file
        assert livespan.replace_span(pinned, name, new_span.text) == patched


def test_replacing_a_function_with_itself_is_the_identity(pinned: str) -> None:
    for name in sorted(set(EXPECTED.values())):
        assert livespan.replace_span(pinned, name, livespan.top_level_function(pinned, name).text) == pinned


def test_a_diff_that_changes_two_functions_of_the_pinned_file_is_refused(pinned: str) -> None:
    diffs = _diffs()
    both = livespan.apply_unified_diff(pinned, diffs["AC-2"])  # _legacy_id
    both = livespan.apply_unified_diff(both, diffs["AC-7"])  # parse_requirements; line numbers may shift
    with pytest.raises(SpanError):
        livespan.changed_function(pinned, both)


def test_the_promise_table_is_read_not_typed(pinned: str) -> None:
    diffs = _diffs()
    swapped = {"AC-1": diffs["AC-7"], "AC-7": diffs["AC-1"]}
    assert livespan.promise_functions(pinned, swapped) == {"AC-1": "parse_requirements", "AC-7": "_scan"}


def test_the_pinned_parser_has_each_function_once(pinned: str) -> None:
    for name in set(EXPECTED.values()):
        assert livespan.top_level_function(pinned, name).name == name
