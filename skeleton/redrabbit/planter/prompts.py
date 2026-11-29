"""Prompt builders of the planter (pure).

Every prompt starts with ``Promise id: <id>``, holds the verbatim Promise text and
the Spec_Folder, and ends with the closing instruction of the agent. No prompt names
a test file or another promise. The planter prompts never carry card text, witness
text or test text: the card reaches the agent only as a file in its own scratch folder.
"""

from __future__ import annotations

from typing import Literal, Sequence

from redrabbit import agents
from redrabbit.planter.agentspecs import SCRATCH_DIR, WITNESS_NAME
from redrabbit.planter.claims import BUG_SHAPES
from redrabbit.records import Promise

MAX_PATHS = 200
PLANTER_NAME = "red-rabbit-planter"
CARD_FILE = f"{SCRATCH_DIR}/card.json"
WITNESS_FILE = f"{SCRATCH_DIR}/witness.py"
CLAIMS_FILE = f"{SCRATCH_DIR}/claims.json"

GENERIC_CATEGORIES = (
    "the first call",
    "a later call after earlier calls",
    "the last allowed call",
    "each boundary that the clause names, on the boundary and just past it",
    "empty or minimal input",
    "the setting of each other promise switched on but kept away from its own boundary",
)

_SHAPES_TEXT = ", ".join(BUG_SHAPES)
_CATEGORIES_TEXT = "; ".join(GENERIC_CATEGORIES)


def _paths_block(title: str, items: Sequence[str]) -> str:
    shown = list(items)[:MAX_PATHS]
    lines = [title]
    lines.extend(f"- {item}" for item in shown) if shown else lines.append("- (none)")
    return "\n".join(lines)


def _head(promise: Promise, spec_rel: str, spec_files: Sequence[str], source_paths: Sequence[str]) -> str:
    return "\n".join(
        [
            f"Promise id: {promise.id}",
            "",
            "Promise text, verbatim:",
            promise.text,
            "",
            f"Spec folder: {spec_rel}",
            _paths_block("Spec folder files:", sorted(spec_files)),
            "",
            _paths_block("Source files of this worktree:", sorted(source_paths)),
        ]
    )


# ---------------------------------------------------------------- witness

_WITNESS_BODY = (
    "Your job is to write a held-out check for the one promise above.\n"
    f"Step one: write the file {CARD_FILE}. It is a JSON object with one key, "
    '"situations", whose value is a list of short strings. Each string describes one '
    f"situation of this promise, built from these categories: {_CATEGORIES_TEXT}.\n"
    f"Step two: write exactly one file, {WITNESS_FILE}. It is a pytest module that "
    "exercises this promise only, through the public interface that the spec folder names. "
    "Write one example test for each situation, named test_s<k>_<words> where k is the "
    "number of the situation. Give each test a docstring that quotes the clause it checks. "
    "Hold the inputs of every other promise neutral. Use deterministic example tests only: "
    "no randomness, no real sleeping, no network access, no skipped tests, no expected "
    "failures and no property-testing library.\n"
    "Read the spec folder and the source files to learn the interface. "
    "Write nowhere else."
)


def witness_prompt(
    promise: Promise,
    spec_rel: str,
    spec_files: Sequence[str],
    source_paths: Sequence[str],
) -> str:
    return "\n\n".join(
        [_head(promise, spec_rel, spec_files, source_paths), _WITNESS_BODY, agents._closing(WITNESS_NAME)]
    )


# ---------------------------------------------------------------- planter

_PLANTER_INTRO = (
    "Your job is to breed small, narrow bugs that each break the one promise above. "
    "You only edit copies of source files; you never write a diff."
)
_PLANTER_AIM = (
    "Give each candidate a different aim. Every candidate targets one situation of the "
    "promise and its situation field starts with S<k>: for the situation it targets."
)
_PLANTER_SMALL = (
    "Make the smallest change that confines the break to that situation. A limiting "
    "condition is allowed. Never edit, add or remove a comment. Change at most 12 lines "
    "in at most 2 files, and keep every edit inside the slot of its candidate."
)
_PLANTER_EDIT_SEEDED = (
    "Each slot candidate-<k>/ already holds a copy of every source file at its repository "
    "path. Change a candidate by a whole-file write or a replace edit of "
    f"{SCRATCH_DIR}/candidate-<k>/<repository path>. Leave a slot untouched to skip it."
)
_PLANTER_EDIT_UNSEEDED = (
    "The slots hold no copies. Create each changed file inside its slot as one whole-file "
    f"write at {SCRATCH_DIR}/candidate-<k>/<repository path>, with the full new content."
)
_PLANTER_CLAIMS_HEAD = (
    f"Then write one file, {CLAIMS_FILE}, a JSON object with one key, \"claims\", an array "
    "containing one object for each changed slot. Each object has these fields: candidate (the slot "
    "name), bug_shape, situation (one line), quote, and shape_reason (a one-line reason, "
    "needed only when bug_shape is other)."
)
_PLANTER_QUOTE = (
    "The quote is one contiguous span of one line of one criterion, copied character for "
    "character, naming the words of the promise that the candidate breaks."
)
_PLANTER_SHAPES = f"The bug_shape is one of: {_SHAPES_TEXT}."
_PLANTER_TAIL = (
    "Read the spec folder and the source files. Write only inside the scratch folder. "
    "Do not write a diff."
)

_STATIC_COMMON = (
    _PLANTER_INTRO,
    _PLANTER_AIM,
    _PLANTER_SMALL,
    _PLANTER_CLAIMS_HEAD,
    _PLANTER_QUOTE,
    _PLANTER_SHAPES,
    _PLANTER_TAIL,
)

STATIC_PLANTER_PROMPT: str = "\n".join(
    _STATIC_COMMON
    + (_PLANTER_EDIT_SEEDED, _PLANTER_EDIT_UNSEEDED)
)
# The closing instruction is fixed by Requirement 4.9 (it is built by agents._closing),
# so it is not part of the tuned static wording.


def _card_text(card_path: str | None) -> str:
    if card_path:
        return (
            f"Read {card_path}. It lists the situations of this promise, and each candidate "
            "aims at a different one of them."
        )
    return (
        "No card exists for this promise. Aim each candidate at a different one of these "
        f"categories: {_CATEGORIES_TEXT}."
    )


def planter_prompt(
    promise: Promise,
    spec_rel: str,
    spec_files: Sequence[str],
    source_paths: Sequence[str],
    card_path: str | None,
    per_promise: int,
    seeded: bool,
) -> str:
    return "\n\n".join(
        [
            _head(promise, spec_rel, spec_files, source_paths),
            _PLANTER_INTRO,
            f"Write at most {per_promise} candidates, in the slots candidate-1 to candidate-{per_promise}.",
            _card_text(card_path),
            _PLANTER_AIM,
            _PLANTER_SMALL,
            _PLANTER_EDIT_SEEDED if seeded else _PLANTER_EDIT_UNSEEDED,
            _PLANTER_CLAIMS_HEAD,
            _PLANTER_QUOTE,
            _PLANTER_SHAPES,
            _PLANTER_TAIL,
            agents._closing(PLANTER_NAME),
        ]
    )


# ---------------------------------------------------------------- controls

_CONTROL_LOUD = (
    "Your job is to make one obvious edit that breaks the promise above, for example by "
    "raising an exception at the entry of the function that implements it."
)
_CONTROL_CLEAN = (
    "Your job is to make one edit that rewrites code without changing what it does, for "
    "example by renaming a local variable or reordering independent statements."
)
_CONTROL_RULES = (
    "Never edit, add or remove a comment. Use the one slot candidate-1 only."
)
_CONTROL_CLAIMS = (
    f"Then write {CLAIMS_FILE}, a JSON object with one key, \"claims\", an array containing "
    "one object. That object has two fields: candidate (the slot name) and situation (one line)."
)


def control_prompt(
    mode: Literal["loud", "clean"],
    promise: Promise,
    spec_rel: str,
    spec_files: Sequence[str],
    source_paths: Sequence[str],
    seeded: bool,
) -> str:
    if mode not in ("loud", "clean"):
        raise ValueError(f"control mode must be loud or clean, not {mode!r}")
    goal = _CONTROL_LOUD if mode == "loud" else _CONTROL_CLEAN
    return "\n\n".join(
        [
            _head(promise, spec_rel, spec_files, source_paths),
            goal,
            _CONTROL_RULES,
            _PLANTER_EDIT_SEEDED if seeded else _PLANTER_EDIT_UNSEEDED,
            _CONTROL_CLAIMS,
            agents._closing(PLANTER_NAME),
        ]
    )
