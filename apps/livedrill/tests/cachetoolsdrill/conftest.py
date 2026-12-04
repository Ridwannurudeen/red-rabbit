"""Fixtures of the cachetools drill tests.

``ct_ctx`` is a cachetools Context_Dir: the folder that ``RR_CTDRILL_CONTEXT`` names, or one built
in a temporary folder from the local clone that ``RR_CACHETOOLS_CLONE`` names (read with git only).
With neither, the tests that need it skip and say why. The helpers are in ``ctsupport.py``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]
APP = TESTS.parent
REPO = APP.parents[1]
for extra in (APP, REPO / "skeleton"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

DATA = APP / "cachetools-context"


@pytest.fixture(scope="session")
def ct_ctx():
    named = os.environ.get("RR_CTDRILL_CONTEXT")
    if named:
        yield Path(named)
        return
    clone = os.environ.get("RR_CACHETOOLS_CLONE")
    if not clone:
        pytest.skip("no cachetools Context_Dir: set RR_CACHETOOLS_CLONE to a local clone of cachetools "
                    "or RR_CTDRILL_CONTEXT to a built Context_Dir")
    from livedrill import ctcontext

    scratch = Path(tempfile.mkdtemp(prefix="rrct"))
    try:
        try:
            ctcontext.build(clone, REPO, scratch / "ctx")
        except ctcontext.ContextError as exc:
            pytest.skip("the clone does not hold the pin (%s)" % exc)
        yield scratch / "ctx"
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.fixture(scope="session")
def ct_pin(ct_ctx):
    from livedrill.ctpin import load_ctpin

    return load_ctpin(ct_ctx)
