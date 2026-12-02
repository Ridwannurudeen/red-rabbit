"""The hardener prompt (pure): the promise and the project, nothing about the bug.

``build_prompt`` is fixed text plus exactly four dynamic values: the Promise_Id, the verbatim
Promise text as a quoted block, the Spec_Folder and the Tests_Path. It takes no rabbit, no
witness, no claim, no situation, no patch, no gate name and no record path, so none of them can
reach the text.

``shared_substring_len`` measures the longest run that the prompt shares with the rabbit texts,
leaving out runs that also occur in the promise text that the prompt quotes. The pipeline
must refuse a prompt whose value reaches ``SHARED_LIMIT`` (20 characters). Nothing in this module
refuses it: ``build_prompt`` takes no rabbit text on purpose, so it cannot measure the run, and no
code path of the package builds this prompt yet. The caller that holds the rabbit texts calls
``shared_substring_len`` and compares the value with ``SHARED_LIMIT`` (the property tests do).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from redrabbit.agents import _closing

__all__ = [
    "AGENT_NAME", "BANNED_WORDS", "SHARED_LIMIT", "banned_words_in", "build_prompt", "fixed_text",
    "shared_substring_len",
]

AGENT_NAME = "red-rabbit-hardener"
SHARED_LIMIT = 20

# Whole words that the fixed text must never hold (checked case-insensitively by a test).
BANNED_WORDS = (
    "examples", "full", "reviewer", "CAUGHT", "ESCAPED", "rabbit", "witness", "planter",
    "claim", "situation", "patch", "diff",
)

# A word is a run of letters, digits and underscores, joined by hyphens: the required closing line
# names the agent ``red-rabbit-hardener``, which is one word and not the word ``rabbit``.
_WORD_RE = re.compile(r"[A-Za-z0-9_]+(?:-[A-Za-z0-9_]+)*")

_TEMPLATE = (
    "You are adding a missing test to a project.\n"
    "\n"
    "Promise {promise_id}. The project's existing tests do not check this promise well enough.\n"
    "The promise reads:\n"
    "\n"
    "{promise_block}\n"
    "\n"
    "Spec folder: {spec_rel}\n"
    "Tests folder: {tests_path}/\n"
    "\n"
    "What to do:\n"
    "1. Read the spec, the source code and the existing tests.\n"
    "2. Add the missing example test or property test for this promise only. "
    "Do not aim a test at any other promise.\n"
    "3. Use only the test framework and the libraries that the existing tests already use.\n"
    "4. Write only new files named test_<words>.py under {tests_path}/. "
    "Leave every existing file unchanged. Do not create conftest.py or __init__.py.\n"
    "5. Do not write a skip, an expected failure, a sleep or a network call.\n"
    "\n"
    "{closing}\n"
)


def _quote(text: str) -> str:
    return "\n".join("> " + line for line in text.split("\n"))


def build_prompt(promise: object, spec_rel: str, tests_path: str) -> str:
    """The prompt for one Selected_Hole. ``promise`` has ``id`` and ``text`` (a ``Promise``)."""
    return _TEMPLATE.format(
        promise_id=promise.id,  # type: ignore[attr-defined]
        promise_block=_quote(str(promise.text)),  # type: ignore[attr-defined]
        spec_rel=spec_rel,
        tests_path=tests_path,
        closing=_closing(AGENT_NAME),
    )


def banned_words_in(text: str) -> list[str]:
    """The ``BANNED_WORDS`` that occur in ``text`` as whole words (case-insensitive), in order."""
    banned = {w.casefold() for w in BANNED_WORDS}
    return [w for w in _WORD_RE.findall(text) if w.casefold() in banned]


def fixed_text() -> str:
    """The prompt with the four dynamic values left out (what ``BANNED_WORDS`` is checked on)."""
    return _TEMPLATE.format(
        promise_id="", promise_block="", spec_rel="", tests_path="", closing=_closing(AGENT_NAME),
    )


class _Automaton:
    """Suffix automaton of one text: the longest suffix of any prefix that the text contains."""

    def __init__(self, text: str) -> None:
        self.next: list[dict[str, int]] = [{}]
        self.link = [-1]
        self.length = [0]
        last = 0
        for ch in text:
            cur = len(self.next)
            self.next.append({})
            self.link.append(-1)
            self.length.append(self.length[last] + 1)
            p = last
            while p != -1 and ch not in self.next[p]:
                self.next[p][ch] = cur
                p = self.link[p]
            if p == -1:
                self.link[cur] = 0
            else:
                q = self.next[p][ch]
                if self.length[p] + 1 == self.length[q]:
                    self.link[cur] = q
                else:
                    clone = len(self.next)
                    self.next.append(dict(self.next[q]))
                    self.link.append(self.link[q])
                    self.length.append(self.length[p] + 1)
                    while p != -1 and self.next[p].get(ch) == q:
                        self.next[p][ch] = clone
                        p = self.link[p]
                    self.link[q] = self.link[cur] = clone
            last = cur

    def runs(self, s: str):
        """Yield ``(end, length)`` of every longest shared run of ``s`` that cannot extend right."""
        state = 0
        length = 0
        matches: list[int] = []
        for ch in s:
            while state and ch not in self.next[state]:
                state = self.link[state]
                length = self.length[state]
            if ch in self.next[state]:
                state = self.next[state][ch]
                length += 1
            else:
                state, length = 0, 0
            matches.append(length)
        for i, n in enumerate(matches):
            if n and (i + 1 == len(matches) or matches[i + 1] != n + 1):
                yield i, n


def shared_substring_len(prompt: str, texts: Sequence[str], exempt: str | Sequence[str] = "") -> int:
    """Length of the longest run that ``prompt`` shares with any of ``texts``.

    A run that also occurs in ``exempt`` (the promise text that the prompt quotes; a sequence
    of texts is read as "occurs in any of them") is not counted. Because every piece of an
    exempt run is exempt too, only the longest shared run at each place needs the check.
    """
    exempt_texts = [exempt] if isinstance(exempt, str) else [e for e in exempt if isinstance(e, str)]
    best = 0
    for text in texts:
        if not isinstance(text, str) or not text:
            continue
        for end, n in _Automaton(text).runs(prompt):
            if n <= best:
                continue
            run = prompt[end - n + 1:end + 1]
            if not any(run in e for e in exempt_texts):
                best = n
    return best
