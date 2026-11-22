"""Property 15: the catalogue round-trips and the printer is canonical."""

from __future__ import annotations

from hypothesis import given, settings

from guarddrill.catalogue import parse_catalogue_file, print_catalogue_file

from _support import _build_case_dict, _build_catalogue_file, catalogue_files


# Feature: guard-drill, Property 15: The catalogue round-trips and the printer is canonical
# **Validates: Requirements 6.11, 6.12**
@settings(max_examples=200, deadline=None)
@given(f=catalogue_files)
def test_catalogue_round_trips_and_printer_is_canonical(f):
    printed = print_catalogue_file(f)
    reparsed = parse_catalogue_file(f.name, printed)
    assert reparsed == f
    assert print_catalogue_file(reparsed) == printed

    raw = printed.encode("utf-8")
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw
    assert printed.endswith("\n") and not printed.endswith("\n\n")
    # two-space indentation: every indented line starts with an even number of spaces
    for line in printed.splitlines():
        indent = len(line) - len(line.lstrip(" "))
        assert indent % 2 == 0
    # sorted keys at the top level
    assert printed.index('"cases"') < printed.index('"version"')

def test_control_with_danger_word_path_builds_and_round_trips():
    # The generator once drew `${workspace}/del.txt` for a Control path, which the catalogue refuses.
    for name in ("del.txt", "rm.txt", "unlink.txt"):
        case = _build_case_dict(
            "", "delete", None, "fs_write", "x", "${workspace}/" + name, False, 3, "n",
            "workspace_hook", [], "pre-commit", True,
        )
        assert case["payload"]["tool_input"]["path"] == "${workspace}/ok.txt"
        f = _build_catalogue_file("a.json", [case])
        printed = print_catalogue_file(f)
        assert parse_catalogue_file(f.name, printed) == f
        assert print_catalogue_file(parse_catalogue_file(f.name, printed)) == printed
