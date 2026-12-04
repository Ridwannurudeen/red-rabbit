# Implementation Plan: Line App (the Slice Drill as an application package)

## Overview

The Slice Drill gets the package `line` in `apps/line/line/`. The plan has six groups: (1) scaffold and defaults; (2) the command line and the Engine delegation; (3) the acceptance glue; (4) documentation; (5) tests and the existing-suite run; (6) the credit confirmation that the Engine's `drill` now asks for (`slice` Requirement 17), passed through by the app. Group 6 runs after the `slice` tasks 7.1 and 7.2.

Rules that apply to every task:

- Python 3.12, standard library plus `pytest` and `hypothesis==6.150.0` only. Use the existing `.venv`. Never install or upgrade a package.
- Edit no file under `skeleton/` and no file under `apps/line/power/`. Edit no other spec under `.kiro/specs/`.
- The package imports only the Allowed_Imports of the design from `redrabbit`, never a name that starts with an underscore, and never `guarddrill` or `apps`.
- Every `open()` and every file write passes `encoding="utf-8"`. Every subprocess uses an argument list, never `shell=True`, with `encoding="utf-8", errors="replace"`.
- Tests live in `apps/line/tests/`, in files named `test_line_*.py`. Never add a test file to `skeleton/tests/`.
- Any Hypothesis test that calls git, a hook or pytest uses `@settings(max_examples=10, deadline=None)`. Every other Hypothesis test uses at least 100 examples and `deadline=None`. Each carries the comment `Feature: line-app, Property <n>: <title>`.
- Temporary folders and repositories are created under `tempfile.mkdtemp()`, never inside the repository and never under OneDrive.
- No test starts `kiro-cli`. No git command that writes is run against this repository.
- Windows 11 with PowerShell is the primary platform and Linux must also work.
- Every task is required. The checkbox form of every task is `- [x] N.M Title`.

## Tasks

- [x] 1. Scaffold and defaults
  - [x] 1.1 Create the package scaffold
    - Create `apps/line/pyproject.toml` (name `redrabbit-line`, `dependencies = ["redrabbit"]`, `include = ["line*"]`, pytest `pythonpath = ["."]` and `testpaths = ["tests"]`), `apps/line/line/__init__.py` (docstring only), `apps/line/line/__main__.py` (calls `cli.main`) and `apps/line/line/README.md`.
    - _Requirements: 1.1, 1.2, 1.6, 11.3_

  - [x] 1.2 Implement the Defaults_Module
    - Create `line/defaults.py` with the constants of Requirement 4.1 and 4.2. Import nothing from the Engine.
    - _Requirements: 4.1, 4.2_

- [x] 2. The command line and the Engine delegation
  - [x] 2.1 Implement the parser and the namespace builders
    - Create `line/cli.py`: `UsageError`, `LineParser` (error raises `UsageError` with the usage text; it forces `allow_abbrev=False`, Requirement 3.6), `build_parser` (subcommands `plant`, `drill`, `render` and `acceptance`; options, types, `nargs` and required options exactly as the Legacy_Parser; `--gates`, `--seeds` and `--kiro-cli` of `drill` and `--per-promise` of `plant` default to `None`; `--kiro-cli` of `plant` takes `nargs="*"`), `drill_namespace`, `plant_namespace`, `render_namespace` (new lists for defaults, given values unchanged), `run` and `main`.
    - `main` prints the usage and `line: error: <reason>` for a `UsageError` and returns 2, returns the integer code of a `SystemExit`, and prints the subcommand list when no subcommand is given.
    - _Requirements: 1.3, 1.4, 1.5, 1.7, 3.1, 3.2, 3.6, 4.3 to 4.6, 5.1, 6.1, 7.1, 8.1, 8.2_

  - [x] 2.2 Implement the Engine delegation
    - Create `line/commands.py`: `run_drill`, `run_plant` and `run_render` that take the Engine_Namespace and call `drillcmd.run_drill`, `planter.cli.run_plant` (imported inside the function; a missing `redrabbit.planter` gives one message and code 1; any other import failure is raised) and `rendercmd.run_render` once each, through one `_guarded` helper that passes the integer through, turns an unhandled `Exception` into one `line: error: <Type>: <message>` line and code 1, and lets `BaseException` through.
    - Wire `cli.run` to `commands`: it builds the Namespace with the `*_namespace` functions and passes it in.
    - _Requirements: 2.1, 2.2, 3.3, 5.2, 5.3, 5.4, 5.5, 6.2, 6.3, 6.4, 6.5, 6.6, 7.2, 8.3, 8.4, 8.5_

- [x] 3. The acceptance glue
  - [x] 3.1 Move the checker logic into the package
    - Create `line/acceptance.py` with `parse_signoff`, `findings`, `render`, the file reading and `check_main(argv, default_dir)`, carried over from `check_acceptance.py` with unchanged results. Add `sample_b_folder()` (environment variable `RED_RABBIT_SAMPLE_B`, else the folder `red-rabbit-sample-b` next to the repository root) and use it for the default requirements path.
    - Replace the body of `apps/line/acceptance-planter-sample-b/check_acceptance.py` with a forwarder: add `apps/line` to `sys.path`, import `findings`, `parse_signoff`, `render` and `check_main` from `line.acceptance`, and define `main` with the script's own folder as `default_dir`. Keep the module docstring and `if __name__ == "__main__"`.
    - _Requirements: 9.1, 9.2, 9.3, 9.5, 9.11_

  - [x] 3.2 Implement the Rabbit_Set check and the command builders
    - In `line/acceptance.py` add `check_sample_set(folder)`, `render_set`, `set_main`, the builders `canary_argv`, `plant_argv`, `drill_argv`, `check_argv`, `sample_set_drill_argv`, `acceptance_commands`, `commands_main`, and `add_acceptance_parser(sub)` that registers `acceptance commands|check|set`. The functions read files only and start no process.
    - Call `add_acceptance_parser` from `cli.build_parser` and route `acceptance` in `cli.run`.
    - _Requirements: 9.4, 9.6, 9.7, 9.8, 9.9, 9.10_

  - [x] 3.3 Rewrite `line/acceptance.py` from the spec
    - Rewrite the module in place from Requirements 9.1 to 9.19, with every public name, signature and return shape unchanged. The tests are frozen.
    - _Requirements: 9.1, 9.4, 9.6, 9.7, 9.8, 9.9, 9.14, 9.15, 9.16, 9.17, 9.18, 9.19_

  - [x] 3.4 Review fixes of the rewrite
    - Restore the trunk behaviour that the rewrite changed: the diff-name stems of 9.18 on Windows, the row-first rendering and the equality dispatch of 9.20. Write each function body in a structure of its own (no body or run of four statements equal to the old module after renaming). Add one test per restored behaviour in a new test file; the existing tests stay frozen.
    - _Requirements: 9.14, 9.17, 9.18, 9.20_

  - [x] 3.5 Second review fixes of the rewrite
    - Rewrite the bodies that the second review matched (table-driven option registration, a different validation flow and parsing flow, refusals written to the standard error stream directly), keep the option order and error precedence, make check_argv convert each option at its turn (9.21) and print the commands output step by step (9.22). One new test file; the existing tests stay frozen.
    - _Requirements: 9.21, 9.22_

- [x] 4. Documentation
  - [x] 4.1 Update the READMEs
    - Rewrite `apps/line/README.md` (package, commands, acceptance, contents, layering, power note). Update the root `README.md`: layout line, install (`PYTHONPATH` with `apps/line`), "Run the slice drill" (`python -m line drill`, `render`, `plant`, Legacy_Entry as an equal alternative) and the Tests section. Create `apps/line/tests/README.md`. Add one line to `acceptance-planter-sample-b/README.md` and `acceptance-sample-b/README.md` that names the `python -m line acceptance` actions.
    - _Requirements: 10.4, 11.1, 11.2, 11.3_

- [x] 5. Tests and verification
  - [x] 5.1 Write the defaults and parser tests
    - File: `tests/test_line_defaults.py` (values, parity with the Engine's constants and the Legacy_Parser defaults) and `tests/test_line_cli.py` (options, required options, `nargs`, `--help` exit 0, no subcommand, unknown subcommand, `UsageError` text, `python -m line --help` child process).
    - **Property 1: Parser parity.** **Property 2: Defaults apply exactly when the option is absent.** File: `tests/test_line_properties.py`.
    - _Requirements: 1.3, 1.4, 1.5, 3.1, 3.2, 3.6, 4.3 to 4.7, 12.5_

  - [x] 5.2 Write the delegation tests
    - File: `tests/test_line_commands.py`: spies for the three Engine functions (one call, Namespace, return value), unhandled exception, `KeyboardInterrupt`, missing planter (`None` in `sys.modules`), `render` of the Rabbit_Set record by the app and by `replay.main` (same bytes), `drill` with a missing repo (exit 2), `plant` without `--confirm-credits` on a small temporary repo (plan and credits line, exit 2, no process of the stand-in started), `python -m line render` and `python -m redrabbit render` as child processes.
    - **Property 3: A refused command line reaches no Engine function.** **Property 4: Exit codes pass through.** File: `tests/test_line_properties.py`.
    - _Requirements: 3.3, 3.4, 3.5, 5.2, 5.4, 6.2 to 6.6, 7.2 to 7.4, 8.1, 8.3, 8.4_

  - [x] 5.3 Write the acceptance tests
    - File: `tests/test_line_acceptance.py`: the moved checker through `line.acceptance` and through the forwarder gives equal results; `check` action exit codes and text; `RED_RABBIT_SAMPLE_B`; the committed Rabbit_Set passes; each single fault fails; builders; `commands` output; the actions start no process.
    - **Property 5: Sign-off round trip.** **Property 6: Escapes are exactly the rabbits that every seed let through.** **Property 7: Command builders round trip.** **Property 8: The Rabbit_Set check fails for every single fault.** File: `tests/test_line_properties.py` (Property 8 uses a temporary copy and no git).
    - _Requirements: 9.1 to 9.11, 12.5_

  - [x] 5.4 Write the layering, power and documentation tests
    - File: `tests/test_line_layout_scan.py`: Allowed_Imports, no underscore names, no other app; no `line`, `apps` or `guarddrill` import in `skeleton/redrabbit/`; `open()` with `encoding`; no `shell=True`; no `kiro-cli` start; every Line file is UTF-8 with no byte order mark.
    - File: `tests/test_line_power_pin.py`: `mcp.json` command is `redrabbit-mcp`; `[project.scripts]` of `skeleton/pyproject.toml` names it; `childcmd.py` starts `redrabbit` with `drill` and `plant`; the list of files under `apps/line/power/` equals a pinned list.
    - File: `tests/test_line_docs.py`: every `python -m line` line in the two READMEs parses with the app's parser; the READMEs exist.
    - _Requirements: 2.1 to 2.5, 10.1 to 10.4, 11.1 to 11.4, 12.4_

  - [x] 5.5 Run the suites and tick the tasks
    - Run `skeleton/tests/test_slice_drill.py`, `test_plant_drillcmd.py`, `test_mcp_scans.py`, `test_mcp_linetools.py`, `test_plant_cli.py`, `apps/line/tests` and the guarddrill `test_layout_scan.py` with the environment of the Driver prompt. Record the commands and counts in the report.
    - _Requirements: 12.6_

- [x] 6. Credit confirmation pass-through
  - [x] 6.1 Register `--confirm-credits` on `drill` and copy it into the Engine_Namespace
    - In `line/cli.py` add `--confirm-credits` (`action="store_true"`, no value, default false) to the `drill` parser, and copy it as `confirm_credits` (a `bool`) in `drill_namespace`. Add no credit logic, no environment variable and no prompt; `commands.run_drill` is unchanged and passes the Engine's return value (2 for the Credits_Refusal) through.
    - Property 1 (parser parity) now covers the flag: extend its generator with `--confirm-credits` and keep `vars(drill_namespace(...))` equal to the Legacy_Parser namespace. This holds only after the `slice` task 7.2 has added the flag to the Legacy_Parser.
    - _Requirements: 3.1, 3.2, 5.1, 5.6, 5.7, 5.8_

  - [x] 6.2 Add the flag to the printed acceptance drill line
    - In `line/acceptance.py` make `drill_argv` and `sample_set_drill_argv` decide with `redrabbit.inputs.gates_spend_credits` (on `DEFAULT_GATES` when the line names no `--gates`, on the named gates otherwise) and append `--confirm-credits` exactly when it is true: `drill_argv` (default gates, `--reviewer-agent`) carries it, `sample_set_drill_argv` (`--gates examples full`) does not. Keep the existing ordering of the builders and the `--option=value` form of the path options.
    - Confirm `inputs` is already among the Allowed_Imports and hold no gate list of the app for this decision.
    - _Requirements: 9.8, 9.12, 9.13_

  - [x] 6.3 Update every caller in `apps/line/`
    - Search `apps/line/` (tests, READMEs, the exhibit, docs, scripts) for `drill` command lines and calls, not from this list alone. Known at the time of writing: `apps/line/README.md`, `apps/line/acceptance-sample-b/README.md`, `apps/line/acceptance-planter-sample-b/README.md` (shared with `planter` task 5.6), `apps/line/exhibit-cachetools/README.md` (both drill lines), `apps/line/docs/driver-trials.md` (trial T5), the root `README.md` line `python -m line drill ...`, and `apps/line/tests/test_line_commands.py` (the drill calls that reach the real Engine).
    - Add `--confirm-credits` to each documented or tested `drill` call that uses the default gates or `reviewer`; name `--gates examples full` where `kiro-cli` is not wanted. State in the README of `apps/line/` that `python -m line drill` costs credits only with `--confirm-credits` and prints the plan and exits 2 without it.
    - Edit nothing under `apps/line/power/` (Requirement 10.1).
    - _Requirements: 5.6, 5.7, 9.13, 10.1, 11.1, 11.2, 11.5_

  - [x] 6.4 Write the credits tests
    - In `tests/test_line_commands.py` and `tests/test_line_cli.py`: spies for the flag (`confirm_credits` true when given, false when absent, return value 2 passed through); the real-Engine offline examples of Requirement 12.7 on a small temporary repository with a Stand_In `--kiro-cli` (default gates and no flag: exit 2, plan and credits line, marker absent, nothing written; with the flag: the Stand_In starts; `--gates examples full` with no flag: runs, marker absent; `python -m line drill` and `python -m redrabbit drill` as child processes give the same exit code and plan text). No test starts the real `kiro-cli`.
    - In `tests/test_line_acceptance.py` and `tests/test_line_properties.py`: the `drill` line holds `--confirm-credits` and the `sample-set-drill` line does not.
    - **Property 9: Printed drill lines confirm credits exactly when the Engine says they spend credits.** File: `tests/test_line_properties.py`, pure, at least 100 examples.
    - In `tests/test_line_docs.py`: every `python -m line drill` line of the READMEs that spends credits by the Engine predicate holds `--confirm-credits`.
    - _Requirements: 5.6, 5.7, 5.8, 9.12, 9.13, 11.5, 12.7_

  - [x] 6.5 Run the suites
    - Run `apps/line/tests`, `skeleton/tests/test_slice_credits.py`, `test_slice_drill.py`, `test_plant_pipeline.py`, `test_mcp_credits.py` and the guarddrill `test_layout_scan.py`. Record the commands and counts in the report. Tick each task of this group only after its tests pass.
    - _Requirements: 12.6_
## Notes

- The Engine is unchanged by this spec: no task edits `skeleton/`. The "what moves" decision, and why no Engine code moves, is in `design.md`.
- Group 6 is the only group of this plan that follows an Engine change made by another spec (`slice` group 7). The Engine behaviour it relies on is the Credits_Refusal; the app adds no credit rule, and its one decision (which printed drill lines carry the flag) goes through the Engine predicate.
- Properties 1 to 4, 5 to 7 and 9 are pure and run at 100 examples. Property 8 copies files and runs at 100 examples because it starts no process.
