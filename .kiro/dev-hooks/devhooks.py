"""Helpers for the development hooks committed under .kiro/hooks/.

Standard library only. Every path is worked out from this file's own location, so
nothing here depends on a user name, an absolute path or a virtual environment.

Sub-commands (the first argument):

  focused-tests   run only the test files that belong to the saved Python file
  privacy         scan added lines and untracked files for user and scratch paths
  spec-links      check that requirements, design and tasks of a spec still agree

Rules that hold for every sub-command:

* The exit code is always 0. A development hook never blocks anyone.
* A missing tool (git, pytest) gives one clear line and exit 0.
* Every command is an argument list. A file name is never part of a shell string.
* Git runs with the strict profile below.
"""

from __future__ import annotations

import codecs
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GIT_PROFILE = "'safe.bareRepository=explicit' 'core.fsmonitor='"
MAX_TEST_FILES = 8
MAX_REPORTED = 30
MAX_SCAN_BYTES = 1_000_000


def say(tag: str, message: str) -> None:
    print(f"dev-hook {tag}: {message}", flush=True)


def child_env(extra_pythonpath: list[Path] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_CONFIG_PARAMETERS"] = GIT_PROFILE
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra_pythonpath:
        env["PYTHONPATH"] = os.pathsep.join(str(p) for p in extra_pythonpath)
    return env


def run_git(args: list[str]) -> subprocess.CompletedProcess | None:
    """Run git with an argument list. None when git is missing or cannot be run."""
    if shutil.which("git") is None:
        return None
    try:
        return subprocess.run(
            ["git", *args],
            cwd=ROOT,
            env=child_env(),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def read_payload() -> object:
    """The JSON the hook receives on stdin, or None when there is none or it is not JSON."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return None
        text = sys.stdin.read()
    except (OSError, ValueError):
        return None
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def payload_strings(node: object, depth: int = 0) -> list[str]:
    """Every short string value in a JSON payload, to look for file paths."""
    if depth > 12:
        return []
    found: list[str] = []
    if isinstance(node, str):
        if 0 < len(node) <= 1024 and "\x00" not in node and "\n" not in node:
            found.append(node)
    elif isinstance(node, dict):
        for value in node.values():
            found.extend(payload_strings(value, depth + 1))
    elif isinstance(node, list):
        for value in node:
            found.extend(payload_strings(value, depth + 1))
    return found


def repo_relative(candidate: str) -> str | None:
    """``candidate`` as a ``/`` path inside the repository, or None when outside it."""
    try:
        path = Path(candidate)
        if not path.is_absolute():
            path = ROOT / path
        rel = path.resolve().relative_to(ROOT.resolve())
    except (OSError, ValueError, RuntimeError):
        return None
    return rel.as_posix()


def payload_files(payload: object) -> list[str]:
    seen: list[str] = []
    for text in payload_strings(payload):
        rel = repo_relative(text)
        if rel and rel != "." and rel not in seen and (ROOT / rel).is_file():
            seen.append(rel)
    return seen


def changed_files() -> list[tuple[str, str | None]] | None:
    """Changed files and their rename/copy sources (relative, ``/``), or None without git."""
    result = run_git(["status", "--porcelain=v1", "-z", "--untracked-files=all", "--find-renames"])
    if result is None or result.returncode != 0:
        return None
    entries = result.stdout.split("\x00")
    files: list[tuple[str, str | None]] = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status, name = entry[:2], entry[3:]
        original = None
        if "R" in status or "C" in status:
            original = entries[i]
            i += 1  # the original name of a rename or copy follows
        if "D" in status:
            continue
        files.append((name, original))
    return files


# ---------------------------------------------------------------- focused-tests


def tests_for(rel: str) -> list[Path]:
    """The test files that belong to one repository-relative Python file."""
    parts = rel.split("/")
    name = parts[-1]
    if not name.endswith(".py"):
        return []
    if parts[0] == "skeleton" and len(parts) >= 3 and parts[1] == "tests":
        return [ROOT / rel] if name.startswith("test_") else []
    if parts[0] == "apps" and len(parts) >= 4 and parts[2] == "tests":
        return [ROOT / rel] if name.startswith("test_") else []
    if parts[0] == "skeleton" and len(parts) >= 3 and parts[1] == "redrabbit":
        tests_dir, package_parts = ROOT / "skeleton" / "tests", parts[2:-1]
    elif parts[0] == "apps" and len(parts) >= 4:
        tests_dir, package_parts = ROOT / "apps" / parts[1] / "tests", parts[3:-1]
    else:
        return []
    stem = name[:-3].lstrip("_")
    if stem in ("init", "main"):
        stem = parts[-2].lstrip("_")
    prefixes = [stem]
    if package_parts:
        pkg = package_parts[-1].lstrip("_")
        for short in {pkg, pkg.removesuffix("server")}:
            if short:
                prefixes.append(f"{short}_{stem}")
    found: list[Path] = []
    if tests_dir.is_dir():
        for prefix in prefixes:
            for pattern in (f"test_{prefix}.py", f"test_{prefix}_*.py"):
                for hit in sorted(tests_dir.glob(pattern)):
                    if hit not in found:
                        found.append(hit)
    return found


def in_scope(rel: str) -> bool:
    parts = rel.split("/")
    if not rel.endswith(".py") or len(parts) < 3:
        return False
    return (parts[0] == "skeleton" and parts[1] in ("redrabbit", "tests")) or parts[0] == "apps"


def focused_tests() -> None:
    tag = "focused-tests"
    for needed in ("pytest", "hypothesis"):
        # skeleton/tests/conftest.py imports hypothesis, so the suite needs both.
        if importlib.util.find_spec(needed) is None:
            say(tag, f"skipped, {needed} is not installed for this Python")
            return
    payload = read_payload()
    saved = [rel for rel in payload_files(payload) if in_scope(rel)]
    source = "saved file"
    if not saved:
        changed = changed_files()
        if changed is None:
            say(tag, "skipped, could not tell which file was saved and git is not available")
            return
        saved = [rel for rel, _ in changed if in_scope(rel) and (ROOT / rel).is_file()]
        source = "changed files"
    files: list[Path] = []
    for rel in saved:
        for test in tests_for(rel):
            if test not in files:
                files.append(test)
    if not saved:
        say(tag, "nothing to run, no Python file of skeleton/redrabbit or apps/ is involved")
        return
    if not files:
        say(tag, f"no focused test file found for {len(saved)} {source}, nothing run")
        return
    if len(files) > MAX_TEST_FILES:
        say(tag, f"{len(files)} test files match, running the first {MAX_TEST_FILES}")
        files = files[:MAX_TEST_FILES]
    path_entries = [ROOT / "skeleton", ROOT / "apps" / "guarddrill"]
    for rel in saved:
        parts = rel.split("/")
        if parts[0] == "apps" and len(parts) > 1:
            app_dir = ROOT / "apps" / parts[1]
            if app_dir not in path_entries:
                path_entries.append(app_dir)
    names = ", ".join(f.relative_to(ROOT).as_posix() for f in files)
    say(tag, f"running {names}")
    try:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
             "--", *[str(f) for f in files]],
            cwd=ROOT,
            env=child_env(path_entries),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        say(tag, f"skipped, pytest could not be started ({type(exc).__name__})")
        return
    tail = [line for line in result.stdout.splitlines() if line.strip()][-15:]
    for line in tail:
        print(line)
    verdict = "passed" if result.returncode == 0 else f"FAILED (pytest exit code {result.returncode})"
    say(tag, verdict)


# ---------------------------------------------------------------------- privacy

# The patterns are assembled from pieces so this file never contains a literal
# example of the paths it looks for.
_SEP = r"[\\/]+"
_PLACEHOLDER_START = r"(?![<{%$.\[]|(?:Public|Default|Shared|All Users)\b)"
_NAME = r"[^\\/\s\"'<>|:*?`,;()]+"
PRIVACY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("windows user folder",
     re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:" + _SEP + "Users" + _SEP + _PLACEHOLDER_START + _NAME,
                re.IGNORECASE)),
    ("unix home folder",
     re.compile(r"(?<![\w.~$}])/home/" + _PLACEHOLDER_START + r"[A-Za-z_][\w.-]*/")),
    ("macos user folder",
     re.compile(r"(?<![\w.~$}:A-Za-z])/Users/" + _PLACEHOLDER_START + r"[A-Za-z_][\w.-]*/")),
    ("windows temp folder",
     re.compile(r"AppData" + _SEP + "Local" + _SEP + "Temp\\b", re.IGNORECASE)),
    ("scratch temp folder",
     re.compile(r"(?<![\w.~$}])/(?:tmp|var/folders|private/var/folders)/" + r"[\w.@+-]+")),
    ("scratch drive folder",
     re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:" + _SEP + r"(?:Temp|tmp)" + _SEP, re.IGNORECASE)),
    ("pytest scratch folder", re.compile(r"\bpytest-of-[\w.-]+")),
]


def scan_text(text: str) -> list[tuple[int, str, str]]:
    hits: list[tuple[int, str, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for label, pattern in PRIVACY_PATTERNS:
            match = pattern.search(line)
            if match:
                hits.append((number, label, match.group(0)[:80]))
    return hits


def privacy(stop_json: bool) -> None:
    tag = "privacy"

    def note(message: str) -> None:
        # Keep Stop hook stdout empty; findings are informational on stderr.
        print(f"dev-hook {tag}: {message}", file=sys.stderr if stop_json else sys.stdout, flush=True)

    changed = changed_files()
    if changed is None:
        note("skipped, git is not available or this folder is not a git checkout")
        return
    result = run_git(["ls-files", "--others", "--exclude-standard", "-z"])
    if result is None or result.returncode != 0:
        note("skipped, git could not list untracked files")
        return
    untracked = set(result.stdout.split("\x00"))
    findings: list[str] = []
    scanned = 0
    for rel, original in changed:
        if rel == ".git" or rel.startswith(".git/"):
            continue
        path = ROOT / rel
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_SCAN_BYTES:
                continue
        except OSError:
            continue
        added: list[tuple[int, str]] = []
        if rel in untracked:
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if b"\x00" in data:
                continue
            added = list(enumerate(data.decode("utf-8", errors="replace").splitlines(), start=1))
        else:
            paths = [rel]
            if original is not None:
                paths.append(original)
            result = run_git(["--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv",
                              "--no-color", "--find-renames", "--no-prefix", "-U0", "HEAD", "--", *paths])
            if result is None or result.returncode != 0:
                note(f"skipped {rel}, git could not provide added lines")
                continue
            number = None
            selected = False
            for line in result.stdout.splitlines():
                if line.startswith("diff --git "):
                    number, selected = None, False
                    continue
                if number is None and line.startswith("+++ "):
                    name = line[4:].split("\t", 1)[0]
                    if name.startswith('"') and name.endswith('"'):
                        name = codecs.escape_decode(name[1:-1].encode("utf-8"))[0].decode(
                            "utf-8", errors="replace")
                    selected = name == rel
                    continue
                if not selected:
                    continue
                hunk = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
                if hunk:
                    number = int(hunk.group(1))
                elif number is not None:
                    if line.startswith("+"):
                        added.append((number, line[1:]))
                        number += 1
                    elif line.startswith(" "):
                        number += 1
        scanned += 1
        for number, line in added:
            for _, label, shown in scan_text(line):
                findings.append(f"{rel}:{number}: {label}: {shown}")
    if not findings:
        note(f"clean, {scanned} changed file(s) scanned")
        return
    shown_lines = findings[:MAX_REPORTED]
    more = len(findings) - len(shown_lines)
    lines = [f"Privacy check found {len(findings)} hit(s) in added lines or untracked files:"]
    lines += shown_lines
    if more > 0:
        lines.append(f"... and {more} more")
    for line in lines:
        note(line)


# ------------------------------------------------------------------- spec-links

_REQ_HEAD = re.compile(r"^#{2,4}\s+Requirement\s+(\d+)\b")
_CRITERIA_HEAD = re.compile(r"^#{3,5}\s+Acceptance Criteria\b", re.IGNORECASE)
_ANY_HEAD = re.compile(r"^#{1,6}\s")
_NUMBERED = re.compile(r"^\s{0,3}(\d+)\.\s+\S")
_AC_ID = re.compile(r"\bAC-\d+\b")
_REQ_LIST = re.compile(
    r"Requirements?\s+(\d+(?:\.\d+)?(?:(?:\s*,\s*|\s+and\s+|\s+to\s+)\d+(?:\.\d+)?)*)")
_TASK_REQ_LINE = re.compile(r"_Requirements?:\s*(.*)")


def requirement_ids(text: str) -> tuple[set[str], set[str]]:
    """(requirement numbers, criterion ids ``N.M`` and ``AC-n`` labels) a requirements file defines."""
    numbers: set[str] = set()
    criteria: set[str] = set()
    current: str | None = None
    in_criteria = False
    for line in text.splitlines():
        head = _REQ_HEAD.match(line)
        if head:
            current, in_criteria = head.group(1), False
            numbers.add(current)
            continue
        if _CRITERIA_HEAD.match(line):
            in_criteria = True
            continue
        if _ANY_HEAD.match(line):
            in_criteria = False
            continue
        if in_criteria and current is not None:
            item = _NUMBERED.match(line)
            if item:
                criteria.add(f"{current}.{int(item.group(1))}")
    labels = set(_AC_ID.findall(text))
    return numbers, criteria | labels


def _expand(token_text: str) -> set[str]:
    """Tokens of a reference list such as ``4.10 to 4.12, 5`` (ranges of one requirement expand)."""
    tokens: set[str] = set()
    for match in re.finditer(r"(\d+)\.(\d+)\s+to\s+(\d+)\.(\d+)", token_text):
        a, b, c, d = (int(x) for x in match.groups())
        if a == c and 0 < b <= d <= b + 200:
            tokens.update(f"{a}.{n}" for n in range(b, d + 1))
    tokens.update(re.findall(r"\d+(?:\.\d+)?", token_text))
    return tokens


def references(text: str, tasks_style: bool) -> set[str]:
    refs: set[str] = set(_AC_ID.findall(text))
    for line in text.splitlines():
        if tasks_style:
            hit = _TASK_REQ_LINE.search(line)
            if hit:
                refs |= _expand(hit.group(1))
        for match in _REQ_LIST.finditer(line):
            refs |= _expand(match.group(1))
    return refs


def check_spec(spec_dir: Path) -> list[str]:
    name = spec_dir.name
    req_path = spec_dir / "requirements.md"
    if not req_path.is_file():
        return [f"{name}: no requirements.md, nothing to compare"]

    def load(file: str) -> str | None:
        path = spec_dir / file
        if not path.is_file():
            return None
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    req_text = load("requirements.md") or ""
    numbers, defined = requirement_ids(req_text)
    if numbers:
        # Criteria are numbered N.M here, so any AC-n in the text is example prose.
        defined = {d for d in defined if not d.startswith("AC-")}
    labels = {d for d in defined if d.startswith("AC-")}
    dotted = defined - labels
    design, tasks = load("design.md"), load("tasks.md")
    problems: list[str] = []
    for file, text in (("design.md", design), ("tasks.md", tasks)):
        if text is None:
            problems.append(f"{name}: {file} is missing")
    ref_sets: dict[str, set[str]] = {}
    if tasks is not None:
        ref_sets["tasks.md"] = references(tasks, True)
    if design is not None:
        ref_sets["design.md"] = references(design, False)
    if numbers:
        ref_sets = {k: {r for r in v if not r.startswith("AC-")} for k, v in ref_sets.items()}
    for file, refs in ref_sets.items():
        for ref in sorted(refs, key=_sort_key):
            if ref.startswith("AC-"):
                ok = ref in labels or not labels
            elif "." in ref:
                ok = ref in dotted or not dotted
            else:
                ok = ref in numbers or not numbers
            if not ok:
                problems.append(f"{name}: {file} refers to {ref}, which requirements.md does not define")
    if ref_sets:
        used = set().union(*ref_sets.values())
        loose = sorted((dotted | labels) - used, key=_sort_key)
        if loose and "tasks.md" in ref_sets:
            sample = ", ".join(loose[:12]) + (" ..." if len(loose) > 12 else "")
            problems.append(
                f"{name}: {len(loose)} criterion id(s) in requirements.md that neither tasks.md "
                f"nor design.md mentions: {sample}")
    return problems


def _sort_key(token: str) -> tuple:
    return (tuple(int(n) for n in re.findall(r"\d+", token)), token)


def spec_links() -> None:
    tag = "spec-links"
    specs_root = ROOT / ".kiro" / "specs"
    if not specs_root.is_dir():
        say(tag, "skipped, this checkout has no .kiro/specs folder")
        return
    payload = read_payload()
    touched: list[Path] = []
    for rel in payload_files(payload):
        parts = rel.split("/")
        if len(parts) >= 4 and parts[0] == ".kiro" and parts[1] == "specs":
            spec = specs_root / parts[2]
            if spec.is_dir() and spec not in touched:
                touched.append(spec)
    if not touched:
        touched = sorted(p for p in specs_root.iterdir() if p.is_dir())
    total = 0
    for spec in touched:
        problems = check_spec(spec)
        total += len(problems)
        for problem in problems:
            say(tag, problem)
    if total == 0:
        say(tag, f"ok, {len(touched)} spec(s) checked, requirements, design and tasks agree")


COMMANDS = {"focused-tests", "privacy", "spec-links"}


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in COMMANDS:
        say("usage", "devhooks.py focused-tests | privacy [--stop-json] | spec-links")
        return 0
    command = argv[1]
    try:
        if command == "focused-tests":
            focused_tests()
        elif command == "privacy":
            privacy("--stop-json" in argv[2:])
        else:
            spec_links()
    except Exception as exc:  # a development hook must never block anyone
        say(command, f"skipped, unexpected {type(exc).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
