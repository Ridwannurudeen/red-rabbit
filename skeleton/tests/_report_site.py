"""Builders for whole-site tests of the report (group 2): plans, a stand-in provider, the
fixed golden record and helpers that read a built Site.

Every record here is a harmless synthetic one: a small arithmetic change in a file
named ``src/calc.py``. Nothing here starts a process or reads a real record.
"""

from __future__ import annotations

import html as html_lib
import json
import re
from typing import Any, Mapping, Sequence

from _report_support import (
    BASE_COMMIT,
    answer_dict,
    answer_entry,
    code_rabbit_dict,
    drill_record_bytes,
    make_drill_dict,
    parse_page,
    sha256_hex,
)
from redrabbit.mapview import build_map_view
from redrabbit.records import drill_record_from_dict
from redrabbit.report import privacyfile
from redrabbit.report.allow import EMPTY, Privacy, split_atoms
from redrabbit.report.plan import BuildContext, Card, DrillSource, SiteFiles, SitePlan, SourceInfo
from redrabbit.report.shell import NavItem, Page, render
from redrabbit.report.sources import OUTSIDE, SourceFile
from redrabbit.report.text import NumberLedger, h

CALC_PATCH = (
    "diff --git a/src/calc.py b/src/calc.py\n"
    "--- a/src/calc.py\n"
    "+++ b/src/calc.py\n"
    "@@ -1,2 +1,2 @@\n"
    " def add(a, b):\n"
    "-    return a + b\n"
    "+    return a - b\n"
)
CALC_PATCH_SUB = (
    "diff --git a/src/calc.py b/src/calc.py\n"
    "--- a/src/calc.py\n"
    "+++ b/src/calc.py\n"
    "@@ -4,2 +4,2 @@\n"
    " def sub(a, b):\n"
    "-    return a - b\n"
    "+    return a + b\n"
)
CALC_PATCH_IGNORE = CALC_PATCH.replace("return a - b", "return a")

GOLDEN_CRITERIA = (
    ("AC-1", "Add returns the sum of its two arguments."),
    ("AC-2", "Subtract returns **the difference** of `a` and `b`."),
    ("AC-3", "Multiply returns the product of its two arguments."),
)
GOLDEN_LOCATION = "records/drill-record.json"
SENTINEL_AGENT = "SENTINEL-REVIEWER-AGENT"
SENTINEL_COMMAND = "SENTINEL-RECORD-COMMAND"


def reviewer_answer(verdict: str, reason: str, line: str) -> dict:
    a = answer_dict(verdict, "reviewer", 0, reason=reason)
    a["detail"] = {"seed": 0, "reply_form": "marker", "reply_line": line}
    return a


def golden_drill_dict() -> dict:
    """The fixed record of the goldens.

    AC-1 holds two rabbits (a mixed cell on every gate), AC-2 one rabbit with two seeds
    on ``examples`` and no answer on ``full``, AC-3 has no rabbit (NOT TESTED), and one
    rabbit belongs to a promise outside the spec. The reviewer gate holds a block that
    points away from the rabbit (BLOCKED_ELSEWHERE).
    """
    rabbits = [
        code_rabbit_dict("r1", "AC-1", patch=CALC_PATCH, claim="add subtracts instead of adding",
                         situation="a = 2, b = 3"),
        code_rabbit_dict("r2", "AC-1", patch=CALC_PATCH_IGNORE, claim="add ignores its second argument"),
        code_rabbit_dict("r3", "AC-2", patch=CALC_PATCH_SUB, claim="subtract adds instead of subtracting"),
        code_rabbit_dict("r4", "AC-9", patch=CALC_PATCH.replace("a - b", "max(a - b, 0)"),
                         claim="a result is clamped at zero"),
    ]
    answers = [
        answer_entry("r1", "examples", 0, answer_dict("ESCAPED", "examples", 0, reason="all examples passed",
                                                      stdout_excerpt="3 passed", stderr_excerpt="")),
        answer_entry("r1", "full", 0, answer_dict("CAUGHT", "full", 0, reason="a property failed",
                                                  stdout_excerpt="1 failed <b>x</b>", stderr_excerpt="")),
        answer_entry("r1", "reviewer", 0, reviewer_answer(
            "BLOCKED_ELSEWHERE", "the block points at another line", "BLOCK src/other.py:9 unrelated")),
        answer_entry("r2", "examples", 0, answer_dict("CAUGHT", "examples", 0, reason="an example failed")),
        answer_entry("r2", "full", 0, answer_dict("CAUGHT", "full", 0, reason="a property failed")),
        answer_entry("r2", "reviewer", 0, answer_dict("DID_NOT_RUN", "reviewer", 0, reason="reviewer timed out")),
        answer_entry("r3", "examples", 0, answer_dict("CAUGHT", "examples", 0, reason="an example failed")),
        answer_entry("r3", "examples", 1, answer_dict("ESCAPED", "examples", 1, reason="all examples passed")),
        answer_entry("r3", "reviewer", 0, reviewer_answer("CAUGHT", "the reviewer saw the change", "BLOCK src/calc.py:5 sign")),
        answer_entry("r4", "examples", 0, answer_dict("CAUGHT", "examples", 0, reason="an example failed")),
    ]
    return make_drill_dict(
        criteria=GOLDEN_CRITERIA,
        rabbits=rabbits,
        answers=answers,
        not_tested={"AC-3": "no witness test could be written"},
        started_at="2026-01-02T03:04:05+00:00",
        ended_at="2026-01-02T03:09:05+00:00",
        commands=[["git", SENTINEL_COMMAND]],
        reviewer_settings={
            "kind": "built-in",
            "config_path": None,
            "config_sha256": None,
            "agent_name": SENTINEL_AGENT,
            "agent_config": {},
            "trust_tools": ["SENTINEL-TRUSTED-TOOL"],
            "launch_args": [],
            "timeout_seconds": 60.0,
            "model": "SENTINEL-MODEL",
            "engine": "v3",
        },
    )


def source_file(data: bytes, kind: str = "drill", location: str = GOLDEN_LOCATION,
                name: str = "drill-record.json") -> SourceFile:
    digest = sha256_hex(data)
    return SourceFile(kind=kind, data=data, sha256=digest, run_id=digest[:12], location=location, name=name)


def drill_source(d: dict, n: int = 1, location: str = GOLDEN_LOCATION,
                 name: str = "drill-record.json") -> DrillSource:
    """A DrillSource of the dict ``d``, decoded the way the command decodes a file."""
    data = drill_record_bytes(d)
    record = drill_record_from_dict(json.loads(data.decode("utf-8")))
    return DrillSource(
        source=source_file(data, "drill", location, name),
        record=record,
        view=build_map_view(record),
        n=n,
    )


_PRIVATE_KEYS = frozenset({"worktree_paths", "commands", "reviewer_settings", "remote_snapshot"})
_LEADING = "\"'`([{<"
_TRAILING = "\"'`)]}>,;:.!?"


def _strings(value, skip_private: bool = True):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if skip_private and key in _PRIVATE_KEYS:
                continue
            yield from _strings(item, skip_private)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item, skip_private)


def _relative_path_like(chunk: str) -> str | None:
    core = chunk.lstrip(_LEADING).rstrip(_TRAILING)
    for cut in ("::", ":"):
        position = core.find(cut)
        if position > 0 and (cut == "::" or core[position + 1:position + 2].isdigit()):
            core = core[:position]
    if "/" in core and not core.startswith(("/", "~", "./")) and not any(c in core for c in "\\@:"):
        return core
    return None


def fixture_privacy(*drills: dict, locations: Sequence[str] = (), extra: Privacy = EMPTY) -> Privacy:
    """The Privacy_Record that a test fixture stands for: the sidecar of a fixture repository.

    Every word of the ordinary text of the fixture records is an identifier of the "drilled
    repository", every relative path of the text is tracked, and each Login_Name and Known_
    Private_Value comes from ``worktree_paths`` and ``commands`` as in the command. Absolute paths,
    e-mail addresses and credit figures are still private: nothing here lists them.
    """
    identifiers: set[str] = set()
    tracked: set[str] = set(locations)
    for d in drills:
        for text in _strings(d):
            identifiers.update(split_atoms(text))
            for chunk in text.split():
                path = _relative_path_like(chunk)
                if path:
                    tracked.add(path)
    privacy = Privacy(tracked=frozenset(tracked), identifiers=frozenset(identifiers))
    for d in drills:
        record = drill_record_from_dict(json.loads(drill_record_bytes(d).decode("utf-8")))
        privacy = privacy.merged(privacyfile.privacy_of_record(record))
    return privacy.merged(extra)


def plan_of(*drills: dict, title: str = "Red Rabbit report", base_url: str = "",
            repo_url: str | None = None, providers: Sequence[Any] = ()) -> SitePlan:
    sources = tuple(
        drill_source(d, n, f"records/drill-{n}.json", f"drill-{n}.json") for n, d in enumerate(drills, start=1)
    )
    privacy = fixture_privacy(*drills, locations=[f"records/drill-{n}.json" for n in range(1, len(drills) + 1)])
    return SitePlan(title=title, base_url=base_url, repo_url=repo_url, drills=sources,
                    providers=tuple(providers), privacy=privacy)


def golden_plan() -> SitePlan:
    d = golden_drill_dict()
    return SitePlan(title="Red Rabbit report", drills=(drill_source(d),),
                    privacy=fixture_privacy(d, locations=[GOLDEN_LOCATION]))


class StubProvider:
    """A stand-in provider shaped like the future guard provider (the skeleton imports no app)."""

    kind = "guard"

    def __init__(self, n: int = 1, label: str = "Guard 1", marker: str = "stub guard") -> None:
        self.n = n
        self.label = label
        self.marker = marker
        data = f'{{"stub": {n}}}\n'.encode("utf-8")
        digest = sha256_hex(data)
        self._info = SourceInfo("guard", digest[:12], digest, OUTSIDE, f"guard-{n}.json")

    @property
    def page_name(self) -> str:
        return f"guard-{self.n}.html"

    def sources(self) -> Sequence[SourceInfo]:
        return (self._info,)

    def cards(self, ledger: NumberLedger) -> Sequence[Card]:
        return (Card("guard", h(self.label), (("Note", h(self.marker)),), self.page_name),)

    def pages(self, ctx: BuildContext) -> Mapping[str, str]:
        page = Page(self.page_name, h(self.label), "<h1>" + h(self.label) + "</h1>\n<p>" + h(self.marker) + "</p>")
        return {self.page_name: render(page, ctx.nav, ctx.base_url)}


def site_text(files: SiteFiles) -> dict[str, str]:
    return {name: data.decode("utf-8") for name, data in files.files.items()}


def parsed(files: SiteFiles, name: str):
    return parse_page(files.files[name].decode("utf-8"))


_TAG_RE = re.compile(r"<[^>]*>")


def td_text(html: str, cell_id: str) -> str:
    """The text of the ``<td id=cell_id>`` of a map Page, tags removed, whitespace folded."""
    start = html.index(f'id="{cell_id}"')
    end = html.index("</td>", start)
    body = html[html.index(">", start) + 1:end]
    return " ".join(_TAG_RE.sub(" ", body).split())


def td_class(html: str, cell_id: str) -> str:
    match = re.search(r'<td id="' + re.escape(cell_id) + r'" class="([^"]*)"', html)
    assert match, cell_id
    return match.group(1)


# ---------------------------------------------------------------------------
# The rebuild command of the how page, read the way PowerShell reads it
# ---------------------------------------------------------------------------

_PRE_RE = re.compile(r'<pre class="rr-pre">(.*?)</pre>', re.S)
_BARE_WORD = re.compile(r"[A-Za-z0-9._/-]+")
_PLACEHOLDER = re.compile(r"<[a-z]+(?:-[a-z0-9]+)*>")


def shown_commands(how_html: str) -> tuple[str, str]:
    """The rebuild command and its ``--check`` form, as a reader sees them on the how page."""
    blocks = [html_lib.unescape(block) for block in _PRE_RE.findall(how_html)]
    assert len(blocks) >= 2, blocks
    command, check = blocks[0], blocks[1]
    assert check == command + " --check"
    return command, check


class Placeholder(str):
    """A bare ``<placeholder>`` word of a shown command (a value that the reader fills in)."""


def powershell_words(command: str) -> list[str]:
    """The words of ``command`` as PowerShell reads them. No shell is started.

    The line may hold three kinds of word, separated by single spaces: a bare word of letters,
    digits and ``. _ / -`` (no character that PowerShell gives a meaning), a single-quoted string
    (literal text in which ``''`` is one quote) and a bare ``<placeholder>`` mark, returned as a
    ``Placeholder`` with its angle brackets. Anything else (a ``$``, a backtick, ``;``, ``&``, a
    double quote, a typographic quote or a non-ASCII character outside quotes, or an unclosed
    quote) fails.
    """
    assert command.isascii(), command  # no typographic quote that PowerShell would also read as a quote
    words: list[str] = []
    i = 0
    while i < len(command):
        if command[i] == " ":
            i += 1
            continue
        if command[i] == "'":
            parts, j = [], i + 1
            while True:
                k = command.index("'", j)  # ValueError when the quote is never closed
                parts.append(command[j:k])
                if command.startswith("''", k):
                    parts.append("'")
                    j = k + 2
                    continue
                i = k + 1
                break
            assert i == len(command) or command[i] == " ", command[i:]
            words.append("".join(parts))
            continue
        j = command.find(" ", i)
        j = len(command) if j < 0 else j
        word = command[i:j]
        if _PLACEHOLDER.fullmatch(word):
            words.append(Placeholder(word))
        else:
            assert _BARE_WORD.fullmatch(word), word
            words.append(word)
        i = j
    return words


class CardsAndPagesProvider(StubProvider):
    """A stand-in provider whose announced card names, emitted page names and kind a test sets."""

    def __init__(self, n: int = 1, cards: Sequence[str] | None = None, pages: Sequence[str] | None = None,
                 kind: str = "guard", info: SourceInfo | None = None) -> None:
        super().__init__(n, f"Guard {n}")
        self.kind = kind
        self._cards = tuple(cards) if cards is not None else (self.page_name,)
        self._pages = tuple(pages) if pages is not None else (self.page_name,)
        if info is not None:
            self._info = info

    def cards(self, ledger: NumberLedger) -> Sequence[Card]:
        return tuple(Card("guard", h(self.label), (("Note", h(self.marker)),), name) for name in self._cards)

    def pages(self, ctx: BuildContext) -> Mapping[str, str]:
        out = {}
        for name in self._pages:
            page = Page(name, h(self.label), "<h1>" + h(self.label) + "</h1>")
            out[name] = render(page, ctx.nav, ctx.base_url)
        return out


__all__ = [
    "BASE_COMMIT", "CALC_PATCH", "GOLDEN_LOCATION", "SENTINEL_AGENT", "SENTINEL_COMMAND", "StubProvider",
    "CardsAndPagesProvider", "Placeholder", "drill_source", "golden_drill_dict", "golden_plan", "parsed",
    "fixture_privacy", "plan_of", "powershell_words", "shown_commands", "site_text", "source_file", "td_class", "td_text", "NavItem",
]
