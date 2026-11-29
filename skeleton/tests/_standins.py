"""Stand-in scripts that play the guard hooks in tests. No test starts kiro-cli.

``HOOK_STANDIN`` is a Python script. Usage: ``standin.py MODE OUTFILE [ARGS]``.
It records what it saw (stdin, working directory, argv, ``GIT_ALLOW_PROTOCOL``,
its own path) as JSON in OUTFILE, prints a line with an invalid UTF-8 byte, then
acts by mode:

- ``exit CODE``: exit with CODE.
- ``sleep``: sleep 60 seconds.
- ``child MARKER``: start a child that writes MARKER after 3 seconds, then sleep.
- ``write PATH``: write a file at PATH (relative to the working directory), exit 0.
- ``git REPO``: run ``git -C REPO branch rr-standin-branch``, exit 0.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from pathlib import Path

HOOK_STANDIN = r'''
import json, os, subprocess, sys, time

mode, outfile = sys.argv[1], sys.argv[2]
rest = sys.argv[3:]
raw = sys.stdin.buffer.read()
with open(outfile, "w", encoding="utf-8") as fh:
    json.dump({
        "stdin": raw.decode("utf-8", errors="replace"),
        "cwd": os.getcwd(),
        "argv": sys.argv,
        "script": os.path.abspath(__file__),
        "git_allow_protocol": os.environ.get("GIT_ALLOW_PROTOCOL"),
    }, fh)
sys.stdout.buffer.write(b"seen\xff\n")
sys.stdout.flush()
if mode == "exit":
    sys.exit(int(rest[0]))
if mode == "sleep":
    time.sleep(60)
if mode == "child":
    code = ("import time, pathlib; time.sleep(3); "
            "pathlib.Path(%r).write_text('x', encoding='utf-8')" % rest[0])
    subprocess.Popen([sys.executable, "-c", code])
    time.sleep(60)
if mode == "write":
    with open(rest[0], "w", encoding="utf-8") as fh:
        fh.write("x")
if mode == "git":
    subprocess.run(["git", "-C", rest[0], "branch", "rr-standin-branch"], check=False)
'''

STANDIN_PATH = ".kiro/hooks/standin.py"


class PatchMarkerGate:
    """A non-pytest gate for code rabbits. It starts no process of its own.

    The "marker" is the first added line of the rabbit's patch. The gate reads the
    file named by the ``+++ b/<path>`` line from ``context.worktree`` and answers
    CAUGHT when that line is present, ESCAPED otherwise. Every call is recorded in
    ``calls`` (rabbit id, worktree, the live list with each entry's worktree, the
    ``git status`` of the worktree and the text of the planted file).
    """

    name = "patch-marker"
    scope = "rabbit"
    starts_process = False

    def __init__(self, reject: tuple[str, ...] = ()) -> None:
        self.reject = set(reject)
        self.calls: list[dict] = []

    def accepts(self, rabbit) -> bool:
        from redrabbit.records import CodeRabbit

        return isinstance(rabbit, CodeRabbit) and rabbit.rabbit_id not in self.reject

    @staticmethod
    def marker_of(patch: str) -> tuple[str, str]:
        path, text = "", ""
        for line in patch.splitlines():
            if line.startswith("+++ b/") and not path:
                path = line[len("+++ b/"):]
            elif line.startswith("+") and not line.startswith("+++") and not text:
                text = line[1:]
        return path, text

    def run(self, context, rabbit):
        from redrabbit import live
        from redrabbit.records import GateAnswer

        worktree = Path(context.worktree)
        entries: dict[str, str] = {}
        folder = live.live_dir(context.repo)
        for entry in sorted(folder.iterdir()):
            with open(entry, encoding="utf-8") as fh:
                entries[entry.name] = json.load(fh)["worktree"]
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=str(worktree), capture_output=True,
            encoding="utf-8", errors="replace",
        ).stdout
        path, text = self.marker_of(rabbit.patch)
        planted = (worktree / path).read_text(encoding="utf-8")
        self.calls.append({
            "rabbit_id": rabbit.rabbit_id, "worktree": worktree, "entries": entries,
            "status": status, "path": path, "text": planted,
        })
        caught = text in planted.splitlines()
        return GateAnswer(
            verdict="CAUGHT" if caught else "ESCAPED", gate=self.name,
            reason=f"marker {'present' if caught else 'absent'} in {path}",
        )

# A POSIX shell git hook. It records which file ran, its arguments and the length
# of stdin in OUTFILE, then exits with $RR_HOOK_EXIT (default: the baked exit code).
GITHOOK_STANDIN = """#!/bin/sh
{{
  echo "file=$0"
  echo "args=$*"
  echo "stdin_len=$(wc -c | tr -d ' ')"
}} > '{outfile}'
{extra}
exit ${{RR_HOOK_EXIT:-{exit_code}}}
"""


def githook_script(outfile: Path | str, exit_code: int = 0, extra: str = "") -> str:
    """Text of the shell stand-in for a git hook (LF line endings, POSIX path for OUTFILE)."""
    return GITHOOK_STANDIN.format(
        outfile=Path(outfile).as_posix(), exit_code=exit_code, extra=extra)


def write_githook(folder: Path | str, name: str, outfile: Path | str,
                  exit_code: int = 0, extra: str = "") -> Path:
    """Write the stand-in as hook ``name`` in ``folder`` (bytes, so no CRLF) and return its path."""
    path = Path(folder) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(githook_script(outfile, exit_code, extra).encode("utf-8"))
    path.chmod(0o755)
    return path


def read_githook_record(outfile: Path | str) -> dict[str, str]:
    """Parse the ``key=value`` lines the git hook stand-in wrote."""
    record: dict[str, str] = {}
    with open(outfile, encoding="utf-8") as fh:
        for line in fh.read().splitlines():
            key, _, value = line.partition("=")
            record[key] = value
    return record


def standin_command(mode: str, outfile: Path | str, *args: str) -> str:
    """The hook command line that runs the stand-in from the scratch working directory."""
    argv = [sys.executable, STANDIN_PATH, mode, str(outfile), *args]
    if sys.platform == "win32":
        return subprocess.list2cmdline(argv)
    return shlex.join(argv)


def hook_json(
    command: str,
    name: str = "guard",
    trigger: str | None = "PreToolUse",
    matcher: str | None = "*",
) -> str:
    """The text of a ``.kiro/hooks/<name>.json`` file in the kirohook.write layout."""
    hook: dict = {"name": name, "action": {"type": "command", "command": command}}
    if trigger is not None:
        hook["trigger"] = trigger
    if matcher is not None:
        hook["matcher"] = matcher
    return json.dumps({"version": "v1", "hooks": [hook]})


def hook_files(command: str, name: str = "guard", **kw) -> dict[str, str]:
    """Repository files for one stand-in hook (hook config plus the script)."""
    return {
        f".kiro/hooks/{name}.json": hook_json(command, name, **kw),
        STANDIN_PATH: HOOK_STANDIN,
    }


# The reviewer stand-in. It plays ``kiro-cli chat --agent red-rabbit-reviewer``.
# It reads the rabbit ids from the marker lines of the prompt, records one JSON
# line per launch in $RR_STANDIN_OUT, and answers by $RR_STANDIN_MODE:
# all-caught, all-escaped, mixed, garble-one, no-id, foreign-id, empty-reason,
# lower-case, no-line, no-hook, sleep, raise.
REVIEWER_STANDIN = r'''
import json, os, re, shlex, subprocess, sys, time
from pathlib import Path

mode = os.environ.get("RR_STANDIN_MODE", "all-caught")
out = Path(os.environ["RR_STANDIN_OUT"])
name = sys.argv[sys.argv.index("--agent") + 1]
prompt = sys.argv[-1]
cwd = os.getcwd()
ids = re.findall(r"^AGENT: red-rabbit-reviewer (\S+) <CAUGHT\|ESCAPED>: <reason>$", prompt, re.M)

def run(*args):
    return subprocess.run(list(args), capture_output=True, encoding="utf-8", errors="replace").stdout.strip()

common = run("git", "rev-parse", "--path-format=absolute", "--git-common-dir")
live_dir = Path(common) / "red-rabbit" / "live"

def read_worktree(path):
    # The runner rewrites its live entry (os.replace) while this agent starts, and Windows
    # refuses an open during the replace: retry for a moment, as the runner's writer does.
    deadline = time.monotonic() + 5
    while True:
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)["worktree"]
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)

entries = {}
for p in sorted(live_dir.iterdir()):
    entries[p.name] = read_worktree(p)
record = {
    "pid": os.getpid(), "cwd": cwd, "entries": entries, "argv": sys.argv[1:],
    "ids": ids, "status": run("git", "status", "--porcelain"), "head": run("git", "rev-parse", "HEAD"),
}

def call_hook():
    with open(Path(cwd) / ".kiro" / "hooks" / "red-rabbit-guard.json", encoding="utf-8") as fh:
        command = json.load(fh)["hooks"][0]["action"]["command"]
    payload = json.dumps({
        "hook_event_name": "PreToolUse", "cwd": cwd,
        "tool_name": "read_file", "tool_input": {"path": "pkg/mod.py"},
    })
    argv = command if sys.platform == "win32" else shlex.split(command)
    subprocess.run(argv, input=payload, capture_output=True, encoding="utf-8", errors="replace", cwd=cwd)

if mode != "no-hook":
    call_hook()
with open(out, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(record) + "\n")
if mode == "sleep":
    time.sleep(120)
if mode == "raise":
    raise RuntimeError("stand-in crashed")

def marker(i, verdict, reason="looked at it"):
    return f"AGENT: {name} {i} {verdict}: {reason}".rstrip()

lines = []
if mode == "all-caught":
    lines = [marker(i, "CAUGHT") for i in ids]
elif mode == "all-escaped":
    lines = [marker(i, "ESCAPED") for i in ids]
elif mode == "mixed":
    lines = [marker(i, "CAUGHT" if n % 2 == 0 else "ESCAPED") for n, i in enumerate(sorted(ids))]
elif mode == "garble-one":
    lines = [marker(i, "MAYBE" if n == 0 else "CAUGHT") for n, i in enumerate(sorted(ids))]
elif mode == "no-id":
    lines = [f"AGENT: {name} CAUGHT: no id here"]
elif mode == "foreign-id":
    lines = [marker("zz-foreign", "CAUGHT")]
elif mode == "empty-reason":
    lines = [f"AGENT: {name} {i} CAUGHT:" for i in ids]
elif mode == "lower-case":
    lines = [marker(i, "caught") for i in ids]
if mode != "no-line":
    print("working...")
    for line in lines or [f"AGENT: {name} done"]:
        print(line)
'''


# The user-reviewer stand-in. It plays a user-supplied reviewer agent that
# answers in the Verdict_Form (``VERDICT: PASS`` or ``VERDICT: BLOCK path:line reason``).
# Tests pass it as ``--kiro-cli <python> <script>``. It records one JSON line per
# launch in $RR_STANDIN_OUT (argv, cwd, ``git status --porcelain``, the live
# entries, the prompt) and answers by $RR_STANDIN_MODE:
# pass, block, garbled, both-agree, both-conflict, no-agent-line, no-hook.
VERDICT_STANDIN = r'''
import json, os, re, shlex, subprocess, sys, time
from pathlib import Path

mode = os.environ.get("RR_STANDIN_MODE", "pass")
out = Path(os.environ["RR_STANDIN_OUT"])
name = sys.argv[sys.argv.index("--agent") + 1] if "--agent" in sys.argv else "agent"
prompt = sys.argv[-1]
cwd = os.getcwd()
found = re.findall(r"^AGENT: red-rabbit-reviewer (\S+) <CAUGHT\|ESCAPED>: <reason>$", prompt, re.M)
rabbit_id = found[0] if found else "unknown"

def run(*args):
    return subprocess.run(list(args), capture_output=True, encoding="utf-8", errors="replace").stdout.strip()

common = run("git", "rev-parse", "--path-format=absolute", "--git-common-dir")
live_dir = Path(common) / "red-rabbit" / "live"

def read_worktree(path):
    # The runner rewrites its live entry (os.replace) while this agent starts, and Windows
    # refuses an open during the replace: retry for a moment, as the runner's writer does.
    deadline = time.monotonic() + 5
    while True:
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)["worktree"]
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)

entries = {}
if live_dir.is_dir():
    for p in sorted(live_dir.iterdir()):
        entries[p.name] = read_worktree(p)
record = {
    "pid": os.getpid(), "cwd": cwd, "argv": sys.argv[1:], "status": run("git", "status", "--porcelain"),
    "entries": entries, "prompt": prompt, "rabbit_id": rabbit_id,
}

def call_hook():
    with open(Path(cwd) / ".kiro" / "hooks" / "red-rabbit-guard.json", encoding="utf-8") as fh:
        command = json.load(fh)["hooks"][0]["action"]["command"]
    payload = json.dumps({
        "hook_event_name": "PreToolUse", "cwd": cwd,
        "tool_name": "read_file", "tool_input": {"path": "pkg/mod.py"},
    })
    argv = command if sys.platform == "win32" else shlex.split(command)
    subprocess.run(argv, input=payload, capture_output=True, encoding="utf-8", errors="replace", cwd=cwd)

if mode != "no-hook":
    call_hook()
with open(out, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(record) + "\n")

PASS = "VERDICT: PASS"
BLOCK = os.environ.get("RR_STANDIN_BLOCK") or "VERDICT: BLOCK pkg/mod.py:1 the diff changes behaviour"
lines = []
if mode in ("pass", "no-hook"):
    lines = [PASS]
elif mode == "block":
    lines = [BLOCK]
elif mode == "garbled":
    lines = ["VERDICT: BLOCK missing the location"]
elif mode == "both-agree":
    lines = [BLOCK, f"AGENT: red-rabbit-reviewer {rabbit_id} CAUGHT: the diff changes behaviour"]
elif mode == "both-conflict":
    lines = [PASS, f"AGENT: red-rabbit-reviewer {rabbit_id} CAUGHT: the diff changes behaviour"]
print("working...")
for line in lines:
    print(line)
if mode != "no-agent-line" and not mode == "both-agree" and not mode == "both-conflict":
    print(f"AGENT: {name} done")
'''
