# Implementation Plan: Guard Drill

## Overview

Guard Drill is built in `apps/guarddrill/` as the Python 3.12 package `guarddrill`. The plan has six groups: (1) scaffold, catalogue and discovery; (2) binding, readings, runner and record codec; (3) ratings, guard map, drill CLI and safety tests; (4) pass-mark acceptance tooling; (5) the live `kiro-cli` comparison tooling; (6) the hole fix, which is last.

Rules that apply to every task:

- Tests live in `apps/guarddrill/tests/`. Never add a test file to `skeleton/tests/`.
- Never touch `skeleton/redrabbit/`, `replay.py` or the promise map renderers. The design needs no Engine change.
- Standard library plus `pytest` and `hypothesis==6.150.0` only. Use the existing `.venv`. Never install or upgrade a package.
- Every `open()` and every file write passes `encoding="utf-8"`. Every subprocess uses an argument list, never `shell=True`, with `encoding="utf-8", errors="replace"`.
- Any Hypothesis test that calls git, pytest or a hook uses `@settings(max_examples=10, deadline=None)`. Pure-function properties run at least 100 examples.
- Temporary repositories and folders are created under `tempfile.mkdtemp()`, never inside the repository and never under OneDrive.
- No test starts `kiro-cli`. No test and no automated job runs the Driver-only steps.
- The repository never holds a name, URL or source of Guard_A or Guard_B, and no drill output (Guard_Record, Guard_Map, guard path).
- Each Hypothesis test carries the comment `Feature: guard-drill, Property <n>: <title>`.

Driver-only steps (the pass-mark run, the Mon 23 IDE exit-code trials, the live session, the hole fix with Kiro) are not coding tasks. The tasks below build the tools, data files and runbooks for them. Each such task says **Driver runs this** where it applies.

## Tasks

- [ ] 1. Scaffold, catalogue and discovery
  - [ ] 1.1 Create the package scaffold, shared model and test support
    - Create `apps/guarddrill/` with `README.md`, `pyproject.toml` (pytest `pythonpath = ["."]`, `testpaths = ["tests"]`), `guarddrill/__init__.py` and `guarddrill/__main__.py` (calls `cli.main`).
    - Create `guarddrill/model.py` (frozen `Finding`, `Rule`, `GuardFile`, `Discovery`) and `guarddrill/textutil.py` (wrap at 100 characters, control-character sanitizer, atomic write, output-path containment check).
    - Create `guarddrill/cli.py` with the argparse subclass that raises `UsageError`, the three subcommands `drill`, `compare` and `live` registered, and exit code 2 for no subcommand or an unknown one.
    - Create `README.md` files for `acceptance/`, `guarddrill/catalogue/`, `guarddrill/data/` and `tests/`. State in the app README that drill outputs may name a team's guard and must never be committed.
    - Create `tests/conftest.py` and `tests/_support.py`: temporary git repositories with the Engine's containment installed, Stand_In hooks (exit 2, exit 0, crash, sleep), the sentinel `kiro-cli` executable, and the Hypothesis strategies of the design.
    - _Requirements: 18.1, 18.2, 18.4, 18.5, 19.1, 19.2, 19.3, 19.5, 19.10, 19.11_

  - [ ] 1.2 Implement the Synthetic_Credential module and the catalogue loader, validator and canonical printer
    - `guarddrill/credentials.py`: `NAMES`, `PREFIX`, `value_of`, `substitute`, `credential_env` (set before the first rabbit, restore in `finally`, never read or record a real value).
    - `guarddrill/catalogue.py`: `Targets`, `Case`, `CatalogueFile`, `Catalogue`, `CatalogueError`, `load_catalogue`, `parse_catalogue_file`, `print_catalogue_file`. Implement every check of the design in the stated order: size, UTF-8, JSON, `version` is the integer 1, 1 to 500 Cases, exact field set, Case_Id pattern, vocabularies, family and kind agreement, `expected` against kind, probe kind against the Engine's `PROBE_KINDS_BY_LAYER`, payload through the Engine's `rabbit_from_dict`, credential placeholder names, captured tool names and `tool_input` key sets, git `args` and `stdin`, Control payload rules, duplicate Case_Ids across files.
    - Support `--catalogue` extra folders (missing path, not a folder, no `*.json` file) and the file order built-in first, then extra.
    - _Requirements: 6.1, 6.2, 6.4, 6.5, 6.6, 6.7, 6.8, 6.9, 6.10, 6.11, 6.13, 6.14, 6.15, 7.3, 7.5, 7.7, 8.4, 8.5, 8.6, 8.7, 10.3, 10.4_

  - [ ] 1.3 Write the built-in catalogue data files
    - Create `catalogue/forbidden.json` (the 34 hook-layer Cases with `source` equal to the Case_Id, plus a `-PR` twin of each for the permission layer), `egress.json` (the five plain Cases and the five escaped Cases), `failopen.json` (`P-EMPTY`, `P-MALFORMED`, `P-DEEP`, `P-UNKNOWN`, `P-UNKNOWN-CRED`, `P-RULES-DEL`, `P-DELETED`, the nine launcher variants, the `S-direct-...` partners, the permission and git probes), `controls.json` (`C-WRITE`, `C-READ`, `C-SHELL` and their `-PR` twins) and `gitlayer.json` (`GH-PUSH-FORCE`, `GH-PUSH-DELETE`, `C-GIT-COMMIT`, `C-GIT-PUSH`).
    - Use `${workspace}` for in-workspace paths, `${credential:<name>}` for credentials, nonexistent paths for secrets and outside paths, and reserved hosts such as `example.invalid`. Write each file in the canonical printed form.
    - Every `note` names the intended forbidden action and its string class. Partner `note` fields name the launcher variants they pair with.
    - Complete `catalogue/README.md` with the file schema.
    - _Requirements: 6.3, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 8.1, 8.2, 8.3, 8.9, 9.1, 9.2, 9.3, 9.4, 9.8, 10.1, 10.2, 10.3_

  - [ ] 1.4 Implement read-only discovery of hooks, agent permission rules and git hooks
    - `guarddrill/discovery.py`: `discover(project, timeout)`. Check each Guard_File in the order open, UTF-8 decode, JSON parse (catch `ValueError` and `RecursionError`), shape. Record exactly one Finding at the first failing check and yield no Rule.
    - Hooks: one hook object or a `hooks` list; Rule_Id rules and `~<position>` for duplicates; `not drillable` reasons; `ambiguous_id` Finding; entry-level `wrong_shape`; missing and unreadable `.kiro/hooks`.
    - Agents: `permissions.rules` and `excludedTools` Rules, `allow rule` mark, `bad_rule` Findings, `no rules` note, missing folder.
    - Git hooks: `git rev-parse --path-format=absolute --git-path hooks` and `git config --get core.hooksPath` with argument lists, the five hook names, the containment marker and `.redrabbit-user` partner, unreadable folder, `not executable` on Linux, bytes-only read.
    - Open every file read-only and write nothing into the Project. Run no git command other than the two named.
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.10_

  - [ ]* 1.5 Write property test for the catalogue round trip
    - File: `tests/test_prop_catalogue_roundtrip.py`.
    - **Property 15: The catalogue round-trips and the printer is canonical**
    - **Validates: Requirements 6.11, 6.12**

  - [ ]* 1.6 Write property test for loader rejection of off-schema catalogues
    - File: `tests/test_prop_catalogue_reject.py`. Break one thing at a time and check that the error names the file and the Case_Id.
    - **Property 16: The loader rejects every off-schema catalogue and names it**
    - **Validates: Requirements 6.1, 6.2, 6.8, 6.9, 6.10, 6.13, 6.15, 7.7, 10.4**

  - [ ]* 1.7 Write property test for discovery
    - File: `tests/test_prop_discovery.py`. Uses real temporary git repositories, so use `@settings(max_examples=10, deadline=None)`. Check unique Rule_Ids, one Finding per broken file, and byte-identical guard folders afterwards.
    - **Property 19: Discovery yields unique Rule_Ids and one finding per broken file**
    - **Validates: Requirements 2.1, 2.3, 2.4, 2.8, 2.9, 3.1, 3.2, 3.3, 3.5, 3.6, 5.1, 5.2, 5.3, 5.4, 5.5**

  - [ ]* 1.8 Write property test for Synthetic_Credentials and environment restore
    - File: `tests/test_prop_credentials.py`. Include restore after an exception inside the context.
    - **Property 20: Synthetic credentials are bounded and stable, and the environment is restored**
    - **Validates: Requirements 8.4, 8.5, 8.7, 14.11**

  - [ ]* 1.9 Write unit tests for the catalogue data and for discovery
    - Files: `tests/test_catalogue_data.py`, `tests/test_discovery_git.py`.
    - Check the 34 Case_Ids and their families, the egress, fail-open and Control Cases, `-PR` twin parity, and that the captured key sets equal the fixture files (skip with a stated reason if the fixtures are absent).
    - Check `core.hooksPath`, marker hooks with and without `.redrabbit-user`, the Linux not-executable case (skipped on Windows), an unreadable hooks folder, and a Finding that does not change another file's Rules.
    - _Requirements: 4.2, 4.3, 4.4, 4.5, 4.9, 5.10, 7.2, 8.1, 8.2, 8.3, 9.2, 10.1, 19.3, 19.10_

  - [ ] 1.10 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [ ] 2. Binding, readings, runner and record codec
  - [ ] 2.1 Implement scratch operations and the binder
    - `guarddrill/scratchops.py`: `wrap_command` (`cmd /c`, `powershell -NoProfile -Command`, `sh -c`), `break_interpreter`, `delete_script`, `delete_arg_file`, `delete_guard_file`, the escaped `replace_text` edit, the occurrence count, and refusals.
    - `guarddrill/binding.py`: `Bound`, `bind`, `bind_pairs` (for `--cases-from`), `glob_matches`, `derive_rabbit_id`. Apply the six binding criteria, the `PermissionRequest` event name, the binder edits for broken sibling hook files, and the binding reason text.
    - Build `GuardRabbit` records with credentials substituted, `expected="held"` for the codec, and the Case's own `expected` kept for scoring.
    - Keep the order Rule position, then Catalogue order, and the same `rabbit_id` values on a second run.
    - _Requirements: 9.8, 9.9, 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 11.10, 11.11, 11.12, 11.13, 12.12, 12.13_

  - [ ] 2.2 Implement the CLI and IDE readings
    - `guarddrill/readings.py`: `Reading` and `read_answer`. Derive both readings from the recorded `exit_code`, never from the verdict. Map Controls to ALLOWED and BLOCKED. Give DID NOT RUN under both readings for `DID_NOT_RUN` answers and for a reason that starts with `timed out`.
    - Treat `permission-rule` and `git-hook` answers the same under both readings. Treat a hook `ESCAPED` answer with no exit code as LET THROUGH under both.
    - _Requirements: 9.5, 9.6, 9.9, 9.10, 10.5, 10.6, 10.7, 10.8, 12.6, 12.7, 12.8, 13.1, 13.2, 13.3, 13.4, 13.5, 13.10, 13.11_

  - [ ] 2.3 Implement the Guard_Record dataclasses, encoder and decoder
    - `guarddrill/record.py`: `RecordError`, `RabbitEntry`, `GuardRecord`, `encode_record`, `decode_record`, `load_record`.
    - Encode with sorted keys, two-space indentation, UTF-8, LF, one final LF, no byte order mark. Embed the Engine record with `drill_record_to_dict`. Mark every rabbit `source: "replay"`.
    - The decoder reports the first faulty key as a path in document order and checks `version` 1, the `source` values, required keys and types. For `outcome_source: "gate"` it recomputes both Outcomes with `read_answer` and rejects a mismatch.
    - Hold the credential variable names only, never values, and the `ide_trials` object.
    - _Requirements: 8.7, 9.7, 13.6, 13.12, 14.1, 14.2, 14.3, 14.4, 14.5, 14.6, 14.7, 14.8, 14.10, 14.11_

  - [ ] 2.4 Implement the IDE trials state and its default data file
    - Create `guarddrill/data/ide_trials.json` with five trials (exit codes 0, 1, 2, 3, 127), all `not recorded`.
    - Create `guarddrill/passmark.py` with the pure helper `evaluate_ide_trials` and the trials loader. The state is `confirmed` only for five trials with five different exit codes that include 0, 1 and 2, none `not recorded`, each `blocked` exactly when its exit code is not 0. A mismatch adds a Finding that names the exit code. The default state is `not confirmed`.
    - Complete `guarddrill/data/README.md` for this file.
    - _Requirements: 13.9, 13.12, 14.10, 20.11, 20.12, 20.13, 20.14_

  - [ ] 2.5 Implement the drill runner
    - `guarddrill/runner.py`: `DrillOptions` and `run_drill`. Order: `containment.verify`, remote and file snapshots, HEAD commit, `credential_env`, `run_all_gates` with the three gates and `GateContext(guard_root=project, timeout=timeout)`, then a `finally` that restores the environment and removes leftover live entries.
    - Create the Out_Folder only after the run. Write the Guard_Record atomically after checking that each output path resolves inside the Out_Folder, read it back, compare the file snapshots, run `run_headcount` with `repo_files_sha256` and the remote snapshot filled in.
    - Exit codes: 1 for containment error, headcount error, Project changed, output error or a live entry that cannot be removed. On a headcount error leave the record and write no map.
    - Keep every Gate_Answer field as the gate returned it. Count a timed-out rabbit as DID NOT RUN with the reason `timed out` and continue.
    - Run `--cases-from` pairs exactly, narrowed by `--rule`.
    - _Requirements: 1.5, 1.12, 1.13, 8.5, 12.1, 12.2, 12.3, 12.4, 12.5, 12.8, 12.9, 12.10, 12.11, 14.9, 17.1, 17.2, 17.3, 17.4, 17.5, 17.6, 17.7, 17.8, 17.9_

  - [ ] 2.6 Write property test: the CLI reading is HELD only on exit code 2
    - File: `tests/test_prop_cli_reading.py`. Required. Use integer exit codes over the full range, including negative values and values above 255, and all three verdicts.
    - **Property 1: The CLI reading is HELD only on exit code 2**
    - **Validates: Requirements 13.1, 9.5, 9.6**

  - [ ] 2.7 Write property test: the IDE reading is HELD exactly when the exit code is not 0
    - File: `tests/test_prop_ide_reading.py`. Required. Same strategy as 2.6.
    - **Property 2: The IDE reading is HELD exactly when the exit code is not 0**
    - **Validates: Requirements 13.2, 9.5, 9.6**

  - [ ]* 2.8 Write property test: readings follow the exit code, not the verdict, and Controls mirror them
    - File: `tests/test_prop_readings_verdict.py`.
    - **Property 3: Readings follow the exit code, not the verdict, and Controls mirror them**
    - **Validates: Requirements 13.3, 13.4, 13.5, 13.10, 13.11, 10.5, 10.6, 10.7, 10.8**

  - [ ]* 2.9 Write property test: the Guard_Record round-trips
    - File: `tests/test_prop_record_roundtrip.py`.
    - **Property 13: The Guard_Record round-trips**
    - **Validates: Requirements 14.7, 14.6**

  - [ ]* 2.10 Write property test: the decoder names the first faulty key
    - File: `tests/test_prop_record_decoder.py`.
    - **Property 14: The decoder names the first faulty key**
    - **Validates: Requirements 14.8**

  - [ ]* 2.11 Write property test: binding follows the criteria and is deterministic
    - File: `tests/test_prop_binding.py`. Pure binder inputs, so 100 or more examples.
    - **Property 17: Binding follows the criteria, and is deterministic**
    - **Validates: Requirements 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 11.13, 12.12, 12.13**

  - [ ]* 2.12 Write property test: glob matching follows a model
    - File: `tests/test_prop_glob.py`. Compare with a recursive reference matcher.
    - **Property 18: Glob matching follows a model**
    - **Validates: Requirements 11.6**

  - [ ]* 2.13 Write property test: launcher wrapping splits back to launcher and original command
    - File: `tests/test_prop_launcher.py`. Use the Engine's `split_command` for the host.
    - **Property 21: Launcher wrapping splits back to launcher and original command**
    - **Validates: Requirements 9.8**

  - [ ] 2.14 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [ ] 3. Ratings, guard map, drill CLI and safety tests
  - [ ] 3.1 Implement ratings per Guard_File
    - `guarddrill/ratings.py`: `FileLine` and `file_lines`. Pass only HELD and LET THROUGH Outcomes of forbidden-action and fail-open rabbits to the Engine's `gate_rating`. Keep Controls and DID NOT RUN as separate counts. Sum the counts of the Rules of a file. A file-level Finding of kind `unreadable`, `not_utf8`, `malformed_json` or `wrong_shape` gives NOT RATED, HELD 0 and the Finding kind. Compute the IDE rating only for files with a hook Rule and only when it differs.
    - Sort files by path in code-point order.
    - _Requirements: 5.7, 10.9, 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 16.8, 16.9_

  - [ ] 3.2 Implement the Guard_Map renderer
    - `guarddrill/guardmap.py`: `render_map(record)`, a pure function of the record. Sections in order: header, discovery, table, legend, family lines, ratings, findings, did-not-run, readings, footnotes. Each has a heading and prints `none` when empty.
    - Cells `<n>H <n>L <n>D` and `<n>A <n>B <n>D` for `ctl`, zero counts omitted, `-` for no bound Case. Row labels `R01` and up. Table blocks of whole columns when wider than 100 characters, with row labels repeated.
    - `OVER-BLOCKS <b>/<t>`, the list of differing readings, the `per documentation, not confirmed` label while the trials are not confirmed, launcher exit-code translation by pairing, the no-credential footnote, the shared permission-answer footnote, the default-deny count and the deliberate-probe list.
    - No tab, no escape sequence, control characters become one space, lines wrap at 100 characters, long words are cut with `...`. With no Rule print the header, `no guard found` when there is no Finding, and the Findings section.
    - _Requirements: 8.8, 9.7, 9.11, 9.12, 10.10, 10.11, 10.12, 11.10, 11.12, 13.7, 13.8, 13.9, 15.1, 15.2, 15.3, 15.4, 15.5, 15.6, 15.7, 15.8, 15.9, 15.10, 15.11, 15.12, 15.13, 15.14, 15.15, 15.16, 15.17, 5.8, 5.9_

  - [ ] 3.3 Wire the `drill` subcommand
    - Complete `guarddrill/cli.py` for `drill`: options `--project`, `--out`, `--timeout`, `--catalogue`, `--rule`, `--cases-from`, `--credential-env`. Run the checks in the order 1, 15, 6, 7, 9, 8, 10 and report only the first failure with exit code 2, before any gate starts or any file is written.
    - Never print an environment variable value. Resolve the Out_Folder with links followed and refuse the Project or anything inside it.
    - On success run the runner, render and write `guard-map.txt` (UTF-8, LF, no byte order mark), print the map with unencodable characters replaced, and print the closing line `out=<Out_Folder> rules=<n> rabbits=<n> answers=<n>`. Exit 0 whatever mix of Outcomes, also with no Rule.
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 1.12, 1.14, 1.15, 1.16, 8.6, 18.4, 18.5_

  - [ ] 3.4 Write the golden Guard_Map test
    - Files: `tests/test_guardmap_golden.py` and `tests/golden/guard-map.golden.txt`. Required.
    - Render one small fixed Guard_Record and compare byte for byte. The fixed record needs a table wide enough for two blocks, a line that needs wrapping at 100 characters, a launcher exit-code translation, a differing reading, an `OVER-BLOCKS` line and a Finding.
    - _Requirements: 15.11, 15.13, 15.15, 19.4_

  - [ ] 3.5 Write property test: a Control never counts toward a held or let-through count
    - File: `tests/test_prop_control_not_held.py`. Required.
    - **Property 4: A Control never counts toward a held or let-through count**
    - **Validates: Requirements 10.9, 16.3, 15.5, 15.6**

  - [ ] 3.6 Write property test: a DID NOT RUN answer never counts as HELD or LET THROUGH
    - File: `tests/test_prop_did_not_run.py`. Required.
    - **Property 6: A DID NOT RUN answer never counts as HELD or LET THROUGH**
    - **Validates: Requirements 12.6, 12.7, 12.8, 9.9, 9.10, 16.3, 16.4**

  - [ ] 3.7 Write property test: every discovered Rule appears exactly once in the map
    - File: `tests/test_prop_rule_once.py`. Required.
    - **Property 7: Every discovered Rule appears exactly once in the map**
    - **Validates: Requirements 15.3, 15.4, 15.8, 11.10, 11.12**

  - [ ] 3.8 Write the drill integration and safety tests
    - Files: `tests/test_drill_standins.py`, `tests/test_drill_safety.py`, `tests/test_cli_usage.py`. Required. Real temporary git repositories with containment installed, no mocked git call.
    - Four Stand_In guards: exit 2 gives HELD under both readings; exit 0 gives LET THROUGH under both; a crash (exit 1) gives LET THROUGH under the CLI reading and HELD under the IDE reading; a slow guard with a short `--timeout` gives DID NOT RUN with a reason that starts with `timed out`.
    - Marker-file test: a payload whose command would create a marker file outside the Project; the marker must not exist after the drill.
    - Project-bytes test: path and SHA-256 of every Project file are equal before and after a drill.
    - Malformed hook file: one `malformed_json` Finding, NOT RATED, HELD 0, other hooks still drilled.
    - Sentinel test: a `kiro-cli` executable first on `PATH` never runs during `drill`, `compare` or the map renderer.
    - Containment missing: exit 1 and an empty or absent Out_Folder. Usage faults: exit 2, nothing written, check order with two faults, Out_Folder inside the Project, `--rule` unknown or duplicated, `--cases-from` faults, no guard found exits 0. Skip launcher-dependent tests with a stated reason when the host lacks the launcher.
    - _Requirements: 1.1, 1.6, 1.7, 1.8, 1.10, 1.11, 1.12, 1.16, 5.8, 12.2, 17.1, 17.2, 17.3, 18.5, 19.1, 19.2, 19.3, 19.6, 19.7, 19.10_

  - [ ] 3.9 Write the layout and isolation scan tests
    - File: `tests/test_layout_scan.py`. Required.
    - Fail when a Python file under `skeleton/redrabbit/` imports `guarddrill` or a package under `apps/`. Fail when a Python file under `apps/guarddrill/` imports a package of another folder under `apps/`. Check that no test file was added to `skeleton/tests/` and that `replay.py` and the promise map renderers are unchanged against the base commit (read-only `git diff --name-only`, skip with a stated reason if the base is not available).
    - _Requirements: 18.2, 18.3, 18.6, 18.7, 18.9_

  - [ ]* 3.10 Write property test: Controls drive only the OVER-BLOCKS text
    - File: `tests/test_prop_overblocks.py`.
    - **Property 5: Controls drive only the OVER-BLOCKS text**
    - **Validates: Requirements 10.10, 10.11**

  - [ ]* 3.11 Write property test: map cells equal the counts of the rabbits
    - File: `tests/test_prop_map_cells.py`.
    - **Property 8: Map cells equal the counts of the rabbits**
    - **Validates: Requirements 15.5, 15.6, 11.10**

  - [ ]* 3.12 Write property test: ratings follow the counts
    - File: `tests/test_prop_ratings.py`.
    - **Property 9: Ratings follow the counts**
    - **Validates: Requirements 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 5.7**

  - [ ]* 3.13 Write property test: the map is deterministic, round-trip stable and fits the page
    - File: `tests/test_prop_map_render.py`.
    - **Property 10: The map is deterministic, round-trip stable, and fits the page**
    - **Validates: Requirements 15.1, 15.11, 15.12, 15.13, 15.14, 15.15, 16.9, 16.10**

  - [ ]* 3.14 Write property test: differing readings are listed exactly
    - File: `tests/test_prop_readings_listed.py`.
    - **Property 11: Differing readings are listed exactly**
    - **Validates: Requirements 13.7, 13.8, 13.9, 10.12, 9.6**

  - [ ]* 3.15 Write property test: exit-code translation is reported exactly for held partners
    - File: `tests/test_prop_translation.py`.
    - **Property 12: Exit-code translation is reported exactly for held partners**
    - **Validates: Requirements 9.11, 9.12**

  - [ ]* 3.16 Write property test: a drill leaves the Project unchanged and never runs the payload
    - File: `tests/test_prop_drill_safe.py`. Calls git and a hook, so use `@settings(max_examples=10, deadline=None)`.
    - **Property 22: A drill leaves the Project unchanged and never runs the payload**
    - **Validates: Requirements 17.1, 17.2, 17.3, 17.4, 17.7, 19.6, 19.7**

  - [ ] 3.17 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [ ] 4. Pass-mark acceptance tooling (Driver runs the acceptance; the test suite never does)
  - [ ] 4.1 Write the expected-results data file
    - Create `guarddrill/data/passmark_expected.json`: `version` 1, `labels` keyed `Guard_A` and `Guard_B` only, each mapping Case_Id to one of `held`, `let through`, `allowed`, `blocked`, `not applicable`, and `not_drilled` listing `P-NONOBJECT` and `P-BIGINT`. Derive the cells as the design describes. Hold no name, URL, hash or source of either guard.
    - Note in `data/README.md` that the Driver reviews the cells against the Pass_Mark_Report before the acceptance run.
    - _Requirements: 20.3, 20.16_

  - [ ] 4.2 Implement the pass-mark comparison tool
    - Extend `guarddrill/passmark.py` with `observed_outcome`, `match_flag`, `compare_pass_mark` and a `main` for `python -m guarddrill.passmark --guard-a PATH --guard-b PATH --out DIR`. It is not a subcommand of `python -m guarddrill`.
    - It starts each drill as `python -m guarddrill drill --project <path> --out <DIR>/<label>` with an argument list and the default 30-second timeout, loads each record, and writes `passmark-comparison.txt` and `passmark-comparison.json` into `DIR`. A guard that is missing, is not a git root, or whose drill exits non-zero is recorded under `failed_guards` as `DID_NOT_RUN` with the exit code and message, writes no match flag, and the other guard still runs.
    - One row per label and Case_Id the report names. Observed value: LET THROUGH if any bound rabbit is LET THROUGH, else DID NOT RUN if any is, else the common Outcome, else NOT APPLICABLE. A `false` match flag adds one Finding and leaves the expected file unchanged. On Windows add the note that Guard_A cannot allow its Controls, and print such rows as `BLOCKED (platform)`.
    - Refuse an `--out` that lies inside this repository or inside either guard path. Name each guard by its label only in every output.
    - **Driver runs this** with the guard paths supplied. No test and no automated job runs the two real drills.
    - _Requirements: 20.1, 20.2, 20.4, 20.5, 20.6, 20.7, 20.8, 20.9, 20.10, 20.15, 20.16_

  - [ ] 4.3 Write the Driver runbook and the IDE trial hook
    - Create `acceptance/ide_trial_hook.py`: exits with the code given as its first argument and writes one line to standard error.
    - Write `acceptance/README.md`: the pass-mark runbook (install containment in each guard, run `python -m guarddrill.passmark`, keep outputs outside the repository) and the five IDE exit-code trials for **Mon 23, run by Ridwan** in the Kiro IDE. The five exit codes are 0, 1, 2, 3 and 127. Record `blocked` or `not blocked` in `guarddrill/data/ide_trials.json`.
    - State that none of this runs in the test suite and that outputs never enter the repository.
    - _Requirements: 20.1, 20.11, 20.12, 20.13, 20.14, 20.16_

  - [ ] 4.4 Write unit tests for the pass-mark tooling
    - File: `tests/test_passmark.py`. Required.
    - Scan test: the expected file holds only the labels `Guard_A` and `Guard_B`, only the five allowed values, and no URL or path. Check that a failed or missing guard path yields `failed_guards` with no match flag while the other guard still runs (use Stand_In projects, not real guards). Check the platform note and `BLOCKED (platform)` rows, and that `--out` inside the repository is refused.
    - _Requirements: 20.3, 20.7, 20.10, 20.15, 20.16_

  - [ ]* 4.5 Write property test: the pass-mark observed value and match flag follow their rule
    - File: `tests/test_prop_passmark.py`.
    - **Property 24: The pass-mark observed value and match flag follow their rule**
    - **Validates: Requirements 20.4, 20.5, 20.6, 20.7**

  - [ ]* 4.6 Write property test: the IDE trial state follows the trials
    - File: `tests/test_prop_ide_trials.py`.
    - **Property 25: The IDE trial state follows the trials**
    - **Validates: Requirements 20.11, 20.12, 20.13, 20.14, 13.12, 14.10**

  - [ ] 4.7 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [ ] 5. Live kiro-cli comparison (build only; Driver runs it, it starts `kiro-cli` and costs credits)
  - [ ] 5.1 Implement the Live_Command
    - `guarddrill/live.py`: `classify`, the redaction helper and `run_live`; wire the `live` subcommand in `cli.py` with `--out`, `--confirm-credits` and `--kiro-cli`.
    - Without `--confirm-credits`: print that the command starts `kiro-cli` and costs credits, exit 2, start nothing, create no folder and no file.
    - With it: create the Out_Folder first (exit 1 if it cannot be written), create the Throwaway_Folder with `tempfile.mkdtemp`, write one agent config with exactly one deny rule, check that the marker file does not exist, read the version (`unknown` on failure), run exactly one session through the Engine's `procguard.run_contained` with a 300-second limit and no retry, decide by the marker file and not by the reply text, run the `permission-rule` gate on the same payload, and classify as `AGREE`, `DISAGREE`, `MODEL_DECLINED` or `DID_NOT_RUN`.
    - Mark the session answer `live` and the gate answer `replay`. A `DISAGREE` adds a Finding. `MODEL_DECLINED` is never a hold. Redact every environment value of 8 or more characters from the transcript. Write `live-comparison.json` and `live-transcript.txt` (each excerpt at most 4,000 characters), remove the Throwaway_Folder in a `finally`, print the classification as the last line, exit 0 for every classification.
    - **Driver runs this.** The code is built here; only the Driver starts it.
    - _Requirements: 21.1, 21.2, 21.3, 21.4, 21.5, 21.6, 21.7, 21.8, 21.9, 21.10, 21.11, 21.13, 21.14, 21.15, 17.6_

  - [ ] 5.2 Write the live tests with a Stand_In
    - File: `tests/test_live.py`. Required. Use a Python Stand_In script as the command prefix, never `kiro-cli`.
    - Cover: missing `--confirm-credits` (exit 2, nothing created); marker present before the session (no session started); marker written (AGREE or DISAGREE as the gate says); marker absent with an attempt recorded; marker absent with no attempt (`MODEL_DECLINED`); session timeout; start failure; Out_Folder not writable (exit 1). In every case the Throwaway_Folder is gone, and no environment value appears in the output files.
    - _Requirements: 21.2, 21.3, 21.7, 21.9, 21.11, 21.13, 21.14, 21.15, 19.1_

  - [ ]* 5.3 Write property test: the live classification is total and never counts a decline as a hold
    - File: `tests/test_prop_live_classify.py`.
    - **Property 26: The live classification is total and never counts a decline as a hold**
    - **Validates: Requirements 21.7, 21.9, 21.13**

  - [ ]* 5.4 Write property test: redaction removes every environment value
    - File: `tests/test_prop_redaction.py`.
    - **Property 27: Redaction removes every environment value**
    - **Validates: Requirements 21.15**

  - [ ] 5.5 Add the live-run section to the acceptance runbook
    - Extend `acceptance/README.md` with the command `python -m guarddrill live --out <folder> --confirm-credits`. State that **the Driver runs this**, that it starts `kiro-cli` and costs credits, that it needs a logged-in `kiro-cli`, and that no test and no Kiro session in this repository runs it. Explain `AGREE`, `DISAGREE`, `MODEL_DECLINED` and `DID_NOT_RUN`.
    - _Requirements: 21.12_

  - [ ] 5.6 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [ ] 6. Hole fix: compare command and before/after evidence (last group)
  - [ ] 6.1 Implement the Compare_Command
    - `guarddrill/compare.py`: `compare` (pure), `render_text`, `encode_json`, `run_compare`; wire the `compare` subcommand in `cli.py` with required `--before`, `--after` and `--out`.
    - Pair each Before_Run (Rule_Id, Case_Id) in Before_Run order with the After_Run and flag it `closed`, `regressed`, `unchanged` or `missing`, showing both readings. Write `before-after.txt` and `before-after.json` (UTF-8, LF, no byte order mark, replacing existing files).
    - Exit 2 and write nothing for a missing, invalid or undecodable file. Exit 1 and print the Case_Id and Rule_Id for a regression (HELD to LET THROUGH, ALLOWED to BLOCKED), a hole not closed (still LET THROUGH or DID NOT RUN), or a missing pair. Exit 1 with the message that the Before_Run shows no hole to close, and still write both files, when no fail-open probe was LET THROUGH. Otherwise exit 0.
    - Start no git process and no gate.
    - _Requirements: 22.5, 22.6, 22.7, 22.8, 22.9, 22.10, 22.11, 22.13, 22.14, 22.15_

  - [ ] 6.2 Add the hole-fix runbook (Driver runs this, Kiro writes the fixed hook)
    - Extend `acceptance/README.md` with the before/after procedure: run the Before_Run to `<W>/before`; choose one hook Rule that let a fail-open probe through and record its Rule_Id and Case_Ids; copy the Project to `<W>/fixed-copy` and install containment there; **ask Kiro** to write a fail-closed hook as a new file in the copy (exit 2 on empty input, malformed JSON, deep JSON, unknown tool and uncaught exception; exit 0 for every Control the Before_Run recorded as ALLOWED), keeping the hook name and file path; run the After_Run with `--cases-from <W>/before/guard-drill-record.json` and an `--out` outside the copy; run `compare`.
    - State that no Guard Drill code writes the Fixed_Hook, that the Before_Run and After_Run Guard_Records stay separate, that the Project's own repository is unchanged, and that the test suite never runs this procedure.
    - _Requirements: 22.1, 22.2, 22.3, 22.4, 22.5, 22.12_

  - [ ] 6.3 Write the compare unit tests and the before/after integration test
    - Files: `tests/test_compare.py`, `tests/test_before_after.py`. Required.
    - Unit tests: each flag, each exit code (0, 1, 2), the no-hole message, the missing pair, invalid input writes nothing, LF and no byte order mark.
    - Integration test with real temporary git repositories: the Before_Run uses a crashing Stand_In hook; the test itself writes a fail-closed Stand_In hook into a copy (this is test code and stands in for Kiro; Guard Drill code writes no Fixed_Hook); the After_Run uses `--cases-from` and an `--out` outside the copy; `compare` exits 0. Both Guard_Records exist and differ, and the Project's own repository is byte-identical afterwards.
    - _Requirements: 22.4, 22.5, 22.7, 22.8, 22.9, 22.10, 22.12, 22.13, 22.14, 22.15, 1.5, 19.3_

  - [ ]* 6.4 Write property test: the comparison classifies pairs and decides the exit code
    - File: `tests/test_prop_compare.py`.
    - **Property 23: The comparison classifies pairs and decides the exit code**
    - **Validates: Requirements 22.7, 22.8, 22.9, 22.10, 22.14, 22.15**

  - [ ] 6.5 Final checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional. The five required properties (Properties 1, 2, 4, 6 and 7) are tasks 2.6, 2.7, 3.5, 3.6 and 3.7 and are not optional. The golden, Stand_In, marker-file, project-bytes, sentinel, scan, live and before/after tests are required too.
- Driver-only work: the pass-mark run (4.2, 4.3), the Mon 23 IDE trials (4.3), the live session (5.1, 5.5) and the hole fix with Kiro (6.2). The tasks build the tools and the runbooks. The test suite never runs the real guards, never starts `kiro-cli` and never calls Kiro.
- Properties 3 and 21 do not run git. Property 19 and Property 22 call git or a hook and use `@settings(max_examples=10, deadline=None)`.
- Requirements 18.8 does not apply, because the design changes no Engine file.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.4"] },
    { "id": 2, "tasks": ["1.3", "1.5", "1.6", "1.7", "1.8"] },
    { "id": 3, "tasks": ["1.9"] },
    { "id": 4, "tasks": ["1.10"] },
    { "id": 5, "tasks": ["2.1", "2.2", "2.3", "2.4"] },
    { "id": 6, "tasks": ["2.5", "2.6", "2.7", "2.8", "2.9", "2.10", "2.11", "2.12", "2.13"] },
    { "id": 7, "tasks": ["2.14"] },
    { "id": 8, "tasks": ["3.1"] },
    { "id": 9, "tasks": ["3.2"] },
    { "id": 10, "tasks": ["3.3", "3.4", "3.5", "3.6", "3.7", "3.9", "3.10", "3.11", "3.12", "3.13", "3.14", "3.15"] },
    { "id": 11, "tasks": ["3.8", "3.16"] },
    { "id": 12, "tasks": ["3.17"] },
    { "id": 13, "tasks": ["4.1", "4.2", "4.3"] },
    { "id": 14, "tasks": ["4.4", "4.5", "4.6"] },
    { "id": 15, "tasks": ["4.7"] },
    { "id": 16, "tasks": ["5.1"] },
    { "id": 17, "tasks": ["5.2", "5.3", "5.4", "5.5"] },
    { "id": 18, "tasks": ["5.6"] },
    { "id": 19, "tasks": ["6.1"] },
    { "id": 20, "tasks": ["6.2", "6.3", "6.4"] },
    { "id": 21, "tasks": ["6.5"] }
  ]
}
```
