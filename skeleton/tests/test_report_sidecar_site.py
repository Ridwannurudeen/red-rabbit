"""The public site is built with the tracked-path sidecar (formfeed round 4).

A build with no sidecar has an empty Tracked_List, and the site then shows ``<path>`` for the spec
folder and ``<redacted>`` for ids such as AC-1. The committed exhibit records carry a sidecar
(``python -m redrabbit.tracked --public HEAD``); these tests build from them with the real command.
"""

from __future__ import annotations

import hashlib
import html
import json
import shutil
from pathlib import Path

import pytest

from redrabbit.report import cli

ROOT = Path(__file__).resolve().parents[2]
BEFORE = ROOT / "apps" / "line" / "exhibit-self" / "results-before" / "drill-record.json"
SPEC_FOLDER = ".kiro/specs/skeleton-core"
FAKE_USER = "Zqxperson"
WORKTREE = f"C:\\Users\\{FAKE_USER}\\AppData\\Local\\Temp\\rr-wt-1"


def _sidecars(record: Path) -> list[Path]:
    return sorted(record.parent.glob(record.name + ".*.privacy.json"))


def _build(record: Path, out: Path) -> dict[str, str]:
    code = cli.main(["--out", str(out), "--drill", str(record)])
    assert code == 0
    return {p.name: p.read_text(encoding="utf-8") for p in out.iterdir() if p.is_file()}


@pytest.fixture()
def exhibit(tmp_path):
    if not BEFORE.is_file() or not _sidecars(BEFORE):
        pytest.skip("the exhibit record or its sidecar is not in this tree")
    return tmp_path


def test_the_committed_sidecar_is_keyed_to_the_committed_record():
    sidecars = _sidecars(BEFORE)
    assert len(sidecars) == 1
    digest = hashlib.sha256(BEFORE.read_bytes()).hexdigest()
    data = json.loads(sidecars[0].read_text(encoding="utf-8"))
    assert data["record_sha256"] == digest
    assert sidecars[0].name == f"{BEFORE.name}.{digest[:12]}.privacy.json"
    assert SPEC_FOLDER in data["tracked_paths"] or any(p.startswith(SPEC_FOLDER + "/") for p in data["tracked_paths"])


def test_with_the_sidecar_the_promise_ids_and_the_spec_folder_are_not_redacted(exhibit):
    files = _build(BEFORE, exhibit / "site")
    text = "\n".join(html.unescape(v) for k, v in files.items() if k.endswith(".html"))
    assert "AC-1" in text and "AC-2" in text
    assert SPEC_FOLDER in text
    assert "SHALL" in text


def test_without_the_sidecar_the_same_record_is_redacted(exhibit):
    # The control: the failure of round 3. The record alone has no tracked list.
    lone = exhibit / "lone"
    lone.mkdir()
    shutil.copy(BEFORE, lone / BEFORE.name)
    files = _build(lone / BEFORE.name, exhibit / "site")
    text = "\n".join(html.unescape(v) for k, v in files.items() if k.endswith(".html"))
    assert SPEC_FOLDER not in text
    assert "AC-1" not in text


def test_a_planted_private_value_is_still_redacted_with_the_sidecar(exhibit):
    d = json.loads(BEFORE.read_text(encoding="utf-8"))
    d["worktree_paths"].append(WORKTREE)
    d["commands"].append(["python", "-m", "pytest", "--rootdir", WORKTREE])
    d["answers"][0]["answer"]["reason"] += f" {FAKE_USER} in {WORKTREE} credits_used 7351.62"
    planted = exhibit / "in" / BEFORE.name
    planted.parent.mkdir()
    data = (json.dumps(d, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    planted.write_bytes(data)
    # The sidecar of the edited record: the same public lists, keyed to the new record.
    old = json.loads(_sidecars(BEFORE)[0].read_text(encoding="utf-8"))
    digest = hashlib.sha256(data).hexdigest()
    old["record_sha256"] = digest
    (planted.parent / f"{planted.name}.{digest[:12]}.privacy.json").write_text(
        json.dumps(old, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    files = _build(planted, exhibit / "site")
    everything = "\n".join(html.unescape(v) for k, v in files.items() if k.endswith((".html", ".json")))
    assert "AC-1" in everything and SPEC_FOLDER in everything
    for secret in (FAKE_USER, "AppData", "rr-wt-1", "7351"):
        assert secret not in everything
