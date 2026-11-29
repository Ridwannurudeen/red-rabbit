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
   ``-p`` options).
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
import importlib.util
import os
import sys

NO_EVIDENCE_STATUS = 98  # a run that this script could not judge
_PLUGIN = "rr_judge_plugin"
_IMPORT_CHECK = "--rr-import-check="
# Imported by pytest or Hypothesis's plugin only once the tree is on sys.path (pytest 9.2):
# required ones refuse the run when missing, optional ones are blocked.
_PINNED = (("tomllib", True), ("packaging", True), ("packaging.version", True),
           ("hypothesis", False), ("colorama", False), ("pdb", True))


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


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
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def main(argv: list[str]) -> None:
    if not (sys.flags.isolated and sys.flags.safe_path and sys.flags.no_user_site):
        _refuse("not started with -I")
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

    sys.path[:] = [here, *roots, *trusted]
    try:
        status = int(pytest.main(argv, plugins=pinned))
    except BaseException as exc:  # pytest.main returns a status; anything else is no evidence
        sys.stderr.write(f"rr-judge-boot: pytest.main raised {type(exc).__name__}\n")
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
