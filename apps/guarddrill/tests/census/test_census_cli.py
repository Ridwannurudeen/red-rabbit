"""Tests for the census command line (task 5.3).

Covers Requirements 2.1 to 2.7, 4.15 and 13.8: argument order and the first-failure-only
message, exit code 2 with no folder, process or network, the folder rules, an unknown
``--only`` Label, the ``partial`` flag, exit codes 0 and 1, the last line and the
``nothing was sent`` line. The cloner and the gate are injected; no kiro-cli and no bwrap
start, and no network connection is made.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from guarddrill.census import cli, records
from guarddrill.census.clone import CloneResult, real_cloner

from _census_support import (
    SpawnRecorder,
    make_clone_dirs,
    make_entry,
    make_temp_root,
    remove_tree,
)

ENTRY = {"url": "https://example.invalid/o/r", "sha": "a" * 40, "licence": "MIT",
         "chosen": "2026-01-02", "current_kiroween_2026": False}


# ----------------------------------------------------------------------------- helpers


@pytest.fixture
def root():
    path = make_temp_root("census-cli-")
    yield path
    remove_tree(path)


@pytest.fixture
def quiet(monkeypatch):
    """Record every process start and every network attempt; both are blocked.

    The recorder and the network log are returned so a test can assert both stayed empty.
    """
    recorder = SpawnRecorder()
    recorder.patch_popen(monkeypatch, block=True)
    network: list[str] = []

    def refuse(*args, **kwargs):
        network.append(repr(args[:2]))
        raise OSError("network blocked in test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    return recorder, network


def write_list(root: Path, n: int = 3, name: str = "list.json", **over) -> Path:
    entries = [dict(ENTRY, sha="%040x" % (i + 1), **over) for i in range(n)]
    path = root / name
    path.write_text(json.dumps({"version": 1, "entries": entries}), encoding="utf-8")
    return path


def argv_for(root: Path, lst: Path | None = None, *, work: Path | None = None,
             out: Path | None = None, only: tuple[str, ...] = ()) -> list[str]:
    argv = ["--list", str(lst or write_list(root)),
            "--work", str(work or root / "work"), "--out", str(out or root / "out")]
    for label in only:
        argv += ["--only", label]
    return argv


def ok_gate(args):
    return cli.GateResult(True, "", "bwrap", "passed", "linux")


def refusing_gate(args):
    return cli.GateResult(False, "gate says no", None, "unavailable", "linux")


def failing_cloner(entry, work, dirs):
    return CloneResult(False, ("clone failed",))


def run(args, *, gate=ok_gate, cloner=failing_cloner) -> int:
    return cli.run_census(args, cloner=cloner, gate=gate)


def untouched(*paths: Path) -> bool:
    return all(not p.exists() for p in paths)


def stderr_lines(capsys) -> list[str]:
    return [line for line in capsys.readouterr().err.splitlines() if line]


# ----------------------------------------------------------------------------- 2.1, 2.2


@pytest.mark.parametrize("missing", ["--list", "--work", "--out"])
def test_missing_required_argument_exits_2_and_names_it(root, quiet, capsys, missing) -> None:
    argv = argv_for(root)
    at = argv.index(missing)
    del argv[at:at + 2]
    assert cli.main(argv) == 2
    err = stderr_lines(capsys)
    assert len(err) == 1 and missing in err[0]
    assert not quiet[0].spawns and not quiet[1]
    assert untouched(root / "work", root / "out")


def test_only_is_optional_and_repeatable(root) -> None:
    args = cli.parse_args(argv_for(root, only=("C01", "C03")))
    assert args.only == ("C01", "C03")
    assert cli.parse_args(argv_for(root)).only == ()


def test_allow_no_landlock_option(root) -> None:
    argv = argv_for(root)
    assert cli.parse_args(argv).allow_no_landlock is False
    assert cli.parse_args([*argv, "--allow-no-landlock"]).allow_no_landlock is True


# ----------------------------------------------------------------------------- 2.3, 2.5


def test_list_error_is_reported_before_an_unknown_only_label(root, quiet, capsys) -> None:
    bad = root / "bad.json"
    bad.write_text("{", encoding="utf-8")
    argv = argv_for(root, bad, only=("C99",))
    assert cli.main(argv) == 2
    err = stderr_lines(capsys)
    assert len(err) == 1 and "--list" in err[0] and "C99" not in err[0]


def test_unknown_only_label_is_reported_before_a_folder_error(root, quiet, capsys) -> None:
    work = root / "OneDrive" / "work"
    assert cli.main(argv_for(root, work=work, only=("C99",))) == 2
    err = stderr_lines(capsys)
    assert len(err) == 1 and "C99" in err[0] and "OneDrive" not in err[0]


def test_folder_error_is_reported_before_the_gate(root, quiet, capsys) -> None:
    called: list[object] = []

    def gate(args):
        called.append(args)
        return ok_gate(args)

    work = root / "OneDrive" / "work"
    code = cli.main(argv_for(root, work=work))
    assert code == 2 and not called
    assert "--work" in stderr_lines(capsys)[0]


def test_unreadable_list_exits_2(root, quiet, capsys) -> None:
    assert cli.main(argv_for(root, root / "no-such-list.json")) == 2
    assert "--list" in stderr_lines(capsys)[0]


def test_failed_checks_create_nothing_start_nothing_and_use_no_network(
        root, quiet, capsys) -> None:
    lst = write_list(root)
    cases = [
        argv_for(root, lst, only=("C09",)),
        argv_for(root, lst, work=root / "OneDrive" / "w"),
        argv_for(root, lst, work=root / "same", out=root / "same"),
        argv_for(root, root / "missing.json"),
    ]
    for argv in cases:
        assert cli.main(argv) == 2
    recorder, network = quiet
    assert not recorder.spawns and not network
    assert sorted(p.name for p in root.iterdir()) == ["list.json"]


# ----------------------------------------------------------------------------- 2.4 folder rules


def test_work_inside_a_git_working_tree_is_refused(root, quiet, capsys) -> None:
    (root / "repo" / ".git").mkdir(parents=True)
    assert cli.main(argv_for(root, work=root / "repo" / "w")) == 2
    err = stderr_lines(capsys)
    assert len(err) == 1 and "--work" in err[0] and "git working tree" in err[0]


def test_out_inside_a_git_working_tree_is_refused(root, quiet, capsys) -> None:
    (root / "repo" / ".git").mkdir(parents=True)
    assert cli.main(argv_for(root, out=root / "repo" / "o")) == 2
    assert "--out" in stderr_lines(capsys)[0]


@pytest.mark.parametrize("component", ["OneDrive", "onedrive", "ONEDRIVE"])
def test_onedrive_component_is_refused_in_any_letter_case(root, quiet, capsys, component) -> None:
    assert cli.main(argv_for(root, out=root / component / "o")) == 2
    err = stderr_lines(capsys)
    assert "--out" in err[0] and "OneDrive" in err[0]
    assert not (root / component).exists()


def test_existing_file_is_refused(root, quiet, capsys) -> None:
    afile = root / "afile"
    afile.write_text("x", encoding="utf-8")
    assert cli.main(argv_for(root, work=afile)) == 2
    assert "--work" in stderr_lines(capsys)[0]
    assert cli.main(argv_for(root, out=afile)) == 2
    assert "--out" in stderr_lines(capsys)[0]


@pytest.mark.parametrize("work,out", [
    ("same", "same"), ("outer", "outer/inner"), ("outer/inner", "outer"),
])
def test_equal_or_nested_work_and_out_are_refused(root, quiet, capsys, work, out) -> None:
    assert cli.main(argv_for(root, work=root / work, out=root / out)) == 2
    assert "--out and --work" in stderr_lines(capsys)[0]
    assert untouched(root / "same", root / "outer")


def test_non_empty_work_is_refused(root, quiet, capsys) -> None:
    work = root / "work"
    work.mkdir()
    (work / "leftover.txt").write_text("x", encoding="utf-8")
    assert cli.main(argv_for(root, work=work)) == 2
    assert "--work" in stderr_lines(capsys)[0]
    assert [p.name for p in work.iterdir()] == ["leftover.txt"]


def test_existing_empty_work_is_accepted(root) -> None:
    work = root / "work"
    work.mkdir()
    assert cli.parse_args(argv_for(root, work=work)).work == work


# ----------------------------------------------------------------------------- 2.3 --only


def test_unknown_only_label_exits_2_and_names_it(root, quiet, capsys) -> None:
    assert cli.main(argv_for(root, only=("C01", "C04"))) == 2
    err = stderr_lines(capsys)
    assert len(err) == 1 and "C04" in err[0]
    assert untouched(root / "work", root / "out")


def test_lowercase_only_label_is_unknown(root, quiet, capsys) -> None:
    assert cli.main(argv_for(root, only=("c01",))) == 2


# ----------------------------------------------------------------------------- 2.6 partial and exit codes


def test_only_sets_the_partial_flag_and_keeps_label_positions(root, quiet) -> None:
    args = cli.parse_args(argv_for(root, only=("C03",)))
    assert run(args) == 0
    rec = records.decode_record((args.out / "census-record.json").read_bytes())
    assert [t.label for t in rec.labels] == ["C03"]
    assert rec.partial is True and rec.listed == 3 and rec.unselected == ["C01", "C02"]


def test_full_run_is_not_partial(root, quiet) -> None:
    args = cli.parse_args(argv_for(root))
    assert run(args) == 0
    rec = records.decode_record((args.out / "census-record.json").read_bytes())
    assert rec.partial is False and rec.unselected == []
    assert [t.label for t in rec.labels] == ["C01", "C02", "C03"]


def test_exit_0_when_every_label_is_did_not_run(root, quiet, capsys) -> None:
    args = cli.parse_args(argv_for(root))
    assert run(args) == 0
    rec = records.decode_record((args.out / "census-record.json").read_bytes())
    assert all(t.state == "DID NOT RUN" for t in rec.labels)


def test_gate_refusal_exits_1_prints_reason_and_creates_nothing(root, quiet, capsys) -> None:
    args = cli.parse_args(argv_for(root))
    assert run(args, gate=refusing_gate) == 1
    assert any("gate says no" in line for line in stderr_lines(capsys))
    assert untouched(args.work, args.out)
    assert not quiet[0].spawns


def test_unwritable_output_exits_1_with_the_reason_on_stderr(root, quiet, capsys) -> None:
    args = cli.parse_args(argv_for(root))
    (args.out).mkdir()
    (args.out / "census-record.json").mkdir()  # the record file cannot be written over a folder
    assert run(args) == 1
    err = stderr_lines(capsys)
    assert err and err[-1].startswith("census: cannot write the outputs")
    assert not (args.out / "published").exists()


def test_usage_error_exit_code_is_2_and_run_codes_are_0_and_1() -> None:
    assert (cli.EXIT_OK, cli.EXIT_REFUSED, cli.EXIT_USAGE) == (0, 1, 2)


# ----------------------------------------------------------------------------- 2.7, 13.8 last line


def test_last_line_counts_drilled_did_not_run_and_published_path(root, quiet, capsys) -> None:
    args = cli.parse_args(argv_for(root))
    assert run(args) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == "census: drilled 0, DID NOT RUN 3, published %s" % (args.out / "published")


def test_last_line_counts_only_the_selected_labels(root, quiet, capsys) -> None:
    args = cli.parse_args(argv_for(root, only=("C01", "C02")))
    assert run(args) == 0
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith("census: drilled 0, DID NOT RUN 2, published ")


def test_nothing_was_sent_is_printed_on_a_finished_run(root, quiet, capsys) -> None:
    args = cli.parse_args(argv_for(root))
    assert run(args) == 0
    out = capsys.readouterr().out.splitlines()
    assert "census: nothing was sent" in out
    assert out.index("census: nothing was sent") < len(out) - 1


def test_nothing_was_sent_is_not_printed_when_the_gate_refuses(root, quiet, capsys) -> None:
    args = cli.parse_args(argv_for(root))
    assert run(args, gate=refusing_gate) == 1
    assert "nothing was sent" not in capsys.readouterr().out


def test_a_run_starts_only_the_git_version_probe_and_no_network_connection(root, quiet) -> None:
    args = cli.parse_args(argv_for(root))
    assert run(args) == 0
    recorder, network = quiet
    assert [s.argv for s in recorder.spawns] == [["git", "-c", "safe.bareRepository=explicit", "--version"]]
    assert not network


def test_work_folder_is_left_empty(root, quiet) -> None:
    args = cli.parse_args(argv_for(root))
    assert run(args) == 0
    assert list(args.work.iterdir()) == []


# ----------------------------------------------------------------------------- 4.15 https only


@pytest.mark.parametrize("url", [
    "file:///tmp/repo", "file://localhost/tmp/repo", "http://example.invalid/o/r",
    "ssh://example.invalid/o/r", "git://example.invalid/o/r",
])
def test_real_command_refuses_file_and_http_urls(root, quiet, capsys, url) -> None:
    lst = write_list(root, 1, url=url)
    scheme = url.split(":", 1)[0]
    assert cli.main(argv_for(root, lst)) == 2
    err = stderr_lines(capsys)
    assert len(err) == 1 and "entries[0]" in err[0] and scheme in err[0]
    assert untouched(root / "work", root / "out")
    recorder, network = quiet
    assert not recorder.spawns and not network


@pytest.mark.parametrize("url", ["file:///tmp/repo", "http://example.invalid/o/r", "/tmp/repo"])
def test_real_cloner_starts_nothing_for_a_non_https_url(root, url) -> None:
    recorder = SpawnRecorder()
    dirs = make_clone_dirs(root / "work")
    result = real_cloner(make_entry(url=url), root / "work", dirs, run=recorder)
    assert result.ok is False and result.reasons == ("clone failed",)
    assert not recorder.spawns
    assert not (root / "work").exists()
