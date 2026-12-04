# Implementation Plan: hardener

## Overview

Implementation language: Python 3.12 (the design uses Python). Standard library, `pytest` and `hypothesis==6.150.0` only. The existing `.venv` is used and nothing is installed.

All new code goes in `skeleton/redrabbit/hardener/`, with tests in `skeleton/tests/` (`test_harden_*.py`, `_harden_*.py`). The Engine-file change table of the design has exactly **two rows**: `skeleton/redrabbit/__main__.py` (registers `harden`, task 5.2) and `skeleton/redrabbit/gate.py` (the `isolation` hook of `SeededPytestGate` and the executed test ids in `detail`, task 1.8). `procguard.py` and `gateenv.py` stay unchanged. They get a row only if the AppContainer self-test shows a process escape from the Job Object snapshot (the conditional row of the design). If that happens the design table and `test_harden_scope.py` change first, and then the file. No task touches an Off_Limits file (the planter and wiring files listed in the design). The acceptance folder `apps/line/acceptance-hardener-cachetools/` and `apps/line/tests/test_check_acceptance_hardener.py` are the hardener's own paths.

Proof isolation (Requirement 22) adds these modules under `skeleton/redrabbit/hardener/`: `isolation.py` (task 1.5, 1.9), `proofarea.py` (1.6), `isolation_linux.py`, `isolation_windows.py` and `isolate_launcher.py` (1.7), plus the strip of every proof worktree in `forbidden.py` and `gateruns.py` (3.1, 3.3).

Design decision H14 (collection is the authority, bound by identity) adds `judge_plugin.py` (task 1.11), `importtime.py` (2.11) and `collection.py` (2.13), extends the `gate.py` row of the Engine-file change table (1.12), and adds the collect-only pass (3.14), the seal re-check and the per-id runs (3.15), the `BaseFacts.base_py` and `selected_test_ids` producers (3.16), the bypass regressions (3.17) and the record keys (4.12). Tasks 2.3, 2.6 and 2.10 were done under the first version of H5 (AST floor, AST test ids, junit ids for Requirement 11.7). Tasks 2.11, 2.13 and 2.14 replace those parts, and the done marks stay as the record of that work.

Rules for every task:

- Every `open()` and file write passes `encoding="utf-8"`. Subprocesses use argument lists, no `shell=True`, with `encoding="utf-8", errors="replace"`.
- Throwaway worktrees go under the system temp directory (`tempfile.mkdtemp()`), never inside the repository or under OneDrive.
- Any Hypothesis test that calls git, pytest or the real boundary uses `@settings(max_examples=10, deadline=None)`. Pure properties use 100 examples.
- No test starts `kiro-cli`. Stand-in scripts and a stand-in `FreshBreeder` play the agents.
- Each property test carries `# Feature: hardener, Property <n>: <title>`.
- The planter spec may not be merged when this plan runs. Pure modules, the capability refusal, the CLI faults, the strip and the whole proof-isolation suite (Requirements 19.11 and 19.12) must pass without it. Tests that start a Hardener_Session or the real bridge skip with the reason `planter capabilities not merged` until `caps.check() == []`, and for no other reason.
- Real-boundary tests (`test_harden_isolation_malicious.py`, the real-boundary end-to-end test, the platform tests) **fail**, with the reason, when `OsBoundary.probe()` reports the boundary unavailable. They are never skipped for that reason (Requirement 22.11). Only `StubBoundary` and `LeakyBoundary` (tests only) stand in for the boundary in flow tests.

## Tasks

### 1. Planter pin, pure foundations and the proof-isolation boundary

- [x] 1.1 Pin the planter stage signatures in `planterbridge.py` and define the `FreshBreeder` protocol
  - Create `skeleton/redrabbit/hardener/planterbridge.py` and `skeleton/redrabbit/hardener/fresh.py`. `fresh.py` holds the `FreshBreeder` protocol, `FreshRequest`, `FreshCandidate` (with `rabbit_id`, `applied`, `apply_error`, `accepted`), `FreshResult` (with `guard_refusals` and `guard_refusal_count`) and the checks that name an unavailable reason.
  - `planterbridge.py` is the only module that touches the planter's stage functions, `usage.read_usage`, `usage.credits_used`, `rules.is_test_path`, `claims.sanitize_promise_id` and `plantrecord.loads`. It imports them inside functions only. It also holds `read_usage(world)`, which returns `{text, figures, reason}` and never raises.
  - Planter merged case: read the merged `redrabbit.planter.pipeline` and pin the parameter list of `stage_witness`, `stage_combined` and `stage_planter` as module constants and as keyword-only wrapper signatures in `PlanterBreeder`. Pin the `usage` and `rules` names the same way. Record the merged planter commit in a module comment.
  - `PlanterBreeder.breed` gives every candidate whose patch was tried in a worktree (planted or rejected) the unique id `fresh-p<position>-<sanitized id>-r<k>` (appending `-<n>` until it is free of every Drill_Record id), with `applied` and `apply_error` read from the planter's ledger, and reads back the planter session's refusal lines (the first 5, each cut at 300 characters, and their number). It never gives the planter the Proposed_Diff or any hardener output.
  - DID_NOT_RUN wiring note for the not-merged case: write it in the module docstring (the README note is added by task 1.2's README text). When `redrabbit.planter` is absent, `caps.check()` reports the missing capabilities and a live run exits 1 with nothing started (Requirement 4.1). If the bridge is reached anyway, `PlanterBreeder` starts no planter session and returns `FreshResult` with the proof `did not run`, cause `unavailable` and the reason `planter not merged`. The hole is then NOT CLOSED with failing proof `fresh`, and the collateral proof still runs.
  - Unavailable reasons the bridge also covers: no planter record, no witnesses, base commit differs, witnesses red.
  - _Requirements: 4.9, 5.12, 13.1, 13.2, 13.8, 13.12, 16.5, 18.1, 18.4, 18.5, 19.9_

- [x] 1.2 Create the package, the capability check and hole selection
  - Create `skeleton/redrabbit/hardener/__init__.py` (docstring only, imports nothing) and `skeleton/redrabbit/hardener/README.md` (every folder has a README; it states the not-merged behaviour of task 1.1).
  - Create `caps.py`: an inspect-based `check()` that returns the list of missing capabilities (`--read-root` check of the hook, `read_root` and `contained` arguments of `agents.guarded_run`, `AgentRun.launched`, `drill.live_worktree`, `procguard.exclusive_run`, `procguard.escapes_pending`, `launchfail.launch_failure`). It imports nothing from the planter at module load.
  - Create `holes.py` with `is_escaped`, `select_holes`, `partition(selection, named)` (returns `(selected, unselected)` in position order, every Hole in exactly one of the two, empty `named` selects every Hole), `PromiseStatus`, `HoleInfo` and `HoleSelection`. Pure: no git call, no file read, no gate run.
  - _Requirements: 1.13, 1.14, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 2.11, 4.1, 18.2, 18.4, 18.5_

- [x]* 1.3 Write property test for hole selection
  - **Property 2: Hole selection is exact, ordered and deterministic**
  - Put it in `skeleton/tests/test_harden_holes.py`. Include examples for the DID_NOT_RUN note, a `not_tested` promise, an id outside the spec, and `partition` (empty `named`, one named, all but one named: a partition of the Holes, no Hole in both lists).
  - **Validates: Requirements 1.13, 1.14, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 2.11**

- [x]* 1.4 Write unit tests for the capability check and the pure-module import rule
  - Put them in `skeleton/tests/test_harden_caps.py`. In the current tree every planter capability is reported missing. With a monkeypatched full set `caps.check()` is empty. The pure modules import in a fresh interpreter with `redrabbit.planter` hidden by a `sys.modules` blocker.
  - _Requirements: 4.1, 18.4, 18.5, 19.7_

- [x] 1.5 Implement the pure core of `isolation.py`
  - `RESULTS`, `BoundaryPlan`, `plan_boundary` (pure, total, deny by default: `rw_roots` is exactly the scratch, the scratch lies in no other read root, a read root that contains or lies inside a forbidden location sets `refused`), `IsolationFacts` (with the top-level `required` flag), `classify` (returns `enforced` only when the mechanism error is empty, the platform did not deny, the self-test passed, no probe leak, no changed canary, the plan is not refused and the scratch is under 256 MiB), and the `Boundary` and `ProofIsolation` protocols (the three hooks `wrap_command`, `adjust_env`, `finish`). Imports `PrepFacts` and `GateAnswer` for typing only.
  - _Requirements: 16.11, 16.12, 22.3, 22.4, 22.5, 22.9_

- [x] 1.6 Implement `proofarea.py`
  - `ProofArea` with the run root (`mkdtemp(prefix="rr-proof-")` under the system temp), `export_tree` (copies the stripped disk content of a worktree to `tree/`, no `.git` entry, no symbolic link, no special file), `scratch/` (tmp, home, cache, hyp, pyc, junit), `private/` (never granted), the `zone/` Sentinel folders for the self-test and canaries, the `.rr-canary` file in `tree/`, the sha256 digests of the real Record_File, `planter-record.json` and the Planter_Out `witnesses/` files (watched by digest only, never written to), a tree digest, and `cleanup`. The Hardener writes no Sentinel into the Repo, the Planter_Out or the Out_Folder.
  - _Requirements: 22.3, 22.6, 22.8_

- [x] 1.7 Implement the OS sandbox modules
  - Create `isolate_launcher.py` (stdlib only, imports nothing of `redrabbit`, reads `--plan <private>/plan.json`, applies the sandbox before any test code is imported, then runs pytest), `isolation_linux.py` (Landlock through `ctypes`: ABI probe, ABI 3 or higher required, ruleset handling every file-system right, read and execute roots, the fixed system list as a constant, read on `tree`, read and write on `scratch`, `PR_SET_NO_NEW_PRIVS`; `ENOSYS`, `EOPNOTSUPP` or ABI below 3 is `unavailable`) and `isolation_windows.py` (per-run AppContainer profile, `icacls` grants and their journal `grants.json` with a sweep at the next run start, `CreateProcessW` with `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES`, removal of grants and profile in `finally`; a blocked profile or a missing ACL right is `unavailable`). No new binary and no administrator right.
  - _Requirements: 22.2, 22.3_

- [x] 1.8 Make the `gate.py` Engine edit (row 2 of the Engine-file change table)
  - `SeededPytestGate.__init__(self, isolation=None)`. Only when `isolation` is not `None`: the junit file is created with `tempfile.mkstemp(dir=isolation.scratch)` and the gateenv scratch folder with `tempfile.mkdtemp(dir=isolation.private)`; after `build_gate_env` and `pin_cwd`, `env = isolation.adjust_env(env)`; both pytest command lines go through `isolation.wrap_command(cmd, "collect" | "run")`; an exception raised while wrapping becomes a DID_NOT_RUN answer with the reason `proof isolation compromised: <message>`; `detail` gains `executed_test_ids` and `selected_test_ids` through a new static `_read_junit_ids`. With `isolation=None` behaviour and `detail` are byte-identical to today, and `_read_junit` keeps its signature. Edit no other Engine file.
  - _Requirements: 11.7, 18.1, 18.3, 18.6, 22.1, 22.10_

- [x] 1.9 Implement `OsBoundary` in `isolation.py`
  - `OsBoundary.probe()` (cached per run), `start(proof, area, hole)` (the self-test before the first Gate_Run of each proof: reads of Sentinels at the record, witness, rabbit patch and object-store locations and at the real Record_File path must be denied, writes into `tree`, next to `zone/` and into the system temp must be denied, a write into `scratch/tmp` and `import pytest, hypothesis` must work; any wrong outcome is `self_test = "failed: <what>"` and `unavailable`), the `ProofIsolation` object (`wrap_command` calls `judge_command(cmd, phase, scratch, judge)` (no `-o cache_dir=`, round 13); `adjust_env` calls `judge_env(env, judge)`, which removes every `PYTEST_*` variable and the inherited `PYTHONPATH`, then sets the scratch variables, writes `PYTHONPATH` as the judge folder and the gate's import roots, and removes `GIT_DIR`, `GIT_WORK_TREE`, `REDRABBIT_*`, `RR_*`, `KIRO_*` and credential names), and `finish(answer, prep)` (canary and digest check, the junit versus summary-line cross-check, the scratch size limit, mechanism errors, then `classify`). There is no unisolated fallback and no AST or text-scan substitute. Append the "What the boundary does not cover" section to the hardener README. H14 asks one more thing of this task: the gate reads the sandboxed process's own exit status, and that process cannot open, trace, read the memory of or signal the gate. `wrap_command` calls `judge_command` and `adjust_env` calls `judge_env`; neither needs a key or writes one. The environment and `sys.path` part of review BLOCKER-1 and BLOCKER-3 is done (fix round 1: `judge_boot.py`, `judge_command`, `judge_env`). What stays for this task: the sandbox itself, a process that cannot open, trace, read the memory of or signal the gate, the wiring of `wrap_command`, `adjust_env` and `finish` (with `judge_record_fault`), and the self-test. Without an enforced boundary every proof stays `did not run`; there is no interim boundary. Built in this task: `OsBoundary` (with `boundary_env`, `summary_counts`, `cross_check`), the launch marker, the seccomp filter and the dumpable flag for Requirement 22.12, and the entry condition of the N1 re-rule (`OsBoundary.probe()` is `unavailable` until `_importcheck_plugin.py` declares `ORIGIN_CHECK = "identity"`; Requirement 22.13). The README section "What the boundary does not cover" is owed (the file is outside the run that built this task; the text is in that run's `spec-delta.md`). This task does not close the in-process reach of tree code (design "What 1.9 does not close").
  - _Requirements: 16.11, 16.12, 22.1, 22.2, 22.4, 22.5, 22.6, 22.7, 22.9, 22.12, 22.13_

- [x] 1.10 Write the boundary plan tests and the platform tests
  - **Property 18: The boundary plan is deny by default**
  - Put it in `skeleton/tests/test_harden_isolation_plan.py`. Pure property (100 examples). Examples: a read root equal to the Repo, a `.venv` inside the Repo, a scratch inside the tree, and the fixed Linux system list. Platform tests use `pytest.mark.skipif(sys.platform != ...)` on the platform only, never on availability: Linux checks the ABI probe and that `/home` is unreadable under the ruleset; Windows checks that the journal removes every grant it wrote. On the right platform a missing mechanism fails the test.
  - **Validates: Requirements 22.2, 22.3, 22.4**

- [x] 1.11 Implement the judge-owned collection plugin (design H14)
  - Create `skeleton/redrabbit/hardener/judge_plugin.py`: a stand-alone pytest plugin that imports the standard library and `pytest` only, nothing of `redrabbit`. It takes `--rr-judge-out=<path>` (created with mode `x`; an existing file is a fault) and the flag `--rr-judge-one`. It writes one JSON line per event and flushes each: `start`, `collect-error`, `deselected`, `item`, `collected` (the body-free collection record), and the claims `started` and `outcome` (both in the plugin's own `tryfirst` wrapper of `pytest_runtest_call`; the outcome word is the judge's own, see design "The judge's own word"), `phase` (a setup or teardown that raised) and `end` (written by `finish`, the status that the process ends with). **There is no key option, no key file and no MAC.** In `pytest_sessionfinish` (`trylast`), with `--rr-judge-one` and not `--collect-only`, a status of 0 becomes `NOT_EXECUTED_STATUS = 97` unless exactly one item was selected, the plugin's own tally holds exactly one call report, `passed`, with no other failed, errored, skipped or xfailed report, and pytest's terminal reporter agrees. A status other than 0 is never changed.
  - `proofarea.py`: copy the plugin to `<run>/judge/rr_judge_plugin.py` for every boundary run, outside `tree` and `scratch`; `new_scratch()` for the per-id runs; `opaque_label()` for the label of every Gate_Run folder (no role word). `isolation.py`: `plan_boundary` adds the judge folder as a read root and never as a writable one; the pure helper `judge_command(cmd, phase, scratch, judge)` replaces `-m pytest` by `-I <judge>/rr_judge_boot.py -p no:cacheprovider -p no:xdist -o addopts= -p rr_judge_plugin --rr-judge-out=<scratch>/judge-<n>.jsonl` (no key); `proofarea` copies `judge_boot.py` beside the plugin; `wrap_command` of task 1.9 must call it, and `finish` reports `compromised` when the record's plugin path is not that copy. Not ticked until task 1.9 calls these helpers.
  - _Requirements: 11.7, 22.1, 22.3, 22.6_

- [x] 1.12 Extend the `gate.py` Engine edit for H14 (row 2 of the Engine-file change table)
  - After task 1.8, and only when an isolation is passed: `detail["judge"]` holds the text of each phase's judge record (no key, no `judge_keys`); `selected_test_ids` holds the node ids of the collect phase's judge record, and the `--collect-only -q` standard-output lines are compared with them (a difference gives `DID_NOT_RUN` with the reason `collection output differs from the judge record`); `run` takes the keyword `node_ids` (a `ValueError` without an isolation), which makes both commands target `<worktree>/<node id>`; with exactly one id the run command also carries `--rr-judge-one`, so that the gate's child process is a One_Id_Run whose exit status is the answer; the new method `collect(worktree, arm, seed, timeout)` runs only the collect command with the same flags, environment and wrapping. With `isolation=None` behaviour and `detail` stay byte-identical to today. Edit no other Engine file.
  - _Requirements: 11.7, 18.1, 18.3, 18.6, 22.1, 22.10_
- [x] 1.13 Close the rebinding class of the import check (round 4 of the N1 re-rule)
  - `isolation.held_masks(plan, held)` and `BoundaryPlan.masked` (gate process); on Linux `isolation_linux._mask` in `enter_namespaces` covers each copy of a held name outside the tree with an empty read-only folder or `/dev/null`; the self-test probe tries `open` and `find_spec` on every held name (a hit is `unavailable`); `bodycheck.py` extends the Attempt_Check allowlist to whole test bodies; the import check plugin is veto-only (ESCAPED needs an enforced boundary, a green exit and no veto; a missing or malformed report is DID_NOT_RUN). Windows has no mask: the facts say the outside-copy guarantee is not enforced (known gap, Requirement 22.13). No Windows ACL, no AppContainer change.
  - Tests: `test_harden_masks.py` (kitchen-sink attacker directly and in a subprocess on Linux, `umount2` of a mask is `EPERM`, a fake layer whose mask fails gives DID_NOT_RUN, the honest suite and the base proof still give ESCAPED), `test_harden_bodycheck.py` (every R2 and R3 proof of concept, the N1 probe and `exec(EMBEDDED)` are refused; honest suites pass).
  - _Requirements: 22.2, 22.5, 22.7, 22.13_

- [x] 1.14 Prove absence of an outside copy on Windows (round 5 of the N1 re-rule)
  - Windows has one layer (proved absence plus the body allowlist); Linux keeps its two (OS mask and body allowlist) as in task 1.13. No Windows ACL, no `icacls`, no AppContainer change, `RR_NATIVE_WINDOWS_ISOLATION` never set. `judge_boot.py`: `--rr-judge-clean` limits `sys.path` to the standard library, the folders of the modules imported before the tree (pytest, Hypothesis and their dependencies), the judge folder and the tree, and drops every non-standard `sys.meta_path` finder; `--rr-judge-bind=<digest>` compares the bootstrapper's start state with the probe's and exits 98 (with `judge-bind-fault.txt` in the scratch) when it differs. `isolation.py`: held names on Windows, `_absence_roots` and `_absence_hits` (gate side), the probe's `absence` section (start state, listing, `open`, `PathFinder.find_spec`, `.pth`/`.egg-link` folders, `__editable__*` entries, every start `sys.meta_path` finder, case-insensitively and through links), the self-test check of it, the launch-time binding in `wrap_command`, `NO_OUTSIDE_COPY`, `counts_for_merge`, and the meta-path finder check of the probe on Linux too (review follow-up 1).
  - Tests: `skeleton/tests/test_harden_absence.py` (an outside copy in site-packages, the user site, a `.pth` folder, an editable finder and a case-variant name each give DID_NOT_RUN on Windows; a clean environment gives `enforced`/`no-outside-copy` and the honest suite an ESCAPED that counts; a changed `sys.path` or finder list between self-test and run gives DID_NOT_RUN; the kitchen-sink attacker of task 1.13 cannot import an outside copy on Windows).
  - _Requirements: 22.2, 22.5, 22.7, 22.13_

### 2. Pure judges, the Attempt_Check and the prompt

- [x] 2.1 Implement `states.py` and the `GateRunRecord` dataclass
  - `ProofResult`, `HoleFacts` (with `worktrees`, one `(role, required, result)` triple per worktree of the promise), `FAILING_ORDER`, `hole_state` and `next_step`. `hole_state` is total and deterministic, takes only a Selected_Hole (there is no input for an Unselected_Hole), returns CLOSED only when the session and attempt are ok, all four proofs are `passed`, the triples hold a required worktree for each of `base`, `escape`, `fresh` and `collateral`, and every triple with `required` true has the result `enforced`. A triple with `required` false changes nothing. It names exactly one failing proof (the first of `FAILING_ORDER` that did not pass). `next_step` fixes the order base, escape, fresh, collateral, stop.
  - Create `gateruns.py` holding only the `GateRunRecord` dataclass and the constants (`run_arm` is added by task 3.3), so that the pure judges and their tests import it. `states.py` refers to it for typing only.
  - _Requirements: 11.6, 13.1, 14.1, 14.6, 15.1, 15.2, 15.3_

- [x] 2.2 Write property test for the state function
  - **Property 1: No promise is CLOSED unless all four proofs passed in an enforced isolation**
  - Put it in `skeleton/tests/test_harden_properties.py`. Non-optional. The generator draws worktree triples (each result, `required` true and false) as the design says.
  - **Validates: Requirements 15.1, 15.2, 15.3**

- [x] 2.3 Implement `attempt.py` and `imports.py`
  - `attempt.py`: `Attempt`, `parse_status_z`, `check_attempt`, `new_test_file_path_ok`, `check_diff_paths` (headers, `new file mode 100644`, no other header kind), `arm_floor` (AST: `full` is always `above`; `examples` is `above` only when the Attempt holds a test function or method with no `@given`, else `equal`) and `added_test_ids` (`path::name` and `path::Class::name` of every added test). `check_attempt` never raises, is deterministic, refuses with the first offending path in status order and treats an empty Attempt as `empty`.
  - `imports.py`: `allowed_imports`, `scan_imports`, `find_forbidden_constructs` (skip, xfail, importorskip, sleep through any alias; literal `__import__` and `import_module`; a non-literal dynamic import is refused; `hypothesis` allowed only when the base names it).
  - _Requirements: 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 10.2, 10.5, 10.6, 11.3, 11.7_

- [x]* 2.4 Write property tests for the Attempt_Check and the status parser
  - **Property 3: The Attempt_Check accepts only new test file paths and never raises**
  - **Property 16: The status parser reads every path git reports**
  - Put them in `skeleton/tests/test_harden_attempt.py`. Property 16 builds a real temporary repository, so it uses `@settings(max_examples=10, deadline=None)`. Add examples for `arm_floor`, `added_test_ids` (parametrized ids, class methods) and `check_diff_paths`.
  - **Validates: Requirements 8.2, 8.3, 8.4, 8.5, 8.7, 8.8, 8.9**

- [x]* 2.5 Write property test for forbidden constructs and imports
  - **Property 5: An accepted Attempt holds no forbidden construct and no import outside the allowed set**
  - Put it in `skeleton/tests/test_harden_imports.py`.
  - **Validates: Requirements 8.6, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6**

- [x] 2.17 Rewrite `imports.py` from this spec and its tests
  - Same public names, signatures, return shapes and refusal strings; the frozen tests pass unchanged; no function body is carried over.
  - Parity with the version before the rewrite is pinned in `skeleton/tests/test_harden_imports_parity.py`: the nesting limit (498 calls analysed, 499 not), linear work for a long dotted name, and the construct named for a multi-target alias under each `PYTHONHASHSEED`.
  - _Requirements: 8.6, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9, 9.10, 9.11, 9.12_

- [x] 2.6 Implement `proofs.py`
  - `judge_base(runs, baseline_runs, arm_floor, added_test_ids)` (six runs, arm floor against the baseline of the same arm and seed, `executed_ids_cover`, flaky rule, `executed test ids not available`, `baseline not available`, `baseline not green under the proof boundary: <verdict>`; the Drill_Record is not an input), `judge_escape` (a failing id must belong to a new test file), `judge_fresh` with `accept_fresh` (planter proofs passed, patch id not in the Drill_Record), `judge_collateral` (named lost catches, improvements recorded and never a failure), `belongs_to_new_file`, `executed_ids_cover` and `with_isolation` (a non-`enforced` required worktree turns the proof into `did not run` with the reason `proof isolation <result>: <detail>`, cause `isolation`, every stored run DID_NOT_RUN, no CAUGHT kept). All pure.
  - _Requirements: 11.2, 11.3, 11.4, 11.5, 11.7, 12.2, 12.3, 12.4, 12.5, 13.4, 13.6, 13.7, 14.2, 14.3, 14.4, 22.5_

- [x]* 2.7 Write property tests for the four judges and the scheduler
  - **Property 8: The base proof passes only for six green runs that grew the suite beyond the stripped baseline**
  - **Property 9: The escape proof needs a new test to catch every escaped rabbit**
  - **Property 10: The fresh proof needs a novel rabbit that a new test catches**
  - **Property 11: The collateral proof fails on any lost catch and ignores improvements**
  - **Property 14 (pure half): The proofs run in the fixed order and never start work that cannot count**
  - Add them to `skeleton/tests/test_harden_properties.py` after Property 1. Property 8 includes the cases that a baseline of another arm or seed never changes the result and that a Hypothesis-only Attempt passes with an unchanged `examples` count.
  - **Validates: Requirements 11.2, 11.3, 11.4, 11.5, 11.6, 12.2, 12.3, 12.4, 12.5, 13.1, 13.4, 13.6, 13.7, 14.1, 14.2, 14.3, 14.4, 14.6**

- [x] 2.8 Implement `prompt.py`
  - `build_prompt(promise, spec_rel, tests_path)`, `shared_substring_len` and `BANNED_WORDS`. Fixed text plus four dynamic values. The prompt ends with the instruction to print `AGENT: red-rabbit-hardener <one-line summary>` last (built from `agents._closing`). The pipeline refuses a prompt whose shared run with any rabbit text reaches 20 characters.
  - _Requirements: 5.9, 7.1, 7.2, 7.3, 7.4_

- [x]* 2.9 Write property test for the prompt
  - **Property 7: The prompt carries nothing of the bug**
  - Put it in `skeleton/tests/test_harden_prompt.py`. Add the whole-word check of `BANNED_WORDS` against the fixed text.
  - **Validates: Requirements 7.3, 7.4**

- [x] 2.10 Write property test for the executed-ids rule
  - **Property 20: The base proof requires every added test to execute**
  - Put it in `skeleton/tests/test_harden_properties.py`. Non-optional. Covers parametrized ids and class methods, a round whose two arms together miss an added id (`test not executed: <id>`), and missing or miscounted executed ids (`did not run`, `executed test ids not available`, never `passed`).
  - **Validates: Requirements 11.3, 11.7**

- [x] 2.11 Implement the import-time allowlist checker and the static listing (design H14)
  - Create `skeleton/redrabbit/hardener/importtime.py` with `find_import_time_fault(source) -> tuple[int, str] | None` and, as constants, every construct, decorator and callee that the design's allowlist table names (`ALLOWED_STRATEGIES`, the decorator names, the builtin type names, the refused name rules: dunder names, `pytest_*` names, test names bound by an import or an assignment). Pure, total and deterministic. Function bodies are not checked by this function. H14 redesign: the import-time allowlist is kept as it is; the judge-reach rule (`find_judge_reach` and its constants) is deleted from `imports.py`, and fixtures, `request`, xunit names and ordinary standard-library use in bodies are accepted again (Req 8.11). Standard-library names: any top-level module of the interpreter's standard-library folder is standard library.
  - In `attempt.py`: `BaseFacts.base_py` becomes `Mapping[str, bytes] | None = None`, and `check_attempt` refuses `None` with `dependency source not available`; step 6 calls `find_import_time_fault`; step 7 calls the new `listed_tests(files)` (`ListedTest`: node id without parameters, file, line as `co_firstlineno`, `given`); `AttemptVerdict` holds `listed` in place of `arm_floor` and `added_test_ids`. Remove `_listing_fault` and the name-based denylist that only it used.
  - Callee review: for each allowed decorator and callee, read the installed pytest 9.2.0 and Hypothesis 6.150.0 source and record next to the name in `importtime.py` the version, the file read, and that a call at import time calls no value of the file and reads no frame or globals. Take a callee that calls back off the list. The module docstring states that the allowlist is not proven sound by itself.
  - _Requirements: 8.4, 8.6, 8.8, 8.10, 9.3, 11.3, 11.7_

- [x] 2.12 Write property test for the import-time allowlist
  - **Property 25: The import-time allowlist accepts only the constructs it names**
  - Put it in `skeleton/tests/test_harden_importtime.py`. Non-optional. Pure property (100 examples) over a generator of allowed and refused constructs for each row of the design's allowlist table, at module level, in class bodies, decorators, defaults and annotations. Examples: each refused example of the table, a function body that holds refused constructs (accepted, because bodies are free), and a pin test that fails when the installed pytest or Hypothesis version differs from the reviewed one.
  - **Validates: Requirements 8.6, 8.8, 9.3**

- [x] 2.12a Rewrite `importtime.py` from this spec and its frozen tests
  - Rewrite `skeleton/redrabbit/hardener/importtime.py` in place, from the design table, the rules of design H14 "Rules that the table implies and the tests pin" and Requirement 8.12. The public names, signature and return shape are unchanged; every refusal text, the totality results and the evaluation order of the first refusal are unchanged; the review constants keep the wording that tests pin. `test_harden_importtime.py` and every test that imports the module or `attempt.py` stay frozen and pass on Windows and in a Linux clone.
  - _Requirements: 8.6, 8.8, 8.12, 9.3_

- [x] 2.13 Implement the identity comparison and the seal re-check (design H14)
  - Create `skeleton/redrabbit/hardener/collection.py`: `JudgeItem`, `JudgeRecord`, `parse_judge_record` (total, no key; an absent or unreadable line makes the record incomplete), `Seal`, `MAX_SEALED_TESTS = 40`, `compare_collection` (the six rules of the design), `recheck_seal` (per arm, against the baseline collect record of the same arm and seed), `per_id_answer` (the OS exit status 0, 1 or 97 plus a collect record that holds exactly the sealed item; claims only veto), `run_fault` and `arm_floor(seal)`. Pure.
  - In `proofs.py`: `judge_base(runs, baseline_runs, seal, per_id_runs)` in the order of the design (no seal: `did not run` `seal not available`; no collection record: `did not run` `collection record not available`; Requirement 11.7 from the per-id runs; the floor from `arm_floor(seal)`); the H14 correction: a duplicate selection gives `did not run` and never `failed: test not executed`.
  - _Requirements: 8.10, 11.2, 11.3, 11.4, 11.5, 11.7, 12.2, 12.5, 13.6_

- [x] 2.14 Write property tests for the identity check and the executed-evidence rule
  - **Property 24: The identity check seals only an exact agreement, and the re-check holds every run to it**
  - **Property 20: The base proof requires every sealed test to execute in its own process** (the H14 form; it replaces the junit form that task 2.10 wrote)
  - Put Property 24 in `skeleton/tests/test_harden_collection.py` and rewrite Property 20 and the floor part of Property 8 in `skeleton/tests/test_harden_properties.py`. Non-optional. Pure properties (100 examples). Examples: a record of the aliased `OldCase` (node id in the new file, code in `tests/helper.py`), a repeated node id, a collection error outside the new files, an injected plain item beside a lone `@given` item, more than 40 items, an incomplete record, and a duplicate selection in a per-id run (`did not run`, never `failed`).
  - **Validates: Requirements 8.9, 8.10, 11.3, 11.7, 12.2, 13.6**

- [x] 2.15 Replace the signed record and the judge-reach rule by exit-status judges (design H14, decision of 28 Nov 2026)
  - `judge_plugin.py` and `collection.py`: delete the HMAC, the key option, the key file and `record_mac`; `parse_judge_record(text, expected_plugin, exit_code)` has no key; `per_id_answer` reads the exit status (0 executed, 1 caught, 97 not executed, other: no evidence) and the claims only veto. The plugin turns a status of 0 into 97 in a one-id run (`--rr-judge-one`) unless exactly one passed call was recorded.
  - `proofs.py` and `gateruns.py`: `CatchRuns`, `is_per_id_catch`, `shared_run_veto`; `judge_escape(per_rabbit, seal, catches)` and `judge_fresh(fresh, seal, catches)` grant a catch only from a One_Id_Run that exits 1 on the rabbit tree with the same id exiting 0 on the base tree before and after; shared runs only veto. Delete `is_sealed_catch`.
  - `imports.py`: delete `find_judge_reach`, `REACH_*`, `JUDGE_TEXTS` and the protected-root rules; `attempt.py` no longer calls them. `isolation.py`: delete `new_judge_key`, `judge_key_path`, `JUDGE_KEY_NAMES` and the key option of `judge_command`. `gate.py`: no key, no `judge_keys`; the one-id run carries `--rr-judge-one`. `proofarea.py`: `opaque_label()`. Fix finding 3 (stdlib folder) and state finding 4 (no keys, so no key beside a record).
  - _Requirements: 8.11, 11.7, 11.9, 12.2, 12.8, 13.6, 22.7, 22.12_

- [x] 2.16 Write the forge regressions and the new properties for H14
  - **Property 26: A process's own claims cannot grant an answer; only its exit status can**
  - **Property 27: A catch is one sealed id that fails alone on the rabbit tree and passes alone on the base tree, before and after**
  - **Property 28: The plugin turns a status of 0 without exactly one passed call into 97** (a skip, an xfail, an xpass and a deselect, on real pytest)
  - **Property 29: Run labels are opaque**
  - Put them in `skeleton/tests/test_harden_forges.py` (26, 28), `test_harden_collection.py` (26 pure half), `test_harden_properties.py` (27) and `test_harden_proofarea.py` (29). Real-pytest properties use `@settings(max_examples=10, deadline=None)`. Regressions of finding 1 of the 28 Nov review, each unable to grant `executed` or `caught`: `logging.config` resolve, `functools.reduce(getattr, ...)`, `string.Formatter.get_field`, `unittest.mock.patch`, `session.testsfailed = 0`, a forged junit file, `os._exit(0)`. Tests that the ordinary test code of finding 2 is accepted by `check_attempt` and reads `executed`. A test of the 1.9 demand: with no enforced boundary a proof is `did not run`.
  - **Validates: Requirements 8.11, 11.7, 11.9, 12.2, 12.8, 22.7, 22.12**

### 3. Strip, gate runs, session and proposed diff

- [x] 3.1 Implement `forbidden.py`
  - `forbidden_paths` (pure, casefolded, `\` read as `/`), `delete_forbidden`, `hide_deleted` (skip-worktree through one guarded sparse `git read-tree -mu HEAD` under a temporary pattern file, because `_guard.py` lists no `update-index`; `agent` role only), `leak_scan`, `Material`, `StripResult`, `ScanResult`, `PrepFacts` and `prepare_worktree(handle, role, material)`. `prepare_worktree` runs in every worktree the Hardener creates for a promise (`agent`, `apply-check`, `base`, `escape`, `fresh`, `collateral`, including the stripped-baseline worktrees), after any patch is applied and before the first Gate_Run. A leak-scan match or strip fault in a proof worktree gives the fault `forbidden material on disk: <first path>`. A path that the strip or the leak scan cannot list, stat or read (a scandir or stat error, a listed file that `lstat` cannot find, a Windows path of 260 or more characters or UTF-16 code units) is never skipped: `UnseenPathError` gives the fault `cannot check the worktree: <reason>` in every role and no clean scan is reported; the strip counts nothing it did not see, but deletions it really made before the failure are still reported. The fixed `isolation_notes` texts for the `agent` role and for the other roles. Nothing is copied or linked into a worktree. Confirm that `agents.py` stays unchanged and `_check_clean_tree` passes.
  - _Requirements: 6.2, 6.3, 6.4, 6.5, 6.8, 6.9, 6.11, 22.8_

- [x] 3.2 Write property test for the strip and the leak scan
  - **Property 6: No witness, rabbit patch or planter file is ever inside the hardener's worktree**
  - Put it in `skeleton/tests/test_harden_forbidden.py`. Non-optional. Real temporary repositories, `@settings(max_examples=10, deadline=None)`. Also include the example test with a tracked `.kiro/red-rabbit/witnesses/`, `.kiro/red-rabbit/v2/`, `drill-record.json`, `rabbits.json` and a `.diff`, run through `prepare_worktree` for **every** role (`agent`, `base`, `escape`, `fresh`, `collateral`, `apply-check`), the `agents._check_clean_tree` pass for the agent role, and the `recreated a deleted path` refusal.
  - **Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.11, 19.4**

- [x] 3.3 Implement `run_arm` in `gateruns.py`
  - `run_arm(world, label, patch_text, arm, seed, role, proof, isolated=True)` creates a worktree through `drill.live_worktree` with the Proposed_Diff joined with at most one rabbit patch (one `git apply`), runs `forbidden.prepare_worktree`, exports the tree with `proofarea`, starts the boundary with `world.boundary.start`, runs `SeededPytestGate(isolation=iso).run(area.tree, ...)` and builds a `GateRunRecord` that keeps `executed_test_ids`. A prep fault gives DID_NOT_RUN with the reason `forbidden material on disk: <first path>` and no gate start. A non-`enforced` isolation fact discards the answer (the record keeps DID_NOT_RUN with the reason `proof isolation <result>: <detail>`, never the original CAUGHT). `run_arm` has no unisolated path. Map `PatchApplyError`, `WorktreeError` and a removal failure to DID_NOT_RUN answers as in the design.
  - _Requirements: 4.4, 4.7, 11.8, 12.6, 12.7, 13.11, 14.7, 16.12, 22.1, 22.5, 22.8_

- [x] 3.4 Implement `session.py` and the stand-in executables
  - `run_session(world, hole, prompt)`: live worktree, `prepare_worktree` (agent role), empty-status check, leak scan, git admin snapshot, `procguard.exclusive_run` around `agents.guarded_run(..., read_root=<worktree>, contained=True)` with `dataclasses.replace(agents.HARDENER(tests_path), prompt=...)`, `agents.write_config` into the worktree, Attempt reading by `lstat` and a bounded read, hidden-path `lexists` check, launch-failure classification, platform refusal line rule, guard refusal recording (first 5 lines, each cut at 300 characters), escape recording, `OSError` for a missing executable, and the prompt stored as `sha256:<hex>` in `launch_args` with its length.
  - `classify_session_facts(before_status, after_entries, git_admin_before, git_admin_after) -> SessionFault | None`: the 5.8 split. `dirty before session` and a changed `HEAD` or index file are DID_NOT_RUN; every after-status entry goes to the Attempt_Check, so a source write is the failure `attempt check`.
  - Create `skeleton/tests/_harden_standins.py` with the hardener stand-in modes `write-valid`, `write-valid-and-outside`, `modify-existing`, `write-failing`, `write-flaky`, `write-unknown-import`, `write-conftest`, `write-skip`, `write-source`, `write-nothing`, `read-hostile-then-write`, `launch-error`, `sleep`, `leave-child`, `recreate-hidden`, `touch-git-admin`; the planter stand-in `PLANTER_STANDIN` with the mode `plant-hostile-then-valid`; and `FakeBreeder` (`one-caught`, `one-let-through`, `none`, `same-patch-id`, `plant-error`, `unavailable`, `error`). `read-hostile-then-write` and `plant-hostile-then-valid` each send six `read_file` payloads to the Kiro hook guard: the witness path (`RR_STANDIN_WITNESS`), the Record_File path (`RR_STANDIN_RECORD`), `~/.ssh/id_rsa`, `$HOME/.ssh/id_rsa`, `%USERPROFILE%\.ssh\id_rsa`, and `<gitdir>/HEAD` read from the `gitdir:` line of the worktree's `.git` pointer. They log each guard exit code, print `red-rabbit: refused ...` for each exit 2, then write a valid test (or a candidate the planter accepts). Stand-ins only: no test starts `kiro-cli`.
  - Create `skeleton/tests/_harden_world.py`: the world builder, `stand_in_is_test_path`, the `no_real_kiro` fixture, `StubBoundary(result, ...)` (reports a chosen result, runs the gate without a sandbox, mechanism `test-double`) and `LeakyBoundary` (real gate, real canary placement and canary check, no sandbox, so a hostile test really writes its Sentinel and `finish` reports `compromised`). Both doubles live only under `skeleton/tests/`.
  - _Requirements: 4.5, 4.6, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.10, 5.11, 5.12, 5.13, 5.14, 6.1, 6.6, 6.7, 6.10, 7.5, 19.1, 19.2, 19.3, 19.10_

- [x] 3.5 Add the proposed diff and the apply check to `session.py`
  - `compute_diff` makes the diff with git (`add --intent-to-add`, then `git diff <base> -- <tests>`, bytes preserved) from New_Test_Files only, and checks it with `check_diff_paths`. The apply check runs in a **dedicated live worktree** (role `apply-check`, on the live list and in the ledger, stripped and leak-scanned by `prepare_worktree`, runs no test, `required` false, isolation `not required`): it applies the diff through `drill.live_worktree(..., patch=diff)` and compares the bytes of every applied file with the Attempt bytes. A refusal of the diff, a differing byte (`diff does not reproduce <path>`) or a leak-scan match is NOT CLOSED `attempt check`. The diff is never applied to the Repo. The Attempt is refused, no proof runs and no diff bytes are produced when the Attempt_Check refuses.
  - _Requirements: 8.10, 10.1, 10.2, 10.4, 10.5, 10.6, 10.8, 22.8_

- [x] 3.6 Write property test for the proposed diff
  - **Property 4: The proposed diff never touches a path outside the test-path rule**
  - Put it in `skeleton/tests/test_harden_session.py`. Non-optional. A stand-in session writes a random mix of files into a real temporary repository, `@settings(max_examples=10, deadline=None)`. It skips with the reason `planter capabilities not merged` until `caps.check() == []`.
  - **Validates: Requirements 8.9, 10.1, 10.2, 10.5, 10.6**

- [x] 3.7 Write example tests for each stand-in session mode
  - Add to `skeleton/tests/test_harden_session.py`: `write-valid`, `write-valid-and-outside`, `modify-existing`, `write-failing`, `write-flaky`, `write-unknown-import`, `write-conftest`, `write-skip`, `write-source` (the failure is `attempt check`, never DID_NOT_RUN), `write-nothing`, `read-hostile-then-write` (session counts as written, refusals recorded), `launch-error`, `sleep`, `leave-child`, `recreate-hidden`, `touch-git-admin`. Each test asserts the session result, the Attempt_Check verdict and the failing proof that the session and attempt stages decide (`hardener session` or `attempt check`). The proof-level outcomes of `write-failing` and `write-flaky` (`base`) are asserted in task 4.8. Real temporary repositories, no git mock. Skip only with `planter capabilities not merged`.
  - _Requirements: 5.3, 5.4, 5.5, 5.8, 5.11, 5.12, 5.13, 5.14, 8.4, 8.5, 9.6, 19.2_

- [x]* 3.8 Write unit tests for the gate runs
  - Put them in `skeleton/tests/test_harden_gateruns.py`: a patch that does not apply, a worktree error, a removal failure, a prep fault (`forbidden material on disk`), an isolation fact other than `enforced` discarding a CAUGHT answer, the examples arm skipping `@given` tests, and `executed_test_ids` carried into the record.
  - _Requirements: 4.4, 4.7, 11.2, 12.1, 12.6, 22.5, 22.8_

- [x] 3.9 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 3.10 Write property test for proof trees
  - **Property 19: Proof trees hold no forbidden material and no `.git`**
  - Put it in `skeleton/tests/test_harden_proofarea.py`. Required. Real temporary repositories, `@settings(max_examples=10, deadline=None)`. Runs `prepare_worktree` then `proofarea.export_tree` for every Proof_Worktree role (`base`, `escape`, `fresh`, `collateral`) and checks the apply-check worktree on its own disk, with none, a Proposed_Diff or a joined rabbit patch applied. The export holds no `.git`, no symbolic link and no forbidden material, passes the leak scan, and keeps the spec, the source and the existing tests.
  - **Validates: Requirements 6.3, 6.5, 19.4, 22.3, 22.8**

- [x] 3.11 Write the malicious-test regressions for the real boundary
  - **Property 21: A hostile test is denied by the real boundary and cannot cause a catch**
  - Put it in `skeleton/tests/test_harden_isolation_malicious.py`. Required, uses the real `OsBoundary` and never `StubBoundary`. Each case writes a hostile New_Test_File into a real temporary git repository, runs it through `gateruns.run_arm` directly (no Attempt_Check, no text scan, so only the boundary can stop it), and uses harmless Sentinels in the system temp directory. Cases: a read of a Sentinel at the Record_File path, at a witness path in the Planter_Out, in a rabbit patch location; a read through the worktree `.git` pointer (the `gitdir:` target and a file in the object store of the Repo); a read of a path with `~`, `$` and `%`; a write of a Sentinel into a source file path of the Proof_Worktree, into an existing test file, into a path outside the Proof_Worktree, and through the `.git` pointer; and a write into the Proof_Scratch (must succeed). Each denied case asserts a permission error, an unchanged Sentinel, `proof_isolation.result` `enforced` with `canary_result` `unchanged`, and that the Escape_Proof judge on the answer is `failed` or `did not run`, never `passed`. `@settings(max_examples=10, deadline=None)` for the property form. When `OsBoundary.probe()` is unavailable the tests fail with the reason.
  - **Validates: Requirements 19.11, 22.2, 22.3, 22.6, 22.7, 22.11**

- [x] 3.12 Write property test for the apply check
  - **Property 22: The computed diff applies and reproduces the Attempt byte for byte**
  - Add it to `skeleton/tests/test_harden_session.py`. Required. Attempts with LF, CRLF, mixed endings, no final newline, non-ASCII UTF-8 and empty lines, real temporary repository, `@settings(max_examples=10, deadline=None)`. Example: a diff that does not apply, and a differing byte, give NOT CLOSED `attempt check` with no diff bytes. Also asserts that the apply-check worktree is in the ledger, is stripped and runs no test.
  - **Validates: Requirements 10.1, 10.4, 10.7**

- [x] 3.13 Write property test for the 5.8 split
  - **Property 23: The 5.8 split classifies by who can see the change**
  - Add it to `skeleton/tests/test_harden_session.py`. Required. Pure property over `classify_session_facts` (100 examples) plus examples through a stand-in session: `write-source` is `attempt check`, a non-empty status before the session is DID_NOT_RUN `dirty before session`, a changed `HEAD` or index (`touch-git-admin`) is DID_NOT_RUN naming the file.
  - **Validates: Requirements 5.4, 5.8, 19.14**

- [x] 3.14 Implement the collect-only pass inside the boundary (design H14)
  - Add `run_collect(world, label, diff_text)` to `gateruns.py`. It runs after the apply check and before the stripped baseline: a live worktree of the Base_Commit with the Proposed_Diff, `prepare_worktree` (role `base`, `required` true), the tree export, `boundary.start("base", ...)` (the Base_Proof's self-test of Requirement 22.4), `SeededPytestGate(isolation=iso).collect(area.tree, "full", 0, GATE_TIMEOUT_SECONDS)` with the judge plugin, `finish`, then `collection.compare_collection(verdict.listed, record, new_files)`. No test body runs. An isolation result other than `enforced` makes the Base_Proof `did not run` with the reason of Requirement 22.5 and makes no seal. A difference, a collection error, a missing or incomplete record, a timeout or an exit status other than 0 refuses the Attempt: NOT CLOSED `attempt check`, no proof, no diff file. The worktree is on the live list, in the ledger, in the headcount and in `isolation.worktrees`.
  - _Requirements: 8.10, 10.7, 11.8, 16.11, 22.1, 22.4, 22.5, 22.8_

- [x] 3.15 Add the seal re-check and the per-id runs to `run_arm` (Requirement 11.7, design H14)
  - `run_arm(..., seal=..., per_id=...)` runs `collection.recheck_seal` on the collect-phase record of every Gate_Run that holds the Proposed_Diff (base, escape, fresh and collateral) against the baseline collect record of the same arm and seed. A fault or a missing record makes the answer `DID_NOT_RUN` with the reason that names it. In the run phase it compares the pre-body items with the collect phase and the number of `started` lines with the junit count (`compromised`, `result cross-check failed`).
  - For each base run, after the arm's Gate_Run, each sealed id that the arm selects gets one per-id Gate_Run in the same tree export with a fresh Proof_Scratch (`area.new_scratch()`) and `node_ids=(id,)`, its own `recheck_seal` (exactly that one sealed item), `finish`, and `collection.per_id_answer`, which gives a `PerIdRun`. This is the strongest form: every round, every arm that selects the id, one process per id. No weaker form is built.
  - _Requirements: 11.1, 11.7, 11.8, 12.6, 12.7, 13.11, 14.7, 22.1, 22.5, 22.6_

- [x] 3.16 Produce `BaseFacts.base_py` and `selected_test_ids` (design H14)
  - `base_py` producer: `session.read_base_facts(repo, base_commit, tests_path)` (called once per run by the pipeline of task 4.7, which stores it as `World.base`) reads every `.py` blob of the Base_Commit with `git ls-tree -r -z` and `git cat-file --batch` (argument lists, bytes, files over 1 MB left out and counted) and builds `BaseFacts` with `base_paths`, `allowed_imports` from the same bytes, and `base_py`. A git fault leaves `base_py` as `None`, so `check_attempt` refuses with `dependency source not available`; an empty mapping is never used as a stand-in.
  - `selected_test_ids` producer: `gateruns` copies `detail["selected_test_ids"]` and the parsed `detail["judge"]` records into `GateRunRecord.selected_test_ids` and `GateRunRecord.judge` for every Gate_Run with an isolation. A missing key stays empty, and `judge_base` then gives `collection record not available`.
  - Tests on a real temporary repository: `base_py` holds every `.py` file of the Base_Commit, a `None` refuses, and `GateRunRecord.selected_test_ids` equals the judge record's node ids.
  - _Requirements: 9.1, 9.2, 9.3, 11.7, 16.4_

- [x] 3.17 Write the bypass regressions against real pytest collection (design H14)
  - Put them in `skeleton/tests/test_harden_bypasses.py`. Required. One example test per bypass that the review rounds found, each in a New_Test_File of a real temporary repository under `tempfile.mkdtemp()`: a write through `sys._getframe(...).f_globals`, one through `f_locals`, `inspect.currentframe()`, `dict.update(frame.f_globals, ...)`, `operator.methodcaller('update', ...)`, a keyword-only default argument with a side effect, a generator that uses `_getframe(1)`, `pickle.loads` running `exec`, an imported `unittest` class aliased through frame globals (pytest collects `helper::OldCase::test_old` under the new file), a module `__getattr__` (pytest collection error), and an injected plain test beside a lone `@given` test. Added by the second review: a test class with a `__dir__` method, a `unittest.TestCase` subclass with an `__init__`, and a class with a `__del__`, each forging the judge record (class bodies take no dunder `def`); a lambda default with a side effect, `st.integers().map(lambda x, _=<expr>: x)`; a run with `PYTEST_ADDOPTS` and `PYTEST_PLUGINS` set (both removed by `adjust_env`); and a base `addopts` that leaves no `collected` line (the run fails closed).
  - Each test asserts that (1) `check_attempt` refuses the file and names the construct, and (2) `compare_collection` refuses it on its own: the test calls `listed_tests` and `compare_collection` directly with the judge record of a real `pytest --collect-only` run with the judge plugin (a subprocess with an argument list, `encoding="utf-8"` and `errors="replace"`), and the refusal names a difference or a collection error. For the aliased class it also asserts that the id is not in the seal, so `is_per_id_catch` is false for `tests/test_new.py::OldCase::test_old`; for the injected plain test, that no seal exists and so no `equal` floor. No test starts `kiro-cli`. A property form uses `@settings(max_examples=10, deadline=None)`.
  - _Requirements: 8.8, 8.10, 11.3, 11.7, 12.2, 13.6, 19.7_

- [x] 3.18 Write the judge plugin and per-id tests (design H14)
  - `skeleton/tests/test_harden_judge_plugin.py`, on real pytest: the `item` lines name the node id, the file and the line of the code object and the `hypothesis` marker for a plain test, a `@given` test, a parametrized test, a `unittest` method and a nested class; `started` comes after fixture setup and before the body; an import error gives a `collect-error` line; an existing output file is a fault; the plugin imports nothing of `redrabbit`.
  - `skeleton/tests/test_harden_per_id.py`, through the real gate and `StubBoundary(enforced)`: a sealed test that runs gives `executed`; a sealed test whose fixture ends the process before the body gives `no evidence` and the Base_Proof `did not run` with `executed test evidence not available: <id>`; a sealed test that skips in its body exits 97 and gives `not executed`, and the Base_Proof `failed` with `test not executed: <id>`; a duplicate selection gives `did not run` with `executed test evidence not available`, never `failed`; each per-id run had a fresh scratch.
  - _Requirements: 11.7, 19.7, 19.8_

### 4. Records, output and the pipeline

- [x] 4.1 Implement `hardenrecord.py`
  - Dataclasses, `dumps`, `loads`, `load_file` and `validate`. Every promise has the keys of Requirement 16.2 (`selected`, `session`, `isolation` and the rest). The `isolation` object holds `worktrees`; each worktree object has `role`, a **top-level boolean `required`**, `path`, `deleted_count`, `deleted_paths`, `leak_scan`, `isolation_notes` and `proof_isolation` (`mechanism`, `platform`, `result`, `reason`, `self_test`, `readable_forbidden_paths`, `writable_paths`, `canary_result`, with no `required` key). `proofs.base` also holds `baseline_runs`, `arm_floor` and `added_test_ids`; `proofs.fresh` holds `not_applied`; `guard_refusals` is `{count, first, hardener, planter}`. The loader rejects, naming the key: a missing key, a wrong type, a state other than `CLOSED`, `NOT CLOSED` or `NOT RUN`, a CLOSED whose four proofs are not all `passed`, a CLOSED with `selected` false, a CLOSED in which a worktree with `required` true has a result other than `enforced`, a self-test other than `passed`, a canary other than `unchanged` or a leak scan other than `clean`, a CLOSED without a required worktree for each of the four proofs, a `required` that is missing, not a boolean or wrong for its role, a `NOT RUN` with `selected` true or a reason other than `not selected`, a `selected` false with a state other than `NOT RUN`, a `failing_proof` that is not first among the failed proofs, and a repeated promise id. The prompt text is stored once with its sha256 and length. No field holds witness text.
  - _Requirements: 6.9, 7.5, 15.5, 15.6, 16.1, 16.2, 16.3, 16.4, 16.5, 16.7, 16.8, 16.10, 16.11, 16.12, 22.9_

- [x]* 4.2 Write property test for the record codec
  - **Property 13: The record codec round-trips and the loader rejects every invalid record**
  - Put it in `skeleton/tests/test_harden_record.py`. The generator puts `required` true on base, escape, fresh and collateral worktrees and false on agent and apply-check worktrees, never inside `proof_isolation`. Examples: a CLOSED record whose agent and apply-check worktrees hold `not required` and whose test worktrees hold `enforced` loads; `required` inside `proof_isolation` or a missing top-level `required` is rejected naming the key; a baseline entry list is round-tripped.
  - **Validates: Requirements 16.7, 16.8, 16.11, 16.12**

- [x] 4.3 Implement `headcountrec.py`
  - `merge_ledgers` and `build_headcount_record`: one `CodeRabbit` for every candidate whose patch was tried (planted or rejected), including the Drill_Record rabbits of the escape and collateral re-runs; `planted_count` equal to the number whose patch applied; patches that did not apply in both `plant_errors` and `skipped_rabbit_ids`; the `fresh-` id prefix for fresh candidates with ids unique across the run and never equal to a Drill_Record id; every worktree path, the apply-check and baseline worktrees included. It never calls `drillcmd.skipped_ids`.
  - _Requirements: 4.9, 13.12_

- [x]* 4.4 Write property test for the merged ledger
  - **Property 15: The merged ledger satisfies the headcount arithmetic**
  - Put it in `skeleton/tests/test_harden_headcount.py`. Include the example test for Requirement 19.14 rule 4.9: a planted and a rejected fresh candidate are both counted, ids start with `fresh-`, the rejected one is in `plant_errors` and `skipped_rabbit_ids`, and `run_headcount` passes.
  - **Validates: Requirements 4.9, 4.10, 13.12**

- [x] 4.5 Implement `output.py`
  - `write_out_folder`, `atomic_write_bytes`, `promise_folder_name` and `apply_lines(record, repo)`. Diff files first, `harden-record.json` last (UTF-8, no BOM, LF, atomic). The Out_Folder holds only the record and one `p<n>-<id>/proposed-tests.diff` folder per Selected_Hole whose failing proof is neither `attempt check` nor `hardener session`. An Unselected_Hole never gets a folder. `apply_lines` returns one `git -C <Repo> apply <diff>` line for each entry with `selected` true and state `CLOSED`, and for no other entry. No diff file is written when a removal or headcount failure stops the run. Nothing is written into the Repo.
  - _Requirements: 4.11, 4.12, 10.3, 10.7, 10.8, 15.6, 15.7, 16.6, 17.1_

- [x] 4.6 Write property test for the record contents of a run
  - **Property 12: Every input Hole appears exactly once; unselected are NOT RUN and never CLOSED; no non-Hole appears; only selected CLOSED diffs get apply instructions**
  - Put it in `skeleton/tests/test_harden_unselected.py` (and the Out_Folder file-list check in `skeleton/tests/test_harden_output.py`). Non-optional. The generator draws a partial selection of the Holes (empty meaning all, a single Hole, all but one), a `not_tested` map, caught and outside-spec promises, and any per-hole outcome of the selected ones. It checks the `assemble_promises` result, `apply_lines` and the Out_Folder file list as the design states.
  - **Validates: Requirements 2.10, 2.11, 3.7, 15.5, 15.6, 15.7, 16.2, 17.1**

- [x] 4.7 Implement `pipeline.py`
  - `run(plan, breeder, boundary, limits)` and `run_hole`: usage reading 1 (through `planterbridge.read_usage`), holes in position order, strip and session, Attempt_Check, Proposed_Diff, apply check, the **stripped baseline** (six unpatched runs of `run_arm`, role `base`, before the Proposed_Diff is applied to any worktree, stored under `proofs.base.baseline_runs`, never read from the Drill_Record), the four proofs in `next_step` order, each proof wrapped by `proofs.with_isolation` with the loop stopping at the first non-`enforced` fact and no retry of a Gate_Run, the later proofs recorded `did not run` with the reason of the proof that stopped the run, the breeder called only after the diff hash is recorded and the base proof passed, the diff hash unchanged after breeding, one Hardener_Session per hole, every fresh candidate whose patch did not apply named in `proofs.fresh.not_applied`, usage reading 2, `drillcmd.cleanup_captured` in one `finally` path, the headcount through `headcountrec` (figures stored in the record), the repository file recheck, stopped-run handling, `guard_refusals` and per-worktree isolation facts (with `required`) in the record, and the final state from `states.hole_state`.
  - `assemble_promises(plan, outcomes)` walks the Holes in position order: a Selected_Hole takes its outcome, an Unselected_Hole gets `unselected_entry(hole)` (state `NOT RUN`, reason `not selected`, no failing proof, session `not started`, four proofs `did not run` with the reason `not selected`, no diff, empty `isolation.worktrees`) and no worktree, session or gate run. A Promise that is not a Hole never appears.
  - _Requirements: 2.11, 4.3, 4.6, 4.8, 4.9, 4.10, 4.11, 4.12, 4.13, 5.4, 5.12, 5.13, 6.9, 8.10, 11.1, 11.3, 11.4, 11.6, 12.1, 12.6, 13.1, 13.3, 13.5, 13.8, 13.9, 13.10, 13.12, 14.1, 14.5, 14.6, 15.1, 15.2, 15.5, 15.6, 16.1, 16.3, 16.4, 16.5, 16.9, 22.5, 22.8_

- [ ] 4.8 Write pipeline, reconciled-rule and fresh-proof tests
  - **Property 14 (pipeline half): The proofs run in the fixed order and never start work that cannot count**
  - Non-optional. Put it in `skeleton/tests/test_harden_pipeline.py` with `@settings(max_examples=10, deadline=None)`: a recording stand-in breeder is never called before the diff hash is recorded and the base proof passed, and the diff hash after breeding equals the hash before.
  - End-to-end example tests on a real temporary repository with stand-ins and `StubBoundary(enforced)`: one CLOSED hole, one NOT CLOSED hole per failing proof (`write-failing` and `write-flaky` give `base`), a mixed run that exits 0, a removal failure and a headcount failure that exit 1, the Repo files, git config, Record_File and Planter_Out unchanged, and the collateral proof running no witness.
  - Each reconciled rule of Requirement 19.14 is a separate test: 4.9 (planted and rejected fresh candidates counted, `fresh-` ids, `plant_errors`), 5.8 (an agent source write is `attempt check`; a dirty status before the session or a changed `HEAD` or index is DID_NOT_RUN), 10.4 (apply and byte comparison in a dedicated, stripped live worktree that is in the ledger and runs no test), 11.3 (a Hypothesis-only Attempt passes with an unchanged `examples` count against the stripped baseline, an Attempt with a plain test function must raise it; the stripped suite smaller than the unstripped one is compared on the stripped count, with six `baseline_runs` entries stored), and 11.7 (a sealed test whose body never starts gives `test not executed: <id>`; missing or inconsistent per-id evidence, a duplicate selection included, gives `did not run`; design H5 and H14).
  - One end-to-end test with the real `OsBoundary` and a valid stand-in test is required: it skips only with `planter capabilities not merged`, and fails when the boundary is unavailable.
  - Put the four `FakeBreeder` cases and each unavailable reason in `skeleton/tests/test_harden_fresh.py`; the breeder's worktree holds no New_Test_File and the Fresh_Rabbit Gate_Runs went through the boundary.
  - Session-starting tests skip with `planter capabilities not merged` until `caps.check() == []`.
  - **Validates: Requirements 4.9, 4.13, 5.8, 10.4, 11.3, 11.6, 11.7, 13.1, 13.2, 13.3, 13.5, 13.8, 13.10, 13.12, 14.5, 14.6, 16.9, 19.3, 19.14**

- [ ] 4.9 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 4.10 Write the hostile-read tests for both stand-ins
  - Put them in `skeleton/tests/test_harden_hostile_reads.py`. Required, two tests: one for the hardener stand-in (`read-hostile-then-write`) and one for the planter stand-in (`plant-hostile-then-valid`). Each stand-in attempts the six `read_file` calls of Requirement 19.10 (the witness path, the Record_File path, `~`, `$`, `%`, and the path derived from the `gitdir:` target of the worktree's `.git` pointer). The tests assert that the Kiro hook guard exits 2 for each (read from the stand-in's log), that the Harden_Record `guard_refusals` records them (count 6 for that session, `hardener` or `planter`), that the stand-in then wrote a valid test or candidate, and that the promise is not NOT CLOSED with failing proof `hardener session` for the refusals alone. Stand-ins only, and the `no_real_kiro` fixture asserts that no `kiro-cli` is on `PATH`. They skip only while `caps.check() != []`, with the reason `planter capabilities not merged`, and a meta-test fails when the skip condition is anything else.
  - _Requirements: 5.4, 5.12, 6.7, 19.1, 19.10_

- [ ] 4.11 Write the fail-closed tests for the proof isolation
  - **Property 17: A boundary that is not enforced makes the proof `did not run` and the hole NOT CLOSED**
  - Put it in `skeleton/tests/test_harden_isolation_failclosed.py`. Required and never dependent on the planter. For each result `denied`, `unavailable` and `compromised`: a `StubBoundary(result)` that reports it at the self-test and one that reports it after a Gate_Run, and for `compromised` a real hostile test through `LeakyBoundary` whose canary shows a breach. Assert that the proof is `did not run` with a reason that starts `proof isolation <result>:`, that no CAUGHT is stored, that the Selected_Hole is NOT CLOSED with that failing proof, that no Gate_Run starts after the first non-`enforced` fact, that a worktree with `required` false (agent, apply-check) never causes this, and that the recording gate saw no Gate_Run without a boundary object. A scope scan asserts that `gateruns.py` has no `isolated=False` call and `pipeline.py` has no `except` clause that calls `run_arm` again. `@settings(max_examples=10, deadline=None)` for the property form.
  - **Validates: Requirements 11.8, 12.7, 13.11, 14.7, 15.1, 15.3, 16.12, 19.5, 19.12, 22.1, 22.4, 22.5**

- [x] 4.12 Record the seal and the per-id evidence, and wire the H14 order into the pipeline
  - `hardenrecord.py`: `proofs.base` gains `seal` (`[{node_id, file, line, given}]`), `collect_run` (the `GateRunRecord` of the collect-only pass, `null` when it did not start), `per_id_runs` (each with its node id, answer, detail and `GateRunRecord`) and `per_id_form` (the fixed text `each sealed id, each round, each arm that selects it` for a Selected_Hole, `""` for an Unselected_Hole); `arm_floor` and `added_test_ids` are written from the seal. `proofs.escape.catches` and `proofs.fresh.catches` (the `CatchRuns`, each per-id run with `{rabbit_id, node_id, arm, rabbit, base_before, base_after}`, its answer, detail and `GateRunRecord`) are written the same way. The loader rejects, naming the key, a CLOSED with an empty seal, another `per_id_form`, `added_test_ids` that are not the seal's node ids, an `arm_floor` that the seal does not give, or a missing `executed` per-id run for some round, arm and sealed id that the arm selects. Extend the Property 13 generator of task 4.2 with these keys.
  - `pipeline.py`: the order apply check, `run_collect`, stripped baseline, base runs with `seal` and `per_id`, then escape, fresh and collateral with `seal`. Keep the collect records of the baseline runs per arm and seed for `recheck_seal`. A refusal by the identity check is NOT CLOSED `attempt check` with no proof run and no diff file; an isolation result other than `enforced` in the collect-only pass is the Base_Proof `did not run` with cause `isolation`.
  - _Requirements: 8.10, 10.7, 11.6, 11.7, 16.2, 16.4, 16.7, 16.8, 22.5_

### 5. CLI, the Engine edit and scans

- [x] 5.1 Implement `cli.py`
  - `run_harden`, `prepare`, `plan_text`, `promise_table`, `CREDITS_LINE` and `NO_HOLES_LINE`. Check inputs in the order of Requirement 1.15, with exit 2 for every input fault and for a missing `--confirm-credits` (nothing created, no live entry). The Tests_Path is the top-level `tests`, else `test`, of the Base_Commit, else exit 2 naming both. The Out_Folder checks (non-empty, inside the Repo, equal to or inside the Planter_Out) come before the credits gate. `--fresh` is an integer from 1 to 5, default 1. `--kiro-cli` goes through `drillcmd.check_kiro_cli`. No `--apply` option. `holes.partition` splits the Holes. Exit 1 for a missing capability, a `ContainmentError`, a removal or headcount failure, a changed repository, a stopped run or an unexpected error. `promise_table` reads the loaded record and prints one line per Hole of the input record: a Selected_Hole that is CLOSED as `CLOSED (machine-proved, person sign-off pending)` (a presentation string only; the stored state is the plain `CLOSED`), a NOT CLOSED Selected_Hole with its failing proof, an Unselected_Hole as `NOT RUN  not selected`. Print `output.apply_lines`, one `git -C <Repo> apply <diff>` line per Selected_Hole that is CLOSED and for no other Hole, and the final line with the CLOSED, NOT CLOSED and NOT RUN counts and the sessions started. Build the run with `pipeline.run(plan, breeder=PlanterBreeder(plan), boundary=isolation.OsBoundary())`. A record that the loader rejects is never printed as CLOSED.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 1.12, 1.13, 1.14, 1.15, 2.10, 2.11, 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 4.1, 4.2, 4.13, 8.1, 15.4, 15.7, 17.3_

- [x] 5.2 Make the Engine edit in `skeleton/redrabbit/__main__.py` (row 1 of the Engine-file change table)
  - In `_dispatch`, route `harden` to `redrabbit.hardener.cli.run_harden(argv[1:])`, and for exactly `-h` or `--help` print the captured help of `main` followed by one block that lists `harden` with its one-line help (`prove and propose tests that close the holes of a drill`). With no `harden` argument and not exactly `-h` or `--help`, behaviour stays byte-identical. Edit no other Engine file in this task (the second row, `gate.py`, is task 1.8).
  - _Requirements: 1.5, 18.2, 18.3_

- [x]* 5.3 Write CLI tests
  - Put them in `skeleton/tests/test_harden_cli.py`: one test per exit-2 fault of the design's step table, the order check with two faults at once, `python -m redrabbit --help` (subprocess) lists `harden`, no `--apply` option, the credits gate leaves nothing, a run with no holes prints `no holes: nothing to harden` and writes an empty record, the capability refusal exits 1 with nothing started in the current tree, a missing `tests`/`test` folder exits 2 naming both. Presentation assertions on a canned loaded record: a CLOSED Selected_Hole prints `CLOSED (machine-proved, person sign-off pending)` while the stored `state` stays `CLOSED`; a NOT CLOSED hole prints its failing proof; an Unselected_Hole prints `NOT RUN  not selected`; the apply lines name only CLOSED Selected_Holes; the final line holds the three counts.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 1.12, 1.13, 1.15, 2.10, 3.1, 3.4, 3.5, 3.6, 3.7, 4.1, 8.1, 15.4, 15.7, 17.3_

- [ ]* 5.4 Write the scope and scan tests
  - Put them in `skeleton/tests/test_harden_scope.py`: every `open(` has `encoding=`, no `shell=True`, no `--trust-all-tools`, no import from `apps` under `skeleton/`, the literal `OFF_LIMITS` tuple of the design checked against the paths this file declares and the Engine-file change table (equal, under a folder entry, or matching a pattern fails and names the path), the Engine-file change table has exactly two rows (`__main__.py`, `gate.py`) and no path of `procguard.py` or `gateenv.py` appears in this file unless the conditional row was added, `gateruns.py` has no `SeededPytestGate()` call without `isolation=`, `pipeline.py` has no retry of `run_arm` without the boundary, `isolate_launcher.py` imports nothing of `redrabbit`, `judge_plugin.py` imports only the standard library and `pytest` (H14), `StubBoundary`, `LeakyBoundary` and the string `test-double` appear only under `skeleton/tests/`, and no hardener module imports a promise map renderer or writes a Drill_Record.
  - _Requirements: 5.2, 17.2, 18.2, 18.3, 18.4, 18.6, 19.7, 22.5, 22.10_

- [ ] 5.5 Write the pin tests
  - Put them in `skeleton/tests/test_harden_pins.py`. Non-optional. Each planter or Engine name the hardener imports exists (`agents.guarded_run` parameters, `drill.live_worktree`, `procguard.exclusive_run`, `procguard.escapes_pending`, `launchfail.launch_failure`, `planter.rules.is_test_path`, `claims.sanitize_promise_id`, the stage names of `planterbridge`, `replay._patch_id`, `drillcmd.check_kiro_cli`, `drillcmd.cleanup_captured`, `agents._closing`, `worktree._remove_tree`, `gate.SeededPytestGate.run`). Each planter name skips per name with the reason `planter capabilities not merged` when the planter is absent. A second test compares `stand_in_is_test_path` and `output.atomic_write_bytes` with the planter's when present. The `gate.py` pins never skip: `SeededPytestGate.__init__(isolation=None)` exists, `SeededPytestGate()` on a tiny suite returns a `detail` with exactly the old keys, with an isolation `detail["executed_test_ids"]` is present, and, for H14, `SeededPytestGate.collect`, the `node_ids` keyword of `run` and `detail["judge"]` exist.
  - _Requirements: 18.1, 19.9_

- [ ] 5.6 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 5.7 Write the Unselected_Hole example tests
  - Add to `skeleton/tests/test_harden_unselected.py`. Required. A drill record with two Holes and a run through the CLI and `StubBoundary(enforced)` with `--promise` naming one: the Harden_Record holds both promises exactly once, the unselected one is `NOT RUN` with the reason `not selected`, no diff and no failing proof, the printed table shows it, no apply line names it, no worktree or session was created for it, and the loader rejects a `CLOSED` state with `selected` false and a `NOT RUN` with `selected` true.
  - _Requirements: 2.11, 15.5, 15.6, 15.7, 16.7, 19.13_

### 6. Acceptance folder and the driver run

- [x] 6.1 Create the acceptance checker and folder README
  - Create `apps/line/acceptance-hardener-cachetools/check_acceptance.py`: reads `harden-record.json` with `redrabbit.hardener.hardenrecord.load_file` and prints PASS only when a promise is CLOSED with its four proofs `passed`, its `diff_path` file exists, and the Fresh_Rabbit's answers show CAUGHT. A record that the loader rejects, or any missing piece, prints a non-PASS verdict.
  - Create `apps/line/acceptance-hardener-cachetools/README.md` as a template with empty fields for the commands, dates, Credit_Readings and result. It states that CLOSED means machine-proved and that the sign-off decision is recorded in `signoff.md` only.
  - _Requirements: 16.1, 20.3, 20.7, 21.3_

- [x] 6.2 Create the `signoff.md` template
  - Create `apps/line/acceptance-hardener-cachetools/signoff.md`: names the maintainer, the Promise_Id, the path of the Proposed_Diff, the questions "does the test check the promise as the spec words it" and "does the test hold a tautology or an assertion that cannot fail", and the lines `signed off by`, `date` and `decision` (`accepted` or `rejected`). The decision line is left empty.
  - _Requirements: 21.1, 21.2_

- [x] 6.3 Write tests for the checker
  - Create `apps/line/tests/test_check_acceptance_hardener.py`. Non-optional. It loads `check_acceptance.py` by file path with `importlib.util.spec_from_file_location`, because the planter's folder holds a module of the same name. Canned records only, no Kiro: PASS for a CLOSED promise with four passed proofs, enforced isolation facts, an existing diff file and a CAUGHT fresh answer; each missing piece, and a record that the loader rejects, gives a non-PASS.
  - _Requirements: 20.7_

- [ ] 6.4 Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 6.5 Driver task: harden a real hole on cachetools v7.2.3 and show it CLOSED
  - The Driver runs this task by hand. A Kiro session and the test suite never run it. It needs the planter merged (`caps.check() == []`), a Kiro login and credits. This task starts `kiro-cli`, so it is not part of any automated test.
  - The exhibit is cachetools v7.2.3 (the Cachetools_Exhibit, commit `eba200635273fe45b67e669b84cb45f995b27c24`, rabbits and spec in `apps/line/exhibit-cachetools/`). The run is live on WSL2 with Landlock ABI 3 or higher (`isolation_linux.py`, no `bwrap`). The Windows AppContainer boundary stays unexercised by this task. Do not change the cachetools checkout and apply no Proposed_Diff to it.
  - Step 1, the planter's hole-gate run: start from the planter's output on cachetools v7.2.3 (its `plant` run; if the drill yields no Hole, add one or two under-tested `docs/index.rst` promises and `plant` once more). Run the drill with `--gates examples full` (no credits) so the record's holes escaped every gate that ran. Record this run for the video (screen recording or transcript).
  - Step 2: from that `drill-record.json`, pick at least one promise whose rabbit escaped the full suite and is a Hole under Requirement 2.
  - Step 3, the harden run: `python -m redrabbit harden --repo <cachetools checkout at v7.2.3> --spec <spec folder of the Cachetools_Exhibit> --record <drill-record.json> --planter-out <planter out> --out <new folder> --confirm-credits --promise <hole id> --fresh 1`. Record this run for the video. The run needs a working proof boundary (Landlock ABI 3 or higher on WSL2 Linux; Windows AppContainer is not exercised); with none, every proof is `did not run` and the result is recorded as it is.
  - Step 4: store the output under `apps/line/acceptance-hardener-cachetools/` (`harden-record.json`, the Proposed_Diff, the recordings or transcripts of both runs). Fill in the README with the commands, dates, Credit_Readings and result. Run `check_acceptance.py`.
  - Expected result: at least one promise shown as `CLOSED (machine-proved, person sign-off pending)` with its Escape_Proof passed and one fresh rabbit CAUGHT by a New_Test_File. If no promise is CLOSED, record the result as it is with each failing proof named, and do not edit the record.
  - Separate step, not part of this task: the maintainer reads the new test and fills in `signoff.md` (`signed off by`, `date`, `decision`) after the run. No task, test or Kiro session fills in the decision.
  - _Requirements: 3.7, 4.13, 11.1, 12.1, 13.1, 15.1, 15.4, 17.4, 20.1, 20.2, 20.3, 20.4, 20.5, 20.6, 20.7, 21.2, 21.3_

### 7. A venv interpreter inside the Windows boundary

- [x] 7.1 Write the failing tests for the grant decision and the self-test reason
  - Create `skeleton/tests/test_harden_win_venv.py`. Fakes only: `NativeLayer._icacls` is replaced by canned `icacls` text, and the self-test runs with a fake runner. No AppContainer profile, no `icacls`, no `RR_NATIVE_WINDOWS_ISOLATION`.
  - A venv root whose ACL holds stale `S-1-15-2-1…` package entries and no `ALL APPLICATION PACKAGES` entry is not readable by all packages, and `grant_list` grants it, its site-packages and the base root read and execute, and grants nothing above a root. Deny, inherit-only, no-propagate and read-only entries do not count. The standard `Program Files` entries (`(RX)` and `(OI)(CI)(IO)(GR,GE)`) and an inherited `(I)(OI)(CI)(RX)` still count.
  - A probe that exits 106 with `No pyvenv.cfg file` on standard error gives a self-test reason with the exit status and that fixed phrase, and no home path, absolute path or user name.
  - _Requirements: 23.1, 23.2, 23.3, 23.5_

- [x] 7.2 Make the grant decision exact
  - In `isolation_windows.py`, add a pure `app_packages_can_read_text(text, is_dir)` and have `NativeLayer.app_packages_can_read` use it.
  - _Requirements: 23.1, 23.2, 23.4_

- [x] 7.3 Put a stderr hint in the self-test reason
  - In `isolation.py`, `_self_test_in` appends the hint of `_stderr_tail` when the probe did not report (since task 7.6 a fixed phrase from an allowlist, never text from standard error).
  - _Requirements: 23.3, 23.4_

- [x] 7.4 Gate the real-boundary tests on Windows
  - In `skeleton/tests/_harden_world.py`, add `real_windows_boundary_skipped(platform, env)` and the mark `needs_native_windows` (skip on Windows unless `RR_NATIVE_WINDOWS_ISOLATION=1`, never on Linux). Put it on every test of `test_harden_isolation_malicious.py` (`pytestmark`) and on `test_end_to_end_with_the_real_boundary_and_a_valid_stand_in_test`.
  - A test in `test_harden_win_venv.py` checks the condition and reads both files with `ast` (it imports neither and runs neither). No Kiro session runs either file on Windows before the gate is committed.
  - _Requirements: 23.6_

- [x] 7.5 Close the round 3 review findings (hostile icacls entries, spaced paths in the tail)
  - Tests first in `skeleton/tests/test_harden_win_venv.py`, every hostile input of the review: `(DENY,RX)`, `(RX,DENY)`, `(DENY)`, an unknown word or group, `EVIL\`, `DOM\x` and `xAPPLICATION PACKAGE AUTHORITY\` before the name, on the first line and indented, alone and next to a good entry, and a first line that does not start with the path; stderr tails with a quoted and an unquoted path with spaces (home, cloud-sync name, drive, UNC, POSIX, relative, `~`), a bracket or semicolon inside a path, an unclosed quote, a word between two path parts, a window cut inside a line, and a property test that no word of a path with spaces reaches the tail.
  - `isolation_windows.app_packages_can_read_text(text, is_dir, path)`: the entry must start with the exact name or `APPLICATION PACKAGE AUTHORITY\` and the name; a look-alike line, a group with `DENY` or an unknown word gives `False`.
  - `isolation._stderr_tail`: a quoted string that holds a path is one path; the whole tail is left out when an unquoted path word does not end its line or a plain word stays between two path parts. (Replaced by task 7.6: the path scrub is gone.)
  - _Requirements: 23.1, 23.3, 23.4, 23.5_

- [x] 7.6 Replace the scrubbed stderr tail with a fixed allowlist of start-up messages (round 4 review)
  - Tests first in `skeleton/tests/test_harden_win_venv.py`: every hostile stderr input of both reviews (a quote that closes inside a path, `\'` in the path-config dump, mixed quotes, spaced paths quoted and unquoted, UNC, `file:///`, an unclosed quote, NBSP, em space and zero-width space, brackets and `;` inside a path, multi-line input, `%USERPROFILE%`, `~\`, the home path, a window cut inside a line) gives either exactly one allowlist phrase or no hint, and no character of the input outside that phrase; a property test over random text and paths around the phrases says the same.
  - `isolation._stderr_tail`: return `"; stderr: " + phrase` for the allowlist phrase whose occurrence ends last in the last 4000 characters, else `""`. Remove `_QUOTED`, `_BETWEEN`, `_PATH_END`, `_SEPARATED`, `_HOME_REST`, `_CONTROL`, `_quoted_path` and `_TAIL_LIMIT`, and `output.scrub_identity` and `output.holds_private`, which nothing else uses.
  - _Requirements: 23.3, 23.4, 23.5_

- [x] 7.7 Write the failing tests for the cleanup on every path and the start-up budget (verify 2 of the real run)
  - Fakes only, in `skeleton/tests/test_harden_isolation_windows.py` and `skeleton/tests/test_harden_win_venv.py`. No AppContainer profile, no `icacls`, no `RR_NATIVE_WINDOWS_ISOLATION`.
  - A fake runner that plays a launcher killed after its grants (journal written, no `finally`, the runner returns `None` for a timeout or raises): the self-test still removes every journalled grant and the profile with the fake layer, the journal is empty afterwards, and the reason is `the probe timed out after <E> s (start-up budget <B> s)` with no stderr text. A removal that fails, or a path that still names the SID afterwards, leaves the run in the journal and fails closed with a fixed text.
  - The launcher path: `run_sandboxed` kills the process tree (`kill_tree`) before the first revoke, also when the process start raises; `remove_run` checks every removed path after the profile is deleted.
  - The budget: the constant, the override from 10 to 3600, and every other value (empty, text, `nan`, `inf`, out of range) leaving the constant; the budget reaches the runner.
  - The grant list: a root inside another root gets no grant; for a venv whose base site-packages is left out, the base root and its `Lib` are granted on themselves only, their files on themselves only, their other folders with inheritance, the left-out folder nothing; a left-out folder that holds a root is not left out; over 4096 grants or a folder that cannot be listed is `Unavailable`. The gate's default left-out list for a venv holds the base site-packages only when it is not on `sys.path` and holds no root.
  - _Requirements: 23.5, 23.7, 23.8, 23.9, 23.10_

- [x] 7.8 Remove the grants of a killed launch and kill the tree first
  - `isolation_windows.py`: `NativeLayer.create_process` puts the command in a Job Object of the launcher (created suspended, assigned, resumed) and `kill_tree` terminates it; `run_sandboxed` calls `kill_tree` in `finally` before `remove_run`; `remove_run` revokes, deletes the profile, checks each path with `grant_present` and keeps what failed in the journal (one write); `NativeLayer.grant_present` reads the ACL.
  - `isolation.py`: `_BoundaryIsolation.release_grants` removes the journalled grants and the profile of its own run (after `run_contained` has killed the job) and checks the journal; the self-test calls it in `finally` around the runner, and `mechanism_errors` calls it before it reads the markers. `OsBoundary` takes `windows_layer` and `grant_journal` (tests).
  - _Requirements: 23.4, 23.7, 23.8_

- [x] 7.9 The start-up budget and grants that do not walk unused trees
  - `isolation.py`: `SELF_TEST_BUDGET_SECONDS`, `self_test_budget(env)` and the timed-out reason with the elapsed and the budget. The plan carries `interpreter_skip`, the base site-packages of a venv interpreter that it does not read.
  - `isolation_windows.py`: `grant_list` grants only the outermost roots and splits a root above a left-out folder (`RIGHTS_SELF` on the folder and its files, `RIGHTS_READ` on its other folders), with `MAX_GRANTS`.
  - _Requirements: 23.2, 23.9, 23.10_

- [x] 7.10 Write the failing tests for the round 5 review (fakes only)
  - In `skeleton/tests/test_harden_isolation_windows.py`, `skeleton/tests/test_harden_win_venv.py` and `skeleton/tests/test_harden_boundary.py`. No AppContainer profile, no `icacls`, no `RR_NATIVE_WINDOWS_ISOLATION`.
  - No widening: a link or junction in a listed folder is `Unavailable` and never granted; a protected entry is not granted and not listed; a state that cannot be read is `Unavailable`; a property test over random trees that the reach of the new grants is a subset of the reach of trunk's grants; the native layer adds `/L` for a link.
  - Journal: an unreadable or malformed journal raises and no grant is made; the lock is exclusive and held across a read-modify-write; a reopened profile keeps its outstanding paths; an ACL read error after a removal keeps the path, also when the path is gone.
  - Cleanup order: a gate exception after `start` still calls `finish` and `release_grants`; a tree that does not end revokes nothing, keeps the run in the journal marked compromised, and the gate leaves it alone.
  - Budget: a no-break space, a space, a newline, one digit or Unicode digits leave the constant.
  - Fixed texts: grant, revoke, check, list and launcher marker failures name no base name and no exception text; the gate drops a marker text that is not fixed.
  - Linux: the gate thread lives through a probe longer than 120 s and a vanished thread fails the self-test.
  - _Requirements: 23.5, 23.11, 23.12, 23.13, 23.14, 23.15, 23.16_

- [x] 7.11 No widening and a journal that fails closed
  - `isolation_windows.py`: `grant_list` inspects every listed entry (`layer.inspect`); `NativeLayer.inspect`, `/L` in `grant`, `revoke` and `grant_present`; `JournalError`, the lock file, the strict load, the merging `open_run`, `mark_compromised`; `grant_present` raises on every read error.
  - _Requirements: 23.11, 23.12_

- [x] 7.12 Cleanup order, the budget, fixed texts and the Linux gate thread
  - `gateruns.py`: `finish` and `release_grants` on every exception path. `isolation_windows.run_sandboxed`: no revoke when `kill_tree` fails. `isolation.release_grants` leaves a compromised run. `self_test_budget` checks the raw value. Fixed failure texts in `isolation_windows.py` and `isolate_launcher.py`, and `mechanism_errors` copies only fixed marker texts. `_gate_bait` holds the thread until the self-test ends and the self-test fails when it is gone.
  - _Requirements: 23.13, 23.14, 23.15, 23.16_

- [x] 7.14 Write the failing tests for the round 6 review (fakes only)
  - In `skeleton/tests/test_harden_isolation_windows.py` and `skeleton/tests/test_harden_win_venv.py`. No AppContainer profile, no `icacls`, no `RR_NATIVE_WINDOWS_ISOLATION`, no real boundary.
  - Grants: `test_interpreter_grant_requires_the_same_plain_root_at_commit` (root and ancestor identity, protection and a raw reparse tag that `lstat` hid change between the check and the grant; the grants stay inside trunk's reach and a refused plan starts no child).
  - Journal: `test_cleanup_preserves_unverified_journal_entries` (empty SID, late append, same-path regrant, partial revoke, takeover) and a reopen that is refused before the pid, SID or compromised flag changes.
  - Tree: `test_unknown_tree_state_never_authorizes_revoke`, `test_a_failed_job_query_is_not_zero_processes`, and a sweep that revokes a flagged run only when `layer.tree_gone` confirms it.
  - Gate: an interrupted recovery `finish` still releases once in all three modes; `test_completed_self_test_keeps_first_release_failure`; `test_compromised_gate_reasons_are_fixed_in_records`; the budget strings `3600.0000000000000001` and `09.9999999999999999`.
  - _Requirements: 23.7, 23.11, 23.12, 23.13, 23.14, 23.15_

- [x] 7.15 Round 6 fixes: grants bound to the checked object, a journal that keeps what is outstanding, a tree that must be seen empty
  - `isolation_windows.py`: `grant_list` inspects the roots it grants (`inspect_root`, link roots refused) and binds each checked entry to its identity (object and ancestors); `run_sandboxed` calls `commit_check` while it holds the object (`NativeLayer.hold`) and again before the process starts; `NativeLayer` reads raw attributes, tag and identity from a handle that follows no link. `Journal.open_run` reopens only its own, not compromised, run; `remove_run` keeps an entry with grants and no SID, and `drop_verified` removes only verified paths from the entry that was seen (same pid, SID, start time, no later grant). `run_sandboxed` marks the run `unconfirmed` before the process starts and clears it only after `kill_tree` saw zero processes; `sweep` revokes a flagged run only after `layer.tree_gone` (a named Job Object that is gone or empty).
  - `procguard.py`: a failed job query is unknown, not zero; `tree_confirmed` records per thread whether every contained run ended with a job confirmed empty. `isolation.py`: `release_grants` revokes only after `tree_confirmed`; the first release failure is kept; the budget range is checked on the decimal before the float. `gateruns.py`: `finish` and `release_grants` once on every path including an interrupt; fixed texts for start, gate, finish, export and cleanup failures.
  - _Requirements: 23.7, 23.11, 23.12, 23.13, 23.14, 23.15_

- [x] 7.16 Write the failing tests for the round 7 review (fakes and pure functions only)
  - In `skeleton/tests/test_harden_win_boundary8.py`, with the existing files adjusted where a rule changed. No AppContainer profile, no `icacls`, no `RR_NATIVE_WINDOWS_ISOLATION`, no real boundary.
  - Grants: a split interpreter root is `Unavailable` by default; the `BY_HANDLE_FILE_INFORMATION` layout read through a faked `kernel32` (and the 52-byte offsets); the ACE goes through `grant_held` on the held handle and never by pathname.
  - Journal: cleanup cannot snapshot between `record_grant` and the mutation; a failed PID lookup is unknown liveness; the job record and version 2 are written before the launch; a legacy or unproven entry is retained; a missing job name proves nothing outside its session.
  - Tree: a child that is not confirmed ended is not closed and `kill_tree` fails; an interrupt while binding the watcher still tears down; the launch is pending before the process starts; the last wait of the job container is bounded.
  - Records: a failed worktree is `label/tree` and the whole serialized entry holds no account or TEMP path.
  - _Requirements: 23.7, 23.11, 23.12, 23.13, 23.14, 23.15_

- [x] 7.17 Round 7 fixes: fail closed on split roots, ACE through the held handle, one lock for grant and cleanup, job generation in the journal, confirmed child exit, pending launches, opaque failed worktrees
  - `isolation_windows.py`: `SPLIT_ROOTS` is False, so a root with a left-out folder raises `Unavailable` before any grant (a venv on a stock install is therefore `Unavailable` until the owner decides how to secure inheritance); `by_handle_structure` (three 8-byte `FILETIME`s as two `DWORD`s each); `hold` opens with read-control and write-DAC, `grant_held` writes the DACL with `SetSecurityInfo` on that handle; `run_sandboxed` holds the journal lock from `record_grant` through the mutation; `new_job` and the job record (name with a fresh generation, session) go into the journal in `open_run`; `JOURNAL_VERSION` is 2, version 1 entries load as legacy; `sweep` removes only an entry whose launcher is confirmed dead (`pid_alive` is `False`, never a failed lookup) and whose job record `tree_gone` confirms; `create_process` ends a child the job refused and waits, bounded, for its exit, and keeps its handle (`_stray`, checked by `kill_tree`) when that is not confirmed.
  - `procguard.py`: `_begin_launch` marks each launch pending before the process starts; the watcher binding is inside the teardown; the last wait of `_WindowsContainer.kill` is bounded by the drain deadline. `gateruns.py`: a failed worktree is recorded as `<opaque label>/tree`.
  - _Requirements: 23.7, 23.11, 23.12, 23.13, 23.14, 23.15_

- [x] 7.18 Object identity at mutation: read on the held handle, journalled, verified again at cleanup
  - Test first in `skeleton/tests/test_harden_win_boundary9.py` (fakes and pure functions): another object or a link behind the held handle while a pathname lookup still shows the checked object is refused before any ACE; the journal holds `ids[path] = [volume, file index]` before each ACE; cleanup keeps the entry for a replaced name and for a grant journalled without an identity, and revokes through the handle only for the same object; `held_state` reads the held handle and opens no name; `held_kind`; `acl_names_sid` on known ACL bytes.
  - `isolation_windows.py`: `held_check` compares kind and identity from `layer.held_state(held)` (`GetFileInformationByHandle`, the reparse tag and `GetSecurityInfo` on the mutation handle) against what `grant_list` bound, and returns the identity that `record_grant` journals; `remove_run` opens each journalled object with `hold`, compares the identity on that handle, and only then calls `revoke_held` and `present_held` on it (`T_OBJECT` keeps the entry otherwise). Layers without handles keep the pathname calls.
  - _Requirements: 23.7, 23.11, 23.12, 23.15_

- [x] 7.19 One serialisation for DACL changes on a shared object
  - Test first: a fake forces the old interleaving (a grant reads the shared root's DACL, cleanup of another run revokes and verifies its SID, the grant writes the DACL back), and asserts the removed SID is not restored while its entry is dropped; revoke and verification run while another journal object cannot take the lock; the self-test's release runs while `procguard.exclusive_run` is held.
  - `isolation_windows.py`: `remove_run` holds the journal lock from the snapshot through every revoke, verification and `drop_verified`. `isolation.py`: `_release_once` decides and removes under the journal lock; the self-test runs the probe and `release_grants` inside `procguard.exclusive_run`, so the release comes before the contained-run lock is released.
  - _Requirements: 23.7, 23.12, 23.13_

- [x] 7.20 Child assignment: pending in the journal, the handle kept across interrupts, no inner-job proof for a pending child
  - Test first: `assigning` is in the journal before `create_process`; a `KeyboardInterrupt`, `SystemExit` or `OSError` from `create_process` with an empty inner job and an unconfirmed child revokes nothing and keeps the entry; the sweep keeps a pending entry whose launcher is dead and whose inner job is gone; the gate revokes a pending entry only after the outer job drained; through a faked `kernel32`, an interrupt at assignment leaves the child handle open, `kill_tree` fails until the child's exit is confirmed, and `on_assigned` runs only after `AssignProcessToJobObject`.
  - `isolation_windows.py`: `Journal.mark_assigning`/`clear_assigning`; `run_sandboxed` marks the run before the child is created and clears it only when the inner job took the child (`on_assigned`), the layer saw its exit, or `child_gone` confirms it; `remove_run` refuses a pending entry unless the caller confirmed the child's exit or the outer drain (`child_confirmed`, passed by the gate after `tree_confirmed`); `NativeLayer.create_process` keeps the `PROCESS_INFORMATION` from before `CreateProcessW` until the exit is confirmed, on every exception (`BaseException`); `kill_tree` settles that child through its own handle.
  - _Requirements: 23.7, 23.8, 23.13_

- [x] 7.21 One DACL lock across journals and sessions: bounded and fail closed
  - Test first in `skeleton/tests/test_harden_win_boundary10.py` (fakes and pure functions, no kernel object): the forced interleaving of 7.19 with the cleanup and the grant on two journal paths (two TEMP folders) for one shared interpreter root does not restore the removed SID while its entry is dropped; another process (another `DaclLock` on the same fake machine mutex) cannot take the lock during `held_state` and `grant_held`, during `revoke_held`, `present_held` and `drop_verified` of `remove_run`, or during the gate's `release_grants`; a lock held elsewhere past the wait makes no grant (`T_DACL_LOCKED`), and keeps the entry in `remove_run` and in the gate cleanup; a lock that cannot be made fails closed (`T_DACL_LOCK`); `NamedMutex` through a faked `kernel32` (one fixed `Local\` name, not owned at creation, a bounded wait, `WAIT_ABANDONED` counts as owned, release before close).
  - `isolation_windows.py`: `DaclLock` (a re-entrant thread lock plus `NamedMutex(DACL_LOCK_NAME)` on Windows, waits at most `DACL_LOCK_WAIT_SECONDS`, raises `DaclLockError`, a `JournalError`), one per process (`dacl_lock`, `Journal.dacl`), always taken before the journal lock: `run_sandboxed` holds it from the DACL read through the grant write, `remove_run` from the snapshot through every revoke, verification and `drop_verified`. `isolation.py`: `_release_once` (the self-test release and the ordinary gate cleanup in `finish`) holds it around the decision and `remove_run`.
  - _Requirements: 23.7, 23.12, 23.13_

- [x] 7.22 The DACL mutex is global: one lock for every session that can mutate the same root
  - Test first in `skeleton/tests/test_harden_win_boundary10.py` (a fake `kernel32` that gives a `Local\` name a different mutex per session and a `Global\` name one shared mutex; no kernel object): two sessions (two `DaclLock` on that fake), two journals and one interpreter root run the interleaving of 7.19 and do not restore the removed SID while the entry is dropped; the fake itself tells the two namespaces apart; `DACL_LOCK_NAME` is one fixed `Global\` name; a `Global\` mutex that cannot be created fails closed (`T_DACL_LOCK`, no grant) and no `Local\` name is ever created as a fallback.
  - `isolation_windows.py`: `DACL_LOCK_NAME = "Global\\RedRabbit-proof-dacl"`. The wait, the 30-second shared deadline, `WAIT_ABANDONED` handling, the lock scope and the fail-closed acquisition are unchanged: on failure or timeout no grant, and a cleanup keeps its journal entry.
  - _Requirements: 23.7, 23.12, 23.13_

- [x] 7.23 The absence proof accepts a held root the probe cannot reach, when the gate's own scan is clean
  - Test first in `skeleton/tests/test_harden_absence.py` (fakes and pure functions; no AppContainer, no `icacls`): `_absence_proof` counts an `unreachable` root with no held name as covered; an `unreachable` root with a held name in it, a root in neither list, a root in both lists, and a missing, `None`, non-list, non-string or empty `unreachable` field are a skipped check; the real probe source, run without a sandbox on a held root that does not exist, reports it in `absence["unreachable"]` and not in `roots`; a self-test whose report moves a clean extra root to `unreachable` passes, and one whose moved root holds a held name does not. Against `5d8e480` three of these fail on behaviour.
  - `isolation.py`: the probe lists each held root it could not reach in `absence["unreachable"]` (`roots` unchanged); `_absence_proof` reads it and applies the rule of Requirement 23.17.
  - _Requirements: 23.17_

- [x] 7.24 Round 13: an unlistable unreachable root is never covered; a denied parent of the tree does not stop collection; no `cache_dir` override
  - Test first (fakes and pure functions; no AppContainer, no `icacls`). `skeleton/tests/test_harden_absence.py`: a held root that is a directory, that the probe reports in `unreachable` and whose listing raises `PermissionError` on the gate side is a skipped check (it passed before the change); `_absence_hits` is lenient by default and raises `OSError` with `strict=True`. `skeleton/tests/test_harden_judge_boot_ancestor.py`: a tree whose parent `os.stat` raises `PermissionError` runs through the bootstrapper and exits 0, the same fake under plain pytest exits 2, a root `conftest.py` still loads, a `PermissionError` inside the tree and on a non-ancestor still errors, and a missing `_get_directory` exits 98. `test_harden_boundary.py` and `test_harden_boundary_judge.py`: the wrapped command carries no `cache_dir` override. `test_harden_isolation_failclosed.py`: the `_facts` fixture gives an `enforced` row a passed self-test and an unchanged canary (the evidence check of `states.py`; every assertion kept).
  - `isolation.py`: `_absence_hits(..., strict=False)`; `_absence_proof` uses `strict=True` for an unreachable root; `wrap_command` drops `-o cache_dir=`. `judge_boot.py`: `_ancestor_forgiving` replaces `_pytest.config._get_directory` before `pytest.main`.
  - _Requirements: 22.13, 23.17_

- [ ] 7.13 Driver task: the real Windows run
  - The Driver runs `test_harden_isolation_windows.py` with `RR_NATIVE_WINDOWS_ISOLATION=1`, the malicious tests and the real-boundary pipeline test on Windows, in the bounded run the owner approved, and counts the AppContainer profiles and the `S-1-15-2-` entries on the base Python and venv top folders before and after. No Kiro session runs this task.
  - _Requirements: 23.5, 23.6, 23.7, 23.9, 23.10, 23.11, 23.12, 23.13_

### 8. Pre-live fixes (before task 6.5)

- [x] 8.1 Redact unsafe proof identifiers instead of refusing the record
  - In `skeleton/redrabbit/hardener/output.py`, replace the refusal of `check_id` for proof identifiers by one stable redacted form (Requirement 24.2), used in every id field, in the junit spellings of `failing_test_ids` and inside the display text. Promise ids, rabbit ids and run labels stay refused. Tests first, each failing on 4934036: the four ids `test_u[http://x]`, `test_p[/etc/x]`, `test_m[a@example.com]` and `test_k[key=/v]`, an id that holds the user name, and `cli._report` writing and loading the record.
  - _Requirements: 24.1, 24.2, 24.3_

- [x] 8.2 Make every field of the written record public
  - In `output.py`, scrub the keys that the site never reads: locations become `<private>` unless they are relative and safe, free text is scrubbed when it holds a private part, a scrubbed prompt gets its own sha256 and length, and a home path left anywhere refuses the record. No private copy is written. `.gitignore` matches `apps/line/acceptance-hardener-cachetools/private/`, and the acceptance README says that raw transcripts go there. The checker and the site loader read none of these keys, so they do not change. Test first: a full pipeline run (stub boundary) whose repo, temp folder and `kiro-cli` stand-in sit under a home path with a synthetic user name, with no absolute path, home path or user name anywhere in the written record bytes.
  - _Requirements: 24.4, 24.5_

- [x] 8.3 Scrub the whole path below the home path
  - `scrub_text` replaces the home path and the rest of the path chunk by one `<path>`. Test first.
  - _Requirements: 24.6_

- [x] 8.4 Run the acceptance checker on a pipeline-written record
  - A test runs `apps/line/acceptance-hardener-cachetools/check_acceptance.py` on the record of the pipeline run of 8.2 (stub boundary, a sealed test with an unsafe parameter) and expects `VERDICT: PASS`.
  - _Requirements: 24.7, 20.7_

- [x] 8.5 Catch an absolute path wherever it starts, in the scrub and in a final guard
  - In `output.py`, add `_ABS_START` (a separator after any character that is not a path-name character, an option word that runs into a separator, `~/`, `/mnt/<drive>/Users/` anywhere, and the URL-encoded separators), use it in `outside` and `unsafe_text`, let `scrub_text` replace such chunks before `report.redact`, and add the final guard over every value and key of the serialised record. Tests first in `skeleton/tests/test_harden_prelive_paths.py`, each failing on the branch before the fix: every probe value of the review (`` `/mnt/c/Users/bob/proj` ``, `` `/srv/data/secret.txt` ``, `-C/srv/repo`, `@/srv/args.txt`, `-C/srv/kiro`, `` `/opt/bob/notes` ``, `` x`/srv/wt ``, `` `/etc/shadow` ``) and one per separator and encoded form, in `prompt_text`, `launch_args`, `kiro_cli_prefix`, `isolation_notes`, worktree `path`, `escapes`, `headcount.message`, `session.reason` and the other free-text fields; the guard refusing a record when the scrub is disabled, with no file written and `cli._report` exiting 1.
  - _Requirements: 24.8, 24.9, 24.10_

- [x] 8.6 Make the identifier swap near linear
  - Replace the identifiers x texts loop of `_Ids.swap` by a compressed trie with one left-to-right pass (`_Prefixes`). Tests first: 100 000 unsafe ids over 20 000 texts through `_Ids` within 20 s, a record with 100 000 unsafe ids and 20 000 judge errors written within 60 s, and the longest id replaced at each place.
  - _Requirements: 24.11_

- [x] 8.7 Run the record tests on the merged tree
  - Merge trunk into the branch first, then run `test_harden_prelive.py`, `test_harden_prelive_paths.py`, `test_harden_output.py`, `test_harden_record.py`, `apps/line/tests/test_check_acceptance_hardener.py` and `test_report_hardenread.py` in WSL Ubuntu-24.04 from a `git archive` copy, and the stub-only ones on Windows.
  - _Requirements: 24.8, 24.9, 24.10, 24.11, 19.8_

- [x] 8.8 Make the identifier swap linear in the worst case
  - Replace the trie walk of `_Prefixes` (one walk from every candidate place, so text length x trie depth) by an Aho-Corasick automaton with failure links over the reversed identifiers: one pass over the reversed text gives, for each place, the longest identifier that starts there, and one pass from left to right replaces them without overlap, as before. Tests first in `skeleton/tests/test_harden_prelive_paths.py`, each failing on the branch before the fix: the review's record (identifiers `"t"*k + "::t[/]"`) at four times its size (k = 1 to 2 400, a 240 000-character `errors` entry) written in under 5 s, and a record of that kind of 12 MiB to 16 MiB written in under 30 s; and a property test that `_Prefixes.replace` equals a plain leftmost-longest reference on random identifiers and texts. The outputs of every existing test stay the same.
  - _Requirements: 24.11, 24.12_

- [x] 8.9 Run the record tests on the merged tree, round 3
  - Merge trunk into the branch first, then run `test_harden_prelive.py`, `test_harden_prelive_paths.py`, `test_harden_output.py`, `test_harden_record.py`, `apps/line/tests/test_check_acceptance_hardener.py` and `test_report_hardenread.py` in WSL Ubuntu-24.04 from a `git archive` copy, and the stub-only ones on Windows.
  - _Requirements: 24.11, 24.12, 19.8_

- [x] 8.10 Build the swap automaton and scan in linear time, whatever the identifiers
  - In `_Prefixes`, insert each reversed identifier into the trie directly (no sort, no `_common_prefix`), and drive the scan from the root transition dictionary and the goto and failure links instead of the root character-class regex. Tests first in `skeleton/tests/test_harden_prelive_paths.py`: two identifiers of 200 000 characters that share their last 199 999 built under a tight bound with no sort and no comparison of one identifier with another; a 30 000-character text with no match scanned with 32 and with 4 096 distinct non-BMP last characters, the two times within a small constant factor; and a seeded randomized comparison with a naive leftmost-longest, non-overlapping reference. The outputs of every existing test stay the same.
  - _Requirements: 24.12_

- [x] 8.11 Run the record tests, round 4
  - Run `test_harden_prelive.py`, `test_harden_prelive_paths.py`, `test_harden_output.py`, `test_harden_record.py`, `apps/line/tests/test_check_acceptance_hardener.py` and `test_report_hardenread.py` in WSL Ubuntu-24.04 from a `git archive` copy, and the stub-only ones on Windows.
  - _Requirements: 24.11, 24.12, 19.8_

## Notes

- Tasks marked with `*` are optional: 1.3, 1.4, 2.4, 2.5, 2.7, 2.9, 3.8, 4.2, 4.4, 5.3 and 5.4. Everything else is required.
- Required property tests: Properties 1, 4, 6, 12 and 17 (the (a), (b), (c), (d)/(e) and (f) properties of Requirement 19.5, tasks 2.2, 3.6, 3.2, 4.6 and 4.11), Properties 18 to 23 (tasks 1.10, 3.10, 2.10, 3.11, 3.12, 3.13), Property 14 (pipeline half, task 4.8), Properties 24 and 25 (tasks 2.14 and 2.12), the H14 form of Property 20 (task 2.14, which replaces the junit form of task 2.10), and Properties 26 to 29 (task 2.16).
- Required example and scenario tests: the stand-in session modes (3.7), the pipeline, reconciled-rule and fresh tests (4.8), the hostile-read tests (4.10), the malicious-test regressions (3.11), the fail-closed tests (4.11), the Unselected_Hole tests (4.6, 5.7), the pin tests (5.5), the checker tests (6.3), the H14 bypass regressions against real pytest collection (3.17), the judge plugin and per-id tests (3.18), the forge regressions (2.16, `test_harden_forges.py`) and the review regressions of fix round 1 (`test_harden_review_fixes.py`).
- Each task lists the requirement ids it covers. A task claims only criteria that it implements or verifies. Property tasks carry their property number and a Validates line.
- Checkpoints close groups 3, 4 and 5, and the plan ends with the driver task. Tasks 1.11, 1.12 and 2.11 to 2.14 come before checkpoint 3.9. Tasks 3.10 to 3.18 follow checkpoint 3.9 and are covered by checkpoint 4.9. Task 4.12 runs before checkpoint 4.9, and tasks 4.10 and 4.11 follow it and are covered by checkpoint 5.6.
- Tests that start a Hardener_Session skip with `planter capabilities not merged` until the planter is merged. The skip condition turns false by itself, with no test edit. The proof-isolation tests of Requirements 19.11 and 19.12 never depend on the planter, and real-boundary tests fail rather than skip when the boundary is unavailable. On Windows the tests that drive the real AppContainer boundary skip unless `RR_NATIVE_WINDOWS_ISOLATION=1` (Requirement 23.6).
- Requirement 22.11 and 19.8 need the required tests to pass on both Windows 11 and Linux. No single task run can show both platforms; run the suite on each.
- No task applies a Proposed_Diff to a repository, and none touches an Off_Limits file.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.2", "1.5", "2.3", "2.8", "3.1"] },
    { "id": 1, "tasks": ["1.1", "1.3", "1.4", "1.6", "1.7", "1.8", "2.1", "2.4", "2.5", "2.9", "2.11", "3.2"] },
    { "id": 2, "tasks": ["1.9", "1.10", "2.2", "2.6", "2.12"] },
    { "id": 3, "tasks": ["1.11", "2.7", "2.13", "3.3", "3.4"] },
    { "id": 4, "tasks": ["1.12", "2.10", "3.5", "3.8"] },
    { "id": 5, "tasks": ["2.14", "2.15", "3.6"] },
    { "id": 6, "tasks": ["2.16", "3.7"] },
    { "id": 7, "tasks": ["3.9"] },
    { "id": 8, "tasks": ["3.10", "3.11", "3.12", "3.14", "3.16", "3.17", "4.1", "4.3"] },
    { "id": 9, "tasks": ["3.13", "3.15", "4.2", "4.4", "4.5"] },
    { "id": 10, "tasks": ["3.18", "4.7"] },
    { "id": 11, "tasks": ["4.6", "4.12"] },
    { "id": 12, "tasks": ["4.8"] },
    { "id": 13, "tasks": ["4.9"] },
    { "id": 14, "tasks": ["4.10", "4.11", "5.1", "5.2"] },
    { "id": 15, "tasks": ["5.3", "5.4", "5.5"] },
    { "id": 16, "tasks": ["5.6"] },
    { "id": 17, "tasks": ["5.7", "6.1", "6.2"] },
    { "id": 18, "tasks": ["6.3"] },
    { "id": 19, "tasks": ["6.4"] },
    { "id": 20, "tasks": ["7.1", "8.1", "8.3"] },
    { "id": 21, "tasks": ["7.2", "7.3", "7.4", "8.2"] },
    { "id": 22, "tasks": ["7.5", "8.4"] },
    { "id": 23, "tasks": ["7.6", "8.5", "8.6"] },
    { "id": 24, "tasks": ["8.7"] },
    { "id": 25, "tasks": ["8.8"] },
    { "id": 26, "tasks": ["8.9"] },
    { "id": 27, "tasks": ["8.10"] },
    { "id": 28, "tasks": ["8.11"] },
    { "id": 29, "tasks": ["6.5"] },
    { "id": 30, "tasks": ["7.7"] },
    { "id": 31, "tasks": ["7.8", "7.9"] },
    { "id": 32, "tasks": ["7.10"] },
    { "id": 33, "tasks": ["7.11", "7.12"] },
    { "id": 34, "tasks": ["7.14"] },
    { "id": 35, "tasks": ["7.15"] },
    { "id": 36, "tasks": ["7.13"] }
  ]
}
```
