"""Helpers of the cachetools drill tests: run the worker of one arm in a plain process (no container),
as the image starts it but with ``--root`` and ``--work``."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
APP = TESTS.parent
REPO = APP.parents[1]

def worker_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "LANG", "TEMP", "TMP", "TMPDIR")}
    env["PYTHONPATH"] = os.pathsep.join([str(APP), str(REPO / "skeleton")])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    return env


def run_worker(ctx: Path, arm: str, file: str | None = None, edited: bytes | None = None, timeout: float = 120) -> dict:
    """The gate of one arm from the worker, run in a plain child process."""
    from livedrill import wire

    work = tempfile.mkdtemp(prefix="rrw")
    try:
        frame = wire.encode({"arm": arm, "file": file, "source": None if edited is None else edited.decode("utf-8")})
        done = subprocess.run([sys.executable, "-m", "livedrill.ctworker", "--root", str(ctx), "--work", work],
                              input=frame, capture_output=True, timeout=timeout, env=worker_env(), check=False)
        assert done.returncode == 0, done.returncode
        lines = done.stdout.decode("utf-8").splitlines()
        assert len(lines) == 1
        answer = json.loads(lines[0])
        assert answer["ok"] is True
        return answer["gate"]
    finally:
        shutil.rmtree(work, ignore_errors=True)
