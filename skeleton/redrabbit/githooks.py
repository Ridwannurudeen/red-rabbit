"""Containment's git hooks: write, remove and verify the five guard hooks.

Every hook is a POSIX ``sh`` script; on Windows, Git for Windows runs it with its
bundled ``sh``. A hook saves its stdin to a temporary file, asks the guard (through
the interpreter, with ``-I -S``) whether the operation may go ahead, and only then
runs the team's own hook, which install renamed to ``<name>.redrabbit-user``.

The integrity record (:func:`integrity_record`) lives in the user's home, outside
every checkout. It pins the guard, the interpreter, the venv start-up files, the
hooks folder, the git common directory and a snapshot of the code the interpreter
really loads (:func:`_runtime`). A hook hands the record path and the guard digest
to :data:`VERIFIER`, which hashes the guard once and runs exactly the bytes it
hashed, or refuses. The verifier text is the one release ``e8cdb50`` wrote, so
hooks of that release still verify.

:func:`install` settles every refusal first and then changes the disk in one
undoable sequence that publishes the record last. :func:`check` opens no path from
the record unless it derived or anchored it itself, reads only regular files up
to a cap, and reports every failure as a problem instead of raising.
"""

from __future__ import annotations

import ast
import functools
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from redrabbit import _guard, live

# ---------------------------------------------------------------- constants

HOOK_NAMES = (
    "pre-commit",
    "pre-push",
    "pre-merge-commit",
    "pre-applypatch",
    "reference-transaction",
)
MARKER = "# red-rabbit-guard v1"
USER_SUFFIX = ".redrabbit-user"
GUARD_PATH = Path(__file__).resolve().with_name("_guard.py")
INTEGRITY_DIR = (".redrabbit", "githook-integrity")
RECORD_FIELDS = (
    "common", "hooks_dir", "interpreter", "interpreter_sha256", "guard", "guard_sha256",
    "venv_config", "venv_config_sha256", "base_interpreter", "base_interpreter_sha256",
    "runtime",
)
RUNTIME_FIELDS = frozenset({"image", "path", "suffixes", "modules", "files"})
# ``kirohook.build_command`` inflates the verifier with zlib before it runs it.
KIRO_BOOTSTRAP_MODULES = ("zlib",)
PROBE_TIMEOUT_SECONDS = 60

# Caps of what check and install read (AC-50).
MAX_RECORD_BYTES = 8 * 1024 * 1024
MAX_RECORD_DEPTH = 8
MAX_HOOK_BYTES = 4 * 1024 * 1024
MAX_HASHED_BYTES = 1024 * 1024 * 1024
MAX_RUNTIME_PATH = 32_767
_BLOCK = 1024 * 1024
# A Windows reparse tag with this bit names another path: a symlink, a junction, a mount point.
_NAME_SURROGATE = 0x20000000

_DIGEST_RE = re.compile(r"[0-9a-f]{64}")
_RELATIVE_MESSAGE = (
    "core.hooksPath is relative ({value!r}). A relative path resolves per worktree, so a "
    "linked worktree would not see the hooks. Set core.hooksPath to an absolute path, or unset it."
)

# Program run as ``python -I -S -c 'import sys;exec(bytes.fromhex(sys.argv[1]))' <hex> <module>...``,
# the way the hooks start the interpreter. It reports what that interpreter
# loads and where it looks for modules, as one JSON object on stdout.
PROBE = """import json, os, sys, _imp
for wanted in sys.argv[2:]:
    try:
        __import__(wanted)
    except ImportError:
        pass
loaded = {}
for key in sorted(sys.modules):
    spec = getattr(sys.modules[key], "__spec__", None)
    if spec is None or not getattr(spec, "has_location", False):
        continue
    if not isinstance(spec.origin, str):
        continue
    byte_code = spec.cached if isinstance(spec.cached, str) else None
    loaded[key] = [spec.origin, byte_code, spec.submodule_search_locations is not None]
libraries = []
if sys.platform == "win32":
    import _winapi
    image = _winapi.GetModuleFileName(0)
    libraries.append(_winapi.GetModuleFileName(sys.dllhandle))
elif sys.platform == "darwin":
    image = os.path.realpath(sys.executable)
else:
    image = os.readlink("/proc/self/exe")
    with open("/proc/self/maps", encoding="utf-8", errors="replace") as maps:
        for row in maps:
            parts = row.rstrip(chr(10)).split(None, 5)
            if len(parts) == 6 and parts[5].startswith("/"):
                libraries.append(parts[5])
report = {"image": image, "libraries": libraries, "path": sys.path,
          "modules": loaded, "suffixes": _imp.extension_suffixes()}
print(json.dumps(report))
"""

# Pinned: the exact text of release e8cdb50 (AC-50). Hooks installed by that release
# embed it, and check compares hooks byte for byte, so it must never change.
# The hook runs this with ``python -I -S -c``: argv is ``record guard digest git <hook> ...``.
# It holds no single quote and no backslash, so it sits in one sh single-quoted word.
VERIFIER = """import hashlib, json, os, sys
a = sys.argv
try:
    with open(a[1], "rb") as fh:
        r = json.loads(fh.read())
    with open(a[2], "rb") as fh:
        b = fh.read()
    bad = []
    if not isinstance(r.get("guard"), str) or os.path.normcase(os.path.realpath(r["guard"])) != os.path.normcase(os.path.realpath(a[2])):
        bad.append("the record names another guard")
    if r.get("guard_sha256") != a[3]:
        bad.append("the record holds another guard digest")
    if hashlib.sha256(b).hexdigest() != a[3]:
        bad.append("the guard script changed since install")
except Exception as exc:
    bad = ["cannot read the integrity record or the guard: " + type(exc).__name__ + ": " + str(exc)]
if bad:
    sys.stderr.write("red-rabbit: guard integrity check failed: " + "; ".join(bad)
                     + ". Refusing. End or recover the run before reinstalling: "
                     + "python -m redrabbit containment install <repo>" + chr(10))
    sys.exit(1)
sys.argv = [a[2]] + a[4:]
exec(compile(b, a[2], "exec"), {"__name__": "__main__", "__file__": a[2], "__builtins__": __builtins__})
"""


# ---------------------------------------------------------------- reading files safely


class _NotRegular(OSError):
    """The path is a link, a reparse point that names another path, or no regular file."""


class _TooLarge(OSError):
    """The regular file is larger than the read allows."""


def _redirects(info: os.stat_result) -> bool:
    """True for a symbolic link or a Windows reparse point that names another path."""
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_reparse_tag", 0) & _NAME_SURROGATE)


def _lstat(path: Path | str) -> os.stat_result | None:
    """``os.lstat``, or None when nothing is there."""
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def _identity(info: os.stat_result) -> tuple:
    """What must stay the same between inspecting a file and moving it."""
    return info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode), info.st_size, info.st_mtime_ns


def _open_regular(path: Path | str, limit: int, follow: bool) -> int:
    """A read-only descriptor of a regular file of at most ``limit`` bytes.

    Without ``follow`` the last component must not redirect. FIFOs and devices are
    refused before anything can block on them. Raises FileNotFoundError, _NotRegular,
    _TooLarge or another OSError; a descriptor is never left open on failure.
    """
    inspected = None
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    if not follow:
        inspected = os.lstat(path)
        if _redirects(inspected):
            raise _NotRegular(f"{path} is a link or reparse point")
        if not stat.S_ISREG(inspected.st_mode):
            raise _NotRegular(f"{path} is not a regular file")
        flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise _NotRegular(f"{path} is not a regular file")
        if inspected is not None and (opened.st_dev, opened.st_ino) != (inspected.st_dev, inspected.st_ino):
            raise _NotRegular(f"{path} was replaced while it was opened")
        if opened.st_size > limit:
            raise _TooLarge(f"{path} is larger than {limit} bytes")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _blocks(path: Path | str, limit: int, follow: bool = False):
    """The bytes of a regular file, block by block; _TooLarge once more than ``limit`` arrive."""
    descriptor = _open_regular(path, limit, follow)
    try:
        total = 0
        block = os.read(descriptor, _BLOCK)
        while block:
            total += len(block)
            if total > limit:
                raise _TooLarge(f"{path} is larger than {limit} bytes")
            yield block
            block = os.read(descriptor, _BLOCK)
    finally:
        os.close(descriptor)


def _read_bytes(path: Path | str, limit: int, follow: bool = False) -> bytes:
    return b"".join(_blocks(path, limit, follow))


def _digest(path: Path | str, follow: bool = False) -> str:
    hasher = hashlib.sha256()
    for block in _blocks(path, MAX_HASHED_BYTES, follow):
        hasher.update(block)
    return hasher.hexdigest()


def _sha256(path: Path | str) -> str:
    """The sha256 of a regular file, links followed (kirohook pins the guard with it)."""
    return _digest(path, follow=True)


def _write_all(descriptor: int, data: bytes) -> None:
    rest = memoryview(data)
    while len(rest):
        rest = rest[os.write(descriptor, rest):]


def _discard(path: Path | str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------- small helpers


def _git(args: list[str], cwd: Path, protected: bool = False) -> subprocess.CompletedProcess:
    """git through ``_guard``'s hardened runner; ``protected`` keeps the real ``core.hooksPath``."""
    command = list(args)
    return _guard.run_git(command, os.fspath(cwd), protected=protected)


def sh_quote(path: Path | str) -> str:
    """Wrap a path in sh single quotes: ``\\`` becomes ``/`` and ``'`` becomes ``'\\''``."""
    text = str(path)
    if any(mark in text for mark in "\r\n"):
        raise ValueError(f"path contains a line break and cannot be quoted for sh: {text!r}")
    body = text.replace("\\", "/").replace("'", "'\\''")
    return f"'{body}'"


def _canonical(path: Path | str) -> str:
    """Links and ``..`` resolved by ``realpath``, then case and slashes folded by ``normcase``."""
    resolved = os.path.realpath(os.fspath(path))
    return os.path.normcase(resolved)


def canonical_python(python: Path | str) -> str:
    """The one final spelling of an interpreter, so two spellings render the same hook."""
    return _canonical(python)


def _read(path: Path) -> str | None:
    """The UTF-8 text of a regular file (links followed), or None."""
    try:
        return _read_bytes(path, MAX_HOOK_BYTES, follow=True).decode("utf-8")
    except (OSError, ValueError):
        return None


def _hook_text(path: Path) -> str | None:
    """Like :func:`_read`, but a link or reparse point gives None."""
    try:
        return _read_bytes(path, MAX_HOOK_BYTES).decode("utf-8")
    except (OSError, ValueError):
        return None


def _carries_marker(text: str) -> bool:
    return any(row.strip() == MARKER for row in text.split("\n"))


def _is_ours(path: Path) -> bool:
    """True when the file carries the Red Rabbit marker line (githookgate uses this)."""
    text = _read(path)
    return False if text is None else _carries_marker(text)


def _inside(path: Path, folder: Path) -> bool:
    """True when ``path`` is ``folder`` or lies below it, after links and case are resolved."""
    inner, outer = _canonical(path), _canonical(folder)
    try:
        shared = os.path.commonpath([inner, outer])
    except ValueError:  # different drives on Windows
        return False
    return shared == outer


# ---------------------------------------------------------------- where things live


def hooks_dir(repo: Path) -> Path:
    """The effective hooks folder as an absolute path, asked of git."""
    answer = _git(["rev-parse", "--path-format=absolute", "--git-path", "hooks"], Path(repo), protected=True)
    if answer.returncode == 0:
        location = answer.stdout.strip()
        if location:
            return Path(location)
    raise ValueError(f"cannot find the hooks folder of {repo}: {answer.stderr.strip()}")


def _common(repo: Path) -> Path:
    """The git common directory: the live folder sits two levels below it."""
    folder = live.live_dir(Path(repo))
    return folder.parent.parent


def integrity_record_for_common(common: Path) -> Path:
    """Record path for a git common directory (what a hook knows without asking git)."""
    digest = hashlib.sha256(_canonical(common).encode("utf-8")).hexdigest()
    folder = Path.home().joinpath(*INTEGRITY_DIR)
    return folder / f"{digest}.json"


def integrity_record(repo: Path) -> Path:
    """The integrity record of a repository, keyed by its git common directory.

    Linked worktrees share it with the main checkout, as they share the hooks.
    It lives in the user's home, where the Kiro guard refuses every agent write.
    """
    common = _common(Path(repo))
    return integrity_record_for_common(common)


def _hooks_path_config(repo: Path) -> str | None:
    answer = _git(["config", "--get", "core.hooksPath"], Path(repo), protected=True)
    if answer.returncode != 0:
        return None
    return answer.stdout.strip() or None


def _is_relative(value: str) -> bool:
    """True unless ``value``, once ``~`` is expanded, is absolute on this platform.

    On Windows that needs a drive and a root (or a UNC share), so ``C:hooks`` and
    ``\\hooks`` are relative: each resolves against a current folder.
    """
    expanded = os.path.expanduser(value) if value.startswith("~") else value
    return not Path(expanded).is_absolute()


def _relative_value(repo: Path) -> str | None:
    """The configured ``core.hooksPath`` when it is relative, else None."""
    configured = _hooks_path_config(repo)
    if configured is not None and _is_relative(configured):
        return configured
    return None


def _relative_hooks_path(repo: Path) -> bool:
    return _relative_value(repo) is not None


def _tracked(repo: Path, folder: Path, paths: list[Path]) -> list[Path]:
    """Those of ``paths`` that git tracks, when ``folder`` sits in the working tree."""
    top = _git(["rev-parse", "--show-toplevel"], Path(repo)).stdout.strip()
    if not top or not _inside(folder, Path(top)) or _inside(folder, _common(repo)):
        return []
    return [p for p in paths
            if _git(["ls-files", "--error-unmatch", "--", str(p)], Path(top)).returncode == 0]


# ---------------------------------------------------------------- the hook text


def render_hook(name: str, python: Path | str, guard: Path | str, live_dir: Path | str,
                baseline: Path | str, record: Path | str, digest: str) -> str:
    """The exact text of one hook. Deterministic: nothing in it varies between runs."""
    if name not in HOOK_NAMES:
        raise ValueError(f"unknown hook name {name!r}")
    if not _DIGEST_RE.fullmatch(digest):
        raise ValueError(f"guard digest must be 64 lowercase hex digits, got {digest!r}")
    chained = f"{name}{USER_SUFFIX}"
    guard_call = (
        f"{sh_quote(python)} -I -S -c '{VERIFIER}' {sh_quote(record)} {sh_quote(guard)} {digest} "
        f"git {name} --live-dir {sh_quote(live_dir)} --baseline {sh_quote(baseline)} "
        '"$@" < "$tmp"\n'
    )
    lines = [
        "#!/bin/sh\n",
        MARKER + "\n",
        'hooks_dir=$(dirname "$0")\n',
        "tmp=$(mktemp) || exit 1\n",
        'cat > "$tmp" || { rm -f "$tmp"; exit 1; }\n',
        guard_call,
        "rc=$?\n",
        'if [ "$rc" -ne 0 ]; then rm -f "$tmp"; exit "$rc"; fi\n',
        f'if [ -x "$hooks_dir/{chained}" ]; then\n',
        f'  "$hooks_dir/{chained}" "$@" < "$tmp"\n',
        "  rc=$?\n",
        "fi\n",
        'rm -f "$tmp"\n',
        'exit "$rc"\n',
    ]
    return "".join(lines)


def _expected(repo: Path, name: str, python: Path | str) -> str:
    """The hook ``name`` as install would write it for this repository today."""
    digest = _sha256(GUARD_PATH)
    live_dir, baseline, record = live.live_dir(repo), live.baseline_path(repo), integrity_record(repo)
    return render_hook(name, canonical_python(python), GUARD_PATH, live_dir, baseline, record, digest)


# ---------------------------------------------------------------- venv start-up files


def _config_home(config: Path) -> str:
    """The value of the single ``home`` key of a ``pyvenv.cfg``; ValueError on any ambiguity.

    A second ``home``, a key such as ``Home`` or ``xhome``, or a line that mentions
    home without ``=`` would let the Windows venv launcher and this parser disagree.
    """
    homes: list[str] = []
    for row in _read_bytes(config, MAX_HOOK_BYTES, follow=True).decode("utf-8").splitlines():
        name, has_equals, rest = row.partition("=")
        if "home" in name.lower():
            if not (has_equals and name.strip() == "home"):
                raise ValueError(f"venv configuration {config} has an ambiguous home line: {row!r}")
            homes.append(rest.strip())
    if len(homes) == 1 and homes[0]:
        return homes[0]
    raise ValueError(f"venv configuration {config} must name its base with exactly one "
                     f"home key, found {len(homes)}")


def _base_name(executable: Path) -> str:
    """The file the venv launcher starts in the ``home`` folder."""
    if os.name != "nt":
        return Path(canonical_python(executable)).name
    return "pythonw.exe" if executable.name.lower() == "pythonw.exe" else "python.exe"


def _base_interpreter(config: Path, executable: Path) -> Path:
    base = Path(_config_home(config)) / _base_name(executable)
    if not base.is_absolute():
        base = config.parent / base
    if os.name == "nt" or base.is_file():
        return base
    version = sys.version_info
    fallbacks = (base.parent / f"python{version.major}", base.parent / f"python{version.major}.{version.minor}")
    return next((candidate for candidate in fallbacks if candidate.is_file()), base)


def _link_chain(start: Path):
    """``start``, then each target of its symlink chain, each path once."""
    visited: set[Path] = set()
    current = start
    while current not in visited:
        yield current
        visited.add(current)
        if not current.is_symlink():
            return
        target = current.readlink()
        current = target if target.is_absolute() else current.parent / target


def _venv_files(python: Path | str) -> dict[str, str]:
    """``pyvenv.cfg`` and the base interpreter it names, found before links are resolved.

    Each step of the executable's symlink chain is searched in its own folder and
    the folder above. Empty strings mean "no venv".
    """
    for executable in _link_chain(Path(os.path.abspath(python))):
        configs = (executable.parent / "pyvenv.cfg", executable.parent.parent / "pyvenv.cfg")
        config = next((candidate for candidate in configs if candidate.is_file()), None)
        if config is not None:
            base = _base_interpreter(config, executable)
            return {"venv_config": _canonical(config), "base_interpreter": _canonical(base)}
    return dict(venv_config="", base_interpreter="")


# ---------------------------------------------------------------- the interpreter's code


def _imported_names(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module
            yield from (f"{node.module}.{alias.name}" for alias in node.names if alias.name != "*")


def _runtime_modules() -> list[str]:
    """Every module name the hooks' interpreter may import: the verifier's, the guard's
    (also inside functions) and the Kiro bootstrap's, read from their source."""
    names = set(KIRO_BOOTSTRAP_MODULES)
    for source in (VERIFIER, _read_bytes(GUARD_PATH, MAX_HOOK_BYTES, follow=True)):
        names.update(_imported_names(ast.parse(source)))
    return sorted(names)


def _native(path: str) -> bool:
    """True for a PE or ELF executable, False for a script; ValueError when unreadable."""
    try:
        reader = _blocks(path, MAX_HASHED_BYTES, follow=True)
        try:
            magic = next(reader, b"")[:4]
        finally:
            reader.close()
    except OSError as exc:
        raise ValueError(f"cannot read the interpreter {path}: {exc}") from exc
    return magic == b"\x7fELF" or magic.startswith(b"MZ")


def _hook_shell() -> str:
    """The ``sh.exe`` that Git for Windows runs hooks with.

    ``git --exec-path`` prints ``<git>/mingw64/libexec/git-core``; the shell is
    ``<git>/usr/bin/sh.exe``, three folders up. The read needs no repository.
    """
    try:
        result = _guard.run_git(["--exec-path"])
    except OSError as exc:
        raise ValueError(f"cannot run git --exec-path: {exc}") from exc
    shell = None
    if result.returncode == 0:
        above = Path(result.stdout.strip()).parents
        if len(above) > 2:
            shell = above[2] / "usr" / "bin" / "sh.exe"
    if shell is None or not shell.is_file():
        raise ValueError(f"cannot find the shell git runs hooks with ({shell or result.stderr.strip()})")
    return str(shell)


def _probe_command(interpreter: str) -> list[str]:
    """How a hook would start ``interpreter``, running :data:`PROBE`.

    On Windows a script wrapper runs through the shell git uses for hooks.
    """
    arguments = ["-I", "-S", "-c", "import sys;exec(bytes.fromhex(sys.argv[1]))",
                 PROBE.encode("utf-8").hex(), *_runtime_modules()]
    if os.name == "nt" and not _native(interpreter):
        return [_hook_shell(), "-c", 'exec "$0" "$@"', interpreter.replace("\\", "/"), *arguments]
    return [interpreter, *arguments]


def _probe_report_ok(report: dict) -> bool:
    """The probe's JSON has the expected field types (KeyError and friends propagate)."""
    if not isinstance(report["image"], str):
        return False
    for listing in (report["libraries"], report["path"], report["suffixes"]):
        if any(not isinstance(item, str) for item in listing):
            return False
    for origin, byte_code, package in report["modules"].values():
        if not (isinstance(origin, str) and isinstance(package, bool)):
            return False
        if byte_code is not None and not isinstance(byte_code, str):
            return False
    return True


def _probe(interpreter: str) -> dict:
    """Run :data:`PROBE` with the hooks' flags and return its report; ValueError on any failure."""
    command = _probe_command(interpreter)
    try:
        finished = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=PROBE_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"cannot run the interpreter probe: {exc}") from exc
    if finished.returncode != 0:
        tail = finished.stderr.decode("utf-8", errors="replace").strip()[-400:]
        raise ValueError(f"the interpreter probe exited {finished.returncode}: {tail}")
    try:
        report = json.loads(finished.stdout)
        shaped = _probe_report_ok(report)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise ValueError(f"the interpreter probe printed something unexpected: {exc}") from exc
    if not shaped:
        raise ValueError("the interpreter probe printed something unexpected: unexpected fields")
    return report


def _listing(folder: str) -> list[str]:
    try:
        return os.listdir(folder)
    except (OSError, ValueError):
        return []


def _windows_binaries(image: str, libraries: list[str], search_path: list[str]) -> set[str]:
    """Every ``.dll`` and ``.pyd`` beside the image, beside a loaded library, or in a ``DLLs`` folder."""
    places = {os.path.dirname(image)}
    places.update(os.path.dirname(_canonical(library)) for library in libraries)
    places.update(_canonical(entry) for entry in search_path if os.path.basename(entry).lower() == "dlls")
    return {_canonical(os.path.join(place, entry))
            for place in places for entry in _listing(place)
            if entry.lower().endswith((".dll", ".pyd"))}


def _pinned_digest(path: str, required: bool) -> str | None:
    """The digest install records; None for an absent optional bytecode file."""
    try:
        return _digest(path)
    except FileNotFoundError:
        if not required:
            return None
        raise ValueError(f"the interpreter loads {path}, which cannot be found") from None
    except OSError as exc:
        raise ValueError(f"cannot hash {path}: {exc}") from exc


def _runtime(interpreter: str, hashed: bool = True) -> dict:
    """The interpreter's real code, as the record pins it.

    ``files`` maps each canonical path to its sha256, or to None for a cached
    bytecode file that is absent (and must stay absent). With ``hashed`` false
    every digest is None and only the set of files counts. ValueError when the
    interpreter cannot be probed or a file it loads cannot be read.
    """
    report = _probe(interpreter)
    image = _canonical(report["image"])
    modules: dict[str, list] = {}
    cached: set[str] = set()
    for name, (origin, byte_code, package) in report["modules"].items():
        modules[name] = [_canonical(origin), package]
        if byte_code:
            cached.add(_canonical(byte_code))
    required = {image}
    required.update(origin for origin, _package in modules.values())
    required.update(_canonical(library) for library in report["libraries"] if os.path.isfile(library))
    if os.name == "nt":
        required |= _windows_binaries(image, report["libraries"], report["path"])
    files = {path: (_pinned_digest(path, path in required) if hashed else None)
             for path in sorted(required | cached)}
    return {"image": image, "path": [_canonical(entry) for entry in report["path"]],
            "suffixes": report["suffixes"], "modules": modules, "files": files}


def _changes_startup(entry: str) -> bool:
    lowered = entry.lower()
    return lowered.endswith("._pth") or (lowered.startswith("python") and lowered.endswith(".zip"))


def _startup_problems(runtime: dict, interpreter: str) -> list[str]:
    """A ``._pth`` or ``python*.zip`` beside the image or the interpreter or on the path,
    and a path entry that is a file."""
    places = sorted({os.path.dirname(runtime["image"]), os.path.dirname(interpreter), *runtime["path"]})
    problems = [f"{os.path.join(place, entry)} changes the interpreter's startup path; remove it"
                for place in places for entry in sorted(_listing(place)) if _changes_startup(entry)]
    problems += [f"the interpreter path entry {entry} is a file"
                 for entry in runtime["path"] if os.path.isfile(entry)]
    return problems


def _search_folders(runtime: dict, name: str) -> tuple[str, list[str]]:
    """The last part of a module name and the folders the import system searches for it."""
    parent_name, _dot, leaf = name.rpartition(".")
    if not parent_name:
        return leaf, list(runtime["path"])
    parent = runtime["modules"].get(parent_name)
    if parent is None or not parent[1]:
        return leaf, []
    return leaf, [os.path.dirname(parent[0])]


def _shadowing_file(folder: str, leaf: str, suffixes: list[str], origin: str) -> str | None:
    """The file in ``folder`` the import system would take instead of ``origin``, if any."""
    names = [os.path.join(leaf, "__init__" + suffix) for suffix in suffixes]
    names += [leaf + suffix for suffix in suffixes]
    for candidate in (os.path.join(folder, name) for name in names):
        if os.path.normcase(candidate) == origin:
            return None
        if os.path.isfile(candidate):
            return None if _canonical(candidate) == origin else candidate
    return None


def _shadow_problems(runtime: dict) -> list[str]:
    """Files the import system would pick before a recorded module."""
    suffixes = [*runtime["suffixes"], ".py", ".pyc"]
    problems = []
    for name in sorted(runtime["modules"]):
        origin, package = runtime["modules"][name]
        leaf, folders = _search_folders(runtime, name)
        home = os.path.dirname(os.path.dirname(origin)) if package else os.path.dirname(origin)
        for folder in folders:
            shadow = _shadowing_file(folder, leaf, suffixes, origin)
            if shadow is not None:
                problems.append(f"{shadow} would be imported as {name} instead of {origin}")
            if folder == home:
                break
    return problems


def _runtime_problems(runtime: dict, interpreter: str, base: str) -> list[str]:
    """What is wrong with a runtime without running anything: start-up files, shadows, the image.

    A native interpreter must run itself or the base its ``pyvenv.cfg`` names.
    """
    problems = _startup_problems(runtime, interpreter)
    problems.extend(_shadow_problems(runtime))
    try:
        native = _native(interpreter)
    except ValueError as exc:
        problems.append(str(exc))
        return problems
    if native and runtime["image"] not in (interpreter, base):
        problems.append(f"the interpreter {interpreter} runs {runtime['image']}, which is neither it "
                        f"nor the base interpreter its configuration names ({base or 'none'})")
    return problems


# ---------------------------------------------------------------- reading the record


def _usable_path(value: object) -> bool:
    """An absolute, case-folded path string without NUL, as install records them."""
    if not isinstance(value, str) or not 0 < len(value) <= MAX_RUNTIME_PATH or "\x00" in value:
        return False
    if value.startswith("\\\\.\\"):  # the Windows device namespace
        return False
    return Path(value).is_absolute() and os.path.normcase(value) == value


def _module_entry(value: object) -> bool:
    return (isinstance(value, list) and len(value) == 2
            and _usable_path(value[0]) and isinstance(value[1], bool))


def _runtime_shaped(runtime: object) -> bool:
    """The recorded runtime has exactly its fields, each of its type, and only usable paths."""
    if not isinstance(runtime, dict) or set(runtime) != RUNTIME_FIELDS:
        return False
    entries, suffixes, modules, files = runtime["path"], runtime["suffixes"], runtime["modules"], runtime["files"]
    checks = (
        _usable_path(runtime["image"]),
        isinstance(entries, list) and all(map(_usable_path, entries)),
        isinstance(suffixes, list) and all(isinstance(suffix, str) for suffix in suffixes),
        isinstance(modules, dict) and all(map(_module_entry, modules.values())),
        isinstance(files, dict) and all(_usable_path(path) and (digest is None or isinstance(digest, str))
                                        for path, digest in files.items()),
    )
    return all(checks)


def _record_shaped(data: object) -> bool:
    if not isinstance(data, dict) or set(data) != set(RECORD_FIELDS):
        return False
    plain = [key for key in RECORD_FIELDS if key != "runtime"]
    return all(isinstance(data[key], str) for key in plain) and _runtime_shaped(data["runtime"])


def _nesting(text: str) -> int:
    """How deep the brackets of a JSON text nest (brackets inside strings skipped).

    Stops counting once the cap is passed, so a hostile text costs one pass at most.
    """
    deepest = depth = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > deepest:
                deepest = depth
                if deepest > MAX_RECORD_DEPTH:
                    break
        elif char in "]}":
            depth -= 1
    return deepest


def _load_record(repo: Path) -> tuple[dict | None, list[str]]:
    """The record as a checked dict, or None and the one problem that explains why not."""
    try:
        where = integrity_record(repo)
    except (OSError, ValueError) as exc:
        return None, [f"integrity record unreadable: cannot find where it lives: {exc}"]
    try:
        text = _read_bytes(where, MAX_RECORD_BYTES).decode("utf-8")
    except FileNotFoundError:
        return None, [f"integrity record missing ({where}); the guard refuses every commit until "
                      "containment is reinstalled"]
    except (OSError, ValueError) as exc:
        return None, [f"integrity record unreadable: {exc}"]
    if _nesting(text) > MAX_RECORD_DEPTH:
        return None, [f"integrity record unreadable: {where} nests deeper than {MAX_RECORD_DEPTH} levels"]
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        return None, [f"integrity record unreadable: {exc}"]
    if _record_shaped(data):
        return data, []
    return None, [f"integrity record malformed: {where}"]


# ---------------------------------------------------------------- check


def _anchors(*executables: str) -> list[str]:
    """Folders check may open recorded files in before the interpreter runs again:
    each executable's folder, and its parent when that folder is ``bin`` or ``Scripts``."""
    found: list[str] = []
    for executable in filter(None, executables):
        folder = os.path.dirname(executable)
        found.append(folder)
        if os.path.basename(folder).lower() in ("bin", "scripts"):
            found.append(os.path.dirname(folder))
    return found


def _anchored(path: str, anchors: list[str]) -> bool:
    for anchor in anchors:
        try:
            if os.path.commonpath([path, anchor]) == anchor:
                return True
        except ValueError:  # another drive, or a mix of absolute and relative
            continue
    return False


def _drift(path: str, recorded: str | None) -> list[str]:
    """How a runtime file differs from its record entry (None: recorded as absent)."""
    try:
        now = _digest(path)
    except FileNotFoundError:
        return [] if recorded is None else [f"{path} is gone since install"]
    except (OSError, ValueError) as exc:
        return [f"cannot hash {path}: {exc}"]
    if recorded is None:
        return [f"{path} appeared since install"]
    if now != recorded:
        return [f"{path} changed since install (sha256 {now}, recorded {recorded})"]
    return []


def _plain(path: str) -> bool:
    """True when ``path`` is a regular file and no link, so hashing it cannot block or follow."""
    try:
        info = _lstat(path)
    except (OSError, ValueError):
        return False
    return info is not None and not _redirects(info) and stat.S_ISREG(info.st_mode)


def _runtime_check(recorded: dict, interpreter: str, base: str) -> list[str]:
    """Problems between the recorded runtime and the interpreter as it is now.

    Files under the interpreter's or the base's own folders are rehashed by this
    process first, so the interpreter under test is never the only witness. Then
    the start-up and shadow checks run on the record, every other regular recorded
    file is hashed too, and the interpreter is probed:
    it must report the same image, path, suffixes, modules and file set. A recorded
    file elsewhere counts as changed only when the probe reports it too; one it does
    not report is never read as a changed file but counts as a changed file set.
    """
    files = recorded["files"]
    anchors = _anchors(interpreter, base)
    early = {path for path in files if _anchored(path, anchors)}
    problems = [problem for path in sorted(early) for problem in _drift(path, files[path])]
    problems += _runtime_problems(recorded, interpreter, base)
    settled = {path: _drift(path, files[path]) for path in sorted(files) if path not in early and _plain(path)}
    try:
        fresh = _runtime(interpreter, hashed=False)
    except (ValueError, OSError, SyntaxError) as exc:  # SyntaxError: a guard that no longer parses
        problems.append(str(exc))
        return problems
    reported = set(fresh["files"])
    late = [path for path in sorted(files) if path in reported and path not in early]
    for path in late:
        problems += settled[path] if path in settled else _drift(path, files[path])
    problems += [f"the interpreter's {key} changed since install"
                 for key in ("image", "path", "suffixes", "modules") if fresh[key] != recorded[key]]
    new, gone = sorted(reported.difference(files)), sorted(set(files).difference(reported))
    if new or gone:
        problems.append(f"the interpreter loads other files since install (new: {new[:5]}, "
                        f"no longer: {gone[:5]})")
    return problems


def _pinned_problems(data: dict, derived: dict) -> list[str]:
    """The guard, the interpreter and the venv files against their recorded digests."""
    venv_keys = ("venv_config", "base_interpreter")
    problems = [f"integrity record holds a digest for an absent {key}"
                for key in venv_keys if not derived[key] and data[f"{key}_sha256"]]
    pinned = {"guard_sha256": GUARD_PATH, "interpreter_sha256": derived["interpreter"]}
    pinned.update((f"{key}_sha256", derived[key]) for key in venv_keys if derived[key])
    for digest_field, path in pinned.items():
        try:
            now = _sha256(path)
        except (OSError, ValueError) as exc:
            problems.append(f"cannot hash {path}: {exc}")
        else:
            if now != data[digest_field]:
                problems.append(f"{path} changed since install (sha256 {now}, recorded {data[digest_field]})")
    return problems


def _record_problems(repo: Path, folder: Path, python: Path | str) -> list[str]:
    """Differences between the record and what this code derives by itself.

    No path comes from the record: the guard is ``GUARD_PATH``, the interpreter is
    ``canonical_python(python)``, and the common dir and hooks folder come from git.
    """
    data, problems = _load_record(repo)
    if data is None:
        return problems
    interpreter = canonical_python(python)
    derived = dict(common=_canonical(_common(repo)), hooks_dir=_canonical(folder),
                   interpreter=interpreter, guard=str(GUARD_PATH))
    try:
        derived.update(_venv_files(python))
    except (OSError, ValueError) as exc:
        return [f"cannot check venv configuration: {exc}"]
    mismatched = [key for key, value in derived.items() if data[key] != value]
    problems = [f"integrity record names {key} {data[key]!r}, expected {derived[key]!r}" for key in mismatched]
    problems += _pinned_problems(data, derived)
    problems += _runtime_check(data["runtime"], interpreter, derived["base_interpreter"])
    return problems


def _hook_problems(repo: Path, folder: Path, name: str, python: Path | str) -> list[str]:
    """What is wrong with one installed hook: absent, a link, other bytes, not executable."""
    path = folder / name
    try:
        seen = _lstat(path)
    except (OSError, ValueError) as exc:
        return [f"{name}: cannot check: {exc}"]
    if seen is None or not (_redirects(seen) or stat.S_ISREG(seen.st_mode)):
        return [f"{name}: missing ({path})"]
    if _redirects(seen):
        return [f"{name}: is a link or reparse point, not the installed Red Rabbit hook ({path})"]
    try:
        wanted = _expected(repo, name, python).encode("utf-8")
        actual = _read_bytes(path, max(len(wanted), 1))
    except _TooLarge:
        actual = None
    except (OSError, ValueError) as exc:
        return [f"{name}: cannot check: {exc}"]
    if actual != wanted:
        return [f"{name}: differs from the installed Red Rabbit hook ({path})"]
    if sys.platform != "win32" and not os.access(path, os.X_OK):
        return [f"{name}: not executable ({path})"]
    return []


def check(repo: Path, python: Path | str = sys.executable) -> list[str]:
    """Problems with the installed hooks; empty when each hook is byte-identical and the record matches."""
    repo = Path(repo)
    relative = _relative_value(repo)
    found = [] if relative is None else [_RELATIVE_MESSAGE.format(value=relative)]
    try:
        folder = hooks_dir(repo)
    except ValueError as exc:
        return found + [str(exc)]
    found += _record_problems(repo, folder, python)
    try:
        folder_info = _lstat(folder)
    except (OSError, ValueError) as exc:
        found.append(f"cannot check the hooks folder {folder}: {exc}")
    else:
        if folder_info is not None and _redirects(folder_info):
            found.append(f"the hooks folder {folder} is a link or reparse point")
    for name in HOOK_NAMES:
        found += _hook_problems(repo, folder, name, python)
    return found


# ---------------------------------------------------------------- install


@dataclass
class _Plan:
    """Everything install decided before the disk changes."""

    folder: Path
    record: Path
    body: dict
    texts: dict[str, str]
    moves: dict[str, tuple] = field(default_factory=dict)      # user hook -> its inspected identity
    replaced: dict[str, tuple] = field(default_factory=dict)   # earlier hook of ours -> identity


def _build_record(repo: Path, folder: Path, python: Path | str, interpreter: str) -> dict:
    """The integrity record body, in the field order install has always written."""
    venv = _venv_files(python)
    body = dict(common=_canonical(_common(repo)), hooks_dir=_canonical(folder),
                interpreter=interpreter, interpreter_sha256=_sha256(interpreter),
                guard=str(GUARD_PATH), guard_sha256=_sha256(GUARD_PATH))
    body.update(venv)
    body.update((f"{key}_sha256", _sha256(path) if path else "") for key, path in venv.items())
    body["runtime"] = _runtime(interpreter)
    return body


def _inspect_hooks(repo: Path, plan: _Plan) -> None:
    """Decide what happens to each existing hook; ValueError for anything install must not touch."""
    folder_info = _lstat(plan.folder)
    if folder_info is not None and _redirects(folder_info):
        raise ValueError(f"refusing to install: the hooks folder {plan.folder} is a link or reparse point")
    own_live_dir = f"--live-dir {sh_quote(live.live_dir(repo))} "
    for name in HOOK_NAMES:
        hook, partner = plan.folder / name, plan.folder / f"{name}{USER_SUFFIX}"
        hook_info, partner_info = _lstat(hook), _lstat(partner)
        for path, info in ((hook, hook_info), (partner, partner_info)):
            if info is not None and _redirects(info):
                raise ValueError(f"refusing to install: {path} is a link or reparse point")
        if hook_info is None:
            if partner_info is not None:  # an orphan: no hook of ours chains it, so never activate it
                raise ValueError(f"refusing to install: {partner} already exists and no hook {name} chains it")
            continue
        if not stat.S_ISREG(hook_info.st_mode):
            raise ValueError(f"refusing to install: {hook} is not a regular file")
        text = _hook_text(hook)
        if text is None or not _carries_marker(text):
            if partner_info is not None:
                raise ValueError(f"refusing to install: {partner} already exists")
            plan.moves[name] = _identity(hook_info)
        elif own_live_dir in text:
            plan.replaced[name] = _identity(hook_info)
        else:
            raise ValueError(
                f"hook {hook} belongs to another repository (different live dir); the hooks "
                "folder is shared. Give each repository its own core.hooksPath."
            )


def _existing_interpreter(python: Path | str) -> str:
    """The canonical interpreter, refused when it is no existing file."""
    interpreter = canonical_python(python)
    if os.path.isfile(interpreter):
        return interpreter
    raise ValueError(f"refusing to install: the interpreter is not an existing file: {interpreter}")


def _record_outside_repository(repo: Path) -> Path:
    """The record path, refused when it would lie in the common dir or the working tree."""
    record = integrity_record(repo)
    top = _git(["rev-parse", "--show-toplevel"], repo).stdout.strip()
    inside = _inside(record, _common(repo)) or bool(top) and _inside(record, Path(top))
    if inside:
        raise ValueError(f"refusing to install: the integrity record would be inside the repository: {record}")
    return record


def _plan_install(repo: Path, python: Path | str) -> _Plan:
    """Every refusal of install, in its fixed order; nothing on disk changes here."""
    if live.read_live(repo).state == "live":
        raise ValueError("refusing to install while a rabbit is live; end or recover the run first")
    relative = _relative_value(repo)
    if relative is not None:
        raise ValueError(_RELATIVE_MESSAGE.format(value=relative))
    folder = hooks_dir(repo)
    interpreter = _existing_interpreter(python)
    if not GUARD_PATH.is_file():
        raise ValueError(f"refusing to install: the guard script is missing: {GUARD_PATH}")
    record = _record_outside_repository(repo)
    record_info = _lstat(record)
    if record_info is not None and _redirects(record_info):
        raise ValueError(f"refusing to install: the integrity record {record} is a link or reparse point")
    texts = {name: _expected(repo, name, python) for name in HOOK_NAMES}
    plan = _Plan(folder, record, _build_record(repo, folder, python, interpreter), texts)
    trouble = _runtime_problems(plan.body["runtime"], interpreter, plan.body["base_interpreter"])
    if trouble:
        raise ValueError("refusing to install: " + "; ".join(trouble))
    candidates = [folder / name for name in HOOK_NAMES]
    candidates += [folder / f"{name}{USER_SUFFIX}" for name in HOOK_NAMES]
    tracked = _tracked(repo, folder, candidates)
    if tracked:
        raise ValueError("refusing to install: these hook files are tracked by git: "
                         + ", ".join(str(path) for path in tracked))
    _inspect_hooks(repo, plan)
    return plan


def _make_folders(folder: Path, undo: list) -> None:
    """Create ``folder`` and its missing parents, one at a time, each with its undo step."""
    missing = []
    for candidate in (folder, *folder.parents):
        if os.path.lexists(candidate):
            break
        missing.append(candidate)
    for created in reversed(missing):
        os.mkdir(created)
        undo.append(functools.partial(_remove_if_empty, created))


def _remove_if_empty(folder: Path) -> None:
    try:
        os.rmdir(folder)
    except OSError:
        pass


def _stage_text(folder: Path, text: str) -> str:
    """A new executable file in ``folder`` that holds ``text``; its descriptor is always closed."""
    descriptor, staged = tempfile.mkstemp(prefix=".rr-hook-", suffix=".tmp", dir=str(folder))
    try:
        try:
            _write_all(descriptor, text.encode("utf-8"))
        finally:
            os.close(descriptor)
        os.chmod(staged, 0o755)
    except BaseException:
        _discard(staged)
        raise
    return staged


def _publish_record(record: Path, body: dict) -> None:
    """Write the record through a staging file in its own folder and ``os.replace`` it into place.

    When anything fails the staging file goes and the earlier record stays byte-identical.
    """
    payload = (json.dumps(body, indent=2) + "\n").encode("utf-8")
    descriptor, staged = tempfile.mkstemp(prefix=".rr-", suffix=".tmp", dir=str(record.parent))
    try:
        try:
            _write_all(descriptor, payload)
        finally:
            os.close(descriptor)
        os.replace(staged, record)
    except BaseException:
        _discard(staged)
        raise


def _still_the_same(path: Path, inspected: tuple) -> None:
    now = _lstat(path)
    if now is None or _redirects(now) or _identity(now) != inspected:
        raise ValueError(f"refusing to install: {path} changed while install ran")


def _still_free(path: Path) -> None:
    """POSIX ``rename`` replaces a file that appeared meanwhile; refuse instead."""
    if os.path.lexists(path):
        raise ValueError(f"refusing to install: {path} changed while install ran")


def _set_aside(path: Path) -> Path:
    """A free name beside ``path`` for an earlier hook of ours while the new one goes in."""
    while True:
        spare = path.with_name(f".{path.name}.rr-old-{secrets.token_hex(8)}")
        if not os.path.lexists(spare):
            return spare


def _apply(repo: Path, plan: _Plan) -> None:
    """Change the disk as planned, or undo every step and raise the original error.

    Order: stage the five texts, move the user hooks to their partner names, put the
    staged hooks in place, create the live folder, publish the record.
    """
    undo: list = []
    staged: dict[str, str] = {}
    spares: list[Path] = []
    try:
        _make_folders(plan.folder, undo)
        for name in HOOK_NAMES:
            staged[name] = _stage_text(plan.folder, plan.texts[name])
        for name, inspected in plan.moves.items():
            hook, partner = plan.folder / name, plan.folder / f"{name}{USER_SUFFIX}"
            _still_the_same(hook, inspected)
            _still_free(partner)
            os.rename(hook, partner)
            undo.append(functools.partial(os.rename, partner, hook))
        for name in HOOK_NAMES:
            hook = plan.folder / name
            if name in plan.replaced:
                _still_the_same(hook, plan.replaced[name])
                spare = _set_aside(hook)
                os.rename(hook, spare)
                spares.append(spare)
                undo.append(functools.partial(os.rename, spare, hook))
            _still_free(hook)
            os.rename(staged.pop(name), hook)
            undo.append(functools.partial(_discard, hook))
        _make_folders(live.live_dir(repo).parent, undo)
        live_folder = live.live_dir(repo)
        if not os.path.lexists(live_folder):
            undo.append(functools.partial(_remove_if_empty, live_folder))
        live.ensure_live_dir(repo)
        _make_folders(plan.record.parent, undo)
        _publish_record(plan.record, plan.body)
    except BaseException:
        for step in reversed(undo):
            try:
                step()
            except OSError:
                pass
        raise
    finally:
        for leftover in staged.values():
            _discard(leftover)
    for spare in spares:  # the new hooks are in place; an earlier hook left behind is only clutter
        try:
            _discard(spare)
        except OSError:
            pass


def install(repo: Path, python: Path | str = sys.executable) -> list[Path]:
    """Write the five hooks and the integrity record, all or nothing.

    Every refusal is raised before the disk changes; a failure after that undoes
    every step, so the earlier hooks, user hooks and record stay as they were.
    """
    repo = Path(repo)
    plan = _plan_install(repo, python)
    _apply(repo, plan)
    return [plan.folder / name for name in HOOK_NAMES]


# ---------------------------------------------------------------- uninstall


def _uninstall_one(folder: Path, name: str, own_live_dir: str) -> None:
    """Remove one hook of this repository and put its user hook back.

    A link, a foreign hook, a marked hook of another repository or a hook that
    changed while it was read stays where it is, and so does its partner.
    """
    hook, partner = folder / name, folder / f"{name}{USER_SUFFIX}"
    seen = _lstat(hook)
    if seen is not None:
        if _redirects(seen) or not stat.S_ISREG(seen.st_mode):
            return
        text = _hook_text(hook)
        if text is None or not _carries_marker(text) or own_live_dir not in text:
            return
        now = _lstat(hook)
        if now is None or _identity(now) != _identity(seen):
            return
        os.unlink(hook)
    kept = _lstat(partner)
    if kept is not None and not _redirects(kept) and stat.S_ISREG(kept.st_mode):
        os.rename(partner, hook)


def uninstall(repo: Path) -> None:
    """Remove this repository's hooks, put each moved user hook back, then delete the record.

    The live folder stays. A hook of ours left behind refuses, since its record is gone.
    """
    repo = Path(repo)
    folder = hooks_dir(repo)
    folder_info = _lstat(folder)
    if folder_info is not None and _redirects(folder_info):
        raise ValueError(f"refusing to uninstall: the hooks folder {folder} is a link or reparse point")
    own_live_dir = f"--live-dir {sh_quote(live.live_dir(repo))} "
    for name in HOOK_NAMES:
        _uninstall_one(folder, name, own_live_dir)
    record = integrity_record(repo)
    record_info = _lstat(record)
    if record_info is not None and not _redirects(record_info):
        record.unlink(missing_ok=True)
