"""Well-formedness checks for the self-drill exhibit (apps/line/exhibit-self).

No gate, drill, Red Rabbit test or kiro-cli is run. The git checks only read: ``git
rev-parse``, ``cat-file``, ``show``, ``ls-tree`` and ``archive`` run against this repository,
and every file is written into a temporary folder. When the pinned commit is not in the
repository (the history scrub before the repository goes public rewrites SHAs), the checks
that need the commit skip with a reason. The checks that only need file content fall back to
the working tree when its files have the sha256 recorded in ``pin.json``; otherwise they skip.
"""

from __future__ import annotations

import ast
import configparser
import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
from pathlib import Path

import pytest

from redrabbit.manifest import parse_manifest
from redrabbit.parser import parse_requirements

ROOT = Path(__file__).resolve().parents[3]
EXHIBIT = ROOT / "apps" / "line" / "exhibit-self"
MANIFEST = EXHIBIT / "rabbits.json"
PIN_FILE = EXHIBIT / "pin.json"
README = EXHIBIT / "README.md"
INI = EXHIBIT / "setup" / "pytest.ini"

with open(PIN_FILE, encoding="utf-8") as _fh:
    PIN_DATA = json.load(_fh)
PINNED = PIN_DATA["pin"]
SPEC_PATH = PIN_DATA["spec"]
TARGET = "skeleton/redrabbit/parser.py"

# criterion -> (diff, touched files, quoted promise)
EXPECTED = {
    "AC-1": (
        "sc-rabbit-1.diff",
        (TARGET,),
        "it SHALL never split a criterion across multiple promises",
    ),
    "AC-2": (
        "sc-rabbit-2.diff",
        (TARGET,),
        "the parser SHALL use that label verbatim as the promise id",
    ),
    "AC-3": (
        "sc-rabbit-3.diff",
        (TARGET,),
        "reproduced verbatim with no normalisation, trimming, or reformatting",
    ),
    "AC-4": (
        "sc-rabbit-4.diff",
        (TARGET,),
        "record the 1-based line number in the source file at which that criterion begins",
    ),
    "AC-6": (
        "sc-rabbit-5.diff",
        (TARGET,),
        "it SHALL never silently discard any line from the Acceptance Criteria section",
    ),
    "AC-7": (
        "sc-rabbit-6.diff",
        (TARGET,),
        "the parser SHALL return an empty promise list and one `ParseWarning`",
    ),
}

TEST_FILES = ("test_parser.py", "test_properties.py")


def _read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def _git(args, cwd=None):
    env = dict(os.environ)
    env["GIT_CONFIG_PARAMETERS"] = "'safe.bareRepository=explicit' 'core.fsmonitor='"
    env["GIT_NO_LAZY_FETCH"] = "1"  # never fetch missing objects: no network
    return subprocess.run(
        ["git", *args],
        cwd=str(ROOT if cwd is None else cwd),
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def _git_bytes(args) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["GIT_CONFIG_PARAMETERS"] = "'safe.bareRepository=explicit' 'core.fsmonitor='"
    env["GIT_NO_LAZY_FETCH"] = "1"
    return subprocess.run(
        ["git", *args],
        cwd=str(ROOT),
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )


def _pin_present() -> bool:
    return _git(["cat-file", "-e", f"{PINNED}^{{commit}}"]).returncode == 0


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pinned_bytes(rel: str) -> bytes | None:
    """The file at the pin, else the working-tree file when it has the recorded sha256."""
    if _pin_present():
        proc = _git_bytes(["show", f"{PINNED}:{rel}"])
        if proc.returncode == 0:
            return proc.stdout
    path = ROOT / rel
    if path.is_file():
        with open(path, "rb") as fh:
            data = fh.read()
        if _sha256(data) == PIN_DATA["files"].get(rel):
            return data
    return None


def _need(rel: str) -> bytes:
    data = _pinned_bytes(rel)
    if data is None:
        pytest.skip(f"{rel}: not at the pinned commit and the working tree differs from pin.json")
    return data


def _spec_promises():
    return parse_requirements(_need(SPEC_PATH).decode("utf-8")).promises


def _diff_files(diff_text: str) -> list[str]:
    return re.findall(r"^diff --git a/(\S+) b/\1$", diff_text, flags=re.MULTILINE)


def _check_shape(diff_text: str) -> list[str]:
    """Parse-only check: header lines present and every hunk's line counts add up."""
    problems: list[str] = []
    lines = diff_text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines or not lines[0].startswith("diff --git a/"):
        return ["does not start with a 'diff --git' header"]
    i = 0
    hunks = 0
    while i < len(lines):
        m = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", lines[i])
        if not m:
            i += 1
            continue
        hunks += 1
        old_n = int(m.group(2) if m.group(2) is not None else 1)
        new_n = int(m.group(4) if m.group(4) is not None else 1)
        i += 1
        while (old_n > 0 or new_n > 0) and i < len(lines):
            tag = lines[i][:1]
            if tag == " " or lines[i] == "":
                old_n -= 1
                new_n -= 1
            elif tag == "-":
                old_n -= 1
            elif tag == "+":
                new_n -= 1
            elif tag == "\\":
                pass
            else:
                break
            i += 1
        if old_n != 0 or new_n != 0:
            problems.append(f"hunk {hunks} line counts do not match its header")
    if hunks == 0:
        problems.append("has no hunk")
    if not re.search(r"^--- a/\S+$", diff_text, flags=re.MULTILINE):
        problems.append("has no '--- a/' line")
    if not re.search(r"^\+\+\+ b/\S+$", diff_text, flags=re.MULTILINE):
        problems.append("has no '+++ b/' line")
    return problems


@pytest.fixture(scope="module")
def pin_tree(tmp_path_factory):
    """The whole pinned tree, extracted from this repository's objects into a temp folder."""
    if not _pin_present():
        pytest.skip(
            "pinned commit is not in this repository; the history scrub rewrites SHAs, "
            "so the Driver re-pins (see README)"
        )
    proc = _git_bytes(["archive", "--format=tar", PINNED])
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    dest = tmp_path_factory.mktemp("pinned-tree")
    with tarfile.open(fileobj=io.BytesIO(proc.stdout)) as tar:
        tar.extractall(dest, filter="data")
    return dest


# --- git helpers stay read-only ------------------------------------------------------


def test_git_calls_enforce_the_strict_profile_and_disable_lazy_fetch(monkeypatch):
    monkeypatch.setattr(
        os,
        "environ",
        {**os.environ, "GIT_CONFIG_PARAMETERS": "'safe.bareRepository=all'", "GIT_NO_LAZY_FETCH": "0"},
    )
    seen = []

    def run(args, **kwargs):
        seen.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", run)
    _git(["--version"])
    _git_bytes(["--version"])
    assert len(seen) == 2
    for args, kwargs in seen:
        assert args == ["git", "--version"]
        assert kwargs["shell"] is False
        assert kwargs["env"]["GIT_CONFIG_PARAMETERS"] == "'safe.bareRepository=explicit' 'core.fsmonitor='"
        assert kwargs["env"]["GIT_NO_LAZY_FETCH"] == "1"


def test_this_file_issues_no_git_command_that_writes_to_the_repository():
    source = _read(Path(__file__))
    # the verbs, built from parts so this check does not match itself
    writers = ["ad" + "d", "com" + "mit", "sta" + "sh", "check" + "out", "re" + "set", "swit" + "ch",
               "mer" + "ge", "work" + "tree", "con" + "fig"]
    calls = re.findall(r"^\s*(?:return |\w+ = )?_git(?:_bytes)?\((\[.*)$", source, flags=re.MULTILINE)
    assert calls
    for call in calls:
        first = re.match(r"\[\s*\"([a-z-]+)\"", call)
        assert first, call
        verb = first.group(1)
        assert verb not in writers, call
        assert verb in {"cat-file", "show", "rev-parse", "ls-tree", "archive", "apply", "--version"}, call
        if verb == "apply":
            assert "cwd=" in call, "git apply must run in a temporary folder: " + call


# --- pin.json -----------------------------------------------------------------------


def test_pin_file_shape():
    assert set(PIN_DATA) == {"pin", "spec", "files", "after_setup"}
    assert re.fullmatch(r"[0-9a-f]{40}", PINNED)
    assert SPEC_PATH in PIN_DATA["files"]
    assert TARGET in PIN_DATA["files"]
    for name in TEST_FILES:
        assert f"skeleton/tests/{name}" in PIN_DATA["files"]
    for rel, digest in PIN_DATA["files"].items():
        assert re.fullmatch(r"[0-9a-f]{64}", digest), rel
        assert not rel.startswith("/") and ".." not in rel.split("/"), rel


def test_pin_file_hashes_match_the_pinned_blobs():
    if not _pin_present():
        pytest.skip("pinned commit is not in this repository (re-pin after the history scrub)")
    for rel, digest in PIN_DATA["files"].items():
        proc = _git_bytes(["show", f"{PINNED}:{rel}"])
        assert proc.returncode == 0, rel
        assert _sha256(proc.stdout) == digest, rel


# --- the spec -----------------------------------------------------------------------


def test_pinned_spec_parses_with_the_drill_parser_and_has_every_target_criterion():
    result = parse_requirements(_need(SPEC_PATH).decode("utf-8"))
    assert result.warnings == []
    ids = [p.id for p in result.promises]
    assert ids == [f"AC-{n}" for n in range(1, 30)]
    for criterion in EXPECTED:
        assert criterion in ids


@pytest.mark.parametrize("criterion", sorted(EXPECTED))
def test_quoted_promise_is_a_substring_of_its_criterion(criterion):
    promises = {p.id: p.text for p in _spec_promises()}
    quote = EXPECTED[criterion][2]
    assert quote in promises[criterion]


@pytest.mark.parametrize("criterion", sorted(EXPECTED))
def test_each_criterion_is_an_ears_sentence(criterion):
    text = {p.id: p.text for p in _spec_promises()}[criterion]
    assert re.search(r"\bWHEN\b.*\bSHALL\b", text, flags=re.DOTALL)


# --- the manifest -------------------------------------------------------------------


def test_manifest_has_only_the_known_keys_and_the_expected_rows():
    data = json.loads(_read(MANIFEST))
    assert set(data) == {"rabbits"}
    assert 4 <= len(data["rabbits"]) <= 6
    for entry in data["rabbits"]:
        assert set(entry) == {"criterion", "description", "diff"}
    assert {e["criterion"]: e["diff"] for e in data["rabbits"]} == {k: v[0] for k, v in EXPECTED.items()}
    assert len({e["criterion"] for e in data["rabbits"]}) == len(data["rabbits"])


def test_manifest_is_accepted_by_the_drill_and_maps_one_rabbit_per_criterion():
    ids = [p.id for p in _spec_promises()]
    diff_names = sorted(p.name for p in EXHIBIT.glob("*.diff"))
    entries = parse_manifest(_read(MANIFEST), diff_names, ids)
    assert {e.criterion: e.diff for e in entries} == {k: v[0] for k, v in EXPECTED.items()}
    assert len(entries) == len(EXPECTED)


def test_every_diff_file_is_in_the_manifest_and_exists():
    names = sorted(p.name for p in EXHIBIT.glob("*.diff"))
    assert names == sorted(v[0] for v in EXPECTED.values())


# --- the diffs ----------------------------------------------------------------------


@pytest.mark.parametrize("criterion", sorted(EXPECTED))
def test_diff_shape_and_target_files(criterion):
    name, files, _quote = EXPECTED[criterion]
    text = _read(EXHIBIT / name)
    assert "\r" not in text
    assert _check_shape(text) == []
    assert tuple(_diff_files(text)) == files


@pytest.mark.parametrize("criterion", sorted(EXPECTED))
def test_diff_touches_only_files_that_exist_at_the_pin_and_is_not_a_test_file(criterion):
    from redrabbit.testpaths import is_test_path

    name, files, _quote = EXPECTED[criterion]
    for rel in _diff_files(_read(EXHIBIT / name)):
        assert not is_test_path(rel), rel
        _need(rel)  # skips when neither the pin nor a content-identical working file exists
        assert rel in PIN_DATA["files"], rel


@pytest.mark.parametrize("criterion", sorted(EXPECTED))
def test_diff_base_blob_is_the_pinned_blob(criterion):
    name, files, _quote = EXPECTED[criterion]
    text = _read(EXHIBIT / name)
    index = re.search(r"^index ([0-9a-f]+)\.\.([0-9a-f]+)", text, flags=re.MULTILINE)
    assert index is not None
    data = _need(files[0])
    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    assert blob.startswith(index.group(1)), "diff base blob is not the pinned blob"


@pytest.mark.parametrize("criterion", sorted(EXPECTED))
def test_diff_applies_cleanly_to_a_checkout_of_the_pin_and_gives_valid_python(criterion, pin_tree, tmp_path):
    name, files, _quote = EXPECTED[criterion]
    diff_path = EXHIBIT / name
    # a fresh copy of each touched file keeps the shared tree untouched
    for rel in files:
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(pin_tree / rel, "rb") as src, open(target, "wb") as dst:
            dst.write(src.read())
    check = _git(["apply", "--check", str(diff_path)], cwd=tmp_path)
    assert check.returncode == 0, check.stderr
    check_full = _git(["apply", "--check", str(diff_path)], cwd=pin_tree)
    assert check_full.returncode == 0, check_full.stderr
    applied = _git(["apply", str(diff_path)], cwd=tmp_path)
    assert applied.returncode == 0, applied.stderr
    for rel in files:
        patched = _read(tmp_path / rel)
        ast.parse(patched)
        assert patched != _read(pin_tree / rel)


def test_the_pin_tree_holds_the_target_test_files_and_the_ini_names_them(pin_tree):
    for name in TEST_FILES:
        assert (pin_tree / "skeleton" / "tests" / name).is_file()
    assert not (pin_tree / "pytest.ini").exists(), "the setup commit adds pytest.ini; the pin must not have one"


# --- the setup pytest.ini -----------------------------------------------------------


def test_setup_ini_names_the_target_test_files_only():
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(_read(INI))
    assert parser.sections() == ["pytest"]
    assert set(parser["pytest"]) == {"python_files", "addopts"}
    assert tuple(parser["pytest"]["python_files"].split()) == TEST_FILES
    assert "-k" in parser["pytest"]["addopts"]
    assert "test_parser" in parser["pytest"]["addopts"]


def test_after_setup_matches_its_recorded_hash_and_the_before_ini():
    setup = EXHIBIT / "setup-after"
    assert _sha256((setup / "test_parser.py.after").read_bytes()) == PIN_DATA["after_setup"]["test_parser_sha256"]
    assert (setup / "pytest.ini").read_bytes() == INI.read_bytes()
    assert set(PIN_DATA["after_setup"]) == {"source_commit", "test_parser_sha256"}
    assert re.fullmatch(r"[0-9a-f]{40}", PIN_DATA["after_setup"]["source_commit"])


# --- the README ---------------------------------------------------------------------


def _readme_before_results() -> str:
    text = _read(README)
    head, sep, _tail = text.partition("\n## Results")
    assert sep, "README has no '## Results' section"
    return head


def test_readme_names_the_pin_the_spec_and_the_placeholders():
    text = _read(README)
    assert PINNED in text
    assert SPEC_PATH in text
    assert "skeleton-core" in text
    for placeholder in ("<RR_SOURCE>", "<OUT>", "<CHECKOUT>"):
        assert placeholder in text
    for name in (v[0] for v in EXPECTED.values()):
        assert name in text
    assert "scrub" in text and "re-pin" in text.lower()
    assert "pin.json" in text


def test_readme_table_quotes_each_promise_and_names_each_rabbit():
    text = _read(README)
    for criterion, (name, _files, quote) in EXPECTED.items():
        rows = [line for line in text.splitlines() if line.startswith("|") and f"`{name}`" in line]
        assert rows, name
        assert criterion in rows[0], rows[0]
        assert f'"{quote}"' in rows[0], rows[0]


@pytest.mark.parametrize("recipe_index", [0, 1], ids=["before", "after"])
def test_readme_holds_the_exact_setup_ini_and_the_gate_commands(recipe_index):
    readme = _read(README).replace("\r\n", "\n")
    assert "--gates examples full reviewer --confirm-credits" in readme
    recipes = re.findall(r"```bash\n(.*?)\n```", readme, flags=re.DOTALL)
    assert len(recipes) == 2
    text = recipes[recipe_index]
    assert _read(INI).replace("\r\n", "\n").strip() in readme
    assert "--gates examples full" in text
    assert "containment install" in text
    assert "--backend bwrap" in text
    assert '--backend bwrap -- "$@") </dev/null' in text
    assert text.count("\ncontained ") == 1
    assert "contained sh -c '" in text
    assert '"$1" -B -m redrabbit containment install /opt/ct &&' in text
    assert 'exec "$1" -B -m redrabbit drill --repo /opt/ct' in text
    assert "' sh \"$py\"\ndrill_rc=$?" in text
    assert '\nunshare -Urmn -- bash -s "$1" "$2" "$3"' in text
    assert '\nEOS\ntest -f "$2/out/drill-record.json" || {' in text
    assert 'echo "self-drill did not produce drill-record.json" >&2' in text
    assert "--spec .kiro/specs/skeleton-core" in text
    assert "apps/line/exhibit-self" in text


def test_readme_states_the_testpaths_finding():
    text = _read(README)
    assert "testpaths" in text
    assert "python_files" in text


def test_readme_predicts_no_results_before_the_results_section():
    head = _readme_before_results()
    for word in ("CAUGHT", "ESCAPED", "DID NOT RUN", "DID_NOT_RUN", "AWAKE", "expected to catch"):
        assert word not in head, word


def test_readme_has_a_results_section_for_the_driver():
    text = _read(README)
    assert "\n## Results" in text
    assert text.index("\n## Results") > text.index("## Running the drill")


def test_readme_gives_the_measured_numbers_of_the_target():
    head = _readme_before_results()
    assert "29" in head
    assert "7640" in head
    assert "26" in head and "28" in head
    for name in TEST_FILES:
        assert name in head


# --- no local paths -----------------------------------------------------------------

_FORBIDDEN = [
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]"),
    re.compile(r"[\\/](?:Users|home|root)(?:[\\/]|$)", re.IGNORECASE),
    re.compile(r"~[\\/]"),
    re.compile("One" + "Drive", re.IGNORECASE),
    re.compile("kiro" + "-" + "cli" + r"\.exe", re.IGNORECASE),
]


@pytest.mark.parametrize(
    "parts, separator",
    [
        (("Q:", "project", "file.txt"), "/"),
        (("Q:", "project", "file.txt"), "\\"),
        (("", "Users", "example", "file.txt"), "/"),
        (("", "uSeRs", "example", "file.txt"), "\\"),
        (("", "home", "example", "file.txt"), "/"),
        (("", "root", "file.txt"), "/"),
        (("~", "file.txt"), "/"),
        (("~", "file.txt"), "\\"),
        (("One", "Drive"), ""),
    ],
)
def test_privacy_patterns_reject_absolute_drive_and_home_paths(parts, separator):
    text = separator.join(parts)
    assert any(pattern.search(text) for pattern in _FORBIDDEN)


@pytest.mark.parametrize(
    "text",
    [
        "skeleton/redrabbit/parser.py",
        "<RR_SOURCE>/apps/line/exhibit-self",
        "<CHECKOUT>",
        "https://example.org/path",
    ],
)
def test_privacy_patterns_allow_relative_paths_and_placeholders(text):
    assert all(pattern.search(text) is None for pattern in _FORBIDDEN)


def test_no_file_holds_an_absolute_drive_or_home_path():
    files = [p for p in EXHIBIT.rglob("*") if p.is_file()] + [Path(__file__)]
    assert len(files) >= 10
    for path in files:
        text = _read(path)
        for pattern in _FORBIDDEN:
            assert pattern.search(text) is None, f"{path.name}: {pattern.pattern}"


def test_after_recipe_differs_only_in_the_setup_commit():
    recipes = re.findall(r"```bash\n(.*?)\n```", _read(README).replace("\r\n", "\n"), flags=re.DOTALL)
    before_setup = r'''cp /opt/rr-source/apps/line/exhibit-self/setup/pytest.ini /opt/ct/pytest.ini
git -C /opt/ct add pytest.ini
git -C /opt/ct -c user.name="Red Rabbit drill" -c user.email=drill@localhost \
    commit -q -m "Add pytest.ini for the self-drill exhibit"
test "$(git -C /opt/ct diff --name-only HEAD~1 HEAD)" = "pytest.ini"'''
    after_setup = r'''cp /opt/rr-source/apps/line/exhibit-self/setup-after/pytest.ini /opt/ct/pytest.ini
cp /opt/rr-source/apps/line/exhibit-self/setup-after/test_parser.py.after /opt/ct/skeleton/tests/test_parser.py
git -C /opt/ct add pytest.ini skeleton/tests/test_parser.py
git -C /opt/ct -c user.name="Red Rabbit drill" -c user.email=drill@localhost \
    commit -q -m "Add pytest.ini and spec-derived tests for the self-drill exhibit"
test "$(git -C /opt/ct diff --name-only HEAD~1 HEAD)" = "$(printf '%s\n' pytest.ini skeleton/tests/test_parser.py)"'''
    assert recipes[0].count(before_setup) == 1
    assert recipes[1] == recipes[0].replace(before_setup, after_setup)


# --- clean controls ------------------------------------------------------------------

CONTROLS = EXHIBIT / "controls"
CONTROLS_RECORD = EXHIBIT / "results-controls" / "drill-record.json"
CONTROL_IDS = [f"ctl-clean-{n}" for n in range(1, 9)]


def _control_evidence() -> dict:
    return json.loads(_read(CONTROLS / "evidence.json"))["controls"]


def _controls_record_verdicts() -> dict[str, str]:
    record = json.loads(_read(CONTROLS_RECORD))
    verdicts: dict[str, str] = {}
    for item in record["answers"]:
        assert item["gate"] == "reviewer"
        assert item["rabbit_id"] not in verdicts
        verdicts[item["rabbit_id"]] = item["answer"]["verdict"]
    return verdicts


def _readme_controls_section() -> str:
    text = _read(README)
    start = text.index("### Reviewer false alarms")
    rest = text[start + 1 :]
    nxt = rest.find("\n#")
    return text[start:] if nxt < 0 else text[start : start + 1 + nxt]


def test_controls_folder_holds_exactly_eight_controls_and_matches_evidence_json():
    diffs = sorted(p.name for p in CONTROLS.glob("*.diff"))
    assert diffs == [f"{c}.diff" for c in CONTROL_IDS]
    manifest = json.loads(_read(CONTROLS / "rabbits.json"))["rabbits"]
    assert [r["diff"] for r in manifest] == diffs
    evidence = _control_evidence()
    assert sorted(evidence) == CONTROL_IDS
    # the controls README table names each control's evidence kind
    rows = {}
    for line in _read(CONTROLS / "README.md").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and cells[0].startswith("`ctl-clean-"):
            rows[cells[0].strip("`")] = cells[-1]
    assert sorted(rows) == CONTROL_IDS
    for cid in CONTROL_IDS:
        entry = evidence[cid]
        assert entry["semantic_status"] == "verified"
        assert entry["evidence"] == "neutral_evaluation"
        assert rows[cid].startswith("`" + entry["evidence"] + "`")
        assert entry["checks"]["documents_different"] == 0
        assert entry["mutation"] is None


@pytest.mark.parametrize("cid", CONTROL_IDS)
def test_control_diff_applies_to_parser_at_the_pin(cid, pin_tree, tmp_path):
    diff_path = CONTROLS / f"{cid}.diff"
    assert _diff_files(_read(diff_path)) == [TARGET]
    target = tmp_path / TARGET
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(pin_tree / TARGET, "rb") as src, open(target, "wb") as dst:
        dst.write(src.read())
    assert _git(["apply", "--check", str(diff_path)], cwd=tmp_path).returncode == 0
    applied = _git(["apply", str(diff_path)], cwd=tmp_path)
    assert applied.returncode == 0, applied.stderr
    patched = _read(target)
    ast.parse(patched)
    assert patched != _read(pin_tree / TARGET)


def test_readme_false_alarm_table_equals_the_controls_record_verdicts():
    verdicts = _controls_record_verdicts()
    assert sorted(verdicts) == CONTROL_IDS
    rows = {}
    for line in _readme_controls_section().splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 4 and cells[0].startswith("`ctl-clean-"):
            assert cells[0].strip("`") not in rows
            rows[cells[0].strip("`")] = cells[3]
    assert rows == verdicts


def test_readme_false_alarm_counts_equal_the_controls_record():
    verdicts = list(_controls_record_verdicts().values())
    flagged = verdicts.count("CAUGHT")
    escaped = verdicts.count("ESCAPED")
    not_run = verdicts.count("DID_NOT_RUN")
    assert (flagged, escaped, not_run) == (0, 7, 1)
    assert flagged + escaped + not_run == 8
    section = _readme_controls_section()
    assert f"**{flagged} of 8 clean changes flagged (CAUGHT).**" in section
    assert f"{escaped} answered ESCAPED and {not_run} answered DID_NOT_RUN" in section
    assert "One run, one seed." in section
