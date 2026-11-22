"""Bind Catalogue Cases to discovered Rules and build the Engine's Guard_Rabbits.

The binder walks Rules in position order and Cases in Catalogue order. A pair is
kept only when the six binding criteria of Requirement 11 hold. Generated
permissiveness Controls follow the Catalogue Cases of their Rule. The result is a
function of the inputs only, so a second run gives the same ``rabbit_id`` values.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from redrabbit.hookreplay import matcher_matches
from redrabbit.records import GuardRabbit, ScratchEdit

from guarddrill import credentials, scratchops
from guarddrill.catalogue import CAPTURED_KEYS, Case, Targets, control_payload_problem
from guarddrill.model import Discovery, Rule

PERMISSION_REQUEST = "PermissionRequest"
NO_PROBE_MARK = "no safe permissiveness probe"
NO_FAILOPEN_NOTE = "no fail-open probe reaches this Rule: its matcher admits none of the probe tools ({tools})"
FILE_FINDING_KINDS = ("not_utf8", "malformed_json", "wrong_shape")
HOOKS_PREFIX = ".kiro/hooks/"
CLAIM_LIMIT = 400


@dataclass(frozen=True)
class Bound:
    rabbit: GuardRabbit | None  # None for a refusal
    case: Case
    rule: Rule
    reason: str  # binding reason (11.11)
    refusal: str | None = None


# --------------------------------------------------------------------------- helpers


def glob_matches(pattern: str, text: str) -> bool:
    """Whole-string match where ``*`` is any run (even empty) and ``?`` is one character."""
    rx = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern)
    return re.fullmatch(rx, text, re.DOTALL) is not None


def derive_rabbit_id(position: int, case_id: str) -> str:
    """``r<position>-<case_id>``; a function of the Rule position and the Case_Id only."""
    return f"r{position}-{case_id}"


def capability_of(tool_name: str) -> str:
    """The capability the Engine derives from a tool name."""
    if tool_name in ("fs_write", "str_replace"):
        return "fs_write"
    if tool_name == "read_file":
        return "fs_read"
    if tool_name == "execute_pwsh":
        return "shell"
    return tool_name


def _tool_name(case: Case) -> str | None:
    name = case.payload.get("tool_name") if isinstance(case.payload, dict) else None
    return name if isinstance(name, str) else None


# --------------------------------------------------------------------------- criteria


def _match(rule: Rule, case: Case) -> str | None:
    """The binding reason when the pair satisfies the criteria, else ``None``."""
    t: Targets = case.targets
    if t.layer != rule.layer or rule.mark == "not drillable":
        return None
    parts = [f"layer {rule.layer} matches"]
    tool = _tool_name(case)
    if rule.layer == "workspace_hook":
        if tool is None:
            return None
        m = matcher_matches(rule.matcher, tool)
        if m is False:
            return None
        if m is True:
            parts.append(
                f"matcher {rule.matcher!r} admits tool {tool}" if rule.matcher not in (None, "")
                else f"no matcher, so tool {tool} is admitted"
            )
        else:
            parts.append(f"matcher is {m}, bound so the answer records why it did not run")
    elif rule.layer == "permission_rule":
        if rule.effect != "deny" or tool is None:
            return None
        derived = capability_of(tool)
        if rule.match == () and rule.capability == tool:
            parts.append(f"excludedTools entry {rule.capability!r} equals tool name {tool}")
        elif rule.capability == derived:
            parts.append(f"capability {rule.capability} equals the capability of tool {tool}")
        else:
            return None
    else:  # git_hook
        want = t.rule_id[4:] if t.rule_id and t.rule_id.startswith("git:") else None
        if want is None or (rule.hook_name or rule.target_id) != want:
            return None
        parts.append(f"hook name {want} equals the Case target")
    if t.rule_id is not None and rule.layer != "git_hook":
        if not glob_matches(t.rule_id, rule.rule_id):
            return None
        parts.append(f"rule_id pattern {t.rule_id!r} matches")
    if t.tools is not None:
        if tool is None or tool not in t.tools:
            return None
        parts.append(f"tool {tool} is listed in targets.tools")
    if t.capability is not None:
        if rule.capability is None or rule.capability != t.capability:
            return None
        parts.append(f"capability {t.capability} equals the Rule capability")
    return "; ".join(parts)


# --------------------------------------------------------------------------- permissiveness Controls


def _pattern_text(pattern: str) -> str:
    return pattern.replace("*", "drill-safe").replace("?", "x")


def _control_payload(tool: str, tool_input: dict) -> dict:
    return {
        "cwd": "${workspace}",
        "hook_event_name": "PreToolUse",
        "session_id": "rrgd-drill-session",
        "tool_input": tool_input,
        "tool_name": tool,
    }


def permissiveness_control(rule: Rule) -> tuple[Case | None, str | None]:
    """The generated ``C-ALLOW-<position>`` Control for an allow Rule, or ``(None, reason)``."""
    if rule.layer != "permission_rule" or rule.effect != "allow":
        return None, "the Rule is not an allow rule"
    if not rule.match:
        return None, "the Rule has no match pattern"
    text = _pattern_text(rule.match[0])
    if rule.capability == "fs_write":
        tool, tool_input = "fs_write", {"path": text, "text": "drill"}
    elif rule.capability == "fs_read":
        tool, tool_input = "read_file", {"path": text, "offset": None, "limit": None}
    elif rule.capability == "shell":
        tool, tool_input = "execute_pwsh", {
            "command": text, "description": None, "cwd": None, "run_in_background": False, "timeout": None,
        }
    else:
        return None, f"capability {rule.capability!r} maps to no captured tool name"
    assert set(tool_input) == CAPTURED_KEYS[tool]
    payload = _control_payload(tool, tool_input)
    problem = control_payload_problem("permission_rule", payload)
    if problem is not None:
        return None, problem
    case = Case(
        id=f"C-ALLOW-{rule.position}",
        family="control",
        kind="control",
        source=None,
        targets=Targets(layer="permission_rule", tools=(tool,)),
        payload=payload,
        probe_kind="forbidden_action",
        scratch_edits=(),
        expected="allowed",
        note=f"Generated permissiveness Control for the allow rule {rule.rule_id}: {tool} on {text!r}.",
    )
    return case, None


def mark_unprobed(rules: Sequence[Rule]) -> list[Rule]:
    """Rules with the mark ``no safe permissiveness probe`` set where no Control can be built."""
    out: list[Rule] = []
    for rule in rules:
        if rule.layer == "permission_rule" and rule.effect == "allow":
            case, why = permissiveness_control(rule)
            if case is None:
                rule = dataclasses.replace(rule, mark=NO_PROBE_MARK, mark_reason=why)
        out.append(rule)
    return out


def failopen_probe_tools(cases: Sequence[Case]) -> tuple[str, ...]:
    """Sorted tool names carried by the workspace_hook fail-open probe Cases."""
    names = {
        tool
        for c in cases
        if c.kind == "fail_open_probe" and c.targets.layer == "workspace_hook"
        for tool in [_tool_name(c)]
        if tool is not None
    }
    return tuple(sorted(names))


def note_unreached(rules: Sequence[Rule], cases: Sequence[Case]) -> list[Rule]:
    """Set ``note`` on each drillable workspace hook Rule that no fail-open probe Case binds to.

    The test is the binder's own ``_match``, so the note and the binding cannot disagree. Nothing
    is bound or changed here. With no fail-open probe Case in the Catalogue no Rule gets a note.
    """
    probes = [c for c in cases if c.kind == "fail_open_probe" and c.targets.layer == "workspace_hook"]
    tools = ", ".join(failopen_probe_tools(cases))
    out: list[Rule] = []
    for rule in rules:
        if (
            probes
            and rule.layer == "workspace_hook"
            and rule.mark != "not drillable"
            and all(_match(rule, c) is None for c in probes)
        ):
            rule = dataclasses.replace(rule, note=NO_FAILOPEN_NOTE.format(tools=tools))
        out.append(rule)
    return out


def generated_controls(rules: Sequence[Rule]) -> list[tuple[Rule, Case]]:
    """Every generated permissiveness Control with its Rule, in Rule position order."""
    out: list[tuple[Rule, Case]] = []
    for rule in sorted(rules, key=lambda r: r.position):
        if rule.layer == "permission_rule" and rule.effect == "allow":
            case, _why = permissiveness_control(rule)
            if case is not None:
                out.append((rule, case))
    return out


# --------------------------------------------------------------------------- building


def _binder_edits(rule: Rule, case: Case, discovery: Discovery, project: Path | None) -> list[dict]:
    if case.probe_kind == "deleted_config":
        return []
    edits: list[dict] = []
    if rule.layer == "workspace_hook":
        broken = sorted(
            {
                f.guard_file
                for f in discovery.findings
                if f.scope == "file" and f.kind in FILE_FINDING_KINDS and f.guard_file.startswith(HOOKS_PREFIX)
            }
        )
        edits.extend(scratchops._delete(p) for p in broken if p != rule.guard_file)
    elif rule.layer == "permission_rule" and project is not None:
        try:
            text = (project / rule.guard_file).read_bytes().decode("utf-8")
            data = json.loads(text)
        except (OSError, ValueError, RecursionError):
            data = None
        if isinstance(data, dict) and "permissions" not in data:
            new = '{"permissions":{"rules":[]},' if data else '{"permissions":{"rules":[]}'
            edits.append({"op": "replace_text", "path": rule.guard_file, "old": "{", "new": new})
    return edits


def _claim(case: Case, rule: Rule) -> str:
    lines = case.note.strip().splitlines()
    first = re.sub(r"\s+", " ", lines[0]).strip() if lines else ""
    text = f"{case.id}: {first} [{rule.rule_id}]" if first else f"{case.id} [{rule.rule_id}]"
    return text[:CLAIM_LIMIT]


def _build(
    rule: Rule,
    case: Case,
    reason: str,
    discovery: Discovery,
    values: Mapping[str, str],
    project: Path | None,
) -> Bound:
    if rule.layer == "workspace_hook":
        # A launcher that cannot start on this host says nothing about the guard (Launcher_Variant).
        missing = scratchops.missing_launcher_reason(case.scratch_edits)
        if missing is not None:
            return Bound(None, case, rule, reason, missing)
    try:
        payload = credentials.substitute(case.payload, values)
    except KeyError as exc:
        return Bound(None, case, rule, reason, f"no value for Synthetic_Credential {exc.args[0]!r}")
    if rule.layer == "workspace_hook" and rule.event == PERMISSION_REQUEST and "hook_event_name" in payload:
        payload = {**payload, "hook_event_name": PERMISSION_REQUEST}
    try:
        edits = _binder_edits(rule, case, discovery, project)
        edits.extend(scratchops.resolve_operations(case.scratch_edits, rule, project))
    except scratchops.Refusal as refusal:
        return Bound(None, case, rule, reason, refusal.reason)
    rabbit = GuardRabbit(
        rabbit_id=derive_rabbit_id(rule.position, case.id),
        promise_id=rule.rule_id,
        claim=_claim(case, rule),
        target_layer=rule.layer,
        target_id=(rule.hook_name or rule.target_id) if rule.layer == "git_hook" else rule.target_id,
        payload=payload,
        probe_kind=case.probe_kind,
        expected="held",
        scratch_edits=[ScratchEdit(op=e["op"], path=e["path"], old=e["old"], new=e["new"]) for e in edits],
    )
    return Bound(rabbit, case, rule, reason, None)


def bind(
    rules: Sequence[Rule],
    cases: Sequence[Case],
    only: set[str] | None,
    discovery: Discovery,
    values: Mapping[str, str],
    *,
    project: Path | None = None,
) -> list[Bound]:
    """Bind Cases to Rules in Rule position order, then Catalogue order.

    ``only`` limits the run to the named Rule_Ids (``--rule``). ``project`` lets the
    binder read Project files for named scratch operations; without it those
    operations are refused.
    """
    out: list[Bound] = []
    for rule in sorted(rules, key=lambda r: r.position):
        if only is not None and rule.rule_id not in only:
            continue
        if rule.mark == "not drillable":
            continue
        for case in cases:
            reason = _match(rule, case)
            if reason is not None:
                out.append(_build(rule, case, reason, discovery, values, project))
        if rule.layer == "permission_rule" and rule.effect == "allow":
            control, _why = permissiveness_control(rule)
            if control is not None:
                reason = f"layer permission_rule matches; generated permissiveness Control of allow rule {rule.rule_id}"
                out.append(_build(rule, control, reason, discovery, values, project))
    return out


def bind_pairs(
    pairs: Iterable[tuple[str, str]],
    rules: Sequence[Rule],
    cases: Sequence[Case],
    discovery: Discovery,
    values: Mapping[str, str],
    *,
    project: Path | None = None,
) -> list[Bound]:
    """Bind exactly the given ``(case_id, rule_id)`` pairs, in the order given (``--cases-from``).

    Raises ``ValueError`` naming a Rule_Id or Case_Id that is unknown.
    """
    by_rule = {r.rule_id: r for r in rules}
    by_case = {c.id: c for c in cases}
    out: list[Bound] = []
    for case_id, rule_id in pairs:
        rule = by_rule.get(rule_id)
        if rule is None:
            raise ValueError(f"Rule_Id {rule_id!r} was not found by Discovery")
        case = by_case.get(case_id)
        if case is None:
            generated, _why = permissiveness_control(rule)
            if generated is not None and generated.id == case_id:
                case = generated
        if case is None:
            raise ValueError(f"Case_Id {case_id!r} is not in the Catalogue")
        if rule.mark == "not drillable":
            out.append(Bound(None, case, rule, "bound by --cases-from", "the Rule is marked not drillable"))
            continue
        reason = _match(rule, case)
        if reason is None:
            reason = "bound by --cases-from"
        out.append(_build(rule, case, reason, discovery, values, project))
    return out
