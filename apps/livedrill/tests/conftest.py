"""Shared fixtures of the live drill tests.

``ctx_dir`` is a Context_Dir. It is built from the repository's object store (the pin is a commit
of this repository), or, where the repository has no ``.git`` (a ``git archive`` copy), it is the
folder that ``RR_LIVEDRILL_CONTEXT`` names, which a run on a machine with the history built with
``python -m livedrill.context``. With neither, the tests that need it skip and say why.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
REPO = APP.parents[1]
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))
SKELETON = REPO / "skeleton"
if str(SKELETON) not in sys.path:
    sys.path.insert(0, str(SKELETON))


@pytest.fixture(scope="session")
def ctx_dir():
    named = os.environ.get("RR_LIVEDRILL_CONTEXT")
    if named:
        yield Path(named)
        return
    from livedrill import context

    scratch = Path(tempfile.mkdtemp(prefix="rrctx"))
    try:
        try:
            context.build(REPO, scratch / "ctx")
        except context.ContextError as exc:
            pytest.skip("no Context_Dir: the repository has no history that holds the pin (%s); "
                        "set RR_LIVEDRILL_CONTEXT" % exc)
        yield scratch / "ctx"
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.fixture(scope="session")
def pin(ctx_dir):
    from livedrill.pin import load_pin

    return load_pin(ctx_dir)
