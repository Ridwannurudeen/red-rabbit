"""Check the acceptance run of the planter on sample B (Requirement 17).

Plain script, not a test. It reads the Planter_Record of the plant Out_Folder, the
Drill_Record of the drill Out_Folder, the sample B Requirements_File and the sign-off
file, and prints one line per finding. It starts no process and no ``kiro-cli``.

    python apps/line/acceptance-planter-sample-b/check_acceptance.py --plant-exit 0 --drill-exit 0

The exit code is 0 when every finding passes and 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from redrabbit.parser import parse_requirements

MIN_RABBITS = 6
MIN_EXAMPLES_ESCAPES = 2
MIN_FULL_ESCAPES = 1
STRIP_PREFIX = ".kiro/red-rabbit/"
SIGNOFF_RESULTS = ("real bug", "equivalent mutant", "wrong clause")
SIGNOFF_NAME = "ridwan"
UNSIGNED = "unsigned"

PLANTER_RECORD_NAME = "planter-record.json"
DRILL_RECORD_NAME = "drill-record.json"
SIGNOFF_NAME_FILE = "signoff.md"
DEFAULT_REQUIREMENTS = (
    "C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit-sample-b/.kiro/specs/retry-backoff/requirements.md"
)

_SIGNOFF_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?P<id>[A-Za-z0-9][A-Za-z0-9._-]*):\s*"
    r"(?P<result>real bug|equivalent mutant|wrong clause),\s*"
    r"(?P<date>\d{4}-\d{2}-\d{2}),\s*(?P<name>\S.*?)\s*$"
)


def parse_signoff(text: str) -> dict[str, str]:
    """Map rabbit id to its sign-off result. Only a line signed by Ridwan with a date counts."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _SIGNOFF_RE.match(line)
        if m and m.group("name").casefold() == SIGNOFF_NAME:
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
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return data


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="Check the planter acceptance run on sample B.")
    ap.add_argument("--plant-dir", type=Path, default=here / "plant")
    ap.add_argument("--drill-dir", type=Path, default=here / "drill")
    ap.add_argument("--requirements", type=Path, default=Path(DEFAULT_REQUIREMENTS))
    ap.add_argument("--signoff", type=Path, default=here / SIGNOFF_NAME_FILE)
    ap.add_argument("--plant-exit", type=int, default=None, help="exit code of the plant command")
    ap.add_argument("--drill-exit", type=int, default=None, help="exit code of the drill command")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        planter = _read_json(args.plant_dir / PLANTER_RECORD_NAME)
        drill = _read_json(args.drill_dir / DRILL_RECORD_NAME)
        with open(args.requirements, encoding="utf-8") as fh:
            requirements = fh.read()
        signoff = ""
        if args.signoff.is_file():
            with open(args.signoff, encoding="utf-8") as fh:
                signoff = fh.read()
    except (OSError, ValueError) as exc:
        print(f"cannot read the acceptance inputs: {exc}")
        return 2
    result = findings(
        planter, drill, requirements, plant_exit=args.plant_exit, drill_exit=args.drill_exit, signoff_text=signoff
    )
    print(render(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())