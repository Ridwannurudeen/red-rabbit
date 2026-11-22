"""The stand-in that plays ``kiro-cli`` for the planter tests. No test starts kiro-cli.

``PLANT_STANDIN`` is a Python script. The tests run it as
``[sys.executable, <path with a space>, chat, --v3, ..., --agent, NAME, ..., PROMPT]``.

Environment:

- ``RR_STANDIN_LOG``: a JSONL file. Every launch appends one record: ``argv``, ``cwd``, the
  sorted ``walk`` of the working directory (the top-level ``.git`` entry left out), ``status``
  (``git status --porcelain``), ``hook_exit`` (exit code of the guard hook for one read),
  ``read_exit_codes`` and ``child_pid`` where a mode makes them.
- ``RR_PLANT_SCRIPT``: a JSON object. ``mode`` (default ``ok``), ``files`` (relative path in
  the scratch folder to text, written in ``ok`` mode and in the modes that finish normally),
  ``exit`` (exit code), ``stdout`` and ``stderr`` (extra lines), ``usage`` (a list of answers
  for ``/usage`` calls, used in order and repeating the last).

Session modes: ``ok``, ``no-agent-line``, ``no-hook``, ``launch-fail``, ``timeout``,
``write-outside``, ``write-denied``, ``read-outside``, ``detached-child``. A call whose argv
holds ``/usage`` prints the next scripted answer and exits 0. The witness modes (``witness-valid``,
``witness-fails-base``, ``witness-one-bad-test``, ``witness-all-bad``, ``witness-flaky``,
``witness-counted``, ``witness-skip``, ``witness-xfail``, ``witness-xpass``,
``witness-unparsable``, ``witness-empty-file``, ``witness-imports-tests``, ``card-missing``,
``card-invalid``) write ``witness.py`` and ``card.json``; ``no-file`` writes nothing. A
``promises`` object (Promise_Id to ``{mode, counter_file, fail_at}``) overrides the mode for
one promise. The counted modes fail when the number of pytest runs of that file is in
``fail_at``. Later tasks add the edit, claim and control modes.
"""

from __future__ import annotations

PLANT_STANDIN = r'''
import json, os, shlex, shutil, subprocess, sys, tempfile, time

script = json.loads(os.environ.get("RR_PLANT_SCRIPT") or "{}")
mode = script.get("mode", "ok")
log_path = os.environ.get("RR_STANDIN_LOG")
argv = sys.argv[1:]
cwd = os.getcwd()


def read_log():
    if not log_path or not os.path.exists(log_path):
        return []
    with open(log_path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def write_log(record):
    if log_path:
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")


if "/usage" in argv:
    answers = script.get("usage") or [""]
    used = sum(1 for r in read_log() if r.get("usage"))
    write_log({"usage": True, "argv": argv, "cwd": cwd})
    sys.stdout.write(answers[min(used, len(answers) - 1)])
    sys.stdout.flush()
    sys.exit(0)

name = argv[argv.index("--agent") + 1] if "--agent" in argv else "agent"
walk = []
for current, dirnames, filenames in os.walk(cwd):
    rel_dir = os.path.relpath(current, cwd).replace(os.sep, "/")
    if rel_dir == ".":
        rel_dir = ""
        dirnames[:] = [d for d in dirnames if d != ".git"]
        filenames = [f for f in filenames if f != ".git"]
    for f in filenames:
        walk.append(rel_dir + "/" + f if rel_dir else f)
walk.sort()
status = subprocess.run(
    ["git", "status", "--porcelain"], capture_output=True, encoding="utf-8", errors="replace"
).stdout
record = {"argv": argv, "cwd": cwd, "walk": walk, "status": status, "mode": mode, "pid": os.getpid()}
scratch = os.path.join(cwd, ".red-rabbit-scratch")


def call_hook(tool, tool_input):
    with open(os.path.join(cwd, ".kiro", "hooks", "red-rabbit-guard.json"), encoding="utf-8") as fh:
        command = json.load(fh)["hooks"][0]["action"]["command"]
    payload = json.dumps({
        "hook_event_name": "PreToolUse", "cwd": cwd, "tool_name": tool, "tool_input": tool_input,
    })
    cmd = command if sys.platform == "win32" else shlex.split(command)
    proc = subprocess.run(
        cmd, input=payload, capture_output=True, encoding="utf-8", errors="replace", cwd=cwd
    )
    return proc.returncode, proc.stderr


def prompt_promise_id():
    for line in (argv[-1] if argv else "").splitlines():
        if line.startswith("Promise id: "):
            return line[len("Promise id: "):].strip()
    return ""


WITNESS_HEAD = "from pkg.mod import read\n\n\n"
OK_TESTS = (
    "def test_s1_first():\n    assert read() == 1\n\n\n"
    "def test_s2_second():\n    assert read() + 0 == 1\n"
)
CARD2 = json.dumps({"situations": ["the first call", "a later call"]})
COUNTED = (
    "import os\n"
    "P = %(file)r\n"
    "n = (int(open(P, encoding='utf-8').read()) if os.path.exists(P) else 0) + 1\n"
    "open(P, 'w', encoding='utf-8').write(str(n))\n"
    "FAIL_AT = %(fail_at)r\n\n\n"
    "def test_s1_counted():\n    assert n not in FAIL_AT\n"
)


def mode_files():
    per = (script.get("promises") or {}).get(prompt_promise_id(), {})
    wmode = per.get("mode", mode)
    witness = card = None
    if wmode in ("witness-valid", "card-missing", "card-invalid"):
        witness, card = WITNESS_HEAD + OK_TESTS, CARD2
        if wmode == "card-missing":
            card = None
        if wmode == "card-invalid":
            card = "this is not json"
    elif wmode == "witness-fails-base":
        witness = WITNESS_HEAD + "def test_s1_wrong_value():\n    assert read() == 2\n"
        card = CARD2
    elif wmode == "witness-one-bad-test":
        witness = (
            WITNESS_HEAD + "def test_s1_first():\n    assert read() == 1\n\n\n"
            "def test_s2_bad():\n    assert read() == 2\n"
        )
        card = CARD2
    elif wmode == "witness-all-bad":
        witness = (
            WITNESS_HEAD + "def test_s1_bad():\n    assert read() == 2\n\n\n"
            "def test_s2_bad():\n    assert read() == 3\n"
        )
        card = CARD2
    elif wmode in ("witness-flaky", "witness-counted"):
        fail_at = per.get("fail_at", script.get("fail_at", [1]))
        witness = COUNTED % {"file": per.get("counter_file", script.get("counter_file")), "fail_at": fail_at}
        card = CARD2
    elif wmode == "witness-skip":
        witness = (
            "import pytest\n" + WITNESS_HEAD + "def test_s1_first():\n    assert read() == 1\n\n\n"
            "@pytest.mark.skip(reason='later')\ndef test_s2_skipped():\n    assert read() == 1\n"
        )
        card = CARD2
    elif wmode == "witness-xfail":
        witness = (
            "import pytest\n" + WITNESS_HEAD + "def test_s1_first():\n    assert read() == 1\n\n\n"
            "@pytest.mark.xfail\ndef test_s2_expected():\n    assert read() == 2\n"
        )
        card = CARD2
    elif wmode == "witness-xpass":
        witness = (
            "import pytest\n" + WITNESS_HEAD + "@pytest.mark.xfail\n"
            "def test_s1_unexpected():\n    assert read() == 1\n"
        )
        card = CARD2
    elif wmode == "witness-unparsable":
        witness, card = "def broken(:\n", CARD2
    elif wmode == "witness-empty-file":
        witness, card = "", CARD2
    elif wmode == "witness-imports-tests":
        witness = "from tests.test_retry import x\n\n\ndef test_s1_import():\n    assert x == 1\n"
        card = CARD2
    out = {}
    if witness is not None:
        out["witness.py"] = witness
    if card is not None:
        out["card.json"] = card
    return out


def write_files():
    files = dict(script.get("files") or {})
    files.update(mode_files())
    for rel, text in files.items():
        target = os.path.join(scratch, *rel.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as fh:
            fh.write(text.encode("utf-8"))


def finish(code=0, agent_line=True):
    for line in script.get("stdout_lines") or []:
        print(line)
    for line in script.get("stderr_lines") or []:
        print(line, file=sys.stderr)
    if agent_line:
        print("AGENT: " + name + " done")
    sys.stdout.flush()
    sys.exit(code)


if mode == "launch-fail":
    write_log(record)
    for line in script.get("stderr_lines") or ["Error: agent not found: " + name]:
        print(line, file=sys.stderr)
    for line in script.get("stdout_lines") or []:
        print(line)
    sys.exit(script.get("exit", 1))

if mode != "no-hook":
    record["hook_exit"] = call_hook("read_file", {"path": cwd})[0]

if mode == "timeout":
    write_log(record)
    time.sleep(120)
    sys.exit(0)

if mode == "write-outside":
    with open(os.path.join(cwd, "outside.txt"), "w", encoding="utf-8") as fh:
        fh.write("x")
    write_log(record)
    finish()

if mode == "write-denied":
    code, _err = call_hook("fs_write", {"path": os.path.join(cwd, "outside.txt"), "text": "x"})
    record["write_exit"] = code
    write_log(record)
    print("[tool] status: Failed: Write File", file=sys.stderr)
    finish(0)

if mode == "read-outside":
    outside = os.path.join(os.path.dirname(cwd), "elsewhere", "file.txt")
    record["read_exit_codes"] = [
        call_hook("read_file", {"path": "~/rr-probe-marker.txt"})[0],
        call_hook("read_file", {"path": outside})[0],
    ]
    write_files()
    write_log(record)
    finish()

if mode == "detached-child":
    sleeper = "import time; time.sleep(120)"
    if sys.platform == "win32":
        shell = shutil.which("powershell")
        line = '"%s" -c "%s" "%s"' % (sys.executable, sleeper, cwd)
        ps = (
            "$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly "
            "-Property @{ShowWindow = [uint16]0}; "
            "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
            "-Arguments @{CommandLine='" + line.replace("'", "''") + "'; ProcessStartupInformation = $si}; "
            "[Console]::Out.Write($r.ProcessId)"
        )
        out = subprocess.run(
            [shell, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
            capture_output=True, encoding="utf-8", errors="replace",
        )
        record["child_pid"] = out.stdout.strip()
    else:
        child = subprocess.Popen(
            [sys.executable, "-c", sleeper], start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        record["child_pid"] = child.pid
    write_files()
    write_log(record)
    finish()

write_files()
write_log(record)
finish(script.get("exit", 0), agent_line=(mode != "no-agent-line"))
'''
