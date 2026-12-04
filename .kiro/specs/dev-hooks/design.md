# Design Document

## Overview

One stdlib-only script, `.kiro/dev-hooks/devhooks.py`, called by three committed Kiro hooks through `python3`, then `python`, then a plain `echo`. It covers Requirements 1, 2, 3, 4 and 5.

## Interface the tests use

```
ROOT: Path                      # Requirement 1
GIT_PROFILE, MAX_TEST_FILES = 8, MAX_REPORTED = 30, MAX_SCAN_BYTES = 1_000_000
say(tag, message) -> None
child_env(extra_pythonpath=None) -> dict[str, str]
run_git(args) -> CompletedProcess | None          # Requirement 1.5
read_payload() -> object                           # Requirement 2.1
payload_strings(node, depth=0) -> list[str]        # Requirement 2.2
repo_relative(candidate) -> str | None             # Requirement 2.3
payload_files(payload) -> list[str]                # Requirement 2.4
changed_files() -> list[tuple[str, str | None]] | None   # Requirement 2.5
tests_for(rel) -> list[Path]; in_scope(rel) -> bool; focused_tests()   # Requirement 3
PRIVACY_PATTERNS; scan_text(text) -> list[(line, label, shown)]; privacy(stop_json)   # Requirement 4
requirement_ids(text); references(text, tasks_style); check_spec(spec_dir) -> list[str]; spec_links()   # Requirement 5
COMMANDS; main(argv) -> int                        # Requirement 1.1 to 1.3
```

The tests replace `ROOT` and `run_git` with `monkeypatch`, so every function looks both up at call time from the module, and `privacy` calls `run_git` with exactly the argument tuples of Requirements 2.5 and 4.3 and `ls-files --others --exclude-standard -z`.

## Decisions

- The privacy patterns are regular expressions assembled from string pieces (Requirement 1.6).
- The diff of a tracked file is parsed section by section; the `+++` line selects a section, `@@ ... +N` sets the line number, `+` lines are added lines and context lines advance the number (Requirement 4.3).
- Every error path prints one Line and returns; `main` catches anything left (Requirement 1.3).
