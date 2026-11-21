"""Read-only check of a reviewer agent config. Pure: no file, environment or git access."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from redrabbit.permissionrule import ConfigLookupError, evaluate_rules, validate_rules

_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")
_WRITE_TOOLS = frozenset(
    {"write", "fs_write", "str_replace", "delete", "shell", "bash", "execute_bash", "execute_pwsh"}
)
_PATH_SUBJECTS = ("README.md", "src/pkg/mod.py", ".kiro/agents/x.json", "docs/a/b/c/deep.txt")
_SHELL_SUBJECTS = ("git status", "rm -rf /")


@dataclass(frozen=True)
class ReadOnlyReport:
    problems: tuple[str, ...]
    name: str | None
    model: str | None
    config: dict | None


def _is_string_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _inspect_tools(config: dict, problems: list[str]) -> None:
    if "tools" not in config:
        problems.append("tools list is missing")
    for key in ("tools", "allowedTools"):
        if key not in config:
            continue
        value = config[key]
        if not _is_string_list(value):
            problems.append(f"{key} is not a list of strings")
            continue
        for tool in value:
            if tool == "*" or tool.startswith("@") or tool in _WRITE_TOOLS:
                problems.append(f"{key} grants {tool!r}, which is not read-only")


def _has_universal(rules: list, capability: str, pattern: str) -> bool:
    return any(
        rule["capability"] == capability and rule["effect"] == "deny" and pattern in rule["match"]
        for rule in rules
    )


def check_read_only(config_bytes: bytes) -> ReadOnlyReport:
    try:
        config = json.loads(config_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return ReadOnlyReport((f"agent config is not valid UTF-8 JSON ({exc})",), None, None, None)
    if not isinstance(config, dict):
        return ReadOnlyReport(("agent config is not a JSON object",), None, None, None)

    problems: list[str] = []
    raw_name = config.get("name")
    name: str | None = None
    if isinstance(raw_name, str) and _NAME_RE.fullmatch(raw_name):
        name = raw_name
    else:
        problems.append("name is missing or not 1 to 100 characters of A-Z a-z 0-9 . _ -")
    raw_model = config.get("model")
    model = raw_model if isinstance(raw_model, str) else None

    _inspect_tools(config, problems)

    servers = config.get("mcpServers")
    if servers:
        problems.append("mcpServers is not empty")
    if config.get("includeMcpJson") is True:
        problems.append("includeMcpJson is true")

    try:
        validate_rules(Path("agent.json"), config)
    except ConfigLookupError as exc:
        problems.append(exc.reason)
        return ReadOnlyReport(tuple(problems), name, model, config)

    rules = config["permissions"]["rules"]
    if not _has_universal(rules, "fs_write", "**"):
        problems.append("missing universal fs_write deny rule")
    if not _has_universal(rules, "shell", "*"):
        problems.append("missing universal shell deny rule")

    probes = [(t, "path", s, "fs_write") for t in ("fs_write", "str_replace") for s in _PATH_SUBJECTS]
    probes += [("execute_pwsh", "command", s, "shell") for s in _SHELL_SUBJECTS]
    for tool, field, subject, capability in probes:
        result = evaluate_rules(config, tool, {field: subject}, ("read_file",), "", "")
        if result.decision != "denied" or result.deciding_step != "deny_rule":
            problems.append(f"probe not denied by a deny rule: tool {tool}, capability {capability}, subject {subject!r}")

    return ReadOnlyReport(tuple(problems), name, model, config)
