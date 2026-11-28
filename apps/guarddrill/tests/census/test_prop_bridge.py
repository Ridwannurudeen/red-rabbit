"""Properties 1 and 2: the Bridge parser accepts exactly what the encoder makes; unknown or
duplicate fields never parse. Pure tests, default Hypothesis settings (no process is started)."""

from __future__ import annotations

import base64
import json
import struct

from hypothesis import given, strategies as st

from guarddrill.linuxiso import bridge

RUN = st.text("0123456789abcdef", min_size=32, max_size=32)
NAMES = st.lists(st.text("abcdefghij_", min_size=1, max_size=12), max_size=4)


@st.composite
def streams(draw):
    """A valid stream: (list of frames, list of the records that the encoder made)."""
    refused = draw(st.booleans())
    frames: list[bytes] = []

    def add(kind: str, **fields) -> None:
        frames.append(bridge.encode(len(frames), kind, **fields))

    add("hello", run=draw(RUN), pid=draw(st.integers(1, 4_000_000)))
    for kind in draw(st.permutations(["landlock", "seccomp", "fds"])):
        if refused and not draw(st.booleans()):
            continue
        if kind == "landlock":
            add("landlock", mode=draw(st.sampled_from(["required", "opt-out"])),
                abi=draw(st.integers(0, 16)), handled=draw(NAMES), applied=draw(NAMES),
                not_supported=draw(NAMES), covered_by=draw(st.dictionaries(
                    st.text("abc", min_size=1, max_size=5), st.text("xyz", max_size=8), max_size=3)))
        elif kind == "seccomp":
            add("seccomp", arch="x86_64", denied=draw(NAMES), clone3="ENOSYS")
        else:
            add("fds", open=draw(st.lists(st.integers(0, 1000), max_size=5)),
                closed=draw(st.lists(st.integers(0, 1000), max_size=5)))
    if refused:
        add("refused", step=draw(st.text("abcd", min_size=1, max_size=10)),
            reason=draw(st.text(max_size=50)))
    else:
        add("started", argv0=draw(st.text(max_size=40)))
        for chunk in draw(st.lists(st.binary(max_size=200), max_size=4)):
            add("output", stream=draw(st.sampled_from(["stdout", "stderr"])),
                b64=base64.b64encode(chunk).decode("ascii"), truncated=draw(st.booleans()))
        if draw(st.booleans()):
            add("exit", code=draw(st.integers(0, 255)), signal=None)
        else:
            add("exit", code=None, signal=draw(st.integers(1, 64)))
    add("end", records=len(frames))
    return frames


def decode_all(frames: list[bytes]) -> list[dict]:
    out = []
    for item in frames:
        out.append(json.loads(item[4:].decode("utf-8")))
    return out


@given(streams())
def test_parse_accepts_exactly_the_valid_streams(frames) -> None:
    reader = bridge.Reader()
    reader.feed(b"".join(frames))
    assert reader.finish() == decode_all(frames)


@given(streams(), st.data())
def test_every_mutation_parses_or_raises_bridge_error(frames, data) -> None:
    raw = bytearray(b"".join(frames))
    for _ in range(data.draw(st.integers(1, 3))):
        pos = data.draw(st.integers(0, len(raw) - 1))
        raw[pos] = data.draw(st.integers(0, 255))
    cut = data.draw(st.integers(0, len(raw)))
    for blob in (bytes(raw), bytes(raw[:cut])):
        reader = bridge.Reader()
        try:
            reader.feed(blob)
            records = reader.finish()
        except bridge.BridgeError:
            continue
        assert [r["seq"] for r in records] == list(range(len(records)))
        assert records[-1]["kind"] == "end"


@given(st.binary(max_size=300))
def test_arbitrary_bytes_never_raise_another_exception(blob: bytes) -> None:
    reader = bridge.Reader()
    try:
        reader.feed(blob)
        reader.finish()
    except bridge.BridgeError:
        pass


def frame_of(rec: dict) -> bytes:
    body = json.dumps(rec, separators=(",", ":")).encode("utf-8")
    return struct.pack(">I", len(body)) + body


@given(st.sampled_from(["add", "remove", "duplicate", "retype"]), st.data())
def test_unknown_or_duplicate_fields_never_parse(change: str, data) -> None:
    """Property 2."""
    rec = {"v": 1, "seq": 0, "kind": "hello", "run": "a" * 32, "pid": 5}
    if change == "add":
        rec[data.draw(st.text("klmnop", min_size=1, max_size=6))] = data.draw(st.integers())
        blob = frame_of(rec)
    elif change == "remove":
        del rec[data.draw(st.sampled_from(sorted(rec)))]
        blob = frame_of(rec)
    elif change == "retype":
        key = data.draw(st.sampled_from(["run", "pid", "seq", "kind", "v"]))
        rec[key] = data.draw(st.sampled_from([None, True, 1.5, [], {}, "x"]))
        blob = frame_of(rec)
    else:
        body = json.dumps(rec, separators=(",", ":")).encode("utf-8")
        body = body[:-1] + b',"pid":6}'
        blob = struct.pack(">I", len(body)) + body
    try:
        bridge.Reader().feed(blob)
    except bridge.BridgeError as error:
        assert error.code in ("schema", "json")
    else:
        raise AssertionError("a record with a changed field set parsed")
