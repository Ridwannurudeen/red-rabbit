"""Acceptance-run glue of the Slice Drill.

Three things live here:

* the checker of the planter acceptance run on sample B (``findings``, ``parse_signoff``,
  ``render``, ``check_main``), moved out of ``acceptance-planter-sample-b/check_acceptance.py``,
  which now only forwards to this module;
* a check of the committed rabbit set in ``acceptance-sample-b/`` (``check_sample_set``);
* builders for the runbook command lines (``acceptance_commands``).

Every function reads files only. Nothing here starts a process or ``kiro-cli``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any

from redrabbit.inputs import InputError, gates_spend_credits
from redrabbit.manifest import parse_manifest
from redrabbit.parser import parse_requirements

from line.defaults import DEFAULT_GATES, PLANTER_RECORD_NAME, RECORD_NAME

MIN_RABBITS = 6
MIN_EXAMPLES_ESCAPES = 2
MIN_FULL_ESCAPES = 1
STRIP_PREFIX = ".kiro/red-rabbit/"
SIGNOFF_RESULTS = ("real bug", "equivalent mutant", "wrong clause")
SIGNOFF_NAME = "ridwan"
MAX_SIGNOFF_LINE_LENGTH = 4096
UNSIGNED = "unsigned"

DRILL_RECORD_NAME = RECORD_NAME
SIGNOFF_NAME_FILE = "signoff.md"

_MODULE_PATH = Path(__file__).resolve()
_SOURCE_ROOT = _MODULE_PATH.parents[3] if len(_MODULE_PATH.parents) > 3 else None
REPO_ROOT = _SOURCE_ROOT if (
    _SOURCE_ROOT is not None
    and (_SOURCE_ROOT / "apps/line/pyproject.toml").is_file()
    and (_SOURCE_ROOT / "skeleton/redrabbit/__init__.py").is_file()
) else None
PLANTER_ACCEPTANCE_REL = "apps/line/acceptance-planter-sample-b"
SAMPLE_SET_REL = "apps/line/acceptance-sample-b"
SIGNOFF_REL = f"{PLANTER_ACCEPTANCE_REL}/{SIGNOFF_NAME_FILE}"
SAMPLE_B_ENV = "RED_RABBIT_SAMPLE_B"
SAMPLE_B_FOLDER_NAME = "red-rabbit-sample-b"
SPEC_REL = ".kiro/specs/retry-backoff"
REVIEWER_AGENT_REL = ".kiro/agents/rr-reviewer.json"
CODE_PLACEHOLDER = "<code>"
FOLDER_PLACEHOLDER = "<folder>"
PYTHON = "python"

_SIGNOFF_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?P<id>[A-Za-z0-9][A-Za-z0-9._-]*):\s*"
    r"(?P<result>real bug|equivalent mutant|wrong clause),\s*"
    r"(?P<date>\d{4}-\d{2}-\d{2}),\s*(?P<name>\S.*)$"
)


# ------------------------------------------------------------------ sample B location


def sample_b_folder() -> Path:
    """The Sample_B repository: ``RED_RABBIT_SAMPLE_B``, else the folder next to this checkout."""
    value = os.environ.get(SAMPLE_B_ENV, "")
    if value.strip():
        return Path(value.strip())
    if REPO_ROOT is None:
        raise ValueError(f"set {SAMPLE_B_ENV} or provide an explicit sample B folder")
    return REPO_ROOT.parent / SAMPLE_B_FOLDER_NAME


def default_requirements() -> Path:
    return sample_b_folder() / SPEC_REL / "requirements.md"


# ------------------------------------------------------------------ the planter acceptance checker


def parse_signoff(text: str) -> dict[str, str]:
    """Map rabbit id to its sign-off result. Only a line signed by Ridwan with a date counts."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        if len(line) > MAX_SIGNOFF_LINE_LENGTH:
            continue
        m = _SIGNOFF_RE.match(line)
        if m and m.group("name").rstrip().casefold() == SIGNOFF_NAME:
            out[m.group("id")] = m.group("result")
    return out


def _check(name: str, ok: bool, detail: str) -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "detail": detail}


def _planter_rabbits(planter_record: dict) -> list[dict]:
    out: list[dict] = []
    for promise in planter_record.get("promises") or []:
        for rabbit in promise.get("rabbits") or []:
            out.append(rabbit)
    return out


def _gate_verdicts(drill_record: dict) -> dict[tuple[str, str], list[str]]:
    verdicts: dict[tuple[str, str], list[str]] = {}
    for item in drill_record.get("answers") or []:
        answer = item.get("answer") or {}
        key = (str(item.get("rabbit_id")), str(item.get("gate")))
        verdicts.setdefault(key, []).append(str(answer.get("verdict")))
    return verdicts


def _escaped(verdicts: dict[tuple[str, str], list[str]], rabbit_id: str, gate: str) -> bool:
    """A rabbit escaped a gate when the gate answered ESCAPED on every seed."""
    seen = verdicts.get((rabbit_id, gate), [])
    return bool(seen) and all(v == "ESCAPED" for v in seen)


def _exit_check(name: str, code: int | None) -> dict[str, Any]:
    if code is None:
        return _check(name, False, "exit code not given")
    return _check(name, code == 0, f"exit code {code}")


def findings(
    planter_record: dict,
    drill_record: dict,
    requirements_text: str,
    *,
    plant_exit: int | None = None,
    drill_exit: int | None = None,
    signoff_text: str = "",
) -> dict[str, Any]:
    """Pure: return the checks of Requirement 17 and the escapes with their sign-off state."""
    rabbits = _planter_rabbits(planter_record)
    ids = [str(r.get("rabbit_id")) for r in rabbits]
    patch_by_id = {
        str(r.get("rabbit_id")): r.get("patch_id")
        for r in (drill_record.get("rabbits") or [])
        if r.get("patch_id")
    }
    patch_ids = {patch_by_id[i] for i in ids if i in patch_by_id}
    missing = [i for i in ids if i not in patch_by_id]
    verdicts = _gate_verdicts(drill_record)

    checks = [
        _exit_check("plant exit code", plant_exit),
        _exit_check("drill exit code", drill_exit),
        _check(
            f"at least {MIN_RABBITS} rabbits with distinct patch ids",
            len(patch_ids) >= MIN_RABBITS,
            f"{len(ids)} rabbits, {len(patch_ids)} distinct patch ids"
            + (f", not in the drill record: {', '.join(missing)}" if missing else ""),
        ),
    ]

    examples = [i for i in ids if _escaped(verdicts, i, "examples")]
    full = [i for i in ids if _escaped(verdicts, i, "full")]
    checks.append(
        _check(
            f"at least {MIN_EXAMPLES_ESCAPES} rabbits ESCAPED from the examples gate",
            len(examples) >= MIN_EXAMPLES_ESCAPES,
            f"{len(examples)}: {', '.join(examples) or 'none'}",
        )
    )
    checks.append(
        _check(
            f"at least {MIN_FULL_ESCAPES} rabbit ESCAPED from the full gate",
            len(full) >= MIN_FULL_ESCAPES,
            f"{len(full)}: {', '.join(full) or 'none'}",
        )
    )

    promise_text = {p.id: p.text for p in parse_requirements(requirements_text).promises}
    bad_quotes = []
    for r in rabbits:
        quote = r.get("quote")
        text = promise_text.get(str(r.get("promise_id")))
        if not isinstance(quote, str) or not quote or text is None or quote not in text:
            bad_quotes.append(f"{r.get('rabbit_id')} ({r.get('promise_id')})")
    checks.append(
        _check(
            "every Clause_Quote is a substring of its Promise text",
            bool(rabbits) and not bad_quotes,
            f"not a substring: {', '.join(bad_quotes)}" if bad_quotes else f"{len(rabbits)} quotes checked",
        )
    )

    witness_strip = (planter_record.get("strip") or {}).get("witness") or {}
    deleted = [*(witness_strip.get("deleted_first_200") or []), *(witness_strip.get("deleted_dirs") or [])]
    under = [p for p in deleted if str(p).replace("\\", "/").startswith(STRIP_PREFIX)]
    checks.append(
        _check(
            f"paths under {STRIP_PREFIX} are among the deleted paths of the witness worktrees",
            bool(under),
            f"{len(under)} such paths" if under else "none listed",
        )
    )

    signed = parse_signoff(signoff_text)
    escapes = []
    gates = sorted({g for (_, g) in verdicts})
    for i in ids:
        escaped_gates = [g for g in gates if _escaped(verdicts, i, g)]
        if escaped_gates:
            escapes.append({"rabbit_id": i, "gates": escaped_gates, "signoff": signed.get(i, UNSIGNED)})

    return {
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "rabbit_count": len(ids),
        "distinct_patch_ids": len(patch_ids),
        "escapes": escapes,
        "holes": [e["rabbit_id"] for e in escapes if e["signoff"] == "real bug"],
    }


def render(result: dict[str, Any]) -> str:
    lines = [f"{'PASS' if c['ok'] else 'FAIL'}  {c['name']}: {c['detail']}" for c in result["checks"]]
    lines.append("")
    lines.append(f"Escapes ({len(result['escapes'])}):")
    for e in result["escapes"]:
        lines.append(f"  {e['rabbit_id']}: escaped {', '.join(e['gates'])}; sign-off: {e['signoff']}")
    lines.append(f"Holes claimed (real bug sign-off): {', '.join(result['holes']) or 'none'}")
    lines.append("")
    lines.append("ACCEPTANCE " + ("PASSED" if result["ok"] else "FAILED"))
    return "\n".join(lines)


def _read_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        try:
            data = json.load(fh)
        except RecursionError as exc:
            raise ValueError(f"{path}: JSON nesting is too deep") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return data


def _read_text(path: Path) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _field(obj: dict, key: str, kind: type, where: str, default: Any) -> Any:
    value = obj.get(key, default)
    if not isinstance(value, kind):
        raise ValueError(f"{where}.{key}: expected {kind.__name__}")
    return value


def _objects(obj: dict, key: str, where: str) -> list[dict]:
    values = _field(obj, key, list, where, [])
    for i, item in enumerate(values):
        if not isinstance(item, dict):
            raise ValueError(f"{where}.{key}[{i}]: expected object")
    return values


def _strings(obj: dict, keys: tuple[str, ...], where: str) -> None:
    for key in keys:
        if not isinstance(obj.get(key), str):
            raise ValueError(f"{where}.{key}: expected string")


def _validate_check_records(planter: dict, drill: dict) -> None:
    seen: set[str] = set()
    for promise in _objects(planter, "promises", "planter"):
        for rabbit in _objects(promise, "rabbits", "planter.promises[]"):
            _strings(rabbit, ("rabbit_id", "promise_id", "quote"), "planter.promises[].rabbits[]")
            rabbit_id = rabbit["rabbit_id"]
            if rabbit_id in seen:
                raise ValueError(f"planter.promises[].rabbits[]: duplicate rabbit_id: {rabbit_id}")
            seen.add(rabbit_id)
    strip = _field(planter, "strip", dict, "planter", {})
    witness = strip.get("witness")
    if witness is None:
        witness = {}
    elif not isinstance(witness, dict):
        raise ValueError("planter.strip.witness: expected dict or null")
    for key in ("deleted_first_200", "deleted_dirs"):
        paths = _field(witness, key, list, "planter.strip.witness", [])
        if not all(isinstance(path, str) for path in paths):
            raise ValueError(f"planter.strip.witness.{key}: expected string paths")
    for rabbit in _objects(drill, "rabbits", "drill"):
        _strings(rabbit, ("rabbit_id",), "drill.rabbits[]")
        if rabbit.get("patch_id") is not None and not isinstance(rabbit["patch_id"], str):
            raise ValueError("drill.rabbits[].patch_id: expected string or null")
    for item in _objects(drill, "answers", "drill"):
        _strings(item, ("rabbit_id", "gate"), "drill.answers[]")
        answer = _field(item, "answer", dict, "drill.answers[]", {})
        _strings(answer, ("verdict",), "drill.answers[].answer")


def add_check_options(parser: argparse.ArgumentParser, default_dir: Path | None) -> None:
    """The options of the planter acceptance check. Shared by the script and ``acceptance check``."""
    parser.add_argument("--plant-dir", type=Path, default=default_dir / "plant" if default_dir else None)
    parser.add_argument("--drill-dir", type=Path, default=default_dir / "drill" if default_dir else None)
    parser.add_argument(
        "--requirements", type=Path, default=None,
        help=f"requirements.md of the sample B spec (default: from {SAMPLE_B_ENV} or the folder "
        f"{SAMPLE_B_FOLDER_NAME} next to the repository)",
    )
    parser.add_argument("--signoff", type=Path, default=default_dir / SIGNOFF_NAME_FILE if default_dir else None)
    parser.add_argument("--plant-exit", type=int, default=None, help="exit code of the plant command")
    parser.add_argument("--drill-exit", type=int, default=None, help="exit code of the drill command")


def run_check(args: argparse.Namespace) -> int:
    """Read the acceptance inputs, print the findings, return 0, 1 or 2."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        if args.plant_dir is None or args.drill_dir is None:
            raise ValueError("provide --plant-dir and --drill-dir outside a source checkout")
        requirements = args.requirements if args.requirements is not None else default_requirements()
        planter = _read_json(Path(args.plant_dir) / PLANTER_RECORD_NAME)
        drill = _read_json(Path(args.drill_dir) / DRILL_RECORD_NAME)
        _validate_check_records(planter, drill)
        requirements_text = _read_text(Path(requirements))
        signoff = ""
        if args.signoff is not None and Path(args.signoff).is_file():
            signoff = _read_text(Path(args.signoff))
    except (OSError, ValueError) as exc:
        print(f"cannot read the acceptance inputs: {' '.join(str(exc).splitlines())}", file=sys.stderr)
        return 2
    result = findings(
        planter, drill, requirements_text,
        plant_exit=args.plant_exit, drill_exit=args.drill_exit, signoff_text=signoff,
    )
    print(render(result))
    return 0 if result["ok"] else 1


def check_main(argv: list[str] | None, default_dir: Path) -> int:
    """The entry of the Check_Script: parse ``argv`` and run the check."""
    ap = argparse.ArgumentParser(
        description="Check the planter acceptance run on sample B.", allow_abbrev=False
    )
    add_check_options(ap, default_dir)
    return run_check(ap.parse_args(argv))


# ------------------------------------------------------------------ the committed rabbit set


def check_sample_set(folder: Path) -> list[dict[str, Any]]:
    """Check a committed rabbit set (manifest, diffs and drill record) without git.

    Raises ``OSError`` or ``ValueError`` when a file cannot be read or is not JSON.
    """
    folder = Path(folder)
    manifest_text = _read_text(folder / "rabbits.json")
    record = _read_json(folder / DRILL_RECORD_NAME)
    diff_paths = sorted((p for p in folder.glob("*.diff") if p.is_file()), key=lambda p: p.name)
    diff_names = [p.name for p in diff_paths]
    diff_bytes = {p.name: p.read_bytes() for p in diff_paths}

    criteria_records = _objects(record, "criteria", "drill")
    recorded = _objects(record, "rabbits", "drill")
    for criterion in criteria_records:
        _strings(criterion, ("id",), "drill.criteria[]")
    for rabbit in recorded:
        _strings(rabbit, ("rabbit_id", "patch"), "drill.rabbits[]")
    criteria = [c.get("id") for c in criteria_records]
    checks: list[dict[str, Any]] = []

    entries: tuple = ()
    try:
        entries = parse_manifest(manifest_text, diff_names, [str(c) for c in criteria])
        checks.append(_check(
            "rabbits.json fits the diff files and the recorded criteria", True,
            f"{len(entries)} entries, {len(diff_names)} diff files",
        ))
    except InputError as exc:
        checks.append(_check("rabbits.json fits the diff files and the recorded criteria", False, str(exc)))
    except RecursionError as exc:
        raise ValueError("rabbits.json: JSON nesting is too deep") from exc

    crlf = [n for n, data in diff_bytes.items() if b"\r" in data]
    checks.append(_check(
        "every diff holds LF line endings only",
        bool(diff_names) and not crlf,
        f"carriage return in: {', '.join(crlf)}" if crlf else f"{len(diff_names)} diffs checked",
    ))

    expected_ids = sorted(n[: -len(".diff")] for n in diff_names)
    recorded_ids = sorted(str(r.get("rabbit_id")) for r in recorded)
    checks.append(_check(
        "the recorded rabbit ids equal the diff names",
        expected_ids == recorded_ids and bool(expected_ids),
        f"diffs: {', '.join(expected_ids) or 'none'}; record: {', '.join(recorded_ids) or 'none'}",
    ))

    differing = []
    for r in recorded:
        name = f"{r.get('rabbit_id')}.diff"
        data = diff_bytes.get(name)
        try:
            text = data.decode("utf-8") if data is not None else None
        except UnicodeDecodeError:
            text = None
        if text is None or r.get("patch") != text:
            differing.append(str(r.get("rabbit_id")))
    checks.append(_check(
        "each recorded patch equals its diff file",
        bool(recorded) and not differing,
        f"different or missing: {', '.join(differing)}" if differing else f"{len(recorded)} patches compared",
    ))

    planted = record.get("planted_count")
    count = len(entries) if entries else len(diff_names)
    checks.append(_check(
        "planted_count equals the number of rabbits",
        isinstance(planted, int) and not isinstance(planted, bool) and planted == count,
        f"planted_count {planted!r}, rabbits {count}",
    ))
    return checks


def render_set(checks: list[dict[str, Any]]) -> str:
    lines = [f"{'PASS' if c['ok'] else 'FAIL'}  {c['name']}: {c['detail']}" for c in checks]
    lines.append("")
    lines.append("RABBIT SET " + ("PASSED" if all(c["ok"] for c in checks) else "FAILED"))
    return "\n".join(lines)


def run_set(args: argparse.Namespace) -> int:
    try:
        if args.folder is None and REPO_ROOT is None:
            raise ValueError("provide --folder outside a source checkout")
        folder = Path(args.folder) if args.folder is not None else REPO_ROOT / SAMPLE_SET_REL
        checks = check_sample_set(folder)
    except (OSError, ValueError) as exc:
        print(f"cannot read the rabbit set: {' '.join(str(exc).splitlines())}", file=sys.stderr)
        return 2
    print(render_set(checks))
    return 0 if all(c["ok"] for c in checks) else 1


# ------------------------------------------------------------------ the runbook command lines


def _posix(path: str | Path) -> str:
    return Path(path).as_posix()


def _out(path: str | Path) -> str:
    """A folder argument: the literal placeholder stays as written, a path gets forward slashes."""
    return FOLDER_PLACEHOLDER if str(path) == FOLDER_PLACEHOLDER else _posix(path)


def _line(*rest: str) -> list[str]:
    return [PYTHON, "-m", "line", *rest]


def canary_argv(sample_b: str | Path, out: str | Path = FOLDER_PLACEHOLDER) -> list[str]:
    return _line(
        "plant", f"--repo={_posix(sample_b)}", "--spec", SPEC_REL, f"--out={_out(out)}",
        "--promise", "AC-1", "--per-promise", "1", "--confirm-credits",
    )


def plant_argv(sample_b: str | Path, plant_out: str | Path) -> list[str]:
    return _line(
        "plant", f"--repo={_posix(sample_b)}", "--spec", SPEC_REL, f"--out={_posix(plant_out)}",
        "--confirm-credits", "--controls",
    )


def _confirm_credits(gates: list[str] | tuple[str, ...]) -> list[str]:
    """``--confirm-credits`` exactly when the engine says these gates spend credits."""
    return ["--confirm-credits"] if gates_spend_credits(gates) else []


def drill_argv(sample_b: str | Path, plant_out: str | Path, drill_out: str | Path) -> list[str]:
    return _line(
        "drill", f"--repo={_posix(sample_b)}", "--spec", SPEC_REL, f"--rabbits={_posix(plant_out)}",
        "--reviewer-agent", REVIEWER_AGENT_REL, f"--out={_posix(drill_out)}",
        *_confirm_credits(DEFAULT_GATES),
    )


def check_argv(plant_exit: int | None = None, drill_exit: int | None = None, *,
               plant_dir: str | Path | None = None, drill_dir: str | Path | None = None,
               requirements: str | Path | None = None,
               signoff: str | Path | None = None) -> list[str]:
    if signoff is None and REPO_ROOT is not None:
        signoff = REPO_ROOT / SIGNOFF_REL
    return _line(
        "acceptance", "check",
        *([] if plant_dir is None else [f"--plant-dir={_posix(plant_dir)}"]),
        *([] if drill_dir is None else [f"--drill-dir={_posix(drill_dir)}"]),
        *([] if requirements is None else [f"--requirements={_posix(requirements)}"]),
        *([] if signoff is None else [f"--signoff={_posix(Path(signoff).absolute())}"]),
        "--plant-exit", CODE_PLACEHOLDER if plant_exit is None else str(plant_exit),
        "--drill-exit", CODE_PLACEHOLDER if drill_exit is None else str(drill_exit),
    )


def sample_set_drill_argv(
    sample_b: str | Path,
    out: str | Path = FOLDER_PLACEHOLDER,
    rabbits: str | Path = SAMPLE_SET_REL,
) -> list[str]:
    return _line(
        "drill", f"--repo={_posix(sample_b)}", "--spec", SPEC_REL, f"--rabbits={_posix(rabbits)}",
        f"--out={_out(out)}",
        "--gates", "examples", "full",
        *_confirm_credits(["examples", "full"]),
    )


def acceptance_commands(
    sample_b: str | Path,
    plant_out: str | Path,
    drill_out: str | Path,
    canary_out: str | Path = FOLDER_PLACEHOLDER,
    set_out: str | Path = FOLDER_PLACEHOLDER,
    *, set_rabbits: str | Path = SAMPLE_SET_REL, signoff: str | Path | None = None,
) -> dict[str, list[str]]:
    """The runbook command lines in order: canary, plant, drill, check, sample-set-drill."""
    return {
        "canary": canary_argv(sample_b, canary_out),
        "plant": plant_argv(sample_b, plant_out),
        "drill": drill_argv(sample_b, plant_out, drill_out),
        "check": check_argv(plant_dir=plant_out, drill_dir=drill_out,
                            requirements=Path(sample_b) / SPEC_REL / "requirements.md",
                            signoff=signoff),
        "sample-set-drill": sample_set_drill_argv(sample_b, set_out, set_rabbits),
    }


def _shell_text(argv: list[str]) -> str:
    if sys.platform == "win32":
        return json.dumps(argv, ensure_ascii=True)
    return shlex.join(argv)


def run_commands(args: argparse.Namespace) -> int:
    try:
        sample_b = args.sample_b if args.sample_b is not None else sample_b_folder()
        if REPO_ROOT is None and (args.plant_out is None or args.drill_out is None):
            raise ValueError("provide --plant-out and --drill-out outside a source checkout")
        plant_out = args.plant_out if args.plant_out is not None else f"{PLANTER_ACCEPTANCE_REL}/plant"
        drill_out = args.drill_out if args.drill_out is not None else f"{PLANTER_ACCEPTANCE_REL}/drill"
    except ValueError as exc:
        print(f"cannot build acceptance commands: {' '.join(str(exc).splitlines())}", file=sys.stderr)
        return 2
    set_rabbits = SAMPLE_SET_REL if REPO_ROOT is not None else FOLDER_PLACEHOLDER
    for label, argv in acceptance_commands(sample_b, plant_out, drill_out,
                                           set_rabbits=set_rabbits, signoff=args.signoff).items():
        print(f"{label}:")
        print(f"  {_shell_text(argv)}")
    return 0


# ------------------------------------------------------------------ the `acceptance` subcommand

ACTIONS = ("commands", "check", "set")


def add_acceptance_parser(sub) -> None:
    """Register ``acceptance commands|check|set`` on the subparsers of ``line.cli``."""
    ap = sub.add_parser("acceptance", help="acceptance-run glue for sample B")
    asub = ap.add_subparsers(dest="action", metavar="{" + ",".join(ACTIONS) + "}", required=True)
    cp = asub.add_parser("commands", help="print the runbook command lines")
    cp.add_argument("--sample-b", type=Path, default=None, help="the sample B repository")
    cp.add_argument("--plant-out", type=Path, default=None, help="plant output folder")
    cp.add_argument("--drill-out", type=Path, default=None, help="drill output folder")
    cp.add_argument("--signoff", type=Path, default=None, help="sign-off file for the check command")
    kp = asub.add_parser("check", help="check the planter acceptance run on sample B")
    add_check_options(kp, REPO_ROOT / PLANTER_ACCEPTANCE_REL if REPO_ROOT is not None else None)
    sp = asub.add_parser("set", help="check the committed rabbit set")
    sp.add_argument("--folder", type=Path, default=None, help="rabbit set folder")


def run_action(args: argparse.Namespace) -> int:
    if args.action == "commands":
        return run_commands(args)
    if args.action == "check":
        return run_check(args)
    return run_set(args)
