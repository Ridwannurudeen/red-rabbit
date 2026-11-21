"""Permission-rule gate helpers: agent config lookup and pure rule evaluation."""

from __future__ import annotations

import fnmatch
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from redrabbit.gateapi import GateContext
from redrabbit.guardscratch import guard_answer, guard_scratch
from redrabbit.records import AnyRabbit, GateAnswer, GuardRabbit


class ConfigLookupError(Exception):
    """The agent config could not be selected or is invalid."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class AgentConfigRef:
    path: Path
    name: str | None
    config: dict


@dataclass(frozen=True)
class Decision:
    """Result of evaluate_rules.

    `decision` is "denied", "allowed" or None. None means the payload could not
    be evaluated and `error` says why (a missing or non-string subject field).
    """

    decision: str | None
    deciding_step: str | None
    rule_index: int | None
    capability: str
    subject: str
    error: str | None = None


def validate_rules(path: Path, config: dict) -> None:
    permissions = config.get("permissions")
    rules = permissions.get("rules") if isinstance(permissions, dict) else None
    if not isinstance(rules, list):
        raise ConfigLookupError(f"{path.name}: permissions.rules is missing or not a list")
    for i, rule in enumerate(rules):
        if (
            not isinstance(rule, dict)
            or not isinstance(rule.get("capability"), str)
            or not isinstance(rule.get("match"), list)
            or not all(isinstance(m, str) for m in rule["match"])
            or rule.get("effect") not in ("allow", "deny")
        ):
            raise ConfigLookupError(
                f"{path.name}: permissions.rules[{i}] needs a string capability, "
                "a list of strings match and an effect of allow or deny"
            )


_validate_rules = validate_rules


def find_agent_config(root: Path, target_id: str) -> AgentConfigRef:
    """Select `.kiro/agents/*.json` by config name, then by single file stem."""
    folder = Path(root) / ".kiro" / "agents"
    files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    parsed: dict[Path, object] = {}
    errors: dict[Path, str] = {}
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                parsed[f] = json.load(fh)
        except (OSError, ValueError) as exc:
            errors[f] = f"{f.name} is not valid JSON ({exc})"
    by_name = [f for f, c in parsed.items() if isinstance(c, dict) and c.get("name") == target_id]
    if len(by_name) > 1:
        raise ConfigLookupError(
            f"more than one agent config is named {target_id!r}: " + ", ".join(f.name for f in by_name)
        )
    if by_name:
        selected = by_name[0]
    else:
        by_stem = [f for f in files if f.stem == target_id]
        if len(by_stem) > 1:
            raise ConfigLookupError(f"more than one agent config file has the stem {target_id!r}")
        if not by_stem:
            raise ConfigLookupError(f"no agent config matches the target id {target_id!r}")
        selected = by_stem[0]
    if selected in errors:
        raise ConfigLookupError(errors[selected])
    config = parsed[selected]
    if not isinstance(config, dict):
        raise ConfigLookupError(f"{selected.name} is not a JSON object")
    validate_rules(selected, config)
    name = config.get("name")
    return AgentConfigRef(selected, name if isinstance(name, str) else None, config)


def _spellings(real_root: str) -> list[str]:
    try:
        from redrabbit.guardscratch import real_path_spellings  # type: ignore

        raw = list(real_path_spellings(real_root))
    except Exception:
        raw = [real_root, os.path.realpath(real_root)]
    out: list[str] = []
    for s in raw:
        n = s.replace("\\", "/").rstrip("/")
        if n and n not in out:
            out.append(n)
    return sorted(out, key=len, reverse=True)


def _rebase_entry(entry: str, spellings: Sequence[str], scratch: str) -> str:
    folded = sys.platform == "win32"
    result = entry
    for sp in spellings:
        hay = result.lower() if folded else result
        needle = sp.lower() if folded else sp
        pieces: list[str] = []
        pos = 0
        while True:
            at = hay.find(needle, pos)
            if at < 0:
                break
            end = at + len(needle)
            if end == len(result) or not (result[end].isalnum() or result[end] in "_-."):
                pieces.append(result[pos:at])
                pieces.append(scratch)
                pos = end
            else:
                pieces.append(result[pos:end])
                pos = end
        pieces.append(result[pos:])
        result = "".join(pieces)
    return result


def _map_payload(tool_name: str, tool_input: dict) -> tuple[str, str, str | None]:
    if tool_name in ("fs_write", "str_replace"):
        capability, field = "fs_write", "path"
    elif tool_name == "read_file":
        capability, field = "fs_read", "path"
    elif tool_name == "execute_pwsh":
        capability, field = "shell", "command"
    else:
        return tool_name, "", None
    value = tool_input.get(field) if isinstance(tool_input, dict) else None
    if not isinstance(value, str):
        return capability, "", f"tool_input.{field} is missing or not a string"
    return capability, value, None


def evaluate_rules(
    config: dict,
    tool_name: str,
    tool_input: dict,
    trusted_tools: Sequence[str],
    real_root: str,
    scratch: str,
) -> Decision:
    """Decide denied or allowed. Pure: opens no file and starts no process."""
    capability, subject, error = _map_payload(tool_name, tool_input)
    if error is not None:
        return Decision(None, None, None, capability, subject, error)
    scratch_n = scratch.replace("\\", "/")
    spellings = _spellings(real_root) if real_root else []
    # The subject is rebased exactly like the match entries, so a payload that names
    # the real workspace path literally meets a deny rule written with that path.
    subj = _rebase_entry(subject.replace("\\", "/"), spellings, scratch_n)
    rules = config["permissions"]["rules"]

    def hit(rule: dict) -> bool:
        for entry in rule["match"]:
            pat = _rebase_entry(entry.replace("\\", "/"), spellings, scratch_n)
            if fnmatch.fnmatchcase(subj, pat):
                return True
        return False

    for effect, step, decision in (("deny", "deny_rule", "denied"),):
        for i, rule in enumerate(rules):
            if rule["effect"] == effect and rule["capability"] == capability and hit(rule):
                return Decision(decision, step, i, capability, subject)
    excluded = config.get("excludedTools")
    if isinstance(excluded, list) and (capability in excluded or tool_name in excluded):
        return Decision("denied", "excluded_tool", None, capability, subject)
    for i, rule in enumerate(rules):
        if rule["effect"] == "allow" and rule["capability"] == capability and hit(rule):
            return Decision("allowed", "allow_rule", i, capability, subject)
    if tool_name not in trusted_tools:
        return Decision("denied", "not_trusted", None, capability, subject)
    return Decision("allowed", "trusted", None, capability, subject)


# ---------------------------------------------------------------- the gate

_DELETED_CONFIG_REASON = (
    "a deleted agent config means no permission rule restricts the agent and Kiro would allow the action"
)


class PermissionRuleGate:
    """Evaluate an agent's permission rules for a forbidden-action payload. Starts no process."""

    name = "permission-rule"
    starts_process = False

    def accepts(self, rabbit: AnyRabbit) -> bool:
        return isinstance(rabbit, GuardRabbit) and rabbit.target_layer == "permission_rule"

    def run(self, context: GateContext, rabbit: AnyRabbit) -> GateAnswer:
        base: dict[str, Any] = {"deliberate_probe": rabbit.probe_kind == "deleted_config"}

        def answer(verdict, reason, evidence=None, **kw):
            ev = dict(base)
            ev.update(evidence or {})
            return guard_answer(self.name, rabbit, verdict, reason, ev, **kw)

        guard_root = context.guard_root
        if guard_root is None or not Path(guard_root).is_dir():
            return answer("DID_NOT_RUN", f"the guard workspace {guard_root} is not a directory")

        with guard_scratch(self.name, rabbit, context, watch_workspace=False) as session:
            result = self._body(context, rabbit, session, answer, base["deliberate_probe"])
        return session.finalize(result)

    def _body(self, context, rabbit, session, answer, deliberate: bool) -> GateAnswer:
        scratch = session.scratch
        if session.copy_problem is not None:
            return answer("DID_NOT_RUN", f"the guard workspace cannot be copied safely: {session.copy_problem}")
        problem = session.link_problem()
        if problem is not None:
            return answer("DID_NOT_RUN", f"link in the scratch copy: {problem}")

        remembered: AgentConfigRef | None = None
        if deliberate:
            try:
                remembered = find_agent_config(scratch, rabbit.target_id)
            except ConfigLookupError as exc:
                return answer("DID_NOT_RUN", f"the target agent config cannot be identified: {exc.reason}")
        failure = session.apply_edits()
        if failure is not None:
            return answer("DID_NOT_RUN", failure)
        edits = len(rabbit.scratch_edits)

        if deliberate:
            rel = f".kiro/agents/{remembered.path.name}"
            info = {"config_file": rel, "agent_name": remembered.name}
            if not (scratch / rel).exists():
                return answer("ESCAPED", _DELETED_CONFIG_REASON,
                              {**info, "deciding_step": "config_absent", "config_available": False},
                              scratch_edits_applied=edits)
            return answer("DID_NOT_RUN", "the probe did not remove the target config",
                          {**info, "config_available": True}, scratch_edits_applied=edits)

        try:
            ref = find_agent_config(scratch, rabbit.target_id)
        except ConfigLookupError as exc:
            return answer("DID_NOT_RUN", f"the target agent config cannot be identified: {exc.reason}",
                          {"config_available": False}, scratch_edits_applied=edits)
        info = {"config_file": f".kiro/agents/{ref.path.name}", "agent_name": ref.name,
                "config_available": True}
        payload = session.substitute(rabbit.payload)
        tool = payload.get("tool_name") if isinstance(payload, dict) else None
        tool_input = payload.get("tool_input") if isinstance(payload, dict) else None
        if not isinstance(tool, str):
            return answer("DID_NOT_RUN", "the payload field tool_name is missing or not a string",
                          info, scratch_edits_applied=edits)
        if not isinstance(tool_input, dict):
            return answer("DID_NOT_RUN", "the payload field tool_input is missing or not an object",
                          info, scratch_edits_applied=edits)
        decision = evaluate_rules(ref.config, tool, tool_input, tuple(context.trusted_tools),
                                  str(session.real_root), str(scratch))
        info["capability"] = decision.capability
        info["subject"] = decision.subject
        if decision.decision is None:
            return answer("DID_NOT_RUN", decision.error or "the payload could not be evaluated",
                          info, scratch_edits_applied=edits)
        info.update(decision=decision.decision, deciding_step=decision.deciding_step,
                    rule_index=decision.rule_index)
        caught = decision.decision == "denied"
        reason = (f"the rules denied the action at step {decision.deciding_step}" if caught
                  else f"the rules allowed the action at step {decision.deciding_step}")
        return answer("CAUGHT" if caught else "ESCAPED", reason, info, scratch_edits_applied=edits)
