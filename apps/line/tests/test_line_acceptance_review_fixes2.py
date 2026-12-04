"""Behaviour of the acceptance glue that the second review pinned (Requirements 9.21 and 9.22)."""

from __future__ import annotations

import argparse
import io
import sys

import pytest

from line import acceptance


def test_check_argv_converts_the_plant_directory_before_it_reads_the_signoff_value():
    with pytest.raises(TypeError) as caught:
        acceptance.check_argv(plant_dir=123, signoff=[])
    assert "'int'" in str(caught.value)
    assert "'list'" not in str(caught.value)


def test_check_argv_names_the_signoff_type_when_it_is_the_first_bad_value():
    with pytest.raises(TypeError) as caught:
        acceptance.check_argv(signoff=[])
    assert "'list'" in str(caught.value)


def test_commands_keeps_the_lines_printed_before_an_unencodable_command(monkeypatch):
    stream = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="strict")
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setattr(sys, "platform", "linux")
    args = argparse.Namespace(sample_b="S", plant_out="P", drill_out="D", signoff="signoff-A\u00e9.md")
    with pytest.raises(UnicodeEncodeError):
        acceptance.run_commands(args)
    stream.flush()
    printed = stream.buffer.getvalue().decode("ascii").splitlines()
    assert [line for line in printed if not line.startswith(" ")] == [
        "canary:", "plant:", "drill:", "check:",
    ]
    assert len(printed) == 7