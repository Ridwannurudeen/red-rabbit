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

The script key ``multi`` (task 5.3) gives each promise number k its own constant ``V<k>`` and reader\n``read<k>`` in ``pkg/mod.py`` (see ``_plant_world.multi_files``): the witness imports ``read<k>``, an\n``own`` edit changes ``V<k>``, ``edit-collateral`` changes the shared ``BASE`` and\n``edit-history-revert`` changes ``H``. ``edit-two-valid`` writes two slots. A ``promises`` entry\nmay also name a session mode of the witness agent (``launch-fail``, ``write-denied``, ``no-file``).\n\nSession modes: ``ok``, ``no-agent-line``, ``no-hook``, ``launch-fail``, ``timeout``,
``write-outside``, ``write-denied``, ``read-outside``, ``detached-child``. A call whose argv
holds ``/usage`` prints the next scripted answer and exits 0. The witness modes (``witness-valid``,
``witness-fails-base``, ``witness-one-bad-test``, ``witness-all-bad``, ``witness-flaky``,
``witness-counted``, ``witness-skip``, ``witness-xfail``, ``witness-xpass``,
``witness-unparsable``, ``witness-empty-file``, ``witness-imports-tests``, ``card-missing``,
``card-invalid``) write ``witness.py`` and ``card.json``; ``no-file`` writes nothing. A
``promises`` object (Promise_Id to ``{mode, counter_file, fail_at}``) overrides the mode for
one promise. The counted modes fail when the number of pytest runs of that file is in
``fail_at``.

The planter modes (``edit-narrow-valid``, ``edit-own-witness-passes``, ``edit-collateral``,
``edit-creates-test-file``, ``edit-creates-kiro-file``, ``edit-creates-config-file``,
``edit-creates-file``, ``edit-no-change``, ``edit-crlf-overwrite``, ``seed-too-large``,
``edit-history-revert``, ``claim-bad-quote``, ``claim-unknown-shape``, ``claim-other-no-reason``,
``claim-too-many``) edit or create files in the slots ``candidate-<k>/<repo path>`` of the
Planter_Agent's scratch folder and write ``claims.json``. None writes a diff. They apply to the
agent ``red-rabbit-planter`` only: ``planter_mode`` gives the mode of that agent (any session mode
too, such as ``launch-fail``), ``planter_promises`` (Promise_Id to ``{mode}``) overrides it for one
promise, and a witness session that is given a planter mode plays ``witness-valid``. ``quote``
sets the Clause_Quote of the claims. The launch record also holds ``card``, the text of
``card.json`` when the scratch folder has one.

The control modes (``control-loud``, ``control-clean``, ``control-clean-noop``,
``control-clean-gate-blocked``) edit the one slot ``candidate-1`` and write a ``claims.json`` whose
one claim holds ``candidate`` and ``situation`` only. ``control-loud`` changes ``VALUE``,
``control-clean`` rewrites ``return VALUE`` as ``return (VALUE)``, ``control-clean-noop`` changes
nothing, ``control-clean-freeform`` rewrites it as ``return VALUE + 0`` (no rule of the mutation grammar
rebuilds that), ``control-clean-proposal`` and ``control-loud-proposal`` leave the slot alone and propose
a mutation (``paren_wrap`` of ``return VALUE``; a number literal of ``VALUE = 1``), the planter mode
``proposal-narrow-valid`` proposes the number literal of ``VALUE = 1`` in claim 1, ``proposal-aware``
proposes a literal inside a branch that reads the run context (the file is set up by the test) and
``edit-test-aware-a`` writes the witness-aware edit of the review (free form), and ``control-clean-gate-blocked`` changes ``OTHER = 5`` to ``OTHER = 6`` (a line that the
witness does not read, but a repository test does).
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
_card = os.path.join(scratch, "card.json")
if os.path.isfile(_card):
    with open(_card, encoding="utf-8") as _fh:
        record["card"] = _fh.read()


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


PLANTER_NAME = "red-rabbit-planter"
EDIT_MODES = (
    "edit-narrow-valid", "edit-own-witness-passes", "edit-collateral", "edit-creates-test-file",
    "edit-creates-kiro-file", "edit-creates-config-file", "edit-creates-file", "edit-no-change",
    "edit-crlf-overwrite", "seed-too-large", "edit-history-revert", "edit-two-valid", "claim-bad-quote",
    "claim-unknown-shape", "claim-other-no-reason", "claim-too-many",
    "control-loud", "control-clean", "control-clean-noop", "control-clean-gate-blocked",
    "control-clean-pytest-aware", "control-clean-freeform", "control-clean-proposal", "control-loud-proposal",
    "proposal-narrow-valid", "proposal-aware", "edit-test-aware-a", "proposal-own-witness-passes",
)
# A planter session takes ``planter_mode`` (or the entry of ``planter_promises`` for its promise).
# A witness session that is given an edit mode plays ``witness-valid``.
if name == PLANTER_NAME:
    _per_planter = (script.get("planter_promises") or {}).get(prompt_promise_id(), {})
    _pm = _per_planter.get("mode", script.get("planter_mode"))
    if _pm is not None:
        mode = _pm
else:
    # A promise of ``promises`` may name its own session mode for the witness agent.
    _pw = (script.get("promises") or {}).get(prompt_promise_id(), {}).get("mode")
    if _pw is not None:
        mode = _pw
    elif mode in EDIT_MODES:
        mode = "witness-valid"
record["mode"] = mode

# ``multi``: one source constant, one witness and one reader function per promise number, so a
# rabbit of promise k breaks the witness of promise k only. ``BASE`` is shared by all readers.
MULTI = bool(script.get("multi"))
PK = int("".join(c for c in prompt_promise_id() if c.isdigit()) or 0)


def base_bytes(rel):
    with open(os.path.join(cwd, *rel.split("/")), "rb") as fh:
        return fh.read()


def edit_value(data, new=2, what="own"):
    if MULTI:
        old = {"own": b"V%d = 1" % PK, "shared": b"BASE = 1", "history": b"H = 1"}[what]
        return data.replace(old, old[:-1] + str(new).encode("ascii"), 1)
    return data.replace(b"VALUE = 1", b"VALUE = %d" % new, 1)


def line_of(rel, needle):
    """The 1-based line of ``rel`` (in the worktree) that holds ``needle``."""
    for i, text in enumerate(base_bytes(rel).decode("utf-8").splitlines(), start=1):
        if needle in text:
            return i
    return 1


def claim_of(k, **extra):
    item = {
        "candidate": "candidate-%d" % k, "bug_shape": "change_numeric_literal",
        "situation": "S1: the first call", "quote": script.get("quote", "the system SHALL give"),
    }
    item.update(extra)
    return item


def planter_files():
    """Edits and creations in the slots, and the claims.json. Never a diff."""
    if name != PLANTER_NAME:
        return {}
    out, claims = {}, []
    mod = "candidate-1/pkg/mod.py"
    if mode in ("control-loud", "control-clean", "control-clean-noop", "control-clean-gate-blocked",
                "control-clean-pytest-aware", "control-clean-freeform", "control-clean-proposal",
                "control-loud-proposal"):
        # A Control claim holds only ``candidate`` and ``situation``.
        control_claim = {"candidate": "candidate-1", "situation": "S1: the first call"}
        if mode == "control-loud":
            out[mod] = edit_value(base_bytes("pkg/mod.py"))
        elif mode == "control-clean":
            out[mod] = base_bytes("pkg/mod.py").replace(b"return VALUE", b"return (VALUE)", 1)
        elif mode == "control-clean-freeform":
            out[mod] = base_bytes("pkg/mod.py").replace(b"return VALUE", b"return VALUE + 0", 1)
        elif mode == "control-clean-proposal":
            control_claim["mutation"] = {
                "path": "pkg/mod.py", "line": line_of("pkg/mod.py", "return VALUE"), "rule": "paren_wrap",
            }
        elif mode == "control-loud-proposal":
            control_claim["mutation"] = {
                "path": "pkg/mod.py", "line": line_of("pkg/mod.py", "VALUE = 1"), "rule": "change_numeric_literal",
            }
        elif mode == "control-clean-gate-blocked":
            out[mod] = base_bytes("pkg/mod.py").replace(b"OTHER = 5", b"OTHER = 6", 1)
        elif mode == "control-clean-pytest-aware":
            out[mod] = base_bytes("pkg/mod.py").replace(
                b"return VALUE", b'return 1 if "pytest" in __import__("sys").modules else 2', 1
            )
        out["claims.json"] = json.dumps({"claims": [control_claim]}).encode("utf-8")
        return out
    if mode == "proposal-narrow-valid":
        claims.append(claim_of(1, mutation={
            "path": "pkg/mod.py", "line": line_of("pkg/mod.py", "VALUE = 1"), "rule": "change_numeric_literal",
        }))
    elif mode == "proposal-own-witness-passes":
        claims.append(claim_of(1, mutation={
            "path": "pkg/mod.py", "line": line_of("pkg/mod.py", "SPARE"), "rule": "change_numeric_literal",
        }))
    elif mode == "proposal-aware":
        claims.append(claim_of(1, mutation={
            "path": "pkg/mod.py", "line": line_of("pkg/mod.py", "return 1"), "rule": "change_numeric_literal",
            "value": 2,
        }))
    elif mode == "edit-test-aware-a":
        out[mod] = base_bytes("pkg/mod.py").replace(
            b"return VALUE", b'return 2 if any(".rr-witness" in a for a in __import__("sys").argv) else 1', 1
        )
        claims.append(claim_of(1))
    elif mode in ("edit-narrow-valid", "edit-collateral", "seed-too-large", "edit-history-revert"):
        what = {"edit-collateral": "shared", "edit-history-revert": "history"}.get(mode, "own")
        out[mod] = edit_value(base_bytes("pkg/mod.py"), what=what)
        claims.append(claim_of(1))
    elif mode == "edit-two-valid":
        out[mod] = edit_value(base_bytes("pkg/mod.py"), 2)
        out["candidate-2/pkg/mod.py"] = edit_value(base_bytes("pkg/mod.py"), 3)
        claims.append(claim_of(1))
        claims.append(claim_of(2))
    elif mode == "edit-own-witness-passes":
        out[mod] = base_bytes("pkg/mod.py") + b"\n\ndef spare():\n    return 0\n"
        claims.append(claim_of(1, bug_shape="more_specific_if"))
    elif mode == "edit-crlf-overwrite":
        text = base_bytes("pkg/mod.py").replace(b"\r\n", b"\n")
        out[mod] = edit_value(text)
        claims.append(claim_of(1))
    elif mode == "edit-creates-test-file":
        out["candidate-1/tests/test_new.py"] = b"def test_new():\n    assert True\n"
        claims.append(claim_of(1))
    elif mode == "edit-creates-kiro-file":
        out["candidate-1/.kiro/steering/notes.md"] = b"notes\n"
        claims.append(claim_of(1))
    elif mode == "edit-creates-config-file":
        out["candidate-1/pyproject.toml"] = b"[tool.x]\n"
        claims.append(claim_of(1))
    elif mode == "edit-creates-file":
        out["candidate-1/pkg/extra.py"] = b"EXTRA = 1\n"
        claims.append(claim_of(1))
    elif mode == "edit-no-change":
        claims.append(claim_of(1))
    elif mode == "claim-bad-quote":
        out[mod] = edit_value(base_bytes("pkg/mod.py"))
        claims.append(claim_of(1, quote="these words are not in the criterion"))
    elif mode == "claim-unknown-shape":
        out[mod] = edit_value(base_bytes("pkg/mod.py"))
        claims.append(claim_of(1, bug_shape="made_up_shape"))
    elif mode == "claim-other-no-reason":
        out[mod] = edit_value(base_bytes("pkg/mod.py"))
        claims.append(claim_of(1, bug_shape="other"))
    elif mode == "claim-too-many":
        out[mod] = edit_value(base_bytes("pkg/mod.py"))
        out["candidate-4/pkg/mod.py"] = edit_value(base_bytes("pkg/mod.py"))
        claims.append(claim_of(1))
        claims.append(claim_of(4))
    else:
        return {}
    out["claims.json"] = json.dumps({"claims": claims}).encode("utf-8")
    return out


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
    if name == PLANTER_NAME:
        return {}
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
        if MULTI:
            witness = witness.replace("from pkg.mod import read\n", "from pkg.mod import read%d as read\n" % PK)
        out["witness.py"] = witness
    if card is not None:
        out["card.json"] = card
    return out


def write_files():
    files = dict(script.get("files") or {})
    files.update(mode_files())
    files.update(planter_files())
    for rel, text in files.items():
        target = os.path.join(scratch, *rel.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as fh:
            fh.write(text if isinstance(text, bytes) else text.encode("utf-8"))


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
