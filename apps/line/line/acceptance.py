"""Glue for the acceptance run on sample B (Requirement 9 of the line-app spec).

The module offers three groups of functions:

* the checker of the planter run (``parse_signoff``, ``findings``, ``render``, ``check_main``),
  which ``acceptance-planter-sample-b/check_acceptance.py`` forwards to;
* the check of the committed rabbit set (``check_sample_set``, ``render_set``);
* the builders of the runbook command lines (``acceptance_commands`` and its parts).

Everything here reads files and prints text. No function starts a process or ``kiro-cli``.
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

# ---------------------------------------------------------------- constants

MIN_RABBITS = 6
MIN_EXAMPLES_ESCAPES = 2
MIN_FULL_ESCAPES = 1
STRIP_PREFIX = ".kiro/red-rabbit/"
SIGNOFF_RESULTS = ("real bug", "equivalent mutant", "wrong clause")
SIGNOFF_NAME = "maintainer"
MAX_SIGNOFF_LINE_LENGTH = 4096
UNSIGNED = "unsigned"

DRILL_RECORD_NAME = RECORD_NAME
SIGNOFF_NAME_FILE = "signoff.md"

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
ACTIONS = ("commands", "check", "set")


def _find_repo_root() -> Path | None:
    """The source checkout this file lives in, or None for an installed copy."""
    parents = Path(__file__).resolve().parents
    if len(parents) <= 3:
        return None
    top = parents[3]
    markers = ("apps/line/pyproject.toml", "skeleton/redrabbit/__init__.py")
    return top if all((top / m).is_file() for m in markers) else None


REPO_ROOT = _find_repo_root()

_SIGNOFF_LINE = re.compile(
    r"^\s*(?:[-*]\s+)?"
    r"(?P<id>[A-Za-z0-9][A-Za-z0-9._-]*):\s*"
    r"(?P<result>" + "|".join(SIGNOFF_RESULTS) + r"),\s*"
    r"(?P<date>\d{4}-\d{2}-\d{2}),\s*"
    r"(?P<name>\S.*)$"
)


# ---------------------------------------------------------------- reading files


def _read_text(path: Path) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _read_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as handle:
        try:
            loaded = json.load(handle)
        except RecursionError as exc:
            raise ValueError(f"{path}: JSON nesting is too deep") from exc
    if isinstance(loaded, dict):
        return loaded
    raise ValueError(f"{path}: expected a JSON object")


def _one_line(exc: BaseException) -> str:
    return " ".join(str(exc).splitlines())


# ---------------------------------------------------------------- shape validation


def _get(obj: dict, key: str, kind: type, where: str, default: Any) -> Any:
    got = obj.get(key, default)
    if isinstance(got, kind):
        return got
    raise ValueError(f"{where}.{key}: expected {kind.__name__}")


def _get_objects(obj: dict, key: str, where: str) -> list[dict]:
    items = _get(obj, key, list, where, [])
    for position, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"{where}.{key}[{position}]: expected object")
    return items


def _need_text(obj: dict, keys: tuple[str, ...], where: str) -> None:
    wrong = next((k for k in keys if not isinstance(obj.get(k), str)), None)
    if wrong is not None:
        raise ValueError(f"{where}.{wrong}: expected string")


def _check_planter(planter: dict) -> None:
    where = "planter.promises[].rabbits[]"
    known: set[str] = set()
    for promise in _get_objects(planter, "promises", "planter"):
        for rabbit in _get_objects(promise, "rabbits", "planter.promises[]"):
            _need_text(rabbit, ("rabbit_id", "promise_id", "quote"), where)
            if rabbit["rabbit_id"] in known:
                raise ValueError(f"{where}: duplicate rabbit_id: {rabbit['rabbit_id']}")
            known.add(rabbit["rabbit_id"])
    strip = _get(planter, "strip", dict, "planter", {})
    witness = strip.get("witness")
    if witness is not None and not isinstance(witness, dict):
        raise ValueError("planter.strip.witness: expected dict or null")
    for key in ("deleted_first_200", "deleted_dirs"):
        listed = _get(witness or {}, key, list, "planter.strip.witness", [])
        if any(not isinstance(item, str) for item in listed):
            raise ValueError(f"planter.strip.witness.{key}: expected string paths")


def _check_drill(drill: dict) -> None:
    for rabbit in _get_objects(drill, "rabbits", "drill"):
        _need_text(rabbit, ("rabbit_id",), "drill.rabbits[]")
        patch_id = rabbit.get("patch_id")
        if patch_id is not None and not isinstance(patch_id, str):
            raise ValueError("drill.rabbits[].patch_id: expected string or null")
    for entry in _get_objects(drill, "answers", "drill"):
        _need_text(entry, ("rabbit_id", "gate"), "drill.answers[]")
        _need_text(_get(entry, "answer", dict, "drill.answers[]", {}), ("verdict",), "drill.answers[].answer")


def _validate_check_records(planter: dict, drill: dict) -> None:
    _check_planter(planter)
    _check_drill(drill)


# ---------------------------------------------------------------- sample B location


def sample_b_folder() -> Path:
    """The Sample_B repository: ``RED_RABBIT_SAMPLE_B`` when set, else the sibling folder."""
    chosen = os.environ.get(SAMPLE_B_ENV, "").strip()
    if chosen:
        return Path(chosen)
    if REPO_ROOT is None:
        raise ValueError(f"set {SAMPLE_B_ENV} or provide an explicit sample B folder")
    return REPO_ROOT.parent / SAMPLE_B_FOLDER_NAME


def default_requirements() -> Path:
    return sample_b_folder() / SPEC_REL / "requirements.md"


# ---------------------------------------------------------------- sign-off and findings


def parse_signoff(text: str) -> dict[str, str]:
    """Rabbit id to result, for the lines the Maintainer signed with a date."""
    signed: dict[str, str] = {}
    short_enough = (ln for ln in text.splitlines() if len(ln) <= MAX_SIGNOFF_LINE_LENGTH)
    for hit in filter(None, map(_SIGNOFF_LINE.match, short_enough)):
        if hit["name"].rstrip().casefold() == SIGNOFF_NAME:
            signed[hit["id"]] = hit["result"]
    return signed


def _check(name: str, ok: bool, detail: str) -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "detail": detail}


def _exit_check(name: str, code: int | None) -> dict[str, Any]:
    if code is None:
        return _check(name, False, "exit code not given")
    return _check(name, code == 0, f"exit code {code}")


def _verdicts_by_pair(drill_record: dict) -> dict[tuple[str, str], list[str]]:
    table: dict[tuple[str, str], list[str]] = {}
    for entry in drill_record.get("answers") or []:
        pair = (str(entry.get("rabbit_id")), str(entry.get("gate")))
        table.setdefault(pair, []).append(str((entry.get("answer") or {}).get("verdict")))
    return table


def _escaped(table: dict[tuple[str, str], list[str]], rabbit_id: str, gate: str) -> bool:
    """True when the gate has at least one verdict for the rabbit and all of them are ESCAPED."""
    got = table.get((rabbit_id, gate)) or []
    return len(got) > 0 and set(got) == {"ESCAPED"}


def _list_phrase(ids: list[str]) -> str:
    return f"{len(ids)}: {', '.join(ids) or 'none'}"


def findings(
    planter_record: dict,
    drill_record: dict,
    requirements_text: str,
    *,
    plant_exit: int | None = None,
    drill_exit: int | None = None,
    signoff_text: str = "",
) -> dict[str, Any]:
    """Pure: the Requirement 17 checks, the escapes and their sign-off state."""
    planted = [
        rabbit
        for promise in (planter_record.get("promises") or [])
        for rabbit in (promise.get("rabbits") or [])
    ]
    ids = [str(rabbit.get("rabbit_id")) for rabbit in planted]

    patch_of: dict[str, Any] = {}
    for entry in drill_record.get("rabbits") or []:
        if entry.get("patch_id"):
            patch_of[str(entry.get("rabbit_id"))] = entry.get("patch_id")
    distinct = {patch_of[i] for i in ids if i in patch_of}
    absent = [i for i in ids if i not in patch_of]
    table = _verdicts_by_pair(drill_record)

    patch_detail = f"{len(ids)} rabbits, {len(distinct)} distinct patch ids"
    if absent:
        patch_detail += f", not in the drill record: {', '.join(absent)}"
    through_examples = [i for i in ids if _escaped(table, i, "examples")]
    through_full = [i for i in ids if _escaped(table, i, "full")]

    texts = {p.id: p.text for p in parse_requirements(requirements_text).promises}
    unquoted = []
    for rabbit in planted:
        quote = rabbit.get("quote")
        source = texts.get(str(rabbit.get("promise_id")))
        valid = isinstance(quote, str) and quote != "" and source is not None and quote in source
        if not valid:
            unquoted.append(f"{rabbit.get('rabbit_id')} ({rabbit.get('promise_id')})")

    witness = (planter_record.get("strip") or {}).get("witness") or {}
    removed = [*(witness.get("deleted_first_200") or []), *(witness.get("deleted_dirs") or [])]
    inside = [p for p in removed if str(p).replace("\\", "/").startswith(STRIP_PREFIX)]

    checks = [
        _exit_check("plant exit code", plant_exit),
        _exit_check("drill exit code", drill_exit),
        _check(f"at least {MIN_RABBITS} rabbits with distinct patch ids",
               len(distinct) >= MIN_RABBITS, patch_detail),
        _check(f"at least {MIN_EXAMPLES_ESCAPES} rabbits ESCAPED from the examples gate",
               len(through_examples) >= MIN_EXAMPLES_ESCAPES, _list_phrase(through_examples)),
        _check(f"at least {MIN_FULL_ESCAPES} rabbit ESCAPED from the full gate",
               len(through_full) >= MIN_FULL_ESCAPES, _list_phrase(through_full)),
        _check("every Clause_Quote is a substring of its Promise text",
               bool(planted) and not unquoted,
               f"not a substring: {', '.join(unquoted)}" if unquoted
               else f"{len(planted)} quotes checked"),
        _check(f"paths under {STRIP_PREFIX} are among the deleted paths of the witness worktrees",
               bool(inside), f"{len(inside)} such paths" if inside else "none listed"),
    ]

    signed = parse_signoff(signoff_text)
    gates = sorted({gate for _, gate in table})
    escapes = []
    for rabbit_id in ids:
        got_through = [g for g in gates if _escaped(table, rabbit_id, g)]
        if got_through:
            escapes.append({"rabbit_id": rabbit_id, "gates": got_through,
                            "signoff": signed.get(rabbit_id, UNSIGNED)})
    return {
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "rabbit_count": len(ids),
        "distinct_patch_ids": len(distinct),
        "escapes": escapes,
        "holes": [e["rabbit_id"] for e in escapes if e["signoff"] == "real bug"],
    }


def _verdict_line(check: dict[str, Any]) -> str:
    return f"{'PASS' if check['ok'] else 'FAIL'}  {check['name']}: {check['detail']}"


def render(result: dict[str, Any]) -> str:
    out = [_verdict_line(c) for c in result["checks"]]
    out += ["", f"Escapes ({len(result['escapes'])}):"]
    out += [f"  {e['rabbit_id']}: escaped {', '.join(e['gates'])}; sign-off: {e['signoff']}"
            for e in result["escapes"]]
    out.append(f"Holes claimed (real bug sign-off): {', '.join(result['holes']) or 'none'}")
    out += ["", "ACCEPTANCE " + ("PASSED" if result["ok"] else "FAILED")]
    return "\n".join(out)


# ---------------------------------------------------------------- the check action


def add_check_options(parser: argparse.ArgumentParser, default_dir: Path | None) -> None:
    """Options of the planter check, shared by the script and ``acceptance check``."""
    def under(name: str) -> Path | None:
        return None if default_dir is None else default_dir / name

    parser.add_argument("--plant-dir", type=Path, default=under("plant"))
    parser.add_argument("--drill-dir", type=Path, default=under("drill"))
    parser.add_argument(
        "--requirements", type=Path, default=None,
        help=f"requirements.md of the sample B spec (default: from {SAMPLE_B_ENV} or the folder "
        f"{SAMPLE_B_FOLDER_NAME} next to the repository)",
    )
    parser.add_argument("--signoff", type=Path, default=under(SIGNOFF_NAME_FILE))
    parser.add_argument("--plant-exit", type=int, default=None, help="exit code of the plant command")
    parser.add_argument("--drill-exit", type=int, default=None, help="exit code of the drill command")


def _load_check_inputs(args: argparse.Namespace) -> tuple[dict, dict, str, str]:
    if args.plant_dir is None or args.drill_dir is None:
        raise ValueError("provide --plant-dir and --drill-dir outside a source checkout")
    req_path = default_requirements() if args.requirements is None else args.requirements
    planter = _read_json(Path(args.plant_dir) / PLANTER_RECORD_NAME)
    drill = _read_json(Path(args.drill_dir) / DRILL_RECORD_NAME)
    _validate_check_records(planter, drill)
    requirements = _read_text(Path(req_path))
    signoff = ""
    if args.signoff is not None and Path(args.signoff).is_file():
        signoff = _read_text(Path(args.signoff))
    return planter, drill, requirements, signoff


def run_check(args: argparse.Namespace) -> int:
    """Print the findings of the planter run. Exit 0 pass, 1 fail, 2 unreadable input."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        planter, drill, requirements, signoff = _load_check_inputs(args)
    except (OSError, ValueError) as exc:
        print(f"cannot read the acceptance inputs: {_one_line(exc)}", file=sys.stderr)
        return 2
    verdict = findings(planter, drill, requirements, plant_exit=args.plant_exit,
                       drill_exit=args.drill_exit, signoff_text=signoff)
    print(render(verdict))
    return 0 if verdict["ok"] else 1


def check_main(argv: list[str] | None, default_dir: Path) -> int:
    """Entry of the Check_Script."""
    parser = argparse.ArgumentParser(
        description="Check the planter acceptance run on sample B.", allow_abbrev=False
    )
    add_check_options(parser, default_dir)
    return run_check(parser.parse_args(argv))


# ---------------------------------------------------------------- the set action


def check_sample_set(folder: Path) -> list[dict[str, Any]]:
    """Check a committed rabbit set without git. ``OSError`` or ``ValueError`` on unreadable files."""
    folder = Path(folder)
    manifest_text = _read_text(folder / "rabbits.json")
    record = _read_json(folder / DRILL_RECORD_NAME)
    diffs = {
        p.name: p.read_bytes()
        for p in sorted((q for q in folder.glob("*.diff") if q.is_file()), key=lambda q: q.name)
    }
    diff_names = list(diffs)

    criteria = _get_objects(record, "criteria", "drill")
    recorded = _get_objects(record, "rabbits", "drill")
    for criterion in criteria:
        _need_text(criterion, ("id",), "drill.criteria[]")
    for rabbit in recorded:
        _need_text(rabbit, ("rabbit_id", "patch"), "drill.rabbits[]")

    fits = "rabbits.json fits the diff files and the recorded criteria"
    entries: tuple = ()
    try:
        entries = parse_manifest(manifest_text, diff_names, [str(c.get("id")) for c in criteria])
        first = _check(fits, True, f"{len(entries)} entries, {len(diff_names)} diff files")
    except InputError as exc:
        first = _check(fits, False, str(exc))

    with_cr = [name for name, raw in diffs.items() if b"\r" in raw]
    stems = sorted(name.removesuffix(".diff") for name in diff_names)
    listed = sorted(str(r.get("rabbit_id")) for r in recorded)

    def differs(rabbit: dict) -> bool:
        raw = diffs.get(f"{rabbit.get('rabbit_id')}.diff")
        if raw is None:
            return True
        try:
            return rabbit.get("patch") != raw.decode("utf-8")
        except UnicodeDecodeError:
            return True

    unequal = [str(r.get("rabbit_id")) for r in recorded if differs(r)]
    planted = record.get("planted_count")
    expected = len(entries) if entries else len(diff_names)

    return [
        first,
        _check("every diff holds LF line endings only", bool(diff_names) and not with_cr,
               f"carriage return in: {', '.join(with_cr)}" if with_cr
               else f"{len(diff_names)} diffs checked"),
        _check("the recorded rabbit ids equal the diff names", bool(stems) and stems == listed,
               f"diffs: {', '.join(stems) or 'none'}; record: {', '.join(listed) or 'none'}"),
        _check("each recorded patch equals its diff file", bool(recorded) and not unequal,
               f"different or missing: {', '.join(unequal)}" if unequal
               else f"{len(recorded)} patches compared"),
        _check("planted_count equals the number of rabbits",
               isinstance(planted, int) and not isinstance(planted, bool) and planted == expected,
               f"planted_count {planted!r}, rabbits {expected}"),
    ]


def render_set(checks: list[dict[str, Any]]) -> str:
    closing = "RABBIT SET " + ("PASSED" if all(c["ok"] for c in checks) else "FAILED")
    return "\n".join([*map(_verdict_line, checks), "", closing])


def run_set(args: argparse.Namespace) -> int:
    try:
        if args.folder is not None:
            folder = Path(args.folder)
        elif REPO_ROOT is not None:
            folder = REPO_ROOT / SAMPLE_SET_REL
        else:
            raise ValueError("provide --folder outside a source checkout")
        checks = check_sample_set(folder)
    except (OSError, ValueError) as exc:
        print(f"cannot read the rabbit set: {_one_line(exc)}", file=sys.stderr)
        return 2
    print(render_set(checks))
    return int(not all(c["ok"] for c in checks))


# ---------------------------------------------------------------- command builders


def _posix(path: str | Path) -> str:
    return Path(path).as_posix()


def _folder_arg(path: str | Path) -> str:
    return str(path) if str(path) == FOLDER_PLACEHOLDER else _posix(path)


def _line(*words: str) -> list[str]:
    return [PYTHON, "-m", "line", *words]


def _credit_flag(gates: list[str] | tuple[str, ...]) -> list[str]:
    return ["--confirm-credits"] if gates_spend_credits(gates) else []


def canary_argv(sample_b: str | Path, out: str | Path = FOLDER_PLACEHOLDER) -> list[str]:
    return _line("plant", f"--repo={_posix(sample_b)}", "--spec", SPEC_REL,
                 f"--out={_folder_arg(out)}", "--promise", "AC-1", "--per-promise", "1",
                 "--confirm-credits")


def plant_argv(sample_b: str | Path, plant_out: str | Path) -> list[str]:
    return _line("plant", f"--repo={_posix(sample_b)}", "--spec", SPEC_REL,
                 f"--out={_posix(plant_out)}", "--confirm-credits", "--controls")


def drill_argv(sample_b: str | Path, plant_out: str | Path, drill_out: str | Path) -> list[str]:
    return _line("drill", f"--repo={_posix(sample_b)}", "--spec", SPEC_REL,
                 f"--rabbits={_posix(plant_out)}", "--reviewer-agent", REVIEWER_AGENT_REL,
                 f"--out={_posix(drill_out)}", *_credit_flag(DEFAULT_GATES))


def check_argv(plant_exit: int | None = None, drill_exit: int | None = None, *,
               plant_dir: str | Path | None = None, drill_dir: str | Path | None = None,
               requirements: str | Path | None = None,
               signoff: str | Path | None = None) -> list[str]:
    if signoff is None and REPO_ROOT is not None:
        signoff = REPO_ROOT / SIGNOFF_REL
    given = {
        "--plant-dir": plant_dir,
        "--drill-dir": drill_dir,
        "--requirements": requirements,
        "--signoff": None if signoff is None else Path(signoff).absolute(),
    }
    options = [f"{flag}={_posix(value)}" for flag, value in given.items() if value is not None]
    codes = [("--plant-exit", plant_exit), ("--drill-exit", drill_exit)]
    tail = [word for flag, code in codes
            for word in (flag, CODE_PLACEHOLDER if code is None else str(code))]
    return _line("acceptance", "check", *options, *tail)


def sample_set_drill_argv(sample_b: str | Path, out: str | Path = FOLDER_PLACEHOLDER,
                          rabbits: str | Path = SAMPLE_SET_REL) -> list[str]:
    named = ["examples", "full"]
    return _line("drill", f"--repo={_posix(sample_b)}", "--spec", SPEC_REL,
                 f"--rabbits={_posix(rabbits)}", f"--out={_folder_arg(out)}",
                 "--gates", *named, *_credit_flag(named))


def acceptance_commands(
    sample_b: str | Path,
    plant_out: str | Path,
    drill_out: str | Path,
    canary_out: str | Path = FOLDER_PLACEHOLDER,
    set_out: str | Path = FOLDER_PLACEHOLDER,
    *, set_rabbits: str | Path = SAMPLE_SET_REL, signoff: str | Path | None = None,
) -> dict[str, list[str]]:
    """The runbook command lines, in order: canary, plant, drill, check, sample-set-drill."""
    requirements = Path(sample_b) / SPEC_REL / "requirements.md"
    plan = {
        "canary": canary_argv(sample_b, canary_out),
        "plant": plant_argv(sample_b, plant_out),
        "drill": drill_argv(sample_b, plant_out, drill_out),
    }
    plan["check"] = check_argv(plant_dir=plant_out, drill_dir=drill_out,
                            requirements=requirements, signoff=signoff)
    plan["sample-set-drill"] = sample_set_drill_argv(sample_b, set_out, set_rabbits)
    return plan


def _shell_text(argv: list[str]) -> str:
    return json.dumps(argv, ensure_ascii=True) if sys.platform == "win32" else shlex.join(argv)


def run_commands(args: argparse.Namespace) -> int:
    try:
        sample_b = sample_b_folder() if args.sample_b is None else args.sample_b
        if REPO_ROOT is None and None in (args.plant_out, args.drill_out):
            raise ValueError("provide --plant-out and --drill-out outside a source checkout")
    except ValueError as exc:
        print(f"cannot build acceptance commands: {_one_line(exc)}", file=sys.stderr)
        return 2
    default_base = PLANTER_ACCEPTANCE_REL
    plant_out = f"{default_base}/plant" if args.plant_out is None else args.plant_out
    drill_out = f"{default_base}/drill" if args.drill_out is None else args.drill_out
    rabbits = FOLDER_PLACEHOLDER if REPO_ROOT is None else SAMPLE_SET_REL
    lines = acceptance_commands(sample_b, plant_out, drill_out,
                                set_rabbits=rabbits, signoff=args.signoff)
    print("\n".join(f"{label}:\n  {_shell_text(argv)}" for label, argv in lines.items()))
    return 0


# ---------------------------------------------------------------- the acceptance subcommand


def add_acceptance_parser(sub) -> None:
    """Register ``acceptance commands|check|set`` on the subparsers of ``line.cli``."""
    top = sub.add_parser("acceptance", help="acceptance-run glue for sample B")
    actions = top.add_subparsers(dest="action", metavar="{" + ",".join(ACTIONS) + "}", required=True)

    commands = actions.add_parser("commands", help="print the runbook command lines")
    for flag, help_text in (("--sample-b", "the sample B repository"),
                            ("--plant-out", "plant output folder"),
                            ("--drill-out", "drill output folder"),
                            ("--signoff", "sign-off file for the check command")):
        commands.add_argument(flag, type=Path, default=None, help=help_text)

    check = actions.add_parser("check", help="check the planter acceptance run on sample B")
    add_check_options(check, None if REPO_ROOT is None else REPO_ROOT / PLANTER_ACCEPTANCE_REL)

    rabbit_set = actions.add_parser("set", help="check the committed rabbit set")
    rabbit_set.add_argument("--folder", type=Path, default=None, help="rabbit set folder")


def run_action(args: argparse.Namespace) -> int:
    handlers = {"commands": run_commands, "check": run_check, "set": run_set}
    return handlers.get(args.action, run_set)(args)
