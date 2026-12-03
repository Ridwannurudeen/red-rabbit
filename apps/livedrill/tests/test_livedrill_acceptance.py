"""Acceptance cases that need a real Docker daemon, the built image and nginx (tasks 8.3 to 8.8).

These run only on request, on a disposable Linux host:

    RR_LIVEDRILL_ACCEPTANCE=1 python -m pytest -q -rs apps/livedrill/tests/test_livedrill_acceptance.py

Without ``RR_LIVEDRILL_ACCEPTANCE=1`` every case skips, so an ordinary run never starts a container. With
it, a missing prerequisite (docker, the image ``rr-livedrill:1``, nginx) is a failure, not a skip.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from livedrill import config, validator
from livedrill.runner import DockerRunner, docker_argv
from livedrill.scrub import shape_result

ON = os.environ.get("RR_LIVEDRILL_ACCEPTANCE") == "1"
pytestmark = pytest.mark.skipif(not ON, reason="acceptance run only: set RR_LIVEDRILL_ACCEPTANCE=1 on a disposable host")
REPO = Path(__file__).resolve().parents[3]
EXHIBIT = REPO / "apps" / "line" / "exhibit-self"
RABBITS = [("sc-rabbit-1", "AC-1"), ("sc-rabbit-2", "AC-2"), ("sc-rabbit-3", "AC-3"),
           ("sc-rabbit-4", "AC-4"), ("sc-rabbit-5", "AC-6"), ("sc-rabbit-6", "AC-7")]


def _need(tool: str) -> str:
    found = shutil.which(tool)
    assert found, tool + " is a prerequisite of the acceptance run"
    return found


@pytest.fixture(scope="module")
def docker() -> str:
    assert sys.platform.startswith("linux"), "the acceptance run needs Linux"
    path = _need("docker")
    done = subprocess.run([path, "image", "inspect", config.DEFAULT_IMAGE], capture_output=True, check=False)
    assert done.returncode == 0, "the image " + config.DEFAULT_IMAGE + " is a prerequisite"
    return path


def _records() -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    for gate, folder in (("before", "results-before"), ("after", "results-after")):
        data = json.loads((EXHIBIT / folder / "drill-record.json").read_text(encoding="utf-8"))
        for entry in data["answers"]:
            if entry["gate"] == "full":
                out[(gate, entry["rabbit_id"])] = entry["answer"]
    return out


def _live(ctx_dir, docker: str, text: str) -> dict:
    outcome = DockerRunner(context=ctx_dir, docker=docker).run(text.encode("utf-8"))
    assert outcome.reason == ""
    return shape_result(outcome.data)


@pytest.mark.parametrize("rabbit,promise", RABBITS)
def test_the_real_container_matches_both_records(ctx_dir, pin, docker, rabbit: str, promise: str) -> None:
    request = validator.validate(json.dumps({"promise": promise, "source": pin.recorded[promise]}).encode("utf-8"), pin)
    live = _live(ctx_dir, docker, request.parser_text)
    for gate in live["gates"]:
        recorded = _records()[(gate["id"], rabbit)]
        assert gate["verdict"] == recorded["verdict"]
        assert sorted(gate["failing"]) == sorted(recorded["detail"]["failing_test_ids"])
        assert (gate["selected"], gate["executed"]) == (recorded["detail"]["tests_selected"], recorded["detail"]["tests_executed"])


def test_the_real_container_passes_the_pinned_parser(ctx_dir, pin, docker) -> None:
    live = _live(ctx_dir, docker, pin.parser_text)
    assert [(g["verdict"], g["selected"], g["executed"]) for g in live["gates"]] == [("ESCAPED", 28, 28), ("ESCAPED", 42, 42)]
    assert all(v.startswith(("applied", "unavailable")) for v in live["layers"].values())


def test_the_candidate_container_has_no_pytest(docker) -> None:
    argv = list(docker_argv("rrdrill-" + "a" * 32, config.DEFAULT_IMAGE, docker))
    argv[argv.index(config.DEFAULT_IMAGE):] = ["--entrypoint", "python", config.DEFAULT_IMAGE, "-c", "import pytest"]
    done = subprocess.run(argv, capture_output=True, check=False, timeout=60)
    assert done.returncode != 0
