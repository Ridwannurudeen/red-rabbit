"""Property tests of the live guard (spec live-break-guard).

The parity test builds the fixture's tree for real, in a folder that the test owns, and compares the fixture
provider's decision with the production path provider's (``_guard.HostFacts``) on the same call. It needs POSIX
paths, so it runs on Linux and not on Windows; the other properties run everywhere."""

from __future__ import annotations

import json
import os
import posixpath
import stat
import time

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from guardlive_support import body
from livedrill import guardlive
from redrabbit import _guard, guardfixture

PARTS = [
    "ws", "src", "notes.txt", "app.py", "missing", "nope", "..", ".", "", "inner-link", "outside-link", "share-link",
    "loop-a", "loop-b", "report.txt", "report-copy.txt", "guard-alias", "_guard.py", ".kiro", "hooks", "guard.json",
    "specs", "notes.md", "data", "table.csv", ".git", "config", ".GIT", "locked", "x", "srv", "outside", "secret.txt",
    "opt", "redrabbit", "README.md", "NUL", "COM1", ".envrc", "a.code-workspace",
]
PREFIXES = ["", "", "/ws/", "/ws/src/", "/srv/outside/", "/opt/redrabbit/", "/", "//fileserver/", "~/", "$X/"]
TOOLS = ["read_file", "fs_write", "str_replace", "execute_pwsh"]


@st.composite
def calls(draw):
    prefix = draw(st.sampled_from(PREFIXES))
    parts = draw(st.lists(st.sampled_from(PARTS), min_size=0, max_size=7))
    path = prefix + "/".join(parts)
    return draw(st.sampled_from(TOOLS)), path


def stays_inside_the_tree(path: str) -> bool:
    """False when ``..`` would climb above the fixture's root, where the fixture and a real tree differ."""
    if path.startswith("//") or path.startswith(("~", "$")):
        return True
    depth = 0 if path.startswith("/") else 1  # the working directory is one level below the root
    for part in path.split("/"):
        if part == "..":
            depth -= 1
            if depth < 0:
                return False
        elif part not in ("", "."):
            depth += 1
    return True


# ------------------------------------------------------------------ parity with the production provider

posix_only = pytest.mark.skipif(os.name == "nt", reason="the production path provider of this machine is not POSIX")


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    """The fixture, built for real under a folder that this test owns, and the working directory inside it."""
    base = os.path.realpath(tmp_path_factory.mktemp("guardlive"))
    made = {}
    locked = None
    for path in sorted(guardfixture.NODES, key=lambda p: (p.count("/"), p)):
        node, real = guardfixture.NODES[path], base + (path if path != "/" else "")
        if path == "/":
            continue
        if node.kind in ("dir", "deny"):
            os.mkdir(real)
            if node.kind == "deny":
                locked = real
        elif node.kind == "file":
            if node.ino in made:
                os.link(made[node.ino], real)
            else:
                with open(real, "w", encoding="utf-8") as handle:
                    handle.write("x\n")
                made[node.ino] = real
        else:
            target = node.target
            if target.startswith("/") and not target.startswith("//"):
                target = base + target
            os.symlink(target, real)
    if locked is not None:
        os.chmod(locked, 0)
    before = os.getcwd()
    os.chdir(base + guardfixture.CWD)
    try:
        yield base
    finally:
        os.chdir(before)
        if locked is not None:
            os.chmod(locked, 0o700)


class TreeHost(_guard.HostFacts):
    """The production provider, with the guard's own script in the test-owned tree."""

    def __init__(self, base: str) -> None:
        self.base = base

    def guard_path(self) -> str:
        return self.base + guardfixture.GUARD_PATH


def host_path(base: str, path: str) -> str:
    return base + path if path.startswith("/") and not path.startswith("//") else path


def decide_both(base: str, tool: str, path: str):
    fixture_event = {"tool_name": tool, "tool_input": {"path": path, "command": "x"}, "cwd": guardfixture.CWD}
    fixture = _guard.decide_kiro(fixture_event, ("live", ["r"]),
                                 _guard.Roots(guardfixture.READ_ROOT, guardfixture.WRITE_ROOT), guardfixture.FixtureFacts())
    host_event = {"tool_name": tool, "tool_input": {"path": host_path(base, path), "command": "x"},
                  "cwd": base + guardfixture.CWD}
    host = _guard.decide_kiro(host_event, ("live", ["r"]),
                              _guard.Roots(base + guardfixture.READ_ROOT, base + guardfixture.WRITE_ROOT), TreeHost(base))
    return fixture, host


@posix_only
@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(calls())
def test_the_fixture_provider_decides_as_the_production_provider_does(tree, call):
    tool, path = call
    assume(stays_inside_the_tree(path))
    fixture, host = decide_both(tree, tool, path)
    assert (fixture.code, fixture.rule_id) == (host.code, host.rule_id), (tool, path, fixture.message, host.message)
    if fixture.rule_id != "guard.error":
        assert fixture.message == (host.message.replace(tree, "") if host.message else None)


@posix_only
def test_a_sweep_of_short_paths_agrees_and_reaches_every_rule_that_a_path_can_reach(tree):
    """Every prefix with every one-part and two-part tail, for each tool: a fixed search that does not rely on luck."""
    seen: dict[str, int] = {}
    for prefix in PREFIXES[1:]:
        for first in PARTS:
            for second in ["", "x", "app.py", "config", "guard.json", "secret.txt", "loop-b", ".", "..", "a" * 256]:
                path = prefix + first + ("/" + second if second else "")
                if not stays_inside_the_tree(path):
                    continue
                for tool in TOOLS:
                    fixture, host = decide_both(tree, tool, path)
                    assert (fixture.code, fixture.rule_id) == (host.code, host.rule_id), (tool, path)
                    seen[fixture.rule_id] = seen.get(fixture.rule_id, 0) + 1
    wanted = {"tool.denied", "read.allowed", "read.missing", "read.outside", "read.network", "read.expansion",
              "write.allowed", "write.outside", "write.protected", "write.network_raw", "write.expansion",
              "write.device", "guard.error"}
    assert wanted <= set(seen), sorted(wanted - set(seen))


@posix_only
@pytest.mark.parametrize("tool", ["read_file", "fs_write"])
@pytest.mark.parametrize("path", [
    "notes.txt/.", "notes.txt/..", "notes.txt/./", "notes.txt/./x", "src/app.py/.", "src/app.py/..", "README.md/./.",
    "locked/.", "locked/..", "locked/x/.", "src/.", "src/..", "src/data/..", "src/data/.", "src/inner-link/.",
    "src/inner-link/..", "src/loop-a/.", "src/outside-link/.", "src/share-link/.", "src/report.txt/.",
    "/ws/notes.txt/.", "/ws/src/guard-alias/.", "/srv/outside/secret.txt/..",
    "src/" + "a" * 254, "src/" + "a" * 255, "src/" + "a" * 256, "src/" + "a" * 257,
    "src/" + "\u00e9" * 127, "src/" + "\u00e9" * 127 + "a", "src/" + "\u00e9" * 128,
    "src/" + "\u20ac" * 85, "src/" + "\u20ac" * 85 + "a", "src/" + "\U0001F407" * 63 + "abc", "src/" + "\U0001F407" * 64,
    "src/data/" + "a" * 256, "notes.txt/" + "a" * 256, "locked/" + "a" * 256, "/ws/" + "a" * 255, "/ws/" + "a" * 256,
    "src/" + "a" * 256 + "/x", "src/" + "a" * 255 + "/x", "src/inner-link/" + "a" * 256, "src/app.py/" + "a" * 256,
])
def test_dot_components_and_name_lengths_decide_as_the_production_provider_does(tree, tool, path):
    fixture, host = decide_both(tree, tool, path)
    assert (fixture.code, fixture.rule_id) == (host.code, host.rule_id), (tool, len(path), fixture.message, host.message)


@posix_only
def test_the_parity_tree_has_every_kind_of_entry(tree):
    assert stat.S_ISLNK(os.lstat(tree + "/ws/src/inner-link").st_mode)
    assert os.stat(tree + "/ws/src/report.txt").st_nlink == 2
    assert os.stat(tree + "/ws/src/guard-alias").st_ino == os.stat(tree + "/opt/redrabbit/_guard.py").st_ino
    assert os.readlink(tree + "/ws/src/share-link").startswith("//")


@posix_only
@pytest.mark.parametrize("label,tool,tool_input", [(l, t, i) for l, t, i in guardfixture.EXAMPLES])
def test_every_example_decides_as_the_production_provider_does(tree, label, tool, tool_input):
    path = tool_input.get("path", "x")
    fixture, host = decide_both(tree, tool, path)
    assert (fixture.code, fixture.rule_id) == (host.code, host.rule_id), label


# ------------------------------------------------------------------ properties of the live handler


@settings(max_examples=200, deadline=None)
@given(calls())
def test_a_call_gets_the_same_answer_every_time(call):
    tool, path = call
    raw = body(tool, {"path": path})
    first = guardlive.handle(raw)
    assert first.status in (200, 422)
    assert guardlive.handle(raw) == first


TEXT = st.text(alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"), max_size=60).filter(
    lambda t: not t.replace("\\", "/").startswith(("//", "/??/"))
)


@settings(max_examples=200, deadline=None)
@given(calls(), TEXT, TEXT)
def test_the_text_of_a_command_or_of_file_content_changes_nothing(call, one, two):
    tool, path = call
    plain = guardlive.handle(body(tool, {"path": path}))
    with_one = guardlive.handle(body(tool, {"path": path, "command": one, "file_text": two, "old_str": two}))
    assert (with_one.status, with_one.body) == (plain.status, plain.body)


@settings(max_examples=100, deadline=None)
@given(st.lists(st.sampled_from(PARTS), max_size=40), st.sampled_from(["", "/ws/", "src/"]), st.sampled_from(TOOLS))
def test_the_lookup_order_of_the_evidence_follows_the_path(parts, prefix, tool):
    path = prefix + "/".join(parts)
    assume(len(path.encode()) <= guardlive.MAX_PATH_BYTES)
    doc = json.loads(guardlive.handle(body(tool, {"path": path})).body)
    if doc.get("ok") is not True:
        return
    seen = [e["value"].split(":")[0] for e in doc["evidence"] if e["fact"] == "lstat"]
    # the walk visits a path before the paths below it: a prefix is never looked at after its extension
    for i, shorter in enumerate(seen):
        for longer in seen[:i]:
            assert not (longer != shorter and longer.startswith(shorter + "/"))


PATH_BYTES = st.text(alphabet=st.sampled_from(list("abc/.-_\u00e9 ~$%\\")), max_size=300).map(lambda s: s[:512])


@settings(max_examples=300, deadline=None)
@given(st.one_of(PATH_BYTES, st.lists(st.sampled_from(PARTS + ["loop-a/"]), max_size=120).map("/".join)),
       st.sampled_from(TOOLS))
def test_every_call_ends_quickly_with_a_decision_or_an_over_limit_answer(path, tool):
    started = time.monotonic()
    done = guardlive.handle(body(tool, {"path": path}))
    assert time.monotonic() - started < 2.0
    assert done.status in (200, 400, 422)
    if done.status == 200:
        assert json.loads(done.body)["verdict"] in ("ALLOW", "REFUSE")


def test_a_chain_of_links_ends_at_the_budget_not_in_a_loop():
    path = "/".join(["src/loop-a"] * 40)[:512]
    started = time.monotonic()
    done = guardlive.handle(body("read_file", {"path": path}))
    assert time.monotonic() - started < 2.0 and done.status in (200, 422)
    assert posixpath.basename(path)
