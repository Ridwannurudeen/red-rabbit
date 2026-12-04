"""Third review fixes: refusal order of the check inputs and linear scans in findings."""

from __future__ import annotations

import argparse
import time

from line import acceptance


def test_run_check_refuses_cleanly_when_only_the_first_directory_attribute_exists(capsys):
    code = acceptance.run_check(argparse.Namespace(plant_dir=None))
    assert code == 2
    assert capsys.readouterr().err.strip() == (
        "cannot read the acceptance inputs: provide --plant-dir and --drill-dir "
        "outside a source checkout"
    )


def test_findings_on_8000_rows_finishes_quickly_and_keeps_encounter_order():
    n = 8000
    planter = {"promises": [{"rabbits": [{"rabbit_id": f"r{i}", "promise_id": "p"} for i in range(n)]}]}
    answers = [{"rabbit_id": f"r{i}", "gate": "examples", "answer": {"verdict": "ESCAPED"}}
               for i in range(n)]
    drill = {"rabbits": [], "answers": answers}
    start = time.perf_counter()
    result = acceptance.findings(planter, drill, "")
    assert time.perf_counter() - start < 0.2
    assert len(result["escapes"]) == n
    assert result["escapes"][0]["rabbit_id"] == "r0"
    assert result["escapes"][-1]["rabbit_id"] == f"r{n - 1}"
