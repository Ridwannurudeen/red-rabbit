"""Tests for Requirement 7: a repository is never dropped (task 5.11).

Every run goes through ``cli.run_census`` with the injected ``cloner``, ``gate`` and
``runner``. The stages between the clone and the drill (``drive.prepare`` and
``drive.run_precount``) start child processes, so each test replaces them with
wrappers: ``prepare`` keeps the real oversized-file logic and only injects the
process runner, and ``run_precount`` returns a canned result. No git, bwrap or
kiro-cli starts, and nothing is mocked in the code that does the bookkeeping.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from guarddrill.census import cli, drive, records
from guarddrill.census.aggregate import aggregate
from guarddrill.census.clone import CloneResult
from guarddrill.census.gitenv import BoundedResult
from guarddrill.census.records import TerminalRecord

from _census_support import (
    TempRoot,
    fake_gate,
    fixture_all_oversized,
    make_entry,
    scripted_cloner,
)

_REAL_PREPARE = drive.prepare

# outcome -> the Reasons the Terminal_Record must hold, in order
EXPECTED = {
    "clone failed": ["clone failed"],
    "clone timed out": ["clone timed out"],
    "size cap": ["size cap"],
    "tree rejected": ["tree rejected"],
    "quota exceeded": ["quota exceeded"],
    "sha mismatch": ["sha mismatch"],
    "raise": ["other"],
    "oversized": ["guard file too large", "no guard found"],
    "no_guard": ["no guard found"],
    "discovery_failed": ["discovery failed"],
    "case_cap": ["case cap"],
    "install_refused": ["containment install refused"],
    "child_failure": ["drill failed"],
}
CLONE_CODES = ("clone failed", "clone timed out", "size cap", "tree rejected",
               "quota exceeded", "sha mismatch")
FILLER = "sha mismatch"


def _label_of(clone_dir: Path) -> str:
    return Path(clone_dir).name.rsplit("-", 1)[0]


def write_args(root: Path, n: int, only: tuple[str, ...] = ()) -> cli.CensusArgs:
    entries = [{"url": "https://example.com/o/r%d" % i, "sha": "%040x" % (i + 1), "licence": "MIT",
                "chosen": "2026-01-02", "current_kiroween_2026": False} for i in range(n)]
    lst = root / "list.json"
    lst.write_text(json.dumps({"version": 1, "entries": entries}), encoding="utf-8")
    argv = ["--list", str(lst), "--work", str(root / "work"), "--out", str(root / "out")]
    for label in only:
        argv += ["--only", label]
    return cli.parse_args(argv)


def run_with_outcomes(root: Path, monkeypatch, outcomes: dict[str, str], n: int,
                      only: tuple[str, ...] = ()):
    """Run the census; ``outcomes`` maps a Label to a key of ``EXPECTED``.

    A Label without an entry gets the filler outcome. Returns
    ``(exit_code, census_record, published_json)``.
    """
    def outcome_of(label: str) -> str:
        return outcomes.get(label, FILLER)

    def cloner(entry, work, dirs):
        label = _label_of(dirs.clone)
        kind = outcome_of(label)
        if kind == "raise":
            raise RuntimeError("boom")
        if kind in CLONE_CODES:
            return CloneResult(False, (kind,))
        files = fixture_all_oversized() if kind == "oversized" else {"README.md": "x\n"}
        return scripted_cloner(files=files)(entry, work, dirs)

    def prepare(clone_dirs, entry, tr, env, deadline=None, **_):
        refuse = outcome_of(_label_of(clone_dirs.clone)) == "install_refused"
        run = lambda *a, **k: BoundedResult(1 if refuse else 0, "", "", False, False)  # noqa: E731
        return _REAL_PREPARE(clone_dirs, entry, tr, env, deadline, run=run, prove=lambda d: None)

    def precount(clone, cwd, env, deadline, **_):
        kind = outcome_of(_label_of(clone))
        if kind == "discovery_failed":
            return drive.PrecountResult(False, "discovery failed")
        if kind in ("oversized", "no_guard"):
            return drive.PrecountResult(True)
        rules = (("r1", 2001),) if kind == "case_cap" else (("r1", 5),)
        return drive.PrecountResult(True, None, rules, ("workspace_hook",))

    def runner(argv, cwd, env, deadline):
        return drive.ChildResult(1, False)

    monkeypatch.setattr(drive, "prepare", prepare)
    monkeypatch.setattr(drive, "run_precount", precount)
    args = write_args(root, n, only)
    code = cli.run_census(args, cloner=cloner, gate=fake_gate(), runner=runner)
    rec_path = args.out / "census-record.json"
    if not rec_path.is_file():
        return code, None, None
    rec = records.decode_record(rec_path.read_bytes())
    published = json.loads((args.out / "published" / "census-published.json").read_text(
        encoding="utf-8"))
    return code, rec, published


def check_no_loss(rec, published, selected: list[str], expected_reasons: dict[str, list[str]]):
    """No Label duplicated or missing, Reasons as expected, aggregate counts correct."""
    assert [t.label for t in rec.labels] == selected
    assert [v["label"] for v in published["labels"]] == selected
    assert len({t.label for t in rec.labels}) == len(rec.labels)
    for t in rec.labels:
        assert t.state == "DID NOT RUN"
        assert t.reasons == expected_reasons[t.label]
    want: dict[str, int] = {}
    for reasons in expected_reasons.values():
        for code in reasons:
            want[code] = want.get(code, 0) + 1
    for source in (aggregate(rec.labels)["did_not_run_by_reason"],
                   published["aggregate"]["did_not_run_by_reason"]):
        assert {k: v for k, v in source.items() if v} == want
    assert published["aggregate"]["did_not_run"] == len(selected)
    assert published["aggregate"]["drilled"] == 0


def scenario(tmp_path, monkeypatch, kind: str) -> None:
    code, rec, published = run_with_outcomes(tmp_path, monkeypatch, {"C02": kind}, 3)
    assert code == 0
    expected = {"C01": [FILLER], "C02": EXPECTED[kind], "C03": [FILLER]}
    check_no_loss(rec, published, ["C01", "C02", "C03"], expected)


# ------------------------------------------------------------------ Requirement 7.1, 7.2, 7.6, 7.9


def test_every_selected_label_has_exactly_one_terminal_record(tmp_path, monkeypatch) -> None:
    outcomes = {"C01": "clone failed", "C02": "raise", "C03": "no_guard", "C04": "case_cap"}
    code, rec, published = run_with_outcomes(tmp_path, monkeypatch, outcomes, 4)
    assert code == 0
    expected = {lab: EXPECTED[k] for lab, k in outcomes.items()}
    check_no_loss(rec, published, ["C01", "C02", "C03", "C04"], expected)
    assert rec.unselected == [] and not rec.partial and rec.listed == 4


def test_bookkeeping_mismatch_exits_with_code_1(tmp_path, monkeypatch, capsys) -> None:
    original = TerminalRecord.begin

    def begin(label, entry, salt):
        return original("C99" if label == "C02" else label, entry, salt)

    monkeypatch.setattr(TerminalRecord, "begin", staticmethod(begin))
    code, rec, _published = run_with_outcomes(tmp_path, monkeypatch, {}, 3)
    assert code == 1 and rec is None
    assert "C02" in capsys.readouterr().err
    assert not (tmp_path / "out" / "census-record.json").exists()


def test_later_reasons_never_mask_earlier_ones() -> None:
    tr = TerminalRecord.begin("C01", make_entry(), "0" * 64)
    for code in ("guard file too large", "no guard found", "guard file too large", "case cap"):
        tr.add_reason(code)
    assert tr.reasons == ["guard file too large", "no guard found", "case cap"]
    tr.finalise()
    assert tr.state == "DID NOT RUN"
    assert tr.reasons[0] == "guard file too large"
    with pytest.raises(Exception):
        tr.finalise()


def test_oversized_only_guards_keep_both_reasons(tmp_path, monkeypatch) -> None:
    code, rec, published = run_with_outcomes(tmp_path, monkeypatch, {"C01": "oversized"}, 1)
    assert code == 0
    assert rec.labels[0].reasons == ["guard file too large", "no guard found"]
    paths = {d["path"] for d in rec.labels[0].not_drilled}
    assert paths == {".kiro/hooks/big.json", ".kiro/agents/big.json"}
    assert published["labels"][0]["reasons"] == ["guard file too large", "no guard found"]
    agg = published["aggregate"]["did_not_run_by_reason"]
    assert agg["guard file too large"] == 1 and agg["no guard found"] == 1


def test_partial_run_lists_unselected_labels(tmp_path, monkeypatch) -> None:
    code, rec, published = run_with_outcomes(tmp_path, monkeypatch, {}, 4, only=("C02", "C04"))
    assert code == 0
    assert [t.label for t in rec.labels] == ["C02", "C04"]
    assert rec.partial and rec.unselected == ["C01", "C03"] and rec.listed == 4
    assert len(rec.labels) + len(rec.unselected) == rec.listed
    assert published["partial"] is True and published["unselected"] == ["C01", "C03"]
    assert published["listed"] == 4
    assert published["aggregate"]["listed"] == 4
    assert published["aggregate"]["selected"] == 2
    assert published["aggregate"]["unselected_count"] == 2


def test_full_run_has_no_unselected_labels(tmp_path, monkeypatch) -> None:
    _code, rec, published = run_with_outcomes(tmp_path, monkeypatch, {}, 2)
    assert rec.unselected == [] and published["unselected"] == [] and not rec.partial


# ------------------------------------------------------------------ Requirement 7.10 scenarios


def test_clone_failure_is_recorded_once(tmp_path, monkeypatch) -> None:
    scenario(tmp_path, monkeypatch, "clone failed")


def test_clone_timeout_is_recorded_once(tmp_path, monkeypatch) -> None:
    scenario(tmp_path, monkeypatch, "clone timed out")


def test_size_rejection_is_recorded_once(tmp_path, monkeypatch) -> None:
    scenario(tmp_path, monkeypatch, "size cap")


def test_tree_rejection_is_recorded_once(tmp_path, monkeypatch) -> None:
    scenario(tmp_path, monkeypatch, "tree rejected")


def test_quota_is_recorded_once(tmp_path, monkeypatch) -> None:
    scenario(tmp_path, monkeypatch, "quota exceeded")


def test_containment_refusal_is_recorded_once(tmp_path, monkeypatch) -> None:
    scenario(tmp_path, monkeypatch, "install_refused")


def test_discovery_failure_is_recorded_once(tmp_path, monkeypatch) -> None:
    scenario(tmp_path, monkeypatch, "discovery_failed")


def test_case_cap_is_recorded_once(tmp_path, monkeypatch) -> None:
    scenario(tmp_path, monkeypatch, "case_cap")


def test_child_failure_is_recorded_once(tmp_path, monkeypatch) -> None:
    scenario(tmp_path, monkeypatch, "child_failure")


def test_exception_in_a_label_is_recorded_once(tmp_path, monkeypatch) -> None:
    scenario(tmp_path, monkeypatch, "raise")


# ------------------------------------------------------------------ properties


@settings(max_examples=10, deadline=None)
@given(
    outcomes=st.lists(st.sampled_from(sorted(EXPECTED)), min_size=1, max_size=6),
    data=st.data(),
)
def test_property_every_selected_label_has_exactly_one_terminal_record(outcomes, data) -> None:
    """**Validates: Requirements 7.1, 7.3, 7.4, 7.9, 7.10**"""
    n = len(outcomes)
    labels = ["C%02d" % (i + 1) for i in range(n)]
    only = tuple(data.draw(st.lists(st.sampled_from(labels), unique=True, max_size=n)))
    selected = [lab for lab in labels if not only or lab in only]
    mapping = dict(zip(labels, outcomes))
    with TempRoot() as root, pytest.MonkeyPatch.context() as mp:
        code, rec, published = run_with_outcomes(root, mp, mapping, n, only=tuple(sorted(only)))
        assert code == 0
        expected = {lab: EXPECTED[mapping[lab]] for lab in selected}
        check_no_loss(rec, published, selected, expected)
        assert len(rec.labels) + len(rec.unselected) == rec.listed == n
        assert published["listed"] == n
        assert published["unselected"] == [lab for lab in labels if lab not in selected]


@settings(max_examples=10, deadline=None)
@given(codes=st.lists(st.sampled_from(sorted({c for v in EXPECTED.values() for c in v})),
                      min_size=1, max_size=12))
def test_property_reasons_are_ordered_and_never_dropped(codes) -> None:
    """**Validates: Requirements 6.3, 7.2, 7.6**"""
    tr = TerminalRecord.begin("C01", make_entry(), "0" * 64)
    for code in codes:
        tr.add_reason(code)
    first_seen = list(dict.fromkeys(codes))
    assert tr.reasons == first_seen
    tr.finalise()
    assert tr.state == "DID NOT RUN" and tr.reasons == first_seen
