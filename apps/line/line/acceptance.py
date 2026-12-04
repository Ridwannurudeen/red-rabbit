"""Acceptance glue for sample B, as Requirement 9 of the line-app spec describes it.

The module has three parts:

* the planter-run checker (``parse_signoff``, ``findings``, ``render``, ``check_main``), which the
  script ``acceptance-planter-sample-b/check_acceptance.py`` calls;
* the check of the committed rabbit set (``check_sample_set``, ``render_set``);
* the runbook command-line builders (``acceptance_commands`` and one builder per step).

The functions read files and print text. None of them starts a process or ``kiro-cli``.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import os
import re
import shlex
import sys
from pathlib import Path, PurePath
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

_LINE_HEAD = (PYTHON, "-m", "line")
_DIFF_SUFFIX = ".diff"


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


# ---------------------------------------------------------------- reading files and refusing


def _read_text(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8")


def _read_json(path: Path) -> dict:
    raw = _read_text(path)
    try:
        loaded = json.loads(raw)
    except RecursionError as exc:
        raise ValueError(f"{path}: JSON nesting is too deep") from exc
    if isinstance(loaded, dict):
        return loaded
    raise ValueError(f"{path}: expected a JSON object")


def _refuse(what: str, exc: BaseException) -> int:
    """Write the refusal as one standard-error line and give the exit code 2."""
    sys.stderr.write(f"cannot {what}: {' '.join(str(exc).splitlines())}\n")
    return 2


# ---------------------------------------------------------------- shape validation


def _get(obj: dict, key: str, kind: type, where: str, default: Any) -> Any:
    got = obj.get(key, default)
    if isinstance(got, kind):
        return got
    raise ValueError(f"{where}.{key}: expected {kind.__name__}")


def _get_objects(obj: dict, key: str, where: str) -> list[dict]:
    items = _get(obj, key, list, where, [])
    bad = next((n for n, item in enumerate(items) if not isinstance(item, dict)), None)
    if bad is not None:
        raise ValueError(f"{where}.{key}[{bad}]: expected object")
    return items


def _need_text(obj: dict, keys: tuple[str, ...], where: str) -> None:
    wrong = next((k for k in keys if not isinstance(obj.get(k), str)), None)
    if wrong is not None:
        raise ValueError(f"{where}.{wrong}: expected string")


def _shaped_planter_rabbits(planter: dict):
    """The planter's rabbits one at a time, each with its text fields checked first."""
    for promise in _get_objects(planter, "promises", "planter"):
        for rabbit in _get_objects(promise, "rabbits", "planter.promises[]"):
            _need_text(rabbit, ("rabbit_id", "promise_id", "quote"), "planter.promises[].rabbits[]")
            yield rabbit


def _check_planter(planter: dict) -> None:
    taken: set[str] = set()
    for rabbit in _shaped_planter_rabbits(planter):
        before = len(taken)
        taken.add(rabbit["rabbit_id"])
        if len(taken) == before:
            raise ValueError(f"planter.promises[].rabbits[]: duplicate rabbit_id: {rabbit['rabbit_id']}")
    witness = _get(planter, "strip", dict, "planter", {}).get("witness")
    if witness is not None and not isinstance(witness, dict):
        raise ValueError("planter.strip.witness: expected dict or null")
    found = {key: (witness or {}).get(key, []) for key in ("deleted_first_200", "deleted_dirs")}
    for key, items in found.items():
        if not isinstance(items, list):
            raise ValueError(f"planter.strip.witness.{key}: expected list")
        if not all(isinstance(item, str) for item in items):
            raise ValueError(f"planter.strip.witness.{key}: expected string paths")


def _patch_id_is_text(rabbit: dict) -> None:
    patch_id = rabbit.get("patch_id")
    if not (patch_id is None or isinstance(patch_id, str)):
        raise ValueError("drill.rabbits[].patch_id: expected string or null")


def _answer_has_verdict(entry: dict) -> None:
    answer = _get(entry, "answer", dict, "drill.answers[]", {})
    _need_text(answer, ("verdict",), "drill.answers[].answer")


# list key, text fields of each row, where, and the check that follows the text fields
_DRILL_ROWS = (
    ("rabbits", ("rabbit_id",), "drill.rabbits[]", _patch_id_is_text),
    ("answers", ("rabbit_id", "gate"), "drill.answers[]", _answer_has_verdict),
)


def _check_drill(drill: dict) -> None:
    for key, fields, where, after in _DRILL_ROWS:
        for row in _get_objects(drill, key, "drill"):
            _need_text(row, fields, where)
            after(row)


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


def _spec_requirements(sample_b: str | Path) -> Path:
    return Path(sample_b).joinpath(SPEC_REL, "requirements.md")


def default_requirements() -> Path:
    return _spec_requirements(sample_b_folder())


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
    return dict(name=name, ok=bool(ok), detail=detail)


def _exit_check(name: str, code: int | None) -> dict[str, Any]:
    if code is not None:
        return _check(name, code == 0, f"exit code {code}")
    return _check(name, False, "exit code not given")


def _verdicts_by_pair(drill_record: dict) -> dict[tuple[str, str], list[str]]:
    grouped: defaultdict[tuple[str, str], list[str]] = defaultdict(list)
    for e in drill_record.get("answers") or []:
        grouped[str(e.get("rabbit_id")), str(e.get("gate"))].append(
            str((e.get("answer") or {}).get("verdict"))
        )
    return dict(grouped)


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
    distinct = set(map(patch_of.get, filter(patch_of.__contains__, ids)))
    absent = [i for i in ids if i not in patch_of]
    table = _verdicts_by_pair(drill_record)

    patch_detail = f"{len(ids)} rabbits, {len(distinct)} distinct patch ids"
    if absent:
        patch_detail += f", not in the drill record: {', '.join(absent)}"
    through_examples = [i for i in ids if _escaped(table, i, "examples")]
    through_full = [i for i in ids if _escaped(table, i, "full")]

    texts = {p.id: p.text for p in parse_requirements(requirements_text).promises}

    def quoted(rabbit: dict) -> bool:
        quote = rabbit.get("quote")
        source = texts.get(str(rabbit.get("promise_id")))
        return isinstance(quote, str) and quote != "" and source is not None and quote in source

    unquoted = [f"{r.get('rabbit_id')} ({r.get('promise_id')})" for r in planted if not quoted(r)]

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
    gates = sorted({gate for _rabbit, gate in table})
    per_rabbit = [(rabbit_id, [g for g in gates if _escaped(table, rabbit_id, g)]) for rabbit_id in ids]
    escapes = [{"rabbit_id": rabbit_id, "gates": got, "signoff": signed.get(rabbit_id, UNSIGNED)}
               for rabbit_id, got in per_rabbit if got]
    holes = [e["rabbit_id"] for e in escapes if e["signoff"] == "real bug"]
    return {
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "rabbit_count": len(ids),
        "distinct_patch_ids": len(distinct),
        "escapes": escapes,
        "holes": holes,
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
    requirements_help = (f"requirements.md of the sample B spec (default: from {SAMPLE_B_ENV} or the folder "
                         f"{SAMPLE_B_FOLDER_NAME} next to the repository)")
    # flag, type, name below the default folder (None: no default), help text (None: none)
    table = (
        ("--plant-dir", Path, "plant", None),
        ("--drill-dir", Path, "drill", None),
        ("--requirements", Path, None, requirements_help),
        ("--signoff", Path, SIGNOFF_NAME_FILE, None),
        ("--plant-exit", int, None, "exit code of the plant command"),
        ("--drill-exit", int, None, "exit code of the drill command"),
    )
    for flag, kind, below, note in table:
        settings = {"type": kind, "default": default_dir / below if default_dir and below else None}
        if note is not None:
            settings["help"] = note
        parser.add_argument(flag, **settings)


def _load_check_inputs(args: argparse.Namespace) -> tuple[dict, dict, str, str]:
    """The two records, the requirements text and the sign-off text, in this reading order."""
    for attribute in ("plant_dir", "drill_dir"):
        if getattr(args, attribute) is None:
            raise ValueError("provide --plant-dir and --drill-dir outside a source checkout")
    req_path = args.requirements
    if req_path is None:
        req_path = default_requirements()
    records = []
    for folder, name in ((args.plant_dir, PLANTER_RECORD_NAME), (args.drill_dir, DRILL_RECORD_NAME)):
        records.append(_read_json(Path(folder) / name))
    _validate_check_records(*records)
    requirements = _read_text(Path(req_path))
    signoff = ""
    if args.signoff is not None:
        signoff_path = Path(args.signoff)
        if signoff_path.is_file():
            signoff = _read_text(signoff_path)
    return records[0], records[1], requirements, signoff


def run_check(args: argparse.Namespace) -> int:
    """Print the findings of the planter run. Exit 0 pass, 1 fail, 2 unreadable input."""
    switch = getattr(sys.stdout, "reconfigure", None)
    if switch is not None:
        switch(encoding="utf-8", errors="replace")
    try:
        inputs = _load_check_inputs(args)
    except (OSError, ValueError) as exc:
        return _refuse("read the acceptance inputs", exc)
    verdict = findings(*inputs[:3], plant_exit=args.plant_exit,
                       drill_exit=args.drill_exit, signoff_text=inputs[3])
    print(render(verdict))
    return int(not verdict["ok"])


def check_main(argv: list[str] | None, default_dir: Path) -> int:
    """Entry of the Check_Script."""
    chosen = argparse.Namespace()
    parser = argparse.ArgumentParser(
        allow_abbrev=False, description="Check the planter acceptance run on sample B."
    )
    add_check_options(parser, default_dir)
    parser.parse_args(argv, chosen)
    return run_check(chosen)


# ---------------------------------------------------------------- the set action


def _patch_matches(rabbit: dict, contents: dict[str, bytes]) -> bool:
    """The recorded patch equals the UTF-8 text of the diff file named after the rabbit."""
    raw = contents.get(f"{rabbit.get('rabbit_id')}{_DIFF_SUFFIX}")
    if raw is None:
        return False
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return rabbit.get("patch") == text


def check_sample_set(folder: Path) -> list[dict[str, Any]]:
    """Check a committed rabbit set without git. ``OSError`` or ``ValueError`` on unreadable files."""
    base = Path(folder)
    manifest_text = _read_text(base / "rabbits.json")
    record = _read_json(base / DRILL_RECORD_NAME)
    diff_files = sorted(filter(Path.is_file, base.glob("*" + _DIFF_SUFFIX)), key=lambda p: p.name)
    names = [p.name for p in diff_files]
    contents = {p.name: p.read_bytes() for p in diff_files}

    criteria, recorded = (_get_objects(record, key, "drill") for key in ("criteria", "rabbits"))
    for items, fields, where in ((criteria, ("id",), "drill.criteria[]"),
                                 (recorded, ("rabbit_id", "patch"), "drill.rabbits[]")):
        for item in items:
            _need_text(item, fields, where)

    fits_name = "rabbits.json fits the diff files and the recorded criteria"
    try:
        entries = parse_manifest(manifest_text, names, [str(c.get("id")) for c in criteria])
    except InputError as exc:
        entries = ()
        fits = _check(fits_name, False, str(exc))
    else:
        fits = _check(fits_name, True, f"{len(entries)} entries, {len(names)} diff files")

    carriage = [name for name in names if b"\r" in contents[name]]
    # The match may return the suffix in another case (Windows), so cut by length, not by text.
    stems = sorted(name[: len(name) - len(_DIFF_SUFFIX)] for name in names)
    listed = sorted(str(r.get("rabbit_id")) for r in recorded)
    mismatched = [str(r.get("rabbit_id")) for r in recorded if not _patch_matches(r, contents)]
    planted = record.get("planted_count")
    expected = len(entries) if entries else len(names)
    counted = isinstance(planted, int) and not isinstance(planted, bool) and planted == expected

    return [
        fits,
        _check("every diff holds LF line endings only", bool(names) and not carriage,
               f"carriage return in: {', '.join(carriage)}" if carriage
               else f"{len(names)} diffs checked"),
        _check("the recorded rabbit ids equal the diff names", bool(stems) and stems == listed,
               f"diffs: {', '.join(stems) or 'none'}; record: {', '.join(listed) or 'none'}"),
        _check("each recorded patch equals its diff file", bool(recorded) and not mismatched,
               f"different or missing: {', '.join(mismatched)}" if mismatched
               else f"{len(recorded)} patches compared"),
        _check("planted_count equals the number of rabbits", counted,
               f"planted_count {planted!r}, rabbits {expected}"),
    ]


def render_set(checks: list[dict[str, Any]]) -> str:
    rows = [_verdict_line(c) for c in checks]
    passed = all(c["ok"] for c in checks)
    rows += ["", "RABBIT SET " + ("PASSED" if passed else "FAILED")]
    return "\n".join(rows)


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
        return _refuse("read the rabbit set", exc)
    print(render_set(checks))
    return int(not all(c["ok"] for c in checks))


# ---------------------------------------------------------------- command builders


def _slashes(path: str | Path) -> str:
    return PurePath(path).as_posix()


def _folder_arg(path: str | Path) -> str:
    return str(path) if str(path) == FOLDER_PLACEHOLDER else _slashes(path)


def _credit_words(gates: list[str] | tuple[str, ...]) -> list[str]:
    if gates_spend_credits(gates):
        return ["--confirm-credits"]
    return []


def _on_sample_b(verb: str, sample_b: str | Path) -> list[str]:
    """The start of a run line: ``python -m line <verb> --repo=<sample B> --spec <spec>``."""
    return [*_LINE_HEAD, verb, f"--repo={_slashes(sample_b)}", "--spec", SPEC_REL]


def canary_argv(sample_b: str | Path, out: str | Path = FOLDER_PLACEHOLDER) -> list[str]:
    argv = _on_sample_b("plant", sample_b)
    argv += [f"--out={_folder_arg(out)}", "--promise", "AC-1", "--per-promise", "1", "--confirm-credits"]
    return argv


def plant_argv(sample_b: str | Path, plant_out: str | Path) -> list[str]:
    argv = _on_sample_b("plant", sample_b)
    argv += [f"--out={_slashes(plant_out)}", "--confirm-credits", "--controls"]
    return argv


def drill_argv(sample_b: str | Path, plant_out: str | Path, drill_out: str | Path) -> list[str]:
    argv = _on_sample_b("drill", sample_b)
    argv += [f"--rabbits={_slashes(plant_out)}", "--reviewer-agent", REVIEWER_AGENT_REL,
             f"--out={_slashes(drill_out)}"]
    return argv + _credit_words(DEFAULT_GATES)


def check_argv(plant_exit: int | None = None, drill_exit: int | None = None, *,
               plant_dir: str | Path | None = None, drill_dir: str | Path | None = None,
               requirements: str | Path | None = None,
               signoff: str | Path | None = None) -> list[str]:
    if signoff is None and REPO_ROOT is not None:
        signoff = REPO_ROOT / SIGNOFF_REL
    options = []
    for flag, value in (("--plant-dir", plant_dir), ("--drill-dir", drill_dir),
                        ("--requirements", requirements), ("--signoff", signoff)):
        if value is not None:
            # the sign-off path is made absolute only when its turn comes, as the other options are
            options.append(f"{flag}={_slashes(Path(value).absolute() if flag == '--signoff' else value)}")
    codes = [("--plant-exit", plant_exit), ("--drill-exit", drill_exit)]
    tail = [word for flag, code in codes
            for word in (flag, CODE_PLACEHOLDER if code is None else str(code))]
    return [*_LINE_HEAD, "acceptance", "check", *options, *tail]


def sample_set_drill_argv(sample_b: str | Path, out: str | Path = FOLDER_PLACEHOLDER,
                          rabbits: str | Path = SAMPLE_SET_REL) -> list[str]:
    argv = _on_sample_b("drill", sample_b)
    named = ["examples", "full"]
    argv += [f"--rabbits={_slashes(rabbits)}", f"--out={_folder_arg(out)}", "--gates", *named]
    return argv + _credit_words(named)


def acceptance_commands(
    sample_b: str | Path,
    plant_out: str | Path,
    drill_out: str | Path,
    canary_out: str | Path = FOLDER_PLACEHOLDER,
    set_out: str | Path = FOLDER_PLACEHOLDER,
    *, set_rabbits: str | Path = SAMPLE_SET_REL, signoff: str | Path | None = None,
) -> dict[str, list[str]]:
    """The runbook command lines, in order: canary, plant, drill, check, sample-set-drill."""
    plan = {
        "canary": canary_argv(sample_b, canary_out),
        "plant": plant_argv(sample_b, plant_out),
        "drill": drill_argv(sample_b, plant_out, drill_out),
    }
    plan["check"] = check_argv(plant_dir=plant_out, drill_dir=drill_out,
                               requirements=_spec_requirements(sample_b), signoff=signoff)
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
        return _refuse("build acceptance commands", exc)
    default_base = PLANTER_ACCEPTANCE_REL
    plant_out = f"{default_base}/plant" if args.plant_out is None else args.plant_out
    drill_out = f"{default_base}/drill" if args.drill_out is None else args.drill_out
    rabbits = FOLDER_PLACEHOLDER if REPO_ROOT is None else SAMPLE_SET_REL
    lines = acceptance_commands(sample_b, plant_out, drill_out,
                                set_rabbits=rabbits, signoff=args.signoff)
    for label in lines:
        print(f"{label}:")
        print(f"  {_shell_text(lines[label])}")
    return 0


# ---------------------------------------------------------------- the acceptance subcommand


def add_acceptance_parser(sub) -> None:
    """Add ``acceptance`` and its three actions (commands, check, set) to the ``line.cli`` parser."""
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
    # Compared by equality, not looked up: an unhashable or unknown action runs ``set``.
    for name, handler in (("commands", run_commands), ("check", run_check)):
        if args.action == name:
            return handler(args)
    return run_set(args)
