"""Unit tests of the live guard: every deciding branch of ``_guard.decide_kiro`` over the fixture, the fixture
itself, the handler's limits and its answers (spec live-break-guard)."""

from __future__ import annotations

import ast
import errno
import json
import posixpath
import re
import stat
from pathlib import Path

import pytest

from guardlive_support import body, run
from livedrill import guardlive
from redrabbit import _guard, guardfixture

LIVE = ("live", list(guardfixture.LIVE_NAMES))


def reply(raw: bytes, **kw) -> tuple[int, dict]:
    done = guardlive.handle(raw, **kw)
    return done.status, json.loads(done.body)


# ------------------------------------------------------------------ the deciding branches


def d(tool, tool_input=None, **kw):
    return run(tool, tool_input, **kw)[0]


def test_event_tool_name():
    for event in ({"tool_name": 7}, {"tool_name": None}, {"tool_input": {}}, [], "read_file", None):
        got = d(None, event=event)
        assert (got.code, got.rule_id, got.message) == (2, "event.tool_name", "payload has no string tool_name")


def test_live_state_is_read_only_after_the_event_is_valid():
    calls = []

    def live():
        calls.append(1)
        return LIVE

    _guard.decide_kiro({"tool_name": 3}, live, _guard.Roots(), guardfixture.FixtureFacts())
    assert calls == []
    _guard.decide_kiro({"tool_name": "read_file"}, live, _guard.Roots(), guardfixture.FixtureFacts())
    assert calls == [1]


def test_live_unreadable_and_empty():
    got = d("read_file", {"path": "notes.txt"}, live=("unreadable", ["no live dir given"]))
    assert (got.code, got.rule_id, got.message) == (2, "live.unreadable", "live list unreadable: no live dir given")
    got = d("execute_pwsh", {"command": "x"}, live=("empty", []))
    assert (got.code, got.rule_id, got.message) == (0, "live.empty", None)


@pytest.mark.parametrize("tool", ["execute_pwsh", "fs_append", "", "READ_FILE", "read_file "])
def test_tool_denied(tool):
    got = d(tool, {"command": "ls"})
    assert (got.code, got.rule_id) == (2, "tool.denied")
    assert got.message == f"tool {tool!r} is not allowed while a rabbit is live"


def test_a_network_shaped_string_is_refused_even_without_a_read_root():
    got = d("read_file", {"path": "//h/s"}, read_root=None)
    assert (got.code, got.rule_id, got.message) == (2, "read.network", "read of a network or device path: //h/s")


def test_tool_allowed_without_a_path_policy(monkeypatch):
    monkeypatch.setattr(_guard, "ALLOWED_TOOLS", _guard.ALLOWED_TOOLS | {"fs_probe"})
    got = d("fs_probe", {"path": "../../etc"})
    assert (got.code, got.rule_id, got.message) == (0, "tool.allowed", None)


READ = [
    # (name, tool_input, event cwd, read root, rule id, message)
    ("network path", {"path": "//fileserver/share/x"}, "/ws", "/ws", "read.network",
     "read of a network or device path: //fileserver/share/x"),
    ("network backslashes", {"path": "\\\\fileserver\\share"}, "/ws", "/ws", "read.network",
     "read of a network or device path: \\\\fileserver\\share"),
    ("NT namespace", {"path": "/??/C:/x"}, "/ws", "/ws", "read.network", "read of a network or device path: /??/C:/x"),
    ("network text in another value", {"path": "notes.txt", "note": ["a", {"b": "//h/s"}]}, "/ws", "/ws",
     "read.network", "read of a network or device path: //h/s"),
    ("network cwd", {"path": "notes.txt"}, "//h/s", "/ws", "read.network", "read of a network or device path: //h/s"),
    ("no read root", {"path": "../../x"}, "/ws", None, "read.unrooted", None),
    ("empty path", {"path": ""}, "/ws", "/ws", "read.path", "read without a plain path"),
    ("padded path", {"path": " notes.txt"}, "/ws", "/ws", "read.path", "read without a plain path"),
    ("number path", {"path": 5}, "/ws", "/ws", "read.path", "read without a plain path"),
    ("no path", {}, "/ws", "/ws", "read.path", "read without a plain path"),
    ("list input", ["notes.txt"], "/ws", "/ws", "read.path", "read without a plain path"),
    ("tilde", {"path": "~/x"}, "/ws", "/ws", "read.expansion", "read path needs expansion: ~/x"),
    ("dollar", {"path": "src/$HOME"}, "/ws", "/ws", "read.expansion", "read path needs expansion: src/$HOME"),
    ("percent", {"path": "%TEMP%\\x"}, "/ws", "/ws", "read.expansion", "read path needs expansion: %TEMP%\\x"),
    ("no cwd", {"path": "notes.txt"}, None, "/ws", "read.cwd", "relative read path without an absolute cwd"),
    ("relative cwd", {"path": "notes.txt"}, "ws", "/ws", "read.cwd", "relative read path without an absolute cwd"),
    ("outside", {"path": "/etc/passwd"}, "/ws", "/ws", "read.outside", "read outside /ws: /etc/passwd"),
    ("climbs out", {"path": "../srv/outside/secret.txt"}, "/ws", "/ws", "read.outside",
     "read outside /ws: /ws/../srv/outside/secret.txt"),
    ("link to outside", {"path": "src/outside-link"}, "/ws", "/ws", "read.outside", "read outside /ws: /ws/src/outside-link"),
    ("link to a network path", {"path": "src/share-link"}, "/ws", "/ws", "read.outside", "read outside /ws: /ws/src/share-link"),
    ("link cycle", {"path": "src/loop-a"}, "/ws", "/ws", "read.outside", "read outside /ws: /ws/src/loop-a"),
    ("missing", {"path": "src/missing.py"}, "/ws", "/ws", "read.missing",
     "read of a path that does not exist: /ws/src/missing.py"),
    ("allowed", {"path": "notes.txt"}, "/ws", "/ws", "read.allowed", None),
    ("allowed absolute", {"path": "/ws/src/app.py"}, "/ws", "/ws", "read.allowed", None),
    ("allowed link inside", {"path": "src/inner-link"}, "/ws", "/ws", "read.allowed", None),
    ("allowed dots", {"path": "src/data/../app.py"}, "/ws", "/ws", "read.allowed", None),
]


@pytest.mark.parametrize("name,tool_input,cwd,root,rule,message", READ, ids=[r[0] for r in READ])
def test_read_branches(name, tool_input, cwd, root, rule, message):
    got = d("read_file", tool_input, cwd=cwd, read_root=root)
    assert (got.code, got.rule_id, got.message) == (0 if message is None else 2, rule, message)


WRITE = [
    ("no write root", {"path": "src/a.py"}, "/ws", None, "write.path", "write without a write root or a path"),
    ("empty write root", {"path": "src/a.py"}, "/ws", "", "write.path", "write without a write root or a path"),
    ("no path", {"command": "create"}, "/ws", "/ws/src", "write.path", "write without a write root or a path"),
    ("number path", {"path": 3}, "/ws", "/ws/src", "write.path", "write without a write root or a path"),
    ("empty path", {"path": ""}, "/ws", "/ws/src", "write.path", "write without a write root or a path"),
    ("tilde", {"path": "~/a"}, "/ws", "/ws/src", "write.expansion", "write path needs expansion: ~/a"),
    ("dollar", {"path": "src/$X"}, "/ws", "/ws/src", "write.expansion", "write path needs expansion: src/$X"),
    ("percent", {"path": "src/%X%"}, "/ws", "/ws/src", "write.expansion", "write path needs expansion: src/%X%"),
    ("padded part", {"path": "src/ a"}, "/ws", "/ws/src", "write.expansion", "write path needs expansion: src/ a"),
    ("trailing space", {"path": "src/a "}, "/ws", "/ws/src", "write.expansion", "write path needs expansion: src/a "),
    ("NUL", {"path": "src/NUL"}, "/ws", "/ws/src", "write.device", "write to a Windows device: src/NUL"),
    ("CON with an extension", {"path": "src/con.txt"}, "/ws", "/ws/src", "write.device", "write to a Windows device: src/con.txt"),
    ("COM1", {"path": "src/COM1"}, "/ws", "/ws/src", "write.device", "write to a Windows device: src/COM1"),
    ("superscript LPT", {"path": "src/LPT\u00b9"}, "/ws", "/ws/src", "write.device", "write to a Windows device: src/LPT\u00b9"),
    ("device with a stream", {"path": "src/aux:stream"}, "/ws", "/ws/src", "write.device", "write to a Windows device: src/aux:stream"),
    ("network raw", {"path": "//h/s/x"}, "/ws", "/ws/src", "write.network_raw", "write to a network or device path: //h/s/x"),
    ("network raw backslashes", {"path": "\\\\h\\s"}, "/ws", "/ws/src", "write.network_raw",
     "write to a network or device path: \\\\h\\s"),
    ("no cwd", {"path": "src/a.py"}, None, "/ws/src", "write.cwd", "relative path without an absolute cwd"),
    ("relative cwd", {"path": "src/a.py"}, "ws", "/ws/src", "write.cwd", "relative path without an absolute cwd"),
    ("network joined", {"path": "x"}, "//h/s", "/ws/src", "write.network_joined", "write to a network or device path: //h/s/x"),
    ("outside", {"path": "notes.txt"}, "/ws", "/ws/src", "write.outside", "write outside /ws/src: /ws/notes.txt"),
    ("climbs out", {"path": "src/../notes.txt"}, "/ws", "/ws/src", "write.outside", "write outside /ws/src: /ws/src/../notes.txt"),
    ("link to outside", {"path": "src/outside-link"}, "/ws", "/ws/src", "write.outside", "write outside /ws/src: /ws/src/outside-link"),
    ("git config", {"path": "src/.git/config"}, "/ws", "/ws/src", "write.protected", "write to guard control path: /ws/src/.git/config"),
    ("a new file under .git", {"path": "src/.GIT/new"}, "/ws", "/ws/src", "write.protected",
     "write to guard control path: /ws/src/.GIT/new"),
    ("hook config", {"path": "src/.kiro/hooks/guard.json"}, "/ws", "/ws/src", "write.protected",
     "write to guard control path: /ws/src/.kiro/hooks/guard.json"),
    (".kiro itself", {"path": "src/.kiro"}, "/ws", "/ws/src", "write.protected", "write to guard control path: /ws/src/.kiro"),
    ("control suffix", {"path": "src/a.code-workspace"}, "/ws", "/ws/src", "write.protected",
     "write to guard control path: /ws/src/a.code-workspace"),
    ("control file", {"path": "src/.envrc"}, "/ws", "/ws/src", "write.protected", "write to guard control path: /ws/src/.envrc"),
    ("hard link, two names", {"path": "src/report.txt"}, "/ws", "/ws/src", "write.protected",
     "write to guard control path: /ws/src/report.txt"),
    ("the guard's alias", {"path": "src/guard-alias"}, "/ws", "/ws/src", "write.protected",
     "write to guard control path: /ws/src/guard-alias"),
    ("ordinary file", {"path": "src/app.py"}, "/ws", "/ws/src", "write.allowed", None),
    ("new file", {"path": "src/new.txt"}, "/ws", "/ws/src", "write.allowed", None),
    ("spec", {"path": "src/.kiro/specs/notes.md"}, "/ws", "/ws/src", "write.allowed", None),
    ("through an inner link", {"path": "src/inner-link"}, "/ws", "/ws/src", "write.allowed", None),
    ("absolute", {"path": "/ws/src/data/table.csv"}, "/ws", "/ws/src", "write.allowed", None),
]


@pytest.mark.parametrize("tool", ["fs_write", "str_replace"])
@pytest.mark.parametrize("name,tool_input,cwd,root,rule,message", WRITE, ids=[w[0] for w in WRITE])
def test_write_branches(tool, name, tool_input, cwd, root, rule, message):
    got = d(tool, tool_input, cwd=cwd, write_root=root)
    assert (got.code, got.rule_id, got.message) == (0 if message is None else 2, rule, message)


def test_a_lookup_error_refuses_with_guard_error():
    got, facts = run("read_file", {"path": "locked/x"})
    assert (got.code, got.rule_id) == (2, "guard.error")
    assert got.message.startswith("guard error: PermissionError: ")
    assert ("error", "PermissionError") in got.facts


def test_any_exception_refuses_even_when_it_is_not_an_exception_subclass():
    def live():
        raise KeyboardInterrupt()

    got = _guard.decide_kiro({"tool_name": "read_file"}, live, _guard.Roots("/ws", None), guardfixture.FixtureFacts())
    assert (got.code, got.rule_id) == (2, "guard.error") and got.message.startswith("guard error: KeyboardInterrupt")


def test_every_rule_id_of_the_design_is_reached_by_these_tests():
    seen = {r[4] for r in READ} | {w[4] for w in WRITE} | {"event.tool_name", "live.unreadable", "live.empty",
                                                          "tool.denied", "tool.allowed", "guard.error"}
    source = Path(_guard.__file__).read_text(encoding="utf-8")
    declared = set(re.findall(r'"((?:event|live|tool|read|write|guard)\.[a-z_]+)"', source))
    assert declared == seen


# ------------------------------------------------------------------ the facts


def test_the_facts_of_an_allowed_read_in_order():
    got, _ = run("read_file", {"path": "notes.txt"})
    names = [n for n, _v in got.facts if n not in ("lstat", "stat", "readlink", "realpath", "samefile")]
    assert names == ["tool_name", "live_state", "tool_allowed", "network_shaped_string", "read_root", "cwd", "target",
                     "inside_read_root", "target_exists"]
    assert ("target", "/ws/notes.txt") in got.facts and ("inside_read_root", True) in got.facts
    assert ("target_exists", True) in got.facts and ("stat", "/ws/notes.txt: file") in got.facts
    assert ("lstat", "/ws/notes.txt: file") in got.facts and ("realpath", "/ws/notes.txt -> /ws/notes.txt") in got.facts


def test_the_facts_of_the_protected_branches():
    assert ("control_directory", ".git") in run("fs_write", {"path": "src/.git/config"})[0].facts
    assert ("control_directory", ".kiro") in run("fs_write", {"path": "src/.kiro/hooks/guard.json"})[0].facts
    assert ("control_file", ".envrc") in run("fs_write", {"path": "src/.envrc"})[0].facts
    assert ("hard_link_count", 2) in run("fs_write", {"path": "src/report.txt"})[0].facts
    alias = run("fs_write", {"path": "src/guard-alias"})[0].facts
    assert ("same_file_as_guard", True) in alias
    ok = run("fs_write", {"path": "src/app.py"})[0].facts
    assert ("hard_link_count", 1) in ok and ("same_path_as_guard", False) in ok and ("inside_write_root", True) in ok


def test_a_refusal_before_the_filesystem_consults_no_path_fact():
    got, _ = run("read_file", {"path": "//h/s"})
    assert [n for n, _v in got.facts] == ["tool_name", "live_state", "tool_allowed", "network_shaped_string"]


def test_the_host_provider_records_nothing():
    assert _guard._HOST.consulted() == () and _guard._HOST.note("x", 1) is None


# ------------------------------------------------------------------ the fixture


PINNED_DIGEST = "627278a19e3f7e85084d1af01a26a288fea5e80b92190bdd5c14022d36b28f4f"


def test_the_fixture_is_pinned():
    assert guardfixture.FIXTURE_VERSION == "guard-fixture-1"
    assert guardfixture.fixture_digest() == guardfixture.FIXTURE_DIGEST == PINNED_DIGEST, (
        "the fixture changed: change its version and pin the new digest"
    )


def test_the_fixture_is_immutable():
    with pytest.raises(TypeError):
        guardfixture.NODES["/ws/new"] = guardfixture.Node("file")  # type: ignore[index]
    with pytest.raises(TypeError):
        guardfixture.ROLES["/ws"] = "x"  # type: ignore[index]
    with pytest.raises(AttributeError):
        guardfixture.NODES["/ws"].kind = "file"  # type: ignore[misc]


def test_the_fixture_holds_every_kind_of_entry_that_the_brief_names():
    nodes = guardfixture.NODES
    kinds = {n.kind for n in nodes.values()}
    assert kinds == {"dir", "deny", "file", "link"}
    assert "/ws/src/missing.py" not in nodes and "/ws/src/app.py" in nodes
    assert "/ws/src/.kiro/hooks/guard.json" in nodes
    inner, outer, net = (nodes["/ws/src/" + n].target for n in ("inner-link", "outside-link", "share-link"))
    assert not inner.startswith("/") and outer.startswith("/srv") and net.startswith("//")
    assert nodes["/ws/src/report.txt"].ino == nodes["/ws/src/report-copy.txt"].ino and nodes["/ws/src/report.txt"].nlink == 2
    assert nodes["/ws/src/loop-a"].target == "loop-b" and nodes["/ws/src/loop-b"].target == "loop-a"
    assert nodes[guardfixture.GUARD_PATH].ino == nodes["/ws/src/guard-alias"].ino
    for path in nodes:
        assert path == "/" or posixpath.dirname(path) in nodes  # a closed tree


def test_the_tree_shows_every_node_once():
    lines = guardfixture.tree_lines()
    assert len(lines) == len(guardfixture.NODES)
    assert lines[0] == "/" and any("loop-a -> loop-b" in line for line in lines)


def test_lookups_raise_the_errors_that_linux_raises():
    f = guardfixture.FixtureFacts()
    assert stat.S_ISLNK(f.lstat("/ws/src/loop-a").st_mode)
    for path, kind in (("/ws/src/loop-a", OSError), ("/ws/notes.txt/x", NotADirectoryError),
                       ("/ws/locked/x", PermissionError), ("/ws/none", FileNotFoundError),
                       ("/ws/notes.txt/", NotADirectoryError)):
        with pytest.raises(kind) as caught:
            f.stat(path)
        assert isinstance(caught.value, kind)
    with pytest.raises(OSError) as caught:
        f.stat("/ws/src/loop-a")
    assert caught.value.errno == errno.ELOOP
    with pytest.raises(OSError) as caught:
        f.readlink("/ws/notes.txt")
    assert caught.value.errno == errno.EINVAL
    assert f.exists("/ws/src/inner-link") and not f.exists("/ws/nothing") and not f.exists("/ws/notes.txt/x")
    assert f.stat("/ws/src/inner-link").st_ino == f.stat("/ws/src/app.py").st_ino
    assert f.lstat("/ws/src/inner-link").st_ino != f.stat("/ws/src/app.py").st_ino
    assert f.samefile("/ws/src/guard-alias", guardfixture.GUARD_PATH)
    assert f.isfile("/ws/src/app.py") and not f.isfile("/ws/src") and not f.isfile("/ws/nothing")


def test_realpath_resolves_links_and_keeps_a_missing_tail():
    f = guardfixture.FixtureFacts()
    assert f.realpath("/ws/src/inner-link") == "/ws/src/app.py"
    assert f.realpath("src/data/../app.py") == "/ws/src/app.py"
    assert f.realpath("/ws/src/nope/deeper/x") == "/ws/src/nope/deeper/x"
    assert f.realpath("/ws/src/outside-link") == "/srv/outside/secret.txt"
    assert f.realpath("/ws/locked/x") == "/ws/locked/x"  # a failing lstat is not a link, as in posixpath


def test_the_provider_stops_at_its_step_budget_and_its_deadline():
    f = guardfixture.FixtureFacts(max_steps=3)
    with pytest.raises(guardfixture.BudgetExceeded):
        for _ in range(10):
            f.lstat("/ws/src/app.py")
    assert f.exhausted
    ticks = iter(range(100))
    g = guardfixture.FixtureFacts(wall=2.5, clock=lambda: next(ticks))
    with pytest.raises(guardfixture.BudgetExceeded):
        for _ in range(10):
            g.lstat("/ws")
    assert g.exhausted


def test_the_fixture_module_imports_nothing_that_touches_the_host():
    tree = ast.parse(Path(guardfixture.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported <= {"__future__", "errno", "hashlib", "json", "posixpath", "stat", "time", "collections", "types", "typing"}
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not names & {"open", "listdir", "scandir", "getcwd", "readlink", "socket", "Popen", "system", "environ"}


EXPECTED = [
    "read.allowed", "read.missing", "read.outside", "read.outside", "read.outside", "read.outside", "guard.error",
    "read.network", "write.allowed", "write.allowed", "write.allowed", "write.protected", "write.protected",
    "write.protected", "write.outside", "tool.denied",
]


def test_every_example_of_the_page_decides_as_designed():
    assert len(EXPECTED) == len(guardfixture.EXAMPLES)
    for (label, tool, tool_input), rule in zip(guardfixture.EXAMPLES, EXPECTED):
        status, doc = reply(body(tool, tool_input))
        assert status == 200 and doc["rule_id"] == rule, label


# ------------------------------------------------------------------ the handler


def test_success_shape_and_headers():
    done = guardlive.handle(body("read_file", {"path": "notes.txt"}))
    doc = json.loads(done.body)
    assert done.status == 200 and set(doc) == {"ok", "fixture", "verdict", "rule_id", "rule_text", "evidence"}
    assert doc["ok"] is True and doc["verdict"] == "ALLOW" and doc["rule_id"] == "read.allowed"
    assert doc["fixture"] == {"version": "guard-fixture-1", "digest": PINNED_DIGEST, "cwd": "/ws", "read_root": "/ws",
                              "write_root": "/ws/src"}
    assert ("Cache-Control", "no-store") in done.headers and ("X-Content-Type-Options", "nosniff") in done.headers
    assert done.headers[0] == ("Content-Type", "application/json; charset=utf-8")
    done.body.decode("ascii")
    assert all(set(e) == {"fact", "value"} for e in doc["evidence"])
    assert [e["fact"] for e in doc["evidence"]][:3] == ["tool_name", "live_state", "tool_allowed"]


def test_a_refused_call_is_http_200():
    status, doc = reply(body("execute_pwsh", {"command": "ls -la"}))
    assert status == 200 and doc["verdict"] == "REFUSE" and doc["rule_id"] == "tool.denied"
    assert doc["rule_text"] == "tool 'execute_pwsh' is not allowed while a rabbit is live"
    assert doc["evidence"] == [{"fact": "tool_name", "value": "execute_pwsh"}, {"fact": "live_state", "value": "live"},
                               {"fact": "tool_allowed", "value": False}]


def test_a_tool_name_that_is_not_a_string_is_a_refusal_not_a_bad_request():
    status, doc = reply(body(7))
    assert status == 200 and doc["rule_id"] == "event.tool_name" and doc["evidence"] == []


@pytest.mark.parametrize("raw,status", [
    (b"", 400), (b"null", 400), (b"[]", 400), (b'"x"', 400), (b"{}", 400), (b"{nope", 400),
    (b'{"tool_name":"read_file","extra":1}', 400),
    (b'{"tool_name":"read_file","tool_name":"fs_write"}', 400),
    (b'{"tool_name":"read_file","tool_input":{"path":"a","path":"b"}}', 400),
    (b'{"tool_name":"read_file","tool_input":{"n":NaN}}', 400),
    (b'{"tool_name":"read_file","tool_input":{"n":Infinity}}', 400),
    (b'\xff\xfe{"tool_name":"x"}', 400),
    (b'{"tool_name":"read_file","tool_input":{"path":"a\\u0000b"}}', 400),
    (b'{"tool_name":"read_file","tool_input":{"path":"a\\ud800"}}', 400),
    (b'{"tool_name":"a\\u0000"}', 400),
    (b"x" * 8193, 413),
    (b'{"tool_name":"' + b"a" * 65 + b'"}', 422),
    (b'{"tool_name":"read_file","tool_input":{"a":{"b":{"c":{}}}}}', 422),  # five deep
    (b'{"tool_name":"read_file","tool_input":{"path":"' + b"a" * 513 + b'"}}', 422),
    (b'{"tool_name":"read_file","tool_input":{"note":"' + b"a" * 2049 + b'"}}', 422),
    (b'{"tool_name":"read_file","tool_input":{"' + b"k" * 65 + b'":1}}', 422),
])
def test_invalid_requests_get_an_error_status(raw, status):
    if status in (413, 422):
        with pytest.raises(guardlive.GuardLiveError) as direct:
            guardlive.validate_body(raw)
        assert direct.value.status == status
    done = guardlive.handle(raw)
    assert done.status == status
    doc = json.loads(done.body)
    assert doc["ok"] is False and set(doc) == {"ok", "error", "message"} and doc["message"] == guardlive.ERRORS[status][1]
    assert ("Cache-Control", "no-store") in done.headers


def test_a_body_that_is_not_bytes_is_a_bad_request():
    assert guardlive.handle("{}").status == 400  # type: ignore[arg-type]


def test_the_limits_are_inclusive():
    assert reply(body("t" * 64))[0] == 200
    guardlive.validate_body(body("read_file", {"path": "a" * 512}))  # inside the size limit; the vocabulary is a later check
    with pytest.raises(guardlive.GuardLiveError) as over:
        guardlive.validate_body(body("read_file", {"path": "a" * 513}))
    assert over.value.status == 422
    assert reply(body("execute_pwsh", {"command": "a" * 2048}))[0] == 200
    assert reply(body("read_file", {"a": {"b": {"c": "x"}}}))[0] == 200  # nesting depth four
    thirty_one = {f"k{i}": i for i in range(31)}  # the object itself is the 32nd value
    assert reply(body("read_file", thirty_one))[0] == 200
    assert reply(body("read_file", {f"k{i}": i for i in range(32)}))[0] == 422


def test_a_multibyte_text_is_counted_in_bytes():
    guardlive.validate_body(body("read_file", {"path": "\u00e9" * 256}))
    with pytest.raises(guardlive.GuardLiveError) as over:
        guardlive.validate_body(body("read_file", {"path": "\u00e9" * 257}))
    assert over.value.status == 422
    assert reply(body("read_file", {"path": "\u00e9" * 257}))[0] == 422


def test_nesting_is_bounded_before_anything_is_decoded(monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("decoded")

    monkeypatch.setattr(guardlive.json, "loads", forbidden)
    deep = b'{"tool_name":"x","tool_input":' + b"[" * 100000 + b"]" * 100000 + b"}"
    assert guardlive.handle(deep[:8192]).status == 422
    assert guardlive.nesting_depth(b"[" * 50) == 5  # stops one past the limit
    assert guardlive.nesting_depth(b'{"a":"[[[[[[[","b":"\\"[[[[["}') == 1
    assert guardlive.nesting_depth(b'[{"a":[{}]}]') == 4
    assert guardlive.nesting_depth(b'[{"a":[{"b":[]}]}]') == 5


def test_nothing_that_was_submitted_comes_back_apart_from_the_path_and_the_tool():
    secret = "SECRET-COMMAND-TEXT-5f3a"
    for tool, tool_input in (("execute_pwsh", {"command": secret}), ("fs_write", {"path": "src/app.py", "file_text": secret}),
                             ("read_file", {"path": "notes.txt", "command": secret})):
        done = guardlive.handle(body(tool, tool_input))
        assert secret.encode() not in done.body
    # a network-shaped value that is not the path is not echoed either
    done = guardlive.handle(body("read_file", {"path": "notes.txt", "note": "//" + secret}))
    doc = json.loads(done.body)
    assert doc["rule_id"] == "read.network" and secret not in done.body.decode()
    assert doc["rule_text"] == "read of a network or device path: (a value of the call other than its path)"
    assert any(e["fact"] == "network_shaped_string" and e["value"] is True for e in doc["evidence"])


def test_no_host_path_and_no_exception_message_in_any_answer():
    host = {str(Path(__file__).resolve().parent), str(Path(_guard.__file__).resolve().parent), _guard.__file__}
    bodies = [body(t, i) for _l, t, i in guardfixture.EXAMPLES]
    bodies += [body("read_file", {"path": "locked/x"}), body("read_file", {"path": ""}), b"{", body(1)]
    for raw in bodies:
        text = guardlive.handle(raw).body.decode("ascii")
        assert not any(h in text for h in host) and "Errno" not in text and "Traceback" not in text


def test_a_guard_error_names_only_the_exception_class():
    status, doc = reply(body("read_file", {"path": "locked/x"}))
    assert status == 200 and doc["rule_id"] == "guard.error" and doc["verdict"] == "REFUSE"
    assert doc["rule_text"] == "The hook failed while looking at the call, so it refuses. (PermissionError)"
    assert {"fact": "error", "value": "PermissionError"} in doc["evidence"]


def test_a_budget_overrun_is_an_over_limit_error_not_a_refusal():
    raw = body("read_file", {"path": "src/loop-a"})
    assert reply(raw)[0] == 200
    assert reply(raw, max_steps=4)[0] == 422
    ticks = iter(range(10_000))
    assert reply(raw, wall=3.0, clock=lambda: next(ticks))[0] == 422


def test_the_evidence_is_deduplicated_and_bounded():
    status, doc = reply(body("read_file", {"path": "src/loop-a"}))
    pairs = [(e["fact"], e["value"]) for e in doc["evidence"]]
    assert len(pairs) == len(set(pairs)) <= guardlive.MAX_EVIDENCE
    long_path = "/".join(["a%d" % i for i in range(100)])
    doc = guardlive.decide("read_file", {"path": long_path})
    assert len(doc["evidence"]) <= guardlive.MAX_EVIDENCE
    assert doc["evidence"][-1]["fact"] == "more_facts"


def test_an_unexpected_failure_is_a_fixed_answer(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("SECRET-INTERNAL")

    monkeypatch.setattr(guardlive, "decide", boom)
    done = guardlive.handle(body("read_file", {"path": "notes.txt"}))
    assert done.status == 502 and b"SECRET-INTERNAL" not in done.body


def test_the_script_limits_equal_the_handler_limits():
    from guarddrill.report import guardsite

    assert re.search(r"MAX_BYTES=%d\b" % guardlive.MAX_BODY_BYTES, guardsite.LIVE_SCRIPT_TEMPLATE)


# ------------------------------------------------------------------ fix round 1: lookup rules of Linux


@pytest.mark.parametrize("tail", ["/.", "/..", "/./", "/../x", "/././."])
def test_a_dot_component_after_a_file_is_not_a_directory(tail):
    got, facts = run("read_file", {"path": "notes.txt" + tail})
    assert got.rule_id == "read.missing", tail
    with pytest.raises(NotADirectoryError):
        facts.lstat("notes.txt" + tail)


def test_a_dot_component_in_a_directory_that_cannot_be_searched():
    facts = guardfixture.FixtureFacts()
    for tail in ("locked/.", "locked/.."):
        with pytest.raises(PermissionError):
            facts.stat(tail)
    assert facts.stat("src/.").st_mode == facts.stat("src").st_mode
    assert facts.stat("src/data/..").st_ino == facts.stat("src").st_ino


@pytest.mark.parametrize("name,rule", [
    ("a" * 255, "write.allowed"),
    ("a" * 256, "guard.error"),
    ("\u00e9" * 127, "write.allowed"),  # 254 bytes
    ("\u00e9" * 127 + "a", "write.allowed"),  # 255 bytes
    ("\u00e9" * 128, "guard.error"),  # 256 bytes, 128 characters
    ("\u20ac" * 85, "write.allowed"),  # 255 bytes
    ("\u20ac" * 85 + "a", "guard.error"),  # 256 bytes
    ("\U0001F407" * 63 + "abc", "write.allowed"),  # 255 bytes
    ("\U0001F407" * 64, "guard.error"),  # 256 bytes
])
def test_a_name_over_255_bytes_is_a_file_name_too_long(name, rule):
    got, _ = run("fs_write", {"command": "create", "path": "src/" + name, "file_text": "x"})
    assert got.rule_id == rule, (len(name.encode("utf-8")), got.message)


def test_a_long_name_in_a_read_and_the_errno():
    facts = guardfixture.FixtureFacts()
    with pytest.raises(FileNotFoundError):
        facts.stat("src/" + "a" * 255)
    with pytest.raises(OSError) as raised:
        facts.stat("src/" + "a" * 256)
    assert raised.value.errno == errno.ENAMETOOLONG and type(raised.value) is OSError
    got, _ = run("read_file", {"path": "src/" + "a" * 256})
    assert got.rule_id == "guard.error"
    got, _ = run("read_file", {"path": "src/" + "a" * 255})
    assert got.rule_id == "read.missing"
    # a file in the way is reported before the name is looked at
    with pytest.raises(NotADirectoryError):
        facts.stat("notes.txt/" + "a" * 256)
    # dot components are not names
    assert facts.stat("src/./data").st_ino == facts.stat("src/data").st_ino


# ------------------------------------------------------------------ fix round 1: the published vocabulary


SECRET_PATHS = ["/home/private-person/notes.txt", "private/place.txt", "src/data/../app.py", "src/brand-new/x.txt",
                "/ws/src/../README.md", "./notes.txt", "notes.txt/", "src//app.py", "//private-host/share/x", "~/secret"]


@pytest.mark.parametrize("path", SECRET_PATHS)
@pytest.mark.parametrize("tool", ["read_file", "fs_write", "str_replace", "fs_probe"])
def test_a_path_outside_the_published_vocabulary_gets_the_fixed_422(tool, path):
    done = guardlive.handle(body(tool, {"path": path}))
    assert done.status == 422
    assert done.body == guardlive.handle(body("read_file", {"path": "x" * 600})).body
    assert path.encode() not in done.body


def test_the_published_vocabulary_holds_the_tree_the_examples_and_the_documented_cases():
    published = guardfixture.PUBLISHED_PATHS
    assert set(guardfixture.NODES) <= published
    assert {p[len("/ws/"):] for p in guardfixture.NODES if p.startswith("/ws/")} <= published
    for _label, _tool, tool_input in guardfixture.EXAMPLES:
        assert tool_input.get("path", "notes.txt") in published
    assert {"src/missing.py", "/etc/passwd", "//fileserver/share/x", "locked/x", "//fileserver/share/report.txt"} <= published
    assert not {"src/new-file.txt", "missing.txt", "../outside.txt"} & published
    assert all(isinstance(p, str) and 0 < len(p.encode("utf-8")) <= guardlive.MAX_PATH_BYTES for p in published)


@pytest.mark.parametrize("tool", ["read_file", "fs_write", "str_replace"])
def test_every_published_path_gets_a_decision_and_only_published_text_comes_back(tool):
    for path in sorted(guardfixture.PUBLISHED_PATHS):
        status, doc = reply(body(tool, {"command": "create", "path": path}))
        assert status == 200, path
        shown = json.dumps(doc["evidence"]) + doc["rule_text"]
        assert "private" not in shown


def test_a_path_that_is_not_text_is_still_a_decision():
    status, doc = reply(body("read_file", {"path": 5}))
    assert status == 200 and doc["rule_id"] == "read.path"