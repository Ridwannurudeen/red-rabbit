"""Shared test support for the hardener's pure-module tests.

``stand_in_is_test_path`` is a pinned copy of the planter's Test_Path_Rule, so that the pure
hardener modules and their tests run without importing ``redrabbit.planter`` (Requirement 18.5).
``test_harden_attempt.py`` compares it with the planter's rule while the planter is importable.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

GIT_SAFETY = ("-c", "safe.bareRepository=explicit", "-c", "core.fsmonitor=")


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    """Run git in ``repo`` with the two safety settings, argument list, UTF-8 text."""
    return subprocess.run(
        ["git", *GIT_SAFETY, *args], cwd=str(repo), capture_output=True, encoding="utf-8",
        errors="replace", check=check, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )


def make_repo(files: dict[str, bytes]) -> tuple[Path, str]:
    """A repository with one commit in the system temp folder (never under OneDrive)."""
    repo = Path(tempfile.mkdtemp(prefix="rr-harden-g2-"))
    if "onedrive" in str(repo).casefold():
        raise RuntimeError(f"system temp folder lies under OneDrive: {repo}")
    git(repo, "init", "-q")
    for key, value in (("user.email", "t@example.com"), ("user.name", "T"),
                       ("core.autocrlf", "false"), ("commit.gpgsign", "false")):
        git(repo, "config", key, value)
    for name, data in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo, git(repo, "rev-parse", "HEAD").stdout.strip()

_TEST_DIRS = frozenset(
    {
        "tests", "test", "testing", "__tests__", ".hypothesis", ".pytest_cache",
        "fixtures", "testdata", "test_data", "snapshots", "__snapshots__",
    }
)
_TEST_STEMS = frozenset({"test", "tests", "conftest"})
_TEST_SUFFIXES = (".feature", ".snap")


def stand_in_is_test_path(path: str) -> bool:
    """Pinned copy of ``redrabbit.planter.rules.is_test_path``."""
    is_dir = path.replace("\\", "/").endswith("/")
    comps = [c for c in path.replace("\\", "/").casefold().split("/") if c]
    if not comps:
        return False
    dir_comps = comps if is_dir else comps[:-1]
    if any(c in _TEST_DIRS for c in dir_comps):
        return True
    if len(comps) >= 2 and comps[0] == ".kiro" and comps[1] == "red-rabbit":
        return True
    if is_dir:
        return False
    name = comps[-1]
    if name.endswith(_TEST_SUFFIXES):
        return True
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return (
        stem.startswith(("test_", "test-"))
        or stem.endswith(("_test", "-test"))
        or stem in _TEST_STEMS
    )


# --- the judge plugin on a real pytest (H14) ----------------------------------------------

def judge_run(files: dict[str, str], *, phase: str = "collect", targets: tuple[str, ...] = (),
              arm_flags: tuple[str, ...] = ("-m", "not hypothesis"), use_arm: bool = False,
              ini: str = "[pytest]\n", one: bool = False):
    """Run the installed pytest with the judge plugin on ``files`` and return the parsed record.

    Returns ``(record, exit_code, stdout)``. The files go into ``<tmp>/tree`` next to a
    ``pytest.ini``; the plugin copy lives in ``<tmp>/judge`` and the record in ``<tmp>/scratch``,
    outside the tree, as the proof area lays them out. ``phase`` is ``collect`` (``--collect-only``,
    no body runs) or ``run``. Plugin autoload is off; only Hypothesis's own pytest plugin is loaded.
    ``one`` adds ``--rr-judge-one`` (a One_Id_Run: the plugin turns a 0 without exactly one passed
    call into 97). The command is the boundary's (``isolation.judge_command``: the bootstrapper under
    ``-I``) and the environment ``isolation.judge_env``'s, with the tree as the one import root. There
    is no key: the record is read as it is, and nothing in it is a grant.
    """
    from redrabbit.hardener import judge_boot, judge_plugin
    from redrabbit.hardener.collection import parse_judge_record
    from redrabbit.hardener.isolation import judge_command, judge_env, judge_out_path

    root = Path(tempfile.mkdtemp(prefix="rr-harden-judge-"))
    try:
        if "onedrive" in str(root).casefold():
            raise RuntimeError(f"system temp folder lies under OneDrive: {root}")
        tree, judge, scratch = root / "tree", root / "judge", root / "scratch"
        for folder in (tree, judge, scratch):
            folder.mkdir()
        shutil.copyfile(judge_plugin.__file__, judge / "rr_judge_plugin.py")
        shutil.copyfile(judge_boot.__file__, judge / "rr_judge_boot.py")
        (tree / "pytest.ini").write_text(ini, encoding="utf-8")
        for rel, text in files.items():
            target = tree / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="\n")
        names = list(targets) or [rel for rel in files if rel.rsplit("/", 1)[-1].startswith("test_")]
        cmd = [sys.executable, "-m", "pytest", *(["--collect-only", "-q"] if phase == "collect" else []),
               *(["--rr-judge-one"] if one else []),
               *([f"--junitxml={scratch / 'junit.xml'}"] if phase == "run" else []),
               "-p", "no:cacheprovider", "--rootdir", str(tree), "-c", str(tree / "pytest.ini"),
               *(arm_flags if use_arm else ()), *names]
        env = judge_env({**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, judge)
        env["PYTHONPATH"] = os.pathsep.join([str(judge), str(tree)])  # what the gate writes: judge, roots
        proc = subprocess.run(judge_command(cmd, phase, scratch, judge), cwd=str(tree), capture_output=True,
                              encoding="utf-8", errors="replace", env=env)
        out = judge_out_path(scratch, phase)
        text = out.read_text(encoding="utf-8") if out.exists() else ""
        record = parse_judge_record(text, str(judge / "rr_judge_plugin.py"), proc.returncode)
        return record, proc.returncode, proc.stdout
    finally:
        shutil.rmtree(root, ignore_errors=True)


# --- a profiler over a real collect process (H14, the allowlist's claim) ------------------

_TRACER = '''import json
import os
import sys
import threading

import pytest

TARGETS = {os.path.normcase(os.path.realpath(p)) for p in json.loads(sys.argv[1])}
HYPOTHESIS = os.path.normcase(os.path.dirname(os.path.realpath(__import__("hypothesis").__file__)))
calls = []
code = []
seen = set()
known = {}
auditing = [False]


def is_target(filename):
    hit = known.get(filename)
    if hit is None:
        hit = known[filename] = os.path.normcase(os.path.realpath(filename)) in TARGETS
    return hit


def caused_by_target(frame):
    """True when the event comes from code of a New_Test_File: walking up from the frame that
    raised it, a frame of a New_Test_File comes before the code of any other module, before the
    import system and before any frame of Hypothesis. An event below a frame of Hypothesis is the
    library's own (it parses lambda sources and compiles signatures that it builds itself); it is
    not counted."""
    while frame is not None:
        name = frame.f_code.co_filename
        if is_target(name):
            return True
        if (frame.f_code.co_name == "<module>" or name.startswith("<frozen importlib")
                or os.path.normcase(os.path.realpath(name)).startswith(HYPOTHESIS)):
            return False
        frame = frame.f_back
    return False


def audit(event, args):
    """compile, exec and open-for-writing events that code of a New_Test_File causes: code given
    as a string (timeit, exec, eval) or a file written during collection."""
    if not auditing[0] or event not in ("compile", "exec", "open"):
        return
    auditing[0] = False
    try:
        if event == "open":
            mode = args[1] if len(args) > 1 else "r"
            flags = args[2] if len(args) > 2 else 0
            writes = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
            if not writes:
                return
        frame = sys._getframe(1)
        if caused_by_target(frame):
            what = args[0] if event == "open" else (args[1] if event == "compile" else
                                                    getattr(args[0], "co_filename", "?"))
            code.append([event, os.fsdecode(what) if isinstance(what, (str, bytes)) else repr(what),
                         os.path.basename(frame.f_code.co_filename), frame.f_code.co_name])
    finally:
        auditing[0] = True


sys.addaudithook(audit)


def profile(frame, event, arg):
    if event != "call":
        return
    fcode = frame.f_code
    if is_target(fcode.co_filename) and fcode.co_flags & 1:  # CO_OPTIMIZED: a def, async def or
        #   lambda of a New_Test_File
        key = (os.path.basename(fcode.co_filename), fcode.co_name, fcode.co_firstlineno)
        if key not in seen:
            seen.add(key)
            calls.append(list(key))


class Tracer:
    @pytest.hookimpl(tryfirst=True)
    def pytest_collection(self, session):
        threading.setprofile(profile)
        sys.setprofile(profile)
        auditing[0] = True


exit_code = pytest.main(sys.argv[2:], plugins=[Tracer()])
sys.setprofile(None)
auditing[0] = False
imported = sorted(
    os.path.basename(m.__file__) for m in list(sys.modules.values())
    if isinstance(getattr(m, "__file__", None), str)
    and os.path.normcase(os.path.realpath(m.__file__)) in TARGETS)
print("RR-TRACE " + json.dumps({"exit": int(exit_code), "calls": calls, "code": code,
                                "imported": imported}))
'''


def traced_collect(files: dict[str, str], new_files: tuple[str, ...], *, ini: str = "[pytest]\n"):
    """Collect ``files`` with the installed pytest and the judge plugin, under a profiler and an
    audit hook.

    The profiler starts with pytest's collection (before any test module is imported) and records
    every call (each one once) of a function, async function or lambda whose code lies in one of
    ``new_files``.
    Class bodies and module code are not functions (no ``CO_OPTIMIZED`` flag) and are not
    recorded. The audit hook (``sys.addaudithook``, from the same moment) records the ``compile``,
    ``exec`` and open-for-writing events that code of ``new_files`` causes, whatever library it
    called (``timeit.timeit("<code>")`` included); Hypothesis compiling the signatures that it
    builds itself is not counted. Returns ``(trace, record)``: ``trace`` holds ``exit``, ``calls``
    (``[file, name, line]``), ``code`` (``[event, what, caller file, caller name]``) and
    ``imported`` (the base names of the ``new_files`` modules that finished importing); ``record``
    is the parsed judge record. The tree lies in the system temp folder and is removed.
    """
    import json

    from redrabbit.hardener import judge_plugin
    from redrabbit.hardener.collection import parse_judge_record
    from redrabbit.hardener.isolation import judge_env, judge_out_path

    root = Path(tempfile.mkdtemp(prefix="rr-harden-trace-"))
    try:
        if "onedrive" in str(root).casefold():
            raise RuntimeError(f"system temp folder lies under OneDrive: {root}")
        tree, judge, scratch = root / "tree", root / "judge", root / "scratch"
        for folder in (tree, judge, scratch):
            folder.mkdir()
        shutil.copyfile(judge_plugin.__file__, judge / "rr_judge_plugin.py")
        driver = root / "rr_tracer.py"
        driver.write_text(_TRACER, encoding="utf-8")
        (tree / "pytest.ini").write_text(ini, encoding="utf-8")
        for rel, text in files.items():
            target = tree / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="\n")
        out = judge_out_path(scratch, "collect")
        cmd = [sys.executable, str(driver), json.dumps([str(tree / rel) for rel in new_files]),
               "--collect-only", "-q", "-p", "no:cacheprovider", "--rootdir", str(tree),
               "-c", str(tree / "pytest.ini"), "-p", "_hypothesis_pytestplugin", "-p", "rr_judge_plugin",
               f"--rr-judge-out={out}", *new_files]
        env = judge_env({**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, judge)
        proc = subprocess.run(cmd, cwd=str(tree), capture_output=True, encoding="utf-8",
                              errors="replace", env=env)
        lines = [line for line in proc.stdout.splitlines() if line.startswith("RR-TRACE ")]
        if len(lines) != 1:
            raise AssertionError(f"tracer gave no result: {proc.stdout[-2000:]} {proc.stderr[-2000:]}")
        trace = json.loads(lines[0][len("RR-TRACE "):])
        text = out.read_text(encoding="utf-8") if out.exists() else ""
        record = parse_judge_record(text, str(judge / "rr_judge_plugin.py"), trace["exit"])
        return trace, record
    finally:
        shutil.rmtree(root, ignore_errors=True)


def one_id_answer(files: dict[str, str], node_id: str, *, arm: str = "full"):
    """Run ``node_id`` alone, as the gate does (a collect process, then a run process with
    ``--rr-judge-one``), through the real plugin, and read the answer with the real ``per_id_answer``.

    Returns ``(answer, detail, exit_code, collect_record, run_record)``. The seal is the collect
    record's one item (an honest seal). The tree lies in the system temp folder and is removed.
    """
    from redrabbit.hardener.collection import Seal, per_id_answer

    use_arm = arm == "examples"
    collect, _c, _o = judge_run(files, phase="collect", targets=(node_id,), use_arm=use_arm)
    run, code, _out = judge_run(files, phase="run", targets=(node_id,), use_arm=use_arm, one=True)
    seal = Seal(tuple(i for i in collect.items if i.node_id == node_id))
    answer, detail = per_id_answer(node_id, seal, collect, run)
    return answer, detail, code, collect, run


# The ordinary test code that finding 2 of the 28 Nov review listed as refused. Each is accepted now, except
# the ones of ``FINDING_2_REFUSED``: round 4 of the N1 re-rule (Requirement 22.13) turned those into
# refusals of the body allowlist (``hardener/bodycheck.py``), because each runs code given as a string, reaches
# a frame or the import machinery, or hands a class dictionary to the test.
FINDING_2 = [
    "import pytest\n\n\n@pytest.fixture\ndef fx():\n    return 1\n\n\ndef test_a(fx):\n    assert fx\n",
    "def test_a(request):\n    assert request.node.name == 'test_a'\n",
    "def test_a(pytestconfig):\n    assert pytestconfig.rootpath\n",
    "class TestA:\n    def setup_method(self, method):\n        self.x = 1\n\n    def test_a(self):\n        assert self.x\n",
    "import unittest\n\n\nclass TestA(unittest.TestCase):\n    def setUp(self):\n        self.x = 1\n\n"
    "    def test_a(self):\n        self.assertTrue(self.x)\n",
    "def test_a():\n    assert bool.__mro__[0] is bool\n",
    "import sys\n\n\ndef test_a():\n    assert sys.argv\n",
    "import sys\n\n\ndef test_a():\n    try:\n        1 / 0\n    except ZeroDivisionError:\n"
    "        assert sys.exc_info()[0] is ZeroDivisionError\n",
    "import sys\n\nimport pytest\n\n\ndef test_a():\n    with pytest.raises(SystemExit):\n        sys.exit(2)\n",
    "import pytest\n\n\ndef test_a():\n    with pytest.raises(ValueError) as e:\n        int('x')\n"
    "    assert e.value.__traceback__ is not None\n",
    "def test_a():\n    assert 'judge-1.csv'.endswith('.csv')\n",
    "import pytest\nfrom decimal import Decimal\n\n\n@pytest.mark.parametrize('v', [Decimal('1'), Decimal('2')])\n"
    "def test_a(v):\n    assert v\n",
]
FINDING_2_REFUSED = [
    "import pickle\n\n\ndef test_a():\n    assert pickle.loads(pickle.dumps({'a': 1})) == {'a': 1}\n",
    "def test_a():\n    class Box:\n        pass\n    b = Box()\n    b.x = 1\n    assert b.__dict__ == {'x': 1}\n",
    "def test_a():\n    class Box:\n        pass\n    assert vars(Box())  == {}\n",
    "def test_a():\n    assert eval('1+1') == 2\n",
    "import inspect\n\n\ndef test_a():\n    assert list(inspect.signature(test_a).parameters) == []\n",
    "import gc\nimport weakref\n\n\ndef test_a():\n    class A:\n        pass\n    a = A()\n    r = weakref.ref(a)\n"
    "    del a\n    gc.collect()\n    assert r() is None\n",
    "import importlib\nimport json\n\n\ndef test_a():\n    assert importlib.reload(json) is json\n",
    "import timeit\n\n\ndef test_a():\n    assert timeit.timeit('1', number=1) >= 0\n",
    "def test_a():\n    class A:\n        x = 1\n    for n in ('x',):\n        assert getattr(A, n) == 1\n",
]
FINDING_2_ALLOWED = frozenset(sys.stdlib_module_names) | {"pytest", "app", "decimal"}


# ===========================================================================================
# Group 3: the world builder, the boundary doubles and the Kiro guard (tasks 3.4, 3.1 to 3.18)
# ===========================================================================================

import contextlib  # noqa: E402
import stat as _stat  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

SAMPLE_FILES: dict[str, bytes] = {
    "app.py": b"VALUE = 1\n\n\ndef value():\n    return VALUE\n",
    "tests/test_app.py": b"from app import value\n\n\ndef test_value():\n    assert value() == 1\n",
    "pytest.ini": b"[pytest]\n",
    "README.md": b"# sample\n",
    # Forbidden material that the Base_Commit holds (Requirement 6.3)
    ".kiro/red-rabbit/witnesses/test_w1.py": b"def test_w1():\n    assert False  # the witness\n",
    ".kiro/red-rabbit/v2/plan.json": b"{}\n",
    ".kiro/hooks/repo-hook.json": b"{}\n",
    "drill-record.json": b"{\"drill\": true}\n",
    "rabbits.json": b"[]\n",
    "patches/r1.diff": b"diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n",
}

# A patch that the sample tests catch, and one that no sample test notices.
CAUGHT_PATCH = (
    "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,5 +1,5 @@\n-VALUE = 1\n+VALUE = 2\n \n \n"
    " def value():\n     return VALUE\n")
LET_THROUGH_PATCH = (
    "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,5 +1,5 @@\n VALUE = 1\n \n \n def value():\n"
    "-    return VALUE\n+    return VALUE + 0\n")

# A passing test of the sample project, and one that fails on it.
GOOD_NEW_TEST = "from app import value\n\n\ndef test_value_is_one():\n    assert value() == 1\n"
NEW_FILE = "tests/test_new.py"


def make_sample_repo(files: dict[str, bytes] | None = None) -> tuple[Path, str]:
    """A repository with the sample project and the forbidden material, one commit, in the system temp,
    with containment installed (the live folder and the git hooks that ``drill.live_worktree`` needs)."""
    from _gitutil import install_containment

    repo, base = make_repo(dict(SAMPLE_FILES if files is None else files))
    install_containment(repo)
    return repo, base


def drop_repo(repo: Path) -> None:
    """Remove a test repository, clearing read-only bits (Windows) and pruning its worktrees first."""
    git(repo, "worktree", "prune", check=False)

    def onerror(func, path, _exc):  # noqa: ANN001
        with contextlib.suppress(OSError):
            os.chmod(path, _stat.S_IWRITE)
            func(path)

    shutil.rmtree(repo, onerror=onerror)


@dataclass
class HardenWorld:
    """The test copy of ``pipeline.World`` (design "HardenPlan, HardenOutcome, World")."""

    plan: SimpleNamespace
    ledger: object
    limits: SimpleNamespace
    boundary: object
    run_root: Path
    material: object
    base: object = None
    baselines: dict = field(default_factory=dict)
    sessions: list = field(default_factory=list)
    stop: str = ""
    breeder: object = None
    removal_error: str = ""
    hole: object = None
    is_test_path: object = field(default=stand_in_is_test_path)


def empty_material():
    from redrabbit.hardener.forbidden import Material

    return Material()


@contextlib.contextmanager
def harden_world(files: dict[str, bytes] | None = None, *, boundary=None, kiro_cli: tuple[str, ...] = (),
                 material=None, session_seconds: int = 60, with_base: bool = True, tests_path: str = "tests"):
    """A world over a fresh sample repository. Everything is removed on the way out.

    ``boundary`` defaults to ``StubBoundary("enforced")``. ``base`` is ``session.read_base_facts`` of the
    repository when ``with_base`` is true.
    """
    from redrabbit import drill
    from redrabbit.hardener import proofarea, session as hsession

    repo, base_commit = make_sample_repo(files)
    run_root = proofarea.new_run_root()
    try:
        plan = SimpleNamespace(repo=repo, record=SimpleNamespace(base_commit=base_commit),
                               base_commit=base_commit, tests_path=tests_path, kiro_cli=tuple(kiro_cli),
                               planter_out=repo.parent / "planter-out", out=repo.parent / "out")
        world = HardenWorld(
            plan=plan, ledger=drill.DrillLedger(), limits=SimpleNamespace(session_seconds=session_seconds,
                                                                          gate_seconds=300.0),
            boundary=boundary if boundary is not None else StubBoundary("enforced"), run_root=run_root,
            material=material if material is not None else empty_material())
        if with_base:
            world.base = hsession.read_base_facts(repo, base_commit, tests_path)
        yield world
    finally:
        with contextlib.suppress(Exception):
            proofarea.cleanup_run_root(run_root)
        with contextlib.suppress(Exception):
            drop_repo(repo)


def fill_baselines(world: HardenWorld, diff_text: str | None, arms=("examples", "full"), seeds=(0,)) -> None:
    """Make the stripped baseline runs (``run_arm`` on the unpatched tree, role ``base``) that
    ``recheck_seal`` compares with. ``diff_text`` is unused by the baseline and kept for readability."""
    from redrabbit.hardener import gateruns

    for seed in seeds:
        for arm in arms:
            record, _runs = gateruns.run_arm(world, f"baseline-{arm}-{seed}", None, arm, seed, "base", "base")
            world.baselines[gateruns.baseline_key(arm, seed)] = record


def write_files(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, data in files.items():
        target = Path(root) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def make_diff(repo: Path, files: dict[str, str | bytes]) -> str:
    """The diff that git makes for ``files`` as new files on top of the repository's commit, in a scratch clone
    of the index (the repository itself is not touched)."""
    scratch = Path(tempfile.mkdtemp(prefix="rr-harden-diff-"))
    try:
        proc = subprocess.run(["git", *GIT_SAFETY, "clone", "-q", "--no-hardlinks", "-c", "core.autocrlf=false", str(repo), str(scratch / "c")],
                              capture_output=True, encoding="utf-8", errors="replace")
        if proc.returncode:
            raise RuntimeError(proc.stderr)
        clone = scratch / "c"
        write_files(clone, files)
        git(clone, "add", "-N", "--", *files)
        return subprocess.run(["git", *GIT_SAFETY, "-c", "core.autocrlf=false", "diff", "--no-color", "--"],
                              cwd=str(clone), capture_output=True, check=True).stdout.decode("utf-8")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


# --- the Kiro guard ------------------------------------------------------------------------

@pytest.fixture
def no_real_kiro(monkeypatch):
    """Remove every ``PATH`` entry that holds a ``kiro-cli`` and check that none is found. No test starts
    ``kiro-cli``; the stand-in executables are given as the ``--kiro-cli`` prefix."""
    names = ("kiro-cli", "kiro-cli.exe", "kiro-cli.cmd", "kiro-cli.bat")
    kept = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(entry) if entry else None
        if folder is not None and any((folder / n).exists() for n in names):
            continue
        kept.append(entry)
    monkeypatch.setenv("PATH", os.pathsep.join(kept))
    assert shutil.which("kiro-cli") is None
    return kept


def planter_capabilities_missing() -> bool:
    from redrabbit.hardener import caps

    return caps.check() != []


needs_planter = pytest.mark.skipif(planter_capabilities_missing(), reason="planter capabilities not merged")


def real_windows_boundary_skipped(platform: str, env) -> bool:
    """True when a test that drives the real Windows boundary must skip (Requirement 23.6).

    On Windows such a test creates a real AppContainer profile and real ACL entries, so it runs only
    when the owner sets ``RR_NATIVE_WINDOWS_ISOLATION=1``, exactly as ``TestRealWindowsIsolation``. On
    any other platform it never skips here: an unavailable boundary still fails the test there.
    """
    return platform == "win32" and env.get("RR_NATIVE_WINDOWS_ISOLATION") != "1"


needs_native_windows = pytest.mark.skipif(
    real_windows_boundary_skipped(sys.platform, os.environ),
    reason="drives the real AppContainer boundary (a real profile and real ACL entries): "
           "run it by hand with RR_NATIVE_WINDOWS_ISOLATION=1")


# --- the boundary doubles (tests only) -------------------------------------------------------

_SCRATCH_HOME = ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME", "XDG_CONFIG_HOME",
                 "XDG_DATA_HOME")


class _DoubleIsolation:
    """The ``ProofIsolation`` of a test double: the judge command and environment, no sandbox."""

    def __init__(self, owner, proof: str, area) -> None:
        self.owner, self.proof, self.area = owner, proof, area
        self.scratch, self.private, self.judge = area.scratch, area.private, area.judge

    def wrap_command(self, cmd: list[str], phase: str) -> list[str]:
        from redrabbit.hardener.isolation import judge_command

        if self.owner.result != "enforced":
            raise RuntimeError(f"the test double reports {self.owner.result}: no test starts")
        return judge_command(cmd, phase, self.scratch, self.judge)

    def adjust_env(self, env: dict[str, str]) -> dict[str, str]:
        from redrabbit.hardener.isolation import judge_env

        out = judge_env(env, self.judge)
        for key in ("TMP", "TEMP", "TMPDIR"):
            out[key] = str(self.scratch / "tmp")
        for key in _SCRATCH_HOME:
            out[key] = str(self.scratch / "home")
        out["HYPOTHESIS_STORAGE_DIRECTORY"] = str(self.scratch / "hyp")
        out["PYTHONPYCACHEPREFIX"] = str(self.scratch / "pyc")
        out["PYTHONDONTWRITEBYTECODE"] = "1"
        return out

    def finish(self, answer, prep):
        from redrabbit.hardener.isolation import IsolationFacts

        changed: tuple[str, ...] = ()
        if self.owner.check_canaries:
            changed = self.area.canary_changes()
        result = "compromised" if changed else (self.owner.finish_result or self.owner.result)
        reason = f"canary changed: {changed[0]}" if changed else ("" if result == "enforced" else
                                                                  self.owner.reason or f"test double: {result}")
        facts = IsolationFacts(
            role=prep.role, path=str(self.area.tree), required=True, mechanism="test-double",
            platform=sys.platform, result=result, reason=reason,
            self_test="passed" if result in ("enforced", "compromised") else "failed: test double",
            readable_forbidden_paths=(), writable_paths=("<proof scratch>",),
            canary_result=f"changed: {changed[0]}" if changed else "unchanged")
        self.owner.finished.append(facts)
        return facts


class StubBoundary:
    """A ``Boundary`` that reports a chosen ``IsolationFacts.result`` (mechanism ``test-double``).

    For ``enforced`` it runs the gate **without** a sandbox (the judge plugin is still loaded, as
    ``wrap_command`` of the real boundary does); for any other result no test starts. ``starts`` keeps one
    ``(proof, scratch)`` pair per ``start`` call. It lives only under ``skeleton/tests/`` and the real-boundary
    tests never use it.
    """

    check_canaries = False

    def __init__(self, result: str = "enforced", reason: str = "", finish_result: str | None = None) -> None:
        self.result = result  # what the double reports; for ``enforced`` the gate really runs
        self.finish_result = finish_result  # what ``finish`` reports after a run that really happened
        self.reason = reason
        self.starts: list[tuple[str, Path]] = []
        self.finished: list = []

    def probe(self) -> tuple[str, str]:
        return "test-double", ""

    def start(self, proof: str, area, hole=None) -> _DoubleIsolation:
        self.starts.append((proof, Path(area.scratch)))
        return _DoubleIsolation(self, proof, area)


class LeakyBoundary(StubBoundary):
    """The real gate, the real canary placement and the real canary check, with no sandbox.

    A hostile test really writes its Sentinel, and ``finish`` reports ``compromised``.
    """

    check_canaries = True


# --- small readers --------------------------------------------------------------------------

def tree_files(root: Path) -> set[str]:
    """Repo-relative POSIX paths of every file under ``root`` (the top-level ``.git`` left out)."""
    out: set[str] = set()
    for current, dirs, names in os.walk(root):
        rel = Path(current).relative_to(root)
        if not rel.parts:
            dirs[:] = [d for d in dirs if d != ".git"]
            names = [n for n in names if n != ".git"]
        for n in names:
            out.add((rel / n).as_posix())
    return out
