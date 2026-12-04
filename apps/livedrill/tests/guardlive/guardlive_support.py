"""Helpers shared by the live guard tests (spec live-break-guard)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from redrabbit import _guard, guardfixture

REPO = Path(__file__).resolve().parents[4]
RECORD_DIR = "apps/guarddrill/exhibit-guard/results-live"
CATALOGUE_DIR = "apps/guarddrill/guarddrill/catalogue"
CATALOGUE_FILES = ("controls.json", "egress.json", "failopen.json")


def committed_bytes(path: str) -> bytes:
    """The blob bytes of ``path`` at HEAD, so that a checkout's line-ending conversion cannot matter.

    A blob that cannot be read fails the test; it never skips it."""
    env = dict(os.environ, GIT_CONFIG_PARAMETERS="'safe.bareRepository=explicit' 'core.fsmonitor='")
    done = subprocess.run(["git", "-c", "core.autocrlf=false", "cat-file", "blob", "HEAD:" + path], cwd=REPO,
                          capture_output=True, env=env)
    if done.returncode != 0:
        pytest.fail("cannot read the committed blob of " + path)
    return done.stdout


def committed_catalogue():
    from guarddrill import catalogue

    files = tuple(catalogue.parse_catalogue_file(name, committed_bytes(CATALOGUE_DIR + "/" + name).decode("utf-8"))
                  for name in CATALOGUE_FILES)
    return catalogue.Catalogue(files=files)


def committed_records():
    from guarddrill.record import decode_record

    return tuple(decode_record(committed_bytes(RECORD_DIR + "/" + side + "-record.json").decode("utf-8"))
                 for side in ("before", "after"))


def body(tool, tool_input=None, **extra) -> bytes:
    doc = {"tool_name": tool}
    if tool_input is not None:
        doc["tool_input"] = tool_input
    doc.update(extra)
    return json.dumps(doc).encode("utf-8")


def run(tool, tool_input=None, *, cwd=guardfixture.CWD, live=("live", list(guardfixture.LIVE_NAMES)),
        read_root=guardfixture.READ_ROOT, write_root=guardfixture.WRITE_ROOT, event=None, facts=None):
    """``_guard.decide_kiro`` over the fixture for one event, and the provider that recorded the facts."""
    facts = facts if facts is not None else guardfixture.FixtureFacts()
    if event is None:
        event = {"tool_name": tool, "tool_input": tool_input, "cwd": cwd}
    return _guard.decide_kiro(event, live, _guard.Roots(read_root, write_root), facts), facts
