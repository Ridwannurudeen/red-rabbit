"""Tests of the planter agent specs and prompts."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit import agents
from redrabbit.parser import parse_requirements
from redrabbit.permissionrule import evaluate_rules
from redrabbit.planter.agentspecs import SCRATCH_DIR, planter_spec, witness_spec
from redrabbit.planter.claims import BUG_SHAPES
from redrabbit.planter.prompts import (
    STATIC_PLANTER_PROMPT,
    control_prompt,
    planter_prompt,
    witness_prompt,
)
from redrabbit.records import Promise

REPO_ROOT = Path(__file__).resolve().parents[2]
SPECS_DIR = REPO_ROOT / ".kiro" / "specs"
SAMPLE_B_RABBITS = REPO_ROOT / "apps" / "line" / "acceptance-sample-b" / "rabbits.json"

PROMISE = Promise(id="AC-1", text="1. **[AC-1] Title** - It does the thing.", source_line=3)
SPEC_FILES = ["design.md", "requirements.md", "tasks.md"]
SOURCES = ["pkg/__init__.py", "pkg/core.py"]


def _words(text: str) -> list[str]:
    return re.sub(r"[^\w\s]", " ", text.lower()).split()


def _grams(text: str, n: int = 5) -> set[tuple[str, ...]]:
    words = _words(text)
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


# The planter spec defines the planter prompts, so its wording is not tuning to a drilled
# spec: Requirement 9.3 (narrow-candidate wording: the smallest change, "a limiting condition
# is allowed", at most 12 lines in at most 2 files), 9.15 (whole-file write), 9.19 (quote as
# one contiguous span copied character for character) and 13.3 (the loud and clean control
# examples) each mandate the wording of the prompt. Every other spec stays in the corpus.
PROMPT_DEFINING_SPEC = "planter"


def _corpus_specs() -> list[Path]:
    return [
        req
        for req in sorted(SPECS_DIR.glob("*/requirements.md"))
        if req.parent.name != PROMPT_DEFINING_SPEC
    ]


def _corpus_grams() -> set[tuple[str, ...]]:
    grams: set[tuple[str, ...]] = set()
    for req in _corpus_specs():
        text = req.read_text(encoding="utf-8")
        for promise in parse_requirements(text).promises:
            grams |= _grams(promise.text)
    if SAMPLE_B_RABBITS.is_file():
        data = json.loads(SAMPLE_B_RABBITS.read_text(encoding="utf-8"))
        for entry in data.get("rabbits", []):
            grams |= _grams(str(entry.get("description", "")))
    return grams


def _config(spec: agents.AgentSpec) -> dict:
    return json.loads(json.dumps(agents.config_dict(spec)))


@pytest.mark.parametrize("make", [witness_spec, planter_spec])
def test_agent_configs_are_read_and_scratch_write_only(make):
    spec = make()
    config = _config(spec)
    assert config["tools"] == ["read", "write"]
    assert list(spec.trusted) == ["read_file"]
    assert {"shell", "web", "subagent"} <= set(config["excludedTools"])
    rules = config["permissions"]["rules"]
    allows = [r for r in rules if r["effect"] == "allow"]
    assert allows == [
        {"capability": "fs_write", "match": [f"{SCRATCH_DIR}/**"], "effect": "allow"}
    ]
    assert {"capability": "shell", "match": ["*"], "effect": "deny"} in rules

    real, scratch = "/real/ws", "/tmp/scratch"
    inside = evaluate_rules(
        config, "fs_write", {"path": f"{SCRATCH_DIR}/witness.py", "text": "x"},
        ("read_file",), real, scratch,
    )
    outside = evaluate_rules(
        config, "fs_write", {"path": "src/app.py", "text": "x"}, ("read_file",), real, scratch
    )
    shell = evaluate_rules(
        config, "execute_pwsh", {"command": "dir"}, ("read_file",), real, scratch
    )
    assert inside.decision == "allowed"
    assert outside.decision == "denied"
    assert shell.decision == "denied"


def test_spec_names_and_prompt_base():
    assert witness_spec().name == "red-rabbit-witness"
    assert planter_spec().name == "red-rabbit-planter"
    assert planter_spec().write_root == SCRATCH_DIR


def test_corpus_is_built_from_more_than_one_spec():
    # guards against a parser regression that silently empties the corpus again
    with_promises = [
        req.parent.name
        for req in _corpus_specs()
        if parse_requirements(req.read_text(encoding="utf-8")).promises
    ]
    assert len(with_promises) > 1, with_promises
    assert PROMPT_DEFINING_SPEC not in with_promises
    assert len(_corpus_grams()) > 500


def test_static_planter_prompt_shares_no_five_words_with_the_corpus():
    corpus = _corpus_grams()
    assert corpus, "the corpus must not be empty"
    shared = _grams(STATIC_PLANTER_PROMPT) & corpus
    assert not shared, sorted(" ".join(g) for g in shared)[:10]


@pytest.mark.parametrize("card", [None, f"{SCRATCH_DIR}/card.json"])
@pytest.mark.parametrize("seeded", [True, False])
def test_planter_prompts_name_no_example_from_a_spec(card, seeded):
    dummy = Promise(id="X", text="x", source_line=1)
    prompt = planter_prompt(dummy, "spec", [], [], card, 3, seeded)
    prompt = prompt.replace(agents._closing("red-rabbit-planter"), "")
    shared = _grams(prompt) & _corpus_grams()
    assert not shared, sorted(" ".join(g) for g in shared)[:10]


@pytest.mark.parametrize("mode", ["loud", "clean"])
@pytest.mark.parametrize("seeded", [True, False])
def test_control_prompts_name_no_example_from_a_spec(mode, seeded):
    dummy = Promise(id="X", text="x", source_line=1)
    prompt = control_prompt(mode, dummy, "spec", [], [], seeded)
    # the closing instruction is fixed by the spec (Requirement 4.9), not tuned wording
    prompt = prompt.replace(agents._closing("red-rabbit-planter"), "")
    shared = _grams(prompt) & _corpus_grams()
    assert not shared, sorted(" ".join(g) for g in shared)[:10]


def test_control_prompts_ask_for_a_proposal_and_name_the_rules_of_their_mode():
    loud = control_prompt("loud", PROMISE, "spec", SPEC_FILES, SOURCES, True)
    clean = control_prompt("clean", PROMISE, "spec", SPEC_FILES, SOURCES, True)
    assert "change_numeric_literal" in loud and "paren_wrap" not in loud
    assert "paren_wrap" in clean and "rename_local" in clean and "change_numeric_literal" not in clean
    for text in (loud, clean):
        assert "mutation" in text and "never change a file" in text and "reads the" in text
        assert "reordering" not in text and "raising an exception" not in text


def test_planter_rules_are_the_rules_of_the_grammar():
    from redrabbit.planter.mutations import BEHAVIOUR_RULES, CLEAN_RULES

    text = planter_prompt(PROMISE, "spec", SPEC_FILES, SOURCES, None, 3, True)
    assert all(rule in text for rule in BEHAVIOUR_RULES)
    assert not any(rule in text for rule in CLEAN_RULES)


def test_control_prompt_rejects_unknown_mode():
    with pytest.raises(ValueError):
        control_prompt("loud ", PROMISE, "s", [], [], True)  # type: ignore[arg-type]


def test_planter_prompt_names_card_path_and_seeded_variants():
    card = f"{SCRATCH_DIR}/card.json"
    seeded = planter_prompt(PROMISE, "spec", SPEC_FILES, SOURCES, card, 3, True)
    unseeded = planter_prompt(PROMISE, "spec", SPEC_FILES, SOURCES, card, 3, False)
    assert card in seeded
    assert "Never change a file in a slot" in seeded and "Never create a file in a slot" in unseeded
    assert "holds a copy of every source file" in seeded and "hold no copies" in unseeded
    assert "claims.json" in seeded
    # the model proposes a place and a rule; trusted code builds the edit
    for text in (seeded, unseeded):
        assert "Trusted code builds the edit" in text and "never write a diff" in text
        assert "mutation" in text and "change_numeric_literal" in text and "reads the" in text
        assert "whole-file write" not in text and "replace edit" not in text
    for shape in BUG_SHAPES:
        assert shape in seeded
    nocard = planter_prompt(PROMISE, "spec", SPEC_FILES, SOURCES, None, 2, True)
    assert "card.json" not in nocard.replace("claims.json", "")
    assert nocard.startswith("Promise id: AC-1")


def test_prompts_end_with_the_closing_instruction():
    w = witness_prompt(PROMISE, "spec", SPEC_FILES, SOURCES)
    p = planter_prompt(PROMISE, "spec", SPEC_FILES, SOURCES, None, 1, True)
    assert w.endswith(agents._closing("red-rabbit-witness"))
    assert p.endswith(agents._closing("red-rabbit-planter"))


_ID = st.text(alphabet="ABCabc0123-._", min_size=1, max_size=12)
_BODY = st.lists(
    st.text(alphabet="abcdefg hij,.`*0123", min_size=1, max_size=30), min_size=1, max_size=4
).map("\n".join)


# Feature: planter, Property 20: Prompts carry the promise and never the tests
# **Validates: Requirements 6.2, 6.3, 9.2, 9.3, 9.7, 16.5**
@settings(max_examples=100, deadline=None)
@given(
    pid=_ID,
    body=_BODY,
    other=_BODY,
    spec_rel=st.sampled_from([".kiro/specs/x", "specs/y"]),
    card=st.sampled_from([f"{SCRATCH_DIR}/card.json", None]),
    per=st.integers(min_value=1, max_value=10),
    seeded=st.booleans(),
)
def test_prompts_carry_the_promise_and_never_the_tests(pid, body, other, spec_rel, card, per, seeded):
    promise = Promise(id=pid, text=body, source_line=1)
    other_text = "OTHERPROMISE-" + other
    w = witness_prompt(promise, spec_rel, SPEC_FILES, SOURCES)
    p = planter_prompt(promise, spec_rel, SPEC_FILES, SOURCES, card, per, seeded)
    c = control_prompt("loud", promise, spec_rel, SPEC_FILES, SOURCES, seeded)
    for prompt in (w, p, c):
        assert prompt.startswith(f"Promise id: {pid}\n")
        assert body in prompt
        assert spec_rel in prompt
        assert other_text not in prompt
    assert w.endswith(agents._closing("red-rabbit-witness"))
    assert p.endswith(agents._closing("red-rabbit-planter"))
    assert c.endswith(agents._closing("red-rabbit-planter"))
    # the planter prompt carries no witness path and no card content
    assert "witness.py" not in p and "witness.py" not in c
    assert '"situations"' not in p
    if card:
        assert card in p
    # the witness prompt names no test file of the repository
    assert "test_" not in w.replace("test_s<k>_<words>", "")
