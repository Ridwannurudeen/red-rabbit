"""Round 1 review fixes of the Redaction check (spec live-redaction-check, tasks 9 to 14).

Each test here failed on the commit under review (56d0f90). Ranges are code points of the submitted text.
"""

from __future__ import annotations

import json
import threading

import pytest

import rcsupport  # noqa: F401
from livedrill import redactioncheck as rc
from livedrill import redactionfixture as fixture

WALL = 30.0


def body(text, profile="site-report") -> bytes:
    return json.dumps({"profile": profile, "text": text}).encode("utf-8")


def call(text, profile="site-report", **kw):
    reply = rc.handle(body(text, profile), wall=kw.pop("wall", WALL), **kw)
    return reply.status, json.loads(reply.body)


def checked(profile, text):
    """The in-process result, and proof that the handler's strict reply check accepts it."""
    result = rc.run_check(profile, text)
    assert rc._check_reply(json.loads(json.dumps(result)), profile, len(text)) == result
    return result


def pieces(result, text):
    return [text[c["source_range"][0]:c["source_range"][1]] for c in result["changes"]]


# ---------------------------------------------------------------- 2. shift-text reads like the stored-report reader


@pytest.mark.parametrize("text", ["word\r\nword", "word\rword", "word\r\n\r\nword\r", "a\r\nb\rc\nd"])
def test_shift_text_normalises_line_ends_like_the_reader_before_it_verifies(text):
    expected = text.replace("\r\n", "\n").replace("\r", "\n")
    result = checked("shift-text", text)
    assert result["publishable"] is True and result["output"] == expected and result["changes"] == []


@pytest.mark.parametrize("newline", ["\r\n", "\r", "\n"])
def test_shift_text_highlights_keep_original_offsets_across_line_ends(newline):
    text = "ok" + newline + "zqxvjkwp here" + newline + "more " + newline + "qwrtzxk"
    result = checked("shift-text", text)
    assert result["publishable"] is True
    shown = pieces(result, text)
    assert shown, "the check should have changed something"
    assert all(piece.strip() and "\r" not in piece.strip("\r\n") for piece in shown)
    assert [p for p in shown if "zqxvjkwp" in p] and [p for p in shown if "qwrtzxk" in p]
    assert result["output"].count("\r") == 0


def test_a_range_that_ends_after_a_crlf_includes_the_whole_pair():
    text = "ok\r\nzqxvjkwp\r\n\r\nmore"
    result = checked("shift-text", text)
    assert result["output"] == "ok\n[x]\n\nmore" and pieces(result, text) == ["zqxvjkwp"]
    assert result["changes"][0]["source_range"] == [4, 12]  # offsets of the submission, with its CR LF pairs counted


# ---------------------------------------------------------------- 3. what a highlight covers


def test_a_dropped_dot_slash_is_its_own_change_and_the_kept_bracket_is_not_highlighted():
    text = "./(zqxvjkwp)"
    result = checked("shift-claim", text)
    assert result["output"] == "([x])"
    assert pieces(result, text) == ["./", "zqxvjkwp"]
    first, second = result["changes"]
    assert first["output_range"] == [0, 0] and second["output_range"] == [1, 4]


def test_a_typed_marker_between_two_rejected_words_is_outside_both_highlights():
    text = "zqxvjkwp [x] qwrtzxk"
    for profile in ("shift-claim", "shift-text"):
        result = checked(profile, text)
        assert result["output"] == "[x]"
        assert pieces(result, text) == ["zqxvjkwp", "qwrtzxk"]
        assert [c["output_range"] for c in result["changes"]] == [[0, 3], [3, 3]]


def test_adjacent_rejected_words_still_share_one_change():
    text = "zqxvjkwp qwrtzxk"
    result = checked("shift-claim", text)
    assert result["output"] == "[x]" and pieces(result, text) == [text]


def test_a_typed_marker_before_a_rejected_word_is_not_highlighted():
    text = "[x] zqxvjkwp"
    result = checked("shift-claim", text)
    assert result["output"] == "[x]" and pieces(result, text) == ["zqxvjkwp"]
    assert [c["source_range"] for c in result["changes"]] == [[4, 12]]
    assert [c["output_range"] for c in result["changes"]] == [[3, 3]]  # the rejected word shows nothing, at the end of the marker


def test_a_dropped_dot_slash_before_a_whole_word_marker_is_a_change_of_its_own():
    text = "zqxvjkwp ./qwrtzxk"
    result = checked("shift-claim", text)
    assert result["output"] == "[x]"
    assert pieces(result, text) == ["zqxvjkwp ./qwrtzxk"]  # all of it is removed text, so one change covers it


def test_truncation_covers_all_the_removed_text_of_the_last_word():
    text = "gate " * 30 + "x (Grace Hopper)."
    result = checked("shift-claim", text)
    assert result["output"].endswith("x...")
    truncation = [c for c in result["changes"] if c["kind"] == "truncation"]
    assert len(truncation) == 1
    lo, hi = truncation[0]["source_range"]
    assert text[lo:hi] == "(Grace Hopper)."


def test_truncation_in_the_middle_of_a_word_covers_the_whole_word():
    text = "gate " * 34 + "gate"
    result = checked("shift-claim", text)
    truncation = [c for c in result["changes"] if c["kind"] == "truncation"]
    assert len(truncation) == 1 and len(result["output"]) == 157
    lo, hi = truncation[0]["source_range"]
    assert (lo, hi) == (155, len(text)) and text[lo:hi].startswith("gate")  # the word that was cut, whole, to the end


# ---------------------------------------------------------------- 4. changed text is not "unchanged"


def test_a_claim_that_joins_lines_changes_the_text_without_a_listed_rule():
    result = checked("shift-claim", "gate\nclaim")
    assert result["output"] == "gate claim" and result["changes"] == []


# ---------------------------------------------------------------- 5. the worker is reaped from the first line after spawn


def _spy_popen(monkeypatch):
    import subprocess

    made = []
    real = subprocess.Popen

    def spy(*args, **kwargs):
        proc = real(*args, **kwargs)
        made.append(proc)
        return proc

    monkeypatch.setattr(subprocess, "Popen", spy)
    return made


@pytest.mark.parametrize("error", [MemoryError, RuntimeError, KeyboardInterrupt])
def test_an_error_at_the_supervisor_entry_frees_the_slot_and_reaps_the_child(monkeypatch, error):
    made = _spy_popen(monkeypatch)

    def boom(*_args, **_kwargs):
        raise error()

    monkeypatch.setattr(rc, "_supervise", boom)
    slots = threading.BoundedSemaphore(1)
    try:
        try:
            reply = rc.handle(body("x"), slots=slots, worker="import sys\nsys.stdin.read()", wall=WALL)
            assert reply.status == 502
        except KeyboardInterrupt:
            assert error is KeyboardInterrupt  # not an Exception: the handler may let it pass, the child must still be gone
        assert made and all(proc.poll() is not None for proc in made), "the child was left running"
        assert slots.acquire(blocking=False)  # the slot came back
        slots.release()
    finally:
        for proc in made:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


# ---------------------------------------------------------------- 6. the reply validator


def _reply(**fields):
    base = {"ok": True, "profile_version": fixture.VERSION, "publishable": True, "output": "abc", "findings": [],
            "changes": []}
    base.update(fields)
    return "import json;print(json.dumps(%r))" % base


def _change(kind="path", source=(0, 1), output=(0, 1)):
    return {"kind": kind, "source_range": list(source), "output_range": None if output is None else list(output)}


def _refusal(findings, source=(0, 4)):
    return {"publishable": False, "output": None, "findings": findings,
            "changes": [_change("refusal", source, None)]}


def test_the_exact_fixture_version_is_required():
    assert call("abcd", worker=_reply())[0] == 200
    for version in ("v", "public-fixture-2", "", fixture.VERSION + " ", 1, None):
        status, payload = call("abcd", worker=_reply(profile_version=version))
        assert status == 502 and payload["error"] == "bad_worker_reply", version


@pytest.mark.parametrize("profile,findings,expected", [
    ("shift-text", ["secret"], 200),
    ("shift-text", ["charset", "path"], 200),
    ("shift-text", ["scan finding"], 502),  # a site-report construct, not a Shift finding
    ("shift-text", ["http://"], 502),
    ("shift-text", ["invented"], 502),
    ("shift-claim", ["private"], 200),
    ("shift-claim", ["scan finding"], 502),
    ("shift-claim", ["invented"], 502),
    ("site-report", ["<script"], 200),
    ("site-report", ["scan finding"], 200),
    ("site-report", ["Secret!"], 502),
    ("site-report", ["invented"], 502),
    ("site-report", ["unlisted text", "private value"], 200),
])
def test_only_the_findings_of_the_selected_profile_are_accepted(profile, findings, expected):
    status, _ = call("abcd", profile, worker=_reply(**_refusal(findings)))
    assert status == expected


@pytest.mark.parametrize("source", [(0, 0), (0, 3), (1, 4), (2, 2), (4, 4), (0, 5)])
def test_a_refusal_must_cover_exactly_the_whole_text(source):
    status, payload = call("abcd", "shift-text", worker=_reply(**_refusal(["secret"], source)))
    assert status == 502 and payload["error"] == "bad_worker_reply"


def test_a_refusal_over_the_whole_text_is_accepted_and_counts_code_points():
    status, payload = call("abcd", "shift-text", worker=_reply(**_refusal(["secret"], (0, 4))))
    assert status == 200 and payload["publishable"] is False
    status, _ = call("\U0001F600\U0001F600", "shift-text", worker=_reply(**_refusal(["secret"], (0, 2))))
    assert status == 200
    status, _ = call("\U0001F600\U0001F600", "shift-text", worker=_reply(**_refusal(["secret"], (0, 4))))
    assert status == 502


def test_the_empty_text_cannot_be_refused_with_a_range_past_it():
    status, _ = call("", "shift-text", worker=_reply(**_refusal(["secret"], (0, 1))))
    assert status == 502


# ---------------------------------------------------------------- 7. one physical-line split for both limits


@pytest.mark.parametrize("sep", ["\r\n", "\n", "\r"])
def test_a_full_line_followed_by_any_line_end_is_accepted(sep):
    text = "a" * rc.MAX_LINE_BYTES + sep + "b"
    assert rc.validate_text(text) == text
    status, _ = call(text, "shift-claim")
    assert status == 200


@pytest.mark.parametrize("sep", ["\r\n", "\n", "\r"])
def test_a_line_one_byte_over_is_refused_with_any_line_end(sep):
    with pytest.raises(rc.RedactionCheckError) as err:
        rc.validate_text("a" * (rc.MAX_LINE_BYTES + 1) + sep + "b")
    assert err.value.status == 422


def test_the_line_length_is_measured_in_utf8_bytes_with_the_same_split():
    line = "\U0001F600" * (rc.MAX_LINE_BYTES // 4)
    assert rc.validate_text(line + "\r\nb") == line + "\r\nb"
    with pytest.raises(rc.RedactionCheckError):
        rc.validate_text(line + "a" + "\r\nb")


def test_a_lone_cr_line_end_counts_as_a_line_for_the_line_budget_too():
    assert rc.validate_text("\r".join(["x"] * rc.MAX_LINES))
    with pytest.raises(rc.RedactionCheckError):
        rc.validate_text("\r".join(["x"] * (rc.MAX_LINES + 1)))
