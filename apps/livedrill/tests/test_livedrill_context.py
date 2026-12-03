"""The Context_Dir builder and the pin loader (task 2.1; requirements 1.1 to 1.3, 9.2)."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from livedrill import config, context
from livedrill.pin import MANIFEST_NAME, PinError, load_pin

REPO = Path(__file__).resolve().parents[3]
PIN = json.loads((REPO / "apps" / "line" / "exhibit-self" / "pin.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def history() -> None:
    """Skip where this tree has no git history holding the pin (a ``git archive`` copy)."""
    try:
        context.pinned_blobs(REPO, PIN["pin"])
    except context.ContextError as exc:
        pytest.skip(f"the repository has no history that holds the pin ({exc})")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_every_pinned_file_is_in_the_tree_with_the_digest_of_pin_json(ctx_dir) -> None:
    for rel, digest in PIN["files"].items():
        assert sha(ctx_dir / "tree" / rel) == digest, rel


def test_the_hardened_test_parser_has_the_digest_of_pin_json(ctx_dir) -> None:
    assert sha(ctx_dir / "after" / "test_parser.py") == PIN["after_setup"]["test_parser_sha256"]
    assert sha(ctx_dir / "tree" / "skeleton" / "tests" / "test_parser.py") == PIN["files"]["skeleton/tests/test_parser.py"]


def test_the_manifest_lists_every_file_with_its_digest(ctx_dir) -> None:
    manifest = json.loads((ctx_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["format"] == "rr-livedrill-context/1" and manifest["pin"] == PIN["pin"]
    on_disk = {p.relative_to(ctx_dir).as_posix() for p in ctx_dir.rglob("*") if p.is_file()} - {MANIFEST_NAME}
    listed = set()
    for group, files in manifest.items():
        if not isinstance(files, dict) or group in ():
            continue
        for rel, digest in files.items():
            path = rel if group == "runtime" else f"{group}/{rel}"
            listed.add(path)
            assert sha(ctx_dir / path) == digest, path
    assert listed == on_disk


def test_the_runtime_files_are_at_the_top_level(ctx_dir) -> None:
    for name in ("entry.py", "_gate_boot.py", "landlock.py", "seccomp.py", "requirements-image.txt"):
        assert (ctx_dir / name).is_file(), name
    assert (ctx_dir / "setup" / "pytest.ini").is_file() and (ctx_dir / "setup-after" / "pytest.ini").is_file()


def test_the_tree_holds_the_spec_and_the_package_the_tests_need(ctx_dir) -> None:
    assert (ctx_dir / "tree" / ".kiro" / "specs" / "skeleton-core" / "requirements.md").is_file()
    assert (ctx_dir / "tree" / "skeleton" / "redrabbit" / "records.py").is_file()
    assert (ctx_dir / "tree" / "skeleton" / "tests" / "_gitutil.py").is_file()


def test_the_requirements_of_the_image_are_exactly_the_recorded_versions() -> None:
    text = (REPO / "apps" / "livedrill" / "requirements-image.txt").read_text(encoding="utf-8")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    assert "pytest==9.2.0" in lines and "hypothesis==6.150.0" in lines
    assert all("==" in ln for ln in lines)


def test_the_pin_has_the_six_promises_read_from_the_diffs(pin) -> None:
    assert dict(pin.functions) == {"AC-1": "_scan", "AC-2": "_legacy_id", "AC-3": "_scan", "AC-4": "_scan",
                                   "AC-6": "_scan", "AC-7": "parse_requirements"}
    assert tuple(sorted(pin.functions)) == config.PROMISES
    assert set(pin.signatures) == {"_scan", "_legacy_id", "parse_requirements"}
    for promise, text in pin.recorded.items():
        assert text != pin.function_texts[pin.functions[promise]]


# --- tampering -----------------------------------------------------------------------------------

def small_copy(ctx_dir: Path, tmp: Path) -> Path:
    out = tmp / "c"
    for rel in ("tree/skeleton/redrabbit/parser.py", MANIFEST_NAME, "diffs"):
        src = ctx_dir / rel
        dst = out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copyfile(src, dst)
    return out


def test_the_loader_refuses_a_parser_that_differs_from_the_manifest(ctx_dir, tmp_path) -> None:
    copy = small_copy(ctx_dir, tmp_path)
    assert load_pin(copy).functions
    target = copy / "tree" / "skeleton" / "redrabbit" / "parser.py"
    target.write_bytes(target.read_bytes() + b"# tampered\n")
    with pytest.raises(PinError):
        load_pin(copy)


def test_the_loader_refuses_a_missing_or_bad_manifest(ctx_dir, tmp_path) -> None:
    copy = small_copy(ctx_dir, tmp_path)
    (copy / MANIFEST_NAME).write_text("{}", encoding="utf-8")
    with pytest.raises(PinError):
        load_pin(copy)
    (copy / MANIFEST_NAME).unlink()
    with pytest.raises(PinError):
        load_pin(copy)


def test_the_loader_refuses_a_diff_that_does_not_fit(ctx_dir, tmp_path) -> None:
    copy = small_copy(ctx_dir, tmp_path)
    diff = copy / "diffs" / "sc-rabbit-2.diff"
    diff.write_text(diff.read_text(encoding="utf-8").replace("label", "lXbel"), encoding="utf-8")
    with pytest.raises(PinError):
        load_pin(copy)


def test_the_loader_refuses_a_diff_that_changes_two_functions(ctx_dir, tmp_path) -> None:
    copy = small_copy(ctx_dir, tmp_path)
    two = (copy / "diffs" / "sc-rabbit-2.diff").read_text(encoding="utf-8")
    other = (copy / "diffs" / "sc-rabbit-6.diff").read_text(encoding="utf-8")
    body = other[other.index("@@"):]
    (copy / "diffs" / "sc-rabbit-2.diff").write_text(two + body, encoding="utf-8")
    with pytest.raises(PinError):
        load_pin(copy)


def test_the_builder_refuses_a_blob_that_differs_from_pin_json(history, tmp_path, monkeypatch) -> None:
    real = context.pinned_blobs

    def altered(repo, pin):
        blobs = real(repo, pin)
        blobs["skeleton/redrabbit/parser.py"] += b"\n# altered"
        return blobs

    monkeypatch.setattr(context, "pinned_blobs", altered)
    with pytest.raises(context.ContextError, match="differs from pin.json"):
        context.build(REPO, tmp_path / "out")
    assert not (tmp_path / "out").exists() and not (tmp_path / "out.partial").exists()


def test_the_builder_refuses_a_hardened_test_that_differs(history, tmp_path, monkeypatch) -> None:
    exhibit = tmp_path / "repo" / "apps" / "line" / "exhibit-self"
    shutil.copytree(REPO / "apps" / "line" / "exhibit-self", exhibit, ignore=shutil.ignore_patterns("results-*", "controls", "coverage"))
    (exhibit / "setup-after" / "test_parser.py.after").write_bytes(b"def test_x():\n    pass\n")
    real = context.pinned_blobs
    monkeypatch.setattr(context, "pinned_blobs", lambda repo, pin: real(REPO, pin))
    with pytest.raises(context.ContextError, match="hardened"):
        context.build(tmp_path / "repo", tmp_path / "out")


def test_the_builder_refuses_an_existing_output_and_a_bad_pin(tmp_path) -> None:
    (tmp_path / "there").mkdir()
    with pytest.raises(context.ContextError):
        context.build(REPO, tmp_path / "there")
    with pytest.raises(context.ContextError):
        context.pinned_blobs(REPO, "not-a-commit")
    with pytest.raises(context.ContextError):
        context.pinned_blobs(REPO, "0" * 40)


@pytest.mark.parametrize("path", ["", "/abs", "../x", "a/../b", "a//b", "a\\b", "C:/x", "a/./b", "a\nb", 'a"b'])
def test_an_unsafe_tree_path_is_refused(path: str) -> None:
    with pytest.raises(context.ContextError):
        context._safe(path)


def test_the_documented_preflight_and_build_work_from_a_local_branch_bundle(history, tmp_path) -> None:
    """Fix round R1, item 8: ``git bundle create``, ``git clone --branch <bundle>``, the pin preflight,
    then a fresh Context_Dir from the clone."""
    import subprocess

    def git(*args: str, cwd: Path) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.fsmonitor=", *args], cwd=str(cwd),
                              capture_output=True, encoding="utf-8", errors="replace", check=False, timeout=300)

    branch = git("symbolic-ref", "--short", "HEAD", cwd=REPO).stdout.strip()
    if not branch:
        pytest.skip("the repository is on a detached HEAD")
    bundle, clone = tmp_path / "rrdrill.bundle", tmp_path / "app"
    assert git("bundle", "create", str(bundle), branch, cwd=REPO).returncode == 0
    assert git("clone", "-q", "--branch", branch, str(bundle), str(clone), cwd=tmp_path).returncode == 0
    pinned = json.loads((REPO / "apps" / "line" / "exhibit-self" / "pin.json").read_text(encoding="utf-8"))["pin"]
    assert git("-C", str(clone), "cat-file", "-e", pinned + "^{commit}", cwd=tmp_path).returncode == 0
    manifest = context.build(clone, tmp_path / "ctx")
    assert manifest["pin"] == pinned and (tmp_path / "ctx" / "wire.py").is_file()
    readme = (REPO / "apps" / "livedrill" / "deploy" / "README.md").read_text(encoding="utf-8")
    assert "git bundle create rrdrill.bundle kiro-live-drill" in readme
    assert "git clone --branch kiro-live-drill /path/to/rrdrill.bundle /opt/rrdrill/app" in readme
    assert "git -C /opt/rrdrill/app cat-file -e '" + pinned + "^{commit}'" in readme