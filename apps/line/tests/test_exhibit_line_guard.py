"""Well-formedness checks for the guard-drill exhibit (apps/line/exhibit-guard).

No gate, drill, Red Rabbit test or kiro-cli is run. Git is only read (``cat-file``, ``show``).
When the pinned commit is missing (the history scrub rewrites SHAs), the checks that need it
skip with a reason.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from redrabbit.manifest import parse_manifest
from redrabbit.parser import parse_requirements
from redrabbit.tracked import current_user_names

ROOT = Path(__file__).resolve().parents[3]
EXHIBIT = ROOT / "apps" / "line" / "exhibit-guard"

with open(EXHIBIT / "pin.json", encoding="utf-8") as _fh:
    PIN = json.load(_fh)
with open(EXHIBIT / "rabbits.json", encoding="utf-8") as _fh:
    MANIFEST_TEXT = _fh.read()

# criterion -> (diff, touched file, text the promise must contain)
EXPECTED = {
    "1.3": ("gd-rabbit-1.diff", "apps/guarddrill/guarddrill/runner.py", "use a timeout of 30 seconds"),
    "1.4": ("gd-rabbit-2.diff", "apps/guarddrill/guarddrill/cli.py", "given more than once as given once"),
    "1.6": ("gd-rabbit-3.diff", "apps/guarddrill/guarddrill/cli.py", "is not the root of a git working tree"),
    "1.13": ("gd-rabbit-4.diff", "apps/guarddrill/guarddrill/cli.py", "SHALL exit with code 1"),
    "1.14": ("gd-rabbit-5.diff", "apps/guarddrill/guarddrill/cli.py", "one line that names the Out_Folder"),
    "1.15": ("gd-rabbit-6.diff", "apps/guarddrill/guarddrill/cli.py", "at most 3600"),
}


def _git(args: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["GIT_CONFIG_PARAMETERS"] = "'safe.bareRepository=explicit' 'core.fsmonitor='"
    env["GIT_NO_LAZY_FETCH"] = "1"
    return subprocess.run(
        ["git", *args], cwd=str(ROOT), shell=False, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
    )


def _at_pin(rel: str) -> bytes:
    if _git(["cat-file", "-e", f"{PIN['pin']}^{{commit}}"]).returncode != 0:
        pytest.skip("the pinned commit is not in this repository")
    proc = _git(["show", f"{PIN['pin']}:{rel}"])
    assert proc.returncode == 0, rel
    return proc.stdout


def _text(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def test_pin_is_a_full_sha_and_lists_the_spec():
    assert re.fullmatch(r"[0-9a-f]{40}", PIN["pin"])
    assert PIN["spec"] in PIN["files"]
    for rel, _diff in ((v[1], v[0]) for v in EXPECTED.values()):
        assert rel in PIN["files"]


def test_pinned_file_hashes_match_the_pin():
    for rel, digest in PIN["files"].items():
        assert hashlib.sha256(_at_pin(rel)).hexdigest() == digest, rel


def test_added_test_file_matches_its_recorded_hash():
    data = (EXHIBIT / "setup-after" / "test_cli_after.py").read_bytes()
    assert hashlib.sha256(data).hexdigest() == PIN["after_setup"]["sha256"]


def test_manifest_matches_the_folder_and_the_spec():
    spec = _at_pin(PIN["spec"]).decode("utf-8")
    parsed = parse_requirements(spec)
    assert parsed.warnings == []
    ids = [p.id for p in parsed.promises]
    diffs = sorted(p.name for p in EXHIBIT.glob("*.diff"))
    entries = parse_manifest(MANIFEST_TEXT, diffs, ids)
    assert {e.criterion for e in entries} == set(EXPECTED)
    for entry in entries:
        assert entry.diff == EXPECTED[entry.criterion][0]


@pytest.mark.parametrize("criterion", sorted(EXPECTED))
def test_promise_text_and_diff_target(criterion, tmp_path):
    diff_name, rel, quote = EXPECTED[criterion]
    spec = _at_pin(PIN["spec"]).decode("utf-8")
    promise = {p.id: p for p in parse_requirements(spec).promises}[criterion]
    assert quote in promise.text
    diff = _text(EXHIBIT / diff_name)
    assert re.findall(r"^diff --git a/(\S+) b/\1$", diff, flags=re.MULTILINE) == [rel]
    target = tmp_path / rel
    target.parent.mkdir(parents=True)
    target.write_bytes(_at_pin(rel))
    proc = subprocess.run(
        ["git", "apply", "--check", str(EXHIBIT / diff_name)], cwd=str(tmp_path), shell=False,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", errors="replace",
    )
    assert proc.returncode == 0, proc.stderr


def test_setup_files_scope_the_gate_to_the_cli_tests():
    before = _text(EXHIBIT / "setup" / "pytest.ini")
    after = _text(EXHIBIT / "setup-after" / "pytest.ini")
    assert "pythonpath = skeleton apps/guarddrill" in before
    for name in ("test_cli_usage.py", "test_cli_drill_unit.py", "test_prop_cli_reading.py"):
        assert name in before and name in after
    assert "test_cli_after.py" in after and "test_cli_after.py" not in before


def test_results_records_are_complete_and_neutral():
    for variant in ("before", "after"):
        folder = EXHIBIT / f"results-{variant}"
        record = json.loads(_text(folder / "drill-record.json"))
        assert record["planted_count"] == 6
        assert len(record["answers"]) == 12
        assert {a["answer"]["verdict"] for a in record["answers"]} <= {"CAUGHT", "ESCAPED", "DID_NOT_RUN"}
    before = json.loads(_text(EXHIBIT / "results-before" / "drill-record.json"))
    after = json.loads(_text(EXHIBIT / "results-after" / "drill-record.json"))
    caught = lambda r: sum(a["answer"]["verdict"] == "CAUGHT" for a in r["answers"])  # noqa: E731
    assert (caught(before), caught(after)) == (4, 12)


def test_exhibit_files_hold_no_user_or_scratch_path():
    patterns = [
        re.compile(r"[A-Za-z]:[\\/]+Users[\\/]"),
        re.compile(r"(?<![\w.~$}])/(?:home|Users)/[A-Za-z_]"),
        re.compile(r"(?<![\w.~$}])/" + "tmp" + r"/[\w.@+-]"),
        re.compile(r"AppData|OneDrive", re.IGNORECASE),
    ]
    skip = {"sanitize_record.py", "test_exhibit_line_guard.py"}
    for path in EXHIBIT.rglob("*"):
        if not path.is_file() or path.name in skip:
            continue
        text = _text(path)
        for pattern in patterns:
            assert pattern.search(text) is None, f"{path.relative_to(EXHIBIT)}: {pattern.pattern}"

def _load_devhooks():
    import importlib.util

    helper = ROOT / ".kiro" / "dev-hooks" / "devhooks.py"
    spec = importlib.util.spec_from_file_location("devhooks_exhibit_guard", helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _identifier_set() -> tuple[list[str], list[str]]:
    """Read login names and optional newline-separated withheld words at run time."""
    from redrabbit.hardener.output import _identity

    users = set(current_user_names())
    if os.environ.get("GITHUB_ACTIONS") == "true":
        # The hosted runner's own account is not the operator's identity; "runner" is also a substring of runner.py.
        users -= {"runner", "runneradmin"}
    users.update(word.strip() for word in os.environ.get("RR_WITHHELD_WORDS", "").splitlines() if word.strip())
    if not users:
        pytest.skip("no runtime identifiers available")
    homes, _ = _identity()
    return homes, sorted(users)


def _identifier_hits(text: str, homes: list[str], users: list[str]) -> int:
    lowered = text.lower()
    count = sum(lowered.count(home.lower()) for home in homes)
    for user in users:
        if len(user) >= 3:
            count += lowered.count(user.lower())
        elif user:
            count += len(re.findall(r"(?<![^\W_])" + re.escape(user.lower()) + r"(?![^\W_])", lowered))
    return count


def test_identifier_check_uses_runtime_words(monkeypatch):
    monkeypatch.setenv("USERNAME", "zqxjv-qwvzt")
    monkeypatch.setenv("RR_WITHHELD_WORDS", "Qbzrx\nqv-z.42")
    homes, users = _identifier_set()
    for word in ("qwvzt", "qbzrx", "qv-z.42"):
        if not _identifier_hits(f"prefix{word.upper()}suffix", homes, users):
            pytest.fail("missed a runtime identifier", pytrace=False)


def test_identifier_check_skips_without_runtime_words(monkeypatch):
    monkeypatch.setitem(globals(), "current_user_names", lambda: frozenset())
    monkeypatch.delenv("RR_WITHHELD_WORDS", raising=False)
    with pytest.raises(pytest.skip.Exception):
        _identifier_set()


def test_identifier_set_drops_the_hosted_runner_login_only_on_ci(monkeypatch):
    monkeypatch.setitem(globals(), "current_user_names", lambda: frozenset({"runner", "zqxjvq"}))
    monkeypatch.delenv("RR_WITHHELD_WORDS", raising=False)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert _identifier_set()[1] == ["zqxjvq"]
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    assert _identifier_set()[1] == ["runner", "zqxjvq"]


def test_recorded_files_hold_no_name_or_path_from_the_identifier_set():
    homes, users = _identifier_set()
    files = [p for p in EXHIBIT.rglob("*") if p.is_file()]
    assert any(p.parent.name.startswith("results-") for p in files)
    for path in files:
        if _identifier_hits(_text(path), homes, users):
            pytest.fail("exhibit file contains a private identifier", pytrace=False)


def test_recorded_files_pass_the_static_privacy_scan():
    devhooks = _load_devhooks()
    for path in EXHIBIT.rglob("*"):
        if path.is_file() and devhooks.scan_text(_text(path)):
            pytest.fail("exhibit file matches a static privacy pattern", pytrace=False)
