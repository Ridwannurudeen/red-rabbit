"""Install, uninstall and check the five git hooks that call ``_guard.py``.

The hooks are POSIX ``sh`` scripts (Git for Windows runs them through its own
``sh``). Each one buffers stdin, runs the guard, and on success chains a user
hook that install moved to ``<name>.redrabbit-user``.

Install records the guard's sha256, the interpreter and its sha256, the hooks
folder and the common dir in an integrity record in the user's home, outside the
repository and every worktree (:func:`integrity_record`). Each hook carries the
record path and the guard digest. Before every guard decision the hook's inline
verifier reads the guard once, checks that its digest matches both, and runs
exactly those bytes; a missing record or any mismatch refuses, also with no
rabbit live. :func:`check` compares the record with what the code derives
itself, hashes the guard and the interpreter, and compares every hook byte for byte.

The record also pins the interpreter's real code (:func:`_runtime`): the image that
actually runs, its DLL or shared libraries, every module file and cached bytecode
that the verifier, the guard and the Kiro bootstrap load under ``-I -S``, the
extension modules beside them, and ``sys.path``. Check hashes all of it from the
checking process, so the interpreter under test is never the only witness, and
refuses a ``._pth`` or ``python*.zip`` on that path and any file that would be
imported before a recorded module.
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
_DIGEST_RE = re.compile(r"[0-9a-f]{64}")
RECORD_FIELDS = ("common", "hooks_dir", "interpreter", "interpreter_sha256", "guard", "guard_sha256",
                 "venv_config", "venv_config_sha256", "base_interpreter", "base_interpreter_sha256",
                 "runtime")
# The Kiro hook's bootstrap (``kirohook.build_command``) decompresses the verifier with zlib.
KIRO_BOOTSTRAP_MODULES = ("zlib",)
PROBE_TIMEOUT_SECONDS = 60

# Run with ``-I -S -c 'import sys;exec(bytes.fromhex(sys.argv[1]))' <hex> <module>...``,
# the flags the hooks use. Prints what the interpreter loads and where it searches.
PROBE = """import json, os, sys, _imp
for name in sys.argv[2:]:
    try:
        __import__(name)
    except ImportError:
        pass
modules = {}
for name, module in sorted(sys.modules.items()):
    spec = getattr(module, "__spec__", None)
    if spec is None or not getattr(spec, "has_location", False) or not isinstance(spec.origin, str):
        continue
    cached = spec.cached if isinstance(spec.cached, str) else None
    modules[name] = [spec.origin, cached, spec.submodule_search_locations is not None]
if sys.platform == "win32":
    import _winapi
    image = _winapi.GetModuleFileName(0)
    libraries = [_winapi.GetModuleFileName(sys.dllhandle)]
else:
    image = os.readlink("/proc/self/exe")
    libraries = []
    with open("/proc/self/maps", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            fields = line.rstrip(chr(10)).split(None, 5)
            if len(fields) == 6 and fields[5].startswith("/"):
                libraries.append(fields[5])
print(json.dumps({"image": image, "libraries": libraries, "path": sys.path, "modules": modules,
                  "suffixes": _imp.extension_suffixes()}))
"""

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


def _git(args: list[str], cwd: Path, protected: bool = False) -> subprocess.CompletedProcess:
    """Hardened git; ``protected`` for the two reads that must see the real ``core.hooksPath``."""
    return _guard.run_git(args, str(cwd), protected=protected)


def sh_quote(path: Path | str) -> str:
    """Single-quote a path for ``sh``: backslashes become ``/``, ``'`` becomes ``'\\''``."""
    text = str(path)
    if "\n" in text or "\r" in text:
        raise ValueError(f"path contains a line break and cannot be quoted for sh: {text!r}")
    text = text.replace("\\", "/").replace("'", "'\\''")
    return f"'{text}'"


def hooks_dir(repo: Path) -> Path:
    """Effective hooks folder: ``git rev-parse --git-path hooks``, absolute."""
    proc = _git(["rev-parse", "--path-format=absolute", "--git-path", "hooks"], Path(repo), protected=True)
    out = proc.stdout.strip()
    if proc.returncode != 0 or not out:
        raise ValueError(f"cannot find the hooks folder of {repo}: {proc.stderr.strip()}")
    return Path(out)


def render_hook(name: str, python: Path | str, guard: Path | str, live_dir: Path | str,
                baseline: Path | str, record: Path | str, digest: str) -> str:
    """The exact text of one hook script. Deterministic: no timestamp."""
    if name not in HOOK_NAMES:
        raise ValueError(f"unknown hook name {name!r}")
    if not _DIGEST_RE.fullmatch(digest):
        raise ValueError(f"guard digest must be 64 lowercase hex digits, got {digest!r}")
    user = f"{name}{USER_SUFFIX}"
    return (
        "#!/bin/sh\n"
        f"{MARKER}\n"
        'hooks_dir=$(dirname "$0")\n'
        "tmp=$(mktemp) || exit 1\n"
        'cat > "$tmp" || { rm -f "$tmp"; exit 1; }\n'
        f"{sh_quote(python)} -I -S -c '{VERIFIER}' {sh_quote(record)} {sh_quote(guard)} {digest} git {name} "
        f"--live-dir {sh_quote(live_dir)} --baseline {sh_quote(baseline)} "
        '"$@" < "$tmp"\n'
        "rc=$?\n"
        'if [ "$rc" -ne 0 ]; then rm -f "$tmp"; exit "$rc"; fi\n'
        f'if [ -x "$hooks_dir/{user}" ]; then\n'
        f'  "$hooks_dir/{user}" "$@" < "$tmp"\n'
        "  rc=$?\n"
        "fi\n"
        'rm -f "$tmp"\n'
        'exit "$rc"\n'
    )


def canonical_python(python: Path | str) -> str:
    """One final filesystem path for an interpreter, whatever spelling reached it.

    Resolves symlinks and ``..`` with ``os.path.realpath`` and folds case with
    ``os.path.normcase`` (a no-op off Windows). Install and check both go through
    this, so two spellings of one executable produce the same hook text.
    """
    return os.path.normcase(os.path.realpath(os.fspath(python)))


def _sha256(path: Path | str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _canonical(path: Path | str) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def _common(repo: Path) -> Path:
    return live.live_dir(repo).parents[1]


def integrity_record(repo: Path) -> Path:
    """The integrity record of the hooks of ``repo``, keyed by its git common dir.

    Linked worktrees share it with the main checkout, as they share the hooks. It
    sits in the user's home, beside the portable hook's record folder, which a
    live agent cannot write: the Kiro guard refuses every write outside the
    agent's write root, every home-expanding path and every git control folder.
    """
    return integrity_record_for_common(_common(Path(repo)))


def integrity_record_for_common(common: Path) -> Path:
    """The same record when a hook already knows its git common directory."""
    key = hashlib.sha256(_canonical(common).encode("utf-8")).hexdigest()
    return Path.home().joinpath(*INTEGRITY_DIR, key + ".json")


def _venv_files(python: Path | str) -> dict[str, str]:
    """Find startup configuration before resolving a venv executable's symlinks.

    The configuration must name its base with exactly one key spelled ``home``. Any
    other key that contains "home" in any case (``Home``, ``xhome``), a second
    ``home`` or a line without ``=`` that mentions it is refused: the Windows venv
    launcher and this parser could pick different bases from it.
    """
    executable = Path(os.path.abspath(python))
    seen: set[Path] = set()
    while executable not in seen:
        seen.add(executable)
        for folder in (executable.parent, executable.parent.parent):
            config = folder / "pyvenv.cfg"
            if not config.is_file():
                continue
            homes = []
            for line in config.read_text(encoding="utf-8").splitlines():
                key, separator, value = line.partition("=")
                if "home" not in key.lower():
                    continue
                if not separator or key.strip() != "home":
                    raise ValueError(f"venv configuration {config} has an ambiguous home line: {line!r}")
                homes.append(value.strip())
            if len(homes) != 1 or not homes[0]:
                raise ValueError(f"venv configuration {config} must name its base with exactly one "
                                 f"home key, found {len(homes)}")
            home = homes[0]
            if os.name == "nt":
                base_name = "pythonw.exe" if executable.name.lower() == "pythonw.exe" else "python.exe"
            else:
                base_name = Path(canonical_python(executable)).name
            base = Path(home) / base_name
            if not base.is_absolute():
                base = config.parent / base
            if os.name != "nt" and not base.is_file():
                for name in (f"python{sys.version_info.major}",
                             f"python{sys.version_info.major}.{sys.version_info.minor}"):
                    candidate = base.parent / name
                    if candidate.is_file():
                        base = candidate
                        break
            return {"venv_config": _canonical(config), "base_interpreter": _canonical(base)}
        if not executable.is_symlink():
            break
        target = executable.readlink()
        executable = target if target.is_absolute() else executable.parent / target
    return {"venv_config": "", "base_interpreter": ""}


def _runtime_modules() -> list[str]:
    """Every module the hook's interpreter imports: the verifier's, every import in the
    guard (also inside functions) and the Kiro bootstrap's, as named in their source."""
    names = set(KIRO_BOOTSTRAP_MODULES)
    for source in (VERIFIER, GUARD_PATH.read_bytes()):
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module)
                names.update(f"{node.module}.{alias.name}" for alias in node.names if alias.name != "*")
    return sorted(names)


def _native(path: str) -> bool:
    """True for a PE or ELF executable, False for a script (a wrapper); ValueError when unreadable."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(4)
    except OSError as exc:
        raise ValueError(f"cannot read the interpreter {path}: {exc}") from exc
    return head[:2] == b"MZ" or head == b"\x7fELF"


def _hook_shell() -> str:
    """Git for Windows' bundled ``usr/bin/sh.exe``, which git runs hook scripts with.

    It sits three folders above ``git --exec-path`` (``<git>/mingw64/libexec/git-core``).
    ``--exec-path`` reads no repository, so it runs without the read-only git wrapper.
    """
    try:
        proc = subprocess.run(["git", "--exec-path"], stdin=subprocess.DEVNULL, capture_output=True,
                              encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ValueError(f"cannot run git --exec-path: {exc}") from exc
    parents = Path(proc.stdout.strip()).parents
    shell = parents[2] / "usr" / "bin" / "sh.exe" if proc.returncode == 0 and len(parents) > 2 else None
    if shell is None or not shell.is_file():
        raise ValueError(f"cannot find the shell git runs hooks with ({shell or proc.stderr.strip()})")
    return str(shell)


def _probe(interpreter: str) -> dict:
    """Run :data:`PROBE` with the hooks' interpreter and flags; raises ValueError on failure.

    A wrapper script runs through the shell git runs hooks with, as in a hook.
    """
    argv = [interpreter, "-I", "-S", "-c", "import sys;exec(bytes.fromhex(sys.argv[1]))",
            PROBE.encode("utf-8").hex(), *_runtime_modules()]
    if os.name == "nt" and not _native(interpreter):
        argv = [_hook_shell(), "-c", 'exec "$0" "$@"', interpreter.replace("\\", "/"), *argv[1:]]
    try:
        proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=PROBE_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"cannot run the interpreter probe: {exc}") from exc
    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", errors="replace").strip()[-400:]
        raise ValueError(f"the interpreter probe exited {proc.returncode}: {tail}")
    try:
        data = json.loads(proc.stdout)
        if not (isinstance(data["image"], str) and all(isinstance(p, str) for p in data["libraries"])
                and all(isinstance(p, str) for p in data["path"])
                and all(isinstance(s, str) for s in data["suffixes"])
                and all(isinstance(origin, str) and (cached is None or isinstance(cached, str))
                        and isinstance(package, bool)
                        for origin, cached, package in data["modules"].values())):
            raise ValueError("unexpected fields")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"the interpreter probe printed something unexpected: {exc}") from exc
    return data


def _runtime(interpreter: str, hashed: bool = True) -> dict:
    """The interpreter's real code as the record pins it: paths, modules and file digests.

    ``files`` maps each canonical path to its sha256, or None for a cached bytecode
    file that does not exist (it must stay absent). Without ``hashed`` every digest
    is None and only the file set counts. Raises ValueError when the interpreter
    cannot be probed or a file it loads cannot be read.
    """
    data = _probe(interpreter)
    image = _canonical(data["image"])
    modules = {name: [_canonical(origin), package] for name, (origin, _cached, package) in data["modules"].items()}
    files: set[str] = {image, *(origin for origin, _package in modules.values())}
    optional = {_canonical(cached) for _origin, cached, _package in data["modules"].values() if cached}
    files.update(_canonical(path) for path in data["libraries"] if os.path.isfile(path))
    if os.name == "nt":
        folders = {os.path.dirname(image), *(os.path.dirname(_canonical(path)) for path in data["libraries"])}
        folders.update(_canonical(path) for path in data["path"] if os.path.basename(path).lower() == "dlls")
        for folder in folders:
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            files.update(_canonical(os.path.join(folder, name)) for name in names
                         if name.lower().endswith((".dll", ".pyd")))
    digests: dict[str, str | None] = {}
    for path in sorted(files | optional):
        if not hashed:
            digests[path] = None
            continue
        try:
            digests[path] = _sha256(path)
        except FileNotFoundError:
            if path not in optional or path in files:
                raise ValueError(f"the interpreter loads {path}, which cannot be found") from None
            digests[path] = None
        except OSError as exc:
            raise ValueError(f"cannot hash {path}: {exc}") from exc
    return {"image": image, "path": [_canonical(path) for path in data["path"]], "suffixes": data["suffixes"],
            "modules": modules, "files": digests}


def _runtime_problems(runtime: dict, interpreter: str, base: str) -> list[str]:
    """What is wrong with a runtime without running it: startup files, shadows, the image.

    Startup files: a ``._pth`` file or a ``python*.zip`` beside the image, the
    interpreter or in a ``sys.path`` folder, and a ``sys.path`` entry that is a file.
    Shadows: a file the import system would find before a recorded module. Image: a
    native interpreter must run itself or the base its ``pyvenv.cfg`` names.
    """
    problems = []
    folders = {os.path.dirname(runtime["image"]), os.path.dirname(interpreter), *runtime["path"]}
    for folder in sorted(folders):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in sorted(names):
            low = name.lower()
            if low.endswith("._pth") or (low.startswith("python") and low.endswith(".zip")):
                problems.append(f"{os.path.join(folder, name)} changes the interpreter's startup path; "
                                "remove it")
    problems.extend(f"the interpreter path entry {path} is a file" for path in runtime["path"] if os.path.isfile(path))
    suffixes = [*runtime["suffixes"], ".py", ".pyc"]
    for name, (origin, package) in sorted(runtime["modules"].items()):
        head, _, leaf = name.rpartition(".")
        if head:
            parent = runtime["modules"].get(head)
            if parent is None or not parent[1]:
                continue
            search = [os.path.dirname(parent[0])]
        else:
            search = runtime["path"]
        found = os.path.dirname(os.path.dirname(origin) if package else origin)
        for folder in search:
            candidates = [os.path.join(folder, leaf, "__init__" + suffix) for suffix in suffixes]
            candidates += [os.path.join(folder, leaf + suffix) for suffix in suffixes]
            for candidate in candidates:
                # The folders are canonical already, so only a file that exists needs resolving.
                if os.path.normcase(candidate) == origin:
                    break
                if os.path.isfile(candidate):
                    if _canonical(candidate) != origin:
                        problems.append(f"{candidate} would be imported as {name} instead of {origin}")
                    break
            if folder == found:
                break
    try:
        native = _native(interpreter)
    except ValueError as exc:
        return [*problems, str(exc)]
    if native and runtime["image"] not in {interpreter, base}:
        problems.append(f"the interpreter {interpreter} runs {runtime['image']}, which is neither it "
                        f"nor the base interpreter its configuration names ({base or 'none'})")
    return problems


def _expected(repo: Path, name: str, python: Path | str) -> str:
    return render_hook(name, canonical_python(python), GUARD_PATH, live.live_dir(repo), live.baseline_path(repo),
                       integrity_record(repo), _sha256(GUARD_PATH))


def _hooks_path_config(repo: Path) -> str | None:
    proc = _git(["config", "--get", "core.hooksPath"], Path(repo), protected=True)
    value = proc.stdout.strip()
    return value if proc.returncode == 0 and value else None


def _is_relative(value: str) -> bool:
    if value.startswith("~"):
        return False
    return not (os.path.isabs(value) or Path(value).is_absolute() or Path(value).drive)


def _relative_hooks_path(repo: Path) -> bool:
    value = _hooks_path_config(repo)
    return value is not None and _is_relative(value)


_RELATIVE_MESSAGE = (
    "core.hooksPath is relative ({value!r}). A relative path resolves per worktree, so a "
    "linked worktree would not see the hooks. Set core.hooksPath to an absolute path, or unset it."
)


def _read(path: Path) -> str | None:
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def _is_ours(path: Path) -> bool:
    text = _read(path)
    return text is not None and any(line.strip() == MARKER for line in text.split("\n"))


def _inside(path: Path, folder: Path) -> bool:
    """True when ``path`` lies in or equals ``folder`` (symlinks and case normalised)."""
    inner = os.path.normcase(os.path.realpath(path))
    outer = os.path.normcase(os.path.realpath(folder))
    try:
        return os.path.commonpath([inner, outer]) == outer
    except ValueError:
        return False


def _tracked(repo: Path, folder: Path, paths: list[Path]) -> list[Path]:
    """Files among ``paths`` that git tracks, when ``folder`` is inside the working tree."""
    top = _git(["rev-parse", "--show-toplevel"], Path(repo)).stdout.strip()
    common = live.live_dir(repo).parents[1]
    if not top or not _inside(folder, Path(top)) or _inside(folder, common):
        return []
    return [
        p for p in paths
        if _git(["ls-files", "--error-unmatch", "--", str(p)], Path(top)).returncode == 0
    ]


def install(repo: Path, python: Path | str = sys.executable) -> list[Path]:
    """Write the five hooks. Validates everything first; on refusal nothing is written."""
    repo = Path(repo)
    if live.read_live(repo).state == "live":
        raise ValueError("refusing to install while a rabbit is live; end or recover the run first")
    value = _hooks_path_config(repo)
    if value is not None and _is_relative(value):
        raise ValueError(_RELATIVE_MESSAGE.format(value=value))
    folder = hooks_dir(repo)
    interpreter = canonical_python(python)
    if not os.path.isfile(interpreter):
        raise ValueError(f"refusing to install: the interpreter is not an existing file: {interpreter}")
    if not GUARD_PATH.is_file():
        raise ValueError(f"refusing to install: the guard script is missing: {GUARD_PATH}")
    record = integrity_record(repo)
    top = _git(["rev-parse", "--show-toplevel"], repo).stdout.strip()
    common = _common(repo)
    if _inside(record, common) or (top and _inside(record, Path(top))):
        raise ValueError(f"refusing to install: the integrity record would be inside the repository: {record}")
    rendered = {name: _expected(repo, name, python) for name in HOOK_NAMES}  # may raise ValueError
    body = {
        "common": _canonical(common),
        "hooks_dir": _canonical(folder),
        "interpreter": interpreter,
        "interpreter_sha256": _sha256(interpreter),
        "guard": str(GUARD_PATH),
        "guard_sha256": _sha256(GUARD_PATH),
        **_venv_files(python),
    }
    for key in ("venv_config", "base_interpreter"):
        body[key + "_sha256"] = _sha256(body[key]) if body[key] else ""
    body["runtime"] = _runtime(interpreter)
    problems = _runtime_problems(body["runtime"], interpreter, body["base_interpreter"])
    if problems:
        raise ValueError("refusing to install: " + "; ".join(problems))
    files = {name: folder / name for name in HOOK_NAMES}
    users = {name: folder / f"{name}{USER_SUFFIX}" for name in HOOK_NAMES}

    tracked = _tracked(repo, folder, [*files.values(), *users.values()])
    if tracked:
        raise ValueError(
            "refusing to install: these hook files are tracked by git: "
            + ", ".join(str(p) for p in tracked)
        )

    moves: list[str] = []
    for name, path in files.items():
        if not path.exists() and not path.is_symlink():
            continue
        if _is_ours(path):
            text = _read(path) or ""
            live_arg = f"--live-dir {sh_quote(live.live_dir(repo))} "
            if live_arg not in text:
                raise ValueError(
                    f"hook {path} belongs to another repository (different live dir); the hooks "
                    "folder is shared. Give each repository its own core.hooksPath."
                )
            continue
        if users[name].exists() or users[name].is_symlink():
            raise ValueError(f"refusing to install: {users[name]} already exists")
        moves.append(name)

    record.parent.mkdir(parents=True, exist_ok=True)
    fd, staged = tempfile.mkstemp(prefix=".rr-", suffix=".tmp", dir=str(record.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(body, indent=2) + "\n")
        os.replace(staged, record)
    finally:
        Path(staged).unlink(missing_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    for name in moves:
        os.rename(files[name], users[name])
    written: list[Path] = []
    for name in HOOK_NAMES:
        path = files[name]
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(rendered[name])
        os.chmod(path, 0o755)
        written.append(path)
    live.ensure_live_dir(repo)
    return written


def uninstall(repo: Path) -> None:
    """Delete our hooks, restore each moved user hook, then drop the integrity record.

    Leaves the live folder alone. A hook of ours that is left behind refuses, since
    its record is gone.
    """
    folder = hooks_dir(Path(repo))
    for name in HOOK_NAMES:
        path = folder / name
        user = folder / f"{name}{USER_SUFFIX}"
        if path.exists() or path.is_symlink():
            if not _is_ours(path):
                continue  # not ours: leave it, and leave any user hook where it is
            path.unlink()
        if user.exists() or user.is_symlink():
            os.rename(user, path)
    integrity_record(Path(repo)).unlink(missing_ok=True)


def _record_problems(repo: Path, folder: Path, python: Path | str) -> list[str]:
    """Differences between the integrity record and what the code derives itself.

    No path is taken from the record: the guard is ``GUARD_PATH``, the interpreter
    is ``canonical_python(python)``, the common dir and the hooks folder come from git.
    """
    try:
        record = integrity_record(repo)
        with open(record, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return [f"integrity record missing ({record}); the guard refuses every commit until "
                "containment is reinstalled"]
    except (OSError, ValueError) as exc:
        return [f"integrity record unreadable: {exc}"]
    if (not isinstance(data, dict) or set(data) != set(RECORD_FIELDS)
            or not all(isinstance(data[key], str) for key in RECORD_FIELDS if key != "runtime")
            or not _runtime_shaped(data["runtime"])):
        return [f"integrity record malformed: {record}"]
    interpreter = canonical_python(python)
    want = {
        "common": _canonical(_common(repo)),
        "hooks_dir": _canonical(folder),
        "interpreter": interpreter,
        "guard": str(GUARD_PATH),
    }
    try:
        want.update(_venv_files(python))
    except (OSError, ValueError) as exc:
        return [f"cannot check venv configuration: {exc}"]
    problems = [f"integrity record names {key} {data[key]!r}, expected {value!r}"
                for key, value in want.items() if data[key] != value]
    hashes = [("guard_sha256", GUARD_PATH), ("interpreter_sha256", interpreter)]
    for key in ("venv_config", "base_interpreter"):
        if want[key]:
            hashes.append((key + "_sha256", want[key]))
        elif data[key + "_sha256"]:
            problems.append(f"integrity record holds a digest for an absent {key}")
    for key, path in hashes:
        try:
            actual = _sha256(path)
        except OSError as exc:
            problems.append(f"cannot hash {path}: {exc}")
            continue
        if actual != data[key]:
            problems.append(f"{path} changed since install (sha256 {actual}, recorded {data[key]})")
    problems.extend(_runtime_check(data["runtime"], interpreter, want["base_interpreter"]))
    return problems


def _runtime_shaped(runtime: object) -> bool:
    return (isinstance(runtime, dict) and set(runtime) == {"image", "path", "suffixes", "modules", "files"}
            and isinstance(runtime["image"], str)
            and isinstance(runtime["path"], list) and all(isinstance(p, str) for p in runtime["path"])
            and isinstance(runtime["suffixes"], list) and all(isinstance(s, str) for s in runtime["suffixes"])
            and isinstance(runtime["modules"], dict)
            and all(isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and isinstance(v[1], bool)
                    for v in runtime["modules"].values())
            and isinstance(runtime["files"], dict)
            and all(v is None or isinstance(v, str) for v in runtime["files"].values()))


def _runtime_check(recorded: dict, interpreter: str, base: str) -> list[str]:
    """Compare the interpreter's real code with the record.

    Every recorded file is hashed here, by the checking process, before the
    interpreter runs again; the startup path and shadows are checked from the record.
    Only then is the interpreter probed, and what it reports must match the record.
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
        current = _runtime(interpreter, hashed=False)
    except ValueError as exc:
        return [*problems, str(exc)]
    for key in ("image", "path", "suffixes", "modules"):
        if current[key] != recorded[key]:
            problems.append(f"the interpreter's {key} changed since install")
    added = sorted(set(current["files"]) - set(recorded["files"]))
    removed = sorted(set(recorded["files"]) - set(current["files"]))
    if added or removed:
        problems.append(f"the interpreter loads other files since install (new: {added[:5]}, "
                        f"no longer: {removed[:5]})")
    return problems


def check(repo: Path, python: Path | str = sys.executable) -> list[str]:
    """Problems with the installed hooks; empty when each is byte-identical and the record matches."""
    repo = Path(repo)
    problems: list[str] = []
    value = _hooks_path_config(repo)
    if value is not None and _is_relative(value):
        problems.append(_RELATIVE_MESSAGE.format(value=value))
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
            raw = path.read_bytes()
            want = _expected(repo, name, python).encode("utf-8")
        except (OSError, ValueError) as exc:
            problems.append(f"{name}: cannot check: {exc}")
            continue
        if raw != want:
            problems.append(f"{name}: differs from the installed Red Rabbit hook ({path})")
        elif sys.platform != "win32" and not os.access(path, os.X_OK):
            problems.append(f"{name}: not executable ({path})")
    return problems
