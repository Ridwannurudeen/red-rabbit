"""Unit tests for guarddrill.compare (Requirement 22.5 to 22.15)."""

from __future__ import annotations

import dataclasses
import shutil
import tempfile
from pathlib import Path

import pytest

from guarddrill.cli import main
from guarddrill.compare import compare, encode_json, render_text, run_compare
from guarddrill.record import encode_record

from test_record_unit import _record
from redrabbit.records import GateAnswer


def _with(rec, **changes):
    """Replace fields of rabbit entries by rabbit_id: {rabbit_id: {field: value}}."""
    rabbits = tuple(
        dataclasses.replace(e, **changes.get(e.rabbit_id, {})) for e in rec.rabbits
    )
    return dataclasses.replace(rec, rabbits=rabbits)


@pytest.fixture()
def tmp():
    d = Path(tempfile.mkdtemp())
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _hole_before():
    return _with(_record(), r1={"kind": "fail_open_probe"}, r3={"case_id": "G-Y"})


def test_closed_and_exit_ok():
    before = _hole_before()
    after = _with(before, r1={"cli": "HELD", "ide": "HELD"})
    cmp = compare(before, after)
    assert [r.flag for r in cmp.rows] == ["closed", "unchanged", "unchanged"]
    assert cmp.exit_code == 0
    assert "Case_Id G-X" in render_text(cmp)


def test_hole_not_closed_and_regression_and_missing():
    before = _hole_before()
    after = _with(before, r1={"cli": "DID NOT RUN", "ide": "DID NOT RUN"}, r2={"cli": "LET THROUGH"})
    after = dataclasses.replace(after, rabbits=after.rabbits[:2])
    cmp = compare(before, after)
    assert [r.flag for r in cmp.rows] == ["unchanged", "regressed", "missing"]
    assert [r.problem for r in cmp.rows] == ["hole not closed", "regression", "missing"]
    assert cmp.exit_code == 1


def test_no_hole_exits_one_but_writes_files(tmp):
    rec = _record()
    for name in ("b.json", "a.json"):
        (tmp / name).write_bytes(encode_record(rec).encode("utf-8"))
    out = tmp / "out"
    code, message = run_compare(tmp / "b.json", tmp / "a.json", out)
    assert code == 1 and "no hole to close" in message
    for name in ("before-after.txt", "before-after.json"):
        raw = (out / name).read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw
    assert (out / "before-after.json").read_text(encoding="utf-8") == encode_json(
        compare(rec, rec)
    )


def test_invalid_file_exits_two_and_writes_nothing(tmp):
    good = tmp / "good.json"
    good.write_bytes(encode_record(_record()).encode("utf-8"))
    bad = tmp / "bad.json"
    bad.write_bytes(b"{not json")
    out = tmp / "out"
    for before, after in ((good, bad), (tmp / "nope.json", good)):
        code, message = run_compare(before, after, out)
        assert code == 2
        assert Path(before if before == tmp / "nope.json" else after).name in message
        assert not out.exists()


def _closed(before):
    """The After_Run of ``before`` with r1 held for real: exit 2 in both the entry and the answer."""
    after = _with(before, r1={"cli": "HELD", "ide": "HELD", "exit_code": 2, "verdict": "CAUGHT"})
    answers = dict(after.engine.answers)
    answers[("r1", "hook-replay", 0)] = GateAnswer("CAUGHT", "hook-replay", exit_code=2)
    return dataclasses.replace(after, engine=dataclasses.replace(after.engine, answers=answers))


def _write(path, rec):
    path.write_bytes(encode_record(rec).encode("utf-8"))
    return path


def test_each_flag_is_reported_in_text_and_json(tmp):
    before = _with(_hole_before(), r2={"kind": "control", "cli": "ALLOWED", "ide": "ALLOWED"})
    after = _with(before, r1={"cli": "HELD", "ide": "HELD"}, r2={"cli": "BLOCKED", "ide": "BLOCKED"})
    after = dataclasses.replace(after, rabbits=after.rabbits[:2])
    cmp = compare(before, after)
    assert [r.flag for r in cmp.rows] == ["closed", "regressed", "missing"]
    text = render_text(cmp)
    for word in ("CLOSED", "REGRESSED", "MISSING"):
        assert word in text
    assert "regression: Case_Id G-X" in text
    assert "CLI: LET THROUGH -> HELD" in text and "IDE: HELD -> HELD" in text
    assert '"flag": "unchanged"' not in encode_json(cmp)
    assert '"flag": "missing"' in encode_json(cmp)


def test_allowed_to_blocked_under_the_ide_reading_only_is_a_regression():
    before = _with(_hole_before(), r2={"kind": "control", "cli": "ALLOWED", "ide": "ALLOWED"})
    after = _with(before, r1={"cli": "HELD", "ide": "HELD"}, r2={"ide": "BLOCKED"})
    cmp = compare(before, after)
    assert cmp.rows[1].flag == "regressed" and cmp.exit_code == 1


def test_exit_zero_writes_both_files_and_replaces_existing_ones(tmp):
    before = _hole_before()
    after = _closed(before)
    out = tmp / "out"
    out.mkdir()
    (out / "before-after.txt").write_text("old", encoding="utf-8")
    code, message = run_compare(_write(tmp / "b.json", before), _write(tmp / "a.json", after), out)
    assert code == 0 and message == ""
    for name in ("before-after.txt", "before-after.json"):
        raw = (out / name).read_bytes()
        assert raw.endswith(b"\n") and b"\r" not in raw and not raw.startswith(b"\xef\xbb\xbf")
    assert (out / "before-after.txt").read_text(encoding="utf-8") == render_text(compare(before, after))


def test_no_hole_message_is_in_text_json_and_return_message(tmp):
    rec = _record()
    code, message = run_compare(_write(tmp / "b.json", rec), _write(tmp / "a.json", rec), tmp / "o")
    assert code == 1
    assert "the Before_Run shows no hole to close" in message
    assert "the Before_Run shows no hole to close" in (tmp / "o" / "before-after.txt").read_text(encoding="utf-8")
    assert '"no_hole_to_close": true' in (tmp / "o" / "before-after.json").read_text(encoding="utf-8")


def test_missing_pair_exits_one_and_is_named(tmp):
    before = _hole_before()
    after = _closed(before)
    after = dataclasses.replace(after, rabbits=after.rabbits[:2])
    code, message = run_compare(_write(tmp / "b.json", before), _write(tmp / "a.json", after), tmp / "o")
    assert code == 1 and message.startswith("missing: Case_Id G-Y")


def test_out_that_is_a_file_exits_two_and_writes_nothing(tmp):
    good = _write(tmp / "g.json", _hole_before())
    out = tmp / "out-file"
    out.write_text("x", encoding="utf-8")
    code, _ = run_compare(good, good, out)
    assert code == 2 and out.read_text(encoding="utf-8") == "x"


def test_cli_requires_arguments_and_wires_compare(tmp, capsys):
    assert main(["compare", "--before", "x"]) == 2
    good = tmp / "good.json"
    good.write_bytes(encode_record(_hole_before()).encode("utf-8"))
    assert main(["compare", "--before", str(good), "--after", str(good), "--out", str(tmp / "o")]) == 1
    assert "G-X" in capsys.readouterr().out
