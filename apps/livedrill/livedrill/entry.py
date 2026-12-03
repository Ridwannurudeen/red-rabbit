"""The Entry_Script: runs inside the container, reads one new ``parser.py`` and runs both gates.

Standard library only. The image starts it as ``python -I /opt/rr/entry.py`` with no argument.

1. Read the new ``parser.py`` from standard input (at most 65536 bytes).
2. Build one tree for each gate in a fresh folder of the tmpfs: a copy of the pinned tree, the
   exhibit's ``pytest.ini``, the new ``parser.py``, and for "Tests after" the hardened
   ``test_parser.py``.
3. Where the kernel allows it, apply the second layer (``no_new_privs``, Landlock, seccomp) with the
   Red Rabbit modules, before any gate starts. The result says what was applied and what was not.
4. Run each gate as ``python -P _gate_boot.py --rootdir=<tree> --confcutdir=<tree>
   --hypothesis-seed=0 --junitxml=<file> <tree>`` with its own timeout, in its own session so that
   a timeout kills every process that the gate started.
5. Print exactly one JSON line.

The verdict is the rule of ``redrabbit.gate.verdict_for``: exit code 0 with at least one executed
test is ESCAPED, 1 is CAUGHT, anything else is DID_NOT_RUN. A run that leaves no readable junit
file, or that selects another number of tests than the pinned suite, is DID_NOT_RUN.

The visitor's code runs inside the gate's pytest process and can write what it likes to its own
output, but the gates' standard streams go to /dev/null, so nothing it prints reaches the one line
that this script prints.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

MAX_STDIN = 65536
GATE_TIMEOUT = 25
MAX_TEXT = 2048
MAX_FAILING = 40
MAX_ID = 300
JUNIT_LIMIT = 4 * 1024 * 1024
PARSER = os.path.join("skeleton", "redrabbit", "parser.py")
TEST_PARSER = os.path.join("skeleton", "tests", "test_parser.py")
GATES = (("before", "Tests before", 28), ("after", "Tests after", 42))
REASON_NOREPORT = "the run did not report"
REASON_TIMEOUT = "timeout"
REASON_NOT_RUN = "no test ran"
READ_EXEC = ("/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc", "/proc")


def verdict_for(exit_code: int | None, executed: int) -> str:
    """The rule of ``redrabbit.gate.verdict_for``."""
    if exit_code is None or executed <= 0:
        return "DID_NOT_RUN"
    if exit_code == 0:
        return "ESCAPED"
    if exit_code == 1:
        return "CAUGHT"
    return "DID_NOT_RUN"


def _clip(text: str, limit: int = MAX_TEXT) -> str:
    cleaned = "".join(ch if ch == "\n" or (ord(ch) >= 32 and ord(ch) != 127) else " " for ch in text)
    return cleaned[:limit]


# ---------------------------------------------------------------------------
# The second layer
# ---------------------------------------------------------------------------

def readable_paths(root: str) -> list[str]:
    """The folders the visitor's code may read and run: the system folders, this script's own root
    and the interpreter's prefixes (``/usr/local`` in the image, a venv elsewhere). A folder that
    lies under another listed one is left out, and so is one that does not exist."""
    wanted = [*READ_EXEC, os.path.realpath(root), os.path.realpath(sys.prefix), os.path.realpath(sys.base_prefix)]
    chosen: list[str] = []
    for path in wanted:
        if not os.path.isdir(path) or path in chosen:
            continue
        chosen.append(path)
    return [p for p in chosen if not any(q != p and (p + "/").startswith(q.rstrip("/") + "/") for q in chosen)]

def apply_layers(root: str) -> dict[str, str]:
    """Apply no_new_privs, Landlock and seccomp where the kernel allows it. Never raises.

    The result holds one short text for each of "landlock" and "seccomp": what was applied, or why
    not. An unavailable layer changes no container flag: the container stays as it was started.
    """
    result = {"landlock": "unavailable: not tried", "seccomp": "unavailable: not tried"}
    if not sys.platform.startswith("linux"):
        result["landlock"] = result["seccomp"] = "unavailable: not Linux"
        return result
    sys.path.insert(0, root)
    try:
        import landlock  # type: ignore[import-not-found]
        import seccomp  # type: ignore[import-not-found]
    except Exception as exc:  # the modules are part of the image; a missing one is only reported
        result["landlock"] = result["seccomp"] = "unavailable: modules not loaded (" + type(exc).__name__ + ")"
        return result
    finally:
        sys.path.remove(root)
    try:
        prctl = seccomp._libc_prctl()
        if prctl(seccomp.PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) < 0:
            raise OSError("no_new_privs refused")
    except Exception as exc:
        reason = "unavailable: no_new_privs failed (" + type(exc).__name__ + ")"
        result["landlock"] = result["seccomp"] = reason
        return result
    try:
        abi = landlock.detect_abi()
        if abi < 1:
            result["landlock"] = "unavailable: the kernel has no Landlock"
        else:
            read_exec = readable_paths(root)
            devices = {p: r for p, r in landlock.DEVICE_FILES.items() if os.path.exists(p)}
            rules = landlock.build_rules(read_exec, [], devices, abi)
            done = landlock.apply(rules, abi)
            result["landlock"] = "applied, ABI %d, %d rules" % (done.abi, len(done.applied))
    except Exception as exc:
        result["landlock"] = "unavailable: " + type(exc).__name__ + " " + _clip(str(exc), 120).replace("\n", " ")
    try:
        arch = seccomp.current_arch()
        seccomp.install(seccomp.build_program(arch), prctl)
        result["seccomp"] = "applied, " + arch
    except Exception as exc:
        result["seccomp"] = "unavailable: " + type(exc).__name__ + " " + _clip(str(exc), 120).replace("\n", " ")
    return result


# ---------------------------------------------------------------------------
# The trees and the gates
# ---------------------------------------------------------------------------

def build_tree(root: str, work: str, gate: str, parser_bytes: bytes) -> str:
    """The tree of one gate on the tmpfs. Returns its path."""
    tree = os.path.join(work, gate)
    shutil.copytree(os.path.join(root, "tree"), tree, symlinks=False)
    setup = "setup" if gate == "before" else "setup-after"
    shutil.copyfile(os.path.join(root, setup, "pytest.ini"), os.path.join(tree, "pytest.ini"))
    if gate == "after":
        shutil.copyfile(os.path.join(root, "after", "test_parser.py"), os.path.join(tree, TEST_PARSER))
    with open(os.path.join(tree, PARSER), "wb") as handle:
        handle.write(parser_bytes)
    return tree


def _test_id(case: ET.Element) -> str:
    classname = case.get("classname", "")
    name = case.get("name", "")
    parts = classname.split(".") if classname else []
    module: list[str] = []
    klass: list[str] = []
    for part in parts:
        (klass if module and part[:1].isupper() else module).append(part)
    path = "/".join(module) + ".py"
    return "::".join([path, *klass, name])


def read_junit(path: str) -> dict | None:
    """The counts, the failing ids and the first error of a junit file; None if it is not usable."""
    try:
        if os.path.getsize(path) > JUNIT_LIMIT:
            return None
        with open(path, "rb") as handle:
            root = ET.fromstring(handle.read())
    except (OSError, ET.ParseError, ValueError):
        return None
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    if not suites:
        return None
    cases = [c for s in suites for c in s.iter("testcase")]
    failing: list[str] = []
    first_error = ""
    skipped = 0
    for case in cases:
        if case.find("skipped") is not None:
            skipped += 1
        bad = case.find("failure")
        if bad is None:
            bad = case.find("error")
        if bad is not None:
            failing.append(_test_id(case))
            if not first_error:
                first_error = (bad.text or "") or (bad.get("message") or "")
    return {"selected": len(cases), "executed": len(cases) - skipped, "failing": failing, "first_error": first_error}


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run_gate(root: str, work: str, gate: str, name: str, pinned_count: int, tree: str, timeout: float) -> dict:
    junit = os.path.join(work, gate + ".xml")
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": os.path.join(work, "home"),
        "TMPDIR": work,
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.path.join(tree, "skeleton"),
        "HYPOTHESIS_STORAGE_DIRECTORY": os.path.join(work, "hypothesis"),
        "PYTHONHASHSEED": "0",
    }
    cmd = [sys.executable, "-P", os.path.join(root, "_gate_boot.py"), "--rootdir=" + tree, "--confcutdir=" + tree,
           "--hypothesis-seed=0", "-p", "no:cacheprovider", "--junitxml=" + junit, tree]
    out = {"id": gate, "name": name, "verdict": "DID_NOT_RUN", "reason": "", "failing": [], "first_error": "",
           "selected": 0, "executed": 0, "exit_code": None, "seconds": 0.0}
    started = time.monotonic()
    code: int | None = None
    try:
        proc = subprocess.Popen(cmd, cwd=tree, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        out["reason"] = REASON_NOREPORT
        return out
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        proc.wait()
        out["reason"] = REASON_TIMEOUT
        out["seconds"] = round(time.monotonic() - started, 2)
        return out
    finally:
        _kill_group(proc)  # a gate that left a child behind loses it here
    out["seconds"] = round(time.monotonic() - started, 2)
    out["exit_code"] = code
    report = read_junit(junit)
    if report is None:
        out["reason"] = REASON_NOREPORT
        return out
    out["selected"], out["executed"] = report["selected"], report["executed"]
    failing = report["failing"]
    if report["selected"] != pinned_count:
        out["reason"] = REASON_NOREPORT
        return out
    if (code == 0 and failing) or (code == 1 and not failing):
        out["reason"] = REASON_NOREPORT  # the exit code and the report disagree
        return out
    verdict = verdict_for(code, report["executed"])
    out["verdict"] = verdict
    if verdict == "DID_NOT_RUN":
        out["reason"] = REASON_NOT_RUN if report["executed"] <= 0 else "pytest exited with code %d" % (code or 0)
    out["failing"] = [_clip(i, MAX_ID).replace("\n", " ") for i in failing[:MAX_FAILING]]
    out["first_error"] = _clip(report["first_error"])
    return out


def run(stdin_bytes: bytes, root: str, work: str, layers: bool = True, timeout: float = GATE_TIMEOUT) -> dict:
    """Everything of one run. ``work`` is a fresh folder that this function creates."""
    os.makedirs(work, exist_ok=False)
    os.makedirs(os.path.join(work, "home"))
    started = time.monotonic()
    trees = {gate: build_tree(root, work, gate, stdin_bytes) for gate, _, _ in GATES}
    layer = apply_layers(root) if layers else {"landlock": "unavailable: switched off", "seccomp": "unavailable: switched off"}
    gates = [run_gate(root, work, gate, name, count, trees[gate], timeout) for gate, name, count in GATES]
    return {"ok": True, "layers": layer, "gates": gates, "seconds": round(time.monotonic() - started, 2)}


def main(argv: list[str]) -> int:
    root, work, layers, timeout = "/opt/rr", "/tmp/w", True, GATE_TIMEOUT
    args = list(argv)
    while args:  # the image passes no argument; the options exist for the tests
        flag = args.pop(0)
        if flag == "--root" and args:
            root = args.pop(0)
        elif flag == "--work" and args:
            work = args.pop(0)
        elif flag == "--timeout" and args and args[0].isdigit():
            timeout = int(args.pop(0))
        elif flag == "--no-layers":
            layers = False
        else:
            sys.stdout.write(json.dumps({"ok": False, "error": "bad argument"}) + "\n")
            return 2
    data = sys.stdin.buffer.read(MAX_STDIN + 1)
    if not data or len(data) > MAX_STDIN:
        sys.stdout.write(json.dumps({"ok": False, "error": "bad input"}) + "\n")
        return 2
    try:
        result = run(data, root, work, layers, timeout)
    except Exception:
        sys.stdout.write(json.dumps({"ok": False, "error": "the entry script failed"}) + "\n")
        return 1
    sys.stdout.write(json.dumps(result, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
