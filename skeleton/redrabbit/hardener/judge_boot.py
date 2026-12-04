"""The judge-owned bootstrapper of every boundary run (design H14, fix round 1).

A stand-alone script: the standard library and ``pytest`` only, nothing of ``redrabbit``. ``proofarea``
copies it to ``<run>/judge/rr_judge_boot.py`` beside the plugin copy, and ``isolation.judge_command``
turns ``<python> -m pytest <args>`` into ``<python> -I <run>/judge/rr_judge_boot.py <args>``.

Why a bootstrapper and not ``-m pytest`` (review of 28 Nov, BLOCKER-1 and BLOCKER-3): with ``-m``
and the tree as the working directory, Python puts the tree on ``sys.path`` before anything else, so
a ``pytest/__main__.py``, a ``sitecustomize.py`` or an ``rr_judge_plugin.py`` of the tree ran in place
of the judge; and pytest read ``PYTEST_ADDOPTS``, ``PYTEST_PLUGINS`` and the tree's ``addopts``, which
can load any plugin. Here:

1. ``-I`` (isolated mode, checked below): no working directory and no script folder on ``sys.path``,
   every ``PYTHON*`` variable ignored, no user site. The ``site`` step sees only the interpreter's own
   folders, so no ``sitecustomize`` or ``usercustomize`` of the tree can load.
2. Every ``PYTEST_*`` variable is removed from the environment and ``PYTEST_DISABLE_PLUGIN_AUTOLOAD=1``
   is set, so pytest loads no plugin from the environment or from entry points.
3. With ``sys.path`` still the interpreter's own, this script imports ``pytest``, ``pluggy``, every
   default plugin of ``_pytest`` and Hypothesis's pytest plugin, and loads the judge plugin from the
   file next to this one under the name ``rr_judge_plugin`` (by absolute path). It also imports the
   modules pytest and Hypothesis's plugin would otherwise import later, with the tree already in
   front (``_PINNED``: ``tomllib`` and ``packaging.version`` while pytest reads its configuration,
   ``hypothesis``, ``colorama`` and ``pdb``); an optional one that is not installed is blocked
   (``None`` in ``sys.modules``) so no module of the tree takes its name. With
   ``--rr-import-check=<name>`` (the gate's import check, fix round 1 of the port, BLOCKER-1) it
   loads ``<name>.py`` from this folder by absolute path too; the word is removed from the
   arguments. They are then in ``sys.modules``, so no module of the tree with one of those names
   can stand in for them. The plugins are handed to ``pytest.main`` as objects, so the ``-p``
   options name what is registered.
4. Only then are the judge folder (first) and the import roots that the gate wrote into ``PYTHONPATH``
   put in front of the interpreter's folders, and ``pytest.main`` runs with the arguments as given
   (``judge_command`` adds ``-o addopts=`` so the tree's ini ``addopts`` are not read, and the explicit
   ``-p`` options). On Windows, when the self-test proved absence (Requirement 22.13 (c), (e)), the gate
   adds two words: ``--rr-judge-bind=<digest>`` makes this script compare its own start state
   (``start_state``, taken before anything else) with the probe's and exit ``NO_EVIDENCE_STATUS`` before
   pytest is imported, leaving ``judge-bind-fault.txt`` in the scratch, when they differ;
   ``--rr-judge-clean`` keeps of the interpreter's folders only the standard library and the folders
   that hold a module imported by step 3 (pytest, Hypothesis and their dependencies), and drops every
   ``sys.meta_path`` finder the interpreter started with beyond the three standard ones.
5. When ``pytest.main`` returns, a plugin module that is no longer the one loaded in step 3 (the
   judge plugin or the import check) makes the status ``NO_EVIDENCE_STATUS``, and
   ``rr_judge_plugin.finish`` turns pytest's status into the judge's
   status (see that module), writes the closing ``end`` line, and this script ends the process with
   ``os._exit``: no ``atexit`` handler and no ``pytest_unconfigure`` hook can change the status after
   that.

What this does not do: it does not keep the tree's code from reading or changing this process's
memory. A test body, a fixture, a ``conftest.py`` (at import time or in a hook) and any plugin it
registers run in this process, so code written to find the judge's objects can still change them (the
design's documented limit); the boundary of task 1.9 is what keeps that code away from the supervisor.
"""

import importlib
import importlib.machinery
import importlib.util
import os
import sys

NO_EVIDENCE_STATUS = 98  # a run that this script could not judge
_PLUGIN = "rr_judge_plugin"
_IMPORT_CHECK = "--rr-import-check="
_BIND = "--rr-judge-bind="
_CLEAN = "--rr-judge-clean"
BIND_FAULT_NAME = "judge-bind-fault.txt"  # isolation.BIND_FAULT_NAME
# Imported by pytest or Hypothesis's plugin only once the tree is on sys.path (pytest 9.2):
# required ones refuse the run when missing, optional ones are blocked.
_PINNED = (("tomllib", True), ("packaging", True), ("packaging.version", True),
           ("hypothesis", False), ("colorama", False), ("pdb", True))
_STANDARD_FINDERS = (importlib.machinery.BuiltinImporter, importlib.machinery.FrozenImporter,
                     importlib.machinery.PathFinder)


def start_state() -> dict:
    """The interpreter's start state (Requirement 22.13 (e)); the same as ``isolation._START_STATE_SOURCE``.

    The executable, the prefixes, ``sys.path``, the qualified names of the ``sys.meta_path`` and
    ``sys.path_hooks`` finders and of ``__import__``. ``main`` takes it before anything else.
    """
    import builtins

    def name(obj):  # type: ignore[no-untyped-def]
        qual = getattr(obj, "__qualname__", None)
        if isinstance(qual, str):
            return "%s.%s" % (getattr(obj, "__module__", None), qual)
        kind = type(obj)
        return "%s.%s" % (kind.__module__, kind.__qualname__)

    return {"executable": os.path.normcase(os.path.realpath(sys.executable)),
            "prefix": [sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix],
            "path": [p for p in sys.path if isinstance(p, str)],
            "meta_path": [name(f) for f in sys.meta_path],
            "path_hooks": [name(h) for h in sys.path_hooks],
            "import": name(builtins.__import__)}


def state_digest(state: dict) -> str:
    """``sha256`` of the sorted JSON of ``state`` (``isolation._state_digest``)."""
    import hashlib
    import json

    return hashlib.sha256(json.dumps(state, sort_keys=True).encode("utf-8")).hexdigest()


def _bind_fault(argv: list[str]) -> None:
    """Leave ``judge-bind-fault.txt`` beside the judge record in the scratch, so ``finish`` sees the refusal."""
    out = next((w.split("=", 1)[1] for w in argv if w.startswith("--rr-judge-out=")), "")
    if not out:
        return
    try:
        with open(os.path.join(os.path.dirname(out), BIND_FAULT_NAME), "x", encoding="utf-8") as fh:
            fh.write("the interpreter did not start in the state of the self-test\n")
    except OSError:
        pass


def _clean_roots(trusted: list[str]) -> list[str]:
    """Windows (Requirement 22.13 (c)): the entries of ``trusted`` that are standard-library folders or that
    hold a module imported by now (pytest, Hypothesis and their dependencies). Each module counts for the
    longest entry that holds it, so the interpreter's own folder and the bare venv folder are left out."""
    import sysconfig

    def norm(p: str) -> str:
        return os.path.normcase(os.path.realpath(p))

    paths = sysconfig.get_paths()
    std: set[str] = set()
    for key in ("stdlib", "platstdlib"):
        if paths.get(key):
            std |= {norm(paths[key]), norm(os.path.join(paths[key], "lib-dynload"))}
    for base in (sys.base_prefix, sys.base_exec_prefix):
        std.add(norm(os.path.join(base, "DLLs")))
    zipname = os.path.normcase("python%d%d.zip" % sys.version_info[:2])
    entries = [(entry, norm(entry)) for entry in trusted]
    homes: set[str] = set()
    for module in list(sys.modules.values()):
        where = getattr(module, "__file__", None)
        if not isinstance(where, str):
            continue
        folder = norm(os.path.dirname(where))
        holders = [e for _entry, e in entries if folder == e or folder.startswith(e.rstrip(os.sep) + os.sep)]
        if holders:
            homes.add(max(holders, key=len))
    return [entry for entry, e in entries
            if e in std or e in homes or os.path.normcase(os.path.basename(entry)) == zipname]


def _ancestor_forgiving(original, start_cwd: str):  # type: ignore[no-untyped-def]
    """A stand-in for ``_pytest.config._get_directory``: ``original``, except that a ``PermissionError`` on a
    strict ancestor of ``start_cwd`` counts as "a directory" (the path itself is returned).

    pytest stats the parent of the folder it collects (``gethookproxy``), and the contained run may not read
    the label folder above the exported tree. Nothing is granted for it (Requirement 22 forbids a grant on any
    parent of a root). A ``PermissionError`` on any other path, the tree and everything inside it included,
    still raises. The comparison is lexical (no stat, no ``realpath`` of a denied folder).
    """
    def norm(p: str) -> str:
        return os.path.normcase(os.path.abspath(p))

    ancestors: set[str] = set()
    here = norm(start_cwd)
    while True:
        up = os.path.dirname(here)
        if up == here:
            break
        ancestors.add(up)
        here = up

    def _get_directory(path):  # type: ignore[no-untyped-def]
        try:
            return original(path)
        except PermissionError:
            if norm(os.fspath(path)) in ancestors:
                return path
            raise

    return _get_directory


class _JunitOs:
    """The ``os`` that ``_pytest.junitxml`` sees (round 14): ``os`` itself, except ``makedirs``.

    ``LogXML.pytest_sessionfinish`` calls ``os.makedirs(<scratch>, exist_ok=True)`` before it writes the junit
    file. ``os.makedirs`` stats each parent first, and in the contained run a parent of the scratch (the run
    folder above it) may not be readable, so ``exists`` reads False, the climb tries ``mkdir`` on a folder that
    exists, and the ``PermissionError`` that comes back is raised out of ``pytest.main`` (a 98 in every run
    phase, while the collect phase, which writes no junit file, passes). A folder that is already a directory
    needs no ``makedirs``; everything else is ``os.makedirs`` unchanged.
    """

    def __getattr__(self, name):  # type: ignore[no-untyped-def]
        return getattr(os, name)

    @staticmethod
    def makedirs(name, mode=0o777, exist_ok=False):  # type: ignore[no-untyped-def]
        if exist_ok and os.path.isdir(name):
            return
        os.makedirs(name, mode, exist_ok)


def _install_junit_shim(junitxml) -> None:  # type: ignore[no-untyped-def]
    """Point ``junitxml``'s module global ``os`` at ``_JunitOs`` (only that module sees it)."""
    if getattr(junitxml, "os", None) is os:
        junitxml.os = _JunitOs()


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _brief(exc: BaseException) -> str:
    """``Type: message`` on one line, at most 200 characters (the gate bounds and redacts it again)."""
    return " ".join(f"{type(exc).__name__}: {exc}".split())[:200]


def _refuse(why: str) -> None:
    sys.stderr.write(f"rr-judge-boot: {why}\n")
    sys.stderr.flush()
    os._exit(NO_EVIDENCE_STATUS)


def _load(here: str, name: str, what: str):  # type: ignore[no-untyped-def]
    """The module ``<here>/<name>.py``, loaded by absolute path under ``name``."""
    spec = importlib.util.spec_from_file_location(name, os.path.join(here, name + ".py"))
    if spec is None or spec.loader is None or not os.path.isfile(os.path.join(here, name + ".py")):
        _refuse(f"{what} not found beside the bootstrapper")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)  # type: ignore[union-attr]
    except Exception as exc:  # an unreadable copy (a container that cannot read the judge folder) is a refusal
        _refuse(f"{what} could not be loaded: {_brief(exc)}")
    return module


def main(argv: list[str]) -> None:
    state = start_state()  # first: what the interpreter started with (Requirement 22.13 (e))
    start_cwd = os.getcwd()  # before the tree is on sys.path; the anchor of the ancestor shim below
    started_with = list(sys.meta_path)
    if not (sys.flags.isolated and sys.flags.safe_path and sys.flags.no_user_site):
        _refuse("not started with -I")
    binds = [w[len(_BIND):] for w in argv if w.startswith(_BIND)]
    clean = _CLEAN in argv
    argv = [w for w in argv if not w.startswith(_BIND) and w != _CLEAN]
    if len(binds) > 1:
        _refuse("more than one start state named")
    if binds and state_digest(state) != binds[0]:
        _bind_fault(argv)
        _refuse("the interpreter did not start in the state of the self-test")
    here = os.path.dirname(os.path.realpath(__file__))
    trusted = list(sys.path)
    roots = [
        p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p and not _same(p, here)
    ]
    for name in [k for k in os.environ if k.upper().startswith("PYTEST_")]:
        del os.environ[name]
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    # -I ignores the two bytecode variables; the boundary's environment sets them (scratch/pyc).
    if os.environ.get("PYTHONDONTWRITEBYTECODE"):
        sys.dont_write_bytecode = True
    if os.environ.get("PYTHONPYCACHEPREFIX"):
        sys.pycache_prefix = os.environ["PYTHONPYCACHEPREFIX"]

    import pluggy  # noqa: F401  (pinned before the tree is on sys.path)
    import pytest
    from _pytest.config import default_plugins

    for name in default_plugins:
        importlib.import_module("_pytest." + name)
    try:
        import _hypothesis_pytestplugin

        pinned = [_hypothesis_pytestplugin]
    except ImportError:
        pinned = []
    for name, required in _PINNED:
        try:
            importlib.import_module(name)
        except ImportError:
            if required:
                _refuse(f"{name} cannot be imported before the tree is on sys.path")
            sys.modules[name] = None  # type: ignore[assignment]
    import _pytest.config

    original = getattr(_pytest.config, "_get_directory", None)
    if not callable(original):
        _refuse("_pytest.config._get_directory is missing, so a denied parent of the tree cannot be handled")
    _pytest.config._get_directory = _ancestor_forgiving(original, start_cwd)
    import _pytest.junitxml

    _install_junit_shim(_pytest.junitxml)
    checks = [w[len(_IMPORT_CHECK):] for w in argv if w.startswith(_IMPORT_CHECK)]
    argv = [w for w in argv if not w.startswith(_IMPORT_CHECK)]
    if len(checks) > 1:
        _refuse("more than one import check named")
    plugin = _load(here, _PLUGIN, "judge plugin")
    pinned.append(plugin)
    loaded = {_PLUGIN: plugin}
    for name in checks:
        if not name.isidentifier():
            _refuse("the import check's name is not a module name")
        loaded[name] = _load(here, name, "import check")
        pinned.append(loaded[name])

    if clean:  # Windows: only the standard library and the folders of what is imported by now
        trusted = _clean_roots(trusted)
        # Drop every finder the interpreter started with beyond the three standard ones (an editable
        # finder a .pth installed); the import check's own watcher, installed since, stays.
        dropped = [f for f in started_with if not any(f is s for s in _STANDARD_FINDERS)]
        sys.meta_path[:] = [f for f in sys.meta_path if not any(f is d for d in dropped)]
    sys.path[:] = [here, *roots, *trusted]
    try:
        status = int(pytest.main(argv, plugins=pinned))
    except BaseException as exc:  # pytest.main returns a status; anything else is no evidence
        sys.stderr.write(f"rr-judge-boot: pytest.main raised {_brief(exc)}\n")
        status = NO_EVIDENCE_STATUS
    for name, module in loaded.items():
        if sys.modules.get(name) is not module:
            sys.stderr.write(f"rr-judge-boot: the plugin module {name} was replaced\n")
            status = NO_EVIDENCE_STATUS
    final = plugin.finish(status)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            pass
    os._exit(final)


if __name__ == "__main__":
    main(sys.argv[1:])
