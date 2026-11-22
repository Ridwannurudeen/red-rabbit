"""Property tests of the Guard_Server (``guarddrill.mcpserver``).

Spec: wiring. The Guard instances of the properties of the design. Shared helpers sit at
the top of the file; each property follows with its own strategies and tests.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill import mcpserver as guard_mcp
from redrabbit.mcpserver.argcheck import _JSON_TYPES
from redrabbit.mcpserver.framework import Lifecycle
from redrabbit.mcpserver.jobs import JobTable

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

REQUEST_IDS = st.one_of(
    st.integers(min_value=-(2**31), max_value=2**31),
    st.text(min_size=1, max_size=12),
)


class RecordingJobs(JobTable):
    """A JobTable whose runner only records. It never starts a child process."""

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


def ready_guard_server(jobs: JobTable):
    """A Guard_Server in process whose lifecycle is past the handshake."""
    server = guard_mcp.build_guard_server(jobs, version="0.0.0")
    server.lifecycle = Lifecycle.READY
    return server


def call_tool(server, rid, tool: str, arguments) -> dict:
    """One ``tools/call`` through ``handle`` and ``run_call``; returns the response."""
    outcome = server.handle(
        {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
         "params": {"name": tool, "arguments": arguments}}
    )
    assert outcome.response is None and outcome.call is not None
    return server.run_call(outcome.call)


def tree_snapshot(base: Path) -> list:
    """Every path under ``base`` with its size (-1 for a folder), sorted."""
    rows = []
    for root, dirs, files in os.walk(base):
        for name in dirs + files:
            p = Path(root) / name
            rows.append((str(p.relative_to(base)), p.stat().st_size if p.is_file() else -1))
    return sorted(rows)


def assert_tool_error(response: dict, rid: object) -> None:
    """The answer is a ``tools/call`` result with ``isError`` true, never a Protocol_Error."""
    assert set(response) == {"jsonrpc", "id", "result"}
    assert response["id"] == rid and type(response["id"]) is type(rid)
    result = response["result"]
    assert set(result) == {"content", "isError"}
    assert result["isError"] is True
    assert len(result["content"]) == 1
    item = result["content"][0]
    assert item["type"] == "text" and isinstance(item["text"], str) and item["text"] != ""


# ---------------------------------------------------------------------------
# Property 1: A failed argument check is a Tool_Error and nothing else
# ---------------------------------------------------------------------------

_BAD_VALUES = [None, True, 1, 1.5, "x", [], {}, ["x"]]
_DRILL_PROPS = guard_mcp.GUARD_DRILL_PROPERTIES
_TYPED = sorted(n for n in _DRILL_PROPS if n != "confirm_credits")


@st.composite
def _faults(draw):
    """A (kind, tool, a, b) description of one failing call, built later against real folders."""
    kind = draw(st.sampled_from(
        ["notobject", "missing", "undeclared", "forbidden", "type", "path", "timeout",
         "wait", "rules", "credits", "existence", "out", "other"]
    ))
    if kind == "notobject":
        tool = draw(st.sampled_from(["guard_drill", "guard_drill_status", "guard_map"]))
        return (kind, tool, draw(st.sampled_from([None, [], "x", 5, True, ["project"]])), None)
    if kind == "missing":
        return (kind, "guard_drill", "project", None)
    if kind == "undeclared":
        name = draw(st.text(alphabet="abcdefgh_", min_size=1, max_size=8).filter(
            lambda n: n not in _DRILL_PROPS))
        return (kind, "guard_drill", name, draw(st.sampled_from(_BAD_VALUES)))
    if kind == "forbidden":
        return (kind, "guard_drill", draw(st.sampled_from(["kiro_cli", "command", "env", "shell"])),
                draw(st.sampled_from(_BAD_VALUES)))
    if kind == "type":
        name = draw(st.sampled_from(_TYPED))
        raw = draw(st.sampled_from(_BAD_VALUES).filter(
            lambda v, n=name: not _JSON_TYPES[_DRILL_PROPS[n]["type"]](v)))
        return (kind, "guard_drill", name, raw)
    if kind == "path":
        name = draw(st.sampled_from(["project", "out"]))
        return (kind, "guard_drill", name,
                draw(st.sampled_from(["", "a\x00b", "x" * 5000, "relative/dir"])))
    if kind == "timeout":
        return (kind, "guard_drill", "timeout", draw(st.one_of(
            st.sampled_from([0, 0.0, -1, -0.5, 3601, float("inf"), float("-inf"), float("nan")]),
            st.integers(max_value=-1), st.integers(min_value=3601, max_value=10**6))))
    if kind == "wait":
        return (kind, "guard_drill", "wait_seconds", draw(st.one_of(
            st.integers(max_value=-1), st.integers(min_value=121))))
    if kind == "rules":
        return (kind, "guard_drill", "rules", draw(st.sampled_from(
            [[""], ["a", "a"], [1], [None], ["ok", ""], [["x"]]])))
    if kind == "credits":
        return (kind, "guard_drill", "confirm_credits",
                draw(st.sampled_from(["yes", 1, 0, None, [], {}, "true"])))
    if kind == "existence":
        return (kind, "guard_drill", draw(st.sampled_from(["nofolder", "nogit"])), None)
    if kind == "out":
        return (kind, "guard_drill", draw(st.sampled_from(["inside", "nonempty", "file"])), None)
    other = draw(st.sampled_from([
        ("guard_drill_status", {}),
        ("guard_drill_status", {"job_id": 5}),
        ("guard_drill_status", {"job_id": "j", "wait_seconds": 999}),
        ("guard_drill_status", {"job_id": "j", "wait_seconds": True}),
        ("guard_drill_status", {"job_id": "j", "extra": 1}),
        ("guard_drill_status", {"job_id": "never-started"}),
        ("guard_map", {}),
        ("guard_map", {"record": "relative.json"}),
        ("guard_map", {"record": ""}),
        ("guard_map", {"record": "a\x00b"}),
        ("guard_map", {"record": "@missing"}),
        ("guard_map", {"record": "@folder"}),
        ("guard_map", {"record": 5}),
        ("guard_map", {"record": "@file", "extra": 1}),
    ]))
    return (kind, other[0], other[1], None)


def _make_folders(base: Path) -> None:
    (base / "project" / ".git").mkdir(parents=True)
    (base / "nogit").mkdir()
    (base / "full").mkdir()
    (base / "full" / "x.txt").write_text("x", encoding="utf-8")
    (base / "afile").write_text("x", encoding="utf-8")


def _build(base: Path, fault: tuple) -> tuple:
    """The (tool, arguments) of a fault, with real folders under ``base``."""
    kind, tool, a, b = fault
    if kind == "notobject":
        return tool, a
    if kind == "other":
        names = {"@missing": str(base / "missing.json"), "@folder": str(base / "full"),
                 "@file": str(base / "afile")}
        return tool, {k: names.get(v, v) if isinstance(v, str) else v for k, v in a.items()}
    args: dict = {"project": str(base / "project")}
    if kind == "missing":
        del args[a]
    elif kind in ("undeclared", "forbidden", "type", "path", "timeout", "wait", "rules",
                  "credits"):
        args[a] = b
    elif kind == "existence":
        args["project"] = str(base / ("nogit" if a == "nogit" else "nofolder"))
    elif kind == "out":
        args["out"] = {"inside": str(base / "project" / "o"),
                       "nonempty": str(base / "full"),
                       "file": str(base / "afile")}[a]
    return tool, args


# Feature: wiring, Property 1: A failed argument check is a Tool_Error and nothing else
# **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.8, 3.11, 3.12, 3.13, 6.3, 6.4**
@settings(max_examples=100, deadline=None)
@given(fault=_faults(), rid=REQUEST_IDS)
def test_p1_guard_failed_argument_check_is_a_tool_error_and_nothing_else(fault, rid) -> None:
    jobs = RecordingJobs()
    server = ready_guard_server(jobs)
    with tempfile.TemporaryDirectory(prefix="rr-gp1-") as made:
        base = Path(made)
        _make_folders(base)
        tool, args = _build(base, fault)
        before = tree_snapshot(base)
        response = call_tool(server, rid, tool, args)
        after = tree_snapshot(base)
    assert_tool_error(response, rid)
    assert jobs.started == []  # no child process of any kind
    assert jobs.events == []  # no Job registered, none launched
    assert jobs.live_children() == 0
    assert after == before  # no out folder and no file written
    assert server.lifecycle is Lifecycle.READY


# ---------------------------------------------------------------------------
# Property 2: kiro-cli is never started without confirm_credits true
# ---------------------------------------------------------------------------

import shutil
import sys


class _NoKiroJobs(JobTable):
    """A JobTable whose runner records the argument list and fails to start the child."""

    def __init__(self) -> None:
        self.started: list = []
        super().__init__(runner=self._record)

    def _record(self, argv):
        self.started.append(list(argv))
        raise OSError("recorded; the child is not started")


_P2_CREDITS = st.sampled_from(
    ["absent", True, False, "true", "True", 1, 0, None, [True], {"v": True}, 1.0]
)


# Feature: wiring, Property 2: kiro-cli is never started without confirm_credits true
# **Validates: Requirements 4.4, 6.2**
@settings(max_examples=10, deadline=None)
@given(credits=_P2_CREDITS, tool=st.sampled_from(["guard_drill", "guard_drill_status", "guard_map"]),
       rid=REQUEST_IDS)
def test_p2_guard_tools_never_start_kiro_cli(credits, tool, rid) -> None:
    here = Path(__file__).resolve().parents[3] / "skeleton" / "tests"
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    from _mcp_standins import kiro_standin_dir, path_with_only

    jobs = _NoKiroJobs()
    server = ready_guard_server(jobs)
    made = tempfile.mkdtemp(prefix="rr-gp2-")
    saved_path = os.environ.get("PATH")
    try:
        base = Path(made) / "work"
        (base / "project" / ".git").mkdir(parents=True)
        (base / "rec.json").parent.mkdir(exist_ok=True)
        marker = Path(made) / "kiro-marker.txt"
        bin_dir = kiro_standin_dir(Path(made) / "bin", marker)
        os.environ["PATH"] = path_with_only(bin_dir)
        found = shutil.which("kiro-cli")
        assert found is not None and Path(found).parent == bin_dir  # the only kiro-cli

        if tool == "guard_drill":
            args: dict = {"project": str(base / "project"), "out": str(Path(made) / "gout")}
        elif tool == "guard_drill_status":
            args = {"job_id": "never-started"}
        else:
            args = {"record": str(base / "missing.json")}
        if credits != "absent":
            args["confirm_credits"] = credits
        response = call_tool(server, rid, tool, args)
        assert response["id"] == rid and type(response["id"]) is type(rid)
        assert "result" in response
        assert not marker.exists()  # the Stand_In kiro-cli was never launched
    finally:
        if saved_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = saved_path
        shutil.rmtree(made, ignore_errors=True)
    for argv in jobs.started:  # any child is the guarddrill drill, never kiro-cli
        assert argv[:3] == [sys.executable, "-m", "guarddrill"]
        assert not any("kiro" in part.lower() for part in argv[3:])
    assert jobs.live_children() == 0


# ---------------------------------------------------------------------------
# Property 8: `out` inside the Repo is always refused (guard_drill)
# ---------------------------------------------------------------------------

import subprocess

import pytest


def _p8_host_allows_symlinks() -> bool:
    base = tempfile.mkdtemp(prefix="rr-gp8-probe-")
    try:
        target = Path(base) / "t"
        target.mkdir()
        try:
            os.symlink(str(target), str(Path(base) / "l"), target_is_directory=True)
        except (OSError, NotImplementedError, AttributeError):
            return False
        return True
    finally:
        shutil.rmtree(base, ignore_errors=True)


_P8_SYMLINKS = _p8_host_allows_symlinks()
_p8_segment = st.text(alphabet="abcdefgh", min_size=1, max_size=4)


@st.composite
def _p8_out_plans(draw):
    """(kind, names, dots, trailing): an `out` that is the project or below it."""
    kinds = ["root", "nested", "git", "dots"] + (["link"] if _P8_SYMLINKS else [])
    kind = draw(st.sampled_from(kinds))
    names = draw(st.lists(_p8_segment, min_size=0, max_size=3))
    dots = draw(st.integers(min_value=0, max_value=len(names)))
    trailing = draw(st.booleans())
    return kind, names, dots, trailing


def _p8_tree(base: Path) -> list:
    rows = []
    for root, dirs, files in os.walk(base):
        for name in dirs + files:
            p = Path(root) / name
            rows.append((str(p.relative_to(base)), p.is_symlink(), p.is_dir()))
    return sorted(rows)


# Feature: wiring, Property 8: out inside the Repo is always refused
# **Validates: Requirements 3.5, 6.5**
@settings(max_examples=10, deadline=None)
@given(plan=_p8_out_plans(), rid=REQUEST_IDS)
def test_p8_guard_drill_refuses_out_inside_the_project(plan, rid) -> None:
    kind, names, dots, trailing = plan
    made = tempfile.mkdtemp(prefix="rr-gp8-")
    try:
        base = Path(made)
        project = base / "project"
        project.mkdir()
        subprocess.run(
            ["git", "init", "-q", str(project)],
            check=True, capture_output=True, encoding="utf-8", errors="replace",
        )
        sep = os.sep
        if kind == "link":
            inner = project.joinpath(*names)
            inner.mkdir(parents=True, exist_ok=True)
            link = base / "elsewhere-link"
            os.symlink(str(inner), str(link), target_is_directory=True)
            out = str(link)
        else:
            if kind == "root":
                parts: list[str] = []
            elif kind == "git":
                parts = [".git"] + names
            elif kind == "dots":
                parts = list(names) + [".."] * dots + ["."]
            else:
                parts = list(names)
            out = str(project)
            if parts:
                out += sep + sep.join(parts)
        if trailing:
            out += sep
        before = _p8_tree(base)

        jobs = RecordingJobs()
        server = ready_guard_server(jobs)
        response = call_tool(server, rid, "guard_drill", {"project": str(project), "out": out})
        after = _p8_tree(base)
    finally:
        shutil.rmtree(made, ignore_errors=True)

    assert_tool_error(response, rid)
    text = response["result"]["content"][0]["text"]
    assert str(project) in text or repr(str(project))[1:-1] in text, text
    assert jobs.started == [] and jobs.events == []  # no child, no Job
    assert after == before  # no file or folder created


# ---------------------------------------------------------------------------
# Property 10: The summary comes from the stored record (Guard instance)
# ---------------------------------------------------------------------------

import dataclasses
import json
from collections import Counter

from guarddrill.guardmap import render_map
from guarddrill.mcpserver import _finish_guard_drill
from guarddrill.record import encode_record, load_record
from redrabbit.mcpserver.jobs import DONE, JobInfo
from redrabbit.mcpserver.summary import guard_summary

from test_prop_record_roundtrip import guard_records


@st.composite
def _p10_records(draw):
    """A Guard_Record whose entries name a stored rule for some and a stray rule for others."""
    rec = draw(guard_records())
    rule_ids = [r.rule_id for r in rec.discovery.rules]
    entries = []
    for e in rec.rabbits:
        if rule_ids and draw(st.booleans()):
            e = dataclasses.replace(e, rule_id=draw(st.sampled_from(rule_ids)))
        entries.append(e)
    return dataclasses.replace(rec, rabbits=tuple(entries))


# Feature: wiring, Property 10: The summary comes from the stored record
# **Validates: Requirements 6.6, 6.7, 6.9**
@settings(max_examples=100, deadline=None)
@given(rec=_p10_records(), rid=REQUEST_IDS)
def test_p10_guard_summary_and_map_come_from_the_stored_record(rec, rid) -> None:
    with tempfile.TemporaryDirectory(prefix="rr-gp10-") as made:
        base = Path(made)
        path = base / "guard-record.json"
        path.write_text(encode_record(rec), encoding="utf-8", newline="")
        stored = load_record(path)

        layers = {}
        for rule in stored.discovery.rules:
            layers[rule.rule_id] = rule.layer

        # The summary builder: verdicts, layers and counts equal the stored record.
        summary = guard_summary(stored)
        assert summary["rabbits"] == len(stored.rabbits)
        assert summary["rules"] == len(layers)
        assert summary["answers"] == len(stored.engine.answers)
        assert summary["verdict_counts"] == dict(Counter(e.cli for e in stored.rabbits))
        assert len(summary["entries"]) == len(stored.rabbits)
        for got, want in zip(summary["entries"], stored.rabbits):
            assert got["rabbit_id"] == want.rabbit_id
            assert got["case_id"] == want.case_id
            assert got["rule_id"] == want.rule_id
            assert got["cli"] == want.cli and got["ide"] == want.ide
            assert got["reason"] == want.reason
            assert got["layer"] == layers.get(want.rule_id)

        # The Job answer: a layer appears only for a rule whose stored result has one.
        info = JobInfo(job_id="j", kind="guard_drill", out=str(base),
                       record_path=str(path))
        answer = _finish_guard_drill(info, 0, "")
        assert answer.state == DONE and answer.is_error is False
        doc = json.loads(answer.text)
        shown = doc["summary"]["entries"]
        assert len(shown) == len(stored.rabbits)
        for got, want in zip(shown, stored.rabbits):
            assert got["cli"] == want.cli and got["ide"] == want.ide
            if want.rule_id in layers:
                assert got["layer"] == layers[want.rule_id]
            else:
                assert "layer" not in got
        assert doc["summary"]["verdict_counts"] == summary["verdict_counts"]

        # guard_map: the text map of the stored record, no file written, no child.
        jobs = RecordingJobs()
        server = ready_guard_server(jobs)
        before = tree_snapshot(base)
        response = call_tool(server, rid, "guard_map", {"record": str(path)})
        after = tree_snapshot(base)

    assert response["id"] == rid and type(response["id"]) is type(rid)
    result = response["result"]
    assert result["isError"] is False
    assert result["content"][0]["text"] == render_map(stored)
    assert after == before
    assert jobs.started == [] and jobs.events == []
    assert jobs.live_children() == 0


# ---------------------------------------------------------------------------
# Property 14: Tool sets are disjoint and complete per server
# ---------------------------------------------------------------------------

import importlib.util

from redrabbit.mcpserver.linetools import build_line_server

_P14_LINE = {"drill", "drill_status", "task_promises", "map"}
_P14_GUARD = {"guard_drill", "guard_drill_status", "guard_map"}


_P14_PLANTOOL = importlib.util.find_spec("redrabbit.mcpserver.plantool") is not None
# The planter-present case needs the `plant` ToolSpec module (task 5.6); until it exists
# the generator leaves that case out, and it joins the run once the module is there.


def _p14_server(which: str):
    if which == "guard":
        server = guard_mcp.build_guard_server(JobTable(), version="0.0.0")
        expected, other = set(_P14_GUARD), _P14_LINE | {"plant"}
    else:
        planter = which == "line_planter"
        server = build_line_server(JobTable(), find_planter=lambda: planter, version="0.0.0")
        expected = set(_P14_LINE) | ({"plant"} if planter else set())
        other = set(_P14_GUARD) | ({"plant"} if not planter else set())
    server.lifecycle = Lifecycle.READY  # past the handshake
    return server, expected, other


# Feature: wiring, Property 14: Tool sets are disjoint and complete per server
# **Validates: Requirements 1.4, 3.13, 5.1, 5.2, 6.1, 8.4, 11.6**
@settings(max_examples=100, deadline=None)
@given(which=st.sampled_from(
    ["line_no_planter", "guard"] + (["line_planter"] if _P14_PLANTOOL else [])), rid=REQUEST_IDS)
def test_p14_tool_sets_are_disjoint_and_complete_per_server(which, rid) -> None:
    server, expected, other = _p14_server(which)
    out = server.handle({"jsonrpc": "2.0", "id": rid, "method": "tools/list"})
    assert out.call is None and out.response is not None
    assert out.response["id"] == rid and type(out.response["id"]) is type(rid)
    names = [t["name"] for t in out.response["result"]["tools"]]
    assert len(names) == len(set(names))
    assert set(names) == expected
    assert not (set(names) & other)
    assert ("plant" in names) == (which == "line_planter")
    if which == "guard":
        assert not (set(names) & (_P14_LINE | {"plant"}))
    else:
        assert not (set(names) & _P14_GUARD)

    # Calling a tool of the other server (or an absent plant) is -32602 and runs nothing.
    for foreign in sorted(other):
        out = server.handle(
            {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
             "params": {"name": foreign, "arguments": {}}}
        )
        assert out.call is None
        assert out.response["id"] == rid
        assert out.response["error"]["code"] == -32602


# ===========================================================================
# Example tests of the Guard_Server (task 3.7)
# ===========================================================================
# Every session below starts with the handshake. Server processes get PYTHONPATH so that
# `guarddrill` and `redrabbit` import from the checkout, and the existing venv interpreter.

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SKELETON = _REPO_ROOT / "skeleton"
_GUARD_APP = _REPO_ROOT / "apps" / "guarddrill"
_SKELETON_TESTS = _SKELETON / "tests"
if str(_SKELETON_TESTS) not in sys.path:
    sys.path.insert(0, str(_SKELETON_TESTS))

from _mcp_client import McpClient  # noqa: E402
from _mcp_standins import kiro_standin_dir, path_with_only, write_slow_child  # noqa: E402
from hypothesis import find  # noqa: E402

import _support  # noqa: E402
from guarddrill import isolation  # noqa: E402
from redrabbit.mcpserver.jobs import ChildRun  # noqa: E402
from redrabbit.mcpserver.probe import run_probe  # noqa: E402

_GUARD_TOOLS = {"guard_drill", "guard_drill_status", "guard_map"}
_LINE_TOOLS = {"drill", "drill_status", "task_promises", "map", "plant"}
_SERVER_ARGV = [sys.executable, "-m", "guarddrill.mcpserver"]
_HOOK_RULE_ID = ".kiro/hooks/guard.json#guard"


def _server_env(path: str | None = None) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(_SKELETON), str(_GUARD_APP)])
    if path is not None:
        env["PATH"] = path
    return env


@pytest.fixture
def session():
    """A started Guard_Server process, past the handshake. Closed after the test."""
    made = []

    def start(path: str | None = None) -> McpClient:
        client = McpClient(_SERVER_ARGV, env=_server_env(path), cwd=_REPO_ROOT)
        made.append(client)
        answer = client.handshake()
        assert answer["result"]["serverInfo"]["name"] == "guarddrill"
        return client

    yield start
    for client in made:
        client.close()


def _call(client: McpClient, tool: str, arguments, timeout: float = 60.0) -> dict:
    rid = client.request("tools/call", {"name": tool, "arguments": arguments})
    answer = client.read_json(timeout)
    assert answer["id"] == rid
    return answer


def _text(answer: dict) -> str:
    return answer["result"]["content"][0]["text"]


@pytest.fixture
def work():
    folder = _support.make_tempdir("rrgd-mcp-")
    yield folder
    _support.remove_tempdir(folder)


def test_tools_list_holds_exactly_the_three_guard_tools(session) -> None:
    client = session()
    rid = client.request("tools/list")
    answer = client.read_json()
    assert answer["id"] == rid
    names = [t["name"] for t in answer["result"]["tools"]]
    assert sorted(names) == sorted(_GUARD_TOOLS) and len(names) == 3
    assert not (set(names) & _LINE_TOOLS)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("guard_drill", {}),
        ("guard_drill", {"project": "relative/folder"}),
        ("guard_drill_status", {}),
        ("guard_drill_status", {"job_id": "never-started"}),
        ("guard_map", {}),
        ("guard_map", {"record": "relative.json"}),
    ],
)
def test_an_invalid_argument_gives_a_tool_error_for_every_tool(session, tool, arguments) -> None:
    client = session()
    answer = _call(client, tool, arguments)
    assert "error" not in answer
    assert answer["result"]["isError"] is True
    assert _text(answer) != ""


def test_guard_map_renders_a_valid_record_and_refuses_an_invalid_one(session, work) -> None:
    rec = find(guard_records(), lambda r: True)
    good = work / "guard-record.json"
    good.write_text(encode_record(rec), encoding="utf-8", newline="")
    bad = work / "bad-record.json"
    bad.write_text("{not json", encoding="utf-8", newline="")
    client = session()

    ok = _call(client, "guard_map", {"record": str(good)})
    assert ok["result"]["isError"] is False
    assert _text(ok) == render_map(load_record(good))

    broken = _call(client, "guard_map", {"record": str(bad)})
    assert broken["result"]["isError"] is True
    assert "bad-record.json" in _text(broken)


def test_handshake_probe_lists_exactly_the_guard_tools(monkeypatch) -> None:
    monkeypatch.setenv("PYTHONPATH", _server_env()["PYTHONPATH"])
    result = run_probe(_SERVER_ARGV)
    assert result.ok, result.problems
    assert set(result.tool_names) == _GUARD_TOOLS and len(result.tool_names) == 3
    assert not (set(result.tool_names) & _LINE_TOOLS)


def _host_isolation_state():
    platform = isolation.current_platform()
    backend = isolation.select_backend(platform, shutil.which)
    state = isolation.run_self_test(backend, platform)
    ok = state.self_test == isolation.SELF_TEST_PASSED and isolation.engine_has_prefix()
    return ok, state


def _hook_project(work: Path) -> Path:
    project = _support.make_git_repo(work, install_containment=True)
    script = _support.write_standin(project / "standins", "exit", 2)
    _support.write_hook_file(
        project, "guard.json",
        _support.hook_json("guard", _support.standin_command(script), matcher="fs_write"),
    )
    return project


def _verdicts(record) -> list:
    return [(e.case_id, e.rule_id, e.cli, e.ide) for e in record.rabbits]


def test_guard_drill_matches_the_command_line_and_never_starts_kiro_cli(session, work) -> None:
    ok, state = _host_isolation_state()
    if not ok:
        pytest.skip(f"no passing isolation backend on this host (self test: {state.self_test})")
    project = _hook_project(work)

    cli_out = work / "cli-out"
    proc = subprocess.run(
        [sys.executable, "-m", "guarddrill", "drill", "--project", str(project),
         "--out", str(cli_out), "--timeout", "30", "--rule", _HOOK_RULE_ID],
        env=_server_env(), cwd=str(_REPO_ROOT), shell=False, capture_output=True,
        encoding="utf-8", errors="replace", timeout=600,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    expected = _verdicts(load_record(cli_out / "guard-drill-record.json"))
    assert expected

    bin_dir = kiro_standin_dir(work / "bin", work / "kiro-marker.txt")
    client = session(str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    mcp_out = work / "mcp-out"
    answer = _call(client, "guard_drill", {
        "project": str(project), "out": str(mcp_out), "timeout": 30,
        "rules": [_HOOK_RULE_ID], "wait_seconds": 20,
    })
    doc = json.loads(_text(answer))
    for _ in range(20):
        if doc["state"] != "running":
            break
        doc = json.loads(_text(_call(client, "guard_drill_status",
                                     {"job_id": doc["job_id"], "wait_seconds": 20})))
    assert doc["state"] == "done", doc
    assert doc["record_written"] is True and doc["metadata_only_allowance"] is None
    assert _verdicts(load_record(Path(doc["record"]))) == expected
    assert not (work / "kiro-marker.txt").exists()


def test_no_guard_call_launches_kiro_cli(session, work) -> None:
    marker = work / "kiro-marker.txt"
    bin_dir = kiro_standin_dir(work / "bin", marker)
    client = session(path_with_only(bin_dir))
    (work / "project" / ".git").mkdir(parents=True)
    first = _call(client, "guard_drill", {
        "project": str(work / "project"), "out": str(work / "out"),
        "confirm_credits": True, "wait_seconds": 20,
    })
    assert "error" not in first
    doc = json.loads(_text(first))
    for _ in range(20):
        if doc["state"] != "running":
            break
        doc = json.loads(_text(_call(client, "guard_drill_status",
                                     {"job_id": doc["job_id"], "wait_seconds": 20})))
    _call(client, "guard_drill_status", {"job_id": "never-started"})
    _call(client, "guard_map", {"record": str(work / "missing.json")})
    assert not marker.exists()


def test_a_second_start_is_refused_and_the_running_answer_holds_its_paths(work) -> None:
    heartbeat = work / "heartbeat.txt"
    slow = write_slow_child(work / "slow", heartbeat, seconds=60.0)
    jobs = JobTable(runner=lambda argv: ChildRun(slow))
    server = ready_guard_server(jobs)
    (work / "project" / ".git").mkdir(parents=True)
    out = work / "out"

    def call_job_tool(rid, tool, arguments):
        # Like `serve`: a tool that starts a Job takes a call ticket before it runs.
        outcome = server.handle(
            {"jsonrpc": "2.0", "id": rid, "method": "tools/call",
             "params": {"name": tool, "arguments": arguments}}
        )
        call = dataclasses.replace(outcome.call, ticket=jobs.issue_ticket())
        return server.run_call(call)

    try:
        running = call_job_tool(1, "guard_drill", {
            "project": str(work / "project"), "out": str(out), "wait_seconds": 0,
        })
        assert running["result"]["isError"] is False
        doc = json.loads(running["result"]["content"][0]["text"])
        assert doc["state"] == "running"
        assert doc["out"] == str(out)
        assert doc["record"] == str(out / "guard-drill-record.json")
        assert doc["record_written"] is False
        assert doc["metadata_only_allowance"] is None

        second = call_job_tool(2, "guard_drill", {
            "project": str(work / "project"), "out": str(work / "out2"), "wait_seconds": 0,
        })
        assert_tool_error(second, 2)
        assert doc["job_id"] in second["result"]["content"][0]["text"]
        assert not (work / "out2").exists()

        status = call_tool(server, 3, "guard_drill_status",
                           {"job_id": doc["job_id"], "wait_seconds": 0})
        again = json.loads(status["result"]["content"][0]["text"])
        assert again["state"] == "running"
        assert {"out", "record", "record_written"} <= set(again)
    finally:
        jobs.stop_all(grace=5)
