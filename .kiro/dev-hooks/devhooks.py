"""The helper behind the development hooks in .kiro/hooks/dev-*.json.

Usage: ``devhooks.py focused-tests | privacy [--stop-json] | spec-links``.

* ``focused-tests`` runs the test files that belong to the Python file just saved.
* ``privacy`` looks for user folders and scratch folders in added lines and in
  untracked files.
* ``spec-links`` checks that the requirements, design and tasks of a spec agree.

Promises shared by all three (spec: .kiro/specs/dev-hooks):

* The exit code is 0, always; a development hook must not get in anyone's way.
* A missing tool (git, pytest, hypothesis) is reported as one line.
* Processes start from argument lists; a file name is never shell text.
* Git runs with the strict profile in ``GIT_PROFILE``.
* Only the standard library is used, and every location is derived from where
  this file sits, so nothing depends on a user, a machine or a venv.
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
from itertools import chain
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GIT_PROFILE = "'safe.bareRepository=explicit' 'core.fsmonitor='"
MAX_TEST_FILES = 8
MAX_REPORTED = 30
MAX_SCAN_BYTES = 1_000_000
GIT_TIMEOUT_SECONDS = 60
PYTEST_TIMEOUT_SECONDS = 600
MAX_PAYLOAD_DEPTH = 12
MAX_PAYLOAD_STRING = 1024
TAIL_LINES = 15


def say(tag: str, message: str) -> None:
    line = f"dev-hook {tag}: {message}"
    print(line, flush=True)


def child_env(extra_pythonpath: list[Path] | None = None) -> dict[str, str]:
    """The environment for a child process: ours, plus the strict git profile."""
    env = {**os.environ, "GIT_CONFIG_PARAMETERS": GIT_PROFILE, "PYTHONDONTWRITEBYTECODE": "1"}
    if extra_pythonpath:
        env["PYTHONPATH"] = os.pathsep.join(map(str, extra_pythonpath))
    return env


def run_git(args: list[str]) -> subprocess.CompletedProcess | None:
    """``git <args>`` in the repository; None when git is absent or cannot run."""
    if not shutil.which("git"):
        return None
    try:
        return subprocess.run(["git", *args], cwd=ROOT, env=child_env(), capture_output=True,
                              encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_SECONDS,
                              check=False)
    except (OSError, subprocess.SubprocessError):
        return None


# == input ==


def _stdin_text() -> str | None:
    stream = sys.stdin
    try:
        return None if stream is None or stream.isatty() else stream.read()
    except (OSError, ValueError):
        return None


def read_payload() -> object:
    """The hook's JSON payload from stdin; None when there is none or it does not parse."""
    text = _stdin_text()
    try:
        return json.loads(text) if text is not None and text.strip() else None
    except (ValueError, RecursionError):
        return None


def payload_strings(node: object, depth: int = 0) -> list[str]:
    """The short one-line strings anywhere in a payload: candidates for file paths."""
    if depth > MAX_PAYLOAD_DEPTH:
        return []
    if isinstance(node, str):
        usable = 0 < len(node) <= MAX_PAYLOAD_STRING and "\x00" not in node and "\n" not in node
        return [node] if usable else []
    if isinstance(node, dict):
        children = list(node.values())
    elif isinstance(node, list):
        children = node
    else:
        return []
    collected: list[str] = []
    for child in children:
        collected += payload_strings(child, depth + 1)
    return collected


def repo_relative(candidate: str) -> str | None:
    """``candidate`` as a ``/`` path inside the repository; None outside it or on error."""
    try:
        path = Path(candidate)
        if not path.is_absolute():
            path = ROOT / path
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except (OSError, ValueError, RuntimeError):
        return None


def payload_files(payload: object) -> list[str]:
    """Existing repository files the payload names, first mention first, no repeats."""
    files: list[str] = []
    for candidate in payload_strings(payload):
        rel = repo_relative(candidate)
        if not rel or rel == "." or rel in files:
            continue
        if (ROOT / rel).is_file():
            files.append(rel)
    return files


def _status_entries(fields: list[str]):
    """(code, path, earlier name or None) for each entry of ``git status -z``.

    A rename or copy entry is followed by one more field, the name it had before;
    when that field is missing, ``list.pop`` raises IndexError, as it always has.
    """
    pending = fields[::-1]
    while pending:
        entry = pending.pop()
        if len(entry) < 4:
            continue
        code = entry[:2]
        earlier = pending.pop() if ("R" in code or "C" in code) else None
        yield code, entry[3:], earlier


def changed_files() -> list[tuple[str, str | None]] | None:
    """(path, original path of a rename or copy) for each changed file; None without git."""
    status = run_git(["status", "--porcelain=v1", "-z", "--untracked-files=all", "--find-renames"])
    if status is None or status.returncode != 0:
        return None
    entries = _status_entries(status.stdout.split("\x00"))
    return [(path, earlier) for code, path, earlier in entries if "D" not in code]


# == focused-tests ==


def _tests_folder(parts: list[str]) -> tuple[Path, list[str]] | None:
    """The tests folder of a source file and the package folders between it and the file."""
    if parts[0] == "skeleton" and len(parts) >= 3 and parts[1] == "redrabbit":
        return ROOT / "skeleton" / "tests", parts[2:-1]
    if parts[0] == "apps" and len(parts) >= 4:
        return ROOT / "apps" / parts[1] / "tests", parts[3:-1]
    return None


def _in_tests_folder(parts: list[str]) -> bool:
    if parts[0] == "skeleton":
        return len(parts) >= 3 and parts[1] == "tests"
    return parts[0] == "apps" and len(parts) >= 4 and parts[2] == "tests"


def _prefixes(parts: list[str], packages: list[str]) -> list[str]:
    """The test-file prefixes of one module (Requirement 3.3, including its ``init__`` quirk)."""
    module = parts[-1][:-3].lstrip("_")
    if module in ("init", "main"):
        module = parts[-2].lstrip("_")
    found = [module]
    if packages:
        package = packages[-1].lstrip("_")
        found += [f"{short}_{module}" for short in set((package, package.removesuffix("server"))) if short]
    return found


def tests_for(rel: str) -> list[Path]:
    """The test files that go with one repository-relative path."""
    parts = rel.split("/")
    if not parts[-1].endswith(".py"):
        return []
    if _in_tests_folder(parts):
        return [ROOT / rel] if parts[-1].startswith("test_") else []
    located = _tests_folder(parts)
    if located is None or not located[0].is_dir():
        return []
    folder, packages = located
    found: list[Path] = []
    for prefix in _prefixes(parts, packages):
        for pattern in (f"test_{prefix}.py", f"test_{prefix}_*.py"):
            found += [match for match in sorted(folder.glob(pattern)) if match not in found]
    return found


def in_scope(rel: str) -> bool:
    """A Python file of the engine, its tests or an app."""
    parts = rel.split("/")
    if len(parts) < 3 or not rel.endswith(".py"):
        return False
    if parts[0] == "apps":
        return True
    return parts[0] == "skeleton" and parts[1] in ("redrabbit", "tests")


def _pythonpath_for(saved: list[str]) -> list[Path]:
    entries = [ROOT / "skeleton", ROOT / "apps" / "guarddrill"]
    for rel in saved:
        parts = rel.split("/")
        if len(parts) > 1 and parts[0] == "apps":
            app = ROOT / "apps" / parts[1]
            if app not in entries:
                entries.append(app)
    return entries


def _focus(tag: str) -> tuple[list[str], str] | None:
    """The in-scope files to find tests for and where they came from; None after a skip line."""
    named = [rel for rel in payload_files(read_payload()) if in_scope(rel)]
    if named:
        return named, "saved file"
    changes = changed_files()
    if changes is None:
        say(tag, "skipped, could not tell which file was saved and git is not available")
        return None
    return [rel for rel, _source in changes if in_scope(rel) and (ROOT / rel).is_file()], "changed files"


def focused_tests() -> None:
    tag = "focused-tests"
    # The suite's conftest imports hypothesis, so both packages are needed.
    missing = next((name for name in ("pytest", "hypothesis") if importlib.util.find_spec(name) is None), None)
    if missing is not None:
        say(tag, f"skipped, {missing} is not installed for this Python")
        return
    focus = _focus(tag)
    if focus is None:
        return
    saved, origin = focus
    if not saved:
        say(tag, "nothing to run, no Python file of skeleton/redrabbit or apps/ is involved")
        return
    selected: list[Path] = []
    for test in (test for rel in saved for test in tests_for(rel)):
        if test not in selected:
            selected.append(test)
    if not selected:
        say(tag, f"no focused test file found for {len(saved)} {origin}, nothing run")
        return
    if len(selected) > MAX_TEST_FILES:
        say(tag, f"{len(selected)} test files match, running the first {MAX_TEST_FILES}")
        selected = selected[:MAX_TEST_FILES]
    say(tag, "running " + ", ".join(path.relative_to(ROOT).as_posix() for path in selected))
    try:
        done = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                               "--", *map(str, selected)],
                              cwd=ROOT, env=child_env(_pythonpath_for(saved)), capture_output=True,
                              encoding="utf-8", errors="replace", timeout=PYTEST_TIMEOUT_SECONDS,
                              check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        say(tag, f"skipped, pytest could not be started ({type(exc).__name__})")
        return
    for line in [text for text in done.stdout.splitlines() if text.strip()][-TAIL_LINES:]:
        print(line)
    say(tag, "passed" if done.returncode == 0 else f"FAILED (pytest exit code {done.returncode})")


# == privacy ==

# Built from fragments on purpose: this source must not itself hold a path that
# the scan would flag.
_SLASHES = r"[\\/]+"
_NOT_A_PLACEHOLDER = r"(?![<{%$.\[]|(?:Public|Default|Shared|All Users)\b)"
_FOLDER_NAME = r"[^\\/\s\"'<>|:*?`,;()]+"
_POSIX_NAME = r"[A-Za-z_][\w.-]*/"
PRIVACY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("windows user folder",
     re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:" + _SLASHES + "Us" + "ers" + _SLASHES
                + _NOT_A_PLACEHOLDER + _FOLDER_NAME, re.IGNORECASE)),
    ("unix home folder",
     re.compile(r"(?<![\w.~$}])/ho" + r"me/" + _NOT_A_PLACEHOLDER + _POSIX_NAME)),
    ("macos user folder",
     re.compile(r"(?<![\w.~$}:A-Za-z])/Us" + r"ers/" + _NOT_A_PLACEHOLDER + _POSIX_NAME)),
    ("windows temp folder",
     re.compile("App" + "Data" + _SLASHES + "Local" + _SLASHES + "Temp" + r"\b", re.IGNORECASE)),
    ("scratch temp folder",
     re.compile(r"(?<![\w.~$}])/(?:t" + r"mp|var/folders|private/var/folders)/" + r"[\w.@+-]+")),
    ("scratch drive folder",
     re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:" + _SLASHES + r"(?:Temp|tmp)" + _SLASHES, re.IGNORECASE)),
    ("pytest scratch folder", re.compile(r"\bpytest-" + r"of-[\w.-]+")),
]


def scan_text(text: str) -> list[tuple[int, str, str]]:
    """(line number, label, match cut to 80 characters): one entry per pattern and line."""
    return [(number, label, hit.group(0)[:80])
            for number, line in enumerate(text.splitlines(), start=1)
            for label, pattern in PRIVACY_PATTERNS
            if (hit := pattern.search(line)) is not None]


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _diff_name(header: str) -> str:
    """The path of a ``+++`` line, with git's C quoting undone."""
    name = header[4:].split("\t", 1)[0]
    if name.startswith('"') and name.endswith('"'):
        raw = codecs.escape_decode(name[1:-1].encode("utf-8"))[0]
        name = raw.decode("utf-8", errors="replace")
    return name


def _added_lines(diff: str, rel: str) -> list[tuple[int, str]]:
    """Lines that the diff adds to ``rel``, with their line numbers in the new file."""
    added: list[tuple[int, str]] = []
    in_target = False
    line_no: int | None = None
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            in_target, line_no = False, None
        elif line_no is None and line.startswith("+++ "):
            in_target = _diff_name(line) == rel
        elif in_target:
            hunk = _HUNK.match(line)
            if hunk is not None:
                line_no = int(hunk.group(1))
            elif line_no is not None and line[:1] == "+":
                added.append((line_no, line[1:]))
                line_no += 1
            elif line_no is not None and line[:1] == " ":
                line_no += 1
    return added


def _scannable(path: Path) -> bool:
    try:
        return not path.is_symlink() and path.is_file() and path.stat().st_size <= MAX_SCAN_BYTES
    except OSError:
        return False


def _numbered_lines(rel: str, source: str | None, untracked: set[str], note) -> list[tuple[int, str]] | None:
    """The lines to scan in one changed file, or None when it is skipped."""
    path = ROOT / rel
    if rel not in untracked:
        targets = [rel, source] if source is not None else [rel]
        diff = run_git(["--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv",
                        "--no-color", "--find-renames", "--no-prefix", "-U0", "HEAD", "--", *targets])
        if diff is not None and diff.returncode == 0:
            return _added_lines(diff.stdout, rel)
        note(f"skipped {rel}, git could not provide added lines")
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data:
        return None
    return list(enumerate(data.decode("utf-8", errors="replace").splitlines(), start=1))


def _privacy_inputs() -> tuple[list[tuple[str, str | None]], set[str]] | str:
    """The changed files and the untracked names, or the reason the scan is skipped."""
    changes = changed_files()
    if changes is None:
        return "skipped, git is not available or this folder is not a git checkout"
    listing = run_git(["ls-files", "--others", "--exclude-standard", "-z"])
    if listing is None or listing.returncode != 0:
        return "skipped, git could not list untracked files"
    return changes, set(listing.stdout.split("\x00"))


def privacy(stop_json: bool) -> None:
    tag = "privacy"
    # In Stop mode stdout stays empty and the notes go to stderr; nothing here blocks.
    stream = sys.stderr if stop_json else sys.stdout

    def note(message: str) -> None:
        print(f"dev-hook {tag}: {message}", file=stream, flush=True)

    inputs = _privacy_inputs()
    if isinstance(inputs, str):
        note(inputs)
        return
    changes, untracked = inputs
    hits: list[str] = []
    scanned = 0
    for rel, source in changes:
        inside_git = rel == ".git" or rel.startswith(".git/")
        lines = None if inside_git or not _scannable(ROOT / rel) else _numbered_lines(rel, source, untracked, note)
        if lines is None:
            continue
        scanned += 1
        hits.extend(f"{rel}:{number}: {label}: {shown}"
                    for number, text in lines for _n, label, shown in scan_text(text))
    if not hits:
        note(f"clean, {scanned} changed file(s) scanned")
        return
    note(f"Privacy check found {len(hits)} hit(s) in added lines or untracked files:")
    for hit in hits[:MAX_REPORTED]:
        note(hit)
    if len(hits) > MAX_REPORTED:
        note(f"... and {len(hits) - MAX_REPORTED} more")


# == spec-links ==

_REQUIREMENT_HEADING = re.compile(r"^#{2,4}\s+Requirement\s+(\d+)\b")
_CRITERIA_HEADING = re.compile(r"^#{3,5}\s+Acceptance Criteria\b", re.IGNORECASE)
_HEADING = re.compile(r"^#{1,6}\s")
_LIST_ITEM = re.compile(r"^\s{0,3}(\d+)\.\s+\S")
_AC_LABEL = re.compile(r"\bAC-\d+\b")
_REFERENCE_LIST = re.compile(
    r"Requirements?\s+(\d+(?:\.\d+)?(?:(?:\s*,\s*|\s+and\s+|\s+to\s+)\d+(?:\.\d+)?)*)")
_TASK_REFERENCES = re.compile(r"_Requirements?:\s*(.*)")
_RANGE = re.compile(r"(\d+)\.(\d+)\s+to\s+(\d+)\.(\d+)")
_MAX_RANGE = 200


def requirement_ids(text: str) -> tuple[set[str], set[str]]:
    """The requirement numbers, and the criterion ids (``N.M`` and ``AC-n``), a file defines."""
    numbers: set[str] = set()
    criteria: set[str] = set()
    requirement, listing = None, False
    for line in text.splitlines():
        heading = _REQUIREMENT_HEADING.match(line)
        if heading is not None:
            requirement = heading.group(1)
            numbers.add(requirement)
            listing = False
        elif _CRITERIA_HEADING.match(line):
            listing = True
        elif _HEADING.match(line):
            listing = False
        elif listing and requirement is not None:
            item = _LIST_ITEM.match(line)
            if item is not None:
                criteria.add(f"{requirement}.{int(item.group(1))}")
    return numbers, criteria | set(_AC_LABEL.findall(text))


def _expand(token_text: str) -> set[str]:
    """Every id in a reference list; ``A.B to A.D`` within one requirement is filled in."""
    ids = set(re.findall(r"\d+(?:\.\d+)?", token_text))
    for found in _RANGE.finditer(token_text):
        requirement, low, last_requirement, high = (int(group) for group in found.groups())
        if requirement != last_requirement or not 0 < low <= high <= low + _MAX_RANGE:
            continue
        ids |= {f"{requirement}.{number}" for number in range(low, high + 1)}
    return ids


def references(text: str, tasks_style: bool) -> set[str]:
    """Every requirement or criterion id that a design or tasks file mentions."""
    lists = [m.group(1) for line in text.splitlines() for m in _REFERENCE_LIST.finditer(line)]
    if tasks_style:
        lists += [m.group(1) for line in text.splitlines()
                  if (m := _TASK_REFERENCES.search(line)) is not None]
    return set(_AC_LABEL.findall(text)).union(*map(_expand, lists))


def _sort_key(token: str) -> tuple:
    numbers = [int(part) for part in re.findall(r"\d+", token)]
    return tuple(numbers), token


def _read_spec_file(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
    except OSError:
        return None


def _known(ref: str, numbers: set[str], dotted: set[str], labels: set[str]) -> bool:
    """Whether requirements.md defines ``ref``; a kind it never defines is not checked."""
    if ref.startswith("AC-"):
        pool = labels
    elif "." in ref:
        pool = dotted
    else:
        pool = numbers
    return not pool or ref in pool


def check_spec(spec_dir: Path) -> list[str]:
    """Disagreements between one spec's requirements.md, design.md and tasks.md."""
    name = spec_dir.name
    if not (spec_dir / "requirements.md").is_file():
        return [f"{name}: no requirements.md, nothing to compare"]
    numbers, defined = requirement_ids(_read_spec_file(spec_dir / "requirements.md") or "")
    if numbers:
        # With numbered criteria, an AC-n in the text is only an example.
        defined = {d for d in defined if not d.startswith("AC-")}
    labels = {d for d in defined if d.startswith("AC-")}
    dotted = defined - labels
    texts = {file: _read_spec_file(spec_dir / file) for file in ("design.md", "tasks.md")}
    problems = [f"{name}: {file} is missing" for file, text in texts.items() if text is None]
    mentioned: dict[str, set[str]] = {}
    for file in ("tasks.md", "design.md"):
        if texts[file] is not None:
            refs = references(texts[file], file == "tasks.md")
            mentioned[file] = {r for r in refs if not r.startswith("AC-")} if numbers else refs
    for file, refs in mentioned.items():
        for ref in sorted(refs, key=_sort_key):
            if not _known(ref, numbers, dotted, labels):
                problems.append(f"{name}: {file} refers to {ref}, which requirements.md does not define")
    if mentioned and "tasks.md" in mentioned:
        unused = sorted((dotted | labels) - set().union(*mentioned.values()), key=_sort_key)
        if unused:
            sample = ", ".join(unused[:12]) + (" ..." if len(unused) > 12 else "")
            problems.append(f"{name}: {len(unused)} criterion id(s) in requirements.md that neither "
                            f"tasks.md nor design.md mentions: {sample}")
    return problems


_SPEC_TAG = "spec-links"


def _selected_specs(specs: Path) -> list[Path]:
    """The spec folders the payload's files sit in, or every spec folder when none do."""
    split = (rel.split("/") for rel in payload_files(read_payload()))
    names = dict.fromkeys(p[2] for p in split if len(p) >= 4 and p[:2] == [".kiro", "specs"])
    return ([specs / n for n in names if (specs / n).is_dir()]
            or sorted(e for e in specs.iterdir() if e.is_dir()))


def spec_links() -> None:
    specs = ROOT / ".kiro" / "specs"
    if specs.is_dir():
        _report_specs(_selected_specs(specs))
    else:
        say(_SPEC_TAG, "skipped, this checkout has no .kiro/specs folder")


def _report_specs(folders: list[Path]) -> None:
    shown = 0
    for shown, problem in enumerate(chain.from_iterable(map(check_spec, folders)), start=1):
        say(_SPEC_TAG, problem)
    if not shown:
        say(_SPEC_TAG, f"ok, {len(folders)} spec(s) checked, requirements, design and tasks agree")


# == dispatch ==

COMMANDS = {"focused-tests", "privacy", "spec-links"}


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else None
    if command not in COMMANDS:
        say("usage", "devhooks.py focused-tests | privacy [--stop-json] | spec-links")
        return 0
    handlers = {
        "focused-tests": focused_tests,
        "privacy": lambda: privacy("--stop-json" in argv[2:]),
        "spec-links": spec_links,
    }
    try:
        handlers[command]()
    except Exception as exc:  # a development hook never blocks: one line, then exit 0
        say(command, f"skipped, unexpected {type(exc).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
