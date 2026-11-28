"""Pytest plugin the gate copies into its scratch folder (see ``redrabbit.importcheck``).

It runs inside the test process, so it only ever sees imports made by that process: a
child process a test starts with its own import path is not covered. At
``pytest_collection_finish`` it checks the top-level names the gate listed (``packages``
and ``declared``), from ``sys.modules`` when the tests already imported them, else with
``importlib.util.find_spec``, which imports nothing. At ``pytest_sessionfinish`` it checks
every module the worktree holds (matched by file content, so an undetected layout or a
namespace package is still caught) against both ``sys.modules`` and the origins recorded
by a ``sys.meta_path`` watcher installed the moment this plugin is imported. The watcher
records each import's origin as it happens, so a module the tests imported from outside
and then removed from ``sys.modules`` (or that a ``conftest`` popped before the session
finish) is still refused. The first refusal stops the run; the report is written once,
first-write-wins, so a later session cannot replace the answer of the run being judged. A
module with no location counts as unknown, not as outside, and ``__main__`` is skipped.
The plugin depends only on the standard library and pytest.

Limit: the check runs in the same process as the project's code. A hostile ``conftest`` or
session fixture can read this plugin's module globals from ``sys.modules`` and mutate them
(clear the held set, or change the package list). That in-process self-tampering is out of
scope; the watcher and the random names stop the accidental and *timing* cases, not an
attacker running code after the plugin has loaded.
"""

import importlib.abc
import importlib.util
import json
import os
import sys

import pytest

def _load_settings(path):
    """The plugin's settings; ``held`` is turned into a frozenset for O(1) membership.

    ``held`` arrives as a JSON list (sets are not JSON-serialisable), and the
    session-finish check tests every name in ``sys.modules`` against it, so leaving it
    a list would make each of those tests a linear scan.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            settings = json.load(fh)
    except (OSError, ValueError):
        return {}
    if "held" in settings:
        settings["held"] = frozenset(settings["held"])
    return settings


_SETTINGS = _load_settings(os.path.splitext(os.path.abspath(__file__))[0] + ".json")

# Path components that are never the project's own importable code, mirroring the
# engine's held-path exclusions (docs/build/dist/vendored folders) so a module that
# resolves to a *copy inside the worktree* (for example ``build/lib/pkg``) is not
# accepted as the source file.
_NON_SOURCE_COMPONENTS = frozenset({
    "docs", "doc", "build", "dist", "site-packages",
    "vendor", "vendored", "_vendor", "third_party",
    "__pycache__", ".git", "node_modules", ".venv", "venv", ".tox",
    ".pytest_cache", ".mypy_cache", ".hypothesis",
})

# name -> origin, filled by the watcher as imports happen. A name that is imported more
# than once keeps its last origin, which is exactly what the refusal needs: the location
# the project's code was finally imported from.
_IMPORT_ORIGINS: dict[str, str] = {}


class _OriginWatcher(importlib.abc.MetaPathFinder):
    """Delegates ``find_spec`` to the finders that were already on ``sys.meta_path`` and
    records each spec's origin, without changing what gets imported."""

    def find_spec(self, fullname, path=None, target=None):
        for finder in sys.meta_path:
            if finder is self:
                continue
            if not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(fullname, path, target)
            if spec is not None:
                origin = getattr(spec, "origin", None)
                if isinstance(origin, str):
                    _IMPORT_ORIGINS[fullname] = origin
                return spec
        return None


sys.meta_path.insert(0, _OriginWatcher())


def _inside(path, root):
    real = os.path.normcase(os.path.realpath(path))
    try:
        return os.path.commonpath([real, root]) == root
    except ValueError:
        return False


def _source_location(name, path, root):
    """True when ``path`` is inside the worktree and not a copy under a non-source folder.

    ``path`` is the location a held module ``name`` resolved to. Inside the worktree a
    non-source folder component (``build``, ``dist``, ``docs``, a vendored folder) marks a
    copy only when it sits *above* the module's own path — the tail of the location that
    spells out ``name``'s dotted components plus its file. So a package whose own name is
    ``build`` (``src/build/__init__.py``) is not a copy, and neither is a ``pkg.build``
    submodule, while a ``build/lib/pkg`` copy of a held ``pkg`` is refused.
    """
    real = os.path.normcase(os.path.realpath(path))
    try:
        if os.path.commonpath([real, root]) != root:
            return False
    except ValueError:
        return False
    rel = os.path.relpath(real, root).replace(os.sep, "/")
    comps = [c.casefold() for c in rel.split("/") if c]
    base = [c.casefold() for c in name.split(".")]
    # The tail that spells out name's own file: .../base/__init__.py (a package) or
    # .../base[:-1]/base[-1].py (a module). Everything before it is the offset, and a
    # non-source component in the offset marks a copy.
    pkg_tail = base + ["__init__.py"]
    mod_tail = base[:-1] + [base[-1] + ".py"] if base else []
    if len(comps) >= len(pkg_tail) and comps[-len(pkg_tail):] == pkg_tail:
        offset = comps[: len(comps) - len(pkg_tail)]
    elif mod_tail and len(comps) >= len(mod_tail) and comps[-len(mod_tail):] == mod_tail:
        offset = comps[: len(comps) - len(mod_tail)]
    else:
        # The location does not spell out name's path (a namespace directory, or an
        # unusual location): treat the whole path as the offset.
        offset = comps
    return not any(c in _NON_SOURCE_COMPONENTS for c in offset)


def write_report(report_path, outside):
    """Write the report once; later sessions cannot overwrite it. True when written."""
    try:
        fh = open(report_path, "x", encoding="utf-8")
    except FileExistsError:
        return False
    with fh:
        json.dump({"outside": outside}, fh)
    return True


def _locations(name):
    """``(found, paths)`` for one top-level name; paths are empty for a module with no
    location, which counts as unknown rather than outside."""
    module = sys.modules.get(name)
    if module is not None:
        return True, _module_locations(module)
    spec = importlib.util.find_spec(name)
    if spec is None:
        return False, []
    if spec.origin and spec.has_location:
        return True, [spec.origin]
    return True, [str(p) for p in (spec.submodule_search_locations or ())]


def _outside():
    """The listed names that resolve outside the worktree (the collection-time check)."""
    if not _SETTINGS:
        return []
    root = os.path.normcase(os.path.realpath(_SETTINGS["worktree"]))
    outside = []
    for name in [*_SETTINGS.get("packages", ()), *_SETTINGS.get("declared", ())]:
        if name == "__main__":
            continue
        try:
            found, paths = _locations(name)
        except Exception as exc:  # a finder failed, so the location is unknown
            outside.append([name, f"an unknown location ({type(exc).__name__}: {exc})"])
            continue
        if not found or not paths:  # missing or no location: unknown, not outside
            continue
        elsewhere = [p for p in paths if not _source_location(name, p, root)]
        if elsewhere:
            outside.append([name, os.pathsep.join(elsewhere)])
    return outside


def _module_locations(module):
    """The location of a module: its ``__file__`` when it has one, else its
    ``__spec__.origin``, and only for a namespace package (neither set) its ``__path__``.
    A regular package is judged by its ``__init__.py``, not its ``__path__``, so an
    ``extend_path`` namespace that also serves an installed dependency is not refused
    just because its path spans two locations.
    """
    origin = getattr(module, "__file__", None)
    if isinstance(origin, str):
        return [origin]
    spec = getattr(module, "__spec__", None)
    spec_origin = getattr(spec, "origin", None)
    if isinstance(spec_origin, str):
        return [spec_origin]
    return [str(p) for p in getattr(module, "__path__", ()) if isinstance(p, str)]


def _held(name):
    """True when the worktree holds a file at ``name``'s module path, however deep.

    A top-level name that is a standard-library module is never held: ``click/types.py``
    implies ``click.types``, not a project module called ``types`` shadowing the stdlib.
    """
    held = _SETTINGS.get("held", ())
    if not held:
        return None
    top = name.split(".", 1)[0]
    if top in sys.stdlib_module_names:
        return False
    base = "/".join(name.split(".")).casefold()
    return (base + ".py") in held or (base + "/__init__.py") in held


def _outside_at_session_finish():
    """Every held module (top-level and submodule) that resolved outside the worktree.

    Checks ``sys.modules`` for the modules still present, then the watcher's record for
    modules imported from outside and since removed, so a timing attack that deletes the
    module before this hook runs is still refused.
    """
    if not _SETTINGS:
        return []
    root = os.path.normcase(os.path.realpath(_SETTINGS["worktree"]))
    outside: list[list[str]] = []
    seen: set[str] = set()
    for name, module in list(sys.modules.items()):
        if name == "__main__" or not isinstance(name, str):
            continue
        if not _held(name):
            continue
        try:
            locs = _module_locations(module)
        except Exception:
            continue
        if not locs:  # no location: unknown, not outside
            continue
        elsewhere = [p for p in locs if not _source_location(name, p, root)]
        if elsewhere:
            seen.add(name)
            outside.append([name, os.pathsep.join(elsewhere)])
    # Imports the watcher saw happen, including ones since removed from sys.modules.
    for name, origin in _IMPORT_ORIGINS.items():
        if name == "__main__" or not isinstance(name, str) or name in seen:
            continue
        if not _held(name):
            continue
        if origin and not _source_location(name, origin, root):
            seen.add(name)
            outside.append([name, origin])
    return outside


def _leave_environment():
    """Drop this plugin from ``PYTEST_PLUGINS`` so the tests and their children see the original."""
    plugin = _SETTINGS.get("plugin")
    if not plugin:
        return
    names = [n for n in os.environ.get("PYTEST_PLUGINS", "").split(",") if n.strip()]
    kept = [n for n in names if n.strip() != plugin]
    if kept:
        os.environ["PYTEST_PLUGINS"] = ",".join(kept)
    else:
        os.environ.pop("PYTEST_PLUGINS", None)


@pytest.hookimpl(tryfirst=True)
def pytest_collection_finish(session):
    _leave_environment()
    outside = _outside()
    if outside:
        write_report(_SETTINGS["report"], outside)
        found = "; ".join(f"{name!r} from {where}" for name, where in outside)
        pytest.exit(f"redrabbit: project imports resolve outside the worktree: {found}",
                    returncode=4)


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session, exitstatus):
    # The run is already over; write what the content check found. A refusal is read by
    # the gate from the report, so no exit code is forced here. When
    # ``pytest_collection_finish`` already wrote a refusal this write is skipped.
    write_report(_SETTINGS["report"], _outside_at_session_finish())
