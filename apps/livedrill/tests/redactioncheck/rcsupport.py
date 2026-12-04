"""Shared helpers of the Redaction check tests (spec live-redaction-check): import paths and committed blobs.

The engines live in the skeleton and in the Graveyard Shift crew app. A test that cannot import either one fails;
it never skips, because a skipped test would hide a broken checkout.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]
GRAVEYARD = REPO / "crew-app" / "graveyard-shift"
for folder in (GRAVEYARD, REPO / "skeleton", REPO / "apps" / "livedrill"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

TRUNK = "128efa0"  # the commit before this feature: the committed blobs of the engines as they were


def committed(path: str, revision: str = TRUNK) -> str:
    """The text of ``path`` at ``revision``, read from the object store. Fails the test when it cannot be read."""
    env = dict(os.environ)
    env.setdefault("GIT_CONFIG_PARAMETERS", "'safe.bareRepository=explicit' 'core.fsmonitor='")
    done = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "show", f"{revision}:{path}"],
        cwd=str(REPO), capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=60, shell=False,
    )
    if done.returncode != 0 or not done.stdout:
        pytest.fail(f"cannot read {path} at {revision} from the object store: {done.stderr.strip()[:200]}")
    return done.stdout
