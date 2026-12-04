# Requirements Document

## Introduction

The development hooks in `.kiro/hooks/dev-*.json` help people who work on Red Rabbit itself. Three of them call one helper, `.kiro/dev-hooks/devhooks.py`, with a sub-command: `focused-tests`, `privacy` or `spec-links`. The tests in `skeleton/tests/test_dev_hooks.py` pin the behaviour. This document states it, so the helper can be rebuilt from it.

## Glossary

- **Helper**: `.kiro/dev-hooks/devhooks.py`, standard library only.
- **Root**: the repository folder, two levels above the Helper's own resolved location.
- **Payload**: the JSON text a Kiro hook passes on stdin.
- **Strict_Git_Profile**: `GIT_CONFIG_PARAMETERS` set to `'safe.bareRepository=explicit' 'core.fsmonitor='`.
- **Line**: one stdout line of the form `dev-hook <tag>: <message>`.

## Requirements

### Requirement 1: A development hook never blocks anyone

#### Acceptance Criteria

1. THE Helper SHALL exit 0 for every sub-command, every stdin and every failure.
2. WHEN the first argument is missing or is not one of `focused-tests`, `privacy` and `spec-links`, THE Helper SHALL print the one Line `dev-hook usage: devhooks.py focused-tests | privacy [--stop-json] | spec-links`.
3. WHEN a sub-command raises any exception, THE Helper SHALL print the one Line `dev-hook <command>: skipped, unexpected <exception type name>`.
4. THE Helper SHALL start every process with an argument list, never a shell string, through exactly two `subprocess.run` calls (one for git, one for pytest), and SHALL hold no `shell=True`, `os.system` or `os.popen`.
5. THE Helper SHALL run git as `git <args>` from the Root with the Strict_Git_Profile, `PYTHONDONTWRITEBYTECODE=1`, `encoding="utf-8"`, `errors="replace"` and a 60 second deadline; WHEN git is not on `PATH`, cannot start or times out, the git call SHALL count as unavailable.
6. THE Helper's source SHALL hold no user name, no absolute path, no drive-letter or UNC path and no text that its own privacy patterns match; the patterns SHALL be built from pieces.

### Requirement 2: Payload and file names are data

#### Acceptance Criteria

1. WHEN stdin is absent, a terminal, empty, white space only, not JSON or too deeply nested to parse, THE Helper SHALL treat the Payload as absent.
2. THE Helper SHALL collect from the Payload every string value, in dictionaries and lists down to nesting depth 12, that is 1 to 1024 characters long and holds no NUL and no line feed.
3. THE Helper SHALL turn a candidate into a `/`-separated path relative to the Root (a relative candidate is taken from the Root), and SHALL give no path for a candidate outside the Root or one that cannot be resolved.
4. THE Helper SHALL take from the Payload, in order and without repeats, each such path other than `.` that names an existing file.
5. THE Helper SHALL list changed files with `git status --porcelain=v1 -z --untracked-files=all --find-renames`, skip deleted entries, and keep the original name of a rename or copy with its new name.

### Requirement 3: focused-tests

#### Acceptance Criteria

1. WHEN `pytest` or `hypothesis` cannot be found for the running Python, THE Helper SHALL print `dev-hook focused-tests: skipped, <name> is not installed for this Python` and run nothing.
2. A Python file is in scope WHEN its path has at least three parts and lies under `skeleton/redrabbit/`, `skeleton/tests/` or `apps/`; THE Helper SHALL use the in-scope Payload files, and WHEN there are none, the in-scope changed files that exist; WHEN there are none and git is unavailable, it SHALL print `dev-hook focused-tests: skipped, could not tell which file was saved and git is not available`.
3. THE Helper SHALL map a test file under `skeleton/tests/` or `apps/<app>/tests/` named `test_*.py` to itself, and a module under `skeleton/redrabbit/` or `apps/<app>/<package>/` to the files `test_<prefix>.py` and `test_<prefix>_*.py` of its tests folder, where the prefixes are the module name with its leading underscores removed (WHEN that leaves exactly `init` or `main`, as for `init.py` or `_main.py`, the name of the folder that holds the file, leading underscores removed, instead) and, for a module inside a sub-package, `<package>_<name>` and `<package without a trailing "server">_<name>`; because only leading underscores are removed, `__init__.py` and `__main__.py` give the prefixes `init__` and `main__`, so a package's `__init__.py` or `__main__.py` (for example `skeleton/redrabbit/report/__init__.py`) selects no test file; a non-Python file SHALL map to nothing.
4. WHEN nothing is in scope, THE Helper SHALL print `dev-hook focused-tests: nothing to run, no Python file of skeleton/redrabbit or apps/ is involved`; WHEN no test file matches, `dev-hook focused-tests: no focused test file found for <n> <saved file|changed files>, nothing run`.
5. WHEN more than 8 test files match, THE Helper SHALL print `<n> test files match, running the first 8` and run the first 8.
6. THE Helper SHALL print `running <files>`, run `<python> -B -m pytest -q -p no:cacheprovider -- <files>` from the Root with `PYTHONPATH` set to `skeleton`, `apps/guarddrill` and each app folder of a saved file, a 600 second deadline, then print the last 15 non-blank stdout lines and `passed` or `FAILED (pytest exit code <n>)`; WHEN pytest cannot start, `skipped, pytest could not be started (<type>)`.

### Requirement 4: privacy

#### Acceptance Criteria

1. THE Helper SHALL look for a Windows user folder, a Unix home folder, a macOS user folder, the Windows temp folder, a scratch temp folder (`/tmp`, `/var/folders`, `/private/var/folders`), a scratch drive folder (`<drive>:\Temp` or `<drive>:\tmp`) and a pytest scratch folder, and SHALL ignore placeholders (`<name>`, `{x}`, `%USERNAME%`, `$USER`, `.`, `[`), the `Public`, `Default`, `Shared` and `All Users` folders and relative paths such as `src/home/page.py`.
2. THE Helper SHALL report a hit as `<path>:<line number>: <label>: <match, at most 80 characters>`, at most one per pattern per line.
3. THE Helper SHALL scan the whole text of each untracked changed file and only the added lines of each tracked changed file, numbered as in the working file, taken from `git --literal-pathspecs diff --no-ext-diff --no-textconv --no-color --find-renames --no-prefix -U0 HEAD -- <path> [<original>]`, using only the section whose `+++` name (C-quoted names decoded) is the file itself.
4. THE Helper SHALL skip `.git`, a link, a missing file, a file over 1,000,000 bytes, an untracked file holding a NUL byte and a file whose diff git cannot give (`skipped <path>, git could not provide added lines`).
5. WHEN git is unavailable THE Helper SHALL print `skipped, git is not available or this folder is not a git checkout`; WHEN untracked files cannot be listed, `skipped, git could not list untracked files`; WHEN nothing is found, `clean, <n> changed file(s) scanned`; otherwise `Privacy check found <n> hit(s) in added lines or untracked files:`, then at most 30 hits and `... and <m> more`.
6. WHEN `--stop-json` is given, THE Helper SHALL write every privacy line to stderr and nothing to stdout, and SHALL never print a `decision`; the one exception is an unexpected exception, whose Line of Requirement 1.3 goes to stdout as it does for every sub-command.

### Requirement 5: spec-links

#### Acceptance Criteria

1. THE Helper SHALL read the requirement numbers from headings `## Requirement N` to `#### Requirement N`, the criterion ids `N.M` from numbered items under a following `### Acceptance Criteria` to `##### Acceptance Criteria` heading (ended by any other heading), and every `AC-n` label; WHEN numbered requirements exist, `AC-n` text SHALL be treated as prose.
2. THE Helper SHALL read references in design.md and tasks.md from `Requirement(s) <list>` and, in tasks.md, from `_Requirements: <list>` lines, where a list joins numbers with commas, `and` or `to`, and `A.B to A.D` of one requirement expands to every criterion from `A.B` to `A.D` WHEN `0 < B <= D <= B + 200` (so at most 201 ids); a longer or reversed range adds only its two end ids.
3. THE Helper SHALL report `<spec>: no requirements.md, nothing to compare`, `<spec>: <file> is missing`, `<spec>: <file> refers to <id>, which requirements.md does not define` (an id kind is only checked when requirements.md defines that kind) and `<spec>: <n> criterion id(s) in requirements.md that neither tasks.md nor design.md mentions: <at most 12 ids>[ ...]` (only when tasks.md exists), ids ordered by their numbers.
4. THE Helper SHALL check the specs named by the Payload's `.kiro/specs/<spec>/...` files, or every spec folder when none is named, print each problem as a Line, and print `ok, <n> spec(s) checked, requirements, design and tasks agree` when there is none; WHEN `.kiro/specs` is missing, `skipped, this checkout has no .kiro/specs folder`.
