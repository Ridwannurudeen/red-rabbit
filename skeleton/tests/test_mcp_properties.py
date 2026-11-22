"""Property tests for the MCP framework (spec: wiring).

Later tasks append more properties below. Shared imports stay at the top.
"""

from __future__ import annotations

import json

from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.mcpserver.framework import Lifecycle, Server
from redrabbit.mcpserver.jobs import JobTable
from redrabbit.mcpserver.protocol import decode_line, encode_line

# ---------------------------------------------------------------------------
# Property 6: The Protocol_Line codec round-trips
# ---------------------------------------------------------------------------

_SPECIAL_TEXT = st.sampled_from(["\u2028", "\u2029", "\x00", "\x1f", "\r", "\n", "\t", "\U0001F430", "é"])
_TEXT = st.one_of(
    st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=30),
    st.lists(_SPECIAL_TEXT, max_size=8).map("".join),
)
_JSON_VALUES = st.recursive(
    st.one_of(
        st.none(),
        st.booleans(),
        st.integers(min_value=-(2**53), max_value=2**53),
        st.floats(allow_nan=False, allow_infinity=False),
        _TEXT,
    ),
    lambda children: st.one_of(
        st.lists(children, max_size=4),
        st.dictionaries(_TEXT, children, max_size=4),
    ),
    max_leaves=15,
)
_RESPONSES = st.fixed_dictionaries(
    {"jsonrpc": st.just("2.0"), "id": st.one_of(st.none(), st.integers(), _TEXT)},
    optional={"result": _JSON_VALUES, "error": _JSON_VALUES},
)


# Feature: wiring, Property 6: The Protocol_Line codec round-trips
# **Validates: Requirements 1.1, 2.5, 14.16**
@settings(max_examples=100, deadline=None)
@given(message=_RESPONSES)
def test_protocol_line_codec_round_trips(message: dict) -> None:
    line = encode_line(message)
    assert line.endswith(b"\n")
    assert b"\n" not in line[:-1]
    assert b"\r" not in line
    assert decode_line(line[:-1]) == message
    assert json.loads(line.decode("utf-8")) == message


# ---------------------------------------------------------------------------
# Property 7: Protocol version negotiation
# ---------------------------------------------------------------------------

_KNOWN_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
_VERSION_STRINGS = st.one_of(st.sampled_from(_KNOWN_VERSIONS), _TEXT)
_BAD_VERSIONS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.lists(_TEXT, max_size=3),
    st.dictionaries(_TEXT, _TEXT, max_size=2),
)
_REQUEST_IDS = st.one_of(st.integers(min_value=-(2**53), max_value=2**53), _TEXT)


def _new_server() -> Server:
    return Server("rr-test", "0.0.0", [], JobTable())


def _init_params(version: object, *, present: bool = True) -> dict:
    params: dict = {
        "capabilities": {},
        "clientInfo": {"name": "client", "version": "1"},
    }
    if present:
        params["protocolVersion"] = version
    return params


# Feature: wiring, Property 7: Protocol version negotiation
# **Validates: Requirements 1.2, 1.3, 1.16**
@settings(max_examples=100, deadline=None)
@given(version=_VERSION_STRINGS, rid=_REQUEST_IDS)
def test_initialize_negotiates_protocol_version(version: str, rid: object) -> None:
    server = _new_server()
    outcome = server.handle(
        {"jsonrpc": "2.0", "id": rid, "method": "initialize", "params": _init_params(version)}
    )
    assert outcome.response is not None and "error" not in outcome.response
    expected = version if version in _KNOWN_VERSIONS else "2025-06-18"
    assert outcome.response["id"] == rid
    assert outcome.response["result"]["protocolVersion"] == expected
    # The state moves only after the response line was written.
    assert server.lifecycle is Lifecycle.NEW
    assert outcome.after_write is not None
    outcome.after_write()
    assert server.lifecycle is Lifecycle.INITIALIZED_PENDING


# Feature: wiring, Property 7: Protocol version negotiation
# **Validates: Requirements 1.2, 1.3, 1.16**
@settings(max_examples=100, deadline=None)
@given(version=_BAD_VERSIONS, absent=st.booleans(), rid=_REQUEST_IDS)
def test_initialize_rejects_non_string_protocol_version(
    version: object, absent: bool, rid: object
) -> None:
    server = _new_server()
    outcome = server.handle(
        {
            "jsonrpc": "2.0",
            "id": rid,
            "method": "initialize",
            "params": _init_params(version, present=not absent),
        }
    )
    assert outcome.response is not None
    assert outcome.response["id"] == rid
    assert outcome.response["error"]["code"] == -32602
    assert "protocolVersion" in outcome.response["error"]["message"]
    assert outcome.after_write is None
    assert server.lifecycle is Lifecycle.NEW
    # A later valid initialize is still accepted.
    again = server.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": _init_params("2025-03-26")}
    )
    assert again.response is not None and "error" not in again.response


# ---------------------------------------------------------------------------
# Property 4: The response id equals the request id, and only valid ids are echoed
# ---------------------------------------------------------------------------

_METHODS = st.one_of(
    st.sampled_from(
        ["initialize", "ping", "tools/list", "tools/call", "nope/unknown", "notifications/initialized"]
    ),
    _TEXT,
)
_INVALID_IDS = st.one_of(
    st.none(),
    st.booleans(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.just(1.0),
    st.dictionaries(_TEXT, st.integers(), max_size=3),
    st.lists(st.integers(), max_size=3),
)
_STATES = st.sampled_from(list(Lifecycle))


def _server_in(state: Lifecycle) -> Server:
    server = _new_server()
    server.lifecycle = state
    return server


# Feature: wiring, Property 4: The response id equals the request id, and only valid ids are echoed
# **Validates: Requirements 1.6, 1.7, 1.10, 1.13, 1.14**
@settings(max_examples=100, deadline=None)
@given(rid=_REQUEST_IDS, method=_METHODS, state=_STATES)
def test_valid_request_id_is_echoed(rid: object, method: str, state: Lifecycle) -> None:
    server = _server_in(state)
    outcome = server.handle({"jsonrpc": "2.0", "id": rid, "method": method})
    assert outcome.response is not None
    assert type(outcome.response["id"]) is type(rid)
    assert outcome.response["id"] == rid


# Feature: wiring, Property 4: The response id equals the request id, and only valid ids are echoed
# **Validates: Requirements 1.6, 1.7, 1.10, 1.13, 1.14**
@settings(max_examples=100, deadline=None)
@given(bad_id=_INVALID_IDS, method=_METHODS, state=_STATES)
def test_invalid_request_id_gives_invalid_request_with_null_id(
    bad_id: object, method: str, state: Lifecycle
) -> None:
    server = _server_in(state)
    outcome = server.handle({"jsonrpc": "2.0", "id": bad_id, "method": method})
    assert outcome.response is not None
    assert outcome.response["id"] is None
    assert outcome.response["error"]["code"] == -32600
    assert outcome.call is None
    assert outcome.after_write is None
    assert server.lifecycle is state


# Feature: wiring, Property 4: The response id equals the request id, and only valid ids are echoed
# **Validates: Requirements 1.6, 1.7, 1.10, 1.13, 1.14**
@settings(max_examples=100, deadline=None)
@given(suffix=_TEXT, state=_STATES)
def test_notification_without_id_gets_no_response(suffix: str, state: Lifecycle) -> None:
    server = _server_in(state)
    outcome = server.handle({"jsonrpc": "2.0", "method": "notifications/" + suffix})
    assert outcome.response is None
    assert outcome.call is None
    assert outcome.after_write is None


# ---------------------------------------------------------------------------
# Property 3: A bad request line never stops the Server
# ---------------------------------------------------------------------------

_MAX_LINE = 1_048_576
_NO_LF = st.binary(max_size=200).map(lambda b: b.replace(b"\n", b" "))
_NOT_BLANK = _NO_LF.filter(lambda b: b.strip() != b"")
_JSON_TEXT = st.one_of(
    st.lists(st.integers(), max_size=4),
    st.one_of(st.none(), st.booleans(), st.integers(), st.floats(allow_nan=False, allow_infinity=False), _TEXT),
    st.fixed_dictionaries({"jsonrpc": st.just("2.0"), "id": st.integers(min_value=1, max_value=99)}),
    st.fixed_dictionaries(
        {"jsonrpc": st.just("2.0"), "id": st.integers(min_value=1, max_value=99), "method": st.integers()}
    ),
    st.fixed_dictionaries(
        {"id": st.integers(min_value=1, max_value=99), "method": st.just("ping")}
    ),
    st.fixed_dictionaries(
        {
            "jsonrpc": st.one_of(st.just("1.0"), st.integers(), st.none()),
            "id": st.integers(min_value=1, max_value=99),
            "method": st.just("ping"),
        }
    ),
    st.fixed_dictionaries(
        {
            "jsonrpc": st.just("2.0"),
            "id": st.integers(min_value=1, max_value=99),
            "method": st.just("ping"),
            "params": st.one_of(st.lists(st.integers(), max_size=3), st.integers(), _TEXT),
        }
    ),
).map(lambda v: json.dumps(v).encode("utf-8"))
_INVALID_UTF8 = st.binary(min_size=1, max_size=50).map(
    lambda b: b"\xff\xfe" + b.replace(b"\n", b" ")
)
_OVERSIZE = st.integers(min_value=1, max_value=50).map(lambda extra: b"x" * (_MAX_LINE + extra))
_BAD_LINES = st.one_of(
    _NOT_BLANK, _JSON_TEXT, _INVALID_UTF8, _OVERSIZE,
    st.just(b""),
)


# Feature: wiring, Property 3: A bad request line never stops the Server
# **Validates: Requirements 1.6, 1.9, 2.1, 2.2, 2.3, 2.4, 14.15**
@settings(max_examples=10, deadline=None)
@given(bad=_BAD_LINES)
def test_bad_request_line_never_stops_the_server(bad: bytes) -> None:
    import sys
    from pathlib import Path

    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    from _mcp_client import McpClient

    client = McpClient([sys.executable, str(here / "_mcp_standin_server.py")])
    try:
        client.handshake()
        client.send_bytes(bad + b"\n")
        ping_id = client.request("ping")
        first = client.read_json()
        assert first is not None
        if "error" not in first:
            # No error line was written; only legal for a blank line.
            assert bad == b""
            answer = first
        else:
            assert bad != b""
            # A valid Request_Id inside the bad object is echoed; otherwise null.
            assert first["id"] is None or (isinstance(first["id"], int) and 1 <= first["id"] <= 99)
            assert first["error"]["code"] in (-32700, -32600, -32602)
            answer = client.read_json()
        assert answer is not None
        assert answer["id"] == ping_id
        assert answer["result"] == {}
        assert client.proc.poll() is None
    finally:
        client.close()


# ---------------------------------------------------------------------------
# Property 5: Standard output holds only Protocol_Lines
# ---------------------------------------------------------------------------

_SAY_TEXT = st.one_of(
    _TEXT,
    st.lists(
        st.sampled_from(["\r", "\r\n", "\n", "\u2028", "\u2029", "{", "}", "\x00", "stdout!"]),
        min_size=1, max_size=6,
    ).map("".join),
)
_SESSION_STEP = st.one_of(
    st.just(("ping", None)),
    st.just(("tools/list", None)),
    st.just(("notification", None)),
    st.just(("hold", None)),
    _SAY_TEXT.map(lambda t: ("say", t)),
    _NOT_BLANK.map(lambda b: ("bad", b)),
)


# Feature: wiring, Property 5: Standard output holds only Protocol_Lines
# **Validates: Requirements 2.5, 2.6, 2.11, 14.6**
@settings(max_examples=10, deadline=None)
@given(steps=st.lists(_SESSION_STEP, min_size=1, max_size=8))
def test_standard_output_holds_only_protocol_lines(steps: list) -> None:
    import sys
    from pathlib import Path

    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    from _mcp_client import McpClient

    client = McpClient([sys.executable, str(here / "_mcp_standin_server.py")])
    try:
        client.handshake()  # on purpose first: initialize, then notifications/initialized
        for kind, value in steps:
            if kind == "ping":
                client.request("ping")
            elif kind == "tools/list":
                client.request("tools/list")
            elif kind == "notification":
                client.send({"jsonrpc": "2.0", "method": "notifications/cancelled"})
            elif kind == "hold":
                client.request("tools/call", {"name": "hold", "arguments": {"seconds": 0}})
            elif kind == "say":
                client.request("tools/call", {"name": "say", "arguments": {"text": value}})
            else:
                client.send_bytes(value + b"\n")
        # End of input: the server finishes in-flight calls and exits.
    finally:
        code = client.close()
    assert code == 0
    data = bytes(client.stdout_bytes)
    assert data.endswith(b"\n")
    assert b"\r" not in data
    for line in data.split(b"\n")[:-1]:
        assert line != b""
        text = line.decode("utf-8")
        obj = json.loads(text)
        assert isinstance(obj, dict)
        compact = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        compact = compact.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        assert text == compact


# ---------------------------------------------------------------------------
# Property 15: A message that fails the envelope, id or lifecycle rules dispatches nothing
# ---------------------------------------------------------------------------

_NOT_OBJECTS = st.one_of(
    st.lists(st.integers(), max_size=3),
    st.integers(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.booleans(),
    st.none(),
    _TEXT,
)
_BAD_JSONRPC = st.one_of(
    st.just("ABSENT"),
    st.just("1.0"),
    st.just("2"),
    st.integers(),
    st.none(),
    st.booleans(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.lists(st.integers(), max_size=2),
)
_BAD_METHODS = st.one_of(
    st.just("ABSENT"),
    st.none(),
    st.integers(),
    st.booleans(),
    st.lists(_TEXT, max_size=2),
    st.dictionaries(_TEXT, _TEXT, max_size=2),
)
_BAD_PARAMS = st.one_of(
    st.none(), st.integers(), st.booleans(), _TEXT, st.lists(st.integers(), max_size=3)
)
_NON_NOTIFICATION_METHODS = st.one_of(
    st.sampled_from(["tools/call", "tools/list", "initialize", "ping", "nope/unknown"]),
    _TEXT.filter(lambda m: not m.startswith("notifications/")),
)
_ARGUMENT_JUNK = st.dictionaries(
    _TEXT,
    st.one_of(st.none(), st.integers(), _TEXT, st.lists(st.integers(), max_size=2)),
    max_size=3,
)
_CALL_PARAMS = st.one_of(
    st.just({}),
    st.fixed_dictionaries(
        {"name": st.one_of(st.sampled_from(["drill", "plant", "ghost"]), st.integers(), st.none())},
        optional={"arguments": st.one_of(_ARGUMENT_JUNK, st.integers(), _TEXT)},
    ),
)
_GOOD_INIT = {
    "protocolVersion": "2025-06-18",
    "capabilities": {},
    "clientInfo": {"name": "client", "version": "1"},
}
_NOT_STRING = st.one_of(st.none(), st.booleans(), st.integers(), st.lists(st.integers(), max_size=2))
_NOT_OBJECT = st.one_of(st.none(), st.booleans(), st.integers(), _TEXT, st.lists(st.integers(), max_size=2))


@st.composite
def _invalid_initialize(draw):
    """(params, member the -32602 message must name), first fault in the D13 order."""
    member = draw(st.sampled_from(["params", "protocolVersion", "capabilities", "clientInfo"]))
    if member == "params":
        return draw(st.one_of(st.just(None), st.just("ABSENT"))), "params"
    params = json.loads(json.dumps(_GOOD_INIT))
    if member == "protocolVersion":
        if draw(st.booleans()):
            del params["protocolVersion"]
        else:
            params["protocolVersion"] = draw(_NOT_STRING)
    elif member == "capabilities":
        if draw(st.booleans()):
            del params["capabilities"]
        else:
            params["capabilities"] = draw(_NOT_OBJECT)
    else:
        choice = draw(st.sampled_from(["absent", "scalar", "no_name", "no_version", "bad_name", "bad_version"]))
        info = {"name": "n", "version": "v"}
        if choice == "absent":
            del params["clientInfo"]
        elif choice == "scalar":
            params["clientInfo"] = draw(_NOT_OBJECT)
        elif choice == "no_name":
            del info["name"]
            params["clientInfo"] = info
        elif choice == "no_version":
            del info["version"]
            params["clientInfo"] = info
        elif choice == "bad_name":
            info["name"] = draw(_NOT_STRING)
            params["clientInfo"] = info
        else:
            info["version"] = draw(_NOT_STRING)
            params["clientInfo"] = info
    return params, member


_P15_KINDS = (
    "not_object", "bad_jsonrpc", "bad_method", "bad_params", "bad_id",
    "missing_id", "notification", "before_ready", "second_initialize", "invalid_initialize",
)
_P15_READY_KINDS = tuple(
    k for k in _P15_KINDS if k not in ("before_ready", "invalid_initialize")
)


@st.composite
def _p15_fault(draw, kinds=_P15_KINDS):
    """One faulty message: (state, message, code or None, echoed id, member or None).

    ``code`` None means no response at all (a notification).
    """
    kind = draw(st.sampled_from(kinds))
    rid = draw(_REQUEST_IDS)
    if kind == "before_ready":
        state = draw(st.sampled_from([Lifecycle.NEW, Lifecycle.INITIALIZED_PENDING]))
    elif kind == "invalid_initialize":
        state = Lifecycle.NEW
    elif kind == "second_initialize":
        state = draw(st.sampled_from([Lifecycle.INITIALIZED_PENDING, Lifecycle.READY]))
    else:
        state = draw(_STATES)
    member = None
    if kind == "not_object":
        return state, draw(_NOT_OBJECTS), -32600, None, member
    if kind == "bad_jsonrpc":
        msg = {"id": rid, "method": draw(st.sampled_from(["ping", "tools/list", "initialize"]))}
        value = draw(_BAD_JSONRPC)
        if value != "ABSENT":
            msg["jsonrpc"] = value
        return state, msg, -32600, rid, member
    if kind == "bad_method":
        msg = {"jsonrpc": "2.0", "id": rid}
        value = draw(_BAD_METHODS)
        if value != "ABSENT":
            msg["method"] = value
        return state, msg, -32600, rid, member
    if kind == "bad_params":
        msg = {
            "jsonrpc": "2.0", "id": rid,
            "method": draw(st.sampled_from(["ping", "tools/list", "tools/call", "nope/unknown"])),
            "params": draw(_BAD_PARAMS),
        }
        return state, msg, -32602, rid, member
    if kind == "bad_id":
        msg = {"jsonrpc": "2.0", "id": draw(_INVALID_IDS), "method": draw(_METHODS)}
        return state, msg, -32600, None, member
    if kind == "missing_id":
        msg = {"jsonrpc": "2.0", "method": draw(_NON_NOTIFICATION_METHODS)}
        if draw(st.booleans()):
            msg["params"] = draw(_CALL_PARAMS)
        return state, msg, -32600, None, member
    if kind == "notification":
        suffix = draw(_TEXT.filter(lambda s: s != "initialized"))
        return state, {"jsonrpc": "2.0", "method": "notifications/" + suffix}, None, None, member
    if kind == "before_ready":
        method = draw(st.sampled_from(["tools/list", "tools/call"]))
        msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if method == "tools/call" or draw(st.booleans()):
            msg["params"] = draw(_CALL_PARAMS)
        return state, msg, -32002, rid, member
    if kind == "second_initialize":
        if draw(st.booleans()):
            params = dict(_GOOD_INIT)
        else:
            params, _ = draw(_invalid_initialize())
        msg = {"jsonrpc": "2.0", "id": rid, "method": "initialize"}
        if params != "ABSENT":
            msg["params"] = params
        # A present non-object params fails the envelope step (-32602) before the gate.
        return state, msg, (-32602 if params is None else -32600), rid, member
    params, member = draw(_invalid_initialize())
    msg = {"jsonrpc": "2.0", "id": rid, "method": "initialize"}
    if params != "ABSENT":
        msg["params"] = params
    return state, msg, -32602, rid, member


class _RecordingJobs(JobTable):
    """A JobTable that records every way a Job could be started."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[str] = []

    def register(self, *args, **kwargs):
        self.events.append("register")
        return super().register(*args, **kwargs)

    def issue_ticket(self, *args, **kwargs):
        self.events.append("issue_ticket")
        return super().issue_ticket(*args, **kwargs)

    def launch(self, *args, **kwargs):
        self.events.append("launch")
        return super().launch(*args, **kwargs)


def _recording_server(ran: list) -> Server:
    from redrabbit.mcpserver.framework import ToolResult, ToolSpec

    def handler_for(name: str):
        def handler(ctx, args):
            ran.append((name, args))
            return ToolResult(name)
        return handler

    tools = [
        ToolSpec(name, name, {"task": {"type": "string"}}, ("task",), handler_for(name),
                 credit=lambda a: True, starts_job=True)
        for name in ("drill", "plant")
    ]
    return Server("rr-test", "0.0.0", tools, _RecordingJobs())


def _check_error_line(line: bytes, code: int, echoed: object, member: str | None) -> None:
    assert line.endswith(b"\n") and b"\n" not in line[:-1] and b"\r" not in line
    obj = json.loads(line.decode("utf-8"))
    assert obj["jsonrpc"] == "2.0"
    assert set(obj) == {"jsonrpc", "id", "error"}
    assert obj["error"]["code"] == code
    assert type(obj["id"]) is type(echoed) and obj["id"] == echoed
    if member is not None:
        assert member in obj["error"]["message"]
    if code == -32002:
        assert obj["error"]["message"] == "server not initialized"


# Feature: wiring, Property 15: A message that fails the envelope, id or lifecycle rules dispatches nothing
# **Validates: Requirements 1.9, 1.13, 1.14, 1.15, 1.16, 1.17, 1.18, 1.19, 14.23**
@settings(max_examples=100, deadline=None)
@given(fault=_p15_fault())
def test_failed_envelope_id_or_lifecycle_rule_dispatches_nothing(fault: tuple) -> None:
    import os
    import tempfile

    state, message, code, echoed, member = fault
    ran: list = []
    server = _recording_server(ran)
    server.lifecycle = state
    written: list[bytes] = []
    with tempfile.TemporaryDirectory(prefix="rr-p15-") as work:
        before = os.getcwd()
        os.chdir(work)
        try:
            outcome = server.handle(message)
            # The recording runner: what the serve loop would do with this outcome.
            if outcome.response is not None:
                written.append(encode_line(outcome.response))
            if outcome.after_write is not None:
                outcome.after_write()
            if outcome.call is not None:
                written.append(encode_line(server.run_call(outcome.call)))
            listing = os.listdir(work)
        finally:
            os.chdir(before)
    assert outcome.call is None
    assert outcome.after_write is None
    assert ran == []
    assert server.jobs.events == []
    assert server.jobs.live_children() == 0
    assert listing == []  # no file written, no out folder
    assert server.lifecycle is state
    if code is None:
        assert written == []
        assert outcome.response is None
    else:
        assert len(written) == 1  # at most one Protocol_Error
        _check_error_line(written[0], code, echoed, member)


# Feature: wiring, Property 15: A message that fails the envelope, id or lifecycle rules dispatches nothing
# **Validates: Requirements 1.9, 1.13, 1.14, 1.15, 1.16, 1.17, 1.18, 1.19, 14.23**
# Handshake first: this process test sends only faults that apply in state ready.
# Faults before the handshake (tools/* before ready, invalid initialize) are covered
# in process by the test above and are deliberately not repeated here.
@settings(max_examples=10, deadline=None)
@given(faults=st.lists(_p15_fault(_P15_READY_KINDS), min_size=1, max_size=6))
def test_faults_over_the_wire_dispatch_nothing(faults: list) -> None:
    import os
    import sys
    import tempfile
    from pathlib import Path

    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    from _mcp_client import McpClient
    from _mcp_standins import kiro_standin_dir

    with tempfile.TemporaryDirectory(prefix="rr-p15-proc-") as made:
        work = Path(made) / "cwd"
        work.mkdir()
        marker = Path(made) / "kiro-marker.txt"
        record = Path(made) / "standin-record.txt"
        bin_dir = kiro_standin_dir(Path(made) / "bin", marker)
        env = dict(os.environ)
        env["PATH"] = str(bin_dir)
        env["RR_STANDIN_RECORD"] = str(record)
        client = McpClient(
            [sys.executable, str(here / "_mcp_standin_server.py")], env=env, cwd=work
        )
        try:
            client.handshake()  # on purpose first: every fault below is a ready-state fault
            expected = []
            for _state, message, code, echoed, member in faults:
                # json.dumps cannot carry a lone surrogate; the strategies never make one.
                client.send(message)
                if code is not None:
                    expected.append((code, echoed, member))
            ping_id = client.request("ping")
            lines = []
            while True:
                raw = client.read_line()
                assert raw is not None
                obj = json.loads(raw.decode("utf-8"))
                if obj.get("id") == ping_id and "result" in obj:
                    assert obj["result"] == {}
                    break
                lines.append(raw)
        finally:
            client.close()
        assert len(lines) == len(expected)
        for raw, (code, echoed, member) in zip(lines, expected):
            _check_error_line(raw, code, echoed, member)
        data = bytes(client.stdout_bytes)
        assert data.endswith(b"\n") and b"\r" not in data
        for line in data.split(b"\n")[:-1]:
            assert isinstance(json.loads(line.decode("utf-8")), dict)
        assert not marker.exists()  # the stand-in kiro-cli never started
        assert not record.exists()  # no drill or plant start was requested
        assert list(work.iterdir()) == []  # no out folder, no file
