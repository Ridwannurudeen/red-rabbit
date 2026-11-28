"""The Bridge codec, caps, schema, parser limits and state machine. Pure; runs on any host."""

from __future__ import annotations

import ast
import base64
import json
import struct
from pathlib import Path

import pytest

import guarddrill.linuxiso as pkg
from guarddrill.linuxiso import bridge

HELLO = {"run": "a" * 32, "pid": 7}


def frame(rec: dict) -> bytes:
    body = json.dumps(rec, separators=(",", ":")).encode("utf-8")
    return struct.pack(">I", len(body)) + body


def good_stream(*, outputs: int = 1, refused: bool = False) -> list[bytes]:
    """A valid stream as a list of frames."""
    frames = [bridge.encode(0, "hello", **HELLO)]
    n = 1
    if refused:
        frames.append(bridge.encode(n, "refused", step="landlock", reason="no"))
        n += 1
    else:
        frames.append(bridge.encode(n, "fds", open=[3], closed=[3]))
        frames.append(bridge.encode(n + 1, "landlock", mode="required", abi=3, handled=[],
                                    applied=[], not_supported=[], covered_by={}))
        frames.append(bridge.encode(n + 2, "seccomp", arch="x86_64", denied=["ptrace"],
                                    clone3="ENOSYS"))
        frames.append(bridge.encode(n + 3, "started", argv0="true"))
        n += 4
        for _ in range(outputs):
            frames.append(bridge.encode(n, "output", stream="stdout",
                                        b64=base64.b64encode(b"hi").decode(), truncated=False))
            n += 1
        frames.append(bridge.encode(n, "exit", code=0, signal=None))
        n += 1
    frames.append(bridge.encode(n, "end", records=n))
    return frames


def parse(frames) -> list[dict]:
    reader = bridge.Reader()
    reader.feed(b"".join(frames))
    return reader.finish()


def test_framing_round_trip() -> None:
    records = parse(good_stream(outputs=3))
    assert [r["kind"] for r in records] == ["hello", "fds", "landlock", "seccomp", "started", "output", "output",
                                           "output", "exit", "end"]
    assert [r["seq"] for r in records] == list(range(10))
    one = bridge.encode(0, "hello", **HELLO)
    assert struct.unpack(">I", one[:4])[0] == len(one) - 4


def test_incremental_feed_one_byte_at_a_time() -> None:
    reader = bridge.Reader()
    got = []
    for byte in b"".join(good_stream()):
        got += reader.feed(bytes([byte]))
    assert len(got) == len(reader.finish())


def test_constants_equal_the_package_constants() -> None:
    assert bridge.MAX_RECORD_BYTES == pkg.MAX_RECORD_BYTES == 65536
    assert bridge.MAX_OUTPUT_RECORDS == pkg.MAX_OUTPUT_RECORDS == 8192
    assert bridge.MAX_BRIDGE_BYTES == pkg.MAX_BRIDGE_BYTES == (
        2 * 4 * ((pkg.GUARD_OUTPUT_CAP + 2) // 3) + 8192 * 256 + 8 * 65540)
    assert bridge.MAX_CHUNK == pkg.MAX_CHUNK == 32768
    assert bridge.REASON_LIMIT == pkg.REASON_LIMIT == 300
    assert pkg.GUARD_OUTPUT_CAP == 1_048_576 and pkg.MAX_PAYLOAD_BYTES == 1_048_576


def test_zero_oversized_and_short_records_refused() -> None:
    with pytest.raises(bridge.BridgeError) as zero:
        bridge.Reader().feed(struct.pack(">I", 0))
    assert zero.value.code == "frame"
    with pytest.raises(bridge.BridgeError) as big:
        bridge.Reader().feed(struct.pack(">I", bridge.MAX_RECORD_BYTES + 1))
    assert big.value.code == "size"
    reader = bridge.Reader()
    reader.feed(b"".join(good_stream())[:-3])  # a short read: not a whole last record
    with pytest.raises(bridge.BridgeError) as short:
        reader.finish()
    assert short.value.code == "eof"
    trailing = bridge.Reader()
    with pytest.raises(bridge.BridgeError):
        trailing.feed(b"".join(good_stream()) + b"\x00\x00")


def test_total_cap_refuses_the_run() -> None:
    reader = bridge.Reader(max_total=100)
    with pytest.raises(bridge.BridgeError) as caught:
        reader.feed(b"".join(good_stream()))
    assert caught.value.code == "total"
    assert bridge.MAX_BRIDGE_BYTES == pkg.MAX_BRIDGE_BYTES


def test_unknown_field_is_rejected() -> None:
    rec = {"v": 1, "seq": 0, "kind": "hello", **HELLO, "extra": 1}
    with pytest.raises(bridge.BridgeError) as caught:
        bridge.Reader().feed(frame(rec))
    assert caught.value.code == "schema"


def test_unknown_kind_is_rejected() -> None:
    with pytest.raises(bridge.BridgeError) as caught:
        bridge.Reader().feed(frame({"v": 1, "seq": 0, "kind": "shell", "cmd": "x"}))
    assert caught.value.code == "schema"


def test_missing_field_is_rejected() -> None:
    with pytest.raises(bridge.BridgeError) as caught:
        bridge.Reader().feed(frame({"v": 1, "seq": 0, "kind": "hello", "run": "a" * 32}))
    assert caught.value.code == "schema"


def test_bool_is_not_an_integer() -> None:
    with pytest.raises(bridge.BridgeError):
        bridge.Reader().feed(frame({"v": 1, "seq": 0, "kind": "hello", "run": "a" * 32,
                                    "pid": True}))
    with pytest.raises(bridge.BridgeError):
        bridge.Reader().feed(frame({"v": True, "seq": 0, "kind": "hello", **HELLO}))
    with pytest.raises(bridge.BridgeError):
        bridge.encode(0, "end", records=False)


@pytest.mark.parametrize("raw", [
    b'{"v":1,"seq":0,"kind":"hello","run":"%s","pid":1,"pid":2}' % (b"a" * 32),
    b'{"v":1,"seq":NaN,"kind":"hello","run":"%s","pid":1}' % (b"a" * 32),
    b'{"v":1,"seq":0,"kind":"hello","run":"%s","pid":Infinity}' % (b"a" * 32),
    b'{"v":1,"seq":0,"kind":"hello","run":"%s","pid":-Infinity}' % (b"a" * 32),
    b'{"v":1,"seq":0,"kind":"landlock","mode":"required","abi":1,"handled":[],"applied":[],'
    b'"not_supported":[],"covered_by":{"a":{"b":{"c":1}}}}',
    b"[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[1]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]",
    b"\xff\xfe not utf8",
    b"{" * 5000,
])
def test_duplicate_keys_nan_and_deep_nesting_refused(raw: bytes) -> None:
    with pytest.raises(bridge.BridgeError) as caught:
        bridge.Reader().feed(struct.pack(">I", len(raw)) + raw)
    assert caught.value.code in ("json", "schema")


def test_output_chunk_limit() -> None:
    ok = base64.b64encode(b"x" * bridge.MAX_CHUNK).decode()
    bridge.encode(0, "output", stream="stdout", b64=ok, truncated=False)
    over = base64.b64encode(b"x" * (bridge.MAX_CHUNK + 1)).decode()
    with pytest.raises(bridge.BridgeError):
        bridge.encode(0, "output", stream="stdout", b64=over, truncated=False)
    with pytest.raises(bridge.BridgeError):
        bridge.encode(0, "output", stream="stdout", b64="not base64!", truncated=False)
    with pytest.raises(bridge.BridgeError):
        bridge.encode(0, "exit", code=1, signal=9)


def test_no_eval_no_pickle_static() -> None:
    text = Path(bridge.__file__).read_text(encoding="utf-8")
    tree = ast.parse(text)
    banned = {"eval", "exec", "pickle", "marshal", "yaml", "literal_eval"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not {a.name.split(".")[0] for a in node.names} & banned
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] not in banned
        elif isinstance(node, ast.Name):
            assert node.id not in banned
        elif isinstance(node, ast.Attribute):
            assert node.attr not in banned
    for word in banned:
        assert word not in text


def test_record_order_state_machine() -> None:
    def feed(*pairs):
        reader = bridge.Reader()
        data = b""
        for seq, (kind, fields) in enumerate(pairs):
            data += bridge.encode(seq, kind, **fields)
        reader.feed(data)
        return reader

    end0 = ("end", {"records": 1})
    # hello first
    with pytest.raises(bridge.BridgeError) as first:
        feed(("fds", {"open": [], "closed": []}))
    assert first.value.code == "order"
    # one of each of landlock, seccomp, fds
    fds = ("fds", {"open": [], "closed": []})
    with pytest.raises(bridge.BridgeError):
        feed(("hello", HELLO), fds, fds)
    # started | refused, then end only after refused
    with pytest.raises(bridge.BridgeError):
        feed(("hello", HELLO), ("refused", {"step": "x", "reason": "y"}),
             ("exit", {"code": 0, "signal": None}))
    # exit twice, output after exit
    started = ("started", {"argv0": "a"})
    ex = ("exit", {"code": 0, "signal": None})
    seccomp = ("seccomp", {"arch": "x86_64", "denied": ["ptrace"], "clone3": "ENOSYS"})
    land = ("landlock", {"mode": "required", "abi": 3, "handled": [], "applied": [],
                         "not_supported": [], "covered_by": {}})
    prefix = (("hello", HELLO), seccomp, land, fds, started)
    with pytest.raises(bridge.BridgeError):
        feed(*prefix, ex, ex)
    with pytest.raises(bridge.BridgeError):
        feed(*prefix, ex,
             ("output", {"stream": "stdout", "b64": "", "truncated": False}))
    # nothing after end
    done = feed(*prefix, ex, ("end", {"records": 6}))
    assert done.done
    with pytest.raises(bridge.BridgeError):
        done.feed(bridge.encode(7, "hello", **HELLO))
    # end without started or refused
    with pytest.raises(bridge.BridgeError):
        feed(("hello", HELLO), end0)
    # landlock, seccomp, fds in any order are fine
    ok = feed(("hello", HELLO), seccomp, land, fds, started, ex, ("end", {"records": 6}))
    assert ok.done and len(ok.finish()) == 7


def test_stream_without_end_is_refused() -> None:
    reader = bridge.Reader()
    reader.feed(b"".join(good_stream()[:-1]))
    with pytest.raises(bridge.BridgeError) as caught:
        reader.finish()
    assert caught.value.code == "eof"
    with pytest.raises(bridge.BridgeError) as empty:
        bridge.Reader().finish()
    assert empty.value.code == "eof"


def test_sequence_and_end_count_must_match() -> None:
    data = bridge.encode(0, "hello", **HELLO) + bridge.encode(2, "refused", step="a", reason="b")
    with pytest.raises(bridge.BridgeError) as seq:
        bridge.Reader().feed(data)
    assert seq.value.code == "seq"
    data = (bridge.encode(0, "hello", **HELLO) + bridge.encode(1, "refused", step="a", reason="b")
            + bridge.encode(2, "end", records=5))
    with pytest.raises(bridge.BridgeError) as count:
        bridge.Reader().feed(data)
    assert count.value.code == "seq"


def test_stream_digest_is_stable_and_order_sensitive() -> None:
    a = parse(good_stream())
    assert bridge.stream_digest(a) == bridge.stream_digest(parse(good_stream()))
    assert len(bridge.stream_digest(a)) == 64
    b = parse(good_stream(outputs=2))
    assert bridge.stream_digest(a) != bridge.stream_digest(b)
    assert bridge.stream_digest([]) == bridge.stream_digest([])


def test_refused_stream_has_no_exit() -> None:
    kinds = [r["kind"] for r in parse(good_stream(refused=True))]
    assert kinds == ["hello", "refused", "end"]


def test_digests_json_matches_the_four_modules() -> None:
    """``digests.json`` is what the supervisor checks before it binds a module into the sandbox."""
    from guarddrill.linuxiso import supervisor

    assert supervisor.load_digests() == supervisor.module_digests(), (
        "run: python -m guarddrill.linuxiso.supervisor --digests > digests.json")
    assert set(supervisor.load_digests()) == {"landlock.py", "seccomp.py", "bridge.py", "guest.py"}
