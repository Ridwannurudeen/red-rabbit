# Implementation Plan: planter

## Overview

This plan implements `requirements.md` and `design.md` in this folder: the `plant` subcommand that reads a Kiro spec, has one Witness_Agent per promise write a held-out witness test, checks that each witness is stable on the base commit, has one Planter_Agent per promise breed narrow candidate diffs with claims, proves every candidate against all witnesses, and writes a Rabbit_Folder that `drill --rabbits` reads with no change. It also adds the controls, the cost record, the `planter-record.json` file and the NOT TESTED state of the promise map. The last group holds two Driver-only steps: a one-off manual check of the `/usage` command and the acceptance run on sample B.

Each numbered group heading is a plain heading, not a task. Under it sit the task items. Tests sit in the same group as the code they cover. The order inside a group follows dependency.

Rules for every task:

- Python 3.12, standard library plus `pytest` and `hypothesis==6.150.0` only. Use the existing `.venv`. Never install or upgrade a package.
- Every `open()` and every file write passes `encoding="utf-8"`. Every subprocess is started with an argument list, never `shell=True`, and decodes output with `encoding="utf-8", errors="replace"`.
- Tests use real temporary git repositories from `skeleton/tests/_gitutil.py`. No test mocks git. Every worktree and scratch folder lives under the system temp directory, never inside the repository and never under OneDrive.
- No test starts `kiro-cli`. Stand-in scripts play the Witness_Agent, the Planter_Agent and the `/usage` command. The `no_real_kiro` fixture removes every `PATH` entry that holds a `kiro-cli` executable.
- Any Hypothesis test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`. A pure test, or a test that only touches temporary files, uses `@settings(max_examples=100, deadline=None)`. Tests build directories inside the test body. Each property test carries the comment `Feature: planter, Property <n>: <title>` and the line `**Validates: Requirements ...**`.
- New code lives in `skeleton/redrabbit/planter/` and `skeleton/redrabbit/launchfail.py`. The nine Engine edits are the additive edits listed in the design and nothing else. `manifest.py`, `gate.py`, `parser.py`, `worktree.py`, `headcount.py`, `containment.py`, `live.py`, `gateenv.py`, `gateapi.py` and `promisemap.py` are not edited. `skeleton/` never imports from `apps/`.
- Do not run `git commit` in the real repository while doing these tasks. No test and no Kiro session names the sample B repository or starts the real `kiro-cli`.
- Property numbers refer to the 20 properties in `design.md`.
- Every task is required. The checkbox form of every task is `- [ ] N.M Title`.

Driver-only steps (the `/usage` flag check and the acceptance run) are not coding tasks and are not run by a Kiro session or by the test suite. Each such task says **Driver runs this**.

## Tasks

### 1. Pure rules, claim and launch helpers, and Engine edits

- [ ] 1.1 Add the Test_Path_Rule and the Source_Rule
  - Create the package `skeleton/redrabbit/planter/` with an `__init__.py` that holds a docstring only and imports nothing.
  - Create `planter/rules.py` with `TEST_PATH_RULE_VERSION`, `SOURCE_RULE_VERSION`, `is_test_path`, `is_source_path` and `rule_text`, as designed. `is_test_path` reads `\` as `/`, ignores case, drops empty components, treats a trailing `/` as a directory, and applies the patterns of Requirements 5.2 to 5.4 plus the added names of design decision Q2 (`fixtures`, `testdata`, `test_data`, `snapshots`, `__snapshots__`, `.feature`, `.snap`). `is_source_path` applies the rule of Requirement 8.2 plus `.rr-witness` and `.red-rabbit-scratch`.
  - Write `skeleton/tests/test_plant_rules.py`: one true and one false example per pattern; a test that pins every pattern of Requirements 5.2 to 5.4 so no later edit can remove one; the two real layouts of the design (sample B shaped and the `src/blog` layout) giving the stated deleted and kept sets; `testing_utils.py` and `latest.py` are not test paths; `rule_text()` holds both version texts.
  - **Property 6: The test-path rule is pure, case-blind and slash-blind, and sources are never tests.** Draw paths from a component alphabet that includes the listed names, mixed case, `\`, doubled and trailing separators, and assert the invariances, the listed positives, and that `is_source_path` implies not `is_test_path`. Use 100 examples.
  - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 8.1, 8.2, 12.2, 16.7_

- [ ] 1.2 Add the Diff_Check
  - Create `planter/diffcheck.py` with `DiffCheck` and `check_diff` as designed: the six ordered steps, the first fault wins, the function is pure and never raises. A refusal names the construct (create, delete, rename, copy, mode change, binary, symbolic link, submodule, `/dev/null`, quoted or unusual path, malformed hunk, `not narrow`) or the path, and says `test file` when the path is a test path.
  - Write `skeleton/tests/test_plant_diffcheck.py`: **`test_diff_touching_a_test_file_is_refused`** (the refusal names the path); one accepted narrow diff; one refusal example per construct of Requirement 8.6; a path with a space, a non-ASCII character and a trailing `\r` in a header; 3 files and 13 changed lines refused as `not narrow` and 2 files with 12 lines accepted; hunk counts that do not match; a text that does not end with a line feed; a spec, `.kiro/`, a configuration, a packaging and a CI path each refused with the path named.
  - **Property 2: The diff check never accepts a path outside the source rule.** Build diffs from generated paths in all seven header kinds and assert the accept-only-when-every-path-passes rule and that swapping one path of an accepted diff for a failing path makes it refused.
  - **Property 3: An accepted diff is narrow and plain.** Build diffs with generated hunks, file counts, line counts and forbidden constructs and assert the accepted shape and the named refusal reasons. Use 100 examples for both.
  - _Requirements: 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 8.10, 16.4, 16.7_

- [ ] 1.3 Add the claim parser, the quote check, Rabbit_Ids and the launch-failure classifier
  - Create `planter/claims.py` with `BUG_SHAPES` (the 16 names in Glossary order), `Claim`, `Candidate`, `rabbit_id`, `sanitize_promise_id`, `parse_claims`, `discover_candidates` and `check_quote`, as designed. `parse_claims` is total and never raises. `discover_candidates` takes the scratch files read by exact name, orders candidates by numeric suffix, caps the files read at 30, refuses a candidate with no claim and each candidate over `--per-promise` with `over the per-promise cap`, and returns the ignored names. `check_quote` returns the reason `quote not found in the criterion` for a missing substring.
  - Create `skeleton/redrabbit/launchfail.py` with `launch_failure(exit_code, stdout, stderr)`, with the same rules as the Guard Drill classifier (it imports only `re`). Do not edit `apps/guarddrill`.
  - Write `skeleton/tests/test_plant_claims.py`: **`test_quote_not_in_criterion_is_refused`**; the claim file faults of Requirement 9.9 (missing file, not UTF-8, not JSON, no `claims` list, missing field, wrong type, unknown shape, `other` without a reason, a duplicate `diff`); the cap; the ignored names; the candidate with no claim; `rabbit_id` examples and the `ValueError` outside position and rank 1 to 999.
  - Write `skeleton/tests/test_plant_launchfail.py`: agent not found, login error, unknown option, no stdout, a zero exit with an `Error:` line on stderr, and a session with model text that is not a failure; the quoted line is at most 300 characters and ends with the exit code.
  - **Property 7: A rabbit's quote is a substring of its criterion** (the `check_quote` half), **Property 10: Rabbit_Ids match the pattern and do not collide**, **Property 11: The claim parser is total and fails closed** and **Property 16: A launch failure is never read as a model decision** (the `launch_failure` half). Use 100 examples. The session half of Property 16 is in task 2.3 and the record half in task 5.3.
  - _Requirements: 4.3, 4.4, 9.8, 9.9, 9.10, 9.11, 9.12, 9.13, 11.2, 11.3, 16.4, 16.7_

- [ ] 1.4 Add the public aliases and the byte-exact writer (Engine edits)
  - In `drill.py` add `live_worktree = _live_worktree` and keep the underscore name. In `procguard.py` rename `_exclusive_run` to `exclusive_run`, keep the old name as an alias and add it to `__all__`. In `outfiles.py` add `write_bytes_file(path, data)` (same temp file and `os.replace` pattern) and make `write_text_file` keep its carriage-return check and then call it.
  - Add tests to the existing test files of those modules: `drill.live_worktree is drill._live_worktree`; `procguard.exclusive_run` is the old context manager and holds the Turn; `write_bytes_file` writes exact bytes and leaves no temp file; `write_text_file` still refuses a carriage return.
  - A test pins that the private names the planter will import still exist (`gate._import_roots`, `gate.SeededPytestGate._read_junit`, `worktree._remove_tree`, `drillcmd._print_console`, `agents._closing`), so a rename fails loudly.
  - _Requirements: 3.3, 3.5, 11.3, 11.4, 12.1_

- [ ] 1.5 Add the launched flag and the read-root check (Engine edits)
  - In `agents.py` add `AgentRun.launched: bool = False`, set to true on every return after the agent process started, and add `guarded_run(..., read_root=None)` that passes it to `kirohook.write`. In `kirohook.py` let `build_command` and `write` take `read_root=None` and build the flag pairs so each flag is literal by construction, with `--read-root <path>` after `--write-root`. In `_guard.py` accept `--read-root` and, in the live branch, refuse (exit 2) a `read_file` whose real path is outside it, a missing path, and a relative path with no absolute `cwd`. With no `--read-root` nothing changes.
  - Add tests to the existing test files: `AgentRun.launched` for a normal run, a timeout, no heartbeat and a refused preflight; `build_command` output is byte-identical for existing callers and holds the literal flag with a read root; `kiro_main` with `--read-root` (inside gives 0, outside gives 2, relative path with `cwd`, no path gives 2, no flag is unchanged).
  - _Requirements: 4.1, 4.2, 4.10, 5.10, 5.11_

- [ ] 1.6 Add `not_tested` to the Drill_Record
  - In `records.py` add `DrillRecord.not_tested: dict[str, str]` (default empty). `drill_record_to_dict` writes the key only when the mapping is non-empty. `drill_record_from_dict` reads `d.get("not_tested", {})` and raises `ValueError` unless it is an object with string keys and values. Old records load with an empty mapping.
  - Create `skeleton/tests/test_plant_mapview.py` with the record half: a record with no `not_tested` serialises to the same bytes as before; a dict without the key loads with `{}`; a non-object or a non-string value raises `ValueError`. The existing golden map tests (`test_slice_golden.py`) pass unchanged.
  - **Property 14: The Drill_Record round-trips with `not_tested`.** Extend the existing drill-record strategy with an optional `not_tested` mapping and assert the round trip and the omitted-key case. Use 100 examples.
  - _Requirements: 15.4, 15.5, 16.7, 16.8_

- [ ] 1.7 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 2. Stripped worktree, prompts, sessions and the witness stage

- [ ] 2.1 Strip test paths from a worktree
  - Create `planter/strip.py` with `StripReport`, `StripError`, `find_test_paths` and `strip_tree`, as designed. The walk skips the top-level `.git` entry and never follows links. A folder that `is_test_path` calls a test is removed as a unit through `worktree._remove_tree`, a file or link is unlinked after clearing a read-only bit, and a second walk raises `StripError` naming the first survivor.
  - Write `skeleton/tests/test_plant_strip.py`: **`test_sample_b_layout_loses_tests_and_old_witnesses`** on a repository that holds the six sample B shaped paths (the three files of `tests/` and the paths under `.kiro/red-rabbit/witnesses/` and `.kiro/red-rabbit/v2/`), with the sources, the spec folder, `.kiro/agents/` and `.gitignore` kept; the report lists each deleted file; a survivor raises `StripError`; links are not followed; read-only files are deleted.
  - **Property 5: A witness writer's worktree holds no test path.** Generate file trees (any depth, test directories, test file names, `.kiro/red-rabbit/` content, links, read-only files). At 100 examples assert on a plain folder that after the strip no path is a test path, every other path outside a deleted folder is still present and the report lists each deleted file. At 10 examples repeat it on a Stripped_Worktree of a real repository built from the tree, with the scratch folder created after the deletion.
  - _Requirements: 5.6, 5.7, 5.8, 5.9, 5.10, 5.11, 16.4, 16.5, 16.7_

- [ ] 2.2 Add the agent specs and the prompts
  - Create `planter/agentspecs.py` with `SCRATCH_DIR`, `witness_spec` (name `red-rabbit-witness`) and `planter_spec` (`dataclasses.replace(agents.PLANTER(SCRATCH_DIR), prompt=...)`). Both configs hold the tools `read` and `write`, the trusted tool `read_file`, one allow-only `fs_write` rule on the scratch folder, the shell deny rule and `shell`, `web`, `subagent` in `excludedTools`.
  - Create `planter/prompts.py` with `witness_prompt`, `planter_prompt`, `control_prompt` (modes `loud` and `clean`) and `STATIC_PLANTER_PROMPT`. Each prompt starts with `Promise id: <id>`, holds the verbatim Promise text and the Spec_Folder, ends with the closing instruction built from `agents._closing(name)`, names no test file and no other promise. The planter prompt lists the 16 shape names, asks for narrow candidates, `candidate-<k>.diff` files and a `claims.json`, and holds no witness text. Tune the static wording until the corpus test passes.
  - Write `skeleton/tests/test_plant_prompts.py`: **`test_agent_configs_are_read_and_scratch_write_only`** (load both configs; run `permissionrule.evaluate_rules` for a write inside the scratch folder, a write outside it and `execute_pwsh`); the corpus test: no 5 consecutive words (lower-cased, punctuation stripped) of the static planter prompt occur in any criterion of any `requirements.md` under `.kiro/specs/` or in any description of `apps/line/acceptance-sample-b/rabbits.json`; the loud and clean control prompts name no example from a spec.
  - **Property 20: Prompts carry the promise and never the tests.** Generate promises (any id, multi-line text) and spec folders and assert the content rules and that the witness prompt of one promise never holds the text of another. Use 100 examples.
  - _Requirements: 4.6, 4.7, 4.9, 6.2, 6.3, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 13.3, 16.5, 16.7, 16.9_

- [ ] 2.3 Add the Kiro session runner and the stand-ins
  - Create `skeleton/tests/_plant_standins.py` (the script `PLANT_STANDIN` that plays `kiro-cli`, configured by `RR_PLANT_SCRIPT` and `RR_STANDIN_LOG`, with every mode of the design table and the scripted `/usage` answers) and `skeleton/tests/_plant_world.py` (repository builders, the `no_real_kiro` fixture and the stand-in command prefix as `[sys.executable, <path with a space>]`).
  - Create `planter/session.py` with `SessionOutcome` and `run_session`, as designed: a worktree through `drill.live_worktree`, `strip_tree`, the scratch folder created after the deletion, `git status` before and after (ignoring the scratch folder, the agent config and the hook file), `procguard.exclusive_run` around `agents.guarded_run(..., 600, read_root=<worktree>)`, `launchfail.launch_failure` quoted in front of the engine reason, files read by exact name with `os.lstat` and a size cap, and `handle.removal_error` passed on. A session refused before the launch is not counted and a launched session that failed or timed out is counted.
  - Write `skeleton/tests/test_plant_session.py`: **`test_witness_worktree_holds_no_test_path`** (the stand-in logs a walk of its `cwd`; no path is a test path and the sample B shaped paths are among the deleted); **`test_every_launch_has_v3_after_chat`**; **`test_failed_launch_quotes_the_error_line`** (exit code and line, counted as started, promise `no witness`); the modes `no-agent-line`, `no-hook`, `launch-fail`, `timeout` (with a shortened limit, process tree stopped, reason `timed out after 3s`), `write-outside` (DID_NOT_RUN naming the path, output unused) and `read-outside` (hook exit code 2 recorded); a missing executable is DID_NOT_RUN and not counted; the Turn is released before the next session; the worktree and the live entry are gone afterwards.
  - **Property 16: A launch failure is never read as a model decision** (the session half): for generated exit codes and outputs of the stand-in, a failed launch gives DID_NOT_RUN with none of the output used. Use `max_examples=10, deadline=None`.
  - _Requirements: 3.3, 3.4, 3.5, 4.1, 4.2, 4.3, 4.4, 4.5, 4.7, 4.8, 4.10, 5.6, 5.7, 5.11, 16.1, 16.2, 16.3, 16.5, 16.10_

- [ ] 2.4 Add the witness runner and the validity judge
  - Create `planter/witnessrun.py` with `WitnessRun`, `run_witnesses` and `run_witnesses_together`: the file sits in `<worktree>/.rr-witness/` next to an empty `pytest.ini`, pytest runs with `-c`, `--rootdir` and `--confcutdir` pinned to that folder, the hardened environment of `build_gate_env`, `pin_cwd`, the import roots of `gate._import_roots`, `run_contained`, and the junit file read with `SeededPytestGate._read_junit`. `skipped` counts `<skipped>` elements and `deselected` is read from the summary line.
  - Create `planter/witness.py` with `check_witness_source`, `judge_validity` and `judge_combined`, as designed.
  - Write `skeleton/tests/test_plant_witness.py` on a tiny real repository: a stable witness runs green; a failing, a skipping, an expected-failure, a deselected, a collection-error and a timing-out witness each give the stated outcome; the project's own `conftest.py` and `pytest.ini` do not apply; `check_witness_source` cases (not UTF-8, over 65,536 bytes, syntax error, no test function or class); `judge_combined` names the failing positions.
  - **Property 18: A witness is valid only when it is stable on the base commit.** Generate run sequences and byte strings and assert the validity and source rules. Use 100 examples for the pure judges.
  - _Requirements: 3.6, 6.4, 6.5, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 16.7_

- [ ] 2.5 Add the witness stage and the combined check to the pipeline
  - Create `planter/pipeline.py` with `RunContext`, `Limits`, `stage_witness` and `stage_combined`. For each Selected_Promise, `stage_witness` runs one Witness_Agent session, reads `witness.py`, applies `check_witness_source`, keeps the file in the Scratch_Store as `test_w<Promise_Position>.py` (never in a worktree that a session uses), and runs the three validity runs each in its own fresh live-listed worktree. `stage_combined` runs all valid witnesses together once on the base commit, drops the failing witnesses with the reason `fails on the base commit together with the other witnesses`, runs the rest once more, and on a second red run sets the stop reason so no planter session starts.
  - Write the first tests in `skeleton/tests/test_plant_pipeline.py` with the stand-ins: **`test_witness_failing_on_base_is_not_tested`** (state NOT TESTED, code `witness invalid`, the reason quotes the failing test id, no planter session ran for that promise); `witness-valid`, `witness-flaky`, `witness-skip`, `witness-unparsable`, `witness-empty-file` and `no-file` (`no witness`); a combined run that is red once and the second run green; a combined run red twice stops the run; the Scratch_Store never sits inside a session worktree.
  - _Requirements: 3.3, 4.4, 6.1, 6.4, 6.5, 6.6, 6.7, 6.8, 7.1, 7.5, 7.6, 7.7, 16.2, 16.4_

- [ ] 2.6 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 3. The planter stage and the proofs

- [ ] 3.1 Add the proof
  - Create `planter/proof.py` with `OtherOutcome`, `ProofInputs`, `ProofVerdict`, `judge_proof` (pure) and `run_proof`. `judge_proof` applies the order of the design: did-not-run, patch applies, own witness (exit code 1 with at least one executed and one failed test), isolation, base green. `run_proof` opens `drill.live_worktree` with the diff text, fills `ledger.plant_errors` on a `PatchApplyError`, adds the id to `ledger.planted_ids` on success, places all valid witnesses in `.rr-witness/`, runs the own witness first and stops when it does not fail, then runs every other witness in one pytest run each. A `ContainError` or a timeout is `did_not_run`.
  - Write `skeleton/tests/test_plant_proof.py`: `judge_proof` for each verdict (rabbit, refused for no apply, refused `bug is not real` for exit codes 0, 2, 3, 4, 5 and timeout, collateral with the tripped witnesses and test ids, did not run); `run_proof` on a tiny repository for a real bug, a patch that does not apply (the candidate stays in `plant_errors`), a change that no witness notices, and a change that trips another witness.
  - **Property 1: Every rabbit is fully proven, and nothing else is written as one** (the decision half): over generated outcome matrices, `judge_proof` gives kind `rabbit` only when all four checks pass and a refused, collateral or did-not-run candidate never gets that kind. Use 100 examples. The writer half is in task 4.3 and the end-to-end half in task 5.3.
  - _Requirements: 3.3, 3.6, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.10, 10.11, 16.7_

- [ ] 3.2 Add the planter stage to the pipeline
  - In `planter/pipeline.py` add `stage_planter`. For each Selected_Promise that has a valid witness it runs one Planter_Agent session, reads `claims.json` and the candidate files, calls `discover_candidates`, `check_quote` and `check_diff` (before any worktree exists for the candidate), then `run_proof` for each candidate that passed. It records every refusal with its stage and reason, keeps the refused and collateral diffs for the Rejected_Folder, collects the facts that `promise_state` needs, and runs the proof in the same run as the session.
  - Add the stand-in modes `diff-narrow-valid`, `diff-own-witness-passes`, `diff-collateral`, `diff-touches-test`, `diff-touches-kiro`, `diff-touches-config`, `diff-creates-file`, `claim-bad-quote`, `claim-unknown-shape`, `claim-other-no-reason` and `claim-too-many` to `_plant_standins.py`.
  - Add to `test_plant_pipeline.py`: **`test_diff_touches_test_is_refused_and_kept_in_rejected`** (no worktree was created for it); **`test_candidate_tripping_another_witness_is_collateral`** (the record lists the tripped witness and test ids, the diff is in the rejected list and not in the manifest list, and `all rabbits collateral` when it was the only candidate); a bad quote refused with `quote not found in the criterion`; `.kiro/` and configuration paths refused with the path named; a created file refused; `bug is not real`; the cap; a planter session that did not run gives `did not run`; a promise with no candidate left gives `no rabbit bred`; the planter worktree holds no witness and no test path.
  - _Requirements: 8.10, 9.1, 9.8, 9.9, 9.10, 9.11, 9.12, 9.13, 9.14, 10.1, 10.8, 10.9, 10.10, 10.11, 10.12, 16.2, 16.4_

- [ ] 3.3 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 4. Record, output, controls, usage and the map

- [ ] 4.1 Add the promise states and the Planter_Record
  - Create `planter/states.py` with `PromiseFacts` and `promise_state` (pure and total, with the precedence of the design) and `planter/plantrecord.py` with the dataclasses of the "Data Models" section, `REASON_CODES`, `record_to_dict`, a strict `record_from_dict` whose `ValueError` names the field, `dumps`, `loads` and `load_not_tested`. The module imports nothing from the other planter modules. `load_not_tested` returns `{}` when `planter-record.json` is absent and raises `InputError` naming the file when it is unreadable or not a version 1 record.
  - Write `skeleton/tests/test_plant_states.py` and `skeleton/tests/test_plant_record.py`: each state and reason code, the precedence between `no witness`, `witness invalid`, `did not run`, `all rabbits collateral` and `no rabbit bred`; `not selected`; a promise is never `valid rabbits` with an empty list; the record holds the fields of Requirements 12.2 to 12.11, byte-exact LF and no BOM; an invalid file raises with the file named; `load_not_tested` returns `<code>: <reason>`.
  - **Property 4: Every promise appears exactly once with a state and a reason** (build the record from generated promise counts, selections and stage outcomes) and **Property 13: The Planter_Record round-trips** (generated records, and generated non-records that raise `ValueError`). Use 100 examples. The end-to-end half of Property 4 is in task 5.3.
  - _Requirements: 3.9, 10.8, 10.9, 10.11, 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7, 12.8, 12.9, 12.10, 12.11, 12.12, 12.13, 12.14, 14.1, 15.6, 15.7, 16.7, 16.8_

- [ ] 4.2 Build the Headcount_Record
  - Create `planter/headcountrec.py` with `build_headcount_record` following the table in "Data Models": one `CodeRabbit` for every candidate or control for which a worktree was created and a patch tried, `planted_count` from the ledger, `plant_errors` and `skipped_rabbit_ids` for patches that applied nowhere, every worktree path, the two clean-control arms as baseline answers, and the snapshots taken before the first worktree. The record goes through `drill_record_from_dict(drill_record_to_dict(r))` before `run_headcount`.
  - Add to `skeleton/tests/test_plant_properties.py` (create it here): a real-repository example where one patch applies and one does not and `run_headcount` passes with no worktree left and an empty live list; a candidate refused before a worktree exists is not listed.
  - **Property 12: The headcount counts back.** Generate mixes of candidates and controls whose patches apply or fail in any number of worktrees and assert the counting identity, that every skipped id is in `plant_errors`, and, on real temporary repositories, that `run_headcount` passes. Use `max_examples=10, deadline=None`.
  - _Requirements: 3.3, 3.7, 3.8, 3.9, 3.10_

- [ ] 4.3 Write the Out_Folder
  - Create `planter/output.py` with `write_out_folder`, `write_record_only`, `write_diff` and `manifest_text`. The write order is every `<Rabbit_Id>.diff`, then `witnesses/` (valid witnesses as `test_w<Promise_Position>.py` and failed files under `witnesses/invalid/`), `rejected/`, `controls/`, then `planter-record.json`, then `rabbits.json` last. Diffs, witnesses and rejected files go through `outfiles.write_bytes_file`, the two JSON files through `outfiles.write_text_file`. The Out_Folder is created at the first write. A run with no rabbit writes `{"rabbits": []}`. Entries are ordered by Promise_Position then candidate rank, with `description` as `<bug_shape>: <situation>` cut at 300 characters.
  - Write `skeleton/tests/test_plant_output.py`: **`test_written_folder_loads_with_manifest_load_rabbits`** after a full stand-in result (a scan asserts `manifest.py` is untouched); **`test_crlf_diff_is_written_byte_for_byte`**; the folder layout; no rejected, collateral or control diff in the top level; `rabbits.json` is last (a crash before it leaves the drill refusing the folder); the empty case; description cut and single-line.
  - **Property 8: The written manifest loads with the slice loader unchanged** (use `max_examples=10, deadline=None` because `load_rabbits` runs `git patch-id`), **Property 9: A diff is written byte for byte** (100 examples) and **Property 1: Every rabbit is fully proven, and nothing else is written as one** (the writer half: generated outcomes and controls never put a refused, collateral, did-not-run or control entry into `rabbits.json` or the top level; 100 examples).
  - _Requirements: 6.7, 8.10, 10.7, 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 12.1, 12.6, 13.8, 16.4, 16.5, 16.7_

- [ ] 4.4 Add the controls
  - Create `planter/controls.py` with `ControlResult`, `judge_loud`, `judge_clean` (both pure) and `run_controls`, and add `stage_controls` to `planter/pipeline.py`. The control promise is the first Selected_Promise in position order that has a valid witness. A loud control is valid when the diff passes `check_diff`, the patch applies and the own witness fails (no isolation). A clean control is valid when the diff passes `check_diff`, changes at least one line, every valid witness is green and both the `examples` and `full` arms of `gate.PYTEST_GATES` answer ESCAPED through `drill.run_gate_with_baseline`; a red baseline makes it invalid with that reason. Each valid control is written to `controls/` as a second Rabbit_Folder with the ids `ctl-loud-1` and `ctl-clean-1` and the descriptions `control loud: <text>` and `control clean: <text>`; each invalid control goes to `rejected/` with its reason.
  - Add the stand-in modes for a loud and a clean control. Write `skeleton/tests/test_plant_controls.py`: **`test_controls_are_in_their_own_folder_only`** (absent from the top-level `rabbits.json`); no session and no `controls/` without `--controls`; `controls/` loads with `manifest.load_rabbits`; the pure judges for each outcome; a clean control that a gate blocks is invalid; the record entry holds `kind`, mode, expected verdict, proof results and path; two control sessions are counted when `--controls` is set.
  - _Requirements: 3.3, 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 13.7, 13.8, 13.9, 16.5_

- [ ] 4.5 Add the Credit_Reading
  - Create `planter/usage.py` with `USAGE_ARGS` (`chat`, `--no-interactive`, `--agent-engine=v2`, `/usage`), `USAGE_TIMEOUT`, `CreditReading`, `parse_credits`, `read_usage` and `credits_used`. `read_usage` runs under the same containment as a session: `containment.verify`, a live entry that names an empty temp folder, the Turn through `run_contained`, the environment of `build_gate_env`, the empty temp folder as working directory, a 60 second timeout, and `launch_failure` on the result. Any failure gives a reading with a reason and never stops the run.
  - Write `skeleton/tests/test_plant_usage.py` with the stand-in: a report line gives the figure; prose gives a `null` figure with the text kept (cut at 500 characters); a launch failure, a timeout and a `ContainError` give a `null` reading with a reason; the live entry is gone afterwards; `credits_used` is `None` for a negative difference or a missing figure.
  - **Property 17: Credit figures parse, and a reading never stops the run.** Generate used and total amounts with thousands commas and ANSI colour around the line, arbitrary text without the shape, and pairs of readings. Use 100 examples.
  - _Requirements: 3.6, 14.2, 14.3, 14.4, 14.5, 16.7_

- [ ] 4.6 Show NOT TESTED in the promise map and read the planter record in the drill
  - In `mapview.py` give a promise that has no rabbit and is in `record.not_tested` the cell `CellView("NOT TESTED", 0, 0, 0, (), note=<reason>)` in every gate column and `RowView.not_tested`; both new fields default to `""`. In `maptext.py` add the line `not tested: <reason>` under such a row, cleaned of control characters and cut with `...` so no line is longer than 100 characters. In `maphtml.py` render a cell with a note as a `details` element with the reason passed through `esc`. A cell without a note renders as before.
  - In `drillcmd.py` make `prepare` call `plantrecord.load_not_tested` after `load_rabbits` (an `InputError` gives exit code 2 naming the file), carry the mapping in `DrillPlan.not_tested`, store it in `assemble_record`, and make `execute` print the one controls notice line when any rabbit id starts with `ctl-` (the mixed-ids wording when only some do).
  - Extend `test_plant_mapview.py`: a `planter-record.json` next to `rabbits.json` gives NOT TESTED rows in the drill; an invalid file gives exit code 2; no file gives the old behaviour; a promise with a rabbit ignores its `not_tested` entry; the controls notice for `ctl-` ids; the golden files of `test_slice_golden.py` are byte-identical.
  - **Property 15: NOT TESTED is additive in the promise map.** Generate records and mappings and assert the NOT TESTED cells and reason line, the 100 character limit, and the byte-identical rendering for records with no applicable entry. Use 100 examples.
  - _Requirements: 13.10, 15.1, 15.2, 15.3, 15.4, 15.6, 15.7, 16.7_

- [ ] 4.7 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 5. Command wiring and offline end-to-end tests

- [ ] 5.1 Add the plant command and register it
  - Create `planter/cli.py` with `DEFAULT_KIRO_CLI`, `CREDITS_LINE` (the exact text of Requirement 2.1), `add_subparsers`, `prepare`, `plan_text`, `promise_table` and `run_plant`. Arguments: `--repo`, `--spec`, `--out` (required), `--confirm-credits` and `--controls` (flags), `--per-promise` (read as text, 1 to 10, default 3), `--promise` (repeatable) and `--kiro-cli` (`nargs="*"`, so an empty list gets the planter's own message that names `--kiro-cli`). Run the checks in the order of Requirement 2.7: the Requirement 1 checks with the Drill_Command's resolvers and messages, the Out_Folder checks (non-empty, not a folder, or inside the Repo after `os.path.realpath`), the credits gate, then containment inside `pipeline.run`. Exit codes: 0, 1 and 2 as designed.
  - In `replay.py` make `main` import `planter.cli` inside the function, register `plant` and dispatch it, so `python -m redrabbit --help` lists `plant` next to `replay`, `drill` and `render`.
  - Write `skeleton/tests/test_plant_cli.py`: **`test_missing_confirm_credits_starts_nothing`** (stand-in log empty, `git worktree list` unchanged, Out_Folder absent, the fixed line printed, exit 2); the plan text (Requirement 2.2 and 2.3 content); the check order with two faults; `--promise` repeated and unknown (the message lists the existing ids); the Out_Folder inside the Repo through a symbolic link (skipped only when the OS refuses `os.symlink`); a non-empty Out_Folder; the default prefix and a multi-argument `--kiro-cli`; `--help` lists `plant`; the promise table lines.
  - **Property 19: Input checks accept exactly the allowed values.** Generate texts, promise counts, controls settings and `--kiro-cli` lists. Use 100 examples.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 15.8, 16.5, 16.7_

- [ ] 5.2 Add the run, the finalisation and the failure paths
  - In `planter/pipeline.py` add `run(plan, limits)` as designed: `containment.verify`, `snapshot_remotes`, `snapshot_sha256`, the first usage reading, `stage_witness` for every selected promise, `stage_combined`, `stage_planter`, `stage_controls` when `--controls` is set, the second usage reading when any session started, and, in a `finally`, `drillcmd.cleanup_captured` with every worktree path attempted, `build_headcount_record`, `run_headcount`, assembly of the Planter_Record and the writes. A removal failure sets the stop reason so no further session starts. On a removal failure, a `HeadcountError`, a double red base commit or a `ContainmentError`, write the record only (`write_record_only`), print each error and the record path, and exit 1 as the design table says. An unexpected exception cleans up, writes the record with `run.status` `crashed` when possible and re-raises `KeyboardInterrupt` and `SystemExit`. Write no file into the Repo and change no git configuration. Remove the Scratch_Store at the end.
  - Add the final printout: the promise table and the final line naming the Out_Folder, the Rabbit count and the session count; for a run with no Rabbit, the notice that the drill cannot run on this folder, with exit code 0.
  - Add tests to `test_plant_pipeline.py` and `test_plant_cli.py`: a `ContainmentError` exits 1 with no session and no pytest; a forced removal failure writes the record only and exits 1; a forced `HeadcountError` writes the record only and exits 1; the double red base commit stops the run, marks the remaining promises `witness invalid` and exits 1; a run with no Rabbit writes `{"rabbits": []}` and exits 0; the repository files and refs are unchanged after a run; the session count in the record counts launched sessions only and a stopped run holds the session count 0 and the first reading only.
  - _Requirements: 2.4, 2.8, 3.1, 3.2, 3.7, 3.8, 3.9, 3.10, 3.11, 3.12, 7.6, 11.7, 12.11, 14.1, 14.2, 14.5_

- [ ] 5.3 Add the end-to-end offline tests
  - Add to `skeleton/tests/test_plant_pipeline.py` and `skeleton/tests/test_plant_properties.py` full runs of `python -m redrabbit plant` (through `replay.main`) on a small real repository with scripted stand-ins, with a mix of modes per promise. Assert the exit codes, the folder layout, the loading of the written folder by `manifest.load_rabbits`, a drill of the folder with the stand-in reviewer absent from the plant run, the promise table, and that no process of the stand-in is left running.
  - **Property 1: Every rabbit is fully proven, and nothing else is written as one** (end to end: every entry of `rabbits.json` names a rabbit whose four proof checks are `pass` in the Planter_Record, and no collateral, refused, unjudged or control entry is there), **Property 4: Every promise appears exactly once with a state and a reason** (end to end over scenarios chosen per promise from the stand-in modes, including `--promise` selections), **Property 12: The headcount counts back** (end to end: `run_headcount` passes, no worktree is left and the live list is empty) and **Property 16: A launch failure is never read as a model decision** (end to end: a launch failure gives `no witness` or `did not run`, never `witness invalid` or `no rabbit bred`). Use `max_examples=10, deadline=None`.
  - Add a test that every launch in the stand-in log has `--v3` right after `chat` and that no launch has `--trust-all-tools` or `-a`.
  - _Requirements: 4.1, 4.2, 4.4, 10.7, 10.12, 11.5, 11.6, 11.7, 11.8, 12.13, 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 16.10_

- [ ] 5.4 Add the separation test, the scan, the READMEs and the exports
  - Write `skeleton/tests/test_plant_separation.py`: a scan of every test file for the literal `red-rabbit-sample-b` and for a `plant` call whose `--kiro-cli` value is not a stand-in (either one fails the test); a source scan of `skeleton/redrabbit/planter/` and the new test files for `open(` without `encoding=`, `shell=True`, `--trust-all-tools`, an import from `apps`, and a Hypothesis test that calls git or pytest without `max_examples=10`; a scan that `manifest.py`, `gate.py`, `parser.py`, `worktree.py` and `headcount.py` are not edited by the planter (by reference to the design's unchanged list, with no `git diff` call).
  - Write `skeleton/redrabbit/planter/README.md`: what `plant` does, the command line, the confirm-credits rule, the output folder layout, the isolation limits (the `isolation_notes` text), the limits named in the design's Error Handling section, and the controls paragraph (a control is drilled with `python -m redrabbit drill --rabbits <Out_Folder>/controls ...`, a loud row should read `caught` in every gate column, a clean row should read `escaped` in every gate column, and the markers are the folder, the `ctl-` id prefix and the `control ` description prefix). Update `skeleton/README.md` with the plant command and the NOT TESTED state. Export the public planter names from `redrabbit/__init__.py` only where the existing exports follow that pattern.
  - Add a test that the planter README holds the controls paragraph.
  - _Requirements: 5.10, 13.10, 16.1, 16.3, 16.6, 16.9, 16.10, 17.1, 17.9_

- [ ] 5.5 Checkpoint - Ensure all tests pass
  - Run `python -m pytest skeleton/tests` with the `.venv` interpreter and fix any failure caused by this spec. Ensure all tests pass, ask the user if questions arise.

### 6. Acceptance tooling and the Driver steps

- [ ] 6.1 Build the acceptance folder and its check script
  - Create `apps/line/acceptance-planter-sample-b/` with: `README.md` (the two command lines of Requirement 17.2 with the plant Out_Folder `apps/line/acceptance-planter-sample-b/plant` and the drill Out_Folder `apps/line/acceptance-planter-sample-b/drill`, the manual `/usage` check, a table to fill with the date, the counts of Requirement 17.3 and the credits used, and the rule that a hole is claimed only for an escape with a `real bug` sign-off line and every other escape is listed as `unsigned` or with its result); `signoff.md` (a template with one line per escape of the form `<rabbit id>: real bug | equivalent mutant | wrong clause, <date>, <name>`, signed by Ridwan); and `check_acceptance.py` (a plain script whose name does not match `test_*.py`).
  - `check_acceptance.py` holds the pure function `findings(planter_record, drill_record, requirements_text)` and a `main` that reads the two output folders and the Requirements_File. It reports: at least 6 rabbits; at least 2 rabbits with ESCAPED from the `examples` gate; at least 1 rabbit with ESCAPED from the `full` gate; every Clause_Quote a substring of the Promise text of its promise; the paths under `.kiro/red-rabbit/` among the deleted paths of the witness worktrees; the plant and drill exit codes given as arguments; each escape with no sign-off line as `unsigned`.
  - Write `apps/line/tests/test_check_acceptance.py` with canned records only: a passing set, and one failing set for each finding. The tests run no `kiro-cli` and open no real output folder.
  - Edit `apps/line/README.md` to name `plant` and the acceptance folder. Do not create the `plant/` or `drill/` output folders and do not run either command.
  - _Requirements: 17.3, 17.4, 17.5, 17.6, 17.7, 17.8, 17.9_

- [ ] 6.2 Check the `/usage` command by hand (Driver runs this)
  - **Driver runs this**, once, in a terminal and before the acceptance run. No Kiro session and no test runs it. Run `kiro-cli chat --no-interactive --agent-engine=v2 /usage` and confirm that it prints a `Credits (<used> of <total> ...)` line that `usage.parse_credits` reads and that it does not spend a model turn.
  - Record the kiro-cli version, the date and the shown text in the acceptance folder README. If the flag is refused or the text holds no figure, record that, change the one constant `USAGE_ARGS` in `planter/usage.py` (or accept a `null` credit reading and say so in the README), and run `python -m pytest skeleton/tests/test_plant_usage.py` again before the acceptance run.
  - _Requirements: 14.2, 14.3, 17.1_

- [ ] 6.3 Acceptance run on sample B, the hole gate (Driver runs this)
  - **Driver runs this**, in a terminal, with the Red Rabbit `.venv` interpreter and containment installed in sample B. No Kiro session starts it and no test runs it. It starts the real `kiro-cli` and it costs credits. Run the `/usage` check of task 6.2 first and this run only after it. First run `python -m redrabbit plant --repo C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit-sample-b --spec .kiro/specs/retry-backoff --out C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit/apps/line/acceptance-planter-sample-b/plant --confirm-credits --controls`, then run `python -m redrabbit drill --repo C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit-sample-b --spec .kiro/specs/retry-backoff --rabbits C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit/apps/line/acceptance-planter-sample-b/plant --reviewer-agent .kiro/agents/rr-reviewer.json --out C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit/apps/line/acceptance-planter-sample-b/drill`. Optionally drill the `controls/` folder with a second command and record that a loud row reads `caught` and a clean row reads `escaped` in every gate column.
  - Pass only when: the plant command exits 0 and the drill command exits 0; the Planter_Record holds at least 6 valid rabbits; at least 2 of those rabbits have the answer ESCAPED from the `examples` gate (they got past the example tests); at least 1 of those rabbits has the answer ESCAPED from the `full` gate (it got past the full suite with the property tests); and every rabbit carries a Clause_Quote that is a substring of the Promise text of its promise in the sample B `requirements.md`. Also confirm that the paths under `.kiro/red-rabbit/` of sample B are among the deleted paths of the Witness_Agent worktrees. Run `python apps/line/acceptance-planter-sample-b/check_acceptance.py` and keep its printout.
  - Fill in the acceptance folder README with the command lines, the date, the counts of the pass condition and the credits used (from the Planter_Record), and keep both output folders in that folder. Read the Planter_Record for local paths before any commit.
  - **Separate step, not part of this task:** after this run, Ridwan reads each rabbit that escaped a gate (its diff, its Clause_Quote and the Promise text) and writes one line per escape in `signoff.md`: `real bug`, `equivalent mutant` or `wrong clause`, with the date and the name Ridwan. This task does not wait for the sign-off and does not perform it. The README claims a hole only for an escape with a `real bug` line and lists every other escape as `unsigned` or with its result.
  - _Requirements: 14.1, 14.2, 14.4, 17.1, 17.2, 17.3, 17.4, 17.5, 17.6, 17.7, 17.8, 17.9_

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.3", "1.4", "1.5", "1.6"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["1.7"] },
    { "id": 3, "tasks": ["2.1", "2.2", "2.4"] },
    { "id": 4, "tasks": ["2.3"] },
    { "id": 5, "tasks": ["2.5"] },
    { "id": 6, "tasks": ["2.6"] },
    { "id": 7, "tasks": ["3.1"] },
    { "id": 8, "tasks": ["3.2"] },
    { "id": 9, "tasks": ["3.3"] },
    { "id": 10, "tasks": ["4.1", "4.2", "4.5"] },
    { "id": 11, "tasks": ["4.3", "4.6"] },
    { "id": 12, "tasks": ["4.4"] },
    { "id": 13, "tasks": ["4.7"] },
    { "id": 14, "tasks": ["5.1"] },
    { "id": 15, "tasks": ["5.2"] },
    { "id": 16, "tasks": ["5.3"] },
    { "id": 17, "tasks": ["5.4"] },
    { "id": 18, "tasks": ["5.5"] },
    { "id": 19, "tasks": ["6.1"] },
    { "id": 20, "tasks": ["6.2"] },
    { "id": 21, "tasks": ["6.3"] }
  ]
}
```

## Notes

- Group headings (`### N. Title`) are not tasks. Every task is a `- [ ] N.M Title` item with requirement references, as in the `gates` and `guard-drill` plans. Every task is required: the other specs mark no test sub-task optional, so no task here carries a `*`.
- Each property test sits in the test file of the module it covers and names its property number and the requirements it validates. The properties that cross modules (1, 4, 12 and 16) have a pure or writer half in the module task and an end-to-end half in task 5.3. Task 4.2 creates `test_plant_properties.py` and task 5.3 extends it; no other task writes that file.
- Tasks that write to the same file sit in different waves: `pipeline.py` (2.5, 3.2, 4.4, 5.2), `test_plant_pipeline.py` (2.5, 3.2, 5.2, 5.3), `_plant_standins.py` (2.3, 3.2, 4.4, 4.5), `test_plant_mapview.py` (1.6, 4.6), `test_plant_cli.py` (5.1, 5.2) and `test_plant_properties.py` (4.2, 5.3).
- Every property of the design has a task: 1 (3.1, 4.3, 5.3), 2 and 3 (1.2), 4 (4.1, 5.3), 5 (2.1), 6 (1.1), 7, 10 and 11 (1.3), 8 and 9 (4.3), 12 (4.2, 5.3), 13 (4.1), 14 (1.6), 15 (4.6), 16 (1.3, 2.3, 5.3), 17 (4.5), 18 (2.4), 19 (5.1), 20 (2.2).
- The six example tests of Requirement 16.4 are in tasks 1.2 (a diff that touches a test file), 2.5 (a witness that fails on the base), 3.2 (a candidate that trips another witness), 1.3 (a quote not in the criterion), 4.3 (the written `rabbits.json` loads with `manifest.load_rabbits`) and 2.3 (the witness worktree holds no test file).
- The two Driver tasks (6.2 and 6.3) are in the last group, and the acceptance run (6.3) is the last task. The sign-off by Ridwan is a separate step named in 6.3 and is not a task of this plan.
- The one known duplication is the launch-failure classifier, copied into `skeleton/redrabbit/launchfail.py`. A follow-up, outside this plan, can turn the Guard Drill function into a re-export.
