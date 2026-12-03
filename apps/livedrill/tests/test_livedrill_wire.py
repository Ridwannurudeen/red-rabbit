"""The wire format and the candidate worker (task 8.1)."""

from __future__ import annotations

import io
import json
import struct
import subprocess
import sys

import pytest

from livedrill import wire


def _frame(obj: object) -> bytes:
    return wire.encode(obj)


def test_a_frame_round_trips() -> None:
    stream = io.BytesIO(_frame({"n": 1, "text": "a\r\nb é"}))
    assert wire.check_request(wire.read_frame(stream)) == (1, "a\r\nb é")


@pytest.mark.parametrize("raw", [
    b'{"n":1,"n":2,"text":"x"}',  # duplicate key
    b'{"n":NaN,"text":"x"}',
    b'\xff\xfe',
    b'[1,2]',
])
def test_malformed_json_is_refused(raw: bytes) -> None:
    with pytest.raises(wire.WireError):
        stream = io.BytesIO(struct.pack(">I", len(raw)) + raw)
        wire.check_request(wire.read_frame(stream))


@pytest.mark.parametrize("obj", [
    {"n": 1}, {"n": 1, "text": "x", "extra": 1}, {"n": True, "text": "x"}, {"n": "1", "text": "x"}, {"n": 1, "text": 5},
])
def test_a_request_with_wrong_keys_or_types_is_refused(obj: object) -> None:
    with pytest.raises(wire.WireError):
        wire.check_request(obj)


def test_a_reply_is_checked_strictly() -> None:
    good = {"n": 3, "ok": True, "promises": [{"id": "AC-1", "text": "t", "source_line": 4}],
            "warnings": [{"message": "m", "lines": [1, 2]}]}
    assert wire.check_reply(good, 3) == {"promises": good["promises"], "warnings": good["warnings"]}
    assert wire.check_reply({"n": 3, "ok": False, "error": wire.ERROR_TAG}, 3) is None
    bad = [
        ({**good, "n": 4}, 3), ({**good, "extra": 1}, 3), ({**good, "ok": 1}, 3),
        ({**good, "promises": [{"id": "x", "text": "t"}]}, 3),
        ({**good, "promises": [{"id": "x", "text": "t", "source_line": "1"}]}, 3),
        ({**good, "promises": [{"id": "x", "text": "t", "source_line": True}]}, 3),
        ({**good, "warnings": [{"message": "m", "lines": ["1"]}]}, 3),
        ({**good, "promises": [good["promises"][0]] * (wire.MAX_ITEMS + 1)}, 3),
        ({"n": 3, "ok": False, "error": "boom"}, 3), ({"n": 3, "ok": False, "error": wire.ERROR_TAG, "x": 1}, 3),
    ]
    for obj, number in bad:
        with pytest.raises(wire.WireError):
            wire.check_reply(obj, number)


def test_the_frame_cap_is_checked_before_anything_is_read() -> None:
    class Guard(io.BytesIO):
        def read(self, n: int = -1) -> bytes:
            assert n == 4, "the body must not be read"
            return super().read(n)

    with pytest.raises(wire.WireError):
        wire.read_frame(Guard(struct.pack(">I", wire.MAX_FRAME + 1)))
    with pytest.raises(wire.WireError):
        wire.encode({"text": "x" * (wire.MAX_FRAME + 1)})


def test_the_traffic_cap_stops_a_gate() -> None:
    budget = wire.Budget(100)
    stream = io.BytesIO(_frame({"n": 1, "text": "x" * 50}) * 3)
    wire.read_frame(stream, budget)
    with pytest.raises(wire.WireError):
        wire.read_frame(stream, budget)
        wire.read_frame(stream, budget)


def test_eof_and_a_short_frame_are_errors() -> None:
    for raw in (b"", b"\x00\x00", struct.pack(">I", 10) + b"abc"):
        with pytest.raises(wire.WireError):
            wire.read_frame(io.BytesIO(raw))


# --- the worker -----------------------------------------------------------------------------

class Worker:
    def __init__(self, ctx, source: str) -> None:
        self.proc = subprocess.Popen([sys.executable, "-I", "-B", str(ctx / "entry.py"), "--root", str(ctx), "--no-layers"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.n = 0
        self.status = wire.check_status(wire.read_frame(self.proc.stdout))
        wire.write_frame(self.proc.stdin, {"source": source})

    def ask(self, text: str):
        self.n += 1
        wire.write_frame(self.proc.stdin, {"n": self.n, "text": text})
        return wire.check_reply(wire.read_frame(self.proc.stdout), self.n)

    def close(self) -> int:
        self.proc.stdin.close()
        code = self.proc.wait(timeout=20)
        self.proc.stdout.close()
        return code


def test_the_worker_sends_its_status_before_it_has_the_source(ctx_dir, pin) -> None:
    worker = Worker(ctx_dir, pin.parser_text)
    try:
        assert set(worker.status) == {"landlock", "seccomp"}
        assert worker.status["landlock"] == "unavailable: switched off"
    finally:
        assert worker.close() == 0


def test_the_worker_serves_the_pinned_parser_on_the_largest_pinned_spec(ctx_dir, pin) -> None:
    biggest = max((ctx_dir / "tree" / ".kiro").rglob("requirements.md"), key=lambda p: p.stat().st_size)
    text = biggest.read_bytes().decode("utf-8")
    assert len(text.encode("utf-8")) > 60000
    worker = Worker(ctx_dir, pin.parser_text)
    try:
        for sample in (text, text.replace("\n", "\r\n"), "", "no section here\n"):
            reply = worker.ask(sample)
            assert reply is not None and isinstance(reply["promises"], list)
        warned = worker.ask("### Requirement 1\n\n#### Acceptance Criteria\n\n1. a\n1. b\n")
        assert warned is not None
    finally:
        assert worker.close() == 0


def test_a_parser_exception_is_one_fixed_tag(ctx_dir, pin) -> None:
    source = pin.parser_text + "\n\ndef parse_requirements(text):\n    raise RuntimeError('secret /home/x')\n"
    worker = Worker(ctx_dir, source)
    try:
        assert worker.ask("x") is None
    finally:
        worker.close()


def test_the_worker_ends_on_a_bad_frame(ctx_dir, pin) -> None:
    worker = Worker(ctx_dir, pin.parser_text)
    worker.proc.stdin.write(struct.pack(">I", wire.MAX_FRAME + 1))
    worker.proc.stdin.flush()
    assert worker.close() == 0
