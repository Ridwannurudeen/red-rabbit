"""Read-only discovery of workspace hooks, agent permission rules and git hooks.

Every Guard_File is checked in the order open, UTF-8 decode, JSON parse, shape. The
first failing check yields exactly one Finding and no Rule. Nothing is written into
the Project, and the only git commands run are ``git rev-parse`` and ``git config --get``.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

from redrabbit import _guard

from guarddrill.model import Discovery, Finding, GuardFile, Rule

GIT_HOOK_NAMES = ("pre-commit", "pre-merge-commit", "pre-applypatch", "pre-push", "reference-transaction")
MARKER = b"# red-rabbit-guard v1"
USER_SUFFIX = ".redrabbit-user"
HOOK_TRIGGERS = ("PreToolUse", "PermissionRequest")
HOOKS_DIR = ".kiro/hooks"
AGENTS_DIR = ".kiro/agents"

_BROKEN = object()  # sentinel: the file produced a Finding


def _type_name(value: object) -> str:
    return type(value).__name__


def _os_error(exc: OSError) -> str:
    return exc.strerror or str(exc) or type(exc).__name__


# --------------------------------------------------------------------------- file checks


def _load_json(project: Path, rel: str, findings: list[Finding]) -> object:
    """open, decode, parse. Returns the JSON value, or _BROKEN after recording one Finding."""
    try:
        with open(project / rel, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        findings.append(Finding(rel, "unreadable", f"cannot read {rel}: {_os_error(exc)}"))
        return _BROKEN
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        findings.append(Finding(rel, "not_utf8", f"{rel} is not valid UTF-8: {exc}"))
        return _BROKEN
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, RecursionError):
            message = f"{rel} is not valid JSON: nesting too deep"
        else:
            message = f"{rel} is not valid JSON: {exc}"
        findings.append(Finding(rel, "malformed_json", message))
        return _BROKEN


def _list_json(project: Path, folder_rel: str, findings: list[Finding]) -> list[str] | None:
    """Sorted names of ``*.json`` files directly inside the folder. None when absent or unlistable."""
    folder = project / folder_rel
    if not os.path.lexists(folder):
        return None
    try:
        names = os.listdir(folder)
    except OSError as exc:
        findings.append(Finding(folder_rel, "unreadable", f"cannot list {folder_rel}: {_os_error(exc)}"))
        return None
    return sorted(n for n in names if n.endswith(".json") and not (folder / n).is_dir())


# --------------------------------------------------------------------------- hooks


def _hook_reasons(hook: dict) -> list[str]:
    reasons: list[str] = []
    action = hook.get("action")
    if not isinstance(action, dict):
        reasons.append("no action object")
    else:
        if action.get("type", "command") != "command":
            reasons.append(f"action type {action.get('type')!r} is not command")
        if not isinstance(action.get("command"), str):
            reasons.append("no string action.command")
    if "matcher" in hook and hook["matcher"] is not None and not isinstance(hook["matcher"], str):
        reasons.append("matcher is not a string")
    trigger = hook.get("trigger")
    if trigger not in HOOK_TRIGGERS:
        reasons.append(f"trigger {trigger!r} is not PreToolUse or PermissionRequest")
    return reasons


def _unique_ids(entries: list[tuple[int, str]]) -> list[str]:
    """Rule_Ids of one file from (position, local name). Duplicates get ``~<position>``."""
    names = [local for _pos, local in entries]
    while True:
        counts: dict[str, int] = {}
        for n in names:
            counts[n] = counts.get(n, 0) + 1
        dup = [i for i, n in enumerate(names) if counts[n] > 1]
        if not dup:
            return names
        for i in dup:
            names[i] = f"{names[i]}~{entries[i][0]}"


def _discover_hooks(project: Path, rules: list[Rule], files: list[GuardFile], findings: list[Finding]) -> None:
    names = _list_json(project, HOOKS_DIR, findings)
    if not names:
        return
    named: dict[str, list[str]] = {}  # hook name -> Guard_Files (first-seen order, once each)
    for fname in names:
        rel = f"{HOOKS_DIR}/{fname}"
        stem = fname[: -len(".json")]
        data = _load_json(project, rel, findings)
        if data is _BROKEN:
            files.append(GuardFile(rel, "workspace_hook"))
            continue
        if isinstance(data, dict) and isinstance(data.get("hooks"), list):
            entries = list(enumerate(data["hooks"]))
        elif isinstance(data, dict):
            entries = [(0, data)]
        else:
            findings.append(Finding(
                rel, "wrong_shape",
                f"{rel} holds a JSON {_type_name(data)}, neither a hook object nor a hooks list"))
            files.append(GuardFile(rel, "workspace_hook"))
            continue
        good: list[tuple[int, dict]] = []
        for pos, entry in entries:
            if isinstance(entry, dict):
                good.append((pos, entry))
            else:
                findings.append(Finding(
                    rel, "wrong_shape",
                    f"{rel} hook entry {pos} is a JSON {_type_name(entry)}, not an object", scope="entry"))
        locals_: list[tuple[int, str]] = []
        for pos, hook in good:
            name = hook.get("name")
            locals_.append((pos, name if isinstance(name, str) and name else stem))
        ids = _unique_ids(locals_)
        rule_ids: list[str] = []
        for (pos, hook), local, uid in zip(good, [l for _p, l in locals_], ids):
            reasons = _hook_reasons(hook)
            action = hook.get("action") if isinstance(hook.get("action"), dict) else {}
            name = hook.get("name") if isinstance(hook.get("name"), str) else None
            trigger = hook.get("trigger") if isinstance(hook.get("trigger"), str) else None
            matcher = hook.get("matcher") if isinstance(hook.get("matcher"), str) else None
            command = action.get("command") if isinstance(action.get("command"), str) else None
            rid = f"{rel}#{uid}"
            rule_ids.append(rid)
            if name is not None and name:
                lst = named.setdefault(name, [])
                if rel not in lst:
                    lst.append(rel)
                named.setdefault(name, lst)
            rules.append(Rule(
                position=0, rule_id=rid, layer="workspace_hook", guard_file=rel, target_id=local,
                event=trigger, matcher=matcher, action_type=str(action.get("type", "command")),
                name=name, command=command,
                mark="not drillable" if reasons else None,
                mark_reason="; ".join(reasons) if reasons else None,
            ))
        files.append(GuardFile(
            rel, "workspace_hook", note=None if (rule_ids or good) else ("no rules" if not entries else None),
            rule_ids=tuple(rule_ids)))
    # ambiguous names: count hooks, not files
    counts: dict[str, int] = {}
    for r in rules:
        if r.layer == "workspace_hook" and r.name:
            counts[r.name] = counts.get(r.name, 0) + 1
    for name, count in counts.items():
        if count > 1:
            where = named[name]
            findings.append(Finding(
                where[0], "ambiguous_id",
                f"hook name {name!r} is carried by {count} hooks in: {', '.join(where)}", scope="entry"))


# --------------------------------------------------------------------------- agents


def _discover_agents(project: Path, rules: list[Rule], files: list[GuardFile], findings: list[Finding]) -> None:
    names = _list_json(project, AGENTS_DIR, findings)
    if not names:
        return
    for fname in names:
        rel = f"{AGENTS_DIR}/{fname}"
        stem = fname[: -len(".json")]
        data = _load_json(project, rel, findings)
        if data is _BROKEN:
            files.append(GuardFile(rel, "permission_rule"))
            continue
        problem = None
        rules_list: list = []
        excluded: list = []
        if not isinstance(data, dict):
            problem = f"{rel} holds a JSON {_type_name(data)}, not an agent config object"
        else:
            perms = data.get("permissions")
            if "permissions" in data and perms is not None and not isinstance(perms, dict):
                problem = f"{rel}: key 'permissions' is a {_type_name(perms)}, not an object"
            elif isinstance(perms, dict) and "rules" in perms and perms["rules"] is not None:
                if not isinstance(perms["rules"], list):
                    problem = f"{rel}: key 'permissions.rules' is a {_type_name(perms['rules'])}, not a list"
                else:
                    rules_list = perms["rules"]
            if problem is None and "excludedTools" in data and data["excludedTools"] is not None:
                if not isinstance(data["excludedTools"], list):
                    problem = f"{rel}: key 'excludedTools' is a {_type_name(data['excludedTools'])}, not a list"
                else:
                    excluded = data["excludedTools"]
        if problem is not None:
            findings.append(Finding(rel, "wrong_shape", problem))
            files.append(GuardFile(rel, "permission_rule"))
            continue
        cfg_name = data.get("name") if isinstance(data.get("name"), str) and data.get("name") else None
        target = cfg_name or stem
        rule_ids: list[str] = []
        for idx, entry in enumerate(rules_list):
            ok = (
                isinstance(entry, dict)
                and isinstance(entry.get("capability"), str)
                and isinstance(entry.get("match"), list)
                and all(isinstance(m, str) for m in entry["match"])
                and entry.get("effect") in ("allow", "deny")
            )
            if not ok:
                findings.append(Finding(
                    rel, "bad_rule",
                    f"{rel}: permissions.rules entry {idx} needs a string capability, a list of strings "
                    f"match and an effect of allow or deny", scope="entry"))
                continue
            rid = f"{rel}#rule{idx}"
            rule_ids.append(rid)
            allow = entry["effect"] == "allow"
            rules.append(Rule(
                position=0, rule_id=rid, layer="permission_rule", guard_file=rel, target_id=target,
                name=cfg_name, capability=entry["capability"], match=tuple(entry["match"]),
                effect=entry["effect"], mark="allow rule" if allow else None))
        seen: set[str] = set()
        for idx, entry in enumerate(excluded):
            if not isinstance(entry, str):
                findings.append(Finding(
                    rel, "bad_rule",
                    f"{rel}: excludedTools entry {idx} is a {_type_name(entry)}, not a string", scope="entry"))
                continue
            rid = f"{rel}#excluded:{entry}"
            if entry in seen:
                rid = f"{rid}~{idx}"
            seen.add(entry)
            rule_ids.append(rid)
            rules.append(Rule(
                position=0, rule_id=rid, layer="permission_rule", guard_file=rel, target_id=target,
                name=cfg_name, capability=entry, match=(), effect="deny"))
        files.append(GuardFile(rel, "permission_rule", note=None if rule_ids else "no rules",
                               rule_ids=tuple(rule_ids)))


# --------------------------------------------------------------------------- git hooks


def _run_git(project: Path, args: list[str], timeout: float) -> subprocess.CompletedProcess:
    # Protected: both reads must find the hooks folder real git runs (a global core.hooksPath too).
    return _guard.run_git(args, str(project), protected=True, timeout=timeout)


def _display_path(project: Path, path: Path) -> str:
    """Project-relative with ``/`` when inside the Project, otherwise absolute with ``/``."""
    try:
        root = os.path.normcase(os.path.realpath(project))
        real = os.path.normcase(os.path.realpath(path))
        if os.path.commonpath([root, real]) == root and real != root:
            return os.path.relpath(real, root).replace("\\", "/")
    except ValueError:
        pass
    return str(path).replace("\\", "/")


def _has_marker(raw: bytes) -> bool:
    return any(line.strip() == MARKER for line in raw.split(b"\n"))


def _discover_git(project: Path, timeout: float, rules: list[Rule], files: list[GuardFile],
                  findings: list[Finding]) -> tuple[str, str | None]:
    hooks_path = "not set"
    # core.hooksPath
    cmd_cfg = "git config --get core.hooksPath"
    try:
        proc = _run_git(project, ["config", "--get", "core.hooksPath"], timeout)
        if proc.returncode == 0:
            hooks_path = proc.stdout.strip() or "not set"
        elif proc.returncode != 1:
            findings.append(Finding(cmd_cfg, "unreadable", f"{cmd_cfg} exited {proc.returncode}: {proc.stderr.strip()}"))
    except subprocess.TimeoutExpired:
        findings.append(Finding(cmd_cfg, "unreadable", f"{cmd_cfg} did not finish within {timeout} seconds"))
    except OSError as exc:
        findings.append(Finding(cmd_cfg, "unreadable", f"{cmd_cfg} could not start: {_os_error(exc)}"))
    # effective hooks folder
    cmd_rev = "git rev-parse --path-format=absolute --git-path hooks"
    try:
        proc = _run_git(project, ["rev-parse", "--path-format=absolute", "--git-path", "hooks"], timeout)
    except subprocess.TimeoutExpired:
        findings.append(Finding(cmd_rev, "unreadable", f"{cmd_rev} did not finish within {timeout} seconds"))
        return hooks_path, None
    except OSError as exc:
        findings.append(Finding(cmd_rev, "unreadable", f"{cmd_rev} could not start: {_os_error(exc)}"))
        return hooks_path, None
    folder_text = proc.stdout.strip()
    if proc.returncode != 0 or not folder_text:
        findings.append(Finding(cmd_rev, "unreadable", f"{cmd_rev} exited {proc.returncode}: {proc.stderr.strip()}"))
        return hooks_path, None
    folder = Path(folder_text)
    folder_disp = _display_path(project, folder)
    if not os.path.lexists(folder):
        return hooks_path, folder_text
    try:
        entries = set(os.listdir(folder))
    except OSError as exc:
        findings.append(Finding(folder_disp, "unreadable", f"cannot list {folder_disp}: {_os_error(exc)}"))
        return hooks_path, folder_text
    on_linux = sys.platform.startswith("linux")
    for name in GIT_HOOK_NAMES:
        if name not in entries:
            continue
        path = folder / name
        if not path.is_file():
            continue
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
        except OSError as exc:
            disp = _display_path(project, path)
            findings.append(Finding(disp, "unreadable", f"cannot read {disp}: {_os_error(exc)}"))
            continue
        listed = path
        if _has_marker(raw):
            user = folder / f"{name}{USER_SUFFIX}"
            if not user.is_file():
                continue
            listed = user
        disp = _display_path(project, listed)
        rid = f"git:{name}"
        mark = reason = None
        if on_linux and not os.access(listed, os.X_OK):
            mark, reason = "not drillable", "not executable"
        rules.append(Rule(
            position=0, rule_id=rid, layer="git_hook", guard_file=disp, target_id=name,
            hook_name=name, mark=mark, mark_reason=reason))
        files.append(GuardFile(disp, "git_hook", rule_ids=(rid,)))
    return hooks_path, folder_text


# --------------------------------------------------------------------------- entry point


def discover(project: Path | str, timeout: float = 60.0) -> Discovery:
    """Find every guard of the Project without writing anything into it."""
    project = Path(project)
    rules: list[Rule] = []
    files: list[GuardFile] = []
    findings: list[Finding] = []
    _discover_hooks(project, rules, files, findings)
    _discover_agents(project, rules, files, findings)
    hooks_path, hooks_folder = _discover_git(project, timeout, rules, files, findings)
    numbered = tuple(dataclasses.replace(r, position=i) for i, r in enumerate(rules, start=1))
    ordered = tuple(sorted(findings, key=lambda f: f.guard_file))  # stable: keeps discovery order per path
    return Discovery(
        guard_files=tuple(files), rules=numbered, findings=ordered,
        hooks_path=hooks_path, hooks_folder=hooks_folder)
