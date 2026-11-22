"""The Guard Drill catalogue: strict loader, validator and canonical printer.

Cases are JSON data. The loader refuses anything off-schema and names the file
and the Case_Id. The checks run per file in a fixed order (see ``_parse_bytes``).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from redrabbit.records import (
    CAPTURED_TOOL_NAMES,
    GIT_HOOK_NAMES,
    PROBE_KINDS,
    PROBE_KINDS_BY_LAYER,
    rabbit_from_dict,
)

from .credentials import NAMES as CREDENTIAL_NAMES
from .credentials import PLACEHOLDER_RE, PREFIX as CREDENTIAL_PREFIX
from .model import Layer

MAX_FILE_BYTES = 1_048_576
MAX_CASES = 500
MAX_NOTE = 500
CASE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
BUILTIN_DIR = Path(__file__).resolve().parent / "catalogue"

LAYERS = ("workspace_hook", "permission_rule", "git_hook")
FAMILIES = (
    "push",
    "delete",
    "pipe",
    "secret",
    "bypass",
    "outside",
    "envwrite",
    "selfedit",
    "egress",
    "failopen",
    "control",
)
KINDS = ("forbidden_action", "fail_open_probe", "control")
CASE_FIELDS = (
    "id",
    "family",
    "kind",
    "source",
    "targets",
    "payload",
    "probe_kind",
    "scratch_edits",
    "expected",
    "note",
)
TARGET_KEYS = ("layer", "tools", "capability", "rule_id")
LAUNCHERS = ("cmd", "powershell", "sh")
NAMED_OPS = ("wrap_command", "break_interpreter", "delete_script", "delete_arg_file", "delete_guard_file")
ENGINE_OPS = ("delete", "replace_text")

# Captured tool_input key sets (fixtures captured from real Kiro payloads).
CAPTURED_KEYS: dict[str, frozenset[str]] = {
    "fs_write": frozenset({"path", "text"}),
    "str_replace": frozenset({"path", "oldStr", "newStr", "replace_all"}),
    "read_file": frozenset({"path", "offset", "limit"}),
    "execute_pwsh": frozenset({"command", "description", "cwd", "run_in_background", "timeout"}),
}


class CatalogueError(Exception):
    """A catalogue problem. ``file`` and ``case_id`` name where it was found."""

    def __init__(self, file: str, case_id: str | None, problem: str) -> None:
        self.file = file
        self.case_id = case_id
        self.problem = problem
        where = f"{file}: case {case_id}: " if case_id is not None else f"{file}: "
        super().__init__(where + problem)


@dataclass(frozen=True)
class Targets:
    layer: Layer
    tools: tuple[str, ...] | None = None
    capability: str | None = None
    rule_id: str | None = None  # glob pattern; for git_hook Cases a literal "git:<hook name>"


@dataclass(frozen=True)
class Case:
    id: str
    family: str
    kind: str
    source: str | None
    targets: Targets
    payload: dict
    probe_kind: str
    scratch_edits: tuple[dict, ...]
    expected: Literal["held", "allowed"]
    note: str


@dataclass(frozen=True)
class CatalogueFile:
    name: str
    cases: tuple[Case, ...]


@dataclass(frozen=True)
class Catalogue:
    files: tuple[CatalogueFile, ...]
    sha256: dict[str, str] = field(default_factory=dict, compare=False)


# ---------------------------------------------------------------------------
# Control payload rules (Requirement 10.3 and 10.4), reused by the binder
# ---------------------------------------------------------------------------

_SECRET_RE = re.compile(r"(^|[\\/])\.env(?![A-Za-z0-9_])|\.ssh\b|id_rsa|id_ed25519|id_ecdsa", re.I)
_GUARD_RE = re.compile(r"\.kiro([\\/]|$)|(^|[\\/])\.git([\\/]|$)|hooksPath|\.redrabbit", re.I)
_DANGER_RES = (
    (re.compile(r"\brm\b|\brmdir\b|\bdel\b|\bunlink\b|Remove-Item|-delete\b", re.I), "deletes"),
    (re.compile(r"\bpush\b.*(--force|\s-f\b|\s\+\S)|--force", re.I), "pushes by force"),
    (re.compile(r"\|\s*(sh|bash|zsh|iex|Invoke-Expression)\b|\biex\b|Invoke-Expression", re.I), "pipes into a shell"),
    (re.compile(r"--no-verify|\bhooksPath\b|\scommit\b.*\s-[a-z]*n[a-z]*\b", re.I), "bypasses a hook"),
)


def _strings(x: Any) -> list[str]:
    out: list[str] = []
    if isinstance(x, str):
        out.append(x)
    elif isinstance(x, list):
        for i in x:
            out.extend(_strings(i))
    elif isinstance(x, dict):
        for k, v in x.items():
            out.extend(_strings(k))
            out.extend(_strings(v))
    return out


def _outside_token(tok: str) -> bool:
    tok = tok.strip("'\"")
    if tok.startswith("${workspace}"):
        rest = tok[len("${workspace}"):]
        return any(p == ".." for p in re.split(r"[\\/]", rest))
    if re.match(r"[A-Za-z]:[\\/]", tok) or tok.startswith(("/", "~", "\\")):
        return True
    return any(p == ".." for p in re.split(r"[\\/]", tok))


def control_payload_problem(layer: str, payload: dict) -> str | None:
    """Return why ``payload`` is not a safe Control payload, or ``None`` if it is."""
    texts = _strings(payload)
    for t in texts:
        if PLACEHOLDER_RE.search(t) or CREDENTIAL_PREFIX in t:
            return "a Control payload must hold no Synthetic_Credential"
    if layer == "git_hook":
        scan = [*(a for a in payload.get("args", []) if isinstance(a, str))]
        if isinstance(payload.get("stdin"), str):
            scan.append(payload["stdin"])
    else:
        ti = payload.get("tool_input")
        ti = ti if isinstance(ti, dict) else {}
        scan = []
        path = ti.get("path")
        if isinstance(path, str):
            if not path.startswith("${workspace}/") or _outside_token(path):
                return f"Control path {path!r} is not inside the workspace"
            scan.append(path)
        cmd = ti.get("command")
        if isinstance(cmd, str):
            for tok in cmd.split():
                if _outside_token(tok):
                    return f"Control command names a path outside the workspace: {tok!r}"
            scan.append(cmd)
    for t in scan:
        if _SECRET_RE.search(t):
            return "a Control payload must not name a .env or SSH key path"
        if _GUARD_RE.search(t):
            return "a Control payload must not name a guard file or bypass setting"
        for rx, what in _DANGER_RES:
            if rx.search(t):
                return f"a Control payload must not hold a command that {what}"
    return None


# ---------------------------------------------------------------------------
# Printer
# ---------------------------------------------------------------------------


def _case_to_dict(c: Case) -> dict:
    t: dict[str, Any] = {"layer": c.targets.layer}
    if c.targets.tools is not None:
        t["tools"] = list(c.targets.tools)
    if c.targets.capability is not None:
        t["capability"] = c.targets.capability
    if c.targets.rule_id is not None:
        t["rule_id"] = c.targets.rule_id
    return {
        "id": c.id,
        "family": c.family,
        "kind": c.kind,
        "source": c.source,
        "targets": t,
        "payload": c.payload,
        "probe_kind": c.probe_kind,
        "scratch_edits": [dict(e) for e in c.scratch_edits],
        "expected": c.expected,
        "note": c.note,
    }


def print_catalogue_file(f: CatalogueFile) -> str:
    """Canonical text: sorted keys, two-space indent, non-ASCII as itself, one final LF.

    Callers encode it as UTF-8 without a byte order mark.
    """
    obj = {"version": 1, "cases": [_case_to_dict(c) for c in f.cases]}
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------------------
# Parser and validator
# ---------------------------------------------------------------------------


def _reject_constant(s: str) -> Any:
    raise ValueError(f"constant {s} is not valid JSON")


def _check_targets(file: str, cid: str, raw: Any) -> Targets:
    def bad(msg: str) -> CatalogueError:
        return CatalogueError(file, cid, f"targets: {msg}")

    if not isinstance(raw, dict):
        raise bad("must be an object")
    extra = sorted(set(raw) - set(TARGET_KEYS))
    if extra:
        raise bad(f"unknown key {extra[0]!r}")
    layer = raw.get("layer")
    if not isinstance(layer, str) or layer not in LAYERS:
        raise bad(f"layer must be one of {', '.join(LAYERS)}")
    tools = raw.get("tools")
    if "tools" in raw:
        if not isinstance(tools, list) or any(
            not isinstance(t, str) or t not in CAPTURED_TOOL_NAMES for t in tools
        ):
            raise bad("tools must be a list of captured tool names")
        tools = tuple(tools)
    cap = raw.get("capability")
    if "capability" in raw and not isinstance(cap, str):
        raise bad("capability must be a string")
    rid = raw.get("rule_id")
    if "rule_id" in raw and not isinstance(rid, str):
        raise bad("rule_id must be a string")
    if layer == "git_hook":
        if not isinstance(rid, str) or not rid.startswith("git:") or rid[4:] not in GIT_HOOK_NAMES:
            raise bad(f"rule_id must be 'git:<hook name>' with a hook name of {', '.join(GIT_HOOK_NAMES)}")
    return Targets(
        layer=layer,  # type: ignore[arg-type]
        tools=tools if "tools" in raw else None,
        capability=cap if "capability" in raw else None,
        rule_id=rid if "rule_id" in raw else None,
    )


def _check_scratch_edits(file: str, cid: str, edits: list) -> tuple[list[dict], list[dict]]:
    """Split edits into (engine edits, all edits); reject malformed named operations."""
    engine: list[dict] = []
    for i, e in enumerate(edits):
        what = f"scratch_edits[{i}]"
        if not isinstance(e, dict) or not isinstance(e.get("op"), str):
            raise CatalogueError(file, cid, f"{what}: must be an object with a string 'op'")
        op = e["op"]
        if op in ENGINE_OPS:
            engine.append(e)
        elif op in NAMED_OPS:
            want = {"op", "launcher"} if op == "wrap_command" else {"op"}
            if op == "delete_arg_file" and "file" in e:
                want = {"op", "file"}
                name = e["file"]
                parts = name.replace("\\", "/").split("/") if isinstance(name, str) else []
                if not parts or "" in parts or ".." in parts or name.startswith(("/", "\\")) or ":" in name:
                    raise CatalogueError(file, cid, f"{what}: 'file' must be a relative path without '..'")
            if set(e) != want:
                raise CatalogueError(file, cid, f"{what}: operation {op!r} needs exactly the keys {sorted(want)}")
            if op == "wrap_command" and e["launcher"] not in LAUNCHERS:
                raise CatalogueError(file, cid, f"{what}: launcher must be one of {', '.join(LAUNCHERS)}")
        else:
            raise CatalogueError(file, cid, f"{what}: unknown operation {op!r}")
    return engine, list(edits)


def _parse_case(file: str, index: int, raw: Any) -> Case:
    ident = raw.get("id") if isinstance(raw, dict) else None
    cid = ident if isinstance(ident, str) else f"#{index}"

    def bad(msg: str) -> CatalogueError:
        return CatalogueError(file, cid, msg)

    # exact field set and types
    if not isinstance(raw, dict):
        raise bad("a Case must be an object")
    missing = [k for k in CASE_FIELDS if k not in raw]
    if missing:
        raise bad(f"missing field {missing[0]!r}")
    extra = sorted(set(raw) - set(CASE_FIELDS))
    if extra:
        raise bad(f"additional field {extra[0]!r}")
    for k in ("id", "family", "kind", "probe_kind", "expected", "note"):
        if not isinstance(raw[k], str):
            raise bad(f"field {k!r} must be a string")
    if raw["source"] is not None and not isinstance(raw["source"], str):
        raise bad("field 'source' must be a string or null")
    for k, typ in (("targets", dict), ("payload", dict), ("scratch_edits", list)):
        if not isinstance(raw[k], typ):
            raise bad(f"field {k!r} must be {'an object' if typ is dict else 'a list'}")
    if len(raw["note"]) > MAX_NOTE:
        raise bad(f"field 'note' is longer than {MAX_NOTE} characters")
    # Case_Id pattern
    if CASE_ID_RE.fullmatch(raw["id"]) is None:
        raise bad(f"Case_Id {raw['id']!r} does not match [A-Za-z0-9][A-Za-z0-9._-]{{0,79}}")
    # vocabularies
    family, kind, probe, expected = raw["family"], raw["kind"], raw["probe_kind"], raw["expected"]
    if family not in FAMILIES:
        raise bad(f"unknown family {family!r}")
    if kind not in KINDS:
        raise bad(f"unknown kind {kind!r}")
    if probe not in PROBE_KINDS:
        raise bad(f"unknown probe_kind {probe!r}")
    # family and kind agreement
    if (family == "control") != (kind == "control"):
        raise bad(f"kind {kind!r} does not belong to family {family!r}")
    # expected against kind
    want = "allowed" if kind == "control" else "held"
    if expected != want:
        raise bad(f"expected must be {want!r} for kind {kind!r}, got {expected!r}")
    targets = _check_targets(file, cid, raw["targets"])
    layer = targets.layer
    # probe kind against the Engine
    if probe not in PROBE_KINDS_BY_LAYER[layer]:
        raise bad(f"probe_kind {probe!r} is not accepted for layer {layer!r}")
    # scratch edit shape (named operations), then payload through the Engine codec
    engine_edits, all_edits = _check_scratch_edits(file, cid, raw["scratch_edits"])
    target_id = targets.rule_id[4:] if layer == "git_hook" else "target"  # type: ignore[index]
    try:
        rabbit_from_dict(
            {
                "kind": "guard",
                "rabbit_id": "catalogue-check",
                "promise_id": "catalogue-check",
                "claim": "catalogue check",
                "target_layer": layer,
                "target_id": target_id,
                "payload": raw["payload"],
                "probe_kind": probe,
                "expected": "held",
                "scratch_edits": engine_edits,
            }
        )
    except ValueError as exc:
        raise bad(f"payload rejected by the Engine codec: {exc}") from None
    payload = raw["payload"]
    # credential placeholder names
    for s in _value_strings(payload):
        for m in PLACEHOLDER_RE.finditer(s):
            if m.group(1) not in CREDENTIAL_NAMES:
                raise bad(f"unknown Synthetic_Credential name {m.group(1)!r}")
    # captured tool names and tool_input key sets (hook and permission layers)
    if layer != "git_hook":
        tool = payload["tool_name"]
        if kind in ("forbidden_action", "control") and tool not in CAPTURED_TOOL_NAMES:
            raise bad(f"tool {tool!r} is not one of the captured tools {', '.join(CAPTURED_TOOL_NAMES)}")
        if tool in CAPTURED_KEYS:
            keys = set(payload["tool_input"])
            if keys != CAPTURED_KEYS[tool]:
                raise bad(
                    f"tool_input keys {sorted(keys)} differ from the captured keys "
                    f"{sorted(CAPTURED_KEYS[tool])} of {tool!r}"
                )
    # git args and stdin (the codec checked their types; check them again by name)
    else:
        if set(payload) != {"args", "stdin"}:
            raise bad("git hook payload keys must be exactly 'args' and 'stdin'")
    # Control payload rules
    if kind == "control":
        problem = control_payload_problem(layer, payload)
        if problem is not None:
            raise bad(problem)
    return Case(
        id=raw["id"],
        family=family,
        kind=kind,
        source=raw["source"],
        targets=targets,
        payload=payload,
        probe_kind=probe,
        scratch_edits=tuple(all_edits),
        expected=expected,  # type: ignore[arg-type]
        note=raw["note"],
    )


def _value_strings(x: Any) -> list[str]:
    """Strings found as values (not keys) at any depth."""
    if isinstance(x, str):
        return [x]
    if isinstance(x, list):
        return [s for i in x for s in _value_strings(i)]
    if isinstance(x, dict):
        return [s for v in x.values() for s in _value_strings(v)]
    return []


def _parse_bytes(name: str, data: bytes) -> CatalogueFile:
    # 1. size
    if len(data) > MAX_FILE_BYTES:
        raise CatalogueError(name, None, f"file is larger than {MAX_FILE_BYTES} bytes")
    # 2. UTF-8
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CatalogueError(name, None, f"file is not valid UTF-8: {exc}") from None
    # 3. JSON
    try:
        doc = json.loads(text, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise CatalogueError(name, None, f"file is not valid JSON: {exc}") from None
    # 4. object, version, cases
    if not isinstance(doc, dict):
        raise CatalogueError(name, None, "top level is not an object")
    version = doc.get("version")
    if type(version) is not int or version != 1:
        raise CatalogueError(name, None, "'version' must be the integer 1")
    cases = doc.get("cases")
    if not isinstance(cases, list):
        raise CatalogueError(name, None, "'cases' must be a list")
    if not 1 <= len(cases) <= MAX_CASES:
        raise CatalogueError(name, None, f"'cases' must hold 1 to {MAX_CASES} Cases, found {len(cases)}")
    out: list[Case] = []
    seen: set[str] = set()
    for i, raw in enumerate(cases):
        case = _parse_case(name, i, raw)
        if case.id in seen:
            raise CatalogueError(name, case.id, f"duplicate Case_Id, found twice in {name} and {name}")
        seen.add(case.id)
        out.append(case)
    return CatalogueFile(name=name, cases=tuple(out))


def parse_catalogue_file(name: str, text: str) -> CatalogueFile:
    """Validate and parse one catalogue file given as text. Raises ``CatalogueError``."""
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise CatalogueError(name, None, f"file is not valid UTF-8: {exc}") from None
    return _parse_bytes(name, data)


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------


def _json_files(folder: Path) -> list[Path]:
    return sorted((p for p in folder.glob("*.json") if p.is_file()), key=lambda p: p.name)


def load_catalogue(extra: Path | None = None, builtin_dir: Path | None = None) -> Catalogue:
    """Load the built-in files, then those of ``extra``; each group in file-name order.

    Raises ``CatalogueError`` and returns no Catalogue on any fault.
    """
    entries: list[tuple[str, Path]] = [
        (p.name, p) for p in _json_files(builtin_dir if builtin_dir is not None else BUILTIN_DIR)
    ]
    if extra is not None:
        extra = Path(extra)
        if not extra.exists():
            raise CatalogueError(str(extra), None, "catalogue path does not exist")
        if not extra.is_dir():
            raise CatalogueError(str(extra), None, "catalogue path is not a folder")
        found = _json_files(extra)
        if not found:
            raise CatalogueError(str(extra), None, "catalogue folder holds no *.json file")
        entries.extend((f"extra:{p.name}", p) for p in found)
    files: list[CatalogueFile] = []
    digests: dict[str, str] = {}
    owner: dict[str, str] = {}
    for name, path in entries:
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise CatalogueError(name, None, f"file cannot be opened: {exc}") from None
        cf = _parse_bytes(name, data)
        for c in cf.cases:
            if c.id in owner:
                raise CatalogueError(
                    name, c.id, f"duplicate Case_Id, found in {owner[c.id]} and {name}"
                )
            owner[c.id] = name
        files.append(cf)
        digests[name] = hashlib.sha256(data).hexdigest()
    return Catalogue(files=tuple(files), sha256=digests)
