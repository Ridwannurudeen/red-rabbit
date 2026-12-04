"""The offline context of the cachetools drill (milestone 1): the committed manifest, the Context_Dir
built from a local clone, the roster and the clean pin in both arms."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path

import pytest

from livedrill import ctcontext, grader
from livedrill.context import ContextError
from livedrill.ctpin import load_ctpin

from ctsupport import REPO, run_worker

DATA = REPO / "apps" / "livedrill" / "cachetools-context"
EXHIBIT = REPO / "apps" / "line" / "exhibit-cachetools"
MANIFEST = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------ the committed manifest (no clone)

def test_the_manifest_binds_the_pin_its_tree_and_the_mit_licence() -> None:
    up = MANIFEST["upstream"]
    assert MANIFEST["format"] == ctcontext.FORMAT
    assert up["commit"] == "eba200635273fe45b67e669b84cb45f995b27c24"
    assert up["tree"] == "bf6261f68aabdf19fa31ecdeef9d87bbd5d31150"
    assert up["licence"] == "MIT" and up["copyright"] == "Copyright (c) 2014-2026 Thomas Kemmer"
    licence = (DATA / "LICENSE.txt").read_bytes()
    assert MANIFEST["blobs"]["LICENSE"]["sha256"] == sha(licence) == MANIFEST["licence_file"]["sha256"]
    assert b"Copyright (c) 2014-2026 Thomas Kemmer" in licence and b"\r" not in licence
    notice = (DATA / "NOTICE.md").read_text(encoding="utf-8")
    assert "MIT" in notice and "Thomas Kemmer" in notice and "not affiliated" in notice


def test_every_blob_row_is_a_git_blob_of_its_bytes() -> None:
    for path, row in MANIFEST["blobs"].items():
        assert row["mode"] in ("100644", "100755") and len(row["oid"]) == 40 and len(row["sha256"]) == 64, path
    assert {"src/cachetools/__init__.py", "src/cachetools/_cached.py", "tests/__init__.py", "LICENSE"} <= set(MANIFEST["blobs"])
    assert len([p for p in MANIFEST["blobs"] if p.startswith("tests/test_")]) == 13


def test_the_overlay_is_the_spec_and_the_pytest_ini_of_the_exhibit_readme() -> None:
    overlay = MANIFEST["overlay"]
    spec = (EXHIBIT / "spec" / "requirements.md").read_bytes()
    assert overlay["spec"]["sha256"] == sha(spec)
    assert overlay["spec"]["path"] == ".kiro/specs/cachetools-docs/requirements.md"
    assert overlay["pytest_ini"]["text"] == "[pytest]\npythonpath = src\n"
    assert overlay["pytest_ini"]["sha256"] == sha(b"[pytest]\npythonpath = src\n")
    readme = (EXHIBIT / "README.md").read_text(encoding="utf-8")
    assert "printf '[pytest]\\npythonpath = src\\n' > \"<cachetools-checkout>/pytest.ini\"" in readme
    assert ".kiro/specs/cachetools-docs/requirements.md" in readme


def test_the_four_diffs_and_the_manifest_of_rabbits_are_bound() -> None:
    assert set(MANIFEST["diffs"]) == {"ct-rabbit-1.diff", "ct-rabbit-2.diff", "ct-rabbit-3.diff", "ct-rabbit-4.diff", "rabbits.json"}
    for name, digest in MANIFEST["diffs"].items():
        assert sha((EXHIBIT / name).read_bytes()) == digest, name


def test_the_roster_is_360_tests_with_the_static_fingerprint() -> None:
    assert MANIFEST["roster"]["count"] == 360
    assert MANIFEST["roster"]["fingerprint"] == "f33c0a473981de4aa7f73718643346d2762ff6d5d7a0327a870cbbd34af08f24"
    assert ctcontext.fingerprint(["b", "a", "a"]) == grader.fingerprint(["a", "b"])


def test_the_recorded_failing_counts_are_1_7_1_6() -> None:
    counts = {pid: len(row["failing"]["examples"]) for pid, row in MANIFEST["recorded"].items()}
    assert counts == {"1.1": 1, "2.1": 7, "3.1": 1, "4.1": 6}
    assert {pid: len(row["failing"]["full"]) for pid, row in MANIFEST["recorded"].items()} == {"1.1": 1, "2.1": 6, "3.1": 1, "4.1": 6}
    assert MANIFEST["recorded"]["2.1"]["optional"] == ["tests/test_rr.py::RRCacheTest::test_getsizeof_replace_grow"]
    record = json.loads((EXHIBIT / "results" / "drill-record.json").read_text(encoding="utf-8"))
    for item in record["answers"]:
        pid = {"ct-rabbit-%d" % k: p for k, p in zip((1, 2, 3, 4), ("1.1", "2.1", "3.1", "4.1"))}[item["rabbit_id"]]
        assert sorted(item["answer"]["detail"]["failing_test_ids"]) == MANIFEST["recorded"][pid]["failing"][item["gate"]]


def test_the_promises_name_the_four_pinned_functions_at_their_lines() -> None:
    got = {pid: (r["file"], r["owner"], r["name"], r["def_line"]) for pid, r in MANIFEST["promises"].items()}
    assert got == {
        "1.1": ("src/cachetools/__init__.py", "TLRUCache", "__setitem__", 635),
        "2.1": ("src/cachetools/__init__.py", "Cache", "__setitem__", 77),
        "3.1": ("src/cachetools/__init__.py", "RRCache", "popitem", 358),
        "4.1": ("src/cachetools/_cached.py", "", "_wrapper", 244),
    }


def test_the_committed_files_hold_no_local_path() -> None:
    for path in DATA.iterdir():
        text = path.read_text(encoding="utf-8")
        for bad in ("C:\\", "C:/", "/home/", "/Users/", "OneDrive", "AppData"):
            assert bad not in text, (path.name, bad)


# ------------------------------------------------------------------ the built Context_Dir (needs a clone)

def test_the_context_dir_holds_the_runtime_tree_and_the_overlay(ct_ctx) -> None:
    pin = load_ctpin(ct_ctx)
    built = pin.manifest["built"]["tree"]
    assert "pytest.ini" in built and (ct_ctx / "tree" / "pytest.ini").read_bytes() == b"[pytest]\npythonpath = src\n"
    for rel, digest in built.items():
        if rel != "pytest.ini":
            assert MANIFEST["blobs"][rel]["sha256"] == digest
    assert {p.split("/")[0] for p in built} == {"src", "tests", "LICENSE", "pytest.ini"}
    assert (ct_ctx / "LICENSE.txt").read_bytes() == (DATA / "LICENSE.txt").read_bytes()
    assert set(pin.promises) == {"1.1", "2.1", "3.1", "4.1"}


def test_a_changed_file_of_the_context_dir_is_refused(ct_ctx) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="rrct"))
    try:
        copy = scratch / "ctx"
        shutil.copytree(ct_ctx, copy)
        target = copy / "tree" / "src" / "cachetools" / "__init__.py"
        target.write_bytes(target.read_bytes() + b"\n")
        with pytest.raises(ContextError):
            load_ctpin(copy)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_a_clone_that_differs_from_the_manifest_is_refused() -> None:
    blobs = {p: (r["mode"], r["oid"], b"x") for p, r in MANIFEST["blobs"].items()}
    with pytest.raises(ContextError):
        ctcontext.check_clone(MANIFEST, blobs)
    with pytest.raises(ContextError):
        ctcontext.check_clone(MANIFEST, {})


def test_an_existing_output_folder_is_refused(tmp_path) -> None:
    with pytest.raises(ContextError):
        ctcontext.build(tmp_path, REPO, tmp_path)


@pytest.mark.parametrize("arm", ["examples", "full"])
def test_the_clean_pin_runs_360_of_360_and_matches_the_roster_fingerprint(ct_ctx, arm: str) -> None:
    gate = run_worker(ct_ctx, arm)
    assert gate["verdict"] == "ESCAPED" and gate["reason"] == ""
    assert gate["selected"] == gate["executed"] == 360 and gate["exit_code"] == 0 and gate["failing"] == []
    assert gate["mutant_sha256"] == ""


# ------------------------------------------------------------------ fix round 1

def test_every_wheel_that_pytest_imports_at_startup_is_pinned() -> None:
    """The image installs with --no-deps, so each runtime requirement of the installed pytest must be
    pinned by its exact name (a typo such as ``iconfig`` leaves pytest unable to start)."""
    from importlib.metadata import requires

    from packaging.requirements import Requirement

    env = {"sys_platform": "linux", "python_version": "3.12", "python_full_version": "3.12.0",
           "platform_system": "Linux", "implementation_name": "cpython", "os_name": "posix", "extra": ""}
    needed = {Requirement(r).name.lower().replace("_", "-") for r in requires("pytest") or []
              if Requirement(r).marker is None or Requirement(r).marker.evaluate(env)}
    assert {"iniconfig", "packaging", "pluggy", "pygments"} <= needed, needed
    pinned = {}
    for line in (DATA / "requirements-ct-image.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            name, _, version = line.partition("==")
            assert version, line
            pinned[name.strip().lower().replace("_", "-")] = version.strip()
    assert needed <= set(pinned), sorted(needed - set(pinned))
    assert set(pinned) <= needed | {"pytest"}, sorted(set(pinned) - needed)
