"""Property 15: the catalogue round-trips and the printer is canonical."""

from __future__ import annotations

from hypothesis import given, settings

from guarddrill.catalogue import parse_catalogue_file, print_catalogue_file

from _support import catalogue_files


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
