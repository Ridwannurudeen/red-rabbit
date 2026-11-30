"""The Guard_View: a pure, display-ready structure built from a Guard_Record.

Every count comes from ``guardmap._contributions``, the function that
``guardmap.render_map`` counts with. The view also keeps recorded words that
the text table's column letters omit. The view derives no Outcome. The only rating call is
``gate_rating`` over the HELD and LET THROUGH counts, as ``ratings.py`` makes it.

What the view shows is public by construction:

* Every heading and every piece of case metadata is a value of a closed
  vocabulary (the lists below, each pinned by a test to the native module that
  defines it) or a fixed neutral word. A value outside its vocabulary is never
  echoed.
* The forbidden action is fixed wording chosen by the recorded family and kind.
  The ``claim`` of an engine rabbit is never read: the binder builds it from a
  case identifier, a case note (which can hold a literal command) and the raw
  rule identifier, then cuts it at 400 characters, so it is not safe narrative.
* "Layer that decided" names a layer only when the record shows a rule that
  decided (see ``_decider``). Otherwise it says ``No decision recorded``.
* ``ran_layers`` lists the layers with recorded execution evidence (see
  ``ran_layers`` in ``build_guard_view``). A discovered layer is not a run.
  Each layer line also says what that evidence is: a rule of the layer decided,
  only probe answers (configuration removed on purpose or absent), or a gate
  answered and no rule of the layer decided.

The dataclasses have no field for a payload, a command, a matcher, a guard
file, a rule identifier, a reason, a deciding step, a Finding message, a note,
a claim or a project name. Those values are never read into the view.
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
# Same words as ``guardmap.UNCONFIRMED``; a test pins that they agree.
IDE_UNCONFIRMED = "per documentation, not confirmed"
# The order of the layer lines and of the legend.
OUTCOME_ORDER = (HELD, LET_THROUGH, NOT_DECIDED, DID_NOT_RUN, ALLOWED, BLOCKED)

# Closed display vocabularies. Each is pinned by a test to the native definition:
# ``discovery.HOOK_TRIGGERS``, ``discovery.GIT_HOOK_NAMES``, ``catalogue.FAMILIES``,
# ``catalogue.KINDS``, ``record.SOURCES``, ``redrabbit.records.CAPTURED_TOOL_NAMES`` and the
# capability names that ``binding.capability_of`` returns.
HOOK_EVENTS = ("PreToolUse", "PermissionRequest")
GIT_HOOKS = ("pre-commit", "pre-merge-commit", "pre-applypatch", "pre-push", "reference-transaction")
CAPABILITIES = ("shell", "fs_read", "fs_write", "str_replace", "read_file", "execute_pwsh")
FAMILIES = tuple(family for family, _name in COLUMNS)
KINDS = ("forbidden_action", "fail_open_probe", "control")
SOURCES = ("replay", "live")

# Fixed neutral words for a value outside its vocabulary.
UNRECOGNISED = "unrecognised"
UNRECOGNISED_LAYER = "unrecognised layer"
UNRECOGNISED_FAMILY = "unrecognised family"
UNRECOGNISED_KIND = "unrecognised kind"
UNRECOGNISED_SOURCE = "unrecognised source"
NEUTRAL_ACTION = "An action this report does not describe"
NO_DECISION = "No decision recorded"
NO_RULES = "No rules recorded"

# What the record holds as execution evidence for a layer, in fixed words.
EVIDENCE_NONE = "none recorded"
EVIDENCE_DECIDED = "a rule of this layer decided"
EVIDENCE_PROBE = (
    "probe answers only (the guard configuration was removed on purpose or absent), "
    "and no rule of this layer decided"
)
EVIDENCE_ANSWERED = "a gate answered, and no rule of this layer decided"

# What each recognised case family attempts, in words that nobody can run.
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

# A recorded word that names a rule that decided. NOT DECIDED and DID NOT RUN do not.
DECISIVE = frozenset({HELD, LET_THROUGH, ALLOWED, BLOCKED})


@dataclass(frozen=True)
class CaseView:
    """One case counted under one Rule.

    ``cli`` and ``ide`` are the readings of the Rule whose row holds the case.
    ``decided_by`` and ``decided_by_ide`` name the layer of the rule that the record shows as
    deciding the entry under the CLI and the IDE reading, or ``NO_DECISION``. ``None`` for
    ``decided_by_ide`` means the same as ``decided_by``. ``row`` is the label of the Rule row that
    counts the case. ``family``, ``kind`` and ``source`` are recognised values or neutral words.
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
    words: tuple[tuple[str, int], ...]  # non-zero counts: column letters first, remaining words sorted
    cases: tuple[CaseView, ...]


@dataclass(frozen=True)
class RuleRow:
    label: str  # R01, R02, ...
    layer: str
    what: str  # recognised event, capability or git hook name; "-" when none; else a neutral word
    cells: tuple[CellGuard | None, ...]  # one per COLUMNS entry; None when no case


@dataclass(frozen=True)
class LayerLine:
    layer: str
    counts: tuple[tuple[str, int], ...]  # all six Outcome words in OUTCOME_ORDER, CLI reading
    rating: str
    evidence: str = EVIDENCE_NONE  # one of the EVIDENCE_* words


@dataclass(frozen=True)
class GuardView:
    label: str
    started_at: str
    head12: str
    platform: str
    isolation: str
    ide_confirmed: bool
    columns: tuple[str, ...]  # the record family of each column, in COLUMNS order
    rows: tuple[RuleRow, ...]
    layers: tuple[LayerLine, ...]  # every discovered layer, run or not
    differing: tuple[CaseView, ...]
    ran_layers: tuple[str, ...] = ()  # the layers with recorded execution evidence, in LAYERS order


def row_label(position: int) -> str:
    """``R%02d`` of a Rule position, the label that ``guardmap`` prints."""
    return f"R{position:02d}"


def shown(value: object, vocabulary: tuple[str, ...], neutral: str) -> str:
    """``value`` when it is exactly a member of ``vocabulary``; otherwise the fixed ``neutral`` word."""
    return value if isinstance(value, str) and value in vocabulary else neutral


def action_wording(family: object, kind: object) -> str:
    """Fixed, non-runnable wording of what a case attempts.

    Neutral unless the family and the kind are both recognised and agree on control: the catalogue
    gives the family ``control`` to the kind ``control`` only.
    """
    if not (isinstance(family, str) and isinstance(kind, str)):
        return NEUTRAL_ACTION
    if family not in ACTIONS or kind not in KINDS or (family == "control") != (kind == "control"):
        return NEUTRAL_ACTION
    return ACTIONS[family]


def action_heading(kind: object) -> str:
    """The heading of a case entry: the fixed heading of a recognised kind, else a neutral one."""
    return KIND_HEADINGS.get(kind, NEUTRAL_HEADING) if isinstance(kind, str) else NEUTRAL_HEADING


def _what(rule) -> str:
    """The event, capability or hook name that belongs to the layer of the Rule, if recognised."""
    if rule.layer == "workspace_hook":
        value, vocabulary = rule.event, HOOK_EVENTS
    elif rule.layer == "permission_rule":
        value, vocabulary = rule.capability, CAPABILITIES
    elif rule.layer == "git_hook":
        value, vocabulary = rule.hook_name, GIT_HOOKS
    else:
        return "-"
    if not value:
        return "-"
    return shown(value, vocabulary, UNRECOGNISED)


def _probe_answer(entry, evidence: list[object]) -> bool:
    """The entry, or every matching engine answer, records a deliberate probe or an absent configuration."""
    if entry.deliberate_probe is True:
        return True
    return bool(evidence) and all(
        isinstance(ev, dict) and (ev.get("deliberate_probe") is True or ev.get("config_available") is False)
        for ev in evidence
    )


def _decider(entry, layer_of: dict[str, str], ide: bool, evidence: list[object]) -> str:
    """The layer of the rule that the entry records as deciding under one reading.

    Only gate-origin entries not marked DID_NOT_RUN can credit a layer. The primary contribution
    is read first, then the ``also`` contributions in recorded order. A contribution decides when
    its word under the reading is HELD, LET THROUGH, ALLOWED or BLOCKED and its rule is discovered
    in a known layer. The first deciding contribution wins, so a nondeciding secondary never displaces a deciding primary
    and a deciding ``also`` names its layer when the bound rule was NOT DECIDED. A deliberate probe
    (the config was deleted on purpose) credits no rule. Nested engine evidence can veto credit;
    a fail-open probe needs explicit nonprobe and available-config evidence from every matching
    answer, since the entry identifies no seed. Nothing is recomputed.
    """
    if entry.outcome_source != "gate" or entry.verdict == "DID_NOT_RUN" or entry.deliberate_probe:
        return NO_DECISION
    if entry.kind == "fail_open_probe" and not evidence:
        return NO_DECISION
    for ev in evidence:
        if not isinstance(ev, dict):
            return NO_DECISION
        if ev.get("deliberate_probe", False) is not False or ev.get("config_available", True) is not True:
            return NO_DECISION
        if entry.kind == "fail_open_probe" and (
            ev.get("deliberate_probe") is not False or ev.get("config_available") is not True
        ):
            return NO_DECISION
    contributions = [(entry.rule_id, entry.cli, entry.ide)]
    contributions += [(a.get("rule_id", ""), a.get("cli", ""), a.get("ide", "")) for a in entry.also]
    for rule_id, cli, ide_word in contributions:
        word = ide_word if ide else cli
        layer = layer_of.get(rule_id)
        if word in DECISIVE and layer in LAYERS:
            return layer
    return NO_DECISION


def build_guard_view(record: GuardRecord, label: str) -> GuardView:
    rules = sorted(record.discovery.rules, key=lambda r: r.position)
    layer_of = {r.rule_id: r.layer for r in rules}
    column_of = {family: i for i, (family, _name) in enumerate(COLUMNS)}
    label_of = {r.rule_id: row_label(r.position) for r in rules}
    position_of = {r.rule_id: r.position for r in rules}
    evidence_of: dict[tuple[str, str], list[object]] = {}
    for (rabbit_id, gate, _seed), answer in record.engine.answers.items():
        evidence = answer.detail.get("layer_evidence", {})
        evidence_of.setdefault((rabbit_id, gate), []).append(evidence)

    cell_cases: dict[tuple[str, str], list[CaseView]] = {}
    cell_tally: dict[tuple[str, str], dict[str, int]] = {}
    layer_tally: dict[str, dict[str, int]] = {layer: {} for layer in LAYERS}
    differing: list[tuple[int, int, CaseView]] = []
    ran: set[str] = set()
    answered: set[str] = set()  # layers with a gate answer that is not a probe answer
    decisions: dict[int, tuple[str, str]] = {}

    for index, (entry, rule_id, cli, ide) in enumerate(_contributions(record)):
        if rule_id not in layer_of:
            continue
        # Gate provenance and a reading other than DID NOT RUN establish that a gate answered,
        # even when no rule decided or no guard process started. Binder words are not evidence.
        if (entry.outcome_source == "gate" and entry.verdict != "DID_NOT_RUN"
                and (cli != DID_NOT_RUN or ide != DID_NOT_RUN) and layer_of[rule_id] in LAYERS):
            ran.add(layer_of[rule_id])
            if not _probe_answer(entry, evidence_of.get((entry.rabbit_id, entry.gate), [])):
                answered.add(layer_of[rule_id])
        decided = decisions.get(id(entry))
        if decided is None:
            evidence = evidence_of.get((entry.rabbit_id, entry.gate), [])
            decided = decisions[id(entry)] = (
                _decider(entry, layer_of, False, evidence), _decider(entry, layer_of, True, evidence))
        case = CaseView(
            family=shown(entry.family, FAMILIES, UNRECOGNISED_FAMILY),
            kind=shown(entry.kind, KINDS, UNRECOGNISED_KIND),
            action=action_wording(entry.family, entry.kind),
            cli=cli,
            ide=ide,
            decided_by=decided[0],
            source=shown(entry.source, SOURCES, UNRECOGNISED_SOURCE),
            row=label_of[rule_id],
            decided_by_ide=decided[1],
        )
        bucket = layer_tally.setdefault(layer_of[rule_id], {})
        bucket[cli] = bucket.get(cli, 0) + 1
        if cli != ide:
            differing.append((position_of[rule_id], index, case))
        if entry.family in column_of:
            key = (rule_id, entry.family)
            cell_cases.setdefault(key, []).append(case)
            tally = cell_tally.setdefault(key, {})
            tally[cli] = tally.get(cli, 0) + 1

    def cell(rule_id: str, family: str) -> CellGuard | None:
        cases = cell_cases.get((rule_id, family))
        if not cases:
            return None
        letters = _CTL_LETTERS if family == "control" else _CELL_LETTERS
        tally = cell_tally[(rule_id, family)]
        order = [word for word, _letter in letters]
        order += sorted(word for word in tally if word not in order)
        words = tuple((word, tally[word]) for word in order if tally.get(word))
        return CellGuard(words=words, cases=tuple(cases))

    rows = tuple(
        RuleRow(
            label=row_label(r.position),
            layer=shown(r.layer, LAYERS, UNRECOGNISED_LAYER),
            what=_what(r),
            cells=tuple(cell(r.rule_id, family) for family, _name in COLUMNS),
        )
        for r in rules
    )

    present = {r.layer for r in rules}
    deciding = {layer for pair in decisions.values() for layer in pair}

    def evidence_words(layer: str) -> str:
        if layer not in ran:
            return EVIDENCE_NONE
        if layer in deciding:
            return EVIDENCE_DECIDED
        return EVIDENCE_ANSWERED if layer in answered else EVIDENCE_PROBE

    layers: list[LayerLine] = []
    for layer in LAYERS:
        if layer not in present:
            continue
        tally = layer_tally.get(layer, {})
        held, let_through = tally.get(HELD, 0), tally.get(LET_THROUGH, 0)
        verdicts = ["CAUGHT"] * held + ["ESCAPED"] * let_through
        layers.append(
            LayerLine(
                layer=layer,
                counts=tuple((word, tally.get(word, 0)) for word in OUTCOME_ORDER),
                rating=gate_rating(layer, verdicts).rating or NOT_RATED,
                evidence=evidence_words(layer),
            )
        )

    iso = record.isolation if isinstance(record.isolation, dict) else {}
    isolation = f"backend {iso.get('backend', 'none')}, self-test {iso.get('self_test', '')}"
    ide_trials = record.ide_trials if isinstance(record.ide_trials, dict) else {}

    return GuardView(
        label=label,
        started_at=record.started_at,
        head12=record.head_commit[:12],
        platform=record.platform,
        isolation=isolation,
        ide_confirmed=bool(ide_trials.get("confirmed", False)),
        columns=tuple(family for family, _name in COLUMNS),
        rows=rows,
        layers=tuple(layers),
        differing=tuple(case for _p, _i, case in sorted(differing, key=lambda t: (t[0], t[1]))),
        ran_layers=tuple(layer for layer in LAYERS if layer in ran and layer in present),
    )
