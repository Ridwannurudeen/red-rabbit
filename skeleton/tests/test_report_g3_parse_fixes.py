"""Regressions for hostile rabbit JSON and the proposed-diff folder boundary."""

from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import replace

import pytest

from _report_g3 import spot_drill_dict, write_rabbit_folder
from _report_support import drill_record_bytes, temp_folder
from redrabbit.inputs import InputError
from redrabbit.manifest import parse_manifest
from redrabbit.report import cli, outdir
from redrabbit.report.hardenread import HoleView


@pytest.fixture
def tmp():
    with temp_folder("rr-g3-parse-") as path:
        yield path


@pytest.fixture(params=["array", "object"])
def deeply_nested_json(request):
    if request.param == "array":
        return "[" * 100_000 + "]" * 100_000
    return '{"a":' * 100_000 + "1" + "}" * 100_000


def test_the_manifest_parser_refuses_json_that_exceeds_the_decoder_depth(deeply_nested_json):
    with pytest.raises(InputError, match="rabbits.json: invalid JSON"):
        parse_manifest(deeply_nested_json, ["r1.diff"], ["AC-1"])


@pytest.mark.parametrize("check", [False, True])
def test_spot_refuses_deep_rabbit_json_before_reading_blobs_or_writing(
    tmp, capsys, monkeypatch, deeply_nested_json, check
):
    data = spot_drill_dict()
    record = tmp / "drill-record.json"
    record.write_bytes(drill_record_bytes(data))
    rabbits = write_rabbit_folder(tmp / "rabbits", data)
    (rabbits / "rabbits.json").write_text(deeply_nested_json, encoding="utf-8")
    repo = tmp / "repo"
    repo.mkdir()
    out = tmp / "site"
    out.mkdir()
    sentinel = b"the existing output must stay unchanged\n"
    (out / "sentinel.txt").write_bytes(sentinel)

    def refuse_blob_reader(*args):
        raise AssertionError("invalid rabbit JSON reached the blob reader")

    monkeypatch.setattr(cli.gitblob, "BlobReader", refuse_blob_reader)
    args = ["--out", str(out), "--drill", str(record), "--spot", str(record),
            "--rabbits", str(rabbits), "--repo", str(repo)]
    if check:
        args.append("--check")
    assert cli.main(args) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--rabbits rabbits: rabbits.json: invalid JSON" in captured.err
    assert "Traceback" not in captured.err
    assert {path.name: path.read_bytes() for path in out.iterdir()} == {"sentinel.txt": sentinel}


def test_spot_wraps_a_parser_recursion_error_at_the_rabbit_input_boundary(tmp, capsys, monkeypatch):
    data = spot_drill_dict()
    record = tmp / "drill-record.json"
    record.write_bytes(drill_record_bytes(data))
    rabbits = write_rabbit_folder(tmp / "rabbits", data)
    repo = tmp / "repo"
    repo.mkdir()

    def fail_parser(*args):
        raise RecursionError("decoder depth exceeded")

    monkeypatch.setattr(cli, "parse_manifest", fail_parser)
    out = tmp / "site"
    assert cli.main(["--out", str(out), "--drill", str(record), "--spot", str(record),
                     "--rabbits", str(rabbits), "--repo", str(repo)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--rabbits rabbits: rabbits.json: invalid JSON: decoder depth exceeded" in captured.err
    assert "Traceback" not in captured.err and not out.exists()


def make_junction(link, target):
    done = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True, encoding="utf-8", errors="replace", check=True,
    )
    assert done.returncode == 0 and outdir.is_link(os.lstat(link))


@pytest.mark.skipif(os.name != "nt", reason="real NTFS junction regression")
@pytest.mark.parametrize("relative", ["proposed.diff", "one/two/proposed.diff"])
def test_a_junction_above_the_record_folder_allows_a_matching_diff(tmp, relative):
    real = tmp / "real"
    folder = real / "records"
    target = folder.joinpath(*relative.split("/"))
    target.parent.mkdir(parents=True)
    data = b"+inside\n"
    target.write_bytes(data)
    hole = HoleView("AC-1", 1, True, "CLOSED", None, "", (), relative,
                    hashlib.sha256(data).hexdigest(), ())
    link = tmp / "ancestor"
    make_junction(link, real)
    try:
        record = link / "records" / "harden-record.json"
        assert cli._diff_beside(record, hole) == data.decode("utf-8")
    finally:
        os.rmdir(link)


@pytest.mark.skipif(os.name != "nt", reason="real NTFS junction regression")
@pytest.mark.parametrize("part", ["record folder", "internal folder"])
def test_a_junction_at_or_inside_the_record_folder_still_refuses_the_diff(tmp, part):
    real = tmp / "real"
    real.mkdir()
    data = b"+inside\n"
    (real / "proposed.diff").write_bytes(data)
    folder = tmp / "records"
    if part == "record folder":
        link, relative = folder, "proposed.diff"
    else:
        folder.mkdir()
        link, relative = folder / "inside", "inside/proposed.diff"
    hole = HoleView("AC-1", 1, True, "CLOSED", None, "", (), "proposed.diff",
                    hashlib.sha256(data).hexdigest(), ())
    make_junction(link, real)
    try:
        assert cli._diff_beside(folder / "harden-record.json", replace(hole, diff_path=relative)) is None
    finally:
        os.rmdir(link)
