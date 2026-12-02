"""Tests for ``redrabbit.hardener.prompt``: the prompt carries nothing of the bug.

Property 7. The prompt is fixed text plus four values, so the property is checked from both
sides: rabbit texts that are unrelated to the prompt share nothing, and the measuring function
itself agrees with a brute-force longest-common-run oracle (so a text that does leak is seen).
Pure, 100 examples.
"""

from __future__ import annotations

import re

from hypothesis import assume, given, settings
from hypothesis import strategies as st

from redrabbit.hardener import prompt as PR
from redrabbit.records import Promise

PURE = settings(max_examples=100, deadline=None)

# Text for rabbit patches, claims and situations that cannot share a long run with the fixed
# prompt by accident: digits and punctuation only.
NOISE = st.text(alphabet="0123456789#@$%^&*+=~|;", min_size=0, max_size=120)
PROMISE_TEXT = st.text(
    alphabet=st.characters(blacklist_categories=("Cs", "Cc"), blacklist_characters="\r"),
    min_size=1, max_size=120)
SAFE_PATH = st.text(alphabet="abcxyz0123456789_./-", min_size=1, max_size=30).filter(
    lambda s: not PR.banned_words_in(s))


def brute_longest_run(a: str, b: str, exempt: str) -> int:
    """Longest substring of ``a`` that occurs in ``b`` and not in ``exempt`` (O(n*m) oracle)."""
    best = 0
    for i in range(len(a)):
        for j in range(i + best + 1, len(a) + 1):
            piece = a[i:j]
            if piece in b and piece not in exempt:
                best = j - i
            elif piece not in b:
                break
    return best


# Feature: hardener, Property 7: The prompt carries nothing of the bug
@PURE
@given(PROMISE_TEXT, st.lists(NOISE, max_size=4), SAFE_PATH, SAFE_PATH, st.text(alphabet="ABC-123", min_size=1, max_size=8))
def test_property_7_prompt_shares_nothing_with_rabbit_text_outside_the_promise(
        text, rabbit_texts, spec_rel, tests_path, pid):
    # the generator must not draw a rabbit text that is the tests path (or the spec path) itself
    assume(PR.shared_substring_len(f"{spec_rel}\n{tests_path}/", rabbit_texts) < PR.SHARED_LIMIT)
    promise = Promise(pid, text, 1)
    prompt = PR.build_prompt(promise, spec_rel, tests_path)
    # a rabbit text that is the promise itself is exempt; text from elsewhere shares < 20
    quoting = rabbit_texts + [text]
    assert PR.shared_substring_len(prompt, quoting, text) < PR.SHARED_LIMIT
    # no banned word outside the quoted promise (the dynamic path values are drawn clean)
    outside = prompt.replace(PR._quote(text), "")
    assert PR.banned_words_in(outside) == []
    # the verbatim promise block and the four values are in the prompt
    assert PR._quote(text) in prompt
    assert f"Promise {pid}." in prompt and spec_rel in prompt and f"{tests_path}/" in prompt
    # no other promise is named as a target
    assert outside.count("Promise ") == 1


@PURE
@given(st.text(alphabet="abc ", max_size=40), st.lists(st.text(alphabet="abc ", max_size=40), max_size=3),
       st.text(alphabet="abc ", max_size=20))
def test_shared_substring_len_agrees_with_a_brute_force_oracle(prompt, texts, exempt):
    want = max((brute_longest_run(prompt, t, exempt) for t in texts), default=0)
    assert PR.shared_substring_len(prompt, texts, exempt) == want


def test_a_run_of_the_fixed_text_inside_a_rabbit_text_is_seen():
    promise = Promise("AC-1", "The system retries a failed call.", 1)
    prompt = PR.build_prompt(promise, ".kiro/specs/x", "tests")
    fixed = PR.fixed_text()
    leak = "see: " + fixed[100:130] + " -- end"
    assert PR.shared_substring_len(prompt, [leak], promise.text) >= PR.SHARED_LIMIT
    # the same text, if it is also in the quoted promise, is exempt
    assert PR.shared_substring_len(prompt, [promise.text], promise.text) == 0
    # the rule is exact: one more character on either side of the quote that the prompt also
    # holds (here the space after "> ") is a shared run that is not in the promise text
    assert PR.shared_substring_len(prompt, ["x " + promise.text + " y"], promise.text) == len(promise.text) + 1
    # and a quote of the promise is not exempt when it is not the promise text that was named
    assert PR.shared_substring_len(prompt, [promise.text], "other") >= 20
    assert PR.shared_substring_len(prompt, [], "") == 0
    assert PR.shared_substring_len(prompt, [""], "") == 0


def test_the_threshold_is_exactly_twenty():
    assert PR.SHARED_LIMIT == 20
    prompt = "abcdefghijklmnopqrstuvwxyz"
    assert PR.shared_substring_len(prompt, ["abcdefghijklmnopqrs"], "") == 19  # 19 shared
    assert PR.shared_substring_len(prompt, ["abcdefghijklmnopqrst"], "") == 20  # 20 shared


def test_exempt_may_be_several_texts():
    assert PR.shared_substring_len("hello world", ["hello world"], ["hello", "world", "hello world"]) == 0
    assert PR.shared_substring_len("hello world", ["hello world"], ["hello", "world"]) == 11


def test_fixed_text_holds_no_banned_word_as_a_whole_word():
    fixed = PR.fixed_text()
    assert PR.banned_words_in(fixed) == []
    for word in PR.BANNED_WORDS:
        assert not re.search(rf"(?<![A-Za-z0-9_-]){re.escape(word)}(?![A-Za-z0-9_-])", fixed,
                             re.IGNORECASE), word
    # the checker finds them in other text
    for word in PR.BANNED_WORDS:
        assert PR.banned_words_in(f"a {word.upper()}, b") == [word.upper()]
    # the closing line names the agent, which is one hyphenated word and not the word rabbit
    assert "red-rabbit-hardener" in fixed
    assert PR.banned_words_in("red-rabbit-hardener") == []
    assert PR.banned_words_in("the rabbit-hole") == []


def test_the_banned_word_list_is_the_designed_one():
    assert PR.BANNED_WORDS == ("examples", "full", "reviewer", "CAUGHT", "ESCAPED", "rabbit",
                               "witness", "planter", "claim", "situation", "patch", "diff")


def test_the_prompt_states_what_the_requirements_say():
    promise = Promise("AC-7", "WHEN x THEN y.\nSecond line.", 3)
    prompt = PR.build_prompt(promise, ".kiro/specs/retry", "tests")
    for needle in (
        "Promise AC-7.", "> WHEN x THEN y.\n> Second line.", "Spec folder: .kiro/specs/retry",
        "Tests folder: tests/", "test_<words>.py", "do not check this promise",
        "Read the spec, the source code and the existing tests", "example test or property test",
        "this promise only", "only the test framework and the libraries that the existing tests already use",
        "Leave every existing file unchanged", "Do not write a skip, an expected failure, a sleep or a network call",
        'print one final line that starts with "AGENT: red-rabbit-hardener"',
    ):
        assert needle in prompt, needle
    assert prompt.rstrip().endswith("Print nothing after it.")
    # the closing line is the engine's own
    from redrabbit.agents import _closing
    assert _closing("red-rabbit-hardener") in prompt
    # nothing else of the world is in it
    for forbidden in ("drill-record", "planter-out", "harden-record", ".diff"):
        assert forbidden not in prompt


def test_build_prompt_is_deterministic():
    p = Promise("AC-1", "text", 1)
    assert PR.build_prompt(p, "s", "tests") == PR.build_prompt(p, "s", "tests")
