"""The exhibit-self contained recipe gives gate answers (job NG, linux-isolation Requirement 12.7).

The recipe in ``apps/line/exhibit-self/README.md`` runs ``drill --gates examples full`` inside
``isolate.py --backend bwrap``. Before 12.7 every answer was DID_NOT_RUN (``pid namespace
unavailable``). This test runs the first script of the README unchanged and compares the twelve
answers with ``results-before/drill-record.json``: verdict, exit code, tests executed and
failing test ids.

It starts no ``kiro-cli``, uses no network and needs a prepared host, so it runs only when
``RR_RECIPE_VENV`` names a Python 3.12 virtual environment with pytest and hypothesis (the
``<VENV>`` of the README) on Linux with ``bwrap``, ``unshare`` and ``git``, and the pin in this
repository's history. ``RR_RECIPE_GITFILE`` names a ``gitdir:`` file that the script binds over
``<RR_SOURCE>/.git`` inside its private mount namespace, for a linked worktree whose gitdir
path does not resolve on the host. Both are the only differences from the README script, and
the second is one added line after ``mount --make-rprivate /``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
EXHIBIT = ROOT / "apps" / "line" / "exhibit-self"
BEFORE = EXHIBIT / "results-before" / "drill-record.json"
VENV = os.environ.get("RR_RECIPE_VENV", "")
GITFILE = os.environ.get("RR_RECIPE_GITFILE", "")

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux") or not VENV
    or any(shutil.which(tool) is None for tool in ("bwrap", "unshare", "git")),
    reason="needs Linux with bwrap, unshare and git, and RR_RECIPE_VENV naming the README's <VENV>")


def _first_script() -> str:
    text = (EXHIBIT / "README.md").read_text(encoding="utf-8")
    match = re.search(r"```bash\r?\n(.*?)```", text, re.S)
    assert match, "the README has no bash script"
    script = match.group(1).replace("\r\n", "\n")
    if GITFILE:
        hook = ('mount --bind "$RR_GITFILE" "$rr_source/.git"; '
                'mount -o remount,bind,ro "$rr_source/.git"\n')
        assert "mount --make-rprivate /\n" in script
        script = script.replace("mount --make-rprivate /\n", "mount --make-rprivate /\n" + hook, 1)
    return script


def _rows(record: dict) -> dict:
    rows = {}
    for item in record["answers"]:
        answer = item["answer"]
        detail = answer.get("detail") or {}
        rows[(item["rabbit_id"], item["gate"], item["seed"])] = (
            answer["verdict"], answer["exit_code"], detail.get("tests_executed"),
            tuple(detail.get("failing_test_ids") or ()))
    return rows


def test_the_recipe_answers_as_the_committed_record_says():
    work = Path(tempfile.mkdtemp(prefix="rr-recipe-"))
    try:
        script = work / "drill-self.sh"
        script.write_text(_first_script(), encoding="utf-8", newline="\n")
        out = work / "out"
        env = {**os.environ, "RR_GITFILE": GITFILE}
        done = subprocess.run(["bash", str(script), str(ROOT), str(out), VENV], env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=900, check=False)
        assert done.returncode == 0, (done.stdout[-1500:], done.stderr[-1500:])
        record = json.loads((out / "out" / "drill-record.json").read_text(encoding="utf-8"))
        before = json.loads(BEFORE.read_text(encoding="utf-8"))
        got, want = _rows(record), _rows(before)
        assert set(got) == set(want) and len(got) == 12
        assert not any(row[0] == "DID_NOT_RUN" for row in got.values()), got
        assert got == want
        verdicts = [row[0] for key, row in sorted(got.items()) if key[1] == "full"]
        assert verdicts.count("CAUGHT") == 2 and verdicts.count("ESCAPED") == 4
    finally:
        shutil.rmtree(work, ignore_errors=True)
