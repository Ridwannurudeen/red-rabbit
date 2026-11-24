"""Tests of guarddrill.census.verify (requirements 12.1 to 12.6)."""

from __future__ import annotations

import copy
import json

import pytest

from guarddrill.census import CENSUS_MAX_CASES_PER_REPO, CENSUS_TRUSTED_PATH
from guarddrill.census.counts import LabelCounts
from guarddrill.census.listfile import Entry, canonical_json, label_for
from guarddrill.census.publish import (
    PUBLISHED_JSON,
    TABLE_TXT,
    build_view,
    write_published,
)
from guarddrill.census.records import (
    CensusRecord,
    TerminalRecord,
    commitment,
    encode_record,
)
from guarddrill.census.verify import _aggregate_mismatch, main, verify

SALT = "0" * 64
URL = "https://example.invalid/secret-owner/secret-repo"
SHA = "a" * 40


def _terminal(i, drilled=True):
    t = TerminalRecord.begin(
        label_for(i),
        Entry(url=URL + str(i), sha=SHA, licence="MIT", chosen="2026-01-02",
              current_kiroween_2026=False, git_hooks_dir=None),
        SALT,
    )
    if drilled:
        t.set_counts(
            LabelCounts(
                classes={"push": {"HELD": 2, "LET THROUGH": 1}},
                layers=("workspace_hook",),
                rules_per_layer={"workspace_hook": 1},
                named_failure_classes={"parse_failopen": True},
            )
        )
    else:
        t.add_reason("clone failed")
    t.finalise()
    return t


def _record():
    labels = [_terminal(1), _terminal(2), _terminal(3, drilled=False)]
    return CensusRecord(
        version=1, started="2026-01-01T00:00:00Z", ended="2026-01-01T00:01:00Z",
        platform="linux", python_version="3.12.0", git_version="2.43.0",
        isolation={"backend": "bwrap", "self_test": "passed"},
        list_sha256="b" * 64, salt=SALT,
        constants={"CENSUS_MAX_CASES_PER_REPO": CENSUS_MAX_CASES_PER_REPO,
                   "CENSUS_TRUSTED_PATH": CENSUS_TRUSTED_PATH},
        listed=3, partial=False, unselected=[], labels=labels,
    )


def _write(tmp_path, rec):
    pub = tmp_path / "pub"
    pub.mkdir(exist_ok=True)
    write_published(pub, build_view(rec))
    path = tmp_path / "census-record.json"
    path.write_bytes(encode_record(rec).encode("utf-8"))
    return path, pub


def test_untouched_outputs_verify(tmp_path, capsys):
    path, pub = _write(tmp_path, _record())
    assert verify(path, pub) is None
    assert main(["--record", str(path), "--published", str(pub)]) == 0


def test_verifier_detects_every_tampered_number(tmp_path, capsys):
    path, pub = _write(tmp_path, _record())
    view_path = pub / PUBLISHED_JSON
    original = view_path.read_bytes()

    doc = json.loads(original)
    doc["aggregate"]["drilled"] += 1
    view_path.write_bytes(canonical_json(doc).encode("utf-8"))
    failure = verify(path, pub)
    assert failure is not None and failure.check == "view"

    view_path.write_bytes(original)
    table = pub / TABLE_TXT
    table.write_bytes(table.read_bytes().replace(b"Drilled: 2", b"Drilled: 3"))
    failure = verify(path, pub)
    assert failure is not None and failure.check == "table"

    # A wrong Salt in the record breaks the Commitments, and the output stays clean.
    rec = _record()
    rec.labels[1].commitment = commitment("1" * 64, "C02", rec.labels[1].url, SHA)
    bad = tmp_path / "bad.json"
    bad.write_bytes(encode_record(rec).encode("utf-8"))
    pub2 = tmp_path / "pub2"
    pub2.mkdir()
    write_published(pub2, build_view(rec))
    failure = verify(bad, pub2)
    assert failure is not None and failure.check == "commitment" and failure.label == "C02"
    assert main(["--record", str(bad), "--published", str(pub2)]) == 1
    out = capsys.readouterr().out
    for secret in ("secret-owner", SHA, SALT):
        assert secret not in out
    assert "C02" in out


def test_aggregate_cell_must_equal_label_sums():
    rec = _record()
    view = build_view(rec)
    assert _aggregate_mismatch(view, rec) is None
    bad = copy.deepcopy(view)
    bad["aggregate"]["by_class"]["push"]["HELD"] += 1
    assert _aggregate_mismatch(bad, rec) == "by_class"
    bad = copy.deepcopy(view)
    bad["aggregate"]["did_not_run_by_reason"]["clone failed"] = 5
    assert _aggregate_mismatch(bad, rec) == "did_not_run_by_reason"


def test_verifier_rejects_duplicate_and_missing_labels(tmp_path):
    rec = _record()
    rec.listed = 4  # a missing Label
    path, pub = _write(tmp_path, rec)
    failure = verify(path, pub)
    assert failure is not None and failure.check == "labels"

    doc = json.loads(encode_record(_record()))
    doc["labels"][1]["label"] = "C01"  # a duplicate Label
    dup = tmp_path / "dup.json"
    dup.write_bytes(canonical_json(doc).encode("utf-8"))
    ok = tmp_path / "ok"
    ok.mkdir()
    _path2, pub2 = _write(ok, _record())
    failure = verify(dup, pub2)
    assert failure is not None and failure.check == "labels"


def test_extra_or_missing_file_fails(tmp_path):
    path, pub = _write(tmp_path, _record())
    (pub / "extra.txt").write_text("x", encoding="utf-8")
    assert verify(path, pub).check == "files"
    (pub / "extra.txt").unlink()
    (pub / TABLE_TXT).unlink()
    assert verify(path, pub).check == "files"
