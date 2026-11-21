"""Compare_Command: pair a Before_Run with an After_Run and flag what changed.

``compare``, ``render_text`` and ``encode_json`` are pure. ``run_compare`` reads two
Guard_Records, writes ``before-after.txt`` and ``before-after.json`` and returns the
exit code. It starts no git process and no gate (Requirement 22.11).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from guarddrill import textutil
from guarddrill.readings import ALLOWED, BLOCKED, HELD, LET_THROUGH
from guarddrill.record import GuardRecord, RecordError, load_record

TEXT_NAME = "before-after.txt"
JSON_NAME = "before-after.json"
NO_HOLE_MESSAGE = "the Before_Run shows no hole to close"

CLOSED = "closed"
REGRESSED = "regressed"
UNCHANGED = "unchanged"
MISSING = "missing"
FLAGS = (CLOSED, REGRESSED, UNCHANGED, MISSING)

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2


@dataclass(frozen=True)
class PairRow:
    rule_id: str
    case_id: str
    kind: str
    before_cli: str
    before_ide: str
    after_cli: str | None  # None when the pair is missing from the After_Run
    after_ide: str | None
    flag: str
    problem: str  # "", "regression", "hole not closed" or "missing"


@dataclass(frozen=True)
class Comparison:
    rows: tuple[PairRow, ...]
    holes: int  # fail_open_probe pairs LET THROUGH under the CLI_Reading in the Before_Run

    @property
    def problems(self) -> tuple[PairRow, ...]:
        return tuple(r for r in self.rows if r.problem)

    @property
    def exit_code(self) -> int:
        return EXIT_FAILURE if (self.problems or self.holes == 0) else EXIT_OK


def _regressed(b: str, a: str) -> bool:
    return (b == HELD and a == LET_THROUGH) or (b == ALLOWED and a == BLOCKED)


def compare(before: GuardRecord, after: GuardRecord) -> Comparison:
    """Pair every Before_Run (Rule_Id, Case_Id) in Before_Run order with the After_Run.

    A regression is judged under either reading; a hole counts under the CLI_Reading.
    """
    after_by_key = {(e.rule_id, e.case_id): e for e in after.rabbits}
    rows: list[PairRow] = []
    holes = 0
    for b in before.rabbits:
        a = after_by_key.get((b.rule_id, b.case_id))
        is_hole = b.kind == "fail_open_probe" and b.cli == LET_THROUGH
        holes += is_hole
        if a is None:
            rows.append(PairRow(b.rule_id, b.case_id, b.kind, b.cli, b.ide, None, None, MISSING, "missing"))
            continue
        problem = ""
        if _regressed(b.cli, a.cli) or _regressed(b.ide, a.ide):
            flag, problem = REGRESSED, "regression"
        elif (b.cli == LET_THROUGH and a.cli == HELD) or (b.cli == BLOCKED and a.cli == ALLOWED):
            flag = CLOSED
        else:
            flag = UNCHANGED
            if is_hole:
                problem = "hole not closed"
        if is_hole and a.cli != HELD and not problem:
            problem = "hole not closed"
        rows.append(PairRow(b.rule_id, b.case_id, b.kind, b.cli, b.ide, a.cli, a.ide, flag, problem))
    return Comparison(tuple(rows), holes)


def _s(text: str | None) -> str:
    return "-" if text is None else textutil.sanitize(text, keep_newlines=False)


def problem_lines(cmp: Comparison) -> list[str]:
    lines = [
        f"{r.problem}: Case_Id {_s(r.case_id)} Rule_Id {_s(r.rule_id)}"
        f" (before {_s(r.before_cli)}, after {_s(r.after_cli)})"
        for r in cmp.problems
    ]
    if cmp.holes == 0:
        lines.append(NO_HOLE_MESSAGE)
    return lines


def render_text(cmp: Comparison) -> str:
    counts = {f: sum(1 for r in cmp.rows if r.flag == f) for f in FLAGS}
    out = [
        "Guard Drill before/after",
        f"pairs: {len(cmp.rows)}  holes in the Before_Run: {cmp.holes}  "
        + "  ".join(f"{f}: {counts[f]}" for f in FLAGS),
        f"exit code: {cmp.exit_code}",
        "",
        "Pairs (Before_Run order). Each reading shows before -> after.",
    ]
    for r in cmp.rows:
        out.append(
            f"{r.flag.upper()} Rule_Id {_s(r.rule_id)} Case_Id {_s(r.case_id)} ({_s(r.kind)})"
        )
        out.append(f"  CLI: {_s(r.before_cli)} -> {_s(r.after_cli)}")
        out.append(f"  IDE: {_s(r.before_ide)} -> {_s(r.after_ide)}")
    out += ["", "Problems"]
    lines = problem_lines(cmp)
    out += [f"  {x}" for x in lines] if lines else ["  none"]
    return textutil.wrap("\n".join(out)) + "\n"


def encode_json(cmp: Comparison) -> str:
    doc = {
        "version": 1,
        "exit_code": cmp.exit_code,
        "holes": cmp.holes,
        "no_hole_to_close": cmp.holes == 0,
        "pairs": [
            {
                "rule_id": r.rule_id,
                "case_id": r.case_id,
                "kind": r.kind,
                "flag": r.flag,
                "problem": r.problem,
                "before": {"cli": r.before_cli, "ide": r.before_ide},
                "after": None if r.after_cli is None else {"cli": r.after_cli, "ide": r.after_ide},
            }
            for r in cmp.rows
        ],
    }
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def run_compare(before: Path | str, after: Path | str, out: Path | str) -> tuple[int, str]:
    """Return ``(exit_code, message)``. Exit 2 writes nothing and creates no folder."""
    out_dir = Path(out)
    records: list[GuardRecord] = []
    for label, path in (("--before", before), ("--after", after)):
        p = Path(path)
        if not p.is_file():
            return EXIT_USAGE, f"{label} {str(path)!r}: file does not exist"
        try:
            records.append(load_record(p))
        except RecordError as exc:
            return EXIT_USAGE, f"{label} {str(path)!r}: {exc}"
        except (OSError, ValueError) as exc:
            return EXIT_USAGE, f"{label} {str(path)!r}: {exc}"
    if out_dir.exists() and not out_dir.is_dir():
        return EXIT_USAGE, f"--out names an existing file that is not a folder: {str(out)!r}"
    cmp = compare(records[0], records[1])
    try:
        for name, text in ((TEXT_NAME, render_text(cmp)), (JSON_NAME, encode_json(cmp))):
            target = out_dir / name
            if not textutil.is_inside(target, out_dir):
                raise OSError(f"output path {target} resolves outside {out_dir}")
            textutil.atomic_write(target, text)
    except OSError as exc:
        return EXIT_FAILURE, f"output error: {exc}"
    return cmp.exit_code, "\n".join(problem_lines(cmp))
