"""Where the gate's pytest child must import the project's own code from.

Two halves, both judge-owned:

* :func:`source_roots` finds the directories that hold a project's importable code
  besides the project directory itself: a ``src`` folder, or the folders named by
  ``pyproject.toml`` (``[tool.setuptools] package-dir`` and
  ``[tool.setuptools.packages.find] where``) and, only when ``pyproject.toml``
  declares none, their ``setup.cfg`` equivalents. Configuration is only read,
  never executed (``setup.py`` is not run), and a folder outside the worktree never
  qualifies.
* :func:`prepare` writes a small pytest plugin into the gate's scratch folder under a
  random module name, so the target cannot shadow it with a fixed-named module of its
  own. Inside the test process the plugin checks, after collection and again at session
  finish, that every module the tests import whose code the worktree holds resolves
  inside the worktree, and stops the run when one resolves outside it. The gate then
  answers ``DID_NOT_RUN`` with :meth:`ImportCheck.refusal` as the reason: a run that
  imported an installed or original copy tested the wrong code, so it proves nothing.

The check runs inside the test process and only over its own imports. It cannot cover
imports in a child process a test starts with its own import path (for example the
witness runner, or ``python -c "import pkg"`` with a replaced ``PYTHONPATH``), so a
wrong-code import in a child is not refused.
The plugin module name and report path are random, but an in-process attacker can still
discover them from ``sys.modules``, ``sys.path`` and ``PYTEST_PLUGINS`` and could tamper
with the plugin's own state; that in-process tampering is out of scope, and the random
names only stop a project from shadowing the plugin or pre-creating the report *without*
running code the judge owns.
"""

from __future__ import annotations

import configparser
import importlib.machinery
import json
import keyword
import os
import secrets
import shutil
import stat
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from redrabbit.testpaths import is_test_path

__all__ = [
    "PLUGIN_PREFIX",
    "ImportCheck",
    "candidate_names",
    "held_module_paths",
    "prepare",
    "source_roots",
    "tree_identities",
    "with_plugin",
]

PLUGIN_PREFIX = "_redrabbit_import_check"
_PLUGIN_SOURCE = Path(__file__).with_name("_importcheck_plugin.py")
_PROJECT_FILES = ("pyproject.toml", "setup.py")
_MAX_CONFIG_BYTES = 1_048_576  # 1 MiB: hostile configuration must not eat the judge

# Folders the import check never descends into, shared with the gate's own walk.
SKIP_DIRS = frozenset(
    {
        ".git",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        ".tox",
        ".pytest_cache",
        ".mypy_cache",
        ".hypothesis",
    }
)

# File-path components that are never the project's own importable code. The
# planter's source rule already treats docs/doc/build/dist/site-packages the same
# way; ``vendor``, ``vendored``, ``_vendor`` and ``third_party`` are added so a
# vendored copy of a real package (packaging, pluggy, iniconfig, ...) is not
# mistaken for the project's own top-level module.
_NON_SOURCE_DIRS = frozenset(
    {
        "docs",
        "doc",
        "build",
        "dist",
        "site-packages",
        "vendor",
        "vendored",
        "_vendor",
        "third_party",
    }
)


def _inside(path: Path, worktree: Path) -> bool:
    real = os.path.normcase(os.path.realpath(path))
    root = os.path.normcase(os.path.realpath(worktree))
    try:
        return os.path.commonpath([real, root]) == root
    except ValueError:
        return False


def _read_regular(path: Path) -> str | None:
    """The text of a small regular file, or None.

    ``lstat`` (so a symlink, FIFO or device is never opened), a regular-file
    check, and a 1 MiB size cap keep a hostile ``pyproject.toml`` / ``setup.cfg``
    from crashing or hanging the judge.
    """
    try:
        st = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_CONFIG_BYTES:
        return None
    try:
        with open(path, "rb") as fh:
            data = fh.read(_MAX_CONFIG_BYTES + 1)
    except OSError:
        return None
    if len(data) > _MAX_CONFIG_BYTES:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _table(value: object, key: str) -> dict:
    found = value.get(key) if isinstance(value, dict) else None
    return found if isinstance(found, dict) else {}


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return list(value)
    return []


def _pyproject(project: Path) -> dict:
    """``pyproject.toml`` as parsed TOML, or ``{}`` for a missing, non-regular, oversized
    or unparseable file. Any kind of failure (a huge integer, deeply nested arrays, a
    non-UTF-8 byte string) yields ``{}`` rather than raising."""
    data = _read_regular(project / "pyproject.toml")
    if data is None:
        return {}
    try:
        return tomllib.loads(data)
    except Exception:
        return {}


def _setup_cfg(project: Path) -> configparser.ConfigParser:
    """``setup.cfg`` parsed with interpolation off, or an empty parser on any failure."""
    data = _read_regular(project / "setup.cfg")
    parser = configparser.ConfigParser(interpolation=None)
    if data is None:
        return parser
    try:
        parser.read_string(data)
    except Exception:
        return configparser.ConfigParser(interpolation=None)
    return parser


def _cfg_lines(parser: configparser.ConfigParser, section: str, option: str) -> list[str]:
    raw = parser.get(section, option, fallback="")
    return [line.strip() for line in raw.replace(",", "\n").splitlines() if line.strip()]


def _pyproject_dirs(project: Path) -> list[str]:
    """Code folders declared in ``pyproject.toml``, as setuptools reads them."""
    setuptools = _table(_table(_pyproject(project), "tool"), "setuptools")
    dirs: list[str] = _strings(_table(setuptools, "package-dir").get(""))
    dirs += _strings(_table(_table(setuptools, "packages"), "find").get("where"))
    return dirs


def _setup_cfg_dirs(project: Path) -> list[str]:
    """Code folders declared in ``setup.cfg``, as setuptools reads them."""
    cfg = _setup_cfg(project)
    dirs: list[str] = []
    for entry in _cfg_lines(cfg, "options", "package_dir"):
        key, sep, value = entry.partition("=")
        if sep and not key.strip() and value.strip():
            dirs.append(value.strip())
    dirs += _cfg_lines(cfg, "options.packages.find", "where")
    return dirs


def _named_package_dirs(project: Path) -> list[str]:
    """Parent folders of packages a config *names* directly, relative to ``project``.

    A package named at a spot the folder rules above do not read must still be importable
    by name, so the folder that contains its directory counts as a source folder. This is
    the parent of a dotted ``package-dir`` key (``{pkg = 'lib/pkg'}``), a hatch
    ``packages`` path (``['lib/pkg']``), a poetry ``include`` settled under its ``from``
    folder, or a dotted ``setup.cfg`` ``package_dir`` value.
    """
    locations: list[str] = []

    def add(value: str) -> None:
        if value:
            parent = os.path.normpath(os.path.dirname(value))
            if parent not in ("", ".") and parent not in locations:
                locations.append(parent)

    data = _pyproject(project)
    setuptools = _table(_table(data, "tool"), "setuptools")
    for key, value in _table(setuptools, "package-dir").items():
        if key != "" and isinstance(value, str):
            add(value)
    hatch_targets = _table(_table(_table(data, "tool"), "hatch"), "build").get("targets")
    if isinstance(hatch_targets, dict):
        for cfg in hatch_targets.values():
            if isinstance(cfg, dict):
                for pkg in _strings(cfg.get("packages")):
                    add(pkg)
    poetry = _table(_table(data, "tool"), "poetry")
    poetry_packages = poetry.get("packages")
    for entry in poetry_packages if isinstance(poetry_packages, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("include"), str):
            continue
        source = entry.get("from", "")
        if isinstance(source, str):
            add(os.path.join(source, entry["include"]))

    for entry in _cfg_lines(_setup_cfg(project), "options", "package_dir"):
        key, sep, value = entry.partition("=")
        if sep and key.strip() and value.strip():
            add(value.strip())

    return locations


def _declared_dirs(project: Path) -> list[str]:
    """Code folders a project declares, relative to it.

    ``pyproject.toml`` wins; ``setup.cfg`` is read only when ``pyproject.toml``
    declares none, matching setuptools' precedence. The parent folder of each *named*
    package is always added, because such a package is importable by name from its parent
    even though the folder rules above never read the spot it is declared at.
    """
    dirs = _pyproject_dirs(project)
    named = _named_package_dirs(project)
    base = dirs if dirs else _setup_cfg_dirs(project)
    return [*base, *[d for d in named if d not in base]]


def source_roots(project: Path, worktree: Path) -> list[Path]:
    """Folders other than ``project`` that hold its importable code, in declaration order.

    Declared folders that exist on disk win; when none exists, ``project/src`` counts
    when it is a folder that is not itself a package. Absolute entries, entries that
    leave the worktree (``..`` or a symlink) and missing folders are dropped.
    """
    declared = [d for d in _declared_dirs(project) if not os.path.isabs(d) and not Path(d).drive]
    roots: list[Path] = []
    for candidate in (project / d for d in declared):
        path = Path(os.path.normpath(candidate))
        if path != project and path not in roots and path.is_dir() and _inside(path, worktree):
            roots.append(path)
    if roots:
        return roots
    src = project / "src"
    if src.is_dir() and not (src / "__init__.py").exists():
        return [src]
    return []


def _identifier(name: str) -> bool:
    return name.isidentifier() and not keyword.iskeyword(name)


def _project_name(project: Path) -> str:
    name = _table(_pyproject(project), "project").get("name")
    if not isinstance(name, str):
        name = _setup_cfg(project).get("metadata", "name", fallback="")
    name = name.strip().lower().replace("-", "_").replace(".", "_")
    return name if _identifier(name) else ""


def candidate_names(worktree: Path, roots: list[Path]) -> tuple[list[str], list[str]]:
    """Top-level names the run must import from the worktree: ``(packages, declared)``.

    ``packages`` are the regular packages (folders with ``__init__.py``) directly in each
    root, plus the plain modules of a source root. ``__main__`` is never a candidate.
    ``declared`` holds only the worktree-root project's normalised declared name (not a
    nested fixture project's), when it is not already a package and does not name a
    standard library module (which a project named, say, ``calendar`` would always hit).
    """
    packages: list[str] = []
    declared: list[str] = []
    worktree_root = os.path.normcase(os.path.realpath(worktree))
    for root in roots:
        is_worktree_root = os.path.normcase(os.path.realpath(root)) == worktree_root
        project = is_worktree_root or any((root / f).is_file() for f in _PROJECT_FILES)
        try:
            entries = sorted(os.scandir(root), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            stem, ext = os.path.splitext(entry.name)
            if entry.is_dir() and _identifier(entry.name):
                if os.path.isfile(os.path.join(entry.path, "__init__.py")):
                    packages.append(entry.name)
            elif (
                not project
                and ext == ".py"
                and entry.is_file()
                and _identifier(stem)
                and stem != "__main__"
            ):
                packages.append(stem)
        if project and is_worktree_root:
            name = _project_name(root)
            if name:
                declared.append(name)
    packages = list(dict.fromkeys(packages))
    declared = [
        n for n in dict.fromkeys(declared) if n not in packages and n not in sys.stdlib_module_names
    ]
    return packages, declared


def held_module_paths(roots: list[Path]) -> set[str]:
    """The module paths of the importable code the worktree holds, relative to its roots.

    Only a name reachable from an import root can be imported by that name, so each
    ``.py`` file contributes its module path relative to the root it sits under, never a
    bare tail from an intermediate folder. ``src/click/types.py`` (root ``src``) gives
    ``click/types.py``; a ``lib/pluggy/__init__.py`` where ``lib`` is not a root gives
    ``lib/pluggy/__init__.py``, not ``pluggy/__init__.py``, so an installed dependency of
    the same name is never mistaken for a project module. Files under a non-source folder
    (``docs``, ``build``, a vendored folder) are skipped, matching case-insensitively, as
    are test paths and ``__main__``. Entries keep their ``.py``/``__init__.py`` suffix and
    are case-folded with ``/`` separators, so a package ``pkg`` matches
    ``pkg/__init__.py`` and a module ``pkg`` matches ``pkg.py``.
    """
    held: set[str] = set()
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            rel = os.path.relpath(dirpath, root)
            dir_parts = [] if rel == "." else rel.replace(os.sep, "/").split("/")
            if any(p.casefold() in _NON_SOURCE_DIRS for p in dir_parts):
                dirnames[:] = []
                continue
            prefix = "" if rel == "." else rel.replace(os.sep, "/") + "/"
            for fn in filenames:
                if not fn.endswith(".py"):
                    continue
                if is_test_path(prefix + fn):
                    continue
                if fn == "__main__.py":
                    continue
                if fn == "__init__.py":
                    if dir_parts:
                        held.add("/".join([*dir_parts, "__init__.py"]).casefold())
                else:
                    held.add("/".join([*dir_parts, fn]).casefold())
    return held


_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _is_link_like(st: os.stat_result) -> bool:
    """True for a symbolic link, a Windows junction or any other reparse point (from an ``lstat``)."""
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _REPARSE_POINT)


def _is_link_path(path: str) -> bool:
    """True when ``path`` is a link, a junction or a reparse point; an unreadable path counts as one."""
    try:
        if os.path.islink(path) or _is_link_like(os.lstat(path)):
            return True
        is_junction = getattr(os.path, "isjunction", None)
        return bool(is_junction and is_junction(path))
    except OSError:
        return True


_MAX_IDENTITIES = 1_000_000  # more entries than this and the gate refuses to prepare the check


def tree_identities(worktree: Path) -> list[list]:
    """``[st_dev, st_ino, relative path]`` for every folder and importable file in the worktree.

    The plugin classifies the origin of a held module by the ``(st_dev, st_ino)`` of the file
    it came from, never by path text (Requirement 22.13), and this is the record it compares
    with. It is taken by the gate before the run. Symbolic links, Windows junctions and any other reparse point are neither entered nor recorded: a link
    leads to a target that has its own entry (or none, when the target is outside), and the
    plugin's stat follows the link to that target. Hard links share one identity and so
    count as the same file. ``SKIP_DIRS`` are not entered, so a module from a virtual
    environment or cache folder has no entry and is refused. Raises ``OSError`` when the
    tree holds more than ``_MAX_IDENTITIES`` entries; the caller fails closed.
    """
    suffixes = tuple(importlib.machinery.all_suffixes())
    root = Path(worktree)
    entries: list[list] = []

    def add(path: str, rel: str, want_dir: bool) -> None:
        try:
            st = os.lstat(path)
        except OSError:
            return
        if _is_link_like(st):
            return
        if want_dir and not stat.S_ISDIR(st.st_mode):
            return
        if not want_dir and not stat.S_ISREG(st.st_mode):
            return
        if len(entries) >= _MAX_IDENTITIES:
            raise OSError("the worktree holds too many files to record their identities")
        entries.append([st.st_dev, st.st_ino, rel])

    add(str(root), ".", True)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in SKIP_DIRS and not _is_link_path(os.path.join(dirpath, d))
        )
        rel_dir = os.path.relpath(dirpath, root)
        prefix = "" if rel_dir == "." else rel_dir.replace(os.sep, "/") + "/"
        for d in dirnames:
            add(os.path.join(dirpath, d), prefix + d, True)
        for f in sorted(filenames):
            if f.endswith(suffixes):
                add(os.path.join(dirpath, f), prefix + f, False)
    return entries


_UNREADABLE = (
    "the import check report is unreadable, so the run cannot show it tested the worktree's code"
)


@dataclass(frozen=True)
class ImportCheck:
    """The plugin folder to put on the child's import path and the report it writes.

    ``plugin`` is the random module name of this run's plugin; ``report`` is the
    random report path. The randomness stops a project from shadowing the plugin or
    pre-creating the report by name, but an in-process attacker can still discover
    them (see the module docstring).
    """

    plugin_dir: Path
    report: Path
    plugin: str
    settings: dict = field(default_factory=dict, compare=False, repr=False)

    def reset(self) -> None:
        """Remove the report of an earlier pytest run."""
        self.report.unlink(missing_ok=True)

    def renewed(self) -> ImportCheck:
        """The same check under a new random plugin name and report path, in the same folders.

        The gate takes one per phase (fix round 1 of the port, BLOCKER-3), made only after the
        earlier phase's process has ended, so that process can neither learn, pre-create nor
        block the report the next phase writes. The settings are this check's own, kept in
        memory, never read back from a folder a process could write. Raises ``OSError`` when
        the copy cannot be written; the caller fails closed.
        """
        plugin = f"{PLUGIN_PREFIX}_{secrets.token_hex(6)}"
        report = self.report.parent / f"report-{secrets.token_hex(6)}.json"
        settings = {**self.settings, "report": str(report), "plugin": plugin}
        shutil.copyfile(_PLUGIN_SOURCE, self.plugin_dir / f"{plugin}.py")
        with open(self.plugin_dir / f"{plugin}.json", "x", encoding="utf-8") as fh:
            json.dump(settings, fh)
        return ImportCheck(plugin_dir=self.plugin_dir, report=report, plugin=plugin, settings=settings)

    def refusal(self, judged: bool) -> str:
        """The reason to refuse the run, or ``""`` when it imported from the worktree.

        ``judged`` says whether the run would otherwise be answered CAUGHT or ESCAPED; only
        then does a missing report refuse it, so an existing ``DID_NOT_RUN`` reason stands.
        The report is read through :func:`_read_regular` (lstat, a regular file only, and a
        size cap), so a report that is a FIFO, a symlink to a device, or an oversized or
        non-UTF-8 file cannot hang or crash the judge. The shape is validated inside a
        ``try`` that catches every exception, so a forged or malformed report (a deeply
        nested array included) yields an unreadable reason, never a crash.
        """
        data = _read_regular(self.report)
        if data is None:
            try:
                missing = not self.report.exists()
            except OSError:
                missing = True
            if missing:
                if judged:
                    return (
                        "the import check did not report, so the run cannot show it "
                        "tested the worktree's code"
                    )
                return ""
            # Present but not a readable regular file: FIFO, symlink to a device,
            # oversized, or not UTF-8. Treat it as hostile, not as absent.
            return _UNREADABLE
        try:
            outside = json.loads(data)["outside"]
        except Exception:
            return _UNREADABLE
        if not isinstance(outside, list):
            return _UNREADABLE
        pairs: list[list[str]] = []
        for entry in outside:
            if (
                not isinstance(entry, (list, tuple))
                or len(entry) != 2
                or not all(isinstance(v, str) for v in entry)
            ):
                return _UNREADABLE
            pairs.append(list(entry))
        if not pairs:
            return ""
        found = "; ".join(f"{name!r} from {where}" for name, where in pairs)
        return (
            f"the project imports resolve outside the worktree ({found}), "
            "so the run would test the wrong code"
        )


def prepare(
    scratch: Path,
    worktree: Path,
    roots: list[Path],
    *,
    plugin_dir: Path | None = None,
    report_dir: Path | None = None,
) -> ImportCheck | None:
    """Write the plugin and its settings under ``scratch``; None when there is nothing to check.

    ``plugin_dir`` and ``report_dir`` (the isolated gate, design H14) put the plugin and its
    settings straight into ``plugin_dir`` (the judge folder: on the child's ``sys.path``,
    readable but not writable by the sandboxed process, so a collect-phase body cannot
    replace the plugin before the run phase) and the report into ``report_dir`` (the
    scratch, the one folder that process may write). The gate then names the plugin to the
    bootstrapper (``--rr-import-check=<plugin>``), which loads it by absolute path before the
    tree is on ``sys.path``, instead of ``PYTEST_PLUGINS``, which the isolated child never reads.

    The plugin is copied under a random module name and given a random report path, so a
    project cannot shadow the plugin with a fixed-named module of its own nor pre-create
    its report by name alone (an in-process attacker can still discover them; that is out
    of scope, see the module docstring). A namespace package or an undetected layout is
    still checked, because ``held`` (the worktree's module paths) drives the
    session-finish check even when no declared name exists.
    """
    packages, declared = candidate_names(worktree, roots)
    held = held_module_paths(roots)
    if not packages and not declared and not held:
        return None
    if plugin_dir is None:
        plugin_dir = Path(scratch) / "importcheck"
        plugin_dir.mkdir(parents=True, exist_ok=True)
    plugin_dir = Path(plugin_dir)
    plugin = f"{PLUGIN_PREFIX}_{secrets.token_hex(6)}"
    report = Path(report_dir or plugin_dir) / f"report-{secrets.token_hex(6)}.json"
    shutil.copyfile(_PLUGIN_SOURCE, plugin_dir / f"{plugin}.py")
    settings = {
        "worktree": str(worktree),
        "packages": packages,
        "declared": declared,
        "report": str(report),
        "plugin": plugin,
        "held": sorted(held),
        "identities": tree_identities(worktree),
    }
    with open(plugin_dir / f"{plugin}.json", "w", encoding="utf-8") as fh:
        json.dump(settings, fh)
    return ImportCheck(plugin_dir=plugin_dir, report=report, plugin=plugin, settings=settings)


def with_plugin(value: str | None, plugin: str) -> str:
    """``PYTEST_PLUGINS`` with the import check added after whatever it already names."""
    return f"{value},{plugin}" if value else plugin
