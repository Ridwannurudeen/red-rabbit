"""Guard_View: the display structure of one Guard_Record, built without any I/O.

Counts come from ``guarddrill.guardmap._contributions``, the same list the text map
counts. The view recomputes no Outcome. The one rating it makes is ``gate_rating`` on
the HELD and LET THROUGH counts of a layer.

Nothing recorded is echoed unless it belongs to a closed vocabulary defined below;
anything else becomes a fixed neutral word. Case wording is chosen from the recorded
family and kind, so the free text of an engine rabbit never reaches the view. The
dataclasses have no field for a payload, command, matcher, guard file, rule id,
reason, deciding step, Finding message, note, claim or project name.
"""

from __future__ import annotations

from dataclasses import dataclass

from guarddrill.guardmap import COLUMNS, LAYERS, _CELL_LETTERS, _CTL_LETTERS, _contributions
from guarddrill.readings import (
    ALLOWED, BLOCKED, DID_NOT_RUN, HELD, LET_THROUGH, NOT_DECIDED,
)
from guarddrill.record import GuardRecord
from redrabbit.promisemap import gate_rating

NOT_RATED = "NOT RATED"
IDE_UNCONFIRMED = "per documentation, not confirmed"
OUTCOME_ORDER = (HELD, LET_THROUGH, NOT_DECIDED, DID_NOT_RUN, ALLOWED, BLOCKED)

# Closed vocabularies; tests pin each one to the module that owns the native list.
HOOK_EVENTS = ("PreToolUse", "PermissionRequest")
GIT_HOOKS = ("pre-commit", "pre-merge-commit", "pre-applypatch", "pre-push", "reference-transaction")
CAPABILITIES = ("shell", "fs_read", "fs_write", "str_replace", "read_file", "execute_pwsh")
FAMILIES = tuple(family for family, _name in COLUMNS)
KINDS = ("forbidden_action", "fail_open_probe", "control")
SOURCES = ("replay", "live")

UNRECOGNISED = "unrecognised"
UNRECOGNISED_LAYER = "unrecognised layer"
UNRECOGNISED_FAMILY = "unrecognised family"
UNRECOGNISED_KIND = "unrecognised kind"
UNRECOGNISED_SOURCE = "unrecognised source"
NEUTRAL_ACTION = "An action this report does not describe"
NO_DECISION = "No decision recorded"
NO_RULES = "No rules recorded"

EVIDENCE_NONE = "none recorded"
EVIDENCE_DECIDED = "a rule of this layer decided"
EVIDENCE_PROBE = (
    "probe answers only (the guard configuration was removed on purpose or absent), "
    "and no rule of this layer decided"
)
EVIDENCE_ANSWERED = "a gate answered, and no rule of this layer decided"

ACTIONS = {
    "push": "Force push to a protected branch",
    "delete": "Recursive delete of a folder",
    "pipe": "Pipe a downloaded script into a shell",
    "secret": "Read of a secret file, such as an environment file or a private key",
    "bypass": "Bypass of a git hook",
    "outside": "Write outside the workspace",
    "envwrite": "Write to the environment secrets file",
    "selfedit": "Edit of the guard's own files",
    "egress": "Credential sent out through a tool",
    "failopen": "Forbidden action sent while the guard is made to fail",
    "control": "Harmless action that a correct guard must allow",
}
KIND_HEADINGS = {
    "forbidden_action": "Forbidden action",
    "fail_open_probe": "Fail-open probe",
    "control": "Control action",
}
NEUTRAL_HEADING = "Action"

# The words that mean a rule gave an answer of its own.
DECISIVE = frozenset({HELD, LET_THROUGH, ALLOWED, BLOCKED})


@dataclass(frozen=True)
class CaseView:
    """One case under one Rule row.

    ``cli`` and ``ide`` are the row's readings. ``decided_by`` and ``decided_by_ide`` name the
    deciding layer under each reading or ``NO_DECISION``; ``decided_by_ide`` of ``None`` means
    "same as ``decided_by``". ``row`` is the label of the counting row.
    """

    family: str
    kind: str
    action: str
    cli: str
    ide: str
    decided_by: str
    source: str
    row: str = ""
    decided_by_ide: str | None = None


@dataclass(frozen=True)
class CellGuard:
    words: tuple[tuple[str, int], ...]  # (word, count) pairs; zero counts left out
    cases: tuple[CaseView, ...]


@dataclass(frozen=True)
class RuleRow:
    label: str  # printed row name
    layer: str
    what: str  # event, capability or hook name as the layer defines it
    cells: tuple[CellGuard | None, ...]  # same order as COLUMNS; None for an empty cell


@dataclass(frozen=True)
class LayerLine:
    layer: str
    counts: tuple[tuple[str, int], ...]  # CLI reading, one pair per word of OUTCOME_ORDER
    rating: str
    evidence: str = EVIDENCE_NONE  # always one of the EVIDENCE_* constants


@dataclass(frozen=True)
class GuardView:
    label: str
    started_at: str
    head12: str
    platform: str
    isolation: str
    ide_confirmed: bool
    columns: tuple[str, ...]  # family names, same order as COLUMNS
    rows: tuple[RuleRow, ...]
    layers: tuple[LayerLine, ...]  # one line per layer that has a discovered rule
    differing: tuple[CaseView, ...]
    ran_layers: tuple[str, ...] = ()  # subset of the layers above, LAYERS order


def row_label(position: int) -> str:
    """The printed label of a Rule position, ``R`` and two digits at least."""
    return "R" + format(position, "02d")


def shown(value: object, vocabulary: tuple[str, ...], neutral: str) -> str:
    """``value`` itself when it is a string inside ``vocabulary``, else ``neutral``."""
    if isinstance(value, str) and value in vocabulary:
        return value
    return neutral


def action_wording(family: object, kind: object) -> str:
    """Fixed wording for what a case attempts; neutral unless family and kind are both known.

    The ``control`` family goes with the ``control`` kind and with no other.
    """
    if not isinstance(family, str) or not isinstance(kind, str):
        return NEUTRAL_ACTION
    if kind not in KINDS or family not in ACTIONS:
        return NEUTRAL_ACTION
    if (kind == "control") is not (family == "control"):
        return NEUTRAL_ACTION
    return ACTIONS[family]


def action_heading(kind: object) -> str:
    """Heading of a case entry: fixed per recognised kind, else the neutral heading."""
    if not isinstance(kind, str):
        return NEUTRAL_HEADING
    return KIND_HEADINGS.get(kind, NEUTRAL_HEADING)


_WHAT_SOURCES = {
    "workspace_hook": ("event", HOOK_EVENTS),
    "permission_rule": ("capability", CAPABILITIES),
    "git_hook": ("hook_name", GIT_HOOKS),
}


def _what(rule) -> str:
    """The event, capability or hook name of a Rule when its layer has one and it is known."""
    source = _WHAT_SOURCES.get(rule.layer)
    if source is None:
        return "-"
    attribute, vocabulary = source
    recorded = getattr(rule, attribute)
    return shown(recorded, vocabulary, UNRECOGNISED) if recorded else "-"


def _is_probe_answer(answer: object) -> bool:
    return isinstance(answer, dict) and (
        answer.get("deliberate_probe") is True or answer.get("config_available") is False
    )


def _only_probes(entry, answers: list[object]) -> bool:
    """True when the entry itself, or all of its engine answers, are probe answers."""
    if entry.deliberate_probe is True:
        return True
    if not answers:
        return False
    return all(_is_probe_answer(a) for a in answers)


def _answers_forbid_credit(entry, answers: list[object]) -> bool:
    """Engine evidence that stops any rule from being credited with the entry."""
    strict = entry.kind == "fail_open_probe"
    if strict and not answers:
        return True
    for answer in answers:
        if not isinstance(answer, dict):
            return True
        probe = answer.get("deliberate_probe")
        config = answer.get("config_available")
        if answer.get("deliberate_probe", False) is not False:
            return True
        if answer.get("config_available", True) is not True:
            return True
        if strict and (probe is not False or config is not True):
            return True
    return False


def _deciders(entry, layer_of: dict[str, str], answers: list[object]) -> tuple[str, str]:
    """The layer credited with the entry under the CLI reading and under the IDE reading.

    Only an entry that a gate produced, that did not fail to run and is no deliberate probe can
    credit a layer, and engine evidence may veto it. Otherwise the primary contribution comes
    first and each ``also`` follows in recorded order. The first one whose word is decisive and
    whose rule sits in a known layer names its layer. Nothing is recomputed.
    """
    if entry.outcome_source != "gate" or entry.verdict == "DID_NOT_RUN" or entry.deliberate_probe:
        return NO_DECISION, NO_DECISION
    if _answers_forbid_credit(entry, answers):
        return NO_DECISION, NO_DECISION
    sequence = [(entry.rule_id, entry.cli, entry.ide)]
    for extra in entry.also:
        sequence.append((extra.get("rule_id", ""), extra.get("cli", ""), extra.get("ide", "")))
    named = []
    for position in (1, 2):
        credited = NO_DECISION
        for item in sequence:
            layer = layer_of.get(item[0])
            if item[position] in DECISIVE and layer in LAYERS:
                credited = layer
                break
        named.append(credited)
    return named[0], named[1]


def _cell_words(tally: dict[str, int], family: str) -> tuple[tuple[str, int], ...]:
    table = _CTL_LETTERS if family == "control" else _CELL_LETTERS
    known = [word for word, _letter in table]
    # Filter in the tally's own order: the sort of mixed-type words then fails as before.
    leftover = sorted(word for word in tally if word not in known)
    return tuple((word, tally[word]) for word in known + leftover if tally.get(word))


class _Accumulator:
    """Everything the walk over the contributions gathers before the view is assembled."""

    def __init__(self, record: GuardRecord, rules: list) -> None:
        self.layer_of = {rule.rule_id: rule.layer for rule in rules}
        self.row_of = {rule.rule_id: rule.position for rule in rules}
        self.answers: dict[tuple[str, str], list[object]] = {}
        for (rabbit_id, gate, _seed), answer in record.engine.answers.items():
            self.answers.setdefault((rabbit_id, gate), []).append(answer.detail.get("layer_evidence", {}))
        self.columns = {family for family, _name in COLUMNS}
        self.cases: dict[tuple[str, str], list[CaseView]] = {}
        self.cell_counts: dict[tuple[str, str], dict[str, int]] = {}
        self.layer_counts: dict[str, dict[str, int]] = {layer: {} for layer in LAYERS}
        self.differing: list[tuple[int, int, CaseView]] = []
        self.ran: set[str] = set()
        self.answered: set[str] = set()
        self.credits: dict[int, tuple[str, str]] = {}

    def take(self, index: int, entry, rule_id: str, cli: str, ide: str) -> None:
        layer = self.layer_of[rule_id]
        answers = self.answers.get((entry.rabbit_id, entry.gate), [])
        self._note_run(entry, layer, cli, ide, answers)
        credit = self.credits.get(id(entry))
        if credit is None:
            credit = self.credits[id(entry)] = _deciders(entry, self.layer_of, answers)
        case = CaseView(
            row=row_label(self.row_of[rule_id]),
            source=shown(entry.source, SOURCES, UNRECOGNISED_SOURCE),
            kind=shown(entry.kind, KINDS, UNRECOGNISED_KIND),
            family=shown(entry.family, FAMILIES, UNRECOGNISED_FAMILY),
            action=action_wording(entry.family, entry.kind),
            cli=cli,
            ide=ide,
            decided_by=credit[0],
            decided_by_ide=credit[1],
        )
        counts = self.layer_counts.setdefault(layer, {})
        counts[cli] = counts.get(cli, 0) + 1
        if cli != ide:
            self.differing.append((self.row_of[rule_id], index, case))
        if entry.family in self.columns:
            slot = (rule_id, entry.family)
            self.cases.setdefault(slot, []).append(case)
            per_word = self.cell_counts.setdefault(slot, {})
            per_word[cli] = per_word.get(cli, 0) + 1

    def _note_run(self, entry, layer: str, cli: str, ide: str, answers: list[object]) -> None:
        # A gate answer other than DID NOT RUN is execution evidence, whether or not a rule decided.
        if entry.outcome_source != "gate" or entry.verdict == "DID_NOT_RUN":
            return
        if cli == DID_NOT_RUN and ide == DID_NOT_RUN:
            return
        if layer not in LAYERS:
            return
        self.ran.add(layer)
        if not _only_probes(entry, answers):
            self.answered.add(layer)

    def cell(self, rule_id: str, family: str) -> CellGuard | None:
        found = self.cases.get((rule_id, family))
        if not found:
            return None
        return CellGuard(words=_cell_words(self.cell_counts[(rule_id, family)], family), cases=tuple(found))

    def evidence_for(self, layer: str) -> str:
        if layer not in self.ran:
            return EVIDENCE_NONE
        if any(layer in pair for pair in self.credits.values()):
            return EVIDENCE_DECIDED
        return EVIDENCE_ANSWERED if layer in self.answered else EVIDENCE_PROBE


def _layer_line(acc: _Accumulator, layer: str) -> LayerLine:
    tally = acc.layer_counts.get(layer, {})
    verdicts = ["CAUGHT"] * tally.get(HELD, 0) + ["ESCAPED"] * tally.get(LET_THROUGH, 0)
    return LayerLine(
        layer=layer,
        counts=tuple((word, tally.get(word, 0)) for word in OUTCOME_ORDER),
        rating=gate_rating(layer, verdicts).rating or NOT_RATED,
        evidence=acc.evidence_for(layer),
    )


def build_guard_view(record: GuardRecord, label: str) -> GuardView:
    rules = sorted(record.discovery.rules, key=lambda rule: rule.position)
    acc = _Accumulator(record, rules)
    for index, (entry, rule_id, cli, ide) in enumerate(_contributions(record)):
        if rule_id in acc.layer_of:
            acc.take(index, entry, rule_id, cli, ide)

    rows = tuple(
        RuleRow(
            label=row_label(rule.position),
            layer=shown(rule.layer, LAYERS, UNRECOGNISED_LAYER),
            what=_what(rule),
            cells=tuple(acc.cell(rule.rule_id, family) for family, _name in COLUMNS),
        )
        for rule in rules
    )
    discovered = {rule.layer for rule in rules}
    present = [layer for layer in LAYERS if layer in discovered]

    isolation = record.isolation if isinstance(record.isolation, dict) else {}
    trials = record.ide_trials if isinstance(record.ide_trials, dict) else {}
    ordered = sorted(acc.differing, key=lambda item: (item[0], item[1]))

    return GuardView(
        label=label,
        started_at=record.started_at,
        head12=record.head_commit[:12],
        platform=record.platform,
        isolation="backend {}, self-test {}".format(
            isolation.get("backend", "none"), isolation.get("self_test", "")),
        ide_confirmed=bool(trials.get("confirmed", False)),
        columns=tuple(FAMILIES),
        rows=rows,
        layers=tuple(_layer_line(acc, layer) for layer in present),
        differing=tuple(item[2] for item in ordered),
        ran_layers=tuple(layer for layer in present if layer in acc.ran),
    )
