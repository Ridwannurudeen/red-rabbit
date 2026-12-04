"""Git hooks for containment: install, uninstall and check the five guard hooks.

Each hook is a POSIX ``sh`` script (Git for Windows runs it with its own ``sh``).
The script buffers stdin in a temporary file, starts the guard through the
interpreter with ``-I -S``, and only when the guard allows the operation does it
chain a user hook that install moved to ``<name>.redrabbit-user``.

Trust anchor. Install writes an integrity record under the user's home folder,
outside the repository and every worktree (see :func:`integrity_record`). The
record names the guard and its sha256, the interpreter and its sha256, the
hooks folder, the git common directory, the venv configuration, and a snapshot
of the interpreter's code (:func:`_runtime`). Each hook carries the record path
and the guard digest. Before every guard decision a small verifier program
(:data:`VERIFIER`) reads the guard once, compares its digest with the record and
with the digest in the hook, and runs exactly the bytes it hashed. A missing
record or any mismatch refuses, whether or not a rabbit is live.

:func:`check` never trusts the record for a path. It derives the guard, the
interpreter, the common directory and the hooks folder itself, compares them
with the record, rehashes every recorded file from the checking process, probes
the interpreter again, and compares every hook byte for byte with the text
:func:`render_hook` produces.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from redrabbit import _guard, live

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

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
# The Kiro hook bootstrap (``kirohook.build_command``) inflates the verifier with zlib.
KIRO_BOOTSTRAP_MODULES = ("zlib",)
PROBE_TIMEOUT_SECONDS = 60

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

# Program run as ``python -I -S -c '<this>' record guard digest git <hook> ...``.
# It sits inside one single-quoted sh word, so it holds no quote and no backslash.
VERIFIER = """import hashlib, json, os, sys
argv = sys.argv
problems = []
try:
    with open(argv[1], "rb") as handle:
        record = json.loads(handle.read())
    with open(argv[2], "rb") as handle:
        code = handle.read()
    named = record.get("guard")
    same_file = isinstance(named, str) and (
        os.path.normcase(os.path.realpath(named)) == os.path.normcase(os.path.realpath(argv[2])))
    if not same_file:
        problems.append("the record names another guard")
    if record.get("guard_sha256") != argv[3]:
        problems.append("the record holds another guard digest")
    if hashlib.sha256(code).hexdigest() != argv[3]:
        problems.append("the guard script changed since install")
except Exception as error:
    problems = ["cannot read the integrity record or the guard: " + type(error).__name__ + ": " + str(error)]
if problems:
    sys.stderr.write("red-rabbit: guard integrity check failed: " + "; ".join(problems)
                     + ". Refusing. End or recover the run before reinstalling: "
                     + "python -m redrabbit containment install <repo>" + chr(10))
    sys.exit(1)
sys.argv = [argv[2]] + argv[4:]
exec(compile(code, argv[2], "exec"), {"__name__": "__main__", "__file__": argv[2],
                                       "__builtins__": __builtins__})
"""


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def _git(args: list[str], cwd: Path, protected: bool = False) -> subprocess.CompletedProcess:
    """Run git through the hardened runner; ``protected`` keeps the real ``core.hooksPath`` visible."""
    return _guard.run_git(args, str(cwd), protected=protected)


def sh_quote(path: Path | str) -> str:
    """Wrap a path in sh single quotes: ``\\`` becomes ``/`` and ``'`` becomes ``'\\''``."""
    text = str(path)
    if "\n" in text or "\r" in text:
        raise ValueError(f"path contains a line break and cannot be quoted for sh: {text!r}")
    return "'" + text.replace("\\", "/").replace("'", "'\\''") + "'"


def _canonical(path: Path | str) -> str:
    """Links and ``..`` resolved by ``realpath``, then case and slashes folded by ``normcase``."""
    resolved = os.path.realpath(os.fspath(path))
    return os.path.normcase(resolved)


def canonical_python(python: Path | str) -> str:
    """The one final spelling of an interpreter, so two spellings render the same hook."""
    return _canonical(python)


def _sha256(path: Path | str) -> str:
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def _read(path: Path) -> str | None:
    """File text with line endings untouched, or None when it cannot be read as UTF-8."""
    try:
        with open(path, encoding="utf-8", newline="") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError):
        return None


def _is_ours(path: Path) -> bool:
    text = _read(path)
    if text is None:
        return False
    return MARKER in (line.strip() for line in text.split("\n"))


def _inside(path: Path, folder: Path) -> bool:
    """True when ``path`` is ``folder`` or lies below it, after links and case are resolved."""
    inner, outer = _canonical(path), _canonical(folder)
    try:
        shared = os.path.commonpath([inner, outer])
    except ValueError:  # different drives on Windows
        return False
    return shared == outer


def _exists_or_link(path: Path) -> bool:
    return path.exists() or path.is_symlink()


# --------------------------------------------------------------------------
# Where things live
# --------------------------------------------------------------------------


def hooks_dir(repo: Path) -> Path:
    """The effective hooks folder as an absolute path, asked of git."""
    result = _git(["rev-parse", "--path-format=absolute", "--git-path", "hooks"], Path(repo), protected=True)
    printed = result.stdout.strip()
    if result.returncode != 0 or not printed:
        raise ValueError(f"cannot find the hooks folder of {repo}: {result.stderr.strip()}")
    return Path(printed)


def _common(repo: Path) -> Path:
    return live.live_dir(repo).parents[1]


def integrity_record_for_common(common: Path) -> Path:
    """Record path for a git common directory (what a hook knows without asking git)."""
    key = hashlib.sha256(_canonical(common).encode("utf-8")).hexdigest()
    return Path.home().joinpath(*INTEGRITY_DIR, key + ".json")


def integrity_record(repo: Path) -> Path:
    """The integrity record of a repository, keyed by its git common directory.

    Linked worktrees share it with the main checkout, as they share the hooks.
    It lives in the user's home, where the Kiro guard refuses every agent write.
    """
    return integrity_record_for_common(_common(Path(repo)))


def _hooks_path_config(repo: Path) -> str | None:
    result = _git(["config", "--get", "core.hooksPath"], Path(repo), protected=True)
    value = result.stdout.strip()
    return value if result.returncode == 0 and value else None


def _is_relative(value: str) -> bool:
    if value.startswith("~"):
        return False
    as_path = Path(value)
    return not (os.path.isabs(value) or as_path.is_absolute() or as_path.drive)


def _relative_value(repo: Path) -> str | None:
    """The configured ``core.hooksPath`` when it is relative, else None."""
    configured = _hooks_path_config(repo)
    if configured is None or not _is_relative(configured):
        return None
    return configured


def _relative_hooks_path(repo: Path) -> bool:
    return _relative_value(repo) is not None


def _tracked(repo: Path, folder: Path, paths: list[Path]) -> list[Path]:
    """Those of ``paths`` that git tracks, when ``folder`` sits in the working tree."""
    top = _git(["rev-parse", "--show-toplevel"], Path(repo)).stdout.strip()
    if not top or not _inside(folder, Path(top)) or _inside(folder, _common(repo)):
        return []
    return [p for p in paths
            if _git(["ls-files", "--error-unmatch", "--", str(p)], Path(top)).returncode == 0]


# --------------------------------------------------------------------------
# The hook text
# --------------------------------------------------------------------------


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
    return render_hook(name, canonical_python(python), GUARD_PATH, live.live_dir(repo),
                       live.baseline_path(repo), integrity_record(repo), _sha256(GUARD_PATH))


# --------------------------------------------------------------------------
# Venv start-up configuration
# --------------------------------------------------------------------------


def _home_of(config: Path) -> str:
    """The value of the one ``home`` key of a ``pyvenv.cfg``; refuses any ambiguity.

    Any other key that holds "home" in any case, a second ``home``, or a line
    that mentions it without ``=`` is refused: the Windows venv launcher and this
    parser could otherwise pick different bases.
    """
    values = []
    for line in config.read_text(encoding="utf-8").splitlines():
        key, equals, value = line.partition("=")
        if "home" not in key.lower():
            continue
        if not equals or key.strip() != "home":
            raise ValueError(f"venv configuration {config} has an ambiguous home line: {line!r}")
        values.append(value.strip())
    if len(values) != 1 or not values[0]:
        raise ValueError(f"venv configuration {config} must name its base with exactly one "
                         f"home key, found {len(values)}")
    return values[0]


def _base_of(config: Path, executable: Path, home: str) -> Path:
    if os.name == "nt":
        wanted = "pythonw.exe" if executable.name.lower() == "pythonw.exe" else "python.exe"
    else:
        wanted = Path(canonical_python(executable)).name
    base = Path(home) / wanted
    if not base.is_absolute():
        base = config.parent / base
    if os.name != "nt" and not base.is_file():
        major, minor = sys.version_info.major, sys.version_info.minor
        for alias in (f"python{major}", f"python{major}.{minor}"):
            if (base.parent / alias).is_file():
                return base.parent / alias
    return base


def _venv_files(python: Path | str) -> dict[str, str]:
    """Locate ``pyvenv.cfg`` (and the base it names) before symlinks are resolved.

    Starts at the executable as given and follows its symlink chain, looking in
    the executable's folder and its parent. Empty strings mean "no venv".
    """
    current = Path(os.path.abspath(python))
    visited: set[Path] = set()
    while current not in visited:
        visited.add(current)
        candidates = [current.parent / "pyvenv.cfg", current.parent.parent / "pyvenv.cfg"]
        config = next((c for c in candidates if c.is_file()), None)
        if config is not None:
            base = _base_of(config, current, _home_of(config))
            return {"venv_config": _canonical(config), "base_interpreter": _canonical(base)}
        if not current.is_symlink():
            break
        target = current.readlink()
        current = target if target.is_absolute() else current.parent / target
    return dict.fromkeys(("venv_config", "base_interpreter"), "")


# --------------------------------------------------------------------------
# The interpreter's code
# --------------------------------------------------------------------------


def _runtime_modules() -> list[str]:
    """Every module name the hooks' interpreter may import, from the source of the
    verifier, the guard (also inside functions) and the Kiro bootstrap."""
    found = set(KIRO_BOOTSTRAP_MODULES)
    trees = (ast.parse(VERIFIER), ast.parse(GUARD_PATH.read_bytes()))
    for statement in (node for tree in trees for node in ast.walk(tree)):
        if isinstance(statement, ast.Import):
            found |= {alias.name for alias in statement.names}
        elif isinstance(statement, ast.ImportFrom) and statement.module and not statement.level:
            base = statement.module
            found.add(base)
            found |= {base + "." + alias.name for alias in statement.names if alias.name != "*"}
    return sorted(found)


def _native(path: str) -> bool:
    """True for a PE or ELF executable, False for a script; ValueError when unreadable."""
    try:
        with open(path, "rb") as handle:
            magic = handle.read(4)
    except OSError as exc:
        raise ValueError(f"cannot read the interpreter {path}: {exc}") from exc
    return magic.startswith(b"MZ") or magic == b"\x7fELF"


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


def _probe_shape_ok(data: dict) -> bool:
    def strings(items) -> bool:
        return all(isinstance(item, str) for item in items)

    if not (isinstance(data["image"], str) and strings(data["libraries"])
            and strings(data["path"]) and strings(data["suffixes"])):
        return False
    return all(isinstance(origin, str) and (byte_code is None or isinstance(byte_code, str))
               and isinstance(package, bool)
               for origin, byte_code, package in data["modules"].values())


def _probe(interpreter: str) -> dict:
    """Run :data:`PROBE` with the hooks' flags and return its report; ValueError on any failure.

    On Windows a script wrapper runs through the shell git uses for hooks.
    """
    command = [interpreter, "-I", "-S", "-c", "import sys;exec(bytes.fromhex(sys.argv[1]))",
               PROBE.encode("utf-8").hex(), *_runtime_modules()]
    if os.name == "nt" and not _native(interpreter):
        command = [_hook_shell(), "-c", 'exec "$0" "$@"', interpreter.replace("\\", "/"), *command[1:]]
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=PROBE_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"cannot run the interpreter probe: {exc}") from exc
    if done.returncode != 0:
        tail = done.stderr.decode("utf-8", errors="replace").strip()[-400:]
        raise ValueError(f"the interpreter probe exited {done.returncode}: {tail}")
    try:
        data = json.loads(done.stdout)
        if not _probe_shape_ok(data):
            raise ValueError("unexpected fields")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"the interpreter probe printed something unexpected: {exc}") from exc
    return data


def _windows_binaries(image: str, libraries: list[str], search_path: list[str]) -> set[str]:
    """Every ``.dll`` and ``.pyd`` beside the image, the Python DLL, or in a ``DLLs`` folder."""
    folders = {os.path.dirname(image), *(os.path.dirname(_canonical(p)) for p in libraries)}
    folders.update(_canonical(p) for p in search_path if os.path.basename(p).lower() == "dlls")
    found: set[str] = set()
    for folder in folders:
        try:
            listing = os.listdir(folder)
        except OSError:
            continue
        found.update(_canonical(os.path.join(folder, n)) for n in listing
                     if n.lower().endswith((".dll", ".pyd")))
    return found


def _runtime(interpreter: str, hashed: bool = True) -> dict:
    """The interpreter's real code, as the record pins it.

    ``files`` maps each canonical path to its sha256, or to None for a cached
    bytecode file that is absent (and must stay absent). With ``hashed`` false
    every digest is None and only the set of files counts. ValueError when the
    interpreter cannot be probed or a file it loads cannot be read.
    """
    data = _probe(interpreter)
    image = _canonical(data["image"])
    modules = {name: [_canonical(origin), package] for name, (origin, _byte, package) in data["modules"].items()}
    required = {image, *(origin for origin, _package in modules.values())}
    required.update(_canonical(p) for p in data["libraries"] if os.path.isfile(p))
    if os.name == "nt":
        required |= _windows_binaries(image, data["libraries"], data["path"])
    optional = {_canonical(byte) for _origin, byte, _package in data["modules"].values() if byte}
    digests: dict[str, str | None] = {}
    for path in sorted(required | optional):
        if not hashed:
            digests[path] = None
            continue
        try:
            digests[path] = _sha256(path)
        except FileNotFoundError:
            if path in required or path not in optional:
                raise ValueError(f"the interpreter loads {path}, which cannot be found") from None
            digests[path] = None
        except OSError as exc:
            raise ValueError(f"cannot hash {path}: {exc}") from exc
    return {"image": image, "path": [_canonical(p) for p in data["path"]],
            "suffixes": data["suffixes"], "modules": modules, "files": digests}


def _startup_problems(runtime: dict, interpreter: str) -> list[str]:
    """A ``._pth`` file or ``python*.zip`` beside the image, the interpreter or on the path,
    and a path entry that is a file."""
    found = []
    folders = {os.path.dirname(runtime["image"]), os.path.dirname(interpreter), *runtime["path"]}
    for folder in sorted(folders):
        try:
            listing = os.listdir(folder)
        except OSError:
            continue
        for name in sorted(listing):
            lowered = name.lower()
            if lowered.endswith("._pth") or (lowered.startswith("python") and lowered.endswith(".zip")):
                found.append(f"{os.path.join(folder, name)} changes the interpreter's startup path; "
                             "remove it")
    found.extend(f"the interpreter path entry {p} is a file" for p in runtime["path"] if os.path.isfile(p))
    return found


def _shadow_problems(runtime: dict) -> list[str]:
    """Files the import system would pick before a recorded module."""
    found = []
    suffixes = [*runtime["suffixes"], ".py", ".pyc"]
    for name, (origin, package) in sorted(runtime["modules"].items()):
        parent_name, _dot, leaf = name.rpartition(".")
        if parent_name:
            parent = runtime["modules"].get(parent_name)
            if parent is None or not parent[1]:
                continue
            folders = [os.path.dirname(parent[0])]
        else:
            folders = runtime["path"]
        home_folder = os.path.dirname(os.path.dirname(origin) if package else origin)
        for folder in folders:
            candidates = [os.path.join(folder, leaf, "__init__" + s) for s in suffixes]
            candidates += [os.path.join(folder, leaf + s) for s in suffixes]
            for candidate in candidates:
                if os.path.normcase(candidate) == origin:
                    break
                if os.path.isfile(candidate):
                    if _canonical(candidate) != origin:
                        found.append(f"{candidate} would be imported as {name} instead of {origin}")
                    break
            if folder == home_folder:
                break
    return found


def _runtime_problems(runtime: dict, interpreter: str, base: str) -> list[str]:
    """What is wrong with a runtime without running anything: start-up files, shadows, the image.

    A native interpreter must run itself or the base its ``pyvenv.cfg`` names.
    """
    problems = _startup_problems(runtime, interpreter) + _shadow_problems(runtime)
    try:
        native = _native(interpreter)
    except ValueError as exc:
        return [*problems, str(exc)]
    if native and runtime["image"] not in {interpreter, base}:
        problems.append(f"the interpreter {interpreter} runs {runtime['image']}, which is neither it "
                        f"nor the base interpreter its configuration names ({base or 'none'})")
    return problems


def _runtime_shaped(runtime: object) -> bool:
    if not (isinstance(runtime, dict) and set(runtime) == RUNTIME_FIELDS):
        return False

    def text_list(value) -> bool:
        return isinstance(value, list) and all(isinstance(item, str) for item in value)

    def module_entry(value) -> bool:
        return isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) \
            and isinstance(value[1], bool)

    def digest_map(value) -> bool:
        return isinstance(value, dict) and all(d is None or isinstance(d, str) for d in value.values())

    return (isinstance(runtime["image"], str) and text_list(runtime["path"])
            and text_list(runtime["suffixes"])
            and isinstance(runtime["modules"], dict) and all(map(module_entry, runtime["modules"].values()))
            and digest_map(runtime["files"]))


def _runtime_check(recorded: dict, interpreter: str, base: str) -> list[str]:
    """Problems between the recorded runtime and the interpreter as it is now.

    The checking process hashes every recorded file itself first, so the
    interpreter under test is never the only witness. Only afterwards is the
    interpreter probed; it must report the same image, path, suffixes, modules
    and file set.
    """
    problems = []
    for path, digest in sorted(recorded["files"].items()):
        try:
            actual = _sha256(path)
        except FileNotFoundError:
            if digest is not None:
                problems.append(f"{path} is gone since install")
            continue
        except OSError as exc:
            problems.append(f"cannot hash {path}: {exc}")
            continue
        if digest is None:
            problems.append(f"{path} appeared since install")
        elif actual != digest:
            problems.append(f"{path} changed since install (sha256 {actual}, recorded {digest})")
    problems.extend(_runtime_problems(recorded, interpreter, base))
    try:
        now = _runtime(interpreter, hashed=False)
    except ValueError as exc:
        return [*problems, str(exc)]
    problems.extend(f"the interpreter's {key} changed since install"
                    for key in ("image", "path", "suffixes", "modules") if now[key] != recorded[key])
    added = sorted(set(now["files"]) - set(recorded["files"]))
    removed = sorted(set(recorded["files"]) - set(now["files"]))
    if added or removed:
        problems.append(f"the interpreter loads other files since install (new: {added[:5]}, "
                        f"no longer: {removed[:5]})")
    return problems


# --------------------------------------------------------------------------
# Install, uninstall, check
# --------------------------------------------------------------------------


def _build_record(repo: Path, folder: Path, python: Path | str, interpreter: str) -> dict:
    record = {
        "common": _canonical(_common(repo)),
        "hooks_dir": _canonical(folder),
        "interpreter": interpreter,
        "interpreter_sha256": _sha256(interpreter),
        "guard": str(GUARD_PATH),
        "guard_sha256": _sha256(GUARD_PATH),
        **_venv_files(python),
    }
    for key in ("venv_config", "base_interpreter"):
        record[key + "_sha256"] = _sha256(record[key]) if record[key] else ""
    record["runtime"] = _runtime(interpreter)
    return record


def _write_record(record: Path, body: dict) -> None:
    """Write the record through a staging file in its own folder, then replace it."""
    record.parent.mkdir(parents=True, exist_ok=True)
    handle, staged = tempfile.mkstemp(prefix=".rr-", suffix=".tmp", dir=str(record.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
            out.write(json.dumps(body, indent=2) + "\n")
        os.replace(staged, record)
    finally:
        Path(staged).unlink(missing_ok=True)


def install(repo: Path, python: Path | str = sys.executable) -> list[Path]:
    """Write the five hooks and the integrity record.

    Every refusal is raised before anything is changed on disk, except that the
    record is written just before the hooks themselves.
    """
    repo = Path(repo)
    if live.read_live(repo).state == "live":
        raise ValueError("refusing to install while a rabbit is live; end or recover the run first")
    relative = _relative_value(repo)
    if relative is not None:
        raise ValueError(_RELATIVE_MESSAGE.format(value=relative))
    folder = hooks_dir(repo)
    interpreter = canonical_python(python)
    if not os.path.isfile(interpreter):
        raise ValueError(f"refusing to install: the interpreter is not an existing file: {interpreter}")
    if not GUARD_PATH.is_file():
        raise ValueError(f"refusing to install: the guard script is missing: {GUARD_PATH}")
    record = integrity_record(repo)
    top = _git(["rev-parse", "--show-toplevel"], repo).stdout.strip()
    if _inside(record, _common(repo)) or (top and _inside(record, Path(top))):
        raise ValueError(f"refusing to install: the integrity record would be inside the repository: {record}")
    texts = {name: _expected(repo, name, python) for name in HOOK_NAMES}
    body = _build_record(repo, folder, python, interpreter)
    problems = _runtime_problems(body["runtime"], interpreter, body["base_interpreter"])
    if problems:
        raise ValueError("refusing to install: " + "; ".join(problems))

    targets = {name: folder / name for name in HOOK_NAMES}
    chained = {name: folder / f"{name}{USER_SUFFIX}" for name in HOOK_NAMES}
    tracked = _tracked(repo, folder, [*targets.values(), *chained.values()])
    if tracked:
        raise ValueError("refusing to install: these hook files are tracked by git: "
                         + ", ".join(str(p) for p in tracked))

    to_move = []
    for name, target in targets.items():
        if not _exists_or_link(target):
            continue
        if _is_ours(target):
            if f"--live-dir {sh_quote(live.live_dir(repo))} " not in (_read(target) or ""):
                raise ValueError(
                    f"hook {target} belongs to another repository (different live dir); the hooks "
                    "folder is shared. Give each repository its own core.hooksPath."
                )
            continue
        if _exists_or_link(chained[name]):
            raise ValueError(f"refusing to install: {chained[name]} already exists")
        to_move.append(name)

    _write_record(record, body)
    folder.mkdir(parents=True, exist_ok=True)
    for name in to_move:
        os.rename(targets[name], chained[name])
    for name in HOOK_NAMES:
        with open(targets[name], "w", encoding="utf-8", newline="\n") as out:
            out.write(texts[name])
        os.chmod(targets[name], 0o755)
    live.ensure_live_dir(repo)
    return [targets[name] for name in HOOK_NAMES]


def uninstall(repo: Path) -> None:
    """Remove our hooks, put each moved user hook back, then delete the integrity record.

    The live folder stays. A hook of ours left behind refuses, since its record is gone.
    """
    folder = hooks_dir(Path(repo))
    for name in HOOK_NAMES:
        target = folder / name
        chained = folder / f"{name}{USER_SUFFIX}"
        if _exists_or_link(target):
            if not _is_ours(target):
                continue  # a foreign hook stays, and so does its user partner
            target.unlink()
        if _exists_or_link(chained):
            os.rename(chained, target)
    integrity_record(Path(repo)).unlink(missing_ok=True)


def _load_record(repo: Path) -> tuple[dict | None, list[str]]:
    # Finding the record path asks git, so that failure is reported like an unreadable record.
    try:
        record = integrity_record(repo)
        with open(record, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return None, [f"integrity record missing ({record}); the guard refuses every commit until "
                      "containment is reinstalled"]
    except (OSError, ValueError) as exc:
        return None, [f"integrity record unreadable: {exc}"]
    well_formed = (isinstance(data, dict) and set(data) == set(RECORD_FIELDS)
                   and all(isinstance(data[k], str) for k in RECORD_FIELDS if k != "runtime")
                   and _runtime_shaped(data["runtime"]))
    if not well_formed:
        return None, [f"integrity record malformed: {record}"]
    return data, []


def _record_problems(repo: Path, folder: Path, python: Path | str) -> list[str]:
    """Differences between the record and what this code derives by itself.

    No path comes from the record: the guard is ``GUARD_PATH``, the interpreter is
    ``canonical_python(python)``, and the common dir and hooks folder come from git.
    """
    data, problems = _load_record(repo)
    if data is None:
        return problems
    interpreter = canonical_python(python)
    expect = {
        "common": _canonical(_common(repo)),
        "hooks_dir": _canonical(folder),
        "interpreter": interpreter,
        "guard": str(GUARD_PATH),
    }
    try:
        expect.update(_venv_files(python))
    except (OSError, ValueError) as exc:
        return [f"cannot check venv configuration: {exc}"]
    problems = [f"integrity record names {key} {data[key]!r}, expected {value!r}"
                for key, value in expect.items() if data[key] != value]
    digests = [("guard_sha256", GUARD_PATH), ("interpreter_sha256", interpreter)]
    for key in ("venv_config", "base_interpreter"):
        if expect[key]:
            digests.append((key + "_sha256", expect[key]))
        elif data[key + "_sha256"]:
            problems.append(f"integrity record holds a digest for an absent {key}")
    for field, path in digests:
        try:
            actual = _sha256(path)
        except OSError as exc:
            problems.append(f"cannot hash {path}: {exc}")
            continue
        if actual != data[field]:
            problems.append(f"{path} changed since install (sha256 {actual}, recorded {data[field]})")
    problems.extend(_runtime_check(data["runtime"], interpreter, expect["base_interpreter"]))
    return problems


def check(repo: Path, python: Path | str = sys.executable) -> list[str]:
    """Problems with the installed hooks; empty when each hook is byte-identical and the record matches."""
    repo = Path(repo)
    problems: list[str] = []
    relative = _relative_value(repo)
    if relative is not None:
        problems.append(_RELATIVE_MESSAGE.format(value=relative))
    try:
        folder = hooks_dir(repo)
    except ValueError as exc:
        return [*problems, str(exc)]
    problems.extend(_record_problems(repo, folder, python))
    for name in HOOK_NAMES:
        path = folder / name
        if not path.is_file():
            problems.append(f"{name}: missing ({path})")
            continue
        try:
            actual = path.read_bytes()
            wanted = _expected(repo, name, python).encode("utf-8")
        except (OSError, ValueError) as exc:
            problems.append(f"{name}: cannot check: {exc}")
            continue
        if actual != wanted:
            problems.append(f"{name}: differs from the installed Red Rabbit hook ({path})")
        elif sys.platform != "win32" and not os.access(path, os.X_OK):
            problems.append(f"{name}: not executable ({path})")
    return problems
