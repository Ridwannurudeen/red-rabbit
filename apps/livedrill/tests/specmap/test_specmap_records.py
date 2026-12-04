"""Record parity: the live map of the committed spec bytes equals the stored records' criteria."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from livedrill import specmap

REPO = Path(__file__).resolve().parents[4]
_BREAK = re.compile(r"(\r\n|\r|\n)")

CASES = [
    ("cachetools", "apps/line/exhibit-cachetools/spec/requirements.md",
     "apps/line/exhibit-cachetools/results/drill-record.json", [15, 24, 33, 42]),
    ("sample-b", "skeleton/tests/fixtures/requirements/sample-b.md",
     "apps/line/acceptance-sample-b/drill-record.json", [23, 25, 27, 29, 31]),
]


def committed_bytes(path: str) -> bytes:
    """The blob bytes of ``path`` at HEAD, so that a checkout's line-ending conversion cannot matter."""
    env = dict(os.environ, GIT_CONFIG_PARAMETERS="'safe.bareRepository=explicit' 'core.fsmonitor='")
    done = subprocess.run(["git", "-c", "core.autocrlf=false", "cat-file", "blob", "HEAD:" + path], cwd=REPO,
                          capture_output=True, env=env)
    if done.returncode != 0:
        pytest.fail("cannot read the committed blob of " + path)
    return done.stdout


def slice_text(text: str, first: int, last: int) -> str:
    parts = _BREAK.split(text)
    lines, endings = parts[0::2], parts[1::2] + [""]
    return "".join(lines[i] + (endings[i] if i < last - 1 else "") for i in range(first - 1, last))


@pytest.mark.parametrize("name,spec,record,lines", CASES, ids=[c[0] for c in CASES])
def test_live_map_equals_the_stored_record(name, spec, record, lines):
    text = committed_bytes(spec).decode("utf-8")
    stored = json.loads(committed_bytes(record).decode("utf-8"))["criteria"]
    reply = specmap.handle(json.dumps({"requirements": text}).encode("utf-8"), wall=30.0)
    assert reply.status == 200
    payload = json.loads(reply.body)
    live = [(p["id"], slice_text(text, p["source_line"], p["end_line"]), p["source_line"]) for p in payload["promises"]]
    assert [x[2] for x in live] == lines
    assert live == [(c["id"], c["text"], c["source_line"]) for c in stored]
    assert payload["warnings"] == [] and payload["gates"] == []


def test_html_looking_text_stays_text_and_is_not_altered():
    text = "## Acceptance Criteria\n1. **[<b>x</b>] <script>alert(1)</script>**\n"
    reply = specmap.handle(json.dumps({"requirements": text}).encode("utf-8"), wall=30.0)
    payload = json.loads(reply.body)
    assert reply.status == 200 and payload["promises"][0]["id"] == "<b>x</b>"  # the label is data, not markup
    assert b"<b>" in reply.body and reply.headers[2] == ("X-Content-Type-Options", "nosniff")
