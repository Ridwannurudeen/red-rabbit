"""The cachetools worker: runs inside the container (or, for the tests, in a plain process).

``python -I /opt/rr/ctworker.py``: one request on standard input, one result line on standard output.

The request is one strict frame (``wire.py``): ``{"arm": "examples"|"full", "file": <path>|null,
"source": <text>|null}``. The edit was built by trusted code from a rule of the mutation grammar;
no visitor ever wrote a byte of it. That is why the unmodified upstream test suite may run in this
same process as the edit, and why its verdict can be trusted here: the only code that could lie about
a test is code that the server built itself.

The worker copies the verified tree to the scratch folder, checks every file against the manifest,
writes the one edited file (if any), runs pytest in this process and gives the phase observer and the
roster fingerprint of ``grader.py`` to ``grader.evaluate``. The result is one JSON line on a private
descriptor; descriptors 0, 1 and 2 point at /dev/null while the tests run. A timer ends the run with
a fixed ``timeout`` result before the supervisor's own deadline would kill the container.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time

try:
    from . import grader, wire
except ImportError:  # started as a script: the files next to it
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import grader  # noqa: E402
    import wire  # noqa: E402

ARMS = {"examples": "Tests, examples", "full": "Tests, full"}
SELF_LIMIT = 15.0
FIXED_ERROR = grader.FIXED_ERROR
PINNED_SUBTESTS = tuple("tests/test_threading.py::ThreadingTest::" + name for name in (
    "test_cached_lock", "test_cachedmethod_lock", "test_cached_cond", "test_cachedmethod_cond"))
NOREPORT = "the run did not report"  # config.REASONS["noreport"]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class CtObserver(grader.Observer):
    """``grader.Observer`` with pytest's subtest reports folded in: unittest ``subTest`` blocks of the
    suite send one extra ``call`` report each. A passing subtest adds nothing; a failing one (or one
    that is neither passed nor failed) makes the call of its test fail (or not complete)."""

    def __init__(self) -> None:
        super().__init__()
        self.sub: dict[str, str] = {}
        self.seen: dict[tuple[str, str], list[str]] = {}  # (test, subcase) -> the outcome of each report

    def pytest_runtest_logreport(self, report) -> None:
        if type(report).__name__ == "SubtestReport":
            context = getattr(report, "context", None)
            kwargs = getattr(context, "kwargs", None) or {}
            case = repr((getattr(context, "msg", None), sorted((str(k), str(v)) for k, v in kwargs.items())))
            skipped = report.skipped or hasattr(report, "wasxfail")
            self.seen.setdefault((report.nodeid, case), []).append("skipped" if skipped else report.outcome)
            if skipped:
                self.sub[report.nodeid] = "skipped"
            elif report.outcome != "passed" and self.sub.get(report.nodeid) != "skipped":
                self.sub[report.nodeid] = "failed"
            return
        super().pytest_runtest_logreport(report)

    def subtests_complete(self) -> bool:
        """True when each ``info=False`` and ``info=True`` case of the four pinned threading tests was
        reported exactly once, and passed or failed (a skipped case, a missing one or a repeat is not)."""
        for nodeid in PINNED_SUBTESTS:
            for info in (False, True):
                case = repr((None, [("info", repr(info))]))
                if self.seen.get((nodeid, case)) not in (["passed"], ["failed"]):
                    return False
        return True

    def folded(self) -> dict[str, dict[str, str]]:
        phases = {k: dict(v) for k, v in self.phases.items()}
        for nodeid, outcome in self.sub.items():
            row = phases.setdefault(nodeid, {})
            if row.get("call") == "passed":
                row["call"] = outcome
        return phases


def check_request(obj: object) -> tuple[str, str | None, str | None]:
    if not isinstance(obj, dict) or set(obj) != {"arm", "file", "source"}:
        raise wire.WireError("bad keys")
    arm, name, source = obj["arm"], obj["file"], obj["source"]
    if arm not in ARMS or not (name is None and source is None or isinstance(name, str) and isinstance(source, str)):
        raise wire.WireError("bad request")
    return arm, name, source


def dnr(arm: str, reason: str, started: float, mutant: str = "") -> dict:
    return {"id": arm, "name": ARMS[arm], "verdict": "DID_NOT_RUN", "reason": reason, "failing": [], "first_error": "",
            "selected": 0, "executed": 0, "exit_code": None, "seconds": round(time.monotonic() - started, 2),
            "mutant_sha256": mutant}


def verify_tree(root: str, manifest: dict) -> None:
    for rel, digest in manifest["built"]["tree"].items():
        with open(os.path.join(root, "tree", *rel.split("/")), "rb") as handle:
            if sha(handle.read()) != digest:
                raise ValueError("a file of the tree differs from the manifest")


def imports_from(tree: str, name: str) -> bool:
    """Import the edited module from the edited tree, as the tests will, before anything is graded."""
    import importlib

    parts = name[:-3].split("/") if name.endswith(".py") else []
    if len(parts) < 3 or parts[0] != "src":
        return False
    if parts[-1] == "__init__":
        parts.pop()
    module = ".".join(parts[1:])
    src = os.path.join(tree, "src")
    sys.path.insert(0, src)
    try:
        loaded = importlib.import_module(module)
        return os.path.realpath(getattr(loaded, "__file__", "") or "").startswith(os.path.realpath(src) + os.sep)
    except BaseException:  # noqa: BLE001  (any failure of the edit's import)
        return False


def run(root: str, work: str, arm: str, name: str | None, source: str | None, started: float) -> dict:
    """The gate of one arm. ``name`` and ``source`` are None for the clean pin."""
    with open(os.path.join(root, "manifest.json"), encoding="utf-8") as handle:
        manifest = json.load(handle)
    verify_tree(root, manifest)
    editable = {p["file"] for p in manifest["promises"].values()}
    tree = os.path.join(work, "tree")
    shutil.copytree(os.path.join(root, "tree"), tree, symlinks=False)
    mutant = ""
    if name is not None:
        if name not in editable:
            raise ValueError("the file is not one of the editable files")
        data = source.encode("utf-8")  # type: ignore[union-attr]
        with open(os.path.join(tree, *name.split("/")), "wb") as handle:
            handle.write(data)
        mutant = sha(data)
    home = os.path.join(work, "home")
    os.makedirs(home, exist_ok=True)
    for key in ("TMPDIR", "TEMP", "TMP", "HOME", "USERPROFILE"):
        os.environ[key] = home
    tempfile.tempdir = home
    sys.dont_write_bytecode = True
    os.chdir(tree)
    if name is not None and not imports_from(tree, name):
        return dnr(arm, NOREPORT, started, mutant)  # an edit that cannot be imported must never count as CAUGHT
    import pytest

    observer = CtObserver()
    try:
        code: int | None = int(pytest.main(["--rootdir=" + tree, "--confcutdir=" + tree, "-p", "no:cacheprovider",
                                            "-q", "tests"], plugins=[observer]))
    except BaseException:
        code = None
    expected, print_ = manifest["roster"]["count"], manifest["roster"]["fingerprint"]
    result = grader.evaluate(expected, observer.ids, observer.folded(), code, False, print_)
    if not observer.subtests_complete():
        result = {**result, "verdict": "DID_NOT_RUN", "reason": NOREPORT, "failing": [], "executed": 0}
    return {"id": arm, "name": ARMS[arm], "verdict": result["verdict"], "reason": result["reason"],
            "failing": result["failing"], "first_error": FIXED_ERROR if result["failing"] else "",
            "selected": result["selected"], "executed": result["executed"], "exit_code": code,
            "seconds": round(time.monotonic() - started, 2), "mutant_sha256": mutant}


def main(argv: list[str]) -> int:
    root, work = "/opt/rr", ""
    args = list(argv)
    while args:  # the image passes no argument; the options exist for the tests
        flag = args.pop(0)
        if flag == "--root" and args:
            root = args.pop(0)
        elif flag == "--work" and args:
            work = args.pop(0)
        else:
            return 2
    started = time.monotonic()
    inp = os.fdopen(os.dup(0), "rb", buffering=0)
    out = os.fdopen(os.dup(1), "wb", buffering=0)
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    try:
        arm, name, source = check_request(wire.read_frame(inp, wire.Budget()))
    except wire.WireError:
        return 2
    lock = threading.Lock()
    spoken: list[bool] = []

    def say(gate: dict) -> bool:
        """Write the one result line, once. False when a result was already written."""
        with lock:
            if spoken:
                return False
            spoken.append(True)
            out.write((json.dumps({"ok": True, "gate": gate}, separators=(",", ":")) + "\n").encode("utf-8"))
            out.flush()
            return True

    def late() -> None:
        if say(dnr(arm, "timeout", started, sha(source.encode("utf-8")) if source is not None else "")):
            os._exit(0)

    timer = threading.Timer(SELF_LIMIT, late)
    timer.daemon = True
    timer.start()
    own = not work
    work = work or tempfile.mkdtemp(prefix="w")
    try:
        gate = run(os.path.abspath(root), os.path.abspath(work), arm, name, source, started)
    except Exception:
        return 1
    finally:
        os.chdir(os.path.dirname(os.path.abspath(__file__)))
        timer.cancel()
        if own:
            shutil.rmtree(work, ignore_errors=True)
    say(gate)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
