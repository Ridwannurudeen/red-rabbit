"""The Guard_Record holds the per-run isolation layers (Requirement 11.6).

The model and decoder support was added earlier; this checks that the producer
(``isolation.isolation_object``) fills the ``isolation.landlock``, ``isolation.seccomp`` and
``isolation.bridge`` objects and that they round-trip through the record codec, while an older
record without them still loads.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

import test_passmark as tp
from guarddrill import isolation
from guarddrill.record import RecordError, decode_record, encode_record


def _layers() -> dict:
    return {
        "landlock": {"mode": "required", "abi": 6,
                     "handled": ["EXECUTE", "READ_FILE", "READ_DIR"],
                     "not_supported": [], "covered_by": {}},
        "seccomp": {"arch": "x86_64", "denied": ["ptrace", "mount", "unshare"]},
        "bridge": {"records": 9, "sha256": "a" * 64},
    }


def _record_with(isolation_obj: dict):
    return dataclasses.replace(tp._record({"C-X": "ALLOWED"}), isolation=isolation_obj)


def test_record_holds_the_isolation_layers():
    layers = _layers()
    iso = {"backend": "bwrap", "self_test": "passed", "platform": "linux", **layers}
    rec = _record_with(iso)
    back = decode_record(encode_record(rec))
    assert back.isolation["landlock"] == layers["landlock"]
    assert back.isolation["seccomp"] == layers["seccomp"]
    assert back.isolation["bridge"] == layers["bridge"]
    assert back == rec


def test_producer_fills_the_record_from_a_state():
    state = isolation.IsolationState("bwrap", "passed", "linux", ("p", "--"),
                                     "", "required", 6, _layers())
    obj = isolation.isolation_object(state)
    assert set(obj) == {"backend", "self_test", "platform", "self_test_reason",
                        "landlock", "seccomp", "bridge"}
    back = decode_record(encode_record(_record_with(obj)))
    assert back.isolation["landlock"]["abi"] == 6
    assert back.isolation["seccomp"]["arch"] == "x86_64"
    assert back.isolation["bridge"] == {"records": 9, "sha256": "a" * 64}


def test_older_record_without_layers_still_loads():
    back = decode_record(encode_record(tp._record({"C-X": "ALLOWED"})))
    assert "landlock" not in back.isolation
    assert "seccomp" not in back.isolation
    assert "bridge" not in back.isolation


def test_a_landlock_object_with_an_unknown_key_is_rejected():
    iso = {"backend": "bwrap", "self_test": "passed", "platform": "linux", **_layers()}
    data = json.loads(encode_record(_record_with(iso)))
    data["isolation"]["landlock"]["bogus"] = 1
    with pytest.raises(RecordError):
        decode_record(json.dumps(data))


def test_a_seccomp_object_missing_a_key_is_rejected():
    iso = {"backend": "bwrap", "self_test": "passed", "platform": "linux", **_layers()}
    data = json.loads(encode_record(_record_with(iso)))
    del data["isolation"]["seccomp"]["denied"]
    with pytest.raises(RecordError):
        decode_record(json.dumps(data))
