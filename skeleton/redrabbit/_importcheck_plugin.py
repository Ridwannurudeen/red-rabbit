"""Pytest plugin the gate copies into its scratch folder (see ``redrabbit.importcheck``).

It runs inside the test process, so it only ever sees imports made by that process: a
child process a test starts with its own import path is not covered. At
``pytest_collection_finish`` it locates the top-level names the gate listed without
importing them, and checks the complete origin history of every held module. The same
history is checked at ``pytest_sessionfinish``. Finder results, namespace portions,
cached imports and loader execution contribute observations. Paths are classified when
observed, by file identity (`st_dev` and `st_ino` from the native stat function,
compared with the identities of the worktree's files that the gate recorded before the run, see
`ORIGIN_CHECK`), so re-imports, changed working directories, retargeted links and rebound
`os.path` helpers cannot erase an outside origin. State and hook dependencies are captured privately and reused on
reload. The first refusal stops the run; the report is written once,
first-write-wins, so a later session cannot replace the answer of the run being judged. A
module with no location counts as unknown, not as outside, and ``__main__`` is skipped.
The plugin depends only on the standard library and pytest.

Role (Requirement 22.13, round 4): this plugin is a veto and nothing more. Its silence never grants an
answer: the gate answers ESCAPED only when the boundary is enforced, the exit is green and the plugin
raised no veto, and a missing or malformed report is DID_NOT_RUN. It cannot decide the question alone,
because test code in the same interpreter can rebind whatever the plugin reads (three review rounds each
found a new name to rebind). Two measures outside this process close what it cannot: on Linux the
sandbox covers every copy of a held name that exists outside the tree with an empty folder or
``/dev/null`` (``isolation.held_masks``, ``isolation_linux._mask``; Landlock then forbids the test to
unmount it), and the Attempt_Check refuses before any run a test that could write a copy itself
(``hardener/bodycheck.py``: ``exec``, ``eval``, ``compile``, ``__import__``, ``importlib``, writes to
``sys.path`` and ``sys.modules``, file writes and the rest).

Layers (Requirement 22.13): Linux has two layers against a copy of a held module outside the tree, the OS
mask and the body allowlist. Windows has one layer, proved absence plus the body allowlist: there is no mask,
no ACL change and no AppContainer change for this. The judged pytest runs in isolated mode with its import
roots limited to the standard library, the tree, the judge folder and the folders of pytest, Hypothesis and
their dependencies (``judge_boot.py --rr-judge-clean``); the self-test probe proves that no held name is
reachable from any import root, ``.pth`` folder, editable finder or ``sys.meta_path`` finder the interpreter
starts with (a hit is DID_NOT_RUN); and the self-test is bound to the run (``--rr-judge-bind``). Only then do
the facts say ``enforced`` with the reason ``no-outside-copy`` (``isolation.NO_OUTSIDE_COPY``). A Windows run
whose absence was not proven carries ``isolation.OUTSIDE_COPY_NOT_ENFORCED``; there this check is a
best-effort veto and the answer does not count for the merge rule (``isolation.counts_for_merge``).

Limit: Python code in the same interpreter has no security boundary from this plugin.
Direct global replacement cannot clear the private history, but reflective modification
of closures/functions, forged location metadata before any observation, direct use of
objects without an import, and tampering with the report or pytest itself still require
an independent process boundary. This check does not authenticate arbitrary code objects.
"""

import builtins
import importlib.abc
import importlib.util
import json
import os
import sys
from types import MappingProxyType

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

# The origin check reads no state that Python code in the test process can rebind: it asks the
# operating system which file a module came from (``st_dev`` and ``st_ino``, through the stat
# function of ``nt`` or ``posix`` taken here, when the plugin loads) and compares that with the
# identities of the worktree's files that the gate recorded before the run (the ``identities``
# setting). ``os.path.realpath``, ``os.readlink``, ``os.stat`` and ``os.path`` text are never
# consulted to classify an origin (Requirement 22.13; ``isolation.py`` looks for this line).
ORIGIN_CHECK = "identity"

_NATIVE_STAT = sys.modules["nt" if os.name == "nt" else "posix"].stat


def _identity(path, _stat=_NATIVE_STAT):
    """``(st_dev, st_ino)`` of the file ``path`` leads to (links followed by the kernel)."""
    found = _stat(path)
    return found.st_dev, found.st_ino


def _source_location(name, rel, _non_source=_NON_SOURCE_COMPONENTS, _len=len):
    """True when ``rel`` (the worktree-relative, ``/``-separated place the gate recorded for a
    file) is not a copy under a non-source folder.

    ``rel`` is the recorded location of the file a held module ``name`` came from. A
    non-source folder component (``build``, ``dist``, ``docs``, a vendored folder) marks a
    copy only when it sits *above* the module's own path, the tail of the location that
    spells out ``name``'s dotted components plus its file. So a package whose own name is
    ``build`` (``src/build/__init__.py``) is not a copy, and neither is a ``pkg.build``
    submodule, while a ``build/lib/pkg`` copy of a held ``pkg`` is refused.
    """
    comps = [c.casefold() for c in rel.split("/") if c and c != "."]
    base = [c.casefold() for c in name.split(".")]
    # The tail that spells out name's own file: .../base/__init__.py (a package) or
    # .../base[:-1]/base[-1].py (a module). Everything before it is the offset, and a
    # non-source component in the offset marks a copy.
    pkg_tail = base + ["__init__.py"]
    mod_tail = base[:-1] + [base[-1] + ".py"] if base else []
    if _len(comps) >= _len(pkg_tail) and comps[-_len(pkg_tail):] == pkg_tail:
        offset = comps[: _len(comps) - _len(pkg_tail)]
    elif mod_tail and _len(comps) >= _len(mod_tail) and comps[-_len(mod_tail):] == mod_tail:
        offset = comps[: _len(comps) - _len(mod_tail)]
    elif base and _len(comps) >= _len(base) and comps[-_len(base):] == base:
        offset = comps[: _len(comps) - _len(base)]
    else:
        # The location does not spell out name's path (a namespace directory, or an
        # unusual location): treat the whole path as the offset.
        offset = comps
    for c in offset:  # a plain loop: no rebindable builtin on the decision path
        if c in _non_source:
            return False
    return True

def write_report(report_path, outside, _open=open, _dump=json.dump):
    """Write the report once; later sessions cannot overwrite it. True when written."""
    try:
        fh = _open(report_path, "x", encoding="utf-8")
    except FileExistsError:
        return False
    with fh:
        _dump({"outside": outside}, fh)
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


def _spec_locations(spec, namespace=True,
                    _file_loaders=(importlib.machinery.SourceFileLoader,
                                   importlib.machinery.SourcelessFileLoader,
                                   importlib.machinery.ExtensionFileLoader),
                    _isinstance=isinstance, _getattr=getattr, _str=str):
    """Independent spec and file-loader locations, or namespace search locations."""
    paths = []
    origin = _getattr(spec, "origin", None)
    if _isinstance(origin, _str) and origin not in ("", "built-in", "frozen"):
        paths.append(origin)
    loader = _getattr(spec, "loader", None)
    if _isinstance(loader, _file_loaders):
        path = loader.path
        if _isinstance(path, _str) and path not in paths:
            paths.append(path)
    if namespace and not paths:
        paths.extend(_str(p) for p in (_getattr(spec, "submodule_search_locations", ()) or ()))
    return paths


def _module_locations(module, _module_type=type(sys),
                      _getattribute=type(sys).__getattribute__, _spec_paths=_spec_locations,
                      _isinstance=isinstance, _getattr=getattr, _str=str):
    """Both file and spec evidence, or the search locations of a namespace package.
    A regular package is judged by its ``__init__.py``, not its ``__path__``, so an
    ``extend_path`` namespace that also serves an installed dependency is not refused
    just because its path spans two locations.
    """
    # Reading a LazyLoader module through its override would execute its body.
    namespace = _getattribute(module, "__dict__") if _isinstance(module, _module_type) else None
    origin = namespace.get("__file__") if namespace is not None else _getattr(module, "__file__", None)
    spec = namespace.get("__spec__") if namespace is not None else _getattr(module, "__spec__", None)
    paths = _spec_paths(spec, namespace=False)
    if _isinstance(origin, _str) and origin:
        paths = [origin, *[p for p in paths if p != origin]]
    if paths:
        # A regular package's search path can legitimately include unheld dependencies.
        return paths
    paths = _spec_paths(spec)
    search = namespace.get("__path__", ()) if namespace is not None else _getattr(module, "__path__", ())
    for path in search or ():
        if _isinstance(path, _str) and path not in paths:
            paths.append(path)
    return paths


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


def _install_check(settings, plugin_name):
    """Keep policy, history and registered hooks independent of module-global writes."""
    for finder in sys.meta_path:
        if getattr(finder, "_redrabbit_origin_plugin", None) == plugin_name:
            return finder.hooks()

    system = sys
    environment = os.environ
    imports = importlib
    builtin_module = builtins
    show = os.path.realpath  # display text of a refusal only; never used to classify
    pathsep = os.pathsep
    identity = _identity
    source_location = _source_location
    module_locations = _module_locations
    spec_locations = _spec_locations
    find_spec = importlib.util.find_spec
    resolve_name = importlib.util.resolve_name
    report = write_report
    leave = pytest.exit
    original_import = builtins.__import__
    original_importlib_import = importlib.__import__
    original_import_module = importlib.import_module
    getframe = sys._getframe
    module_type = type(sys)
    module_getattribute = module_type.__getattribute__
    is_instance = isinstance
    as_tuple = tuple
    as_sorted = sorted
    span = range
    stdlib = frozenset(sys.stdlib_module_names)
    names = frozenset([*settings.get("packages", ()), *settings.get("declared", ())])
    held = set()
    for path in settings.get("held", ()):
        parts = path.removesuffix(".py").split("/")
        if parts[-1] == "__init__":
            parts.pop()
        held.add(".".join(parts))
    held = frozenset(held)
    # Every observed origin: name -> {shown text: (identity or None, failure or None)}. The verdict
    # is recomputed from this history, so it does not depend on the moment of the observation.
    seen: dict[str, dict[str, tuple]] = {}
    recorded: dict[tuple[int, int], list[str]] = {}
    for dev, ino, rel in settings.get("identities", ()):
        recorded.setdefault((dev, ino), []).append(rel)
    report_path = settings.get("report")
    plugin = settings.get("plugin")
    origins: dict[str, frozenset[str]] = {}
    refused: dict[str, frozenset[str]] = {}
    active = bool(settings)
    owner = None
    audit_ready = False
    audit_token = object()

    def checked(name):
        return (is_instance(name, str) and name != "__main__"
                and (name in names or (name.split(".", 1)[0] not in stdlib
                                       and name.casefold() in held)))

    def module_name(module):
        if is_instance(module, module_type):
            return module_getattribute(module, "__dict__").get("__name__")
        return getattr(module, "__name__", None)

    def inside_tree(name, found):
        """True when a recorded worktree file with this identity is a source location of ``name``."""
        for rel in recorded.get(found, ()):
            if source_location(name, rel):
                return True
        return False

    def remember(name, paths):
        if not active or not checked(name):
            return
        for path in paths:
            if not is_instance(path, str) or path in ("", "built-in", "frozen"):
                continue
            failure = None
            found = None
            try:
                found = identity(path)
            except (OSError, ValueError, TypeError) as exc:
                failure = type(exc).__name__
            try:
                shown = show(path)
            except Exception:
                shown = path
            origins[name] = origins.get(name, frozenset()) | {shown}
            seen.setdefault(name, {})[shown] = (found, failure)
            if failure is not None:
                refused[name] = refused.get(name, frozenset()) | {
                    f"{shown} (an unknown location: {failure})"
                }
            elif not inside_tree(name, found):
                refused[name] = refused.get(name, frozenset()) | {shown}

    def observe(name, module):
        if active and checked(name) and module is not None:
            try:
                remember(name, module_locations(module))
            except Exception as exc:
                refused[name] = refused.get(name, frozenset()) | {
                    f"an unknown location ({type(exc).__name__}: {exc})"
                }

    def observe_import(name, result=None, fromlist=()):
        if not active or not isinstance(name, str):
            return
        parts = name.split(".")
        for size in span(1, len(parts) + 1):
            full = ".".join(parts[:size])
            observe(full, system.modules.get(full))
        observe(name, result)
        namespace = module_getattribute(result, "__dict__") if isinstance(result, module_type) else {}
        requested = []
        for item in fromlist or ():
            if item == "*":
                exports = namespace.get("__all__")
                if exports is None:
                    requested.extend(k for k in namespace if not k.startswith("_"))
                elif isinstance(exports, (list, tuple)):
                    requested.extend(exports)
            else:
                requested.append(item)
        for item in requested:
            if isinstance(item, str):
                full = name + "." + item
                observe(full, system.modules.get(full))
                child = namespace.get(item)
                if isinstance(child, module_type):
                    # Reexports such as ``import types; from . import types`` do not
                    # import the held pkg.types file. Registry entries above still
                    # identify modules injected under an actual held import name.
                    observe(module_name(child), child)

    def watch_import(importer):
        def watched(name, globals=None, locals=None, fromlist=(), level=0):
            if not level:
                observe_import(name)
            result = importer(name, globals, locals, fromlist, level)
            full = name
            if level:
                package = globals.get("__package__")
                if package is None:
                    spec = globals.get("__spec__")
                    package = spec.parent if spec is not None else globals["__name__"]
                    if spec is None and "__path__" not in globals:
                        package = package.rpartition(".")[0]
                full = resolve_name("." * level + name, package)
            observe_import(full, fromlist=fromlist, result=result if fromlist else None)
            observe(module_name(result), result)
            return result
        return watched

    watched_import = watch_import(original_import)
    watched_importlib_import = watch_import(original_importlib_import)

    def watched_import_module(name, package=None):
        full = resolve_name(name, package) if name.startswith(".") else name
        observe_import(full)
        result = original_import_module(name, package)
        observe_import(full, result)
        return result

    class _OriginWatcher(importlib.abc.MetaPathFinder):
        _redrabbit_origin_plugin = plugin_name

        def find_spec(self, fullname, path=None, target=None):
            for finder in as_tuple(system.meta_path):
                # A reload reuses this watcher. Separate check installations must not
                # recursively delegate to one another either.
                if getattr(finder, "_redrabbit_origin_plugin", None) is not None:
                    continue
                method = getattr(finder, "find_spec", None)
                if method is None:
                    continue
                spec = method(fullname, path, target)
                if spec is not None:
                    remember(fullname, spec_locations(spec))
                    return spec
            return None

        def hooks(self):
            return pytest_collection_finish, pytest_sessionfinish, history

    watcher = _OriginWatcher()

    def audit(event, args):
        nonlocal audit_ready
        if event == "redrabbit.importcheck" and args == (audit_token,):
            audit_ready = True
            return
        if not active or event != "exec":
            return
        frame = getframe(1)
        if frame.f_code.co_name == "_call_with_frames_removed":
            frame = frame.f_back
        if frame is not None and frame.f_code.co_name == "exec_module":
            module = frame.f_locals.get("module")
            observe(module_name(module), module)

    def outside(locate=False):
        for name, module in as_tuple(system.modules.items()):
            observe(name, module)
        if locate:
            for name in names - {"__main__"}:
                if system.modules.get(name) is not None:
                    continue
                try:
                    spec = find_spec(name)
                    if spec is not None:
                        remember(name, spec_locations(spec))
                except Exception as exc:
                    refused[name] = refused.get(name, frozenset()) | {
                        f"an unknown location ({type(exc).__name__}: {exc})"
                    }
        if active and (watcher not in system.meta_path
                       or builtin_module.__import__ is not watched_import
                       or imports.__import__ is not watched_importlib_import
                       or imports.import_module is not watched_import_module):
            refused["<import check>"] = frozenset({"the import origin monitor was replaced"})
        if active and not audit_ready:
            refused["<import check>"] = refused.get("<import check>", frozenset()) | {
                "the import origin audit observer was not installed"
            }
        # Reclassify every recorded origin from the stored history, whatever the modules are now.
        verdict = dict(refused)
        for name, places in as_tuple(seen.items()):
            for shown, (found, failure) in as_tuple(places.items()):
                if failure is not None:
                    bad = f"{shown} (an unknown location: {failure})"
                elif inside_tree(name, found):
                    continue
                else:
                    bad = shown
                verdict[name] = verdict.get(name, frozenset()) | {bad}
        return [[name, pathsep.join(as_sorted(paths))] for name, paths in as_sorted(verdict.items())]

    def owns(session):
        nonlocal owner
        if owner is None:
            owner = session
            frame = getframe(1)
            try:
                # A nested pytest.main can register this plugin again before the
                # outer collection finishes. Only the outer registered session owns
                # its report and the lifetime of the import observers.
                while frame is not None:
                    if (frame.f_globals.get("__name__") == "_pytest.main"
                            and frame.f_code.co_name == "wrap_session"):
                        candidate = frame.f_locals["session"]
                        implementations = candidate.config.hook.pytest_collection_finish.get_hookimpls()
                        if any(i.function is pytest_collection_finish for i in implementations):
                            owner = candidate
                    frame = frame.f_back
            finally:
                del frame
        return owner is session

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_collection_finish(session):
        owned = owns(session)
        result = yield
        if not owned:
            return result
        if plugin:
            kept = [n for n in environment.get("PYTEST_PLUGINS", "").split(",")
                    if n.strip() and n.strip() != plugin]
            if kept:
                environment["PYTEST_PLUGINS"] = ",".join(kept)
            else:
                environment.pop("PYTEST_PLUGINS", None)
        found_outside = outside(locate=True)
        if found_outside:
            report(report_path, found_outside)
            found = "; ".join(f"{name!r} from {where}" for name, where in found_outside)
            leave(f"redrabbit: project imports resolve outside the worktree: {found}", returncode=4)
        return result

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_sessionfinish(session, exitstatus):
        nonlocal active
        owned = owns(session)
        try:
            return (yield)
        finally:
            if owned:
                try:
                    if report_path:
                        report(report_path, outside())
                finally:
                    active = False
                    if builtin_module.__import__ is watched_import:
                        builtin_module.__import__ = original_import
                    if imports.__import__ is watched_importlib_import:
                        imports.__import__ = original_importlib_import
                    if imports.import_module is watched_import_module:
                        imports.import_module = original_import_module

    history = MappingProxyType(origins)
    if active:
        system.meta_path.insert(0, watcher)
        builtin_module.__import__ = watched_import
        imports.__import__ = watched_importlib_import
        imports.import_module = watched_import_module
        system.addaudithook(audit)
        system.audit("redrabbit.importcheck", audit_token)
    return pytest_collection_finish, pytest_sessionfinish, history


pytest_collection_finish, pytest_sessionfinish, _IMPORT_ORIGINS = _install_check(_SETTINGS, __name__)
