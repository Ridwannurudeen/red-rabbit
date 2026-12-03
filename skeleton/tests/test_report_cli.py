"""The command ``python -m redrabbit.report`` (task 2.4).

Every run happens on disposable fixtures under the system temp folder. The tests start no
``kiro-cli`` (a stand-in PATH holds none, and ``subprocess.Popen`` is patched to fail), run no
test of another project and make no network request. One test starts ``python -m
redrabbit.report`` itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import redrabbit
from _report_g3 import CLOSED_DIFF, harden_dict
from _report_site import Placeholder, StubProvider, golden_drill_dict, powershell_words, shown_commands
from _report_support import drill_record_bytes, harden_record_bytes, make_drill_dict, temp_folder
from redrabbit.inputs import InputError
from redrabbit.report import cli, outdir
from redrabbit.report.shell import Page, render
from redrabbit.report.text import h

SENTINEL = b"SENTINEL: keep me\n"
SITE_NAMES = {".nojekyll", "how.html", "index.html", "map-1.html", "rr-site.json", "rr.css"}


@pytest.fixture
def tmp():
    with temp_folder("rr-cli-") as path:
        yield path


@pytest.fixture
def drill_file(tmp):
    path = tmp / "records" / "drill-record.json"
    path.parent.mkdir()
    path.write_bytes(drill_record_bytes(golden_drill_dict()))
    return path


@pytest.fixture(autouse=True)
def no_processes(monkeypatch):
    """The command starts no process at all in these tests."""

    def refuse(*_a, **_k):
        raise AssertionError("the report command started a process")

    monkeypatch.setattr(subprocess, "Popen", refuse)


def run(capsys, *argv, providers=None):
    code = cli.main([str(a) for a in argv], providers=providers)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def listing(path: Path) -> list[str]:
    return sorted(p.name for p in path.iterdir()) if path.exists() else []


# ---------------------------------------------------------------------------
# A good run
# ---------------------------------------------------------------------------


def test_a_good_run_writes_the_site_and_prints_each_file_then_the_page_count(tmp, drill_file, capsys):
    out = tmp / "site"
    code, stdout, stderr = run(capsys, "--out", out, "--drill", drill_file)
    assert (code, stderr) == (0, "")
    assert set(listing(out)) == SITE_NAMES
    lines = stdout.splitlines()
    assert lines[-1] == "Pages: 3"
    written = lines[:-1]
    assert sorted(written) == sorted(SITE_NAMES) and written[-1] == "rr-site.json"
    assert all("/" not in line and "\\" not in line for line in written)  # relative to the Out_Folder


def test_exit_codes_are_the_documented_ones():
    assert (cli.EXIT_OK, cli.EXIT_FAILURE, cli.EXIT_USAGE) == (0, 1, 2)


def test_two_drills_and_title_base_url_repo_url_reach_the_site(tmp, drill_file, capsys):
    out = tmp / "site"
    second = tmp / "records" / "second.json"
    second.write_bytes(drill_record_bytes(make_drill_dict()))
    code, _o, err = run(capsys, "--out", out, "--drill", drill_file, "--drill", second,
                        "--title", "My <title>", "--base-url", "/rr/", "--repo-url", "https://github.com/acme/rr")
    assert code == 0, err
    assert {"map-1.html", "map-2.html"} <= set(listing(out))
    index = (out / "index.html").read_text(encoding="utf-8")
    assert "<h1>My &lt;title&gt;</h1>" in index and 'href="/rr/map-2.html"' in index
    assert 'href="https://github.com/acme/rr/blob/main/README.md"' in (out / "how.html").read_text(encoding="utf-8")


def test_a_record_inside_a_working_tree_is_named_by_its_relative_path(tmp, capsys):
    root = tmp / "work"
    (root / ".git").mkdir(parents=True)
    (root / "records").mkdir()
    record = root / "records" / "run.json"
    record.write_bytes(drill_record_bytes(golden_drill_dict()))
    code, _o, err = run(capsys, "--out", root / "docs", "--drill", record)
    assert code == 0, err
    how = (root / "docs" / "how.html").read_text(encoding="utf-8")
    command, _check = shown_commands(how)
    assert powershell_words(command)[3:] == ["--out", "docs", "--drill", "records/run.json"]
    assert str(root) not in how and "held outside the repository" not in how


def test_a_record_outside_a_working_tree_is_held_outside_the_repository(tmp, drill_file, capsys):
    run(capsys, "--out", tmp / "site", "--drill", drill_file)
    how = (tmp / "site" / "how.html").read_text(encoding="utf-8")
    assert "held outside the repository" in how and "drill-record.json" in how
    assert str(tmp) not in how


def test_two_runs_into_two_folders_give_the_same_bytes(tmp, drill_file, capsys):
    run(capsys, "--out", tmp / "a", "--drill", drill_file)
    run(capsys, "--out", tmp / "b", "--drill", drill_file)
    assert listing(tmp / "a") == listing(tmp / "b")
    for name in listing(tmp / "a"):
        assert (tmp / "a" / name).read_bytes() == (tmp / "b" / name).read_bytes(), name


def test_a_relative_out_is_resolved_against_the_working_folder(tmp, drill_file, capsys):
    here = os.getcwd()
    os.chdir(tmp)
    try:
        code, _o, err = run(capsys, "--out", "rel-site", "--drill", os.path.join("records", "drill-record.json"))
    finally:
        os.chdir(here)  # a Windows folder cannot be removed while it is the working folder
    assert code == 0, err
    assert set(listing(tmp / "rel-site")) == SITE_NAMES


def test_the_command_starts_nothing_with_a_path_that_holds_no_kiro_cli(tmp, drill_file, capsys, monkeypatch):
    empty = tmp / "emptybin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    code, _o, err = run(capsys, "--out", tmp / "site", "--drill", drill_file)
    assert code == 0, err  # no_processes fails the test if anything started


def test_help_returns_zero_and_abbreviations_are_not_accepted(capsys):
    assert cli.main(["--help"]) == 0
    assert "--drill" in capsys.readouterr().out
    assert cli.main(["--ou", "x", "--dril", "y"]) == 2


# ---------------------------------------------------------------------------
# Refusals: the check order and "nothing written"
# ---------------------------------------------------------------------------


def refused(capsys, tmp, *argv, code=2, out_name="site", **kw):
    """Run, expect ``code`` and an untouched fixture; return stderr."""
    before = {p.relative_to(tmp).as_posix() for p in tmp.rglob("*")}
    got, stdout, stderr = run(capsys, *argv, **kw)
    after = {p.relative_to(tmp).as_posix() for p in tmp.rglob("*")}
    assert got == code, stderr
    assert stdout == "" or code == 1
    assert after == before, "a refused run wrote something"
    return stderr


def test_no_arguments_and_no_record_are_refused(tmp, capsys):
    refused(capsys, tmp)
    err = refused(capsys, tmp, "--out", tmp / "site")
    assert "at least one record is needed" in err


def test_guard_on_the_report_command_names_the_other_command(tmp, drill_file, capsys):
    err = refused(capsys, tmp, "--out", tmp / "site", "--drill", drill_file, "--guard", "g.json")
    assert "python -m guarddrill.report" in err


@pytest.mark.parametrize("label_args", [("--guard-label", "Mine"), ("--guard-label=Mine",)])
def test_guard_label_is_refused_with_the_generated_label_message(tmp, drill_file, capsys, label_args):
    err = refused(capsys, tmp, "--out", tmp / "site", "--drill", drill_file, *label_args)
    assert "Guard <n>" in err


def test_guard_label_is_refused_even_when_a_provider_loader_is_given(tmp, capsys):
    called = []
    err = refused(capsys, tmp, "--out", tmp / "site", "--guard-label", "x",
                  providers=lambda: called.append(1) or [StubProvider()])
    assert "Guard <n>" in err and called == []


def test_spot_needs_its_partners_and_they_need_spot(tmp, drill_file, capsys):
    rec = tmp / "records" / "drill-record.json"
    assert "--rabbits" in refused(capsys, tmp, "--out", tmp / "s", "--drill", rec, "--spot", rec, "--repo", tmp)
    assert "--repo" in refused(capsys, tmp, "--out", tmp / "s", "--drill", rec, "--spot", rec, "--rabbits", tmp)
    assert "--spot" in refused(capsys, tmp, "--out", tmp / "s", "--drill", rec, "--rabbits", tmp)
    assert "--spot" in refused(capsys, tmp, "--out", tmp / "s", "--drill", rec, "--repo", tmp)


def _harden_file(tmp, drill_file, *, tamper=False, closed_with_failed_proof=False):
    """A harden record beside its proposed diff, tied to ``drill_file`` by ``record_sha256``."""
    d = harden_dict(hashlib.sha256(drill_file.read_bytes()).hexdigest())
    if closed_with_failed_proof:
        d["promises"][0]["proofs"]["escape"]["result"] = "failed"
    folder = tmp / "hardener"
    (folder / d["promises"][0]["diff_path"].split("/")[0]).mkdir(parents=True)
    diff_file = folder / d["promises"][0]["diff_path"]
    diff_file.write_bytes(CLOSED_DIFF + (b"+tampered\n" if tamper else b""))
    path = folder / "harden-record.json"
    path.write_bytes(harden_record_bytes(d))
    return path


def test_a_missing_or_bad_harden_record_is_refused_naming_the_argument(tmp, drill_file, capsys):
    err = refused(capsys, tmp, "--out", tmp / "s", "--drill", drill_file, "--harden", tmp / "h.json")
    assert "--harden" in err and "h.json" in err
    bad = tmp / "bad.json"
    bad.write_bytes(b'{"version": "1"}')
    err = refused(capsys, tmp, "--out", tmp / "s", "--drill", drill_file, "--harden", bad)
    assert "--harden bad.json" in err and "re-export" in err
    assert "--harden" in refused(capsys, tmp, "--out", tmp / "s", "--harden", tmp / "h.json")


def test_a_closed_promise_with_a_failed_proof_is_refused_naming_the_promise(tmp, drill_file, capsys):
    path = _harden_file(tmp, drill_file, closed_with_failed_proof=True)
    err = refused(capsys, tmp, "--out", tmp / "s", "--drill", drill_file, "--harden", path)
    assert "AC-1" in err and "--harden" in err


def test_a_good_run_with_a_harden_record_writes_the_hardener_page_and_the_links(tmp, drill_file, capsys):
    path = _harden_file(tmp, drill_file)
    out = tmp / "site"
    code, stdout, stderr = run(capsys, "--out", out, "--drill", drill_file, "--harden", path)
    assert (code, stderr) == (0, "")
    assert set(listing(out)) == SITE_NAMES | {"harden-1.html"}
    assert stdout.splitlines()[-1] == "Pages: 4"
    page = (out / "harden-1.html").read_text(encoding="utf-8")
    assert "the diff file does not match the record" in page  # AC-2: its diff file is not beside the record
    # AC-1: the diff beside the record matches its sha256, so it is shown; this run has no sidecar of the
    # drilled repository, and a name that only the diff holds (diff text never adds one) is redacted
    assert "+def " in page and "test_two" not in page and "&lt;redacted&gt;" in page
    assert "the drill record of this run was not given" not in page
    assert '<a href="map-1.html#row-1">' in page
    assert "harden-record.json" not in page and str(tmp) not in page


def test_a_tampered_diff_beside_the_record_is_not_shown(tmp, drill_file, capsys):
    path = _harden_file(tmp, drill_file, tamper=True)
    out = tmp / "site"
    assert run(capsys, "--out", out, "--drill", drill_file, "--harden", path)[0] == 0
    page = (out / "harden-1.html").read_text(encoding="utf-8")
    assert "+tampered" not in page and "+def test_two():" not in page
    assert page.count("the diff file does not match the record") == 2


def test_a_harden_record_with_no_drill_says_so_and_links_nothing(tmp, drill_file, capsys):
    path = _harden_file(tmp, drill_file)
    out = tmp / "site"
    assert run(capsys, "--out", out, "--harden", path)[0] == 0  # a harden-only run is a good run
    assert set(listing(out)) == {".nojekyll", "how.html", "index.html", "harden-1.html", "rr-site.json", "rr.css"}
    page = (out / "harden-1.html").read_text(encoding="utf-8")
    assert "the drill record of this run was not given" in page and "map-1.html" not in page


@pytest.mark.parametrize("title", ["", "   ", "x" * 121, "line\nbreak", "tab\there", "bell\x07", "nul\x00x", "c1\x85x"])
def test_a_bad_title_is_refused(tmp, drill_file, capsys, title):
    err = refused(capsys, tmp, "--out", tmp / "site", "--drill", drill_file, "--title", title)
    assert "--title" in err


def test_a_title_of_the_greatest_length_is_accepted(tmp, drill_file, capsys):
    code, _o, err = run(capsys, "--out", tmp / "site", "--drill", drill_file, "--title", "é" * 120)
    assert code == 0, err


@pytest.mark.parametrize("value", ["", "rr/", "/rr", "http://x/", "/a b/", "//host/", "/a?b/", "/a#b/", "C:/x/", "/é/"])
def test_a_bad_base_url_is_refused_naming_the_value(tmp, drill_file, capsys, value):
    err = refused(capsys, tmp, "--out", tmp / "site", "--drill", drill_file, "--base-url", value)
    assert "--base-url" in err and (value in err or repr(value) in err)


@pytest.mark.parametrize("value", ["/", "/rr/", "/a.b_c~d-e/f/"])
def test_a_good_base_url_is_accepted(tmp, drill_file, capsys, value):
    code, _o, err = run(capsys, "--out", tmp / "site", "--drill", drill_file, "--base-url", value)
    assert code == 0, err


@pytest.mark.parametrize(
    "value",
    ["http://github.com/a/b", "https://github.com/a", "https://gitlab.com/a/b", "https://github.com/a/b/",
     "https://github.com/a/b/c", "https://github.com/a b/c", "javascript:alert(1)", ""],
)
def test_a_bad_repo_url_is_refused_naming_the_value(tmp, drill_file, capsys, value):
    err = refused(capsys, tmp, "--out", tmp / "site", "--drill", drill_file, "--repo-url", value)
    assert "--repo-url" in err and (value in err or repr(value) in err)


def test_the_check_order_title_then_urls_then_records_then_out_folder(tmp, capsys):
    out = tmp / "src-of-trouble"
    missing = tmp / "nope.json"
    assert "--title" in refused(capsys, tmp, "--out", out, "--drill", missing, "--title", "", "--base-url", "bad")
    assert "--base-url" in refused(capsys, tmp, "--out", out, "--drill", missing, "--base-url", "bad", "--repo-url", "bad")
    assert "--repo-url" in refused(capsys, tmp, "--out", out, "--drill", missing, "--repo-url", "bad")
    err = refused(capsys, tmp, "--out", tmp, "--drill", missing)
    assert "--drill" in err and "nope.json" in err


@pytest.mark.parametrize("content", [None, b"", b"not json", b"[]", b'{"base_commit": "x"}', b"\xff\xfe\x00",
                                     b"\xef\xbb\xbf{}"])
def test_a_drill_record_that_does_not_load_names_the_argument_and_the_file(tmp, capsys, content):
    path = tmp / "bad-record.json"
    if content is not None:
        path.write_bytes(content)
    err = refused(capsys, tmp, "--out", tmp / "site", "--drill", path)
    assert "--drill" in err and "bad-record.json" in err


def test_a_folder_given_as_a_record_is_refused(tmp, capsys):
    (tmp / "adir").mkdir()
    err = refused(capsys, tmp, "--out", tmp / "site", "--drill", tmp / "adir")
    assert "--drill" in err and "adir" in err


def test_the_provider_loader_is_called_after_the_drill_files_are_read(tmp, capsys):
    called = []
    err = refused(capsys, tmp, "--out", tmp / "site", "--drill", tmp / "nope.json",
                  providers=lambda: called.append(1) or [StubProvider()])
    assert "--drill" in err and called == []


def test_a_provider_loader_that_raises_an_input_error_is_refused_naming_it(tmp, capsys):
    def load():
        raise InputError("--guard g.json: not a guard record")

    err = refused(capsys, tmp, "--out", tmp / "site", providers=load)
    assert "--guard g.json: not a guard record" in err


def test_a_loader_that_returns_nothing_and_no_other_record_is_refused(tmp, capsys):
    err = refused(capsys, tmp, "--out", tmp / "site", providers=lambda: [])
    assert "at least one record is needed" in err


def test_providers_give_their_pages_and_cards(tmp, capsys):
    out = tmp / "site"
    code, stdout, err = run(capsys, "--out", out,
                            providers=lambda: [StubProvider(1, "Guard 1"), StubProvider(2, "Guard 2")])
    assert code == 0, err
    assert {"guard-1.html", "guard-2.html"} <= set(listing(out))
    index = (out / "index.html").read_text(encoding="utf-8")
    assert index.count('class="rr-card"') == 2 and "Guard 1" in index and "Guard 2" in index
    assert stdout.splitlines()[-1] == "Pages: 4"


def test_an_out_folder_in_a_working_tree_that_is_not_docs_is_refused(tmp, drill_file, capsys):
    root = tmp / "work"
    (root / ".git").mkdir(parents=True)
    (root / "src").mkdir()
    (root / "README.md").write_bytes(SENTINEL)
    err = refused(capsys, tmp, "--out", root / "src", "--drill", drill_file)
    assert "docs" in err and "work" in err
    code, _o, e = run(capsys, "--out", root / "docs", "--drill", drill_file)
    assert code == 0, e


def test_an_out_that_is_a_file_is_refused(tmp, drill_file, capsys):
    target = tmp / "afile"
    target.write_bytes(SENTINEL)
    refused(capsys, tmp, "--out", target, "--drill", drill_file)
    assert target.read_bytes() == SENTINEL


def test_a_foreign_site_name_in_the_out_folder_is_refused_and_nothing_is_written(tmp, drill_file, capsys):
    out = tmp / "site"
    out.mkdir()
    (out / "index.html").write_bytes(SENTINEL)
    err = refused(capsys, tmp, "--out", out, "--drill", drill_file)
    assert "index.html" in err
    assert (out / "index.html").read_bytes() == SENTINEL


def test_a_hostile_previous_manifest_is_refused_with_nothing_touched(tmp, drill_file, capsys):
    out = tmp / "site"
    out.mkdir()
    outside = tmp / "README.md"
    outside.write_bytes(SENTINEL)
    (out / "rr-site.json").write_bytes(json.dumps({
        "files": [{"bytes": 1, "name": "../README.md", "sha256": "a" * 64}], "format": "rr-site/1", "sources": [],
    }).encode("utf-8"))
    err = refused(capsys, tmp, "--out", out, "--drill", drill_file)
    assert "../README.md" in err
    assert outside.read_bytes() == SENTINEL


class _BadProvider(StubProvider):
    """A provider whose page holds a forbidden element: the Output_Scan must stop the write."""

    def pages(self, ctx):
        page = Page(self.page_name, h("Guard"), "<h1>Guard</h1>\n<img src=\"x\">")
        return {self.page_name: render(page, ctx.nav, ctx.base_url)}


def test_an_output_scan_violation_exits_one_and_writes_nothing(tmp, drill_file, capsys):
    err = refused(capsys, tmp, "--out", tmp / "site", "--drill", drill_file, code=1,
                  providers=lambda: [_BadProvider(1)])
    assert "guard-1.html" in err and "<img>" in err


def test_a_write_failure_exits_one_names_the_file_and_reports_what_was_written(tmp, drill_file, capsys, monkeypatch):
    out = tmp / "site"
    real = os.replace

    def fail(src, dst, *a, **k):
        if Path(dst).name == "map-1.html":
            raise PermissionError(13, "locked")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", fail)
    monkeypatch.setattr(outdir, "_pause", lambda _s: None)
    code, stdout, stderr = run(capsys, "--out", out, "--drill", drill_file)
    assert code == 1 and "map-1.html" in stderr
    printed = stdout.splitlines()
    assert sorted(printed) == sorted(n for n in listing(out) if not n.endswith(".tmp"))
    assert "map-1.html" not in printed and "rr-site.json" not in printed


# ---------------------------------------------------------------------------
# --check
# ---------------------------------------------------------------------------


def test_check_exits_zero_on_the_same_site_and_writes_nothing(tmp, drill_file, capsys):
    out = tmp / "site"
    run(capsys, "--out", out, "--drill", drill_file)
    before = {n: (out / n).read_bytes() for n in listing(out)}
    code, stdout, stderr = run(capsys, "--out", out, "--drill", drill_file, "--check")
    assert (code, stdout, stderr) == (0, "", "")
    assert {n: (out / n).read_bytes() for n in listing(out)} == before


def test_check_names_a_hand_edit_a_missing_file_and_an_extra_file(tmp, drill_file, capsys):
    out = tmp / "site"
    run(capsys, "--out", out, "--drill", drill_file)
    (out / "index.html").write_bytes(b"edited\n")
    (out / "rr.css").unlink()
    (out / "README.md").write_bytes(SENTINEL)
    code, stdout, _e = run(capsys, "--out", out, "--drill", drill_file, "--check")
    assert code == 1
    assert sorted(stdout.splitlines()) == ["differs: index.html", "extra: README.md", "missing: rr.css"]
    assert (out / "index.html").read_bytes() == b"edited\n" and not (out / "rr.css").exists()


def test_check_on_a_missing_folder_lists_every_file_and_creates_nothing(tmp, drill_file, capsys):
    out = tmp / "never"
    code, stdout, _e = run(capsys, "--out", out, "--drill", drill_file, "--check")
    assert code == 1 and sorted(stdout.splitlines()) == sorted(f"missing: {n}" for n in SITE_NAMES)
    assert not out.exists()


def test_check_still_refuses_what_a_run_would_refuse(tmp, drill_file, capsys):
    root = tmp / "work"
    (root / ".git").mkdir(parents=True)
    (root / "src").mkdir()
    refused(capsys, tmp, "--out", root / "src", "--drill", drill_file, "--check")
    out = tmp / "site"
    out.mkdir()
    (out / "rr-site.json").write_bytes(b"not a manifest\n")  # a malformed manifest stays a hard refusal
    refused(capsys, tmp, "--out", out, "--drill", drill_file, "--check")


def test_check_reports_a_foreign_file_with_a_site_name_as_drift_and_writes_nothing(tmp, drill_file, capsys):
    """--check reads only: a file that a run would refuse to overwrite is a difference, not a refusal."""
    out = tmp / "site"
    out.mkdir()
    (out / "index.html").write_bytes(SENTINEL)
    before = {p.relative_to(tmp).as_posix(): p.read_bytes() for p in tmp.rglob("*") if p.is_file()}
    code, stdout, stderr = run(capsys, "--out", out, "--drill", drill_file, "--check")
    assert code == 1, stderr
    assert sorted(stdout.splitlines()) == sorted(
        ["differs: index.html"] + [f"missing: {n}" for n in SITE_NAMES - {"index.html"}])
    assert {p.relative_to(tmp).as_posix(): p.read_bytes() for p in tmp.rglob("*") if p.is_file()} == before


def test_check_with_only_the_manifest_missing_is_drift_not_a_refusal(tmp, drill_file, capsys):
    out = tmp / "site"
    assert run(capsys, "--out", out, "--drill", drill_file)[0] == 0
    (out / "rr-site.json").unlink()
    before = {n: (out / n).read_bytes() for n in listing(out)}
    code, stdout, stderr = run(capsys, "--out", out, "--drill", drill_file, "--check")
    assert (code, stdout, stderr) == (1, "missing: rr-site.json\n", "")
    assert {n: (out / n).read_bytes() for n in listing(out)} == before  # --check repairs nothing


def test_check_still_refuses_a_link_at_a_site_name(tmp, drill_file, capsys, monkeypatch):
    out = tmp / "site"
    assert run(capsys, "--out", out, "--drill", drill_file)[0] == 0
    real_lstat = os.lstat

    class Reparse:
        st_mode = 0o100644
        st_file_attributes = 0x400
        st_size = 0
        st_dev = st_ino = 0

    monkeypatch.setattr(os, "lstat", lambda p, *a, **k: Reparse() if Path(p).name == "map-1.html"
                        else real_lstat(p, *a, **k))
    err = refused(capsys, tmp, "--out", out, "--drill", drill_file, "--check")
    assert "map-1.html" in err


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): privacy of the manifest and the pages, end to end
# ---------------------------------------------------------------------------


def test_a_record_in_a_folder_with_private_text_leaves_no_trace_in_any_file(tmp, capsys):
    root = tmp / "work"
    (root / ".git").mkdir(parents=True)
    folder = root / "sentinel.person@example.invalid"
    folder.mkdir()
    record = folder / "drill.json"
    d = golden_drill_dict()
    d["criteria"][0]["text"] = "Reads <b>/opt/alice/x and `/home/alice/y` and **C:**\\Users\\alice"
    d["rabbits"][0]["claim"] = "<b>/opt/alice/z"
    record.write_bytes(drill_record_bytes(d))
    code, _o, err = run(capsys, "--out", root / "docs", "--drill", record)
    assert code == 0, err
    for name in listing(root / "docs"):
        data = (root / "docs" / name).read_bytes()
        for secret in (b"sentinel.person", b"example.invalid", b"alice", b"/opt/", b"/home/"):
            assert secret not in data, (name, secret)
    manifest = json.loads((root / "docs" / "rr-site.json").read_bytes())
    (source,) = manifest["sources"]
    assert source["sha256"] == hashlib.sha256(record.read_bytes()).hexdigest()
    assert source["run_id"] == source["sha256"][:12]
    code, stdout, _e = run(capsys, "--out", root / "docs", "--drill", record, "--check")
    assert (code, stdout) == (0, "")


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): the displayed command rebuilds the same bytes
# ---------------------------------------------------------------------------


def _shown_check_words(how: Path) -> list[str]:
    _command, check = shown_commands(how.read_text(encoding="utf-8"))
    words = powershell_words(check)
    assert words[:3] == ["python", "-m", "redrabbit.report"]
    return words[3:]


def _run_in(capsys, folder: Path, words: list[str]):
    here = os.getcwd()
    os.chdir(folder)
    try:
        return run(capsys, *words)
    finally:
        os.chdir(here)  # a Windows folder cannot be removed while it is the working folder


@pytest.mark.parametrize(
    "options",
    [
        [],
        ["--title", "Library & archive's report"],
        ["--title", "Red Rabbit report"],
        ["--base-url", "/"],
    ],
)
def test_the_shown_check_command_reproduces_the_current_bytes(tmp, capsys, options):
    root = tmp / "work"
    (root / ".git").mkdir(parents=True)
    (root / "records").mkdir()
    (root / "records" / "drill-record.json").write_bytes(drill_record_bytes(golden_drill_dict()))
    # A name without a space: under the allowlist a path is cut at a space (Requirement 15.15), so a
    # spaced record name is shown as a placeholder, not as an exact command.
    (root / "records" / "second-one.json").write_bytes(drill_record_bytes(make_drill_dict()))
    code, _o, err = run(capsys, "--out", root / "docs", "--drill", root / "records" / "drill-record.json",
                        "--drill", root / "records" / "second-one.json", *options)
    assert code == 0, err
    words = _shown_check_words(root / "docs" / "how.html")
    if "--base-url" in options:
        # A bare "/" is a path chunk under the allowlist (Requirement 15.2), so the shown command
        # holds the placeholder <base-url>; the reader fills in the value given here.
        assert "<base-url>" in words
        words = ["/" if w == "<base-url>" else w for w in words]
    assert not any(isinstance(w, Placeholder) for w in words)  # the ordinary case is an exact command
    code, stdout, err = _run_in(capsys, root, words)
    assert (code, stdout, err) == (0, "", "")


def test_a_template_command_with_its_placeholders_filled_in_reproduces_the_bytes(tmp, drill_file, capsys):
    out = tmp / "site"
    url = "https://github.com/acme/red-rabbit"
    code, _o, err = run(capsys, "--out", out, "--drill", drill_file, "--title", "R\u00e9sum\u00e9",
                        "--base-url", "/rr/", "--repo-url", url)
    assert code == 0, err
    words = _shown_check_words(out / "how.html")
    fill = {"<drill-1>": str(drill_file), "<title>": "R\u00e9sum\u00e9", "<base-url>": "/rr/", "<repo-url>": url}
    assert sorted(w for w in words if isinstance(w, Placeholder)) == sorted(fill)
    filled = [fill.get(w, w) for w in words]
    filled[filled.index("--out") + 1] = str(out)  # the reader's own folder in place of docs
    code, stdout, err = run(capsys, *filled)
    assert (code, stdout, err) == (0, "", "")


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): a failed write leaves nothing in the way of the retry
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first_build", [True, False])
def test_a_failed_late_write_is_rolled_back_and_the_retry_succeeds(tmp, drill_file, capsys, monkeypatch, first_build):
    out = tmp / "site"
    second = tmp / "records" / "second.json"
    second.write_bytes(drill_record_bytes(make_drill_dict()))
    if not first_build:
        assert run(capsys, "--out", out, "--drill", drill_file)[0] == 0
    before = {n: (out / n).read_bytes() for n in listing(out)}
    real = os.replace

    def fail_on_the_manifest(src, dst, *a, **k):
        if Path(dst).name == "rr-site.json":
            raise OSError(28, "No space left on device")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", fail_on_the_manifest)
    code, stdout, stderr = run(capsys, "--out", out, "--drill", drill_file, "--drill", second)
    assert code == 1 and "rr-site.json" in stderr
    monkeypatch.setattr(os, "replace", real)
    left = set(listing(out))
    assert not [n for n in left if n.endswith(".tmp")]
    assert "map-2.html" not in left  # created by the failed run, so removed again
    assert left == set(before)  # a first build leaves nothing; a rebuild leaves the old file set
    if not first_build:
        assert (out / "rr-site.json").read_bytes() == before["rr-site.json"]
    assert sorted(stdout.splitlines()) == sorted(n for n in left if n != "rr-site.json")
    code, _o, err = run(capsys, "--out", out, "--drill", drill_file, "--drill", second)
    assert code == 0, err
    assert set(listing(out)) == SITE_NAMES | {"map-2.html"}


def test_check_with_a_scan_violation_exits_one(tmp, drill_file, capsys):
    code, _o, err = run(capsys, "--out", tmp / "site", "--drill", drill_file, "--check",
                        providers=lambda: [_BadProvider(1)])
    assert code == 1 and "<img>" in err


# ---------------------------------------------------------------------------
# The two entry points
# ---------------------------------------------------------------------------


def test_the_parser_of_the_guard_command_takes_guard_records_and_the_other_does_not():
    guard = cli.build_parser(guard=True)
    ns = guard.parse_args(["--out", "o", "--guard", "a.json", "--guard", "b.json"])
    assert ns.guard == ["a.json", "b.json"]
    plain = cli.build_parser()
    ns = plain.parse_args(["--out", "o", "--drill", "d.json"])
    assert ns.drill == ["d.json"] and ns.check is False and ns.title is None


def test_python_dash_m_redrabbit_report_runs_the_command(tmp, drill_file, monkeypatch):
    monkeypatch.undo()  # this one test starts python itself, so it lifts the no-process guard
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(redrabbit.__file__).resolve().parent.parent)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    out = tmp / "site"
    done = subprocess.run(
        [sys.executable, "-m", "redrabbit.report", "--out", str(out), "--drill", str(drill_file)],
        capture_output=True, encoding="utf-8", errors="replace", env=env, cwd=str(tmp), timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert set(listing(out)) == SITE_NAMES and done.stdout.splitlines()[-1] == "Pages: 3"
    nothing = subprocess.run(
        [sys.executable, "-m", "redrabbit.report"],
        capture_output=True, encoding="utf-8", errors="replace", env=env, cwd=str(tmp), timeout=120,
    )
    assert nothing.returncode == 2 and "--out" in nothing.stderr


# ---------------------------------------------------------------------------
# Final fix (item 2): the state that the preflight prepared is the one that the write uses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("change", ["new-inode-same-bytes", "in-place-same-length"])
def test_a_listed_output_changed_between_the_preflight_and_the_write_is_not_overwritten(
    tmp, drill_file, capsys, monkeypatch, change
):
    out = tmp / "site"
    second = tmp / "records" / "second.json"
    second.write_bytes(drill_record_bytes(make_drill_dict()))
    assert run(capsys, "--out", out, "--drill", drill_file)[0] == 0
    old_manifest = (out / "rr-site.json").read_bytes()
    target = out / "index.html"
    real_preflight = outdir.preflight

    def preflight_then_change(state, files, **kwargs):
        prepared = real_preflight(state, files, **kwargs)  # what the command sees is what it keeps
        if change == "new-inode-same-bytes":
            spare = target.with_name("index.html.spare")
            spare.write_bytes(target.read_bytes())
            os.replace(spare, target)
        else:
            data = target.read_bytes()
            with open(target, "r+b") as handle:
                handle.write(bytes([data[0] ^ 1]) + data[1:])
        return prepared

    monkeypatch.setattr(outdir, "preflight", preflight_then_change)
    code, stdout, stderr = run(capsys, "--out", out, "--drill", drill_file, "--drill", second)
    changed_after = target.read_bytes()
    assert code == 1 and "index.html" in stderr
    assert (out / "rr-site.json").read_bytes() == old_manifest  # the old manifest stays
    assert "map-2.html" not in listing(out)
    printed = stdout.splitlines()
    assert "index.html" not in printed and "rr-site.json" not in printed  # nothing claims what was refused
    assert not [n for n in listing(out) if n.endswith(".tmp") or n.startswith(".rr-stage-")]
    # The change is still there: the command did not write its own bytes over it.
    assert b"Drill 2" not in changed_after
