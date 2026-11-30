"""Builders for the hardener and spot tests of the report (group 3).

A small synthetic project: one file ``src/ops.py`` of eight tiny functions, two rabbits that
each change one line of it, a drill record with three criteria, a Harden_Record with one CLOSED,
one NOT CLOSED and one NOT RUN promise, and the rounds of the spot page built from a fixed blob.
Nothing here starts a process, reads a real record or touches the repository.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from _report_site import drill_source, source_file
from _report_strategies import make_patch
from _report_support import (
    answer_dict,
    answer_entry,
    code_rabbit_dict,
    fresh_rabbit_dict,
    fresh_run_dict,
    harden_promise_dict,
    harden_record_bytes,
    make_drill_dict,
    make_harden_dict,
)
from redrabbit.report.hardenread import load_harden
from redrabbit.report.plan import DrillSource, HardenSource, SitePlan, SpotInput
from redrabbit.report.spot import Round, Skip, build_round

OPS_PATH = "src/ops.py"
CRITERIA = (
    ("AC-1", "Operation two adds **two** to its argument."),
    ("AC-2", "Operation five adds `five` to its argument."),
    ("AC-3", "Operation seven is not covered by a rabbit."),
)
HARDEN_LOCATION = "records/harden-record.json"
CLOSED_DIFF = b"diff --git a/tests/test_ops.py b/tests/test_ops.py\n+def test_two():\n+    assert op2(1, 1) == 3\n"


def ops_lines() -> list[str]:
    lines: list[str] = []
    for i in range(1, 9):
        lines += [f"def op{i}(a, b):", f"    return a + {i}", ""]
    return lines


def ops_text() -> str:
    return "\n".join(ops_lines()) + "\n"


def ops_patch(index: int, replacement: str, path: str = OPS_PATH) -> str:
    """A git-style patch that replaces line ``index`` (0-based) of ``ops_text()``."""
    old = ops_lines()
    new = list(old)
    new[index] = replacement
    return make_patch(path, old, new)


PATCH_R1 = ops_patch(4, "    return a - 2")  # operation two
PATCH_R2 = ops_patch(13, "    return a - 5")  # operation five


def spot_drill_dict(base_commit: str | None = None) -> dict:
    rabbits = [
        code_rabbit_dict("r1", "AC-1", patch=PATCH_R1, claim="op2 subtracts instead of adding"),
        code_rabbit_dict("r2", "AC-2", patch=PATCH_R2, claim="op5 subtracts instead of adding"),
    ]
    answers = [
        answer_entry("r1", "examples", 0, answer_dict("ESCAPED", "examples", 0, reason="all examples passed")),
        answer_entry("r1", "full", 0, answer_dict("CAUGHT", "full", 0, reason="a property failed")),
        answer_entry("r2", "examples", 0, answer_dict("CAUGHT", "examples", 0, reason="an example failed")),
        answer_entry("r2", "full", 0, answer_dict("ESCAPED", "full", 0, reason="all properties passed")),
    ]
    extra = {} if base_commit is None else {"base_commit": base_commit}
    return make_drill_dict(criteria=CRITERIA, rabbits=rabbits, answers=answers, **extra)


def write_rabbit_folder(folder: Path, d: dict, *, skip: tuple[str, ...] = ()) -> Path:
    """Write ``rabbits.json`` and one ``<id>.diff`` per code rabbit of ``d`` into ``folder``."""
    folder.mkdir(parents=True, exist_ok=True)
    entries = []
    for rabbit in d["rabbits"]:
        if rabbit["rabbit_id"] in skip:
            continue
        name = rabbit["rabbit_id"] + ".diff"
        (folder / name).write_bytes(rabbit["patch"].encode("utf-8"))
        entries.append({"diff": name, "criterion": rabbit["promise_id"], "description": rabbit["claim"]})
    (folder / "rabbits.json").write_text(json.dumps({"rabbits": entries}, indent=2) + "\n", encoding="utf-8", newline="\n")
    return folder


def fake_blob(path: str) -> str | None:
    return ops_text() if path == OPS_PATH else None


def rounds_of(d: dict, read_blob: Callable[[str], str | None] = fake_blob) -> tuple[Round, ...]:
    out: list[Round] = []
    for rabbit in d["rabbits"]:
        built = build_round(rabbit["rabbit_id"], rabbit["patch"], read_blob)
        if not isinstance(built, Skip):
            out.append(built)
    return tuple(out)


def harden_dict(record_sha256: str, *, closed_diff: bytes = CLOSED_DIFF) -> dict:
    fresh = fresh_rabbit_dict(
        "fresh-p1-AC-1-r1",
        bug_shape="op2 returns its first argument",
        quote="Operation two adds **two** to its argument.",
        diff=PATCH_R1,
        runs=[fresh_run_dict("examples", 0, "CAUGHT", "an example failed"),
              fresh_run_dict("full", 1, "CAUGHT", "a property failed")],
    )
    promises = [
        harden_promise_dict("AC-1", 1, "CLOSED", diff_bytes=closed_diff, fresh=[fresh]),
        harden_promise_dict("AC-2", 2, "NOT CLOSED", failing_proof="escape", reason="the rabbit still escaped",
                            diff_bytes=b"diff --git a/tests/t.py b/tests/t.py\n+x\n"),
        harden_promise_dict("AC-3", 3, "NOT RUN"),
    ]
    return make_harden_dict(record_sha256=record_sha256, promises=promises)


def harden_source(d: dict, drill_n: int | None, n: int = 1, diffs: dict[str, str | None] | None = None) -> HardenSource:
    data = harden_record_bytes(d)
    return HardenSource(
        source=source_file(data, "harden", HARDEN_LOCATION, "harden-record.json"),
        view=load_harden(data),
        n=n,
        drill_n=drill_n,
        diff_text_by_promise={} if diffs is None else diffs,
    )


def g3_plan(*, with_spot: bool = True, linked: bool = True) -> SitePlan:
    d = spot_drill_dict()
    drill: DrillSource = drill_source(d)
    hd = harden_dict(drill.source.sha256 if linked else "b" * 64)
    harden = harden_source(hd, 1 if linked else None, diffs={"AC-1": CLOSED_DIFF.decode("utf-8")})
    spot = SpotInput(drill_n=1, rounds=rounds_of(d)) if with_spot else None
    return SitePlan(title="Red Rabbit report", drills=(drill,), hardens=(harden,), spot=spot)
