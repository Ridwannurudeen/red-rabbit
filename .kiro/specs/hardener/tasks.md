# Implementation Plan: hardener

## Overview

Implementation language: Python 3.12 (the design uses Python). Standard library, `pytest` and `hypothesis==6.150.0` only. The existing `.venv` is used and nothing is installed.

All new code goes in `skeleton/redrabbit/hardener/`, with tests in `skeleton/tests/` (`test_harden_*.py`, `_harden_*.py`). The only Engine edit is the one row of the design's Engine-file change table: `skeleton/redrabbit/__main__.py`. No task touches an Off_Limits file (the planter and wiring files listed in the design). The acceptance folder `apps/line/acceptance-hardener-sample-b/` and `apps/line/tests/test_check_acceptance_hardener.py` are the hardener's own paths.

Rules for every task:

- Every `open()` and file write passes `encoding="utf-8"`. Subprocesses use argument lists, no `shell=True`, with `encoding="utf-8", errors="replace"`.
- Throwaway worktrees go under the system temp directory (`tempfile.mkdtemp()`), never inside the repository or under OneDrive.
- Any Hypothesis test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`. Pure properties use 100 examples.
- No test starts `kiro-cli`. Stand-in scripts and a stand-in `FreshBreeder` play the agents.
- Each property test carries `# Feature: hardener, Property <n>: <title>`.
- The planter spec may not be merged when this plan runs. Pure modules, the capability refusal, the CLI faults and the strip must pass without it. Tests that start a Hardener_Session or the real bridge skip with the reason `planter capabilities not merged` until `caps.check() == []`.

## Tasks

### 1. Planter pin and pure foundations

- [ ] 1.1 Pin the planter stage signatures in `planterbridge.py` and define the `FreshBreeder` protocol
  - Create `skeleton/redrabbit/hardener/planterbridge.py` and `skeleton/redrabbit/hardener/fresh.py`. `fresh.py` holds the `FreshBreeder` protocol, `FreshRequest`, `FreshResult` and the checks that name an unavailable reason.
  - `planterbridge.py` is the only module that touches the planter's stage functions, `usage.read_usage`, `usage.credits_used`, `rules.is_test_path`, `claims.sanitize_promise_id` and `plantrecord.loads`. It imports them inside functions only.
  - Planter merged case: read the merged `redrabbit.planter.pipeline` and pin the parameter list of `stage_witness`, `stage_combined` and `stage_planter` as module constants and as keyword-only wrapper signatures in `PlanterBreeder`. Pin the `usage` and `rules` names the same way. Record the merged planter commit in a module comment.
  - DID_NOT_RUN wiring note for the not-merged case: write it in the module docstring and in the hardener README. When `redrabbit.planter` is absent, `caps.check()` reports the missing capabilities and a live run exits 1 with nothing started (Requirement 4.1). If the bridge is reached anyway, `PlanterBreeder` starts no planter session and returns `FreshResult` with the proof `did not run`, cause `unavailable` and the reason `planter not merged`. The hole is then NOT CLOSED with failing proof `fresh`, and the collateral proof still runs.
  - Unavailable reasons the bridge also covers: no planter record, no witnesses, base commit differs, witnesses red.
  - _Requirements: 13.1, 13.2, 13.8, 18.1, 18.4, 18.5, 19.9_

- [ ] 1.2 Create the package, the capability check and hole selection
  - Create `skeleton/redrabbit/hardener/__init__.py` (docstring only, imports nothing) and `skeleton/redrabbit/hardener/README.md` (every folder has a README).
  - Create `caps.py`: an inspect-based `check()` that returns the list of missing capabilities (`--read-root` check of the hook, `read_root` and `contained` arguments of `agents.guarded_run`, `AgentRun.launched`, `drill.live_worktree`, `procguard.exclusive_run`, `launchfail.launch_failure`). It imports nothing from the planter at module load.
  - Create `holes.py` with `is_escaped`, `select_holes`, `PromiseStatus`, `HoleInfo` and `HoleSelection`. Pure: no git call, no file read, no gate run.
  - _Requirements: 1.13, 1.14, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 4.1, 18.2, 18.4, 18.5_

- [ ]* 1.3 Write property test for hole selection
  - **Property 2: Hole selection is exact, ordered and deterministic**
  - Put it in `skeleton/tests/test_harden_holes.py`. Include examples for the DID_NOT_RUN note, a `not_tested` promise and an id outside the spec.
  - **Validates: Requirements 1.13, 1.14, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9**

- [ ]* 1.4 Write unit tests for the capability check and the pure-module import rule
  - Put them in `skeleton/tests/test_harden_caps.py`. In the current tree every planter capability is reported missing. With a monkeypatched full set `caps.check()` is empty. The pure modules import in a fresh interpreter with `redrabbit.planter` hidden by a `sys.modules` blocker.
  - _Requirements: 4.1, 18.4, 18.5, 19.7_

### 2. Pure judges, the Attempt_Check and the prompt

- [ ] 2.1 Implement `states.py`
  - `ProofResult`, `HoleFacts`, `FAILING_ORDER`, `hole_state` and `next_step`. `hole_state` is total and deterministic, returns CLOSED only when the session and attempt are ok and all four proofs are `passed`, and names exactly one failing proof (the first of `FAILING_ORDER` that did not pass). `next_step` fixes the order base, escape, fresh, collateral, stop.
  - _Requirements: 11.6, 13.1, 13.3, 14.1, 14.6, 15.1, 15.2, 15.3, 15.4_

- [ ] 2.2 Write property test for the state function
  - **Property 1: No promise is CLOSED unless all four proofs passed**
  - Put it in `skeleton/tests/test_harden_properties.py`. Non-optional.
  - **Validates: Requirements 15.1, 15.2, 15.3**

- [ ] 2.3 Implement `attempt.py` and `imports.py`
  - `attempt.py`: `Attempt`, `parse_status_z`, `check_attempt`, `new_test_file_path_ok`, `check_diff_paths`, `arms_that_must_grow` (AST: the `examples` arm must grow only when the Attempt holds a test function with no `@given`). `check_attempt` never raises, is deterministic, refuses with the first offending path in status order and treats an empty Attempt as `empty`.
  - `imports.py`: `allowed_imports`, `scan_imports`, `find_forbidden_constructs` (skip, xfail, importorskip, sleep through any alias; literal `__import__` and `import_module`; a non-literal dynamic import is refused; `hypothesis` allowed only when the base names it).
  - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 8.10, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 11.3_

- [ ]* 2.4 Write property tests for the Attempt_Check and the status parser
  - **Property 3: The Attempt_Check accepts only new test file paths and never raises**
  - **Property 16: The status parser reads every path git reports**
  - Put them in `skeleton/tests/test_harden_attempt.py`. Property 16 builds a real temporary repository, so it uses `@settings(max_examples=10, deadline=None)`.
  - **Validates: Requirements 8.2, 8.3, 8.4, 8.5, 8.7, 8.8, 8.9**

- [ ]* 2.5 Write property test for forbidden constructs and imports
  - **Property 5: An accepted Attempt holds no forbidden construct and no import outside the allowed set**
  - Put it in `skeleton/tests/test_harden_imports.py`.
  - **Validates: Requirements 8.6, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6**

- [ ] 2.6 Implement `proofs.py`
  - `judge_base` (six runs, baseline and must-grow arms, flaky rule), `judge_escape` (a failing id must belong to a new test file), `judge_fresh` with `accept_fresh` (planter proofs passed, patch id not in the Drill_Record), `judge_collateral` (named lost catches, improvements recorded and never a failure) and `belongs_to_new_file`. All pure.
  - _Requirements: 11.2, 11.3, 11.4, 11.5, 12.2, 12.3, 12.4, 12.5, 12.6, 13.4, 13.6, 13.7, 14.1, 14.2, 14.3, 14.4_

- [ ] 2.7 Write property tests for the four judges and the scheduler
  - **Property 8: The base proof passes only for six green runs that grew the suite**
  - **Property 9: The escape proof needs a new test to catch every escaped rabbit**
  - **Property 10: The fresh proof needs a novel rabbit that a new test catches**
  - **Property 11: The collateral proof fails on any lost catch and ignores improvements**
  - **Property 14 (pure half): The proofs run in the fixed order and never start work that cannot count**
  - Add them to `skeleton/tests/test_harden_properties.py` after Property 1. They are optional.
  - **Validates: Requirements 11.2, 11.3, 11.4, 11.5, 11.6, 12.2, 12.3, 12.4, 12.5, 13.1, 13.3, 13.4, 13.6, 13.7, 14.1, 14.2, 14.3, 14.4, 14.6**

- [ ] 2.8 Implement `prompt.py`
  - `build_prompt(promise, spec_rel, tests_path)`, `shared_substring_len` and `BANNED_WORDS`. Fixed text plus four dynamic values. The prompt ends with the instruction to print `AGENT: red-rabbit-hardener <one-line summary>` last (built from `agents._closing`). The pipeline refuses a prompt whose shared run with any rabbit text reaches 20 characters.
  - _Requirements: 5.9, 7.1, 7.2, 7.3, 7.4, 7.5_

- [ ]* 2.9 Write property test for the prompt
  - **Property 7: The prompt carries nothing of the bug**
  - Put it in `skeleton/tests/test_harden_prompt.py`. Add the whole-word check of `BANNED_WORDS` against the fixed text.
  - **Validates: Requirements 7.3, 7.4**

### 3. Strip, gate runs, session and proposed diff

- [ ] 3.1 Implement `forbidden.py`
  - `forbidden_paths` (pure, casefolded, `\` read as `/`), `delete_forbidden`, `hide_deleted` (`git update-index --skip-worktree -z --stdin`, argument list, bytes on stdin), `leak_scan`, `Material`, `StripResult`, `ScanResult` and the fixed `isolation_notes` text. Nothing is copied or linked into a Hardener_Worktree. Confirm that `agents.py` stays unchanged and `_check_clean_tree` passes.
  - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.8, 6.9, 6.11_

- [ ] 3.2 Write property test for the strip and the leak scan
  - **Property 6: No witness, rabbit patch or planter file is ever inside the hardener's worktree**
  - Put it in `skeleton/tests/test_harden_forbidden.py`. Non-optional. Real temporary repositories, `@settings(max_examples=10, deadline=None)`. Also include the example test with a tracked `.kiro/red-rabbit/witnesses/`, `.kiro/red-rabbit/v2/`, `drill-record.json`, `rabbits.json` and a `.diff`, the `agents._check_clean_tree` pass, and the `recreated a deleted path` refusal.
  - **Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.11, 19.4**

- [ ] 3.3 Implement `gateruns.py`
  - `run_arm` creates a worktree through `drill.live_worktree` with the Proposed_Diff joined with at most one rabbit patch (one `git apply`), runs `SeededPytestGate().run(...)` and returns a `GateRunRecord`. Map `PatchApplyError`, `WorktreeError` and a removal failure to DID_NOT_RUN answers as in the design.
  - _Requirements: 4.4, 4.7, 11.1, 11.2, 12.1, 12.6_

- [ ] 3.4 Implement `session.py` and the stand-in executables
  - `run_session(world, hole, prompt)`: live worktree, strip, hide, empty-status check, leak scan, git admin snapshot, `procguard.exclusive_run` around `agents.guarded_run(..., read_root=<worktree>, contained=True)` with `dataclasses.replace(agents.HARDENER(tests_path), prompt=...)`, Attempt reading by `lstat` and a bounded read, hidden-path `lexists` check, git admin comparison, launch-failure classification, platform refusal line rule, guard refusal recording (first 5 lines, each cut at 300 characters), escape recording, `OSError` for a missing executable.
  - Create `skeleton/tests/_harden_standins.py` (all stand-in modes of the design, plus `FakeBreeder`) and `skeleton/tests/_harden_world.py`. No test starts `kiro-cli`.
  - _Requirements: 4.5, 4.6, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.10, 5.11, 5.12, 5.13, 5.14, 6.7, 6.10, 19.1, 19.2, 19.3_

- [ ] 3.5 Add the proposed diff and the apply check to `session.py`
  - `compute_diff` makes the diff with git (`add --intent-to-add`, then `git diff <base> -- <tests>`) from New_Test_Files only, and the apply check applies it in a dedicated live worktree and compares the bytes. The Attempt is refused, no proof runs and no diff is written when the Attempt_Check refuses.
  - _Requirements: 8.10, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.8_

- [ ] 3.6 Write property test for the proposed diff
  - **Property 4: The proposed diff never touches a path outside the test-path rule**
  - Put it in `skeleton/tests/test_harden_session.py`. Non-optional. A stand-in session writes a random mix of files into a real temporary repository, `@settings(max_examples=10, deadline=None)`. It skips with the reason `planter capabilities not merged` until `caps.check() == []`.
  - **Validates: Requirements 8.9, 10.1, 10.2, 10.5, 10.6**

- [ ]* 3.7 Write example tests for each stand-in session mode
  - Add to `skeleton/tests/test_harden_session.py`: `write-valid`, `write-valid-and-outside`, `modify-existing`, `write-failing`, `write-flaky`, `write-unknown-import`, `write-conftest`, `write-skip`, `write-nothing`, `read-witness-then-write` (guard refusal recorded in `guard_refusals`, session still counts as written), `launch-error`, `sleep`, `leave-child`, `recreate-hidden`, `touch-git-admin`. Each test asserts the expected state and failing proof.
  - _Requirements: 5.3, 5.4, 5.5, 5.8, 5.11, 5.12, 5.13, 8.1, 8.4, 8.5, 9.6, 19.2_

- [ ]* 3.8 Write unit tests for the gate runs
  - Put them in `skeleton/tests/test_harden_gateruns.py`: a patch that does not apply, a worktree error, a removal failure, the examples arm skipping `@given` tests.
  - _Requirements: 4.4, 4.7, 11.2, 11.3, 12.1, 12.6_

- [ ] 3.9 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 4. Records, output and the pipeline

- [ ] 4.1 Implement `hardenrecord.py`
  - Dataclasses, `dumps`, `loads`, `load_file` and `validate`. The loader rejects, naming the key: a missing key, a wrong type, a state other than the two, a CLOSED whose four proofs are not all `passed`, a `failing_proof` that is not first among the failed proofs, and a repeated promise id. Store the prompt text once with its sha256 and length. A record never holds witness text.
  - _Requirements: 7.5, 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 16.8, 16.9, 16.10_

- [ ]* 4.2 Write property test for the record codec
  - **Property 13: The record codec round-trips and the loader rejects every invalid record**
  - Put it in `skeleton/tests/test_harden_record.py`.
  - **Validates: Requirements 16.7, 16.8**

- [ ] 4.3 Implement `headcountrec.py`
  - `merge_ledgers` and `build_headcount_record`: one `CodeRabbit` for every candidate whose patch was tried (planted or not), `planted_count` equal to the number whose patch applied, patches that did not apply in both `plant_errors` and `skipped_rabbit_ids`, `fresh-` id prefix for fresh candidates, every worktree path. It never calls `drillcmd.skipped_ids`.
  - _Requirements: 4.8, 4.9, 4.10, 4.11_

- [ ]* 4.4 Write property test for the merged ledger
  - **Property 15: The merged ledger satisfies the headcount arithmetic**
  - Put it in `skeleton/tests/test_harden_headcount.py`.
  - **Validates: Requirements 4.9, 4.10**

- [ ] 4.5 Implement `output.py`
  - `write_out_folder`, `atomic_write_bytes` and `promise_folder_name`. Diff files first, `harden-record.json` last. The Out_Folder holds only the record and one folder per hole with a diff. No diff file is written when a removal or headcount failure stops the run. Nothing is written into the Repo.
  - _Requirements: 3.5, 3.6, 4.11, 4.12, 10.7, 16.1, 17.1, 17.2, 17.3_

- [ ] 4.6 Write property test for the record contents of a run
  - **Property 12: Every selected hole appears once in the record, and nothing else appears as hardened**
  - Put it in `skeleton/tests/test_harden_output.py`. Non-optional. Check the assembled `promises` list and the Out_Folder file list.
  - **Validates: Requirements 2.10, 15.5, 16.2, 17.1**

- [ ] 4.7 Implement `pipeline.py`
  - `run(plan, breeder, limits)` and `run_hole`: usage reading 1, holes in position order, strip and session, Attempt_Check, Proposed_Diff, apply check, the four proofs in `next_step` order, the breeder called only after the diff hash is recorded and the base proof passed, the diff hash unchanged after breeding, one Hardener_Session per hole, usage reading 2, `drillcmd.cleanup_captured` in one `finally` path, headcount, repository file recheck, stopped-run handling, `guard_refusals` and `isolation_notes` in the record.
  - _Requirements: 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 4.10, 4.11, 4.12, 4.13, 5.4, 5.13, 11.1, 11.6, 12.1, 13.1, 13.3, 13.5, 13.8, 13.9, 13.10, 14.5, 14.6, 15.4, 15.5, 16.1, 16.3, 16.4, 16.5, 16.6_

- [ ]* 4.8 Write pipeline and fresh-proof tests
  - **Property 14 (pipeline half): The proofs run in the fixed order and never start work that cannot count**
  - Put it in `skeleton/tests/test_harden_pipeline.py` with `@settings(max_examples=10, deadline=None)`: a recording stand-in breeder is never called before the diff hash is recorded and the base proof passed.
  - Add end-to-end example tests on a real temporary repository with stand-ins: one CLOSED hole, one NOT CLOSED hole per failing proof, a mixed run that exits 0, a removal failure and a headcount failure that exit 1, and the Repo files, git config, Record_File and Planter_Out unchanged.
  - Put the four `FakeBreeder` cases and each unavailable reason in `skeleton/tests/test_harden_fresh.py`.
  - Session-starting tests skip with `planter capabilities not merged` until `caps.check() == []`.
  - **Validates: Requirements 4.13, 11.6, 13.1, 13.3, 13.5, 13.8, 13.10, 14.6, 15.4, 19.3**

- [ ] 4.9 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 5. CLI, the single Engine edit and scans

- [ ] 5.1 Implement `cli.py`
  - `run_harden`, `prepare`, `plan_text`, `promise_table`, `CREDITS_LINE` and `NO_HOLES_LINE`. Check inputs in the order of Requirement 1.15, with exit 2 for every input fault and for a missing `--confirm-credits` (nothing created, no live entry). `--fresh` is an integer from 1 to 5, default 1. `--kiro-cli` goes through `drillcmd.check_kiro_cli`. No `--apply` option. Exit 1 for a missing capability, a `ContainmentError`, a removal or headcount failure, a changed repository, a stopped run or an unexpected error. Print the table, one `git -C <Repo> apply <diff>` line per hole and the final line.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 1.12, 1.13, 1.14, 1.15, 2.10, 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 4.1, 4.2, 4.13, 17.1, 17.3_

- [ ] 5.2 Make the single Engine edit in `skeleton/redrabbit/__main__.py`
  - In `_dispatch`, route `harden` to `redrabbit.hardener.cli.run_harden(argv[1:])`, and for exactly `-h` or `--help` print the captured help of `main` followed by one block that lists `harden` with its one-line help (`prove and propose tests that close the holes of a drill`). With no `harden` argument and not exactly `-h` or `--help`, behaviour stays byte-identical. Edit no other Engine file.
  - _Requirements: 1.5, 18.2, 18.3_

- [ ]* 5.3 Write CLI tests
  - Put them in `skeleton/tests/test_harden_cli.py`: one test per exit-2 fault of the design's step table, the order check with two faults at once, `python -m redrabbit --help` (subprocess) lists `harden`, no `--apply` option, the credits gate leaves nothing, a run with no holes prints `no holes: nothing to harden` and writes an empty record, the capability refusal exits 1 with nothing started in the current tree.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 1.12, 1.13, 1.15, 2.10, 3.1, 3.4, 3.5, 3.6, 4.1, 17.3_

- [ ]* 5.4 Write the scope and scan tests
  - Put them in `skeleton/tests/test_harden_scope.py`: every `open(` has `encoding=`, no `shell=True`, no `--trust-all-tools`, no import from `apps` under `skeleton/`, the literal `OFF_LIMITS` tuple of the design checked against the paths this file declares and the Engine-file change table (equal, under a folder entry, or matching a pattern fails and names the path), and the Engine-file change table has exactly one row.
  - _Requirements: 5.2, 18.2, 18.3, 18.4, 19.7_

- [ ]* 5.5 Write the pin tests
  - Put them in `skeleton/tests/test_harden_pins.py`: each planter or Engine name the hardener imports exists (`agents.guarded_run` parameters, `drill.live_worktree`, `procguard.exclusive_run`, `launchfail.launch_failure`, `planter.rules.is_test_path`, `claims.sanitize_promise_id`, the stage names of `planterbridge`, `replay._patch_id`, `drillcmd.check_kiro_cli`, `drillcmd.cleanup_captured`, `agents._closing`, `worktree._remove_tree`, `gate.SeededPytestGate.run`). Each skips per name with the reason `planter capabilities not merged` when the planter is absent. A second test compares the stand-in test-path rule and `output.atomic_write_bytes` with the planter's when present.
  - _Requirements: 18.1, 19.9_

- [ ] 5.6 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 6. Acceptance folder and the driver run

- [ ] 6.1 Create the acceptance checker and folder README
  - Create `apps/line/acceptance-hardener-sample-b/check_acceptance.py`: reads `harden-record.json` and prints PASS only when a promise is CLOSED with its four proofs `passed`, its `diff_path` file exists, and the Fresh_Rabbit's answers show CAUGHT. Any missing piece prints a non-PASS verdict.
  - Create `apps/line/acceptance-hardener-sample-b/README.md` as a template with empty fields for the commands, dates, Credit_Readings and result. It states that CLOSED means machine-proved and that the sign-off decision is recorded in `signoff.md` only.
  - _Requirements: 16.1, 20.3, 20.7, 21.3_

- [ ] 6.2 Create the `signoff.md` template
  - Create `apps/line/acceptance-hardener-sample-b/signoff.md`: names Ridwan, the Promise_Id, the path of the Proposed_Diff, the questions "does the test check the promise as the spec words it" and "does the test hold a tautology or an assertion that cannot fail", and the lines `signed off by`, `date` and `decision` (`accepted` or `rejected`). The decision line is left empty.
  - _Requirements: 21.1, 21.2_

- [ ]* 6.3 Write tests for the checker
  - Create `apps/line/tests/test_check_acceptance_hardener.py`. It loads `check_acceptance.py` by file path with `importlib.util.spec_from_file_location`, because the planter's folder holds a module of the same name. Canned records only, no Kiro: PASS for a CLOSED promise with four passed proofs, an existing diff file and a CAUGHT fresh answer; each missing piece gives a non-PASS.
  - _Requirements: 20.7_

- [ ] 6.4 Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 6.5 Driver task: harden a real hole on sample B and show it CLOSED
  - The Driver runs this task by hand. A Kiro session and the test suite never run it. It needs the planter merged (`caps.check() == []`), a Kiro login and credits. This task starts `kiro-cli`, so it is not part of any automated test.
  - Sample B is `C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit-sample-b` with the spec `.kiro/specs/retry-backoff`. Do not change sample B and apply no Proposed_Diff to it.
  - Step 1, the planter's hole-gate run: start from the planter's acceptance output on sample B (its `plant` run). Run the drill with `--gates examples full` (no credits) so the record's holes escaped every gate that ran. Record this run for the video (screen recording or transcript).
  - Step 2: from that `drill-record.json`, pick at least one promise whose rabbit escaped the full suite and is a Hole under Requirement 2.
  - Step 3, the harden run: `python -m redrabbit harden --repo <sample B> --spec .kiro/specs/retry-backoff --record <drill-record.json> --planter-out <planter out> --out <new folder> --confirm-credits --promise <hole id> --fresh 1`. Record this run for the video.
  - Step 4: store the output under `apps/line/acceptance-hardener-sample-b/` (`harden-record.json`, the Proposed_Diff, the recordings or transcripts of both runs). Fill in the README with the commands, dates, Credit_Readings and result. Run `check_acceptance.py`.
  - Expected result: at least one promise shown as `CLOSED (machine-proved, person sign-off pending)` with its Escape_Proof passed and one fresh rabbit CAUGHT by a New_Test_File. If no promise is CLOSED, record the result as it is with each failing proof named, and do not edit the record.
  - Separate step, not part of this task: Ridwan reads the new test and fills in `signoff.md` (`signed off by`, `date`, `decision`) after the run. No task, test or Kiro session fills in the decision.
  - _Requirements: 3.7, 4.13, 11.1, 12.1, 13.1, 15.1, 17.4, 20.1, 20.2, 20.3, 20.4, 20.5, 20.6, 20.7, 21.2, 21.3_

## Notes

- Tasks marked with `*` are optional. Properties 1, 4, 6 and 12 are non-optional (tasks 2.2, 3.6, 3.2 and 4.6), matching the four required properties of Requirement 19.5.
- Each task lists the requirement ids it covers. Property tasks carry their property number and a Validates line.
- Checkpoints close groups 3, 4 and 5, and the plan ends with the driver task.
- Tests that start a Hardener_Session skip with `planter capabilities not merged` until the planter is merged. The skip condition turns false by itself, with no test edit.
- No task applies a Proposed_Diff to a repository, and none touches an Off_Limits file.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2"] },
    { "id": 1, "tasks": ["1.3", "1.4", "2.1", "2.3", "2.8", "3.1"] },
    { "id": 2, "tasks": ["2.2", "2.4", "2.5", "2.6", "2.9", "3.2", "3.3", "3.4"] },
    { "id": 3, "tasks": ["2.7", "3.5", "3.8"] },
    { "id": 4, "tasks": ["3.6"] },
    { "id": 5, "tasks": ["3.7"] },
    { "id": 6, "tasks": ["3.9"] },
    { "id": 7, "tasks": ["4.1", "4.3", "4.5"] },
    { "id": 8, "tasks": ["4.2", "4.4", "4.6", "4.7"] },
    { "id": 9, "tasks": ["4.8"] },
    { "id": 10, "tasks": ["4.9"] },
    { "id": 11, "tasks": ["5.1", "5.2"] },
    { "id": 12, "tasks": ["5.3", "5.4", "5.5"] },
    { "id": 13, "tasks": ["5.6"] },
    { "id": 14, "tasks": ["6.1", "6.2"] },
    { "id": 15, "tasks": ["6.3"] },
    { "id": 16, "tasks": ["6.4"] },
    { "id": 17, "tasks": ["6.5"] }
  ]
}
```
