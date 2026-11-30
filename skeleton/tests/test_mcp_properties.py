"""Property tests for the MCP framework (spec: wiring).

Later tasks append more properties below. Shared imports stay at the top.
"""

from __future__ import annotations

import json

from hypothesis import example, given, settings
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


# Feature: wiring, Property 11: Child commands are argument lists with no override
# Validates: Requirements 3.13, 4.6
import sys as _p11_sys

from redrabbit.mcpserver.childcmd import drill_argv, guard_argv, plant_argv

_P11_NASTY = st.sampled_from(
    ["a b", 'q"uote', "x;y", "a&b", "`id`", "$(id)", "it's", "C:\\Users\\a b\\c"]
)
_P11_VALUE = st.one_of(
    _P11_NASTY,
    st.text(
        alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
        min_size=1,
        max_size=30,
    ).filter(lambda s: s != "--kiro-cli"),
)


@settings(max_examples=100, deadline=None)
@given(
    repo=_P11_VALUE, spec=_P11_VALUE, rabbits=_P11_VALUE, out=_P11_VALUE,
    gates=st.lists(_P11_VALUE, max_size=3), seeds=st.lists(st.integers(0, 10**6), max_size=3),
    agent=st.one_of(st.none(), _P11_VALUE),
    project=_P11_VALUE, timeout=st.one_of(st.none(), st.floats(0.1, 100.0)),
    rules=st.lists(_P11_VALUE, max_size=3),
    per_promise=st.one_of(st.none(), st.integers(1, 5)),
    promise=st.lists(_P11_VALUE, max_size=3), controls=st.booleans(),
    confirm=st.booleans(),
)
@example(
    repo="repo", spec="spec", rabbits="rabbits", out="--gates",
    gates=["a b"], seeds=[], agent=None, project="project", timeout=None,
    rules=[], per_promise=None, promise=[], controls=False, confirm=False,
)
@example(
    repo="--rule", spec="--promise", rabbits="--controls", out="--confirm-credits",
    gates=[], seeds=[], agent=None, project="--rule", timeout=None,
    rules=["--rule", "--controls", "--confirm-credits"], per_promise=None,
    promise=["--promise", "--controls", "--confirm-credits"], controls=False, confirm=False,
)
@example(
    repo="--spec", spec="--out", rabbits="--gates", out="--rule",
    gates=["--seeds", "--reviewer-agent"], seeds=[0, 10**6], agent="--gates",
    project="--timeout", timeout=0.1,
    rules=["--rule", "--controls", "--confirm-credits"], per_promise=5,
    promise=["--promise", "--controls", "--confirm-credits"], controls=True, confirm=True,
)
def test_child_commands_are_argument_lists(
    repo, spec, rabbits, out, gates, seeds, agent, project, timeout, rules, per_promise, promise, controls,
    confirm
):
    drill = drill_argv(repo, spec, rabbits, out, gates, seeds, agent)
    guard = guard_argv(project, out, timeout, rules)
    plant = plant_argv(repo, spec, out, per_promise, promise, controls, confirm)
    for argv, module, sub in (
        (drill, "redrabbit", "drill"),
        (guard, "guarddrill", "drill"),
        (plant, "redrabbit", "plant"),
    ):
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
        assert argv[:4] == [_p11_sys.executable, "-m", module, sub]
        assert "--kiro-cli" not in argv
    assert drill[4:12] == [
        "--repo", repo, "--spec", spec, "--rabbits", rabbits, "--out", out,
    ]
    cursor = 12
    if gates:
        assert drill[cursor : cursor + 1 + len(gates)] == ["--gates", *gates]
        cursor += 1 + len(gates)
    if seeds:
        assert drill[cursor : cursor + 1 + len(seeds)] == ["--seeds", *[str(s) for s in seeds]]
        cursor += 1 + len(seeds)
    if agent is not None:
        assert drill[cursor : cursor + 2] == ["--reviewer-agent", agent]
        cursor += 2
    assert cursor == len(drill)

    assert guard[4:8] == ["--project", project, "--out", out]
    cursor = 8
    if timeout is not None:
        assert guard[cursor : cursor + 2] == ["--timeout", str(timeout)]
        cursor += 2
    for rule in rules:
        assert guard[cursor : cursor + 2] == ["--rule", rule]
        cursor += 2
    assert cursor == len(guard)

    assert plant[4:10] == ["--repo", repo, "--spec", spec, "--out", out]
    cursor = 10
    if per_promise is not None:
        assert plant[cursor : cursor + 2] == ["--per-promise", str(per_promise)]
        cursor += 2
    for item in promise:
        assert plant[cursor : cursor + 2] == ["--promise", item]
        cursor += 2
    assert plant[cursor:] == (
        (["--controls"] if controls else []) + (["--confirm-credits"] if confirm else [])
    )

# Feature: wiring, Property 12: Job table rules
# Validates: Requirements 4.14, 7.2, 7.3, 7.4, 7.5, 7.6, 7.8, 7.11, 7.14
import json as _p12_json
import os as _p12_os
import shutil as _p12_shutil
import subprocess as _p12_subprocess
import tempfile as _p12_tempfile
import threading as _p12_threading

import pytest as _p12_pytest
from hypothesis.stateful import (
    RuleBasedStateMachine as _P12Machine,
    initialize as _p12_initialize,
    invariant as _p12_invariant,
    precondition as _p12_precondition,
    rule as _p12_rule,
)

from redrabbit.mcpserver.jobs import (
    JobInfo as _P12JobInfo,
    JobResult as _P12JobResult,
    ToolFault as _P12ToolFault,
    job_fields as _p12_job_fields,
    render_fields as _p12_render_fields,
)


class _P12FakeChild:
    pid = 1

    def __init__(self) -> None:
        self.done = _p12_threading.Event()
        self.code = 0

    def wait(self, timeout=None):
        if not self.done.wait(timeout):
            raise _p12_subprocess.TimeoutExpired("fake", timeout)
        return self.code

    def terminate_tree(self):
        self.code = -9
        self.done.set()

    def join_readers(self, timeout=None):
        pass

    def stderr_tail(self):
        return ""

    def stdout_tail(self):
        return ""


def _p12_finish(info, code, interrupted, err):
    fields = _p12_job_fields(info, "done" if code == 0 else "failed")
    fields["exit_code"] = code
    return _P12JobResult("done" if code == 0 else "failed", _p12_render_fields(fields), code != 0)


_P12_REQUIRED = ("out", "record", "record_written", "metadata_only_allowance")


class _P12JobTableMachine(_P12Machine):
    @_p12_initialize()
    def setup(self):
        self.dir = _p12_tempfile.mkdtemp()
        self.kids: list[_P12FakeChild] = []
        self.table = JobTable(runner=self._runner)
        self.infos: dict[str, _P12JobInfo] = {}
        self.order: list[str] = []
        self.running: str | None = None
        self.final: dict[str, tuple[str, str, bool]] = {}  # id -> (state, text, interrupted)
        self.stopped = False
        self.counter = 0

    def _runner(self, argv):
        kid = _P12FakeChild()
        self.kids.append(kid)
        return kid

    def teardown(self):
        for kid in getattr(self, "kids", []):
            kid.done.set()
        table = getattr(self, "table", None)
        if table is not None:
            table.stop_all(grace=5)
        if getattr(self, "dir", None):
            _p12_shutil.rmtree(self.dir, ignore_errors=True)

    def _new_info(self, with_allowance: bool) -> _P12JobInfo:
        self.counter += 1
        job_id = f"{self.counter:032x}"
        out = _p12_os.path.join(self.dir, f"out{self.counter}")
        return _P12JobInfo(
            job_id, "drill", out, _p12_os.path.join(out, "record.json"), "abc123", False,
            ("tasks.md", "1.1") if with_allowance else None,
        )

    @_p12_rule(allowance=st.booleans())
    def start(self, allowance):
        info = self._new_info(allowance)
        try:
            ticket = self.table.issue_ticket()
        except _P12ToolFault as exc:
            assert self.stopped and "server stopping" in exc.message
            return
        try:
            job = self.table.register(info)
        except _P12ToolFault as exc:
            ticket.release()
            if self.stopped:
                assert "server stopping" in exc.message
            else:
                assert self.running is not None and self.running in exc.message
            return
        assert not self.stopped and self.running is None
        self.table.launch(job, ["x"], _p12_finish, ticket)
        self.infos[info.job_id] = info
        self.order.append(info.job_id)
        self.running = info.job_id

    @_p12_precondition(lambda self: self.running is not None)
    @_p12_rule(code=st.sampled_from([0, 1, 3]))
    def finish_running(self, code):
        job_id = self.running
        kid = self.kids[-1]
        kid.code = code
        kid.done.set()
        job = self.table.wait(job_id, 10)
        assert job.state != "running"
        _, state, result = self.table.snapshot(job_id)
        assert result is not None and result.state == state
        assert state == ("done" if code == 0 else "failed")
        self.final[job_id] = (state, result.text, False)
        self.running = None

    @_p12_precondition(lambda self: self.running is not None)
    @_p12_rule()
    def write_record(self):
        info = self.infos[self.running]
        _p12_os.makedirs(info.out, exist_ok=True)
        with open(info.record_path, "w", encoding="utf-8") as handle:
            handle.write("{}")

    @_p12_rule()
    def status_zero(self):
        if not self.order:
            return
        job_id = self.order[-1]
        job = self.table.wait(job_id, 0)
        if job_id == self.running:
            assert job.state == "running"

    @_p12_rule(n=st.integers(0, 9))
    def status_unknown(self, n):
        with _p12_pytest.raises(_P12ToolFault, match="never started"):
            self.table.snapshot(f"{'f' * 31}{n:x}")
        with _p12_pytest.raises(_P12ToolFault, match="never started"):
            self.table.wait(f"{'e' * 31}{n:x}", 0)

    @_p12_precondition(lambda self: not self.stopped)
    @_p12_rule()
    def stop(self):
        ended = self.table.stop_all(grace=10)
        self.stopped = True
        assert ended == ([self.running] if self.running else [])
        if self.running:
            _, state, result = self.table.snapshot(self.running)
            assert state == "failed" and result is not None and result.reason == "interrupted"
            self.final[self.running] = (state, result.text, True)
            self.running = None

    @_p12_invariant()
    def table_rules(self):
        if not hasattr(self, "table"):
            return
        running = [j for j in self.order if self.table.snapshot(j)[1] == "running"]
        assert len(running) <= 1
        assert running == ([self.running] if self.running else [])
        for job_id in self.order:
            info, state, result = self.table.snapshot(job_id)
            if state == "running":
                assert result is None
                fields = _p12_job_fields(info, state)
            else:
                assert result is not None and result.state == state
                fields = _p12_json.loads(result.text)
                assert job_id in self.final and self.final[job_id][1] == result.text
                if self.final[job_id][2]:
                    assert result.reason == "interrupted"
            assert fields["job_id"] == job_id
            for key in _P12_REQUIRED:
                assert key in fields
            assert fields["record_written"] is _p12_os.path.isfile(info.record_path)
            assert fields["metadata_only_allowance"] == (
                {"path": "tasks.md", "task": "1.1"} if info.allowance else None
            )
            if info.kind == "drill":
                assert "repo_head" in fields and "repo_dirty" in fields


_P12JobTableMachine.TestCase.settings = settings(
    max_examples=100, stateful_step_count=20, deadline=None
)
test_job_table_rules = _P12JobTableMachine.TestCase

# Feature: wiring, Property 16: Concurrent starts register one Job, and shutdown leaves no child
import subprocess as _p16_subprocess
import threading as _p16_threading

from redrabbit.mcpserver.jobs import (
    FAILED as _P16_FAILED,
    INTERRUPTED as _P16_INTERRUPTED,
    RUNNING as _P16_RUNNING,
    SERVER_STOPPING as _P16_STOPPING,
    JobInfo as _P16JobInfo,
    JobResult as _P16JobResult,
    JobTable as _P16JobTable,
    ToolFault as _P16ToolFault,
    new_job_id as _p16_new_job_id,
)

_P16_POINTS = ["queued", "validating", "between", "launching", "running"]
_P16_WAIT = 20.0


class _P16FakeChild:
    """A child that blocks on an event until terminate_tree is called."""

    pid = 4242

    def __init__(self) -> None:
        self.exited = _p16_threading.Event()
        self.terminated = False

    def wait(self, timeout=None):
        if not self.exited.wait(timeout):
            raise _p16_subprocess.TimeoutExpired("fake", timeout)
        return 0

    def terminate_tree(self) -> None:
        self.terminated = True
        self.exited.set()

    def join_readers(self, timeout=None) -> None:
        return None

    def stderr_tail(self) -> str:
        return ""

    def stdout_tail(self) -> str:
        return ""

    @property
    def live(self) -> bool:
        return not self.exited.is_set()


def _p16_finish(info, code, interrupted, err):
    return _P16JobResult("done", "{}", False)


def _p16_wait_for(predicate) -> bool:
    import time as _t

    end = _t.monotonic() + _P16_WAIT
    while _t.monotonic() < end:
        if predicate():
            return True
        _t.sleep(0.005)
    return predicate()


@settings(max_examples=10, deadline=None)
@given(workers=st.integers(min_value=1, max_value=8), point=st.sampled_from(_P16_POINTS))
def test_p16_concurrent_starts_register_one_job_and_shutdown_leaves_no_child(
    workers: int, point: str
) -> None:
    children: list[_P16FakeChild] = []
    runner_calls: list[int] = []
    shutdown_seen_at_runner: list[bool] = []
    table_box: list[_P16JobTable] = []
    reg_gate = _p16_threading.Event()
    launch_gate = _p16_threading.Event()
    between_gate = _p16_threading.Event()
    lock = _p16_threading.Lock()
    entered_register = [0]
    entered_launch = [0]
    outcomes: list[tuple[str, str]] = []  # (kind, message)
    registered: list[str] = []

    def runner(argv):
        shutdown_seen_at_runner.append(table_box[0]._shutdown)
        runner_calls.append(1)
        child = _P16FakeChild()
        children.append(child)
        return child

    def before_register():
        if point == "validating":
            with lock:
                entered_register[0] += 1
            assert reg_gate.wait(_P16_WAIT)

    def before_launch():
        if point == "launching":
            with lock:
                entered_launch[0] += 1
            assert launch_gate.wait(_P16_WAIT)

    table = _P16JobTable(runner=runner, before_register=before_register, before_launch=before_launch)
    table_box.append(table)
    start = _p16_threading.Event()

    def worker() -> None:
        assert start.wait(_P16_WAIT)
        try:
            ticket = table.issue_ticket()
        except _P16ToolFault as exc:
            with lock:
                outcomes.append(("ticket", exc.message))
            return
        info = _P16JobInfo(_p16_new_job_id(), "drill", "out", None)
        try:
            job = table.register(info)
        except _P16ToolFault as exc:
            ticket.release()
            with lock:
                outcomes.append(("register", exc.message))
            return
        with lock:
            registered.append(info.job_id)
        if point == "between":
            assert between_gate.wait(_P16_WAIT)
        try:
            table.launch(job, ["x"], _p16_finish, ticket)
        except _P16ToolFault as exc:
            with lock:
                outcomes.append(("launch", exc.message))
            return
        with lock:
            outcomes.append(("ok", info.job_id))

    stop_result: list = []

    def stopper() -> None:
        stop_result.append(table.stop_all(grace=_P16_WAIT))

    threads = [_p16_threading.Thread(target=worker, daemon=True) for _ in range(workers)]
    stop_thread = _p16_threading.Thread(target=stopper, daemon=True)
    try:
        for th in threads:
            th.start()
        if point == "queued":
            stop_thread.start()
            stop_thread.join(_P16_WAIT)
            assert not stop_thread.is_alive()
            start.set()
        else:
            start.set()
            if point == "validating":
                assert _p16_wait_for(lambda: entered_register[0] == workers)
            elif point in ("between", "launching"):
                # all losers have answered; the winner waits at its gate
                assert _p16_wait_for(lambda: len([o for o in outcomes if o[0] == "register"]) == workers - 1)
                assert _p16_wait_for(lambda: len(registered) == 1)
                if point == "launching":
                    assert _p16_wait_for(lambda: entered_launch[0] == 1)
            else:  # running
                assert _p16_wait_for(lambda: len(outcomes) == workers)
            stop_thread.start()
            assert _p16_wait_for(lambda: table.shutting_down)
            reg_gate.set()
            launch_gate.set()
            between_gate.set()
            stop_thread.join(_P16_WAIT)
            assert not stop_thread.is_alive()
        for th in threads:
            th.join(_P16_WAIT)
            assert not th.is_alive()
    finally:
        reg_gate.set()
        launch_gate.set()
        between_gate.set()
        start.set()
        for child in children:
            child.exited.set()

    # no child process was started after the Shutdown_State was set
    assert not any(shutdown_seen_at_runner)
    # at most one registration ever; exactly one when a worker got past validation
    assert len(registered) <= 1
    assert len(runner_calls) <= 1
    if point in ("between", "launching", "running"):
        assert len(registered) == 1
        winner = registered[0]
        losers = [o for o in outcomes if o[0] == "register"]
        assert len(losers) == workers - 1
        assert all(winner in msg for _k, msg in losers)
    if point == "running":
        assert len(runner_calls) == 1
        assert [o for o in outcomes if o[0] == "ok"] == [("ok", registered[0])]
    else:
        # a worker that had not launched answers NOT STARTED: server stopping
        assert not runner_calls
        assert len(outcomes) == workers
        assert all(msg.startswith(_P16_STOPPING) for k, msg in outcomes if k != "register")
        if point in ("queued", "validating"):
            assert all(msg == _P16_STOPPING for _k, msg in outcomes)
    # a registered Job with no child is failed with reason interrupted
    for job_id in registered:
        _info, state, result = table.snapshot(job_id)
        assert state == _P16_FAILED
        assert result is not None and result.reason == _P16_INTERRUPTED
    assert stop_result and set(stop_result[0]) <= set(registered)
    # stop_all returned only when no registered child was left live
    assert not any(c.live for c in children)
    assert all(c.terminated for c in children)
    assert table.running_job_id() is None
    assert table.live_children() == 0
    with __import__("pytest").raises(_P16ToolFault):
        table.issue_ticket()


# --- Property 9: the criteria filter keeps exactly the matching rabbits ----------------

_p9_ids = st.lists(
    st.from_regex(r"[A-Za-z][A-Za-z0-9]{0,5}(\.[0-9]{1,2})?", fullmatch=True),
    min_size=1,
    max_size=6,
    unique=True,
)


@st.composite
def _p9_cases(draw):
    criteria = draw(_p9_ids)
    n = draw(st.integers(min_value=1, max_value=6))
    entries = []
    for i in range(n):
        entries.append(
            {
                "criterion": draw(st.sampled_from(criteria)),
                "description": draw(st.from_regex(r"[A-Za-z0-9 ]{1,20}", fullmatch=True)),
                "diff": f"r{i}.diff",
            }
        )
    blobs = [draw(st.binary(max_size=64)) for _ in range(n)]
    wanted = draw(
        st.lists(
            st.sampled_from(criteria + ["zz.none"]), min_size=1, max_size=5, unique=True
        )
    )
    with_record = draw(st.booleans())
    return criteria, entries, blobs, wanted, with_record


# Feature: wiring, Property 9: The criteria filter keeps exactly the matching rabbits
# **Validates: Requirements 3.10, 5.3, 5.4**
@settings(max_examples=100, deadline=None)
@given(_p9_cases())
def test_p9_criteria_filter_keeps_exactly_matching_rabbits(case):
    import tempfile
    from pathlib import Path

    from redrabbit.manifest import MANIFEST_NAME, parse_manifest
    from redrabbit.mcpserver.critfilter import (
        PLANTER_RECORD_NAME,
        filter_rabbits,
        new_filter_dest,
        remove_filter_dest,
    )

    criteria, entries, blobs, wanted, with_record = case
    src = Path(tempfile.mkdtemp(prefix="rr-p9-src-"))
    dest = new_filter_dest()
    try:
        with open(src / MANIFEST_NAME, "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"rabbits": entries}, fh)
        for e, blob in zip(entries, blobs):
            (src / e["diff"]).write_bytes(blob)
        if with_record:
            (src / PLANTER_RECORD_NAME).write_bytes(b'{"k": 1}\n')

        matched = filter_rabbits(src, wanted, dest)

        expected = [e for e in entries if e["criterion"] in set(wanted)]
        exp_ids = [w for w in wanted if any(e["criterion"] == w for e in expected)]
        assert matched == exp_ids
        if not expected:
            assert not dest.exists()
            return
        with open(dest / MANIFEST_NAME, encoding="utf-8") as fh:
            text = fh.read()
        assert json.loads(text)["rabbits"] == expected
        diffs = sorted(p.name for p in dest.glob("*.diff"))
        assert diffs == sorted(e["diff"] for e in expected)
        for e in expected:
            src_blob = (src / e["diff"]).read_bytes()
            assert (dest / e["diff"]).read_bytes() == src_blob
        assert (dest / PLANTER_RECORD_NAME).is_file() == with_record
        # the folder passes the manifest checks that load_rabbits applies
        parsed = parse_manifest(text, diffs, criteria)
        assert [m.diff for m in parsed] == [e["diff"] for e in expected]
    finally:
        remove_filter_dest(dest)
        import shutil

        shutil.rmtree(src, ignore_errors=True)


# ---------------------------------------------------------------------------
# Property 13: task_promises splits requirement tokens exactly
# ---------------------------------------------------------------------------

from redrabbit.mcpserver.taskpromises import TaskNotFound as _p13_TaskNotFound
from redrabbit.mcpserver.taskpromises import build_task_promises as _p13_build

_p13_ID = st.from_regex(r"[1-9]\.[1-9]", fullmatch=True)
_p13_FREE = st.from_regex(r"[A-Za-z][A-Za-z0-9 ]{0,10}[A-Za-z0-9]", fullmatch=True)


@st.composite
def _p13_cases(draw):
    criteria = draw(st.lists(_p13_ID, min_size=0, max_size=6, unique=True))
    n = draw(st.integers(min_value=1, max_value=5))
    ids = [f"{i}.{j}" for i in range(10, 10 + n) for j in (1,)]
    lines = ["# Plan", "", "## Tasks", ""]
    expected = {}
    for tid in ids:
        state = draw(st.sampled_from([" ", "-", "x"]))
        lines.append(f"- [{state}] {tid} Title of {tid}")
        has_req = draw(st.booleans())
        if has_req:
            pool = st.one_of(st.sampled_from(criteria) if criteria else _p13_FREE, _p13_FREE)
            tokens = draw(st.lists(pool, min_size=1, max_size=6))
            lines.append(f"  - _Requirements: {', '.join(tokens)}_")
            expected[tid] = tokens
        else:
            expected[tid] = None
        lines.append("")
    return "\n".join(lines), criteria, expected


# Feature: wiring, Property 13: task_promises splits requirement tokens exactly
# **Validates: Requirements 5.8, 5.9**
@settings(max_examples=100, deadline=None)
@given(_p13_cases())
def test_p13_task_promises_splits_tokens_exactly(case):
    text, criteria, expected = case
    for tid, tokens in expected.items():
        if tokens is None:
            try:
                _p13_build(text, criteria, tid)
            except _p13_TaskNotFound as exc:
                assert tid in str(exc)
            else:
                raise AssertionError("expected TaskNotFound")
            continue
        got = _p13_build(text, criteria, tid)
        want_m = [t for t in tokens if t in set(criteria)]
        want_u = [t for t in tokens if t not in set(criteria)]
        assert list(got.matched) == want_m
        assert list(got.unmatched) == want_u
        assert len(got.matched) + len(got.unmatched) == len(tokens)
    try:
        _p13_build(text, criteria, "99.99")
    except _p13_TaskNotFound as exc:
        assert "99.99" in str(exc)
    else:
        raise AssertionError("expected TaskNotFound")


# ---------------------------------------------------------------------------
# Property 10: The summary comes from the stored record
# ---------------------------------------------------------------------------

import json as _p10_json
import tempfile as _p10_tempfile
from pathlib import Path as _p10_Path

from _slice_strategies import st_drill_record as _p10_st_drill_record
from redrabbit.maptext import render_text as _p10_render_text
from redrabbit.mapview import build_map_view as _p10_build_map_view
from redrabbit.mcpserver.framework import ToolContext as _p10_ToolContext
from redrabbit.mcpserver.linetools import map_spec as _p10_map_spec
from redrabbit.mcpserver.summary import drill_summary as _p10_drill_summary
from redrabbit.mcpserver.summary import guard_summary as _p10_guard_summary
from redrabbit.records import drill_record_to_dict as _p10_to_dict
from redrabbit.rendercmd import load_record as _p10_load_record


@st.composite
def _p10_st_record_with_fourth(draw):
    """A generated record whose answers are re-drawn over all four literal verdicts."""
    record = draw(_p10_st_drill_record())
    for key, a in sorted(record.answers.items()):
        a.verdict = draw(
            st.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN", "BLOCKED_ELSEWHERE"])
        )
    return record


# Feature: wiring, Property 10: The summary comes from the stored record
# Validates: Requirements 5.5, 5.6, 5.10, 6.6, 6.7, 6.9
@settings(max_examples=100, deadline=None)
@given(_p10_st_record_with_fourth())
def test_p10_drill_summary_and_map_tool_come_from_the_stored_record(record) -> None:
    with _p10_tempfile.TemporaryDirectory() as tmp:
        path = _p10_Path(tmp) / "record.json"
        path.write_text(_p10_json.dumps(_p10_to_dict(record)), encoding="utf-8")
        stored = _p10_load_record(path)
        summary = _p10_drill_summary(stored)
        view = _p10_build_map_view(stored)
        assert [c["criterion"] for c in summary["criteria"]] == [
            r.criterion_id for r in view.rows
        ]
        for crit, row in zip(summary["criteria"], view.rows):
            assert list(crit["gates"]) == list(view.columns)
            for gate, cell in zip(view.columns, row.cells):
                assert crit["gates"][gate] == cell.label
        assert len(summary["gates"]) == len(view.gate_lines)
        for got, ln in zip(summary["gates"], view.gate_lines):
            assert got["gate"] == ln.gate
            assert (
                got["caught"],
                got["escaped"],
                got["did_not_run"],
                got["blocked_elsewhere"],
            ) == (ln.caught, ln.escaped, ln.did_not_run, ln.blocked_elsewhere)
        result = _p10_map_spec().handler(
            _p10_ToolContext(jobs=JobTable()), {"record": str(path)}
        )
        assert not result.is_error
        assert result.text == _p10_render_text(stored)
        assert not [p for p in _p10_Path(tmp).iterdir() if p != path]


_p10_text = st.text(alphabet="abcdefgh-_0123456789", min_size=1, max_size=8)
_p10_verdicts = st.sampled_from(["HELD", "LET THROUGH", "NOT TESTED"])


@st.composite
def _p10_guard_records(draw):
    rules = draw(
        st.lists(
            st.fixed_dictionaries(
                {"rule_id": _p10_text},
                optional={"layer": _p10_text},
            ),
            max_size=5,
            unique_by=lambda r: r["rule_id"],
        )
    )
    rabbits = draw(
        st.lists(
            st.fixed_dictionaries(
                {
                    "rabbit_id": _p10_text,
                    "case_id": _p10_text,
                    "rule_id": st.one_of(
                        _p10_text,
                        st.sampled_from([r["rule_id"] for r in rules])
                        if rules
                        else _p10_text,
                    ),
                    "kind": _p10_text,
                    "cli": _p10_verdicts,
                    "ide": _p10_verdicts,
                    "reason": _p10_text,
                }
            ),
            max_size=8,
        )
    )
    return {
        "discovery": {"rules": rules},
        "rabbits": rabbits,
        "engine": {"answers": draw(st.lists(st.just({}), max_size=4))},
    }


# Feature: wiring, Property 10: The summary comes from the stored record
# Validates: Requirements 5.5, 5.6, 5.10, 6.6, 6.7, 6.9
@settings(max_examples=100, deadline=None)
@given(_p10_guard_records())
def test_p10_guard_summary_copies_stored_verdicts_and_layers(record) -> None:
    summary = _p10_guard_summary(record)
    layers = {r["rule_id"]: r["layer"] for r in record["discovery"]["rules"] if "layer" in r}
    assert summary["rabbits"] == len(record["rabbits"]) == len(summary["entries"])
    assert summary["answers"] == len(record["engine"]["answers"])
    for entry, stored in zip(summary["entries"], record["rabbits"]):
        for key in ("rabbit_id", "case_id", "rule_id", "kind", "cli", "ide", "reason"):
            assert entry[key] == stored[key]
        assert entry["layer"] == layers.get(stored["rule_id"])
    expected: dict = {}
    for stored in record["rabbits"]:
        expected[stored["cli"]] = expected.get(stored["cli"], 0) + 1
    assert summary["verdict_counts"] == expected


# ---------------------------------------------------------------------------
# Property 1: A failed argument check is a Tool_Error and nothing else
# ---------------------------------------------------------------------------

import os as _p1_os
import sys as _p1_sys
import tempfile as _p1_tempfile
from pathlib import Path as _p1_Path

from redrabbit.mcpserver import linetools as _p1_linetools
from redrabbit.mcpserver.argcheck import _JSON_TYPES as _p1_JSON_TYPES

_P1_BAD_VALUES = [None, True, 1, 1.5, "x", [], {}, ["x"]]
_P1_DRILL_PROPS = _p1_linetools.DRILL_PROPERTIES
_P1_TYPED = sorted(n for n in _P1_DRILL_PROPS if n != "confirm_credits")
_P1_ABS_PATHS = ("repo", "rabbits", "out", "reviewer_agent")


@st.composite
def _p1_faults(draw):
    """A (kind, tool, a, b) description of one failing call; built later against a real folder."""
    kind = draw(
        st.sampled_from(
            ["missing", "undeclared", "type", "path", "wait", "list", "credits",
             "existence", "out", "other"]
        )
    )
    if kind == "missing":
        return (kind, "drill", draw(st.sampled_from(_p1_linetools.DRILL_REQUIRED)), None)
    if kind == "undeclared":
        name = draw(st.text(alphabet="abcdefgh_", min_size=1, max_size=8).filter(
            lambda n: n not in _P1_DRILL_PROPS))
        return (kind, "drill", name, draw(st.sampled_from(_P1_BAD_VALUES)))
    if kind == "type":
        name = draw(st.sampled_from(_P1_TYPED))
        raw = draw(st.sampled_from(_P1_BAD_VALUES).filter(
            lambda v, n=name: not _p1_JSON_TYPES[_P1_DRILL_PROPS[n]["type"]](v)))
        return (kind, "drill", name, raw)
    if kind == "path":
        name = draw(st.sampled_from(["repo", "spec", "rabbits", "out", "reviewer_agent"]))
        bad = ["", "a\x00b", "x" * 5000]
        if name != "spec":
            bad.append("relative/dir")
        return (kind, "drill", name, draw(st.sampled_from(bad)))
    if kind == "wait":
        return (kind, "drill", "wait_seconds", draw(st.one_of(
            st.integers(max_value=-1), st.integers(min_value=121))))
    if kind == "list":
        pair = draw(st.sampled_from([
            ("gates", []), ("gates", ["bogus"]), ("gates", ["examples", "examples"]),
            ("gates", [""]), ("seeds", []), ("seeds", [1, 1]), ("seeds", [True]),
            ("criteria", []), ("criteria", [""]), ("criteria", ["a", "a"]),
            ("task", ""), ("task", "a b"), ("task", "x" * 65), ("task", "a\tb"),
        ]))
        return (kind, "drill") + pair
    if kind == "credits":
        return (kind, "drill", draw(st.sampled_from(["absent", False, "yes", 1, None])), None)
    if kind == "existence":
        return (kind, "drill", draw(st.sampled_from(["repo", "rabbits", "spec"])), None)
    if kind == "out":
        return (kind, "drill", draw(st.sampled_from(["inside", "nonempty", "file"])), None)
    other = draw(st.sampled_from([
        ("drill_status", {}), ("drill_status", {"job_id": 5}),
        ("drill_status", {"job_id": "j", "wait_seconds": 999}),
        ("drill_status", {"job_id": "j", "extra": 1}),
        ("map", {}), ("map", {"record": "relative.json"}), ("map", {"record": ""}),
        ("map", {"record": "@missing"}),
        ("task_promises", {"repo": "relative", "spec": "s", "task": "1.1"}),
        ("task_promises", {"repo": "@repo", "spec": "s", "task": "a b"}),
        ("task_promises", {"repo": "@repo", "spec": "@nospec", "task": "1.1"}),
        ("task_promises", {"repo": "@repo"}),
    ]))
    return (kind, other[0], other[1], None)


def _p1_build(base: "_p1_Path", fault: tuple) -> tuple:
    """The (tool, arguments, credit_fault) of a fault, with real folders under ``base``."""
    kind, tool, a, b = fault
    repo = base / "repo"
    good = {
        "repo": str(repo),
        "spec": "spec",
        "rabbits": str(base / "rabbits"),
        "gates": ["examples"],
    }
    if kind == "other":
        fixed = {
            k: (str(base / "repo") if v == "@repo" else
                str(base / "missing.json") if v == "@missing" else
                str(base / "nospec") if v == "@nospec" else v)
            for k, v in a.items()
        }
        return tool, fixed, False
    args = dict(good)
    if kind == "missing":
        del args[a]
    elif kind in ("undeclared", "type", "path", "wait", "list"):
        args[a] = b
    elif kind == "credits":
        del args["gates"]
        if a != "absent":
            args["confirm_credits"] = a
        return tool, args, True
    elif kind == "existence":
        if a == "spec":
            args["spec"] = "nospec"
        else:
            args[a] = str(base / "nope")
    elif kind == "out":
        if a == "inside":
            args["out"] = str(repo / "o")
        elif a == "nonempty":
            args["out"] = str(base / "full")
        else:
            args["out"] = str(base / "afile")
    return tool, args, False


def _p1_make_folders(base: "_p1_Path") -> None:
    (base / "repo" / "spec").mkdir(parents=True)
    (base / "rabbits").mkdir()
    (base / "full").mkdir()
    (base / "full" / "x.txt").write_text("x", encoding="utf-8")
    (base / "afile").write_text("x", encoding="utf-8")


def _p1_tree(base: "_p1_Path") -> list:
    rows = []
    for root, dirs, files in _p1_os.walk(base):
        for name in dirs + files:
            p = _p1_Path(root) / name
            rows.append((str(p.relative_to(base)), p.stat().st_size if p.is_file() else -1))
    return sorted(rows)


def _p1_assert_tool_error(response: dict, rid: object, credit_fault: bool) -> None:
    assert set(response) == {"jsonrpc", "id", "result"}  # a result, never a Protocol_Error
    assert response["id"] == rid and type(response["id"]) is type(rid)
    result = response["result"]
    assert set(result) == {"content", "isError"}
    assert result["isError"] is True
    assert len(result["content"]) == 1
    item = result["content"][0]
    assert item["type"] == "text" and isinstance(item["text"], str) and item["text"] != ""
    if credit_fault:
        assert item["text"].startswith("NOT STARTED")


class _P1Jobs(JobTable):
    """A JobTable whose runner only records; it never starts anything."""

    def __init__(self) -> None:
        self.started: list = []
        self.events: list[str] = []
        super().__init__(runner=self._record)

    def _record(self, argv):
        self.started.append(list(argv))
        raise AssertionError("a failed argument check must not start a child")

    def register(self, *args, **kwargs):
        self.events.append("register")
        return super().register(*args, **kwargs)

    def launch(self, *args, **kwargs):
        self.events.append("launch")
        return super().launch(*args, **kwargs)


# Feature: wiring, Property 1: A failed argument check is a Tool_Error and nothing else
# **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13, 14.13**
@settings(max_examples=100, deadline=None)
@given(fault=_p1_faults(), rid=_REQUEST_IDS)
def test_p1_failed_argument_check_is_a_tool_error_and_nothing_else(fault, rid) -> None:
    jobs = _P1Jobs()
    server = _p1_linetools.build_line_server(jobs, find_planter=lambda: False, version="0.0.0")
    server.lifecycle = Lifecycle.READY
    with _p1_tempfile.TemporaryDirectory(prefix="rr-p1-") as made:
        base = _p1_Path(made)
        _p1_make_folders(base)
        tool, args, credit_fault = _p1_build(base, fault)
        before = _p1_tree(base)
        outcome = server.handle(
            {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
             "params": {"name": tool, "arguments": args}}
        )
        assert outcome.response is None and outcome.call is not None
        response = server.run_call(outcome.call)
        after = _p1_tree(base)
    _p1_assert_tool_error(response, rid, credit_fault)
    assert jobs.started == []  # no child, so no kiro-cli either
    assert jobs.events == []  # no Job registered, none launched
    assert jobs.live_children() == 0
    assert after == before  # no out folder, no filtered Rabbit_Folder, no file written
    assert server.lifecycle is Lifecycle.READY


# Feature: wiring, Property 1: A failed argument check is a Tool_Error and nothing else
# **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13, 14.13**
@settings(max_examples=10, deadline=None)
@given(faults=st.lists(_p1_faults(), min_size=1, max_size=4))
def test_p1_failed_argument_checks_over_the_wire(faults) -> None:
    here = _p1_Path(__file__).resolve().parent
    if str(here) not in _p1_sys.path:
        _p1_sys.path.insert(0, str(here))
    from _mcp_client import McpClient

    env = dict(_p1_os.environ)
    env["PYTHONPATH"] = str(here.parent) + _p1_os.pathsep + env.get("PYTHONPATH", "")
    with _p1_tempfile.TemporaryDirectory(prefix="rr-p1-proc-") as made:
        base = _p1_Path(made) / "work"
        base.mkdir()
        _p1_make_folders(base)
        cwd = _p1_Path(made) / "cwd"
        cwd.mkdir()
        client = McpClient(
            [_p1_sys.executable, "-m", "redrabbit.mcpserver"], env=env, cwd=cwd
        )
        try:
            client.handshake()
            before = _p1_tree(base), _p1_tree(cwd)
            sent = []
            for fault in faults:
                tool, args, credit_fault = _p1_build(base, fault)
                rid = client.request("tools/call", {"name": tool, "arguments": args})
                sent.append((rid, credit_fault))
            answers = {}
            while len(answers) < len(sent):
                raw = client.read_line()
                assert raw is not None
                assert raw.endswith(b"\n") and b"\n" not in raw[:-1] and b"\r" not in raw
                obj = json.loads(raw.decode("utf-8"))
                assert obj["id"] not in answers
                answers[obj["id"]] = obj
            after = _p1_tree(base), _p1_tree(cwd)
        finally:
            code = client.close()
        assert code == 0
        out_bytes = bytes(client.stdout_bytes)
    for rid, credit_fault in sent:
        _p1_assert_tool_error(answers[rid], rid, credit_fault)
    assert set(answers) == {rid for rid, _ in sent}
    assert before == after
    # Standard output holds the handshake answer and one line per call, nothing else.
    assert out_bytes.count(b"\n") == 1 + len(sent)


# Feature: wiring, Property 2: kiro-cli is never started without confirm_credits true
# **Validates: Requirements 4.1, 4.2, 4.3, 4.4, 5.12, 6.2, 14.14**
import os as _p2_os
import shutil as _p2_shutil
import sys as _p2_sys
import tempfile as _p2_tempfile
from pathlib import Path as _p2_Path

from redrabbit.mcpserver import linetools as _p2_linetools

_P2_BAD_CREDITS = st.sampled_from(
    ["absent", False, "true", "True", 1, 0, None, [True], {"v": True}, 1.0]
)
_P2_GATES = st.one_of(
    st.just(None),  # absent: the default gates include reviewer
    st.sampled_from([["reviewer"], ["examples", "reviewer"], ["reviewer", "full"]]),
)
_P2_OUT = st.sampled_from(["absent", "fresh"])


class _P2Jobs(JobTable):
    """A JobTable whose runner records and refuses: no child may start."""

    def __init__(self) -> None:
        self.started: list = []
        self.events: list[str] = []
        super().__init__(runner=self._record)

    def _record(self, argv):
        self.started.append(list(argv))
        raise AssertionError("no child may start without confirm_credits true")

    def register(self, *args, **kwargs):
        self.events.append("register")
        return super().register(*args, **kwargs)

    def issue_ticket(self, *args, **kwargs):
        self.events.append("issue_ticket")
        return super().issue_ticket(*args, **kwargs)

    def launch(self, *args, **kwargs):
        self.events.append("launch")
        return super().launch(*args, **kwargs)


def _p2_tree(base: "_p2_Path") -> list:
    rows = []
    for root, dirs, files in _p2_os.walk(base):
        for name in dirs + files:
            rows.append(str(_p2_Path(root, name).relative_to(base)))
    return sorted(rows)


def _p2_string_for(name: str, base: "_p2_Path") -> str:
    if name == "repo":
        return str(base / "repo")
    if name == "rabbits":
        return str(base / "rabbits")
    if name == "out":
        return str(base / "p2out")
    return "spec"


@settings(max_examples=10, deadline=None)
@given(credits=_P2_BAD_CREDITS, gates=_P2_GATES, out=_P2_OUT, rid=_REQUEST_IDS)
def test_p2_kiro_cli_never_starts_without_confirm_credits(credits, gates, out, rid) -> None:
    here = _p2_Path(__file__).resolve().parent
    if str(here) not in _p2_sys.path:
        _p2_sys.path.insert(0, str(here))
    from _mcp_standins import kiro_standin_dir, path_with_only

    jobs = _P2Jobs()
    server = _p2_linetools.build_line_server(jobs, version="0.0.0")
    server.lifecycle = Lifecycle.READY
    made = _p2_tempfile.mkdtemp(prefix="rr-p2-")
    saved_path = _p2_os.environ.get("PATH")
    try:
        base = _p2_Path(made) / "work"
        (base / "repo" / "spec").mkdir(parents=True)
        (base / "rabbits").mkdir()
        marker = _p2_Path(made) / "kiro-marker.txt"
        bin_dir = kiro_standin_dir(_p2_Path(made) / "bin", marker)
        _p2_os.environ["PATH"] = path_with_only(bin_dir)
        # The only kiro-cli on this PATH is the Stand_In.
        found = _p2_shutil.which("kiro-cli")
        assert found is not None and _p2_Path(found).parent == bin_dir

        names = {t.name for t in server.tools.values()} if isinstance(
            getattr(server, "tools", None), dict) else {t.name for t in server.tools}
        calls = []
        drill_args: dict = {
            "repo": str(base / "repo"), "spec": "spec", "rabbits": str(base / "rabbits"),
        }
        if gates is not None:
            drill_args["gates"] = gates
        if out == "fresh":
            drill_args["out"] = str(base / "p2out")
        if credits != "absent":
            drill_args["confirm_credits"] = credits
        calls.append(("drill", drill_args))
        if "plant" in names:  # covered only when the tool is registered
            plant = next(
                t for t in (server.tools.values() if isinstance(server.tools, dict) else server.tools)
                if t.name == "plant"
            )
            plant_args = {n: _p2_string_for(n, base) for n in plant.required}
            if out == "fresh":
                plant_args["out"] = str(base / "p2out")
            if credits != "absent":
                plant_args["confirm_credits"] = credits
            calls.append(("plant", plant_args))

        before = _p2_tree(_p2_Path(made))
        for tool, args in calls:
            outcome = server.handle(
                {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                 "params": {"name": tool, "arguments": args}}
            )
            assert outcome.response is None and outcome.call is not None
            response = server.run_call(outcome.call)
            assert response["id"] == rid and type(response["id"]) is type(rid)
            result = response["result"]
            assert result["isError"] is True
            assert result["content"][0]["text"].startswith("NOT STARTED:")
        assert not marker.exists()  # the Stand_In kiro-cli was never launched
        assert jobs.started == [] and jobs.events == []  # no child, no Job, no ticket
        assert jobs.live_children() == 0
        assert _p2_tree(_p2_Path(made)) == before  # no worktree, no out folder, no file
        assert not (base / "p2out").exists()
    finally:
        if saved_path is None:
            _p2_os.environ.pop("PATH", None)
        else:
            _p2_os.environ["PATH"] = saved_path
        _p2_shutil.rmtree(made, ignore_errors=True)


# Feature: wiring, Property 2: kiro-cli is never started without confirm_credits true
# **Validates: Requirements 4.16, 4.17, 14.27**
# The predicate agreement and the child flag (wiring task 7.1, slice Requirement 17): the
# Server treats a drill call as a Credit_Tool_Call exactly when inputs.gates_spend_credits
# is true, and the child of a confirmed credit call holds --confirm-credits.
import itertools as _p2b_itertools
import json as _p2b_json
import threading as _p2b_threading
import time as _p2b_time

import pytest as _p2b_pytest

from redrabbit import inputs as _p2b_inputs
from redrabbit.mcpserver.childcmd import drill_argv as _p2b_drill_argv

_P2B_GATE_LISTS = [None] + [
    list(c)
    for n in range(1, len(_p2b_inputs.GATE_NAMES) + 1)
    for c in _p2b_itertools.permutations(_p2b_inputs.GATE_NAMES, n)
]
_P2B_CONFIRM = st.sampled_from(["absent", True, False, "true", 1, None])


class _P2BChild:
    """A stand-in child: it records nothing itself and ends when told to."""

    pid = 1

    def __init__(self) -> None:
        self._done = _p2b_threading.Event()

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            import subprocess as _sp

            raise _sp.TimeoutExpired("stand-in", timeout)
        return 0

    def terminate_tree(self):
        self._done.set()

    def join_readers(self, timeout=None):
        pass

    def stderr_tail(self):
        return ""

    def stdout_tail(self):
        return ""


@_p2b_pytest.fixture(scope="module")
def _p2b_repo():
    here = _p2_Path(__file__).resolve().parent
    if str(here) not in _p2_sys.path:
        _p2_sys.path.insert(0, str(here))
    from _gitutil import make_repo, remove_tree

    repo, _sha = make_repo({
        "mod.py": "VALUE = 1\n",
        "spec/requirements.md": "# Requirements\n\n## Acceptance Criteria\n\n"
                                "1. WHEN read THEN the system SHALL give 1\n",
    })
    side = _p2_Path(_p2_tempfile.mkdtemp(prefix="rr-p2b-"))
    rabbits = side / "rabbits"
    rabbits.mkdir()
    (rabbits / "rabbit-1.diff").write_text(
        "--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n", encoding="utf-8")
    (rabbits / "rabbits.json").write_text(_p2b_json.dumps({"rabbits": [
        {"diff": "rabbit-1.diff", "criterion": "1", "description": "value becomes 2"}]}),
        encoding="utf-8")
    try:
        yield repo, rabbits, side
    finally:
        remove_tree(repo)
        _p2_shutil.rmtree(side, ignore_errors=True)


@settings(max_examples=10, deadline=None)
@given(gates=st.sampled_from(_P2B_GATE_LISTS), confirm=_P2B_CONFIRM)
@example(gates=None, confirm=True)
@example(gates=None, confirm="absent")
@example(gates=["reviewer"], confirm=False)
@example(gates=["examples", "full"], confirm=True)
@example(gates=["examples"], confirm="absent")
def test_p2_credit_decision_is_the_engine_predicate_and_the_child_gets_the_flag(
    _p2b_repo, gates, confirm
) -> None:
    repo, rabbits, side = _p2b_repo
    started: list[list[str]] = []
    kids: list[_P2BChild] = []

    def runner(argv):
        started.append(list(argv))
        kid = _P2BChild()
        kids.append(kid)
        return kid

    jobs = JobTable(runner=runner)
    server = _p2_linetools.build_line_server(jobs, version="0.0.0")
    server.lifecycle = Lifecycle.READY
    out = side / f"out-{len(_p2_os.listdir(side))}-{id(started)}"
    args: dict = {"repo": str(repo), "spec": "spec", "rabbits": str(rabbits),
                  "out": str(out), "wait_seconds": 0}
    if gates is not None:
        args["gates"] = gates
    if confirm != "absent":
        args["confirm_credits"] = confirm
    selected = list(_p2_linetools.DEFAULT_GATES) if gates is None else gates
    credit = _p2b_inputs.gates_spend_credits(selected)
    assert _p2_linetools._drill_is_credit({} if gates is None else {"gates": gates}) is credit
    try:
        outcome = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": "drill", "arguments": args}})
        from redrabbit.mcpserver.framework import ToolCall as _P2BToolCall

        call = outcome.call  # as Server._submit does: a Job-starting tool gets a ticket
        call = _P2BToolCall(call.request_id, call.spec, call.arguments, jobs.issue_ticket())
        response = server.run_call(call)
        result = response["result"]
        if credit and confirm is not True:
            assert result["isError"] is True
            assert result["content"][0]["text"].startswith("NOT STARTED:")
            assert started == [] and not out.exists()
        elif confirm != "absent" and not isinstance(confirm, bool):
            assert result["isError"] is True
            assert "confirm_credits must be of type boolean" in result["content"][0]["text"]
            assert started == [] and not out.exists()
        else:
            assert result["isError"] is False, result["content"][0]["text"]
            assert len(started) == 1
            argv = started[0]
            assert argv[1:4] == ["-m", "redrabbit", "drill"]
            assert "--kiro-cli" not in argv
            # The flag exactly for a confirmed credit call; any other child as before.
            assert ("--confirm-credits" in argv) is credit
            expected = _p2b_drill_argv(
                str(repo), argv[argv.index("--spec") + 1], str(rabbits), str(out),
                gates=gates, seeds=None, reviewer_agent=None, confirm_credits=credit)
            assert argv == expected
    finally:
        for kid in kids:
            kid.terminate_tree()
        deadline = _p2b_time.monotonic() + 10
        while jobs.live_children() and _p2b_time.monotonic() < deadline:
            _p2b_time.sleep(0.02)
        assert jobs.live_children() == 0


# ---------------------------------------------------------------------------
# Property 8: `out` inside the Repo is always refused (task 2.12)
# ---------------------------------------------------------------------------

import os as _p8_os
import shutil as _p8_shutil
import subprocess as _p8_subprocess
import tempfile as _p8_tempfile
from pathlib import Path as _p8_Path

import pytest as _p8_pytest

from redrabbit.mcpserver import argcheck as _p8_argcheck
from redrabbit.mcpserver import linetools as _p8_linetools
from redrabbit.mcpserver.jobs import JobTable as _p8_JobTable
from redrabbit.mcpserver.jobs import ToolFault as _p8_ToolFault


def _p8_host_allows_symlinks() -> bool:
    base = _p8_tempfile.mkdtemp(prefix="rr-p8-probe-")
    try:
        target = _p8_Path(base) / "t"
        target.mkdir()
        try:
            _p8_os.symlink(str(target), str(_p8_Path(base) / "l"), target_is_directory=True)
        except (OSError, NotImplementedError, AttributeError):
            return False
        return True
    finally:
        _p8_shutil.rmtree(base, ignore_errors=True)


_P8_SYMLINKS = _p8_host_allows_symlinks()

_p8_segment = st.text(alphabet="abcdefgh", min_size=1, max_size=4)


@st.composite
def _p8_out_plans(draw):
    """A plan for an `out` that resolves to the Repo or below it.

    kind "walk": names below the Repo, then `..` segments that stay inside it, with or
    without a trailing separator. kind "link": a symbolic link outside the Repo that
    points at the Repo or a folder below it (only where the host allows links).
    """
    kinds = ["walk", "walk", "walk"] + (["link"] if _P8_SYMLINKS else [])
    kind = draw(st.sampled_from(kinds))
    names = draw(st.lists(_p8_segment, min_size=0, max_size=3))
    back = draw(st.integers(min_value=0, max_value=len(names)))
    trailing = draw(st.booleans())
    tool = draw(st.sampled_from(["drill", "plant", "guard_drill"]))
    return kind, names, back, trailing, tool


def _p8_git_init(path: "_p8_Path") -> None:
    path.mkdir(parents=True, exist_ok=True)
    _p8_subprocess.run(
        ["git", "init", "-q", str(path)],
        check=True, capture_output=True, encoding="utf-8", errors="replace",
    )


def _p8_tree(base: "_p8_Path") -> list:
    rows = []
    for root, dirs, files in _p8_os.walk(base):
        for name in dirs + files:
            p = _p8_Path(root) / name
            rows.append((str(p.relative_to(base)), p.is_symlink(), p.is_dir()))
    return sorted(rows)


def _p8_names(text: str, path: str) -> bool:
    return path in text or repr(path)[1:-1] in text


class _P8Jobs(_p8_JobTable):
    def __init__(self) -> None:
        self.events: list = []
        super().__init__(runner=self._never)

    def _never(self, argv):
        raise AssertionError("a refused `out` must not start a child")

    def register(self, *args, **kwargs):
        self.events.append("register")
        return super().register(*args, **kwargs)


# Feature: wiring, Property 8: `out` inside the Repo is always refused
# **Validates: Requirements 3.5, 6.5**
@settings(max_examples=10, deadline=None)
@given(plan=_p8_out_plans())
def test_p8_out_inside_the_repo_is_always_refused(plan) -> None:
    kind, names, back, trailing, tool = plan
    made = _p8_tempfile.mkdtemp(prefix="rr-p8-")
    try:
        base = _p8_Path(made)
        repo = base / "repo"
        _p8_git_init(repo)
        (repo / ".kiro" / "specs" / "s").mkdir(parents=True)
        rabbits = base / "rabbits"
        rabbits.mkdir()
        sep = _p8_os.sep
        if kind == "link":
            inner = repo.joinpath(*names)
            inner.mkdir(parents=True, exist_ok=True)
            link = base / "elsewhere-link"
            _p8_os.symlink(str(inner), str(link), target_is_directory=True)
            out = str(link) + (sep if trailing else "")
        else:
            parts = list(names) + [".."] * back
            out = str(repo)
            if parts:
                out += sep + sep.join(parts)
            if trailing:
                out += sep
        before = _p8_tree(base)

        if tool == "drill":
            jobs = _P8Jobs()
            server = _p8_linetools.build_line_server(
                jobs, find_planter=lambda: False, version="0.0.0"
            )
            server.lifecycle = Lifecycle.READY
            args = {
                "repo": str(repo), "spec": ".kiro/specs/s", "rabbits": str(rabbits),
                "out": out, "gates": ["examples"],
            }
            outcome = server.handle(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "drill", "arguments": args}}
            )
            assert outcome.response is None and outcome.call is not None
            response = server.run_call(outcome.call)
            result = response["result"]
            assert result["isError"] is True
            text = result["content"][0]["text"]
            assert jobs.events == []
        else:
            # `plant` (anchor `repo`) and `guard_drill` (anchor `project`) share check 8.
            anchor_name = "repo" if tool == "plant" else "project"
            ctx = _p8_argcheck.CheckContext(spec=None, arguments={})
            ctx.values = {anchor_name: str(repo), "out": out}
            with _p8_pytest.raises(_p8_ToolFault) as caught:
                _p8_argcheck.check_out_argument(ctx)
            text = str(caught.value)

        # The Server normalises a trailing separator away, so compare with Path(out).
        assert _p8_names(text, str(_p8_Path(out))), text  # names the `out` path
        assert _p8_names(text, str(repo)), text  # and the Repo path
        assert _p8_tree(base) == before  # nothing is created
    finally:
        _p8_shutil.rmtree(made, ignore_errors=True)


# ---------------------------------------------------------------------------
# Property 17: The Metadata_Only_Allowance is exactly one checkbox transition
# Validates: Requirements 4.10, 4.12, 4.13, 4.14
# ---------------------------------------------------------------------------
from redrabbit.mcpserver.allowance import checkbox_transition_only as _p17_check

_P17_MUTATIONS = [
    "flip", "other_box", "text_line", "add_line", "remove_line", "line_ending",
    "x_to_space", "space_to_dash", "dash_to_space", "two_lines", "unknown_id",
]
_p17_title = st.text(alphabet="abcdefgh ", min_size=1, max_size=10).map(str.strip).filter(bool)


def _p17_build(states: list, titles: list) -> list:
    lines = ["# Tasks", ""]
    for i, (s, t) in enumerate(zip(states, titles)):
        lines += [f"- [{s}] {i + 1}.1 {t}", f"  - detail {i}", "  - _Requirements: AC-1_", ""]
    return lines


@st.composite
def _p17_cases(draw):
    n = draw(st.integers(min_value=2, max_value=5))
    states = draw(st.lists(st.sampled_from([" ", "-", "x"]), min_size=n, max_size=n))
    titles = draw(st.lists(_p17_title, min_size=n, max_size=n))
    target = draw(st.integers(min_value=0, max_value=n - 1))
    mutation = draw(st.sampled_from(_P17_MUTATIONS))
    return states, titles, target, mutation


@given(_p17_cases())
@settings(max_examples=100, deadline=None)
def test_p17_allowance_is_exactly_one_checkbox_transition(case) -> None:
    states, titles, target, mutation = case
    n = len(states)
    # Force the target state each mutation needs.
    needs = {
        "flip": [" ", "-"], "x_to_space": ["x"], "space_to_dash": [" "],
        "dash_to_space": ["-"], "unknown_id": [" ", "-"],
    }
    if mutation in needs and states[target] not in needs[mutation]:
        states = list(states)
        states[target] = needs[mutation][0]
    head = _p17_build(states, titles)
    work = list(head)
    box = 2 + 4 * target  # the target's checkbox line index
    other = (target + 1) % n
    obox = 2 + 4 * other
    task_id = f"{target + 1}.1"

    def setbox(lines, idx, new):
        lines[idx] = lines[idx].replace(f"[{lines[idx][3]}]", f"[{new}]", 1)

    expected = False
    if mutation == "flip":
        setbox(work, box, "x")
        expected = True
    elif mutation == "other_box":
        setbox(work, obox, "x" if states[other] != "x" else " ")
    elif mutation == "text_line":
        work[box + 1] += " changed"
    elif mutation == "add_line":
        work.insert(box + 1, "  - extra")
        setbox(work, box, "x") if states[target] != "x" else None
    elif mutation == "remove_line":
        del work[box + 1]
    elif mutation == "line_ending":
        work[box + 1] += "\r"
    elif mutation == "x_to_space":
        setbox(work, box, " ")
    elif mutation == "space_to_dash":
        setbox(work, box, "-")
    elif mutation == "dash_to_space":
        setbox(work, box, " ")
    elif mutation == "two_lines":
        if states[target] == "x":
            setbox(work, box, " ")
        else:
            setbox(work, box, "x")
        work[box + 1] += " changed"
    elif mutation == "unknown_id":
        setbox(work, box, "x")
        task_id = "99.9"
    head_b = "\n".join(head).encode("utf-8")
    work_b = "\n".join(work).encode("utf-8")
    assert _p17_check(head_b, work_b, task_id) is expected, (mutation, states)
    # The allowed flip never survives a second edit or a different task id.
    if mutation == "flip":
        assert _p17_check(head_b, head_b, task_id) is False
        assert _p17_check(head_b, work_b, f"{other + 1}.1") is False