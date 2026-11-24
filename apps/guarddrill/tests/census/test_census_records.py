"""Tests of guarddrill.census.records (requirements 7.2, 10.1 to 10.6)."""

from __future__ import annotations

import hashlib
import json
import os
import re

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import CENSUS_MAX_CASES_PER_REPO, REASON_CODES
from guarddrill.census.counts import LabelCounts
from guarddrill.census.listfile import Entry, label_for
from guarddrill.census.records import (
    CensusRecord,
    RecordError,
    RecordWriteError,
    TerminalRecord,
    commitment,
    decode_record,
    encode_record,
    new_salt,
    write_record,
)

SHA = "a" * 40
SALT = "0" * 64


def _entry(i=1, hooks=None, licence="MIT"):
    return Entry(
        url=f"https://example.invalid/o/r{i}",
        sha=SHA,
        licence=licence,
        chosen="2026-01-02",
        git_hooks_dir=hooks,
    )


def _counts():
    return LabelCounts(
        classes={"push": {"HELD": 2, "LET THROUGH": 1}},
        layers=("hook",),
        rules_per_layer={"hook": 1},
        findings={},
        named_failure_classes={"parse_failopen": False},
        facts=({"rule_id": "R1", "exit_code": 0},),
    )


def _record(labels):
    return CensusRecord(
        version=1,
        started="2026-01-01T00:00:00Z",
        ended="2026-01-01T00:01:00Z",
        platform="linux",
        python_version="3.12.0",
        git_version="2.43.0",
        isolation={"backend": "bwrap", "self_test": "passed"},
        list_sha256="b" * 64,
        salt=SALT,
        constants={"CENSUS_MAX_CASES_PER_REPO": CENSUS_MAX_CASES_PER_REPO},
        listed=len(labels),
        partial=False,
        unselected=[],
        labels=labels,
    )


def _terminal(i=1, drilled=True):
    t = TerminalRecord.begin(label_for(i), _entry(i, hooks="hooks"), SALT)
    t.record_guard_file_facts({"folders": {".kiro/hooks": {"files": 1}}})
    t.add_not_drilled({"path": "x.json", "reason": "guard file too large"})
    if drilled:
        t.set_counts(_counts())
    else:
        t.add_reason("clone failed")
    t.finalise()
    return t


def test_commitment_is_sha256_of_the_four_lines():
    expected = hashlib.sha256(f"{SALT}\nC01\nu\n{SHA}".encode("utf-8")).hexdigest()
    assert commitment(SALT, "C01", "u", SHA) == expected


def test_salt_is_64_lowercase_hex():
    assert re.fullmatch(r"[0-9a-f]{64}", new_salt())
    assert new_salt() != new_salt()


def test_reasons_append_once_and_never_mask():
    t = TerminalRecord.begin("C01", _entry(), SALT)
    t.add_reason("guard file too large")
    t.add_reason("no guard found")
    t.add_reason("guard file too large")
    assert t.reasons == ["guard file too large", "no guard found"]
    with pytest.raises(ValueError):
        t.add_reason("made up")


def test_finalise_once_and_state_rules():
    t = TerminalRecord.begin("C01", _entry(), SALT)
    t.finalise()
    assert t.state == "DID NOT RUN" and t.reasons == ["other"]
    with pytest.raises(RuntimeError):
        t.finalise()
    assert _terminal(2).state == "drilled"
    assert _terminal(3, drilled=False).reasons == ["clone failed"]


def test_begin_copies_entry_facts():
    t = TerminalRecord.begin("C01", _entry(hooks="h", licence="none"), SALT)
    assert t.has_git_hooks_dir and not t.copying_allowed
    assert t.commitment == commitment(SALT, "C01", t.url, t.sha)


def test_round_trip_and_canonical_form():
    rec = _record([_terminal(1), _terminal(2, drilled=False)])
    text = encode_record(rec)
    assert text.endswith("}\n") and not text.endswith("\n\n") and "\r" not in text
    assert text == json.dumps(json.loads(text), sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    assert decode_record(text.encode("utf-8")) == rec


@pytest.mark.parametrize(
    "mutate,path",
    [
        (lambda d: d.update(version=2), "version"),
        (lambda d: d.update(salt="XYZ"), "salt"),
        (lambda d: d.update(extra=1), "extra"),
        (lambda d: d["labels"][1].update(state="weird"), "labels[1].state"),
        (lambda d: d["labels"][1].update(reasons=["nope"]), "labels[1].reasons[0]"),
        (lambda d: d["labels"][0]["counts"]["classes"]["push"].update(HELD=-1), "labels[0].counts.classes.push.HELD"),
        (lambda d: d["labels"][0].pop("commitment"), "labels[0].commitment"),
    ],
)
def test_decode_names_the_first_faulty_key(mutate, path):
    doc = json.loads(encode_record(_record([_terminal(1), _terminal(2, drilled=False)])))
    mutate(doc)
    with pytest.raises(RecordError) as err:
        decode_record(json.dumps(doc))
    assert err.value.path == path


def test_decode_rejects_bad_bytes():
    for data in (b"\xff", b"[]", b"{", b"\xef\xbb\xbf{}"):
        with pytest.raises(RecordError):
            decode_record(data)


def test_write_record_replaces_and_reads_back(tmp_path):
    path = tmp_path / "census-record.json"
    rec = _record([_terminal(1)])
    write_record(path, rec)
    assert decode_record(path.read_bytes()) == rec
    assert not path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert not (tmp_path / "census-record.json.new").exists()


def test_write_failure_leaves_earlier_file_unchanged(tmp_path, monkeypatch):
    path = tmp_path / "census-record.json"
    write_record(path, _record([_terminal(1)]))
    before = path.read_bytes()

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("guarddrill.textutil.atomic_write", boom)
    with pytest.raises(RecordWriteError) as err:
        write_record(path, _record([_terminal(2)]))
    assert str(path) in str(err.value)
    assert path.read_bytes() == before


def test_read_back_mismatch_leaves_earlier_file_unchanged(tmp_path, monkeypatch):
    path = tmp_path / "census-record.json"
    write_record(path, _record([_terminal(1)]))
    before = path.read_bytes()
    real = os.replace
    monkeypatch.setattr(
        "guarddrill.textutil.atomic_write",
        lambda p, text: open(p, "w", encoding="utf-8").write(text[:-5]),
    )
    with pytest.raises(RecordWriteError):
        write_record(path, _record([_terminal(2)]))
    assert os.replace is real and path.read_bytes() == before
    assert not (tmp_path / "census-record.json.new").exists()


@settings(max_examples=25, deadline=None)
@given(
    n=st.integers(1, 6),
    reasons=st.lists(st.sampled_from(REASON_CODES), unique=True, min_size=1, max_size=4),
    partial=st.booleans(),
)
def test_round_trip_property(n, reasons, partial):
    labels = []
    for i in range(1, n + 1):
        t = TerminalRecord.begin(label_for(i), _entry(i), SALT)
        for r in reasons:
            t.add_reason(r)
        t.finalise()
        labels.append(t)
    rec = _record(labels)
    rec.partial = partial
    assert decode_record(encode_record(rec)) == rec
