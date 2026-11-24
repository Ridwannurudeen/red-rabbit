"""Tests for guarddrill.census.cli.run_census: the Label loop and the outputs.

The cloner and the gate are injected fakes; no git, bwrap or kiro-cli starts.
"""

from __future__ import annotations

import json
from pathlib import Path

from guarddrill.census import cli, records
from guarddrill.census.clone import CloneResult

ENTRY = {"url": "https://example.com/o/r", "sha": "a" * 40, "licence": "MIT",
         "chosen": "2026-01-02", "current_kiroween_2026": False}


def make_args(tmp_path: Path, n: int = 3, only: tuple[str, ...] = ()) -> cli.CensusArgs:
    entries = [dict(ENTRY, sha="%040x" % (i + 1)) for i in range(n)]
    lst = tmp_path / "list.json"
    lst.write_text(json.dumps({"version": 1, "entries": entries}), encoding="utf-8")
    argv = ["--list", str(lst), "--work", str(tmp_path / "work"), "--out", str(tmp_path / "out")]
    for label in only:
        argv += ["--only", label]
    return cli.parse_args(argv)


def ok_gate(args):
    return cli.GateResult(True, "", "bwrap", "passed", "linux")


def test_gate_refusal_creates_nothing(tmp_path, capsys) -> None:
    args = make_args(tmp_path)
    refuse = lambda a: cli.GateResult(False, "no", None, "unavailable", "win32")  # noqa: E731
    assert cli.run_census(args, gate=refuse) == 1
    assert not args.work.exists() and not args.out.exists()


def test_every_label_gets_one_record_and_exceptions_become_other(tmp_path, capsys) -> None:
    args = make_args(tmp_path)
    seen = []

    def cloner(entry, work, dirs):
        seen.append(entry.sha)
        dirs.clone.mkdir(parents=True)
        (dirs.clone / "x").write_text("x", encoding="utf-8")
        if len(seen) == 1:
            return CloneResult(False, ("clone failed",))
        if len(seen) == 2:
            raise RuntimeError("boom")
        return CloneResult(False, ("sha mismatch",))

    assert cli.run_census(args, cloner=cloner, gate=ok_gate) == 0
    rec = records.decode_record((args.out / "census-record.json").read_bytes())
    assert [(t.label, t.state, t.reasons) for t in rec.labels] == [
        ("C01", "DID NOT RUN", ["clone failed"]),
        ("C02", "DID NOT RUN", ["other"]),
        ("C03", "DID NOT RUN", ["sha mismatch"]),
    ]
    assert not rec.partial and rec.listed == 3 and rec.unselected == []
    assert (args.out / "published" / "census-published.json").is_file()
    assert (args.out / "published" / "census-table.txt").is_file()
    assert (args.out / "private" / "salt.txt").is_file()
    assert list(args.work.iterdir()) == []
    out = capsys.readouterr().out.splitlines()
    assert "census: nothing was sent" in out
    assert out[-1].startswith("census: drilled 0, DID NOT RUN 3, published ")


def test_only_selects_labels_and_marks_partial(tmp_path) -> None:
    args = make_args(tmp_path, only=("C02",))
    cloner = lambda e, w, d: CloneResult(False, ("clone failed",))  # noqa: E731
    assert cli.run_census(args, cloner=cloner, gate=ok_gate) == 0
    rec = records.decode_record((args.out / "census-record.json").read_bytes())
    assert [t.label for t in rec.labels] == ["C02"]
    assert rec.partial and rec.unselected == ["C01", "C03"]
