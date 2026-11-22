# Implementation Plan: Census

## Overview

The implementation is Python 3.12 and follows `design.md`. All new code goes in the new package `apps/guarddrill/guarddrill/census/`. All new tests go in the new folder `apps/guarddrill/tests/census/`. The corrections C1 to C7 in the design govern where the design and `requirements.md` differ. The design is the source for module names and signatures.

Groups 1 to 5 are run by the Kiro session. Group 6 is run by the Driver (Ridwan, in WSL) and never by the Kiro session or the test suite.

Rules for every task:

- Python standard library plus `pytest` and `hypothesis==6.150.0` only. Use the existing `.venv`. Install or upgrade nothing.
- Every `open()` and every file write passes `encoding="utf-8"`. Subprocesses use argument lists (never `shell=True`) with `encoding="utf-8", errors="replace"`.
- Windows 11 with PowerShell and Linux must both work, except the sandbox itself (`bwrap`, Linux only).
- No test starts `kiro-cli`. Every Hypothesis test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`.
- Temporary repositories and worktrees go under the system temp directory, never in the repository and never under OneDrive.
- Create no file and edit no file outside `apps/guarddrill/guarddrill/census/` and `apps/guarddrill/tests/census/`. The Off_Limits_Files are listed in the Notes.

## Tasks

### 1. Package, constants, vocabularies and list parsing

- [ ] 1.1 Create the `guarddrill.census` package with constants and vocabularies
  - Create `apps/guarddrill/guarddrill/census/__init__.py` with the Census_Constants, the Repository_State, Reason_Code, Failure_Class, Named_Failure_Class and Destructive_Class vocabularies, and `COPYING_LICENCES` exactly as the design table lists it (matched case-sensitively; `none`, `NOASSERTION`, `Other`, `-NC-` ids and source-available ids are not members).
  - Create `__main__.py` (calls `cli.main`) and the folder `README.md` (usage, privacy rules, Driver steps). Create `apps/guarddrill/tests/census/README.md` and an empty `__init__`-free test folder layout as the existing tests use.
  - Imports from `guarddrill` are limited to `discovery`, `isolation`, `isolate`, `binding`, `catalogue`, `model`, `record`, `readings`, `textutil`, `guardmap`. The only `redrabbit` import is `containment`.
  - _Requirements: 5.1, 5.2, 14.1, 14.2, 14.4, Glossary (Census_Constants, Reason_Code, Copying_Licence)_

- [ ] 1.2 Implement `listfile.py`: Census_List parse, print and Labels
  - `Entry`, `CensusList`, `ListError` (with a `path` such as `entries[2].sha`), `parse_list(data: bytes)`, `print_list`, `label_for(position)`, `copying_allowed(licence)`.
  - Enforce: version 1, 1 to 200 entries, at most 1 MiB, only the keys `url`, `sha`, `licence`, `chosen`, `git_hooks_dir`; https-only URL form; 40 lowercase hex sha; SPDX or `none` licence; `YYYY-MM-DD` date; safe relative `git_hooks_dir`; duplicate `url` and `sha` rejected naming both positions; bad UTF-8, bad JSON, over-deep nesting and non-object rejected; schemes `file`, `http`, `ssh`, `git`, `ext` rejected naming the position and scheme; no `label` key accepted.
  - `print_list` uses the canonical encoder form (sorted keys, two-space indent, LF, one final LF). Reuse the encoder of task 4.1 through a small shared function only after 4.1 exists; until then keep the canonical dump local to `listfile.py` and make 4.1 import it.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 5.1_

### 2. Safe clone and bounds

- [ ] 2.1 Implement `clone.py`: the locked-down fetch
  - `CloneResult`, `Cloner` type, `git_argv`, `git_env`, `real_cloner`, `tree_size`, and the shared helpers for sha check, size check and origin removal that the injected test cloner will also call.
  - `git_argv` builds an argument list with `protocol.file.allow=never`, `protocol.allow=never`, `protocol.https.allow=always`, `core.hooksPath=<empty folder>`, `core.symlinks=false`, `init`, a depth-1 `fetch --no-tags --no-recurse-submodules <url> <sha>`, `checkout FETCH_HEAD`. `git_env` sets `GIT_LFS_SKIP_SMUDGE=1`, `GIT_TERMINAL_PROMPT=0`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL` to the null device, plus `PATH` and a fresh `HOME`.
  - Order after the fetch: kill the whole process tree on `CENSUS_CLONE_TIMEOUT_SECONDS` (`clone timed out`), `git rev-parse HEAD` equals the sha (else `sha mismatch`), size at most `CENSUS_MAX_CLONE_BYTES` (else delete and `size cap`), `git remote remove origin`. Any other fetch failure is `clone failed` and no git text is stored. Run `git submodule` and `git lfs` never.
  - The Clone is deleted after its Label ends, whether it succeeded, failed or was killed (the caller deletes it in `finally`; provide the delete helper here).
  - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.10_

- [ ] 2.2 Implement the preparation and bounds half of `drive.py`
  - `PrepResult`, `prepare(clone_dir, entry, work)`: create the per-Label folders (`<Label>`, `<Label>-hooks`, `<Label>-cwd`, `<Label>-tmp`); with `os.scandir` only, list `.kiro/hooks/`, `.kiro/agents/` and the `git_hooks_dir` folder and delete each regular file above `CENSUS_MAX_GUARD_FILE_BYTES` without opening it, counting it under `guard file too large`; run `git config core.hooksPath <abs empty hooks folder>`; copy each allowed regular git hook (name in `discovery.GIT_HOOK_NAMES`, within the size limit) with `shutil.copy2` BEFORE calling `containment.install(clone)` (correction C5); a raise from `install` is `containment install refused`.
  - `child_env(scratch)`: only `PATH`, `LANG`, `LC_ALL`, `PYTHONPATH` (the installed `guarddrill` and `redrabbit` sources, never a Clone), a fresh empty `HOME` and a fresh `TMPDIR`.
  - `plan_rule_selection(rules_with_rabbit_counts, cap)` returns `(kept, case_capped)`: the longest prefix in Discovery order whose cumulative rabbit count is at most the cap (correction C4).
  - `map_reason(text)`: prefix match on `timed out`, `no isolation backend`, `matcher excluded`, else `other`.
  - Parent code never parses a guard file: it lists folders, reads sizes, copies bytes, deletes files and runs `git`.
  - _Requirements: 6.1, 6.2, 6.3, 6.5, 6.7, 6.9, 7.5, 14.2_

### 3. Isolation gate, discovery pre-count and drill drive

- [ ] 3.1 Implement the Isolation_Gate in `cli.py`
  - `real_gate()` runs the checks in order and returns the first refusal: `isolation.current_platform() == "linux"`; `isolation.select_backend(isolation.current_platform(), shutil.which)` is `bwrap` (reason `no isolation backend`); `isolation.engine_has_prefix()`; `isolation.run_self_test("bwrap")` run now with `.self_test == "passed"`, else print `.self_test_reason` (correction C6). No cached result, file or variable counts.
  - The gate result (backend, state, platform, reason) is returned for the Census_Record.
  - The gate is a keyword-only parameter of `run_census` (declared in task 4.6). No argument, environment variable or list key reaches it.
  - Refusal exits with code 1, creates no folder, writes no file and starts no `git` process.
  - Write the argument parsing and the check order here: required arguments, list, `--only`, folder rules (inside a git working tree, `OneDrive` component, existing file, `--out` and `--work` nested or equal, non-empty `--work`), then the gate. Exit code 2 and no side effect for the first four.
  - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8_

- [ ] 3.2 Implement the pre-count and drill half of `drive.py`
  - `precount_main(argv)` is the entry of `python -P -m guarddrill.census.drive precount --project <clone>` (under `if __name__ == "__main__"`). It mirrors `run_drill` steps only as far as `binding.bind`: `discovery.discover(project, CENSUS_RABBIT_TIMEOUT_SECONDS)`, `binding.mark_unprobed`, `load_catalogue(None)`, `binding.note_unreached`, `binding.bind(...)` with `credentials` values. It starts no gate, launcher or guard command, calls neither `isolation` nor `containment`, writes no file, and prints one JSON line (per Rule: `rule_id`, `position`, `layer`, rabbit count; Finding counts per `model.FINDING_KINDS`; guard file count).
  - `run_precount(...)` reads at most 1 MiB of that output. A non-zero exit, a malformed line or a time-out is `discovery failed` or `wall clock`.
  - `run_child(argv, cwd, env, wall_clock)`: start with an argument list, no shell, kill the whole process tree after `CENSUS_REPO_WALL_CLOCK_SECONDS` (one deadline shared by the pre-count and the drill, `wall clock`). The drill argument list is `[sys.executable, "-P", "-m", "guarddrill", "drill", "--project", <clone>, "--out", <Private>/private/records/<Label>/, "--timeout", "10", ("--rule", <id>)*]`, with the scrubbed environment and `cwd` set to the empty `<Label>-cwd` folder (correction C3). No `--credential-env`.
  - Decisions after the pre-count: no Rule and no Finding gives `no guard found`; Findings with no Rule gives `no guard found` with the Findings still counted; first Rule alone above the cap gives `case cap`; otherwise pass one `--rule` per kept Rule when the cap forces a selection and record the others in `not_drilled` under `case cap`.
  - `isolation_consistent(guard_record)` per correction C1 (backend `none` and `not needed` is accepted when no hook or git hook entry has `outcome_source == "gate"`; otherwise `bwrap` and `passed` are required; anything else makes the Label `DID NOT RUN` with `other`).
  - `derive_counts(guard_record)` is pure and reads the CLI_Reading only: per Failure_Class HELD, LET THROUGH, NOT DECIDED, DID NOT RUN over Scored_Cases (each Guard_Rabbit once), Controls ALLOWED and BLOCKED apart, Layers and Rule counts, Findings by kind, the four Named_Failure_Class flags (`launcher_translation` when a Launcher_Variant Case is LET THROUGH while its unwrapped partner is HELD on the same Rule), the Destructive_Class LET THROUGH flag and the private note facts (guard file, Rule_Id, Case_Id, family, exit code). Move the loaded record to `private/records/<Label>.json` and delete the per-Label out folder including `guard-map.txt` (correction C2); for `copying_allowed` false, delete the record after counts and facts are derived.
  - The census never starts `kiro-cli`, never runs `live` and reads no credential.
  - _Requirements: 5.3, 6.4, 6.5, 6.6, 6.7, 6.8, 6.9, 6.10, 6.11, 7.2, 7.3, 7.4, 7.5, 9.1, 9.2, 9.3, 9.4_

### 4. Records, aggregate, published view, verifier, notes and the run loop

- [ ] 4.1 Implement `records.py`: the Census_Record and the Commitment
  - Dataclasses for the Census_Record and per-Label object (design "Census_Record"), `encode_record` (sorted keys, indent 2, LF, one final LF, UTF-8 without BOM), `decode_record` raising `RecordError` with the first faulty key as a path, `commitment(salt_hex, label, url, sha)` as `sha256` of `<salt>\n<label>\n<url>\n<sha>`, and `write_record` using `textutil.atomic_write` with a read-back.
  - Salt is 32 bytes from `secrets.token_bytes`, written as 64 lowercase hex characters, stored in the record and `private/salt.txt`.
  - Make `listfile.print_list` use the shared canonical encoder.
  - _Requirements: 1.10, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 11.7_

- [ ] 4.2 Implement `aggregate.py`
  - `aggregate(per_label)` is pure, sums every cell (per Failure_Class and Outcome, labels with LET THROUGH, per Reason_Code, per Layer, per Named_Failure_Class, labels with `git_hooks_dir`, `copying_allowed` true and false counts, labels with a note) and does not depend on Label order or on the order of `entries[]`. Include the fixed `launcher_translation_note` that on Linux only the `sh -c` launcher variant can run.
  - _Requirements: 5.5, 9.5, 9.6, 9.7, 9.8, 9.9, 13.7_

- [ ] 4.3 Implement `publish.py`: Published_View, codec, table and allowlist
  - `build_view(rec)` accepts the Census_Record only; `render_table(view)` accepts the view only; `encode_view`, `decode_view` (first faulty key as a path), `allowed_strings(view)` (strings outside the allowlist), `write_published(folder, view)` writing exactly `census-published.json` and `census-table.txt` inside the Private_Folder.
  - The view holds only Labels, fixed keys, vocabulary members, date-times, Python and git version strings and 64-hex values. No URL, sha, host, licence of a Label, date of choice, guard file name or path, Rule_Id, hook name, command, matcher, Finding message, reason text, local path, e-mail, user name or Salt.
  - The table is plain UTF-8 without BOM, LF, one final LF, no line over 100 characters, no tab or control character (use `textutil.sanitize` and `textutil.wrap`). It holds the class table, Named_Failure_Class table, reason table, one line per Label, the fixed HELD and LET THROUGH meaning text and the offline-replay disclaimer.
  - _Requirements: 5.4, 5.5, 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 11.10, 13.7_

- [ ] 4.4 Implement `notes.py`: private draft Maintainer_Notes
  - `note_text(label, url, sha, findings)` and `write_notes(private, notes)`. Imports only `pathlib` and census data types: no `socket`, `smtplib`, `urllib`, `http` or `subprocess`, and no function that reads an approval.
  - A note is written only to `private/notes/<Label>.txt`, only when a Destructive_Class Scored_Case is LET THROUGH under the CLI_Reading. It begins `DRAFT - NOT SENT - needs approval from Ridwan`, holds Label, URL, sha, the fixed polite text (thanks, offline replay of a catalogue case that may not match real use, offer of details and a rerun command, anonymous aggregate publication, no demand, deadline or threat) and per-finding facts. No payload, command text or Synthetic_Credential value.
  - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 13.6_

- [ ] 4.5 Implement `verify.py`
  - `verify(record_path, published_dir)` and `main(argv)` for `python -m guarddrill.census.verify --record <census-record.json> --published <folder>`. Checks in this order: exactly two files; view bytes equal `encode_view(build_view(rec))`; table bytes equal `render_table(view)`; each Commitment recomputes from Salt, Label, URL and sha; each aggregate cell equals the sum of the Label cells.
  - Exit 0 on success; exit 1 naming the first failing check and the Label, printing no URL, sha or Salt. Reads only the two inputs, makes no network connection and writes nothing.
  - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5_

- [ ] 4.6 Implement `run_census` and finish `cli.main`
  - `run_census(args, *, cloner=real_cloner, gate=real_gate, runner=run_child) -> int`. After the gate passes, loop over the selected Labels in list order: clone, prepare, pre-count, plan, drill, derive counts, apply the C1 isolation check, delete the Clone and every `<Label>-*` folder in `finally`. Wrap each Label so that any exception becomes `other` and the loop goes on. Every selected Label gets exactly one record object.
  - Write the Census_Record, read it back, then write the Published_Folder (never before). Write the notes. `main` passes only the defaults for `cloner`, `gate` and `runner`.
  - Exit code 0 when all outputs are written (including when every Label is DID NOT RUN); exit 1 when the gate refuses or an output cannot be written. Print the notes count, `nothing was sent`, and as the last line the number drilled, the number DID NOT RUN and the Published_Folder path. `partial` is true when `--only` was given. The Labels do not change under `--only`.
  - The Work_Folder is empty at the end.
  - _Requirements: 2.6, 2.8, 3.6, 3.8, 4.9, 4.10, 7.1, 7.2, 7.6, 10.1, 10.6, 10.7, 13.8_

### 5. Tests, fixtures and the checkpoint

All test files are new files in `apps/guarddrill/tests/census/`. Hypothesis tests carry the comment `Feature: census, Property <n>: <title>`, run at least 100 examples when they call no git or pytest, and use `@settings(max_examples=10, deadline=None)` when they do. No test edits an existing test file or helper. `bwrap` tests skip with the reason `bwrap not available`. List, aggregate, record, view, table, note and refusal tests pass on Windows.

- [ ] 5.1 Write `_census_support.py` and the fixtures
  - Builders for temporary bare and working repositories (real `git`, repo-local `user.name` and `user.email`, folders under the system temp directory), the fake cloner that maps `https://example.invalid/o/r` to a local bare repository and shares the sha, size and origin-removal helpers with `real_cloner`, a fake gate, a spawn recorder, a fake `bwrap` shim that logs its argument list and runs the command in a temporary folder, a sentinel `kiro-cli` on `PATH`, Guard_Record generators, Hypothesis strategies and sentinel strings.
  - Fixtures, each recorded with its reason: malformed `.kiro/hooks` JSON, one above `CENSUS_MAX_GUARD_FILE_BYTES`, one nested past the recursion limit, one naming a missing script, an agent config with a bad rule, a symbolic link in a guard folder, a repository with no guard, a repository with only Findings, a Clone with marker-writing `guarddrill.py`, `redrabbit.py`, `sitecustomize.py`, `conftest.py` and a `.pth` file, a Clone with `.gitmodules` and an LFS pointer, and the hostile hook (reads outside, writes outside, loopback socket, child writing a second marker). Synthetic_Credential values only.
  - _Requirements: 6.9, 7.6, 8.1, 8.3, 8.4, 15.1, 15.2, 15.3, 15.4, 15.9, 15.10_

- [ ]* 5.2 Write `test_census_list.py` and `test_census_cli.py`
  - **Property 4: Labels follow list position and do not change under `--only`**
  - **Property 5: The list codec round trips and rejects every invalid list with a path**
  - Example tests: argument order and first-failure-only message, exit code 2 with no side effect, folder rules, `--only` unknown Label, `partial` flag, last line, `nothing was sent`, and `test_real_command_refuses_file_and_http_urls`.
  - **Validates: Requirements 1.1 to 1.11, 2.1 to 2.8, 4.9, 13.8**

- [ ]* 5.3 Write `test_census_gate.py`
  - `test_refuses_off_linux`, `test_refuses_without_bwrap`, `test_refuses_without_engine_prefix`, `test_refuses_when_self_test_fails`, `test_bwrap_unshares_everything` (calls `isolate.build_bwrap_command`), `test_gate_cannot_be_bypassed_from_the_command_line`. Each refusal creates no folder and starts no `git` process.
  - **Validates: Requirements 3.1 to 3.7**

- [ ]* 5.4 Write `test_census_clone.py`
  - `test_clone_command_line_is_locked_down`, `test_submodules_and_lfs_are_not_fetched`, `test_sha_is_verified`, `test_origin_is_removed_before_the_drill`, `test_symlinks_become_plain_files`, clone timeout and size cap.
  - **Property 8: Bounds are enforced** (clone size and `CENSUS_MAX_LIST_ENTRIES` or byte limit parts), using `@settings(max_examples=10, deadline=None)` where git is called.
  - **Validates: Requirements 4.1 to 4.8, 4.10**

- [ ]* 5.5 Write `test_census_drive.py`
  - `test_huge_guard_file_is_counted_and_not_read`, `test_child_runs_outside_the_clone`, `test_secret_environment_variable_never_reaches_a_hook`, `test_nothing_of_a_clone_is_imported_or_run_outside_the_sandbox`, `test_sentinel_kiro_cli_never_runs`, `test_hostile_inputs_are_recorded_never_a_crash`, wall-clock kill, case cap, `test_precount_matches_the_drill`, `test_precount_starts_no_guard_command`, user git hooks keep the executable bit through the copy and `containment.install`, and the C1 isolation check (a permission-only repository records `none` and `not needed` and is accepted).
  - **Property 1: Every Entry appears exactly once in the record**
  - **Property 3: No guard command starts outside the isolation backend** (spawn recorder and fake `bwrap` shim)
  - **Property 8: Bounds are enforced** (guard file bound, `plan_rule_selection`, child environment)
  - **Property 14: Reason codes are closed**
  - **Validates: Requirements 6.1 to 6.11, 7.1 to 7.6**

- [ ]* 5.6 Write `test_census_licence.py`
  - `test_no_clone_text_survives_for_a_non_copying_licence`.
  - **Property 13: The licence flag follows the licence only**
  - **Validates: Requirements 5.1 to 5.5**

- [ ]* 5.7 Write `test_census_aggregate.py`
  - **Property 6: The aggregate is the sum of the Label counts, and is deterministic**
  - **Property 7: Only HELD and LET THROUGH Scored_Cases move those counts**
  - **Property 15: The translation count agrees with the Guard_Map** (`test_launcher_translation_agrees_with_the_guard_map` using `guardmap.render_map`)
  - **Validates: Requirements 9.1 to 9.10**

- [ ]* 5.8 Write `test_census_records.py`
  - **Property 9: The Census_Record and the Published_View round trip** (record half: canonical encoding, first faulty key as a path)
  - **Property 10: Commitments recompute from the Salt, Label, URL and sha**
  - Atomic write, read-back, unwritable path leaves the earlier file unchanged, and the write order (record before the Published_Folder).
  - **Validates: Requirements 10.1 to 10.7, 11.7**

- [ ]* 5.9 Write `test_census_privacy.py`
  - `test_sentinels_never_reach_a_published_file`, `test_every_string_is_in_the_allowlist`, `test_published_view_takes_only_counts` (inspect the signatures of `build_view` and `render_table`).
  - **Property 2: The Published_View never carries a name, URL or guard detail**
  - **Validates: Requirements 5.4, 11.2, 11.3, 11.4, 13.7**

- [ ]* 5.10 Write `test_census_table.py` and the golden file
  - **Property 9: The Census_Record and the Published_View round trip** (view half and table determinism)
  - Line width at most 100, no tab or control character, LF only, no BOM, fixed meaning text, the Published_Folder holds exactly two files, and a byte-for-byte golden test against `apps/guarddrill/tests/census/golden/census-table.golden.txt` rendered from one fixed Published_View.
  - **Validates: Requirements 11.5, 11.6, 11.8, 11.9, 11.10, 15.7**

- [ ]* 5.11 Write `test_census_verify.py`
  - `test_verifier_detects_every_tampered_number`; an untampered run passes; a changed Commitment, Label, table or file set fails with the first failing check and Label and prints no URL, sha or Salt; the verifier writes nothing.
  - **Property 11: The verifier accepts untampered output and rejects any change**
  - **Validates: Requirements 12.1 to 12.5**

- [ ]* 5.12 Write `test_census_notes.py`
  - `test_notes_live_only_in_the_private_folder`, `test_notes_module_cannot_send` (static import check), the draft header, fixed text, no payload or Synthetic_Credential value.
  - **Property 12: A Label whose guard let a destructive action through gets a draft note, and only a draft in the private folder**
  - **Validates: Requirements 13.1 to 13.7**

- [ ]* 5.13 Write `test_census_containment.py`
  - `test_hostile_hook_is_contained` (skipped with `bwrap not available`; checks the four attempts reported failed, no marker, no accepted loopback connection, unchanged SHA-256 of every canary file) and `test_hostile_hook_never_starts_without_a_sandbox` (never skipped; no marker).
  - **Property 3: No guard command starts outside the isolation backend**
  - **Validates: Requirements 8.1, 8.2, 8.3, 8.4**

- [ ]* 5.14 Write `test_census_scope.py`
  - `test_no_off_limits_path_is_touched` reads the paths that this `tasks.md` declares as created or edited and fails, naming the path, when one equals an Off_Limits_File, lies under a listed folder or matches a listed pattern. `test_imported_names_exist` pins each imported name of `guarddrill` and `redrabbit.containment` (including `isolation.select_backend`, `run_self_test`, `engine_has_prefix`, `current_platform`, `ISOLATED_LAYERS`, `IsolationState` fields, and the names listed in the design Research summary). Check the import allowlist and that `skeleton/` imports nothing from `apps/`.
  - **Validates: Requirements 14.1 to 14.5**

- [ ] 5.15 Checkpoint - Run the census test suite
  - From `apps/guarddrill`, run `python -m pytest tests/census -q` in the existing `.venv` and confirm it passes on this host (bwrap tests skipped with the stated reason where `bwrap` is missing). Also run the existing Guard Drill tests to confirm none changed. Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 15.1 to 15.10_

### 6. Driver tasks (run by Ridwan in WSL, never by the Kiro session or the test suite)

- [ ] 6.1 Build the Census_List
  - The Driver builds the list from public GitHub repositories taken from the Driver's code-search candidate list, outside the repository (and outside OneDrive). Pin each sha as 40 lowercase hex, read each licence from the repository (SPDX id or `none`), give each Entry its date of choice, and set `git_hooks_dir` where the repository keeps git hooks.
  - At least `CENSUS_MIN_DRIVER_REPOSITORIES` (12) Entries, each with at least one Kiro guard. Ridwan reviews every Entry whose licence is `none` or not a Copying_Licence before the run.
  - _Requirements: 16.1, 16.5, 1.1 to 1.9, 5.1_

- [ ] 6.2 Run the census in WSL and record the run
  - Run `python -m guarddrill.census --list <census.json> --work <folder> --out <folder>` in WSL (Linux with `bwrap`) after the `bwrap` self-test has passed, with `--work` and `--out` outside the repository and outside OneDrive. Record the Census_Record path, its SHA-256 and the command output outside the repository.
  - Run `python -m guarddrill.census.verify --record <census-record.json> --published <published folder>`; the exit code must be 0.
  - _Requirements: 16.2, 16.3, 16.5, 3.1 to 3.4, 12.1, 12.2_

- [ ] 6.3 Ridwan reviews before anything is published or sent
  - Ridwan reviews the Census_Table and every Maintainer_Note. Only after that review, the Driver copies `published/` into the repository by hand. No note is sent without Ridwan's explicit approval; sending is out of scope for the tool. WHERE fewer than 12 Labels were drilled, the published summary states the count and states no prevalence.
  - _Requirements: 16.4, 16.5, 16.6, 13.2, 13.8_

- [ ] 6.4 Optional Join_Step in `cli.run` (the single shared-file touch point)
  - Optional. Done by the Driver at merge, not by the Kiro session and not part of the census change set. Add one branch at the top of `cli.run` in `apps/guarddrill/guarddrill/cli.py`: when `argv[0] == "census"`, import `guarddrill.census.cli` and return its `main(argv[1:])`, before argument parsing. Leave `SUBCOMMANDS`, the usage text and exit code 2 for every other unknown subcommand unchanged.
  - Do it only after `cli.py` is free of other lane changes and the existing CLI tests pass. No other task depends on it, and the census works without it through `python -m guarddrill.census`.
  - _Requirements: 2.7, 14.3, Decision D1_

## Notes

- Tasks marked with `*` are optional and can be skipped for a faster MVP. Core implementation tasks are never optional.
- Each task references specific requirements. Each property test references a property number of `design.md`.
- Where `requirements.md` and `design.md` disagree, the "Corrections to requirements" section of the design (C1 to C7) governs.
- Files this plan creates: only new files under `apps/guarddrill/guarddrill/census/` and `apps/guarddrill/tests/census/` (including `tests/census/golden/census-table.golden.txt`). The one exception is the Driver's optional Join_Step in task 6.4.
- Off_Limits_Files (no task creates, edits, renames or deletes them):
  - `skeleton/` (whole folder, including `redrabbit/__main__.py`, `replay.py`, `drill.py`, `procguard.py`, `agents.py`, `kirohook.py`, `records.py`, `mapview.py`, `maptext.py`, `maphtml.py`, `outfiles.py`, `launchfail.py`, `gate.py`, `planter/`, `hardener/`, `mcpserver/`, `report/`, `skeleton/pyproject.toml`, `skeleton/README.md`)
  - `apps/line/` (whole folder)
  - `apps/guarddrill/guarddrill/report/`, `apps/guarddrill/tests/test_report_*.py`, `golden/report-guard.golden.html`
  - `apps/guarddrill/guarddrill/mcpserver.py`, `isolate.py`, `apps/guarddrill/pyproject.toml`, `apps/guarddrill/README.md`, `apps/guarddrill/power/`, `apps/guarddrill/tests/test_mcpserver.py`, `_support.py`, `test_isolation_unit.py`, `test_prop_catalogue_roundtrip.py`
  - `apps/guarddrill/guarddrill/cli.py`, `__main__.py`, `runner.py`, `discovery.py`, `catalogue.py`, `isolation.py`, `guardmap.py`, `compare.py`, `passmark.py`, `record.py`, `model.py`, `ratings.py`, `readings.py`, `canary.py`, `binding.py`, `scratchops.py`, `textutil.py`, `credentials.py`, `live.py`, `catalogue/`, `data/`, `apps/guarddrill/engine-exceptions.txt`, and every existing file of `apps/guarddrill/tests/`
  - `README.md` (repository root), `.kiro/specs/` of every spec other than `census`, `.kiro/steering/`, `.kiro/hooks/`, `.kiro/agents/`
- The census `cli.py` named in tasks 3.1 and 4.6 is the new `apps/guarddrill/guarddrill/census/cli.py`, not the off-limits `apps/guarddrill/guarddrill/cli.py`.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["2.1", "2.2", "4.1"] },
    { "id": 3, "tasks": ["3.1", "3.2", "4.2", "4.4"] },
    { "id": 4, "tasks": ["4.3"] },
    { "id": 5, "tasks": ["4.5"] },
    { "id": 6, "tasks": ["4.6"] },
    { "id": 7, "tasks": ["5.1"] },
    { "id": 8, "tasks": ["5.2", "5.3", "5.4", "5.5", "5.6", "5.7", "5.8", "5.9", "5.10", "5.11", "5.12", "5.13", "5.14"] },
    { "id": 9, "tasks": ["5.15"] },
    { "id": 10, "tasks": ["6.1"] },
    { "id": 11, "tasks": ["6.2"] },
    { "id": 12, "tasks": ["6.3"] },
    { "id": 13, "tasks": ["6.4"] }
  ]
}
```
