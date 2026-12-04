"""Behaviour of the acceptance glue that the review of the rewrite pinned (Requirements 9.18 and 9.20)."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import pytest
from _line_support import SAMPLE_SET

from line import acceptance

IDS_CHECK = "the recorded rabbit ids equal the diff names"


def _set_with_an_upper_case_extension(tmp_path: Path) -> tuple[Path, list[str]]:
    folder = tmp_path / "set"
    shutil.copytree(SAMPLE_SET, folder)
    first = sorted(p for p in folder.iterdir() if p.suffix == ".diff")[0]
    first.rename(first.with_name(first.stem + ".DIFF"))
    with open(folder / "drill-record.json", encoding="utf-8") as handle:
        record = json.load(handle)
    return folder, sorted(str(rabbit["rabbit_id"]) for rabbit in record["rabbits"])


def _match_diffs_without_case(monkeypatch) -> None:
    """``Path.glob("*.diff")`` as on Windows: the extension matches in any case."""
    original = Path.glob

    def glob(self, pattern, *args, **kwargs):
        if pattern != "*.diff":
            return original(self, pattern, *args, **kwargs)
        return iter(sorted(p for p in self.iterdir() if p.name.casefold().endswith(".diff")))

    monkeypatch.setattr(Path, "glob", glob)


@pytest.mark.parametrize("real_glob", [False, True] if sys.platform == "win32" else [False],
                         ids=lambda real: "windows-glob" if real else "case-blind-glob")
def test_a_diff_name_in_another_case_gives_the_rabbit_id(tmp_path, monkeypatch, real_glob):
    folder, ids = _set_with_an_upper_case_extension(tmp_path)
    if not real_glob:
        _match_diffs_without_case(monkeypatch)
    checks = acceptance.check_sample_set(folder)
    found = next(check for check in checks if check["name"] == IDS_CHECK)
    joined = ", ".join(ids)
    assert found["detail"] == f"diffs: {joined}; record: {joined}"
    assert found["ok"] is True


def test_the_set_rows_are_formatted_before_the_overall_result():
    with pytest.raises(KeyError) as caught:
        acceptance.render_set([{"ok": True}, {}])
    assert caught.value.args == ("name",)
    rows = [{"name": "a", "ok": True, "detail": "x"}, {"name": "b", "ok": False, "detail": "y"}]
    assert acceptance.render_set(rows) == "PASS  a: x\nFAIL  b: y\n\nRABBIT SET FAILED"


class _EqualTo:
    """Equal to one word and unhashable, so only a comparison by equality finds it."""

    __hash__ = None

    def __init__(self, word: str) -> None:
        self.word = word

    def __eq__(self, other: object) -> bool:
        return other == self.word


def _record_calls(monkeypatch) -> list[tuple[str, argparse.Namespace]]:
    calls: list[tuple[str, argparse.Namespace]] = []
    for name, code in (("run_commands", 3), ("run_check", 4), ("run_set", 5)):
        monkeypatch.setattr(acceptance, name,
                            lambda args, name=name, code=code: calls.append((name, args)) or code)
    return calls


@pytest.mark.parametrize("action,handler,code", [
    ([], "run_set", 5),
    ({}, "run_set", 5),
    (None, "run_set", 5),
    ("unknown", "run_set", 5),
    ("set", "run_set", 5),
    ("commands", "run_commands", 3),
    ("check", "run_check", 4),
    (_EqualTo("commands"), "run_commands", 3),
    (_EqualTo("check"), "run_check", 4),
], ids=["list", "dict", "none", "unknown", "set", "commands", "check", "equal-commands", "equal-check"])
def test_the_action_is_dispatched_by_equality(monkeypatch, action, handler, code):
    calls = _record_calls(monkeypatch)
    args = argparse.Namespace(action=action)
    assert acceptance.run_action(args) == code
    assert calls == [(handler, args)]
