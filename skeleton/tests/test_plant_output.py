"""Tests for planter/output.py: the Out_Folder writer.

Outcomes are built by hand. No agent, no worktree.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import subprocess
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from redrabbit import outfiles
from redrabbit.manifest import ManifestEntry, load_rabbits
from redrabbit.planter import output
from redrabbit.planter.plan import PlantOutcome
from redrabbit.planter.plantrecord import (
    ControlEntry,
    IsolationResult,
    ProofResult,
    RabbitEntry,
    WitnessAfter,
    WitnessBefore,
)
from redrabbit.records import Promise

PLANTER_DIR = Path(output.__file__).resolve().parent


# ---------------------------------------------------------------- builders


def _rabbit(position: int, promise_id: str, k: int, shape: str = "change_binary_operator",
            situation: str = "off by one") -> RabbitEntry:
    rid = f"p{position}-{promise_id}-r{k}"
    proof = ProofResult(
        applies="pass",
        own_witness_fails="pass",
        isolation=IsolationResult(result="pass", covered=(), uncovered=(), others=()),
        base_is_green="pass",
    )
    return RabbitEntry(
        rabbit_id=rid, promise_id=promise_id, diff=f"{rid}.diff", slot=f"candidate-{k}",
        bug_shape=shape, shape_reason="", situation=situation, quote="q", quote_given="q",
        witness_file=f"test_w{position}.py",
        witness_before=WitnessBefore(result="passed", runs=()),
        witness_after=WitnessAfter(result="failed", exit_code=1, failing_test_ids=()),
        proof=proof,
    )


def _diff(tag: str = "x") -> str:
    return (
        "diff --git a/f.txt b/f.txt\n--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-old\n"
        f"+new {tag}\n"
    )


def _control(rid: str, mode: str, valid: bool = True) -> ControlEntry:
    return ControlEntry(
        kind="control", mode=mode, rabbit_id=rid, promise_id="AC-1",
        expected_verdict="CAUGHT" if mode == "loud" else "ESCAPED", valid=valid,
        reason="a control", diff_check="pass", proof=None, arms=None, path=None,
    )


def _outcome(rabbits: list[RabbitEntry]) -> PlantOutcome:
    o = PlantOutcome()
    o.rabbits = list(rabbits)
    o.rabbit_diffs = {r.rabbit_id: _diff(r.rabbit_id) for r in rabbits}
    return o


def _top_diffs(out: Path) -> set[str]:
    return {p.name for p in out.glob("*.diff")}


@pytest.fixture(scope="module")
def repo():
    with tempfile.TemporaryDirectory(prefix="rr-plant-out-") as d:
        subprocess.run(["git", "init", "-q", d], check=True, capture_output=True)
        yield Path(d)


def _criteria(ids) -> list[Promise]:
    return [Promise(id=i, text=f"{i} text", source_line=n) for n, i in enumerate(ids, start=1)]


# ------------------------------------------------------------------ unit tests


def test_written_folder_loads_with_manifest_load_rabbits(tmp_path, repo):
    rabbits = [_rabbit(2, "AC-2", 1), _rabbit(1, "AC-1", 2), _rabbit(1, "AC-1", 1)]
    out = tmp_path / "out"
    output.write_out_folder(out, _outcome(rabbits))
    loaded = load_rabbits(out, repo, _criteria(["AC-1", "AC-2"]))
    assert [c.rabbit_id for c, _ in loaded] == ["p1-AC-1-r1", "p1-AC-1-r2", "p2-AC-2-r1"]
    assert [c.promise_id for c, _ in loaded] == ["AC-1", "AC-1", "AC-2"]
    assert loaded[0][0].claim == "change_binary_operator: off by one"


def test_manifest_py_is_not_edited_by_the_planter():
    for path in sorted(PLANTER_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert not node.value.endswith("manifest.py"), f"{path.name} names manifest.py"
    proc = subprocess.run(
        ["git", "diff", "--quiet", "HEAD", "--", "skeleton/redrabbit/manifest.py"],
        cwd=str(PLANTER_DIR.parents[2]), capture_output=True, encoding="utf-8", errors="replace",
    )
    assert proc.returncode in (0, 128)  # 128: not a git checkout


def test_crlf_diff_is_written_byte_for_byte(tmp_path):
    text = "diff --git a/f.txt b/f.txt\r\n--- a/f.txt\r\n+++ b/f.txt\r\n@@ -1 +1 @@\r\n-a\r\n+b\r\n"
    r = _rabbit(1, "AC-1", 1)
    o = _outcome([r])
    o.rabbit_diffs[r.rabbit_id] = text
    out = tmp_path / "out"
    output.write_out_folder(out, o)
    data = (out / f"{r.rabbit_id}.diff").read_bytes()
    assert data == text.encode("utf-8")
    assert b"\r\n" in data and not data.startswith(b"\xef\xbb\xbf")


def test_folder_layout(tmp_path):
    r = _rabbit(1, "AC-1", 1)
    o = _outcome([r])
    o.witnesses = {
        "witnesses/test_w1.py": b"pruned",
        "witnesses/card_w1.json": b"{}",
        "witnesses/original/test_w1.py": b"as written",
        "witnesses/original/card_w1.json": b"{}",
        "witnesses/invalid/test_w2.py": b"bad",
        "witnesses/invalid/card_w2.json": b"{}",
    }
    o.rejected_diffs = {"p1-AC-1-r2": _diff("a"), "p1-AC-1-r3": _diff("b")}
    o.rejected_files = {"p1-AC-1-r4/pkg/mod.py": b"print(1)\r\n"}
    out = tmp_path / "out"
    written = output.write_out_folder(out, o)
    assert (out / "witnesses" / "test_w1.py").read_bytes() == b"pruned"
    assert (out / "witnesses" / "card_w1.json").is_file()
    assert (out / "witnesses" / "original" / "test_w1.py").read_bytes() == b"as written"
    assert (out / "witnesses" / "invalid" / "test_w2.py").read_bytes() == b"bad"
    assert (out / "rejected" / "p1-AC-1-r2.diff").is_file()
    assert (out / "rejected" / "p1-AC-1-r4" / "pkg" / "mod.py").read_bytes() == b"print(1)\r\n"
    assert not (out / "controls").exists()
    assert len(written) == len(set(written))
    assert Path(written[-1]).name == "rabbits.json"


def test_rejected_collateral_and_control_diffs_stay_out_of_top_level(tmp_path):
    r = _rabbit(1, "AC-1", 1)
    o = _outcome([r])
    o.rejected_diffs = {"p1-AC-1-r2": _diff("c"), "ctl-clean-9": _diff("d")}
    o.controls = [_control("ctl-loud-1", "loud"), _control("ctl-clean-9", "clean", valid=False)]
    o.control_diffs = {"ctl-loud-1": _diff("e")}
    out = tmp_path / "out"
    output.write_out_folder(out, o)
    assert _top_diffs(out) == {"p1-AC-1-r1.diff"}
    assert (out / "controls" / "ctl-loud-1.diff").is_file()
    assert (out / "rejected" / "ctl-clean-9.diff").is_file()
    top = json.loads((out / "rabbits.json").read_text(encoding="utf-8"))
    assert [e["diff"] for e in top["rabbits"]] == ["p1-AC-1-r1.diff"]
    ctl = json.loads((out / "controls" / "rabbits.json").read_text(encoding="utf-8"))
    assert [e["diff"] for e in ctl["rabbits"]] == ["ctl-loud-1.diff"]
    assert ctl["rabbits"][0]["description"].startswith("control loud")


def test_unverified_clean_control_is_exported_even_when_legacy_valid_is_false(tmp_path):
    control = dataclasses.replace(
        _control("ctl-clean-1", "clean", valid=False), path="controls/ctl-clean-1.diff",
        arms={"examples": "CAUGHT", "full": "ESCAPED"},
        reason="examples caught a control not proven clean",
    )
    outcome = PlantOutcome(controls=[control], control_diffs={control.rabbit_id: _diff("control")})
    out = tmp_path / "out"
    output.write_out_folder(out, outcome)
    assert (out / control.path).read_text(encoding="utf-8") == outcome.control_diffs[control.rabbit_id]
    entries = json.loads((out / "controls/rabbits.json").read_text(encoding="utf-8"))["rabbits"]
    assert len(entries) == 1 and "unverified" in entries[0]["description"]
    assert json.loads((out / "rabbits.json").read_text(encoding="utf-8")) == {"rabbits": []}


def test_write_order_and_rabbits_json_last(tmp_path, monkeypatch):
    r = _rabbit(1, "AC-1", 1)
    o = _outcome([r])
    o.witnesses = {"witnesses/test_w1.py": b"w"}
    o.rejected_diffs = {"p1-AC-1-r2": _diff("c")}
    o.controls = [_control("ctl-loud-1", "loud")]
    o.control_diffs = {"ctl-loud-1": _diff("e")}
    out = tmp_path / "out"
    written = [Path(p).relative_to(out).as_posix() for p in output.write_out_folder(out, o)]
    assert written == [
        "p1-AC-1-r1.diff",
        "witnesses/test_w1.py",
        "rejected/p1-AC-1-r2.diff",
        "controls/ctl-loud-1.diff",
        "controls/rabbits.json",
        "rabbits.json",
    ]

    # A crash before the last write leaves no rabbits.json.
    out2 = tmp_path / "out2"
    real = outfiles.write_bytes_file

    def boom(path, data):
        if Path(path).parent.name == "controls":
            raise OSError("disk full")
        real(path, data)

    monkeypatch.setattr(outfiles, "write_bytes_file", boom)
    with pytest.raises(OSError):
        output.write_out_folder(out2, o)
    assert (out2 / "p1-AC-1-r1.diff").is_file()
    assert not (out2 / "rabbits.json").exists()


def test_empty_run_writes_empty_manifest_and_creates_folder_at_first_write(tmp_path):
    out = tmp_path / "deep" / "out"
    assert not out.exists()
    written = output.write_out_folder(out, PlantOutcome())
    assert json.loads((out / "rabbits.json").read_text(encoding="utf-8")) == {"rabbits": []}
    assert written == [str(out / "rabbits.json")]
    assert _top_diffs(out) == set()


def test_unsafe_input_creates_nothing(tmp_path):
    o = _outcome([])
    o.witnesses = {"witnesses/../evil.py": b"x"}
    out = tmp_path / "out"
    with pytest.raises(ValueError):
        output.write_out_folder(out, o)
    assert not out.exists()


def test_description_is_cut_and_single_line(tmp_path):
    long = "x" * 500
    r = _rabbit(1, "AC-1", 1, situation=long)
    r2 = _rabbit(1, "AC-1", 2, situation="line one\r\nline two\nthree")
    out = tmp_path / "out"
    output.write_out_folder(out, _outcome([r, r2]))
    entries = json.loads((out / "rabbits.json").read_text(encoding="utf-8"))["rabbits"]
    assert len(entries[0]["description"]) == 300
    assert entries[0]["description"].startswith("change_binary_operator: xxx")
    assert "\r" not in entries[1]["description"] and "\n" not in entries[1]["description"]
    assert entries[1]["description"] == "change_binary_operator: line one line two three"
    assert set(entries[0]) == {"diff", "criterion", "description"}


def test_write_record_only_writes_only_the_record(tmp_path):
    from redrabbit.planter import plantrecord

    class _Rec:
        pass

    out = tmp_path / "out"
    calls = []
    orig = plantrecord.dumps
    plantrecord.dumps = lambda rec: calls.append(rec) or '{"version": 1}\n'
    try:
        path = output.write_record_only(out, _Rec())
    finally:
        plantrecord.dumps = orig
    assert path == out / "planter-record.json"
    assert sorted(p.name for p in out.iterdir()) == ["planter-record.json"]


def test_manifest_text_and_write_diff(tmp_path):
    text = output.manifest_text([ManifestEntry("a.diff", "AC-1", "d")])
    assert text.endswith("\n") and "\r" not in text
    assert json.loads(text) == {"rabbits": [{"diff": "a.diff", "criterion": "AC-1", "description": "d"}]}
    p = tmp_path / "a.diff"
    output.write_diff(p, "a\r\nb")
    assert p.read_bytes() == b"a\r\nb"


# ------------------------------------------------------------------ properties

_POS_K = st.sets(
    st.tuples(st.integers(1, 6), st.integers(1, 4)), min_size=1, max_size=8
)
_SHAPE = st.sampled_from(["change_binary_operator", "missing_raise", "other"])
_SITUATION = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
    min_size=1,
    max_size=400,
)


@settings(max_examples=10, deadline=None)
@given(pairs=_POS_K, shape=_SHAPE, situation=_SITUATION)
def test_property_8_written_manifest_loads_with_unchanged_loader(pairs, shape, situation, repo):
    # Feature: planter, Property 8: the written manifest loads with the slice loader unchanged
    # **Validates: Requirements 6.7, 11.1, 11.6, 11.8, 16.4**
    rabbits = [_rabbit(pos, f"AC-{pos}", k, shape, situation) for pos, k in sorted(pairs)]
    with tempfile.TemporaryDirectory(prefix="rr-p8-") as d:
        out = Path(d) / "out"
        output.write_out_folder(out, _outcome(rabbits))
        loaded = load_rabbits(out, repo, _criteria(sorted({r.promise_id for r in rabbits})))
        assert [c.rabbit_id for c, _ in loaded] == [r.rabbit_id for r in rabbits]
        for (c, _), r in zip(loaded, rabbits):
            assert c.promise_id == r.promise_id
            assert "\n" not in c.claim and "\r" not in c.claim and len(c.claim) <= 300


@settings(max_examples=100, deadline=None)
@given(text=st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=300))
def test_property_9_diff_is_written_byte_for_byte(text):
    # Feature: planter, Property 9: a diff is written byte for byte
    # **Validates: Requirements 11.3, 16.5**
    mixed = text.replace("a", "\r\n") + "\r\n-x\r\n+y\n"
    with tempfile.TemporaryDirectory(prefix="rr-p9-") as d:
        r = _rabbit(1, "AC-1", 1)
        o = _outcome([r])
        o.rabbit_diffs[r.rabbit_id] = mixed
        output.write_out_folder(Path(d) / "out", o)
        assert (Path(d) / "out" / f"{r.rabbit_id}.diff").read_bytes() == mixed.encode("utf-8")


@settings(max_examples=100, deadline=None)
@given(
    pairs=_POS_K,
    extra=st.sets(st.tuples(st.integers(1, 6), st.integers(5, 9)), max_size=6),
    n_ctl=st.integers(0, 2),
    n_bad_ctl=st.integers(0, 2),
    slot_files=st.booleans(),
)
def test_property_1_writer_never_lists_a_non_rabbit(pairs, extra, n_ctl, n_bad_ctl, slot_files):
    # Feature: planter, Property 1: only proven rabbits reach rabbits.json and the top level
    # **Validates: Requirements 11.5, 11.8, 13.8, 16.7**
    rabbits = [_rabbit(pos, f"AC-{pos}", k) for pos, k in sorted(pairs)]
    o = _outcome(rabbits)
    refused = [f"p{pos}-AC-{pos}-r{k}" for pos, k in sorted(extra)]
    o.rejected_diffs = {rid: _diff(rid) for rid in refused}
    if slot_files:
        o.rejected_files = {f"{rid}/pkg/m.py": b"x" for rid in refused}
    o.controls = [_control(f"ctl-loud-{i}", "loud") for i in range(1, n_ctl + 1)]
    o.control_diffs = {c.rabbit_id: _diff(c.rabbit_id) for c in o.controls}
    for i in range(1, n_bad_ctl + 1):
        o.controls.append(_control(f"ctl-clean-{i}", "clean", valid=False))
        o.rejected_diffs[f"ctl-clean-{i}"] = _diff("bad")
    with tempfile.TemporaryDirectory(prefix="rr-p1-") as d:
        out = Path(d) / "out"
        output.write_out_folder(out, o)
        names = {r.rabbit_id + ".diff" for r in rabbits}
        assert _top_diffs(out) == names
        listed = json.loads((out / "rabbits.json").read_text(encoding="utf-8"))["rabbits"]
        assert {e["diff"] for e in listed} == names
        assert len(listed) == len(rabbits)
        assert not any(e["diff"].startswith("ctl-") for e in listed)
        assert (out / "controls").exists() == (n_ctl > 0)
