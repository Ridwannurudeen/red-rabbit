"""The clean control round: read from the committed controls folder and checked against evidence.json (task 8.3).

The tests use the real committed folder and record, and copies of the folder with one fault each.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from _report_support import temp_folder
from redrabbit.inputs import InputError
from redrabbit.records import drill_record_from_dict
from redrabbit.report.controls import load_controls

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "apps" / "line" / "exhibit-self" / "controls"
RECORD = ROOT / "apps" / "line" / "exhibit-self" / "results-controls" / "drill-record.json"


@pytest.fixture(scope="module")
def record():
    return drill_record_from_dict(json.loads(RECORD.read_text(encoding="utf-8")))


@pytest.fixture
def copy():
    with temp_folder("rr-controls-") as tmp:
        target = tmp / "controls"
        shutil.copytree(FOLDER, target, ignore=shutil.ignore_patterns("__pycache__"))
        yield target


def _edit_evidence(folder: Path, change) -> None:
    path = folder / "evidence.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    change(document["controls"])
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8", newline="\n")


def test_the_committed_controls_are_admitted_in_manifest_order(record):
    rounds = load_controls(FOLDER, record)
    assert [r.rabbit_id for r in rounds] == [f"ctl-clean-{n}" for n in range(1, 9)]
    by_id = {r.rabbit_id: r for r in record.rabbits}
    for item in rounds:
        assert item.patch == by_id[item.rabbit_id].patch
        assert item.promise_id == by_id[item.rabbit_id].promise_id
        assert (FOLDER / (item.rabbit_id + ".diff")).read_text(encoding="utf-8") == item.patch


def test_a_diff_that_differs_from_the_record_is_refused_naming_the_control(copy, record):
    path = copy / "ctl-clean-4.diff"
    path.write_text(path.read_text(encoding="utf-8") + " \n", encoding="utf-8", newline="\n")
    with pytest.raises(InputError, match="ctl-clean-4"):
        load_controls(copy, record)


def test_a_control_that_is_not_verified_is_refused(copy, record):
    _edit_evidence(copy, lambda c: c["ctl-clean-2"].update(semantic_status="unverified"))
    with pytest.raises(InputError, match="ctl-clean-2.*verified"):
        load_controls(copy, record)


@pytest.mark.parametrize("value", [1, 0.5, True, None, "0"])
def test_a_control_whose_documents_differ_is_refused(copy, record, value):
    _edit_evidence(copy, lambda c: c["ctl-clean-5"]["checks"].update(documents_different=value))
    with pytest.raises(InputError, match="ctl-clean-5"):
        load_controls(copy, record)


def test_a_control_with_no_evidence_entry_is_refused(copy, record):
    _edit_evidence(copy, lambda c: c.pop("ctl-clean-7"))
    with pytest.raises(InputError, match="ctl-clean-7"):
        load_controls(copy, record)


def test_a_criterion_that_disagrees_with_the_record_is_refused(copy, record):
    _edit_evidence(copy, lambda c: c["ctl-clean-1"].update(criterion="AC-1"))
    with pytest.raises(InputError, match="ctl-clean-1"):
        load_controls(copy, record)


def test_a_folder_that_lacks_a_control_of_the_record_is_refused(copy, record):
    (copy / "ctl-clean-8.diff").unlink()
    with pytest.raises(InputError):
        load_controls(copy, record)


def test_a_missing_evidence_file_or_folder_is_refused(copy, record):
    (copy / "evidence.json").unlink()
    with pytest.raises(InputError, match="evidence.json"):
        load_controls(copy, record)
    with pytest.raises(InputError, match="not a folder"):
        load_controls(copy / "nowhere", record)
