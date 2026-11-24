"""Licence policy tests (Requirements 5.1 to 5.5).

A whole ``run_census`` runs with a scripted cloner (no git clone), a stubbed
preparation, pre-count and drill child, and ``record.load_record`` replaced because a
full Guard_Record needs the Engine. ``run_census`` itself runs its real code. No bwrap
and no kiro-cli starts.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from guarddrill.census import COPYING_LICENCES, cli, drive, records
from guarddrill.census.listfile import copying_allowed

from _census_support import (
    TempRoot,
    contains_sentinel,
    guard_entry,
    guard_record,
    guard_rule,
    SENTINEL_COMMAND,
    SENTINEL_MESSAGE,
    scripted_cloner,
    fake_gate,
)

CLONE_TEXT = "CLONE-TEXT-9c1e-" + SENTINEL_COMMAND + "-" + SENTINEL_MESSAGE
NON_COPYING = ("none", "NOASSERTION", "Other", "CC-BY-NC-4.0", "BUSL-1.1")


def make_args(root: Path, licence: str) -> cli.CensusArgs:
    entry = {"url": "https://example.com/o/r", "sha": "a" * 40, "licence": licence,
             "chosen": "2026-01-02", "current_kiroween_2026": False}
    lst = root / "list.json"
    lst.write_text(json.dumps({"version": 1, "entries": [entry]}), encoding="utf-8")
    return cli.parse_args(["--list", str(lst), "--work", str(root / "work"),
                           "--out", str(root / "out")])


def _runner(argv, cwd, env, deadline):
    label = Path(cwd).name.rsplit("-", 1)[0]
    folder = Path(_runner.out) / "private" / "records" / label
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "guard-drill-record.json").write_text(CLONE_TEXT, encoding="utf-8")
    (folder / "guard-map.txt").write_text(CLONE_TEXT, encoding="utf-8")
    return drive.ChildResult(0, False)


def run_one(root: Path, licence: str, monkeypatch) -> tuple[cli.CensusArgs, records.TerminalRecord]:
    """One drilled Label under ``licence``; returns the args and its Terminal_Record."""
    args = make_args(root, licence)
    _runner.out = args.out
    record = guard_record(
        [guard_entry("F1", "HELD"), guard_entry("F2", "LET THROUGH", exit_code=1)],
        rules=[guard_rule()])
    monkeypatch.setattr(drive.record_mod, "load_record", lambda p: record)
    monkeypatch.setattr(drive, "prepare", lambda *a, **k: drive.PrepResult(True))
    monkeypatch.setattr(drive, "run_precount",
                        lambda *a, **k: drive.PrecountResult(True, None, (("r1", 2),), ("workspace_hook",)))
    cloner = scripted_cloner(files={".kiro/hooks/guard.json": CLONE_TEXT, "src/a.py": CLONE_TEXT})
    code = cli.run_census(args, cloner=cloner, gate=fake_gate(), runner=_runner)
    assert code == 0
    rec = records.decode_record((args.out / "census-record.json").read_bytes())
    assert [t.label for t in rec.labels] == ["C01"]
    return args, rec.labels[0]


def all_files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()] if root.exists() else []


def strings_and_keys(node, keys: list[str], values: list[str]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            keys.append(k)
            strings_and_keys(v, keys, values)
    elif isinstance(node, list):
        for v in node:
            strings_and_keys(v, keys, values)
    elif isinstance(node, str):
        values.append(node)


@pytest.mark.parametrize("licence", NON_COPYING)
def test_no_clone_text_survives_for_a_non_copying_licence(tmp_path, monkeypatch, licence) -> None:
    args, tr = run_one(tmp_path, licence, monkeypatch)
    assert tr.state == "drilled" and tr.copying_allowed is False
    assert not (args.out / "private" / "records" / "C01.json").exists()
    assert not (args.out / "private" / "records" / "C01").exists()
    for folder in (args.out, args.work):
        for path in all_files(folder):
            text = path.read_bytes().decode("utf-8", errors="replace")
            assert "CLONE-TEXT-9c1e" not in text, path
            assert contains_sentinel(text) is None, path
    assert list(args.work.iterdir()) == []

    published = args.out / "published"
    assert sorted(p.name for p in published.iterdir()) == ["census-published.json", "census-table.txt"]
    view = json.loads((published / "census-published.json").read_text(encoding="utf-8"))
    keys: list[str] = []
    values: list[str] = []
    strings_and_keys(view, keys, values)
    assert not [k for k in keys if "licen" in k.lower()]
    assert licence not in values
    assert "NOASSERTION" not in (published / "census-table.txt").read_text(encoding="utf-8")
    for label in view["labels"]:
        assert "copying_allowed" not in label
    assert view["aggregate"]["copying_allowed_false"] == 1
    assert view["aggregate"]["copying_allowed_true"] == 0


def test_a_copying_licence_keeps_the_record_and_is_counted_true(tmp_path, monkeypatch) -> None:
    args, tr = run_one(tmp_path, "MIT", monkeypatch)
    assert tr.state == "drilled" and tr.copying_allowed is True
    assert (args.out / "private" / "records" / "C01.json").is_file()
    view = json.loads((args.out / "published" / "census-published.json").read_text(encoding="utf-8"))
    assert view["aggregate"]["copying_allowed_true"] == 1
    assert view["aggregate"]["copying_allowed_false"] == 0
    assert "MIT" not in [v for v in _all_values(view)]


def _all_values(view) -> list[str]:
    keys: list[str] = []
    values: list[str] = []
    strings_and_keys(view, keys, values)
    return values


def test_the_flag_does_not_change_the_counts(tmp_path, monkeypatch) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    _, copying = run_one(tmp_path / "a", "MIT", monkeypatch)
    _, other = run_one(tmp_path / "b", "none", monkeypatch)
    assert copying.counts == other.counts and copying.counts is not None
    assert copying.reasons == other.reasons and copying.state == other.state


# Feature: census, Property 18: The licence flag follows the licence only
@given(st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.+-",
               min_size=1, max_size=64))
@settings(max_examples=100, deadline=None)
def test_flag_is_membership_in_copying_licences(licence) -> None:
    """**Validates: Requirements 5.1, 5.2**"""
    assert copying_allowed(licence) == (licence in COPYING_LICENCES)


@given(st.sampled_from(sorted(COPYING_LICENCES)))
@settings(max_examples=100, deadline=None)
def test_every_member_is_a_copying_licence(licence) -> None:
    """**Validates: Requirements 5.1**"""
    assert copying_allowed(licence) is True
    assert copying_allowed(licence.lower() if licence.lower() != licence else licence + "x") is False


# Feature: census, Property 18: The licence flag follows the licence only
@given(st.sampled_from(sorted(COPYING_LICENCES) + list(NON_COPYING)))
@settings(max_examples=10, deadline=None)
def test_run_keeps_a_record_only_for_a_copying_licence(licence) -> None:
    """**Validates: Requirements 5.2, 5.3, 5.4, 5.5**"""
    from _pytest.monkeypatch import MonkeyPatch

    mp = MonkeyPatch()
    try:
        with TempRoot() as root:
            args, tr = run_one(root, licence, mp)
            assert tr.copying_allowed == (licence in COPYING_LICENCES)
            kept = (args.out / "private" / "records" / "C01.json").exists()
            assert kept == tr.copying_allowed
            assert tr.counts is not None and tr.state == "drilled"
            view = json.loads((args.out / "published" / "census-published.json").read_text(encoding="utf-8"))
            assert licence not in _all_values(view)
            assert view["aggregate"]["copying_allowed_true"] == (1 if tr.copying_allowed else 0)
            assert view["aggregate"]["copying_allowed_false"] == (0 if tr.copying_allowed else 1)
    finally:
        mp.undo()
