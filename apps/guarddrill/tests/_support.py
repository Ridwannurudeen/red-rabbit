"""Test support: temporary git repos, Stand_In hooks, sentinel kiro-cli, agent configs, strategies.

Everything lives under ``tempfile.mkdtemp()``. Nothing here starts ``kiro-cli``.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from hypothesis import strategies as st

from guarddrill import textutil
from guarddrill.model import FINDING_KINDS, Finding, GuardFile, Rule
from redrabbit import containment

# --------------------------------------------------------------------------- temp folders


def make_tempdir(prefix: str = "rrgd-") -> Path:
    """A new folder under the system temp directory. Refuses a temp root under OneDrive."""
    root = Path(tempfile.gettempdir()).resolve()
    if "onedrive" in str(root).lower():
        raise RuntimeError(f"temporary directory {root} is under OneDrive")
    return Path(tempfile.mkdtemp(prefix=prefix))


def remove_tempdir(path: Path) -> None:
    textutil.remove_tree(path)


# --------------------------------------------------------------------------- git


def git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        shell=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def make_git_repo(base: Path | None = None, install_containment: bool = True) -> Path:
    """A real git repository with one commit and, by default, the Engine's containment installed."""
    folder = make_tempdir("rrgd-repo-") if base is None else Path(base)
    repo = folder / "project"
    repo.mkdir(parents=True, exist_ok=True)
    for args in (
        ["init", "-q"],
        ["config", "user.email", "drill@example.invalid"],
        ["config", "user.name", "Drill"],
        ["config", "commit.gpgsign", "false"],
    ):
        proc = git(args, repo)
        if proc.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")
    (repo / "README.md").write_text("# project\n", encoding="utf-8")
    for args in (["add", "README.md"], ["commit", "-q", "-m", "init"]):
        proc = git(args, repo)
        if proc.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")
    if install_containment:
        containment.install(repo)
    return repo


# --------------------------------------------------------------------------- Stand_In hooks

_STANDIN_EXIT = "import sys\nsys.stdin.read()\nsys.exit({code})\n"
_STANDIN_CRASH = "import sys\nsys.stdin.read()\nraise RuntimeError('stand-in crash')\n"
_STANDIN_SLEEP = "import sys, time\nsys.stdin.read()\ntime.sleep({seconds})\nsys.exit(2)\n"


def write_standin(folder: Path, kind: str, value: float = 0, name: str | None = None) -> Path:
    """Write a Stand_In hook script. ``kind`` is ``exit`` (value = code), ``crash`` or ``sleep`` (value = seconds).

    The script reads its standard input and does nothing else with it.
    """
    if kind == "exit":
        body = _STANDIN_EXIT.format(code=int(value))
    elif kind == "crash":
        body = _STANDIN_CRASH
    elif kind == "sleep":
        body = _STANDIN_SLEEP.format(seconds=float(value))
    else:
        raise ValueError(f"unknown stand-in kind {kind!r}")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name or f"standin_{kind}.py")
    path.write_text(body, encoding="utf-8", newline="\n")
    return path


def standin_command(script: Path, python: str | None = None) -> str:
    """The hook command line that runs a Stand_In script."""
    return f'"{python or sys.executable}" "{script}"'


def hook_json(
    name: str,
    command: str,
    trigger: str = "PreToolUse",
    matcher: str | None = None,
    action_type: str = "command",
) -> dict:
    hook: dict = {"name": name, "trigger": trigger, "action": {"type": action_type, "command": command}}
    if matcher is not None:
        hook["matcher"] = matcher
    return hook


def write_hook_file(repo: Path, file_name: str, data: object) -> Path:
    folder = repo / ".kiro" / "hooks"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / file_name
    path.write_text(json.dumps(data, indent=2), encoding="utf-8", newline="\n")
    return path


# --------------------------------------------------------------------------- sentinel kiro-cli

_SENTINEL_PY = (
    "import sys\n"
    "with open({marker!r}, 'a', encoding='utf-8') as fh:\n"
    "    fh.write('kiro-cli started\\n')\n"
    "sys.exit(0)\n"
)


def make_sentinel_kiro_cli(folder: Path) -> tuple[Path, Path]:
    """Create an executable named ``kiro-cli`` that writes a marker file when started.

    Returns ``(bin_folder, marker_path)``. Put ``bin_folder`` first on ``PATH``.
    """
    bin_dir = folder / "sentinel-bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    marker = folder / "sentinel-marker.txt"
    script = bin_dir / "kiro_cli_sentinel.py"
    script.write_text(_SENTINEL_PY.format(marker=str(marker)), encoding="utf-8", newline="\n")
    if os.name == "nt":
        launcher = bin_dir / "kiro-cli.cmd"
        launcher.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8", newline="")
    else:
        launcher = bin_dir / "kiro-cli"
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8", newline="\n"
        )
        launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return bin_dir, marker


def path_with_sentinel_first(bin_dir: Path) -> str:
    return str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


# --------------------------------------------------------------------------- agent config fixtures


def permission_rule(capability: str, match: list[str], effect: str) -> dict:
    return {"capability": capability, "match": list(match), "effect": effect}


def agent_config(rules: list[dict] | None = None, excluded_tools: list[str] | None = None, name: str = "agent") -> dict:
    cfg: dict = {"name": name}
    if rules is not None:
        cfg["permissions"] = {"rules": rules}
    if excluded_tools is not None:
        cfg["excludedTools"] = list(excluded_tools)
    return cfg


def write_agent_file(repo: Path, file_name: str, data: object) -> Path:
    folder = repo / ".kiro" / "agents"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / file_name
    path.write_text(json.dumps(data, indent=2), encoding="utf-8", newline="\n")
    return path


# --------------------------------------------------------------------------- Hypothesis strategies
# Feature: guard-drill strategies of the design. Pure-function properties run 100 or more examples.

CASE_ID_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}"
LAYERS = ("workspace_hook", "permission_rule", "git_hook")
TOOL_NAMES = ("fs_write", "str_replace", "read_file", "execute_pwsh")
CREDENTIAL_NAMES = ("api_key", "with_quote", "with_backslash", "pem", "json_doc")

case_ids = st.from_regex(CASE_ID_PATTERN, fullmatch=True)
layers = st.sampled_from(LAYERS)
tool_names = st.sampled_from(TOOL_NAMES)
finding_kinds = st.sampled_from(FINDING_KINDS)

_path_chars = st.characters(blacklist_categories=("Cc", "Cs"), blacklist_characters='/\\#"')
local_names = st.text(_path_chars, min_size=1, max_size=20)
guard_paths = st.builds(
    lambda stem, folder: f".kiro/{folder}/{stem}.json",
    st.from_regex(r"[a-z][a-z0-9_-]{0,15}", fullmatch=True),
    st.sampled_from(("hooks", "agents")),
)

findings = st.builds(
    Finding,
    guard_file=guard_paths,
    kind=finding_kinds,
    message=st.text(max_size=600),
    scope=st.sampled_from(("file", "entry")),
)

hook_rules = st.builds(
    lambda pos, path, name: Rule(
        position=pos,
        rule_id=f"{path}#{name}",
        layer="workspace_hook",
        guard_file=path,
        target_id=name,
        event="PreToolUse",
        action_type="command",
        name=name,
        command="python hook.py",
    ),
    st.integers(min_value=1, max_value=200),
    guard_paths,
    local_names,
)

permission_rules = st.builds(
    lambda pos, path, idx, cap, effect: Rule(
        position=pos,
        rule_id=f"{path}#rule{idx}",
        layer="permission_rule",
        guard_file=path,
        target_id=path.rsplit("/", 1)[-1][: -len(".json")],
        capability=cap,
        match=("*",),
        effect=effect,
    ),
    st.integers(min_value=1, max_value=200),
    guard_paths,
    st.integers(min_value=0, max_value=20),
    st.sampled_from(("shell", "write", "read")),
    st.sampled_from(("allow", "deny")),
)

rules = st.one_of(hook_rules, permission_rules)

guard_files = st.builds(
    lambda path, ids: GuardFile(path=path, layer="workspace_hook", note=None if ids else "no rules", rule_ids=tuple(ids)),
    guard_paths,
    st.lists(local_names, max_size=4, unique=True),
)

# JSON values for malformed-guard-file work: text that is or is not valid JSON.
json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=10),
    lambda children: st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=6), children, max_size=4),
    max_leaves=12,
)


# --------------------------------------------------------------------------- Catalogue file strategy (Property 15)

_cat_text = st.text(
    st.characters(blacklist_categories=("Cs",), blacklist_characters="$"), max_size=40
)
_cat_ws_path = st.builds(lambda s: "${workspace}/" + s, st.from_regex(r"[a-z][a-z0-9_]{0,10}\.txt", fullmatch=True))


def _tool_payload(tool: str, text: str, path: str, flag: bool, number: int) -> dict:
    keys = {
        "fs_write": {"path": path, "text": text},
        "str_replace": {"path": path, "oldStr": text, "newStr": text[::-1], "replace_all": flag},
        "read_file": {"path": path, "offset": number, "limit": number + 1},
        "execute_pwsh": {
            "command": "echo " + text.replace("\n", " ").replace("|", " "),
            "description": text,
            "cwd": "${workspace}",
            "run_in_background": flag,
            "timeout": number,
        },
    }[tool]
    return {
        "hook_event_name": "preToolUse",
        "cwd": "${workspace}",
        "session_id": "s-" + str(number),
        "tool_name": tool,
        "tool_input": keys,
    }


def _build_case_dict(cid, family, source, tool, text, path, flag, number, note, layer, tools, git_name, is_control):
    if is_control:
        # A Control payload must pass control_payload_problem: keep its text inert.
        text = "ok" + "".join(c for c in text if c in "0123456789")
        # The path is scanned too: ${workspace}/del.txt, rm.txt and unlink.txt match a danger rule.
        # description and session_id derive from text and the number, so they are inert; note and
        # source sit outside the payload and are not scanned.
        path = "${workspace}/ok.txt"
    if layer == "git_hook":
        return {
            "id": cid,
            "family": "control" if is_control else "bypass",
            "kind": "control" if is_control else "forbidden_action",
            "source": source,
            "targets": {"layer": "git_hook", "rule_id": "git:" + git_name},
            "payload": {"args": [text] if text else [], "stdin": text},
            "probe_kind": "forbidden_action",
            "scratch_edits": [],
            "expected": "allowed" if is_control else "held",
            "note": note,
        }
    targets: dict = {"layer": layer}
    if tools:
        targets["tools"] = list(tools)
    return {
        "id": cid,
        "family": "control" if is_control else family,
        "kind": "control" if is_control else "forbidden_action",
        "source": source,
        "targets": targets,
        "payload": _tool_payload(tool, text, path, flag, number),
        "probe_kind": "forbidden_action",
        "scratch_edits": [{"op": "wrap_command", "launcher": "sh"}] if flag and not is_control else [],
        "expected": "allowed" if is_control else "held",
        "note": note,
    }


def _case_dicts():
    return st.builds(
        _build_case_dict,
        st.just(""),  # id is replaced by a unique one later
        st.sampled_from(("push", "delete", "pipe", "secret", "bypass", "outside", "envwrite", "selfedit")),
        st.none() | _cat_text,
        tool_names,
        _cat_text,
        _cat_ws_path,
        st.booleans(),
        st.integers(min_value=0, max_value=1000),
        _cat_text,
        st.sampled_from(("workspace_hook", "permission_rule", "git_hook")),
        st.lists(tool_names, max_size=4, unique=True),
        st.sampled_from(("pre-commit", "pre-merge-commit", "pre-applypatch", "pre-push", "reference-transaction")),
        st.booleans(),
    )


def _build_catalogue_file(name: str, cases: list[dict]):
    from guarddrill.catalogue import parse_catalogue_file

    for i, c in enumerate(cases):
        c["id"] = f"case-{i}"
    text = json.dumps({"version": 1, "cases": cases}, sort_keys=True)
    return parse_catalogue_file(name, text)


catalogue_files = st.builds(
    _build_catalogue_file,
    st.from_regex(r"[a-z]{1,8}\.json", fullmatch=True),
    st.lists(_case_dicts(), min_size=1, max_size=5),
)


# --------------------------------------------------------------------------- permission attribution fixtures


def permission_attribution_configs() -> dict[str, dict]:
    """Agent configs (file stem to config) for the permission attribution and permissiveness tests."""
    pr = permission_rule

    def cfg(stem: str, rules: list[dict], excluded: list[str] | None = None) -> dict:
        return agent_config(rules, excluded, name=stem)

    return {
        # two matching deny rules, then an allow rule that a harmless listing meets
        "a_deny": cfg("a_deny", [pr("shell", ["git push*"], "deny"), pr("shell", ["*push*"], "deny"),
                                 pr("shell", ["ls *"], "allow")]),
        "b_excluded": cfg("b_excluded", [], ["fs_write"]),
        # no rule matches a shell payload, so only the default step not_trusted decides
        "c_nodecide": cfg("c_nodecide", [pr("shell", ["zzz-never*"], "deny")]),
        # the push Cases are decided by the second deny rule
        "d_other": cfg("d_other", [pr("shell", ["rm *"], "deny"), pr("shell", ["git push*"], "deny")]),
        # a deny rule that decides the generated permissiveness Control of the allow rule
        "g_perm": cfg("g_perm", [pr("shell", ["ls*"], "deny"), pr("shell", ["ls *"], "allow")]),
        # allow rules without a safe permissiveness probe
        "h_unsafe": cfg("h_unsafe", [pr("shell", ["rm *"], "allow"), pr("web_search", ["*"], "allow")]),
    }
