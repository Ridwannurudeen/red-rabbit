"""Property test for the slice maps: rendering is a pure function of the record."""

from __future__ import annotations

import html
import os
import re
import tempfile
import time
from html.parser import HTMLParser
from unittest import mock

from hypothesis import given, settings, strategies as st

from redrabbit.maphtml import render_html
from redrabbit.maptext import render_text
from redrabbit.records import (
    CodeRabbit,
    DrillRecord,
    GateAnswer,
    Promise,
    ReviewerSettings,
    drill_record_from_dict,
    drill_record_to_dict,
)

from _slice_strategies import st_drill_record


def _render(record) -> tuple[bytes, bytes]:
    return (
        render_text(record).encode("utf-8"),
        render_html(record).encode("utf-8"),
    )


# Feature: slice, Property 1: Rendering is a pure function of the record
@settings(max_examples=100, deadline=None)
@given(st_drill_record())
def test_rendering_is_a_pure_function_of_the_record(record):
    """**Validates: Requirements 11.1, 11.9, 14.1, 14.2, 14.3, 14.4, 14.8**"""
    first = _render(record)
    assert _render(record) == first

    round_tripped = drill_record_from_dict(drill_record_to_dict(record))
    assert _render(round_tripped) == first

    old_cwd = os.getcwd()
    old_env = os.environ.get("RR_SLICE_PROBE")
    try:
        with tempfile.TemporaryDirectory() as other:
            os.chdir(other)
            os.environ["RR_SLICE_PROBE"] = "changed"
            with mock.patch.object(time, "time", return_value=4102444800.0), mock.patch.object(
                time, "monotonic", return_value=12345.0
            ), mock.patch.object(time, "perf_counter", return_value=6789.0):
                assert _render(record) == first
            os.chdir(old_cwd)
    finally:
        os.chdir(old_cwd)
        if old_env is None:
            os.environ.pop("RR_SLICE_PROBE", None)
        else:
            os.environ["RR_SLICE_PROBE"] = old_env


class _Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[str] = []
        self.attrs: list[tuple[str, str, str | None]] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs.extend((tag, k, v) for k, v in attrs)

    def handle_data(self, data):
        self.text.append(data)


_HOSTILE_CHARS = st.text(alphabet="<>&\"'", max_size=6)


@st.composite
def _st_tokenised_record(draw):
    """A record whose every rendered string is a unique token plus hostile characters."""
    counter = iter(range(10_000))
    strings: list[str] = []

    def s(max_len: int | None = None) -> str:
        value = f"q{next(counter):03d}z" + draw(_HOSTILE_CHARS)
        if max_len is not None:
            value = value[:max_len]
        strings.append(value)
        return value

    n_criteria = draw(st.integers(0, 3))
    criteria = [Promise(id=s(), text=s(), source_line=1) for _ in range(n_criteria)]
    promise_ids = [c.id for c in criteria] + [s()]
    n_rabbits = draw(st.integers(0, 3))
    rabbits = [
        CodeRabbit(
            rabbit_id=f"r{k}",
            promise_id=draw(st.sampled_from(promise_ids)),
            patch=s(),
            patch_id="ab",
            claim=s(),
            situation="x",
            status="planted",
        )
        for k in range(n_rabbits)
    ]
    extra_gate = s()
    gates = ["examples", "full", "reviewer", extra_gate]
    answers = {}
    for rb in rabbits:
        for gate in gates:
            if draw(st.booleans()):
                detail = {"seed": 0}
                if gate == "reviewer":
                    detail["reply_form"] = "marker"
                    detail["reply_line"] = s()
                strings_before = len(strings)
                answers[(rb.rabbit_id, gate, 0)] = GateAnswer(
                    verdict=draw(st.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN"])),
                    gate=gate,
                    stdout_excerpt=s(),
                    stderr_excerpt=s(),
                    reason=s(),
                    detail=detail,
                )
                assert len(strings) > strings_before
    settings_ = None
    if draw(st.booleans()):
        settings_ = ReviewerSettings(
            agent_name=s(),
            agent_config={},
            trust_tools=[s()],
            launch_args=[],
            timeout_seconds=1.0,
            model=s(),
            kind="user",
            config_path=s(),
            config_sha256="0" * 64,
        )
    record = DrillRecord(
        base_commit=s(12),
        spec_file=s(),
        spec_hash="0" * 64,
        rabbits=rabbits,
        answers=answers,
        baseline_answers={},
        worktree_paths=[],
        planted_count=0,
        started_at=s(),
        ended_at="",
        commands=[],
        python_version="",
        pytest_version="",
        hypothesis_version="",
        git_version="",
        reviewer_answers_present=False,
        reviewer_settings=settings_,
        criteria=criteria,
    )
    return record, strings


# Feature: slice, Property 3: No record string reaches the HTML unescaped
@settings(max_examples=100, deadline=None)
@given(_st_tokenised_record())
def test_no_record_string_reaches_the_html_unescaped(case):
    """**Validates: Requirements 13.1, 13.9, 13.10**"""
    record, strings = case
    page = render_html(record)

    parser = _Collector()
    parser.feed(page)
    parser.close()
    text = "".join(parser.text)

    for value in strings:
        escaped = html.escape(value, quote=True)
        if escaped != value:
            # The raw form may be a prefix of the escaped form ("x&" in "x&amp;"),
            # so drop the escaped occurrences before looking for a raw one.
            assert value not in page.replace(escaped, "")
        # Text round-trips: whatever is shown escaped parses back to the original.
        if escaped in page:
            assert value in text

    # Fixed page parts and the record's always-shown strings are present.
    for value in [record.spec_file, record.started_at] + [x for c in record.criteria for x in (c.id, c.text)]:
        assert html.escape(value, quote=True) in page

    assert not {"script", "link", "img", "iframe"} & set(parser.tags)
    for _tag, name, value in parser.attrs:
        assert not name.startswith("on")
        if value is not None:
            assert not value.lower().startswith(("http", "//", "data:"))
        if name == "id":
            assert re.fullmatch(r"row-\d+|cell-\d+-\d+", value or "")


# Feature: slice, Property 6: The text map fits 100 columns and holds no control character
_P6_WORD = st.one_of(
    st.text(max_size=40),
    st.sampled_from(["tab\there", "esc\x1b[31mred\x1b[0m", "\x00\x07\x7f\x85\u2028", "\u00e5\u00f8\u00e6\u4e2d\u6587\U0001f407"]),
    st.integers(1, 300).map(lambda n: "w" * n),
    st.integers(1, 120).map(lambda n: "\u4e2d" * n),
)


@st.composite
def _st_wide_record(draw):
    """A drill record with up to eight gate columns and hostile, long strings."""
    record = draw(st_drill_record())
    extra = draw(st.lists(_P6_WORD, min_size=0, max_size=4))
    answers = dict(record.answers)
    for gate in extra:
        for rb in record.rabbits:
            if draw(st.booleans()):
                answers[(rb.rabbit_id, gate, 0)] = GateAnswer(
                    verdict=draw(st.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN"])),
                    gate=gate,
                    reason=draw(_P6_WORD),
                    stdout_excerpt=draw(_P6_WORD),
                )
    record.answers = answers
    for c in record.criteria:
        if draw(st.booleans()):
            c.text = draw(_P6_WORD).replace("\n", " ").replace("\r", " ")
    return record


@settings(max_examples=100, deadline=None)
@given(st.one_of(st_drill_record(), _st_wide_record()))
def test_text_map_fits_100_columns_and_holds_no_control_character(record):
    """**Validates: Requirements 12.6, 12.8**"""
    out = render_text(record)
    assert out.endswith("\n") and not out.endswith("\n\n")
    assert "\r" not in out
    for line in out.split("\n"):
        assert len(line) <= 100
    for ch in out:
        if ch != "\n":
            assert ch.isprintable()
        assert ch != "\t" and ch != "\x1b"


# Feature: slice, Property 14: Output files hold exactly the new bytes
_NO_CR_TEXT = st.text(
    alphabet=st.characters(blacklist_characters="\r\ufeff", blacklist_categories=("Cs",)),
    max_size=200,
)


@settings(max_examples=100, deadline=None)
@given(
    previous=st.one_of(st.none(), st.binary(max_size=300)),
    new_text=_NO_CR_TEXT,
    bad_prefix=_NO_CR_TEXT,
    record=st_drill_record(),
)
def test_output_files_hold_exactly_the_new_bytes(previous, new_text, bad_prefix, record):
    """**Validates: Requirements 6.6, 6.7, 12.8, 13.11**"""
    import json
    from pathlib import Path

    from redrabbit.outfiles import write_record, write_text_file

    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "out.txt"
        if previous is not None:
            target.write_bytes(previous)

        write_text_file(target, new_text)
        data = target.read_bytes()
        assert data == new_text.encode("utf-8")
        assert not data.startswith(b"\xef\xbb\xbf")
        assert b"\r" not in data
        assert [p.name for p in Path(folder).iterdir()] == ["out.txt"]

        # Text with a carriage return is refused and leaves the file alone.
        for bad in (bad_prefix + "\r" + new_text, "\r\n"):
            try:
                write_text_file(target, bad)
            except ValueError:
                pass
            else:
                raise AssertionError("carriage return was accepted")
            assert target.read_bytes() == data
            assert [p.name for p in Path(folder).iterdir()] == ["out.txt"]

        # write_record round-trips and overwrites a previous file fully.
        rec_path = Path(folder) / "drill-record.json"
        if previous is not None:
            rec_path.write_bytes(previous)
        write_record(rec_path, record)
        raw = rec_path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert b"\r" not in raw
        assert raw.endswith(b"\n")
        loaded = drill_record_from_dict(json.loads(raw.decode("utf-8")))
        assert loaded == record
        assert sorted(p.name for p in Path(folder).iterdir()) == ["drill-record.json", "out.txt"]

    assert "\r" not in render_text(record)
    assert "\r" not in render_html(record)


def test_write_bytes_file_writes_exact_bytes_and_leaves_no_temp_file():
    import tempfile
    from pathlib import Path

    from redrabbit.outfiles import write_bytes_file, write_text_file

    data = b"\xef\xbb\xbfa\r\nb\x00\xff"
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "out.bin"
        target.write_bytes(b"old")
        write_bytes_file(target, data)
        assert target.read_bytes() == data
        assert [p.name for p in Path(folder).iterdir()] == ["out.bin"]

        text_target = Path(folder) / "t.txt"
        try:
            write_text_file(text_target, "a\r\nb")
        except ValueError:
            pass
        else:
            raise AssertionError("carriage return was accepted")
        assert not text_target.exists()
