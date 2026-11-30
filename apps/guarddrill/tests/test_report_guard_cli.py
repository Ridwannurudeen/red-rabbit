"""The Guard_Report_Command ``python -m guarddrill.report`` (report spec tasks 4.3 and the sentinel part of 4.4).

Every run builds into a throwaway folder under the system temp directory from the stored fixture
record of ``test_report_guard``. The command reads record files and writes the Site and nothing
else: no scanner, guard, replay, Kiro or network is started, and ``subprocess.Popen`` is patched to
fail in the in-process tests. Two tests start ``python -m ...`` itself, with an argument list.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import guarddrill
import redrabbit
from guarddrill.report import cli as guard_cli
from redrabbit.report import cli as report_cli
from test_report_guard import SENTINELS, fixture_bytes

CHECKOUT = Path(__file__).resolve().parents[3]
DRILL_SAMPLE = CHECKOUT / "apps" / "line" / "acceptance-sample-b" / "drill-record.json"
SUBPROCESS_TESTS = frozenset({
    "test_the_guard_command_runs_as_a_module",
    "test_guard_on_the_report_command_run_as_a_module_exits_2",
    "test_no_file_built_through_the_module_holds_a_sentinel_marker",
})
BASE_NAMES = {".nojekyll", "how.html", "index.html", "rr-site.json", "rr.css"}


@pytest.fixture
def tmp():
    with tempfile.TemporaryDirectory(prefix="rr-guard-cli-") as folder:
        assert "onedrive" not in folder.lower()
        yield Path(folder)


@pytest.fixture
def guard_file(tmp):
    path = tmp / "records" / "guard-drill-record.json"
    path.parent.mkdir()
    path.write_bytes(fixture_bytes())
    return path


@pytest.fixture(autouse=True)
def no_processes(request, monkeypatch):
    """The in-process runs start no process; the two subprocess tests opt out."""
    if request.node.name in SUBPROCESS_TESTS:
        return

    def refuse(*_a, **_k):
        raise AssertionError("the report command started a process")

    monkeypatch.setattr(subprocess, "Popen", refuse)


def run(capsys, *argv):
    code = guard_cli.main([str(a) for a in argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def listing(path: Path) -> list[str]:
    return sorted(p.name for p in path.iterdir()) if path.exists() else []


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def module_env() -> dict[str, str]:
    """The environment of a child run: this checkout's packages by absolute path."""
    roots = {str(Path(m.__file__).resolve().parents[1]) for m in (redrabbit, guarddrill)}
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(sorted(roots))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def child(module: str, *argv) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", "-m", module, *[str(a) for a in argv]],
        capture_output=True, encoding="utf-8", errors="replace", env=module_env(), timeout=120,
    )


# ---------------------------------------------------------------------------
# End to end
# ---------------------------------------------------------------------------


def test_one_guard_record_builds_a_site(tmp, guard_file, capsys):
    out = tmp / "site"
    code, stdout, stderr = run(capsys, "--out", out, "--guard", guard_file)
    assert (code, stderr) == (0, "")
    assert set(listing(out)) == BASE_NAMES | {"guard-1.html"}
    lines = stdout.splitlines()
    assert lines[-1] == "Pages: 3"
    assert sorted(lines[:-1]) == sorted(BASE_NAMES | {"guard-1.html"}) and lines[-1 - 1] == "rr-site.json"
    page = read(out / "guard-1.html")
    assert "<h1>Guard 1 guard map</h1>" in page
    index = read(out / "index.html")
    assert index.count('<section class="rr-card">') == 1
    assert '<a href="guard-1.html">Open the guard map</a>' in index
    digest = hashlib.sha256(guard_file.read_bytes()).hexdigest()
    manifest = json.loads(read(out / "rr-site.json"))
    assert [(s["kind"], s["sha256"], s["run_id"]) for s in manifest["sources"]] == [
        ("guard", digest, digest[:12])]
    assert "python -m guarddrill.report" in read(out / "how.html")


def test_two_guard_records_give_two_pages_and_two_cards_labelled_in_order(tmp, guard_file, capsys):
    second = tmp / "records" / "second.json"
    second.write_bytes(fixture_bytes(confirmed=True))
    out = tmp / "site"
    code, stdout, stderr = run(capsys, "--out", out, "--guard", guard_file, "--guard", second)
    assert (code, stderr) == (0, "")
    assert set(listing(out)) == BASE_NAMES | {"guard-1.html", "guard-2.html"}
    assert stdout.splitlines()[-1] == "Pages: 4"
    index = read(out / "index.html")
    assert index.count('<section class="rr-card">') == 2
    headings = re.findall(r"<h2[^>]*>(Guard \d+)</h2>", index)
    assert headings == ["Guard 1", "Guard 2"]
    assert index.index('href="guard-1.html"') < index.index('href="guard-2.html"')
    # the n-th page is built from the n-th argument: only the second record has a confirmed IDE reading
    assert "per documentation, not confirmed" in read(out / "guard-1.html")
    assert "per documentation, not confirmed" not in read(out / "guard-2.html")
    assert "<h1>Guard 2 guard map</h1>" in read(out / "guard-2.html")
    manifest = json.loads(read(out / "rr-site.json"))
    assert [s["sha256"] for s in manifest["sources"]] == [
        hashlib.sha256(guard_file.read_bytes()).hexdigest(), hashlib.sha256(second.read_bytes()).hexdigest()]


def test_guard_values_are_kept_wherever_they_stand_in_the_arguments(tmp, guard_file, capsys):
    second = tmp / "records" / "second.json"
    second.write_bytes(fixture_bytes(confirmed=True))
    out = tmp / "site"
    code, _o, err = run(capsys, f"--guard={guard_file}", "--out", out, "--title", "Mixed", "--guard", second)
    assert code == 0, err
    assert {"guard-1.html", "guard-2.html"} <= set(listing(out))
    assert "<h1>Mixed</h1>" in read(out / "index.html")
    assert "per documentation, not confirmed" in read(out / "guard-1.html")
    assert "per documentation, not confirmed" not in read(out / "guard-2.html")


@pytest.mark.skipif(not DRILL_SAMPLE.is_file(), reason="the sample drill record is not in this checkout")
def test_a_guard_record_and_a_drill_record_build_one_site(tmp, guard_file, capsys):
    out = tmp / "site"
    code, _o, err = run(capsys, "--out", out, "--drill", DRILL_SAMPLE, "--guard", guard_file)
    assert code == 0, err
    assert {"map-1.html", "guard-1.html"} <= set(listing(out))
    index = read(out / "index.html")
    assert index.index('href="map-1.html"') < index.index('href="guard-1.html"')
    assert index.count('<section class="rr-card">') == 2


def test_the_write_is_stable_and_check_reads_it(tmp, guard_file, capsys):
    out = tmp / "site"
    assert run(capsys, "--out", out, "--guard", guard_file)[0] == 0
    first = {n: (out / n).read_bytes() for n in listing(out)}
    assert run(capsys, "--out", out, "--guard", guard_file)[0] == 0
    assert {n: (out / n).read_bytes() for n in listing(out)} == first
    code, stdout, _e = run(capsys, "--out", out, "--guard", guard_file, "--check")
    assert (code, stdout) == (0, "")
    (out / "guard-1.html").write_bytes(b"edited")
    code, stdout, _e = run(capsys, "--out", out, "--guard", guard_file, "--check")
    assert code == 1 and "guard-1.html" in stdout
    assert (out / "guard-1.html").read_bytes() == b"edited"  # --check repairs nothing


def test_the_guard_command_runs_as_a_module(tmp, guard_file):
    out = tmp / "site"
    done = child("guarddrill.report", "--out", out, "--guard", guard_file)
    assert (done.returncode, done.stderr) == (0, "")
    assert "guard-1.html" in done.stdout.splitlines() and done.stdout.splitlines()[-1] == "Pages: 3"
    assert set(listing(out)) == BASE_NAMES | {"guard-1.html"}


def test_help_names_the_guard_flag_and_writes_nothing(tmp, capsys):
    code, stdout, _e = run(capsys, "--help")
    assert code == 0 and "--guard" in stdout and "python -m guarddrill.report" in stdout
    assert "--guard-label" not in stdout


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


def test_guard_on_the_report_command_exits_2_and_names_the_guard_command(tmp, guard_file, capsys):
    out = tmp / "site"
    code = report_cli.main(["--out", str(out), "--guard", str(guard_file)])
    captured = capsys.readouterr()
    assert code == 2 and captured.out == ""
    assert "python -m guarddrill.report" in captured.err
    assert not out.exists()


def test_guard_on_the_report_command_run_as_a_module_exits_2(tmp, guard_file):
    out = tmp / "site"
    done = child("redrabbit.report", "--out", out, "--guard", guard_file)
    assert done.returncode == 2 and done.stdout == ""
    assert "python -m guarddrill.report" in done.stderr
    assert not out.exists()


@pytest.mark.parametrize("form", [["--guard-label", "Mine"], ["--guard-label=Mine"], ["--guard-label"]])
def test_guard_label_is_refused_on_the_guard_command(tmp, guard_file, capsys, form):
    out = tmp / "site"
    code, stdout, stderr = run(capsys, "--out", out, "--guard", guard_file, *form)
    assert (code, stdout) == (2, "")
    assert "Guard <n>" in stderr and "--guard-label" in stderr
    assert "Mine" not in "".join(p.name for p in tmp.iterdir())
    assert not out.exists()


@pytest.mark.parametrize("form", [["--guard-label", "Mine"], ["--guard-label=Mine"]])
def test_guard_label_is_refused_on_the_report_command(tmp, capsys, form):
    out = tmp / "site"
    code = report_cli.main(["--out", str(out), *form])
    captured = capsys.readouterr()
    assert (code, captured.out) == (2, "")
    assert "Guard <n>" in captured.err
    assert not out.exists()


def test_guard_label_is_refused_even_with_a_record_that_does_not_load(tmp, capsys):
    bad = tmp / "bad.json"
    bad.write_text("{", encoding="utf-8")
    out = tmp / "site"
    code, _o, stderr = run(capsys, "--out", out, "--guard", bad, "--guard-label", "x")
    assert code == 2 and "Guard <n>" in stderr and not out.exists()


def test_no_record_at_all_is_a_usage_error(tmp, capsys):
    out = tmp / "site"
    code, stdout, stderr = run(capsys, "--out", out)
    assert (code, stdout) == (2, "")
    assert "at least one record is needed" in stderr and not out.exists()


def test_a_guard_flag_with_no_value_is_a_usage_error(tmp, capsys):
    out = tmp / "site"
    code, stdout, _e = run(capsys, "--out", out, "--guard")
    assert (code, stdout) == (2, "") and not out.exists()


def test_a_missing_record_file_exits_2_and_names_it(tmp, capsys):
    out = tmp / "site"
    code, stdout, stderr = run(capsys, "--out", out, "--guard", tmp / "absent.json")
    assert (code, stdout) == (2, "")
    assert "--guard absent.json" in stderr and "cannot read" in stderr and not out.exists()


def _mutated(text: str, change) -> str:
    data = json.loads(text)
    change(data)
    return json.dumps(data)


@pytest.mark.parametrize("name,content,path", [
    ("not-json.json", "{", "$"),
    ("not-an-object.json", "[]", "$"),
    ("old-version.json", None, "version"),
    ("unknown-key.json", None, "surprise"),
    ("wrong-outcome.json", None, "rabbits[0].cli"),
])
def test_a_record_that_does_not_load_exits_2_naming_the_file_and_the_path(tmp, capsys, name, content, path):
    if content is None:
        base = fixture_bytes().decode("utf-8")
        content = {
            "old-version.json": lambda: _mutated(base, lambda d: d.update(version=2)),
            "unknown-key.json": lambda: _mutated(base, lambda d: d.update(surprise=1)),
            "wrong-outcome.json": lambda: _mutated(base, lambda d: d["rabbits"][0].update(cli="HELD")),
        }[name]()
    record = tmp / name
    record.write_text(content, encoding="utf-8")
    out = tmp / "site"
    code, stdout, stderr = run(capsys, "--out", out, "--guard", record)
    assert (code, stdout) == (2, "")
    assert f"--guard {name}: {path}:" in stderr
    assert not out.exists()


def test_a_record_that_is_not_utf8_exits_2(tmp, capsys):
    record = tmp / "latin.json"
    record.write_bytes(b'{"project_name": "caf\xe9"}')
    out = tmp / "site"
    code, _o, stderr = run(capsys, "--out", out, "--guard", record)
    assert code == 2 and "--guard latin.json" in stderr and "UTF-8" in stderr and not out.exists()


def test_a_bad_second_record_stops_the_run_and_writes_nothing(tmp, guard_file, capsys):
    bad = tmp / "records" / "bad.json"
    bad.write_text("{", encoding="utf-8")
    out = tmp / "site"
    code, stdout, stderr = run(capsys, "--out", out, "--guard", guard_file, "--guard", bad)
    assert (code, stdout) == (2, "")
    assert "--guard bad.json" in stderr and not out.exists()


def test_a_refused_out_folder_still_writes_nothing(tmp, guard_file, capsys):
    root = tmp / "work"
    (root / ".git").mkdir(parents=True)
    (root / "src").mkdir()
    code, _o, stderr = run(capsys, "--out", root / "src", "--guard", guard_file)
    assert code == 2 and "docs" in stderr
    assert listing(root / "src") == []


def test_the_command_starts_no_kiro_cli_and_makes_no_process(tmp, guard_file, capsys, monkeypatch):
    bin_folder = tmp / "bin"
    bin_folder.mkdir()
    monkeypatch.setenv("PATH", str(bin_folder))
    code, _o, err = run(capsys, "--out", tmp / "site", "--guard", guard_file)
    assert code == 0, err


# ---------------------------------------------------------------------------
# Sentinels: no private marker reaches any file of the Site (task 4.4)
# ---------------------------------------------------------------------------

# The fixture holds each field below. ``engine_command`` lives in ``GuardRecord.engine.commands``
# and ``payload`` in the hook payload of an engine rabbit and of a generated control.
SENTINEL_FIELDS = ("project_name", "rule_id", "command", "matcher", "reason", "deciding_step",
                   "payload", "engine_command")


def test_the_sentinel_markers_are_in_the_input_record(guard_file):
    text = read(guard_file)
    assert len({SENTINELS[f] for f in SENTINEL_FIELDS}) == len(SENTINEL_FIELDS)
    for field in SENTINEL_FIELDS:
        assert json.dumps(SENTINELS[field])[1:-1] in text, field
    record = json.loads(text)
    assert record["project_name"] == SENTINELS["project_name"]
    assert record["engine"]["commands"] == [[SENTINELS["engine_command"]]]
    assert any(SENTINELS["payload"] in json.dumps(r["payload"]) for r in record["engine"]["rabbits"])
    assert any(SENTINELS["deciding_step"] == e["deciding_step"] for e in record["rabbits"])
    assert any(SENTINELS["reason"] == e["reason"] for e in record["rabbits"])
    assert any(SENTINELS["matcher"] == r["matcher"] for r in record["discovery"]["rules"])
    assert any(SENTINELS["command"] == r["command"] for r in record["discovery"]["rules"])


def assert_no_marker(out: Path) -> None:
    names = listing(out)
    assert set(names) >= BASE_NAMES | {"guard-1.html"}
    for name in names:
        text = read(out / name)
        for field, marker in SENTINELS.items():
            assert marker not in text, (name, field)
        assert "SENTINEL" not in text and "sentinel" not in text.lower(), name


def test_no_generated_file_holds_a_sentinel_marker(tmp, guard_file, capsys):
    out = tmp / "site"
    code, stdout, stderr = run(capsys, "--out", out, "--guard", guard_file)
    assert code == 0, stderr
    assert_no_marker(out)
    for marker in SENTINELS.values():
        assert marker not in stdout and marker not in stderr
    # the fixed neutral wording is what stands in their place
    assert "Force push to a protected branch" in read(out / "guard-1.html")


def test_no_file_built_through_the_module_holds_a_sentinel_marker(tmp, guard_file):
    out = tmp / "site"
    done = child("guarddrill.report", "--out", out, "--guard", guard_file)
    assert done.returncode == 0, done.stderr
    assert_no_marker(out)
    for marker in SENTINELS.values():
        assert marker not in done.stdout and marker not in done.stderr


def test_the_how_page_shows_no_absolute_path_of_the_record(tmp, guard_file, capsys):
    out = tmp / "site"
    assert run(capsys, "--out", out, "--guard", guard_file)[0] == 0
    how = read(out / "how.html")
    assert "held outside the repository" in how and str(tmp) not in how and str(tmp.parent) not in how
