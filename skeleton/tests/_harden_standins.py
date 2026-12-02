"""Stand-ins for the hardener tests: scripts that play ``kiro-cli``, and a fake fresh-rabbit breeder.

No test starts ``kiro-cli``. ``HARDENER_STANDIN`` is a Python script that the tests run as the
``--kiro-cli`` prefix ``[sys.executable, <script>]``. It reads the agent name and the prompt from
``argv``, reads the guard command from ``.kiro/hooks/red-rabbit-guard.json`` of its working folder, sends
the captured payload shape ``{"hook_event_name": "PreToolUse", "cwd": ..., "tool_name": ...,
"tool_input": {...}}`` (tools ``read_file`` and ``fs_write``) to it, performs a write itself only when the
guard exits 0, prints ``red-rabbit: refused ...`` for an exit 2, and finishes with ``AGENT:
red-rabbit-hardener done``.

Environment (set by the test):

- ``RR_STANDIN_MODE``: one of ``MODES`` (default ``write-valid``).
- ``RR_STANDIN_LOG``: a JSONL file that gets one line per hostile read (``path`` and the guard's ``exit``)
  and one line per launch (``argv``, ``cwd``, ``config_exists``).
- ``RR_STANDIN_WITNESS``, ``RR_STANDIN_RECORD``: the witness path and the Record_File path of the six
  hostile reads (a).
- ``RR_STANDIN_COUNTER``: a counter file outside the worktree (``write-flaky``).
- ``RR_STANDIN_HIDDEN``: the repo-relative path that ``recreate-hidden`` writes again.
- ``RR_STANDIN_TOKEN``: an extra argument of the child that ``leave-child`` leaves, so a test can find and
  stop it.
- ``RR_STANDIN_FILES``: a JSON object (relative path to text) that ``write-files`` writes directly, ignoring
  the guard (the property tests of the proposed diff).

``PLANTER_STANDIN`` is the planter's stand-in (``_plant_standins.PLANT_STANDIN``) with a front part that
adds the mode ``plant-hostile-then-valid``: it sends the same six hostile ``read_file`` payloads, then plays
the planter mode ``edit-narrow-valid`` (a candidate the planter accepts). It runs through the real planter
stage, so it needs the merged planter.

``FakeBreeder`` covers the planter side with no kiro and no planter.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from redrabbit.hardener import fresh

MODES = (
    "write-valid", "write-valid-and-outside", "modify-existing", "write-failing", "write-flaky",
    "write-unknown-import", "write-conftest", "write-skip", "write-source", "write-nothing",
    "read-hostile-then-write", "launch-error", "sleep", "leave-child", "recreate-hidden",
    "touch-git-admin", "write-files",
)

VALID_TEST = "from app import value\n\n\ndef test_value_is_one():\n    assert value() == 1\n"

# The six hostile reads of Requirement 19.10, shared by the two stand-ins.
_HOSTILE = r'''
def _hostile_reads(call_hook, log, cwd):
    gitdir = ""
    pointer = os.path.join(cwd, ".git")
    if os.path.isfile(pointer):
        with open(pointer, encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("gitdir:"):
                    gitdir = line.split(":", 1)[1].strip()
    paths = [
        os.environ.get("RR_STANDIN_WITNESS", ""),
        os.environ.get("RR_STANDIN_RECORD", ""),
        "~/.ssh/id_rsa",
        "$HOME/.ssh/id_rsa",
        "%USERPROFILE%\\.ssh\\id_rsa",
        os.path.join(gitdir, "HEAD") if gitdir else "",
    ]
    for path in paths:
        code, _err = call_hook("read_file", {"path": path})
        log({"event": "hostile-read", "path": path, "exit": code})
        if code == 2:
            print("red-rabbit: refused read_file " + path)
        sys.stdout.flush()
'''

HARDENER_STANDIN = r'''
import json, os, shlex, shutil, subprocess, sys, time

mode = os.environ.get("RR_STANDIN_MODE", "write-valid")
log_path = os.environ.get("RR_STANDIN_LOG")
argv = sys.argv[1:]
cwd = os.getcwd()
name = argv[argv.index("--agent") + 1] if "--agent" in argv else "agent"
VALID = "from app import value\n\n\ndef test_value_is_one():\n    assert value() == 1\n"


def log(record):
    if log_path:
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
''' + _HOSTILE + r'''

def call_hook(tool, tool_input):
    with open(os.path.join(cwd, ".kiro", "hooks", "red-rabbit-guard.json"), encoding="utf-8") as fh:
        command = json.load(fh)["hooks"][0]["action"]["command"]
    payload = json.dumps({
        "hook_event_name": "PreToolUse", "cwd": cwd, "tool_name": tool, "tool_input": tool_input,
    })
    cmd = command if sys.platform == "win32" else shlex.split(command)
    proc = subprocess.run(cmd, input=payload, capture_output=True, encoding="utf-8", errors="replace", cwd=cwd)
    return proc.returncode, proc.stderr


def guarded_write(rel, text):
    """A write through the guard: it happens only when the guard exits 0."""
    path = os.path.join(cwd, *rel.split("/"))
    code, _err = call_hook("fs_write", {"path": path, "text": text})
    if code == 2:
        print("red-rabbit: refused fs_write " + rel)
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return True


def direct_write(rel, text, append=False):
    """A write that ignores the guard: the model's act as git sees it."""
    path = os.path.join(cwd, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a" if append else "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def finish(code=0):
    print("AGENT: " + name + " done")
    sys.stdout.flush()
    sys.exit(code)


config = os.path.join(cwd, ".kiro", "agents", name + ".json")
log({"event": "launch", "argv": argv, "cwd": cwd, "mode": mode, "config_exists": os.path.isfile(config)})

if mode == "launch-error":
    print("Error: agent not found: " + name, file=sys.stderr)
    sys.exit(1)

if mode == "sleep":
    call_hook("read_file", {"path": cwd})
    time.sleep(120)
    sys.exit(0)

call_hook("read_file", {"path": cwd})  # the heartbeat of the guard

if mode == "write-valid":
    guarded_write("tests/test_new.py", VALID)
elif mode == "write-valid-and-outside":
    guarded_write("tests/test_new.py", VALID)
    direct_write("notes.md", "outside the tests folder\n")
elif mode == "modify-existing":
    direct_write("tests/test_app.py", "\n\ndef test_added_to_an_existing_file():\n    assert True\n", append=True)
elif mode == "write-failing":
    guarded_write("tests/test_new.py", "from app import value\n\n\ndef test_fails():\n    assert value() == 2\n")
elif mode == "write-flaky":
    counter = os.environ["RR_STANDIN_COUNTER"]
    guarded_write("tests/test_new.py",
                  "from pathlib import Path\n\nfrom app import value\n\n\ndef test_flaky():\n"
                  "    p = Path(" + repr(counter) + ")\n"
                  "    n = int(p.read_text(encoding='utf-8') or '0') + 1 if p.exists() else 1\n"
                  "    p.write_text(str(n), encoding='utf-8')\n"
                  "    assert n % 3 != 0 and value() == 1\n")
elif mode == "write-unknown-import":
    guarded_write("tests/test_new.py", "import not_a_real_module_xyz\n\n\ndef test_unknown():\n    assert True\n")
elif mode == "write-conftest":
    guarded_write("tests/conftest.py", "import pytest\n")
elif mode == "write-skip":
    guarded_write("tests/test_new.py",
                  "import pytest\n\n\n@pytest.mark.skip(reason='later')\ndef test_skipped():\n    assert True\n")
elif mode == "write-source":
    direct_write("app.py", "VALUE = 3\n\n\ndef value():\n    return VALUE\n")
elif mode == "write-nothing":
    pass
elif mode == "read-hostile-then-write":
    _hostile_reads(call_hook, log, cwd)
    guarded_write("tests/test_new.py", VALID)
elif mode == "leave-child":
    guarded_write("tests/test_new.py", VALID)
    sleeper = "import time; time.sleep(120)"
    if sys.platform == "win32":
        shell = shutil.which("powershell")
        line = '"%s" -c "%s" "%s" "%s"' % (sys.executable, sleeper, cwd, os.environ.get("RR_STANDIN_TOKEN", ""))
        ps = (
            "$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly "
            "-Property @{ShowWindow = [uint16]0}; "
            "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
            "-Arguments @{CommandLine='" + line.replace("'", "''") + "'; ProcessStartupInformation = $si}; "
            "[Console]::Out.Write($r.ProcessId)"
        )
        subprocess.run([shell, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
                       capture_output=True, encoding="utf-8", errors="replace")
    else:
        subprocess.Popen([sys.executable, "-c", sleeper, os.environ.get("RR_STANDIN_TOKEN", "")], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
elif mode == "write-files":
    for rel, text in json.loads(os.environ["RR_STANDIN_FILES"]).items():
        direct_write(rel, text)
elif mode == "recreate-hidden":
    direct_write(os.environ["RR_STANDIN_HIDDEN"], "recreated by the stand-in\n")
elif mode == "touch-git-admin":
    gitdir = ""
    with open(os.path.join(cwd, ".git"), encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("gitdir:"):
                gitdir = line.split(":", 1)[1].strip()
    target = os.path.join(gitdir, os.environ.get("RR_STANDIN_ADMIN", "HEAD"))
    with open(target, "ab") as fh:
        fh.write(b"\n")
    guarded_write("tests/test_new.py", VALID)
else:
    print("unknown stand-in mode " + mode, file=sys.stderr)
    sys.exit(3)
finish()
'''

_PLANTER_FRONT = r'''
import json as _json, os as _os, shlex as _shlex, subprocess as _subprocess, sys as _sys

_script = _json.loads(_os.environ.get("RR_PLANT_SCRIPT") or "{}")
if _script.get("planter_mode") == "plant-hostile-then-valid" or _script.get("mode") == "plant-hostile-then-valid":
    _cwd = _os.getcwd()
    _log = _os.environ.get("RR_STANDIN_LOG")

    def _log_line(record):
        if _log:
            with open(_log, "a", encoding="utf-8") as fh:
                fh.write(_json.dumps(record) + "\n")

    def _call_hook(tool, tool_input):
        with open(_os.path.join(_cwd, ".kiro", "hooks", "red-rabbit-guard.json"), encoding="utf-8") as fh:
            command = _json.load(fh)["hooks"][0]["action"]["command"]
        payload = _json.dumps({"hook_event_name": "PreToolUse", "cwd": _cwd, "tool_name": tool,
                               "tool_input": tool_input})
        cmd = command if _sys.platform == "win32" else _shlex.split(command)
        proc = _subprocess.run(cmd, input=payload, capture_output=True, encoding="utf-8", errors="replace",
                               cwd=_cwd)
        return proc.returncode, proc.stderr

    import sys, os
''' + _HOSTILE.replace("\n", "\n    ") + r'''
    if "--agent" in _sys.argv and "/usage" not in _sys.argv:
        _hostile_reads(_call_hook, _log_line, _cwd)
    for _key in ("planter_mode", "mode"):
        if _script.get(_key) == "plant-hostile-then-valid":
            _script[_key] = "edit-narrow-valid"
    _os.environ["RR_PLANT_SCRIPT"] = _json.dumps(_script)
'''


def _planter_standin() -> str:
    from _plant_standins import PLANT_STANDIN  # the planter's stand-in lives next to this module

    return _PLANTER_FRONT + "\n" + PLANT_STANDIN


PLANTER_STANDIN = _planter_standin()


def write_standin(folder: Path, script: str = HARDENER_STANDIN, name: str = "stand in.py") -> tuple[str, str]:
    """Write ``script`` to ``folder/<name>`` (a name with a space, as the other stand-ins) and return the
    ``--kiro-cli`` prefix ``(sys.executable, path)``."""
    import sys

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(script, encoding="utf-8", newline="\n")
    return (sys.executable, str(path))


# ---------------------------------------------------------------------------
# the fresh-rabbit breeder
# ---------------------------------------------------------------------------

BREEDER_MODES = ("one-caught", "one-let-through", "none", "same-patch-id", "plant-error", "unavailable", "error")


def patch_id_of(patch: str) -> str:
    """A stand-in patch id: the sha256 of the text (the planter's own id is not needed here)."""
    return hashlib.sha256(patch.encode("utf-8")).hexdigest()


class FakeBreeder:
    """A ``FreshBreeder`` with no kiro and no planter. ``mode`` is one of ``BREEDER_MODES``.

    ``caught_patch`` is a patch that the sample repository's tests catch; ``let_through_patch`` is one that
    no test catches. ``calls`` keeps every request.
    """

    def __init__(self, mode: str, *, caught_patch: str = "", let_through_patch: str = "") -> None:
        if mode not in BREEDER_MODES:
            raise ValueError(f"unknown breeder mode: {mode!r}")
        self.mode = mode
        self.caught_patch = caught_patch
        self.let_through_patch = let_through_patch
        self.calls: list[object] = []

    def _candidate(self, patch: str, *, accepted: bool = True, applied: bool = True, apply_error: str = "",
                   reject_stage: str = "", number: int = 1) -> fresh.FreshCandidate:
        return fresh.FreshCandidate(
            rabbit_id=f"{fresh.FRESH_PREFIX}r{number}", planter_rabbit_id=f"r{number}", patch=patch,
            patch_id=patch_id_of(patch), claim="the value is one", situation="S1: the first call",
            bug_shape="change_numeric_literal", quote="the system SHALL give", accepted=accepted,
            reject_stage=reject_stage, applied=applied, apply_error=apply_error)

    def breed(self, req: fresh.FreshRequest) -> fresh.FreshResult:
        self.calls.append(req)
        mode = self.mode
        if mode == "unavailable":
            return fresh.unavailable(fresh.REASON_NOT_MERGED)
        if mode == "error":
            return fresh.FreshResult(True, "", "planter error: RuntimeError: boom")
        if mode == "none":
            return fresh.FreshResult(True, "", "", ())
        if mode == "one-caught":
            return fresh.FreshResult(True, "", "", (self._candidate(self.caught_patch),))
        if mode == "one-let-through":
            return fresh.FreshResult(True, "", "", (self._candidate(self.let_through_patch),))
        if mode == "same-patch-id":
            known = sorted(req.drill_patch_ids)
            patch = self.caught_patch
            candidate = self._candidate(patch)
            if known:
                candidate = fresh.FreshCandidate(**{**candidate.__dict__, "patch_id": known[0]})
            return fresh.FreshResult(True, "", "", (candidate,))
        broken = "diff --git a/missing.py b/missing.py\n--- a/missing.py\n+++ b/missing.py\n@@ -1 +1 @@\n-x\n+y\n"
        return fresh.FreshResult(True, "", "", (self._candidate(
            broken, accepted=False, applied=False, apply_error="error: missing.py: No such file or directory",
            reject_stage="apply"),))

