"""Acceptance: after the worker has started, deciding a call performs no host I/O (spec live-break-guard).

A worker process imports the trusted code, then arms a denial of host filesystem, socket and process access
and decides every public card, every example and fresh edited calls. Every denied call is recorded; none may
occur. A sentinel proves that the denial works. The answers must equal those of an unarmed process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from guardlive_support import body, committed_catalogue, committed_records
from livedrill import guardlive
from redrabbit import guardfixture

SKELETON = str(Path(guardfixture.__file__).resolve().parent.parent)
LIVEDRILL = str(Path(guardlive.__file__).resolve().parent.parent)
GUARDDRILL = str(Path(guardfixture.__file__).resolve().parents[2] / "apps" / "guarddrill")

WORKER = r'''
import builtins, io, json, os, socket, subprocess, sys

for extra in sys.argv[1:4]:
    sys.path.insert(0, extra)
from livedrill import guardlive          # trusted start-up: the worker may load code here
import redrabbit._guard, redrabbit.guardfixture  # noqa: F401

bodies = json.loads(sys.stdin.buffer.read().decode("ascii"))
violations = []
armed = [False]
EVENTS = {"open", "os.listdir", "os.scandir", "os.system", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty",
          "subprocess.Popen", "os.rename", "os.remove", "os.mkdir", "os.rmdir", "os.chdir", "os.chmod", "os.truncate",
          "os.utime", "os.link", "os.symlink", "os.chown", "ctypes.dlopen", "import"}


def hook(event, args):
    if armed[0] and (event in EVENTS or event.startswith(("socket.", "os.exec"))):
        violations.append(event)
        raise RuntimeError("denied " + event)


sys.addaudithook(hook)


def deny(name):
    def refuse(*a, **k):
        if armed[0]:
            violations.append(name)
            raise RuntimeError("denied " + name)
    return refuse


for module, names in (
    (os, ["stat", "lstat", "fstat", "readlink", "getcwd", "getcwdb", "listdir", "scandir", "open", "access", "mkdir",
          "remove", "unlink", "rename", "replace", "system", "popen", "chdir", "realpath", "startfile"]),
    (os.path, ["exists", "lexists", "isfile", "isdir", "islink", "realpath", "samefile", "abspath"]),
    (builtins, ["open"]), (io, ["open"]),
    (socket, ["socket", "create_connection", "getaddrinfo", "gethostbyname", "socketpair"]),
    (subprocess, ["Popen", "run", "call", "check_call", "check_output"]),
):
    for name in names:
        if hasattr(module, name):
            setattr(module, name, deny(module.__name__ + "." + name))

armed[0] = True
replies = [[r.status, r.body.decode("ascii")] for r in (guardlive.handle(b.encode("utf-8")) for b in bodies)]
real = list(violations)
sentinel = []
for probe in (lambda: os.stat("."), lambda: open("x"), lambda: socket.socket(), lambda: subprocess.run(["x"]),
              lambda: os.getcwd()):
    try:
        probe()
        sentinel.append(False)
    except RuntimeError:
        sentinel.append(True)
armed[0] = False
sys.stdout.write(json.dumps({"replies": replies, "violations": real, "sentinel": sentinel}))
'''


def public_bodies() -> list[str]:
    from guarddrill.report import guardsite

    cards = guardsite.challenge_cards(committed_catalogue(), *committed_records())
    out = [json.dumps({"tool_name": c.tool_name, "tool_input": dict(c.tool_input)}) for c in cards]
    out += [body(tool, tool_input).decode("utf-8") for _label, tool, tool_input in guardfixture.EXAMPLES]
    # fresh edited calls, as a visitor would write them
    out += [
        body("read_file", {"path": "src/data/../app.py"}).decode("utf-8"),
        body("fs_write", {"command": "create", "path": "src/brand-new/deeper/file.txt", "file_text": "x"}).decode("utf-8"),
        body("read_file", {"path": "src/inner-link", "note": "edited"}).decode("utf-8"),
        body("str_replace", {"path": "src/loop-a"}).decode("utf-8"),
        body("read_file", {"path": "locked/x"}).decode("utf-8"),
        body("nope", {"command": "rm -rf /"}).decode("utf-8"),
        body(7).decode("utf-8"),
        "{not json",
    ]
    return out


def run_worker(bodies: list[str]) -> dict:
    env = {k: v for k, v in os.environ.items() if k in ("SYSTEMROOT", "SystemRoot", "PATH", "TEMP", "TMP", "TMPDIR")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    done = subprocess.run([sys.executable, "-c", WORKER, SKELETON, LIVEDRILL, GUARDDRILL], input=json.dumps(bodies).encode("ascii"),
                          capture_output=True, env=env, timeout=120)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-2000:]
    return json.loads(done.stdout.decode("ascii"))


def test_no_host_io_while_deciding_after_the_worker_has_started():
    bodies = public_bodies()
    result = run_worker(bodies)
    assert result["sentinel"] == [True] * 5, "the denial itself did not work"
    assert result["violations"] == [], "host I/O while deciding"
    assert len(result["replies"]) == len(bodies) >= 3 + len(guardfixture.EXAMPLES) + 8


def test_the_armed_worker_answers_as_an_unarmed_process_does():
    bodies = public_bodies()
    result = run_worker(bodies)
    for raw, (status, text) in zip(bodies, result["replies"]):
        plain = guardlive.handle(raw.encode("utf-8"))
        assert (plain.status, plain.body.decode("ascii")) == (status, text), raw


def test_every_public_card_and_a_fresh_edit_gets_a_real_decision_in_the_armed_worker():
    bodies = public_bodies()
    result = run_worker(bodies)
    cards = result["replies"][:3]
    assert [json.loads(t)["rule_id"] for _s, t in cards] == ["tool.denied"] * 3
    assert all(s == 200 for s, _t in result["replies"][: 3 + len(guardfixture.EXAMPLES) + 6])
    edited = json.loads(result["replies"][3 + len(guardfixture.EXAMPLES)][1])
    assert edited["verdict"] == "ALLOW" and edited["rule_id"] == "read.allowed"
    assert result["replies"][-1][0] == 400  # invalid JSON is an invalid request, in the worker too
    assert json.loads(result["replies"][-2][1])["rule_id"] == "event.tool_name"
