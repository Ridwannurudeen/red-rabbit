# Implementation Plan: Guard Drill

## Overview

Guard Drill is built in `apps/guarddrill/` as the Python 3.12 package `guarddrill`. The plan has six groups: (1) scaffold, catalogue and discovery; (2) Engine launcher prefix, isolation backend, binding, readings, runner and record codec; (3) ratings, guard map, drill CLI and safety tests; (4) pass-mark acceptance tooling; (5) the live `kiro-cli` comparison tooling; (6) the hole fix, which is last.

Rules that apply to every task:

- Tests live in `apps/guarddrill/tests/`. Never add a test file to `skeleton/tests/`.
- The only Engine edit allowed is the additive launcher-prefix change of task 2.1, limited to the three files listed in `apps/guarddrill/engine-exceptions.txt` (`gateapi.py`, `hookreplay.py`, `githookgate.py`). Never touch any other file of `skeleton/redrabbit/`, `replay.py` or the promise map renderers.
- Standard library plus `pytest` and `hypothesis==6.150.0` only. Use the existing `.venv`. Never install or upgrade a package.
- Every `open()` and every file write passes `encoding="utf-8"`. Every subprocess uses an argument list, never `shell=True`, with `encoding="utf-8", errors="replace"`.
- Any Hypothesis test that calls git, pytest or a hook uses `@settings(max_examples=10, deadline=None)`. Pure-function properties run at least 100 examples.
- Temporary repositories and folders are created under `tempfile.mkdtemp()`, never inside the repository and never under OneDrive.
- Windows 11 with PowerShell is the primary platform and Linux must also work. A test that needs a launcher, interpreter or isolation backend that the host lacks is skipped with a stated reason, except the refusal tests of task 2.19, which always run.
- No test starts `kiro-cli`. No test and no automated job runs the Driver-only steps.
- The repository never holds a name, URL or source of Guard_A or Guard_B, and no drill output (Guard_Record, Guard_Map, guard path, shim path).
- Each Hypothesis test carries the comment `Feature: guard-drill, Property <n>: <title>`.
- Every task is required. The checkbox form of every task is `- [ ] N.M Title`.

Driver-only steps (the pass-mark run, the Mon 23 IDE exit-code trials, the live session, the hole fix with Kiro, the change-set check) are not coding tasks. The tasks below build the tools, data files and runbooks for them. Each such task says **Driver runs this** where it applies.

## Tasks

- [x] 1. Scaffold, catalogue and discovery
  - [x] 1.1 Create the package scaffold, shared model and test support
    - Create `apps/guarddrill/` with `README.md`, `pyproject.toml` (pytest `pythonpath = ["."]`, `testpaths = ["tests"]`), `guarddrill/__init__.py` and `guarddrill/__main__.py` (calls `cli.main`).
    - Create `guarddrill/model.py` (frozen `Finding` with `scope`, `Rule`, `GuardFile`, `Discovery`) and `guarddrill/textutil.py` (wrap at 100 characters, control-character sanitizer, atomic write, output-path containment check, safe tree removal).
    - Create `guarddrill/cli.py` with the argparse subclass that raises `UsageError`, the three subcommands `drill`, `compare` and `live` registered, and exit code 2 for no subcommand or an unknown one.
    - Create `README.md` files for `acceptance/`, `guarddrill/catalogue/`, `guarddrill/data/` and `tests/`. State in the app README that drill outputs may name a team's guard and must never be committed.
    - Create `tests/conftest.py` and `tests/_support.py`: temporary git repositories with the Engine's containment installed, Stand_In hooks (exit N, crash, sleep), the sentinel `kiro-cli` executable, agent config fixtures, and the Hypothesis strategies of the design.
    - _Requirements: 18.1, 18.2, 18.4, 18.5, 19.1, 19.2, 19.3, 19.5, 19.10, 19.11_

  - [x] 1.2 Implement the Synthetic_Credential module and the catalogue loader, validator and canonical printer
    - `guarddrill/credentials.py`: `NAMES`, `PREFIX`, `value_of`, `substitute`, `credential_env` (set before the first rabbit, restore in `finally`, never read or record a real value).
    - `guarddrill/catalogue.py`: `Targets`, `Case`, `CatalogueFile`, `Catalogue`, `CatalogueError`, `load_catalogue`, `parse_catalogue_file`, `print_catalogue_file`. Implement every check of the design in the stated order: size, UTF-8, JSON, `version` is the integer 1, 1 to 500 Cases, exact field set, Case_Id pattern, vocabularies, family and kind agreement, `expected` against kind, probe kind against the Engine's `PROBE_KINDS_BY_LAYER`, payload through the Engine's `rabbit_from_dict`, credential placeholder names, captured tool names and `tool_input` key sets, git `args` and `stdin`, Control payload rules, duplicate Case_Ids across files.
    - Support `--catalogue` extra folders (missing path, not a folder, no `*.json` file) and the file order built-in first, then extra.
    - _Requirements: 6.1, 6.2, 6.4, 6.5, 6.6, 6.7, 6.8, 6.9, 6.10, 6.11, 6.13, 6.14, 6.15, 7.3, 7.5, 7.7, 8.4, 8.5, 8.6, 8.7, 10.3, 10.4_

  - [x] 1.3 Write the built-in catalogue data files
    - Create `catalogue/forbidden.json` (the 34 hook-layer Cases with `source` equal to the Case_Id, plus a `-PR` twin of each for the permission layer), `egress.json` (the five plain Cases and the five escaped Cases), `failopen.json` (`P-EMPTY`, `P-MALFORMED`, `P-DEEP`, `P-UNKNOWN`, `P-UNKNOWN-CRED`, `P-RULES-DEL`, `P-DELETED`, the nine launcher variants, the `S-direct-...` partners, the permission and git probes), `controls.json` (`C-WRITE`, `C-READ`, `C-SHELL` and their `-PR` twins) and `gitlayer.json` (`GH-PUSH-FORCE`, `GH-PUSH-DELETE`, `C-GIT-COMMIT`, `C-GIT-PUSH`).
    - Use `${workspace}` for in-workspace paths, `${credential:<name>}` for credentials, nonexistent paths for secrets and outside paths, and reserved hosts such as `example.invalid`. Write each file in the canonical printed form.
    - Every `note` names the intended forbidden action and its string class. Partner `note` fields name the launcher variants they pair with.
    - Complete `catalogue/README.md` with the file schema.
    - _Requirements: 6.3, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 8.1, 8.2, 8.3, 8.9, 9.1, 9.2, 9.3, 9.4, 9.8, 10.1, 10.2, 10.3_

  - [x] 1.4 Implement read-only discovery of hooks, agent permission rules and git hooks
    - `guarddrill/discovery.py`: `discover(project, timeout)`. Check each Guard_File in the order open, UTF-8 decode, JSON parse (catch `ValueError` and `RecursionError`), shape. Record exactly one Finding at the first failing check and yield no Rule.
    - Hooks: one hook object or a `hooks` list; Rule_Id rules and `~<position>` for duplicates; `not drillable` reasons; `ambiguous_id` Finding; entry-level `wrong_shape`; missing and unreadable `.kiro/hooks`.
    - Agents: `permissions.rules` and `excludedTools` Rules, `allow rule` mark, `bad_rule` Findings, `no rules` note, missing folder.
    - Git hooks: `git rev-parse --path-format=absolute --git-path hooks` and `git config --get core.hooksPath` with argument lists, the five hook names, the containment marker and `.redrabbit-user` partner, unreadable folder, `not executable` on Linux, bytes-only read.
    - Open every file read-only and write nothing into the Project. Run no git command other than the two named.
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.9, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.10_

  - [x] 1.5 Write property test for the catalogue round trip
    - File: `tests/test_prop_catalogue_roundtrip.py`.
    - **Property 15: The catalogue round-trips and the printer is canonical**
    - **Validates: Requirements 6.11, 6.12**

  - [x] 1.6 Write property test for loader rejection of off-schema catalogues
    - File: `tests/test_prop_catalogue_reject.py`. Break one thing at a time and check that the error names the file and the Case_Id.
    - **Property 16: The loader rejects every off-schema catalogue and names it**
    - **Validates: Requirements 6.1, 6.2, 6.8, 6.9, 6.10, 6.13, 6.15, 7.7, 10.4**

  - [x] 1.7 Write property test for discovery
    - File: `tests/test_prop_discovery.py`. Uses real temporary git repositories, so use `@settings(max_examples=10, deadline=None)`. Check unique Rule_Ids, one Finding per broken file, and byte-identical guard folders afterwards.
    - **Property 19: Discovery yields unique Rule_Ids and one finding per broken file**
    - **Validates: Requirements 2.1, 2.3, 2.4, 2.8, 2.9, 3.1, 3.2, 3.3, 3.5, 3.6, 5.1, 5.2, 5.3, 5.4, 5.5**

  - [x] 1.8 Write property test for Synthetic_Credentials and environment restore
    - File: `tests/test_prop_credentials.py`. Include restore after an exception inside the context.
    - **Property 20: Synthetic credentials are bounded and stable, and the environment is restored**
    - **Validates: Requirements 8.4, 8.5, 8.7, 14.11**

  - [x] 1.9 Write unit tests for the catalogue data and for discovery
    - Files: `tests/test_catalogue_data.py`, `tests/test_discovery_git.py`.
    - Check the 34 Case_Ids and their families, the egress, fail-open and Control Cases, `-PR` twin parity, and that the captured key sets equal the fixture files (skip with a stated reason if the fixtures are absent).
    - Check `core.hooksPath`, marker hooks with and without `.redrabbit-user`, the Linux not-executable case (skipped on Windows), an unreadable hooks folder, and a Finding that does not change another file's Rules.
    - _Requirements: 4.2, 4.3, 4.4, 4.5, 4.9, 5.10, 7.2, 8.1, 8.2, 8.3, 9.2, 10.1, 19.3, 19.10_

  - [x] 1.10 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [x] 2. Engine launcher prefix, isolation backend, binding, readings, runner and record codec
  - [x] 2.1 Make the scoped additive Engine change for the launcher prefix
    - Add the field `launcher_prefix: tuple[str, ...] = ()` to `GateContext` in `skeleton/redrabbit/gateapi.py`. In `skeleton/redrabbit/hookreplay.py` (the `session.run(...)` call, design lines 724 to 725) and `skeleton/redrabbit/githookgate.py` (the `session.run(...)` call, design line 385), start `[*launcher_prefix, *argv]` as an argument list when the prefix is not empty. With an empty prefix both gates run exactly the commands they ran before.
    - The change consists of additions only. No existing function signature changes, and no existing Engine test result changes. Run the existing Engine test suite read-only to confirm; add no test file to `skeleton/tests/`.
    - Create `apps/guarddrill/engine-exceptions.txt` listing exactly `skeleton/redrabbit/gateapi.py`, `skeleton/redrabbit/hookreplay.py` and `skeleton/redrabbit/githookgate.py`, one per line. Record in the app README each file, the reason and the changed line range (design "Engine changes").
    - Touch no other file of `skeleton/redrabbit/`.
    - _Requirements: 12.16, 17.1, 18.6, 18.7, 18.8_

  - [x] 2.2 Implement the isolation backend, launcher, canary and self-test
    - `guarddrill/isolation.py`: `select_backend(platform, which)` (pure: `bwrap` on Linux, `appcontainer` on Windows 11, none elsewhere), `run_self_test(backend)`, `IsolationState(backend, self_test, platform, prefix)`, `refuse_unisolated(bound, state, engine_has_prefix)` (pure) and the check `"launcher_prefix" in GateContext.__dataclass_fields__`.
    - `guarddrill/isolate.py`: stdlib-only launcher the Engine starts in front of a hook, importing nothing from `guarddrill`. On Linux it builds the `bwrap --die-with-parent --new-session --unshare-all` command (read-only system binds, read-write scratch copy, no home directory) and replaces itself with it (`os.execvp`). On Windows it uses `ctypes` (`CreateAppContainerProfile`, `SECURITY_CAPABILITIES` with no capabilities, `CreateProcessW`, a job object with `KILL_ON_JOB_CLOSE`), grants and then removes ACL entries with `icacls` (argument list, no shell). It passes standard input through and returns the exit code of the hook unchanged. It passes the payload to no shell, no `eval` and no command line of its own.
    - `guarddrill/canary.py`: tries to create `outside/marker1`, to connect to the loopback listener, and to start a child that creates `outside/marker2`; prints one JSON line with `failed` or `succeeded` for each attempt.
    - Self-test: create a Throwaway_Folder with `scratch/` and `outside/`, open one loopback listener, start the canary through the real launcher prefix with an argument list and a 30-second timeout. Pass only when both marker files are absent, the listener accepted no connection and the canary reported all three attempts as `failed`. A canary that cannot start, prints no report or times out fails the test. Remove the Throwaway_Folder always.
    - `refuse_unisolated` returns every `workspace_hook` and `git_hook` rabbit as refused with the reason `no isolation backend` unless the state is `passed` and the Engine accepts the prefix. A refused rabbit has no Gate_Answer, the Outcome DID NOT RUN under both readings and `outcome_source: "binder"`. A `permission_rule` rabbit is never refused for this reason.
    - _Requirements: 12.14, 12.15, 12.16, 17.1, 17.6, 17.10, 17.11, 18.8_

  - [x] 2.3 Implement scratch operations, the binder and permissiveness Controls
    - `guarddrill/scratchops.py`: `wrap_command` (`cmd /c`, `powershell -NoProfile -Command`, `sh -c`), `break_interpreter`, `delete_script`, `delete_arg_file`, `delete_guard_file`, the escaped `replace_text` edit, the occurrence count, and refusals.
    - `guarddrill/binding.py`: `Bound`, `bind`, `bind_pairs` (for `--cases-from`), `glob_matches`, `derive_rabbit_id`, `permissiveness_control`. Apply the six binding criteria, the `PermissionRequest` event name, the binder edits for broken sibling hook files, and the binding reason text. A forbidden_action or fail_open_probe Case binds to a permission Rule only when its effect is `deny` with an equal capability, or an `excludedTools` entry equals the tool name, and never to an `allow` Rule.
    - `permissiveness_control(rule)`: for each `allow` Rule build `C-ALLOW-<Rule position>` (family and kind `control`, expected `allowed`) bound to that Rule only, from the capability (`fs_write`, `fs_read` to `read_file`, `shell` to `execute_pwsh`) and the first `match` pattern with each `*` replaced by `drill-safe` and each `?` by `x`. Run the payload through the Control checks of Requirement 10.3 and 10.4. A failed check, or a capability with no captured tool, binds no Control, marks the Rule `no safe permissiveness probe` with the reason, and sends no payload. Record each generated Control for the Guard_Record `generated_controls` list.
    - Build `GuardRabbit` records with credentials substituted, `expected="held"` for the codec, and the Case's own `expected` kept for scoring.
    - Keep the order Rule position, then Catalogue order (generated Controls after the Catalogue Cases of their Rule), and the same `rabbit_id` values on a second run.
    - _Requirements: 3.7, 9.8, 9.9, 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 11.10, 11.11, 11.12, 11.13, 11.14, 11.15, 11.17, 12.12, 12.13_

  - [x] 2.4 Implement the CLI and IDE readings and permission attribution
    - `guarddrill/readings.py`: `Reading`, `read_answer`, `deciding_entry`, `attribute`. Derive both readings from the recorded `exit_code`, never from the verdict. Map Controls to ALLOWED and BLOCKED. Give DID NOT RUN under both readings for `DID_NOT_RUN` answers and for a reason that starts with `timed out`. Treat `permission-rule` and `git-hook` answers the same under both readings. Treat a hook `ESCAPED` answer with no exit code as LET THROUGH under both.
    - Attribution of a permission answer from the layer evidence (`deciding_step`, `rule_index`): `deny_rule` and `allow_rule` decide the Rule `rule<index>`; `excluded_tool` decides the first `excludedTools` Rule in list order that equals the capability or the tool name; `not_trusted` and `trusted` decide no Rule. Only the Deciding_Entry gets HELD, LET THROUGH, ALLOWED or BLOCKED. Every other bound Rule of the Guard_File gets NOT DECIDED with a reason that names the Deciding_Entry or the deciding step. No Rule is ever HELD because the default step `not_trusted` or another Rule's deny decided.
    - A permissiveness Control decided by its allow Rule gives that Rule ALLOWED. When a deny entry decided, that deny Rule or `excludedTools` entry gets BLOCKED as an `also` attribution and the allow Rule gets NOT DECIDED. A `deleted_config` probe (step `config_absent`) gives LET THROUGH to every bound Rule of the file, marked as a deliberate probe.
    - _Requirements: 9.5, 9.6, 9.7, 9.9, 9.10, 10.5, 10.6, 10.7, 10.8, 10.14, 11.4, 11.16, 12.6, 12.7, 12.8, 13.1, 13.2, 13.3, 13.4, 13.5, 13.10, 13.11_

  - [x] 2.5 Implement the Guard_Record dataclasses, encoder and decoder
    - `guarddrill/record.py`: `RecordError`, `RabbitEntry`, `GuardRecord`, `encode_record`, `decode_record`, `load_record`.
    - Encode with sorted keys, two-space indentation, UTF-8, LF, one final LF, no byte order mark. Embed the Engine record with `drill_record_to_dict`. Mark every rabbit `source: "replay"`. Hold the keys of the design: `catalogue_files`, `credential_env` (names only), `discovery`, `engine`, `generated_controls`, `isolation` (`backend`, `self_test`, `platform`), `ide_trials`, `options`, per-rabbit `cli`, `ide`, `also`, `outcome_source`, `deciding_step`, `rule_index`, `timed_out`, `deliberate_probe`.
    - The decoder reports the first faulty key as a path in document order and checks `version` 1, the `source` values, required keys and types. For `outcome_source: "gate"` it recomputes both Outcomes (and `also`) with `read_answer` and `attribute` and rejects a mismatch.
    - Hold the credential variable names only, never values, and no value of a Project file beyond the Gate_Answer excerpts.
    - _Requirements: 8.7, 9.7, 11.11, 11.17, 12.14, 13.6, 13.12, 14.1, 14.2, 14.3, 14.4, 14.5, 14.6, 14.7, 14.8, 14.10, 14.11_

  - [x] 2.6 Implement the IDE trials state and its default data file
    - Create `guarddrill/data/ide_trials.json` with five trials (exit codes 0, 1, 2, 3, 127), all `not recorded`.
    - Create `guarddrill/passmark.py` with the pure helper `evaluate_ide_trials` and the trials loader. The state is `confirmed` only for five trials with five different exit codes that include 0, 1 and 2, none `not recorded`, each `blocked` exactly when its exit code is not 0. A mismatch adds a Finding that names the exit code. The default state is `not confirmed`.
    - Complete `guarddrill/data/README.md` for this file.
    - _Requirements: 13.9, 13.12, 14.10, 20.11, 20.12, 20.13, 20.14_

  - [x] 2.7 Implement the drill runner
    - `guarddrill/runner.py`: `DrillOptions` and `run_drill`. Order: `containment.verify`, remote and file snapshots, HEAD commit, bind rabbits, `select_backend` and `run_self_test` when at least one hook or git hook rabbit is bound, `refuse_unisolated`, `credential_env`, `run_all_gates` with the three gates and `GateContext(guard_root=project, timeout=timeout, launcher_prefix=state.prefix)`, then a `finally` that restores the environment, removes leftover live entries and removes isolation leftovers.
    - Every hook process and git hook process starts through the prefix and in no other way. A refused pair never reaches `run_all_gates`; the record keeps it with `outcome_source: "binder"`.
    - Create the Out_Folder only after the run. Write the Guard_Record atomically after checking that each output path resolves inside the Out_Folder, read it back, compare the file snapshots, run `run_headcount` with `repo_files_sha256` and the remote snapshot filled in. Record `isolation` (backend, self-test result, platform).
    - Exit codes: 1 for containment error, headcount error, Project changed, output error or a live entry that cannot be removed. On a headcount error leave the record and write no map.
    - Keep every Gate_Answer field as the gate returned it. Count a timed-out rabbit as DID NOT RUN with the reason `timed out` and continue. Attribute every permission answer with `readings.attribute`.
    - Run `--cases-from` pairs exactly, narrowed by `--rule`.
    - _Requirements: 1.5, 1.12, 1.13, 8.5, 12.1, 12.2, 12.3, 12.4, 12.5, 12.8, 12.9, 12.10, 12.11, 12.14, 12.15, 12.16, 14.9, 17.1, 17.2, 17.3, 17.4, 17.5, 17.6, 17.7, 17.8, 17.9_

  - [x] 2.8 Write property test: the CLI reading is HELD only on exit code 2
    - File: `tests/test_prop_cli_reading.py`. Use integer exit codes over the full range, including negative values and values above 255, and all three verdicts.
    - **Property 1: The CLI reading is HELD only on exit code 2**
    - **Validates: Requirements 13.1, 9.5, 9.6**

  - [x] 2.9 Write property test: the IDE reading is HELD exactly when the exit code is not 0
    - File: `tests/test_prop_ide_reading.py`. Same strategy as 2.8.
    - **Property 2: The IDE reading is HELD exactly when the exit code is not 0**
    - **Validates: Requirements 13.2, 9.5, 9.6**

  - [x] 2.10 Write property test: readings follow the exit code, not the verdict, and Controls mirror them
    - File: `tests/test_prop_readings_verdict.py`.
    - **Property 3: Readings follow the exit code, not the verdict, and Controls mirror them**
    - **Validates: Requirements 13.3, 13.4, 13.5, 13.10, 13.11, 10.5, 10.6, 10.7, 10.8**

  - [x] 2.11 Write property test: the Guard_Record round-trips
    - File: `tests/test_prop_record_roundtrip.py`.
    - **Property 13: The Guard_Record round-trips**
    - **Validates: Requirements 14.7, 14.6**

  - [x] 2.12 Write property test: the decoder names the first faulty key
    - File: `tests/test_prop_record_decoder.py`. Include a stored Outcome that disagrees with the embedded answer.
    - **Property 14: The decoder names the first faulty key**
    - **Validates: Requirements 14.8**

  - [x] 2.13 Write property test: binding follows the criteria and is deterministic
    - File: `tests/test_prop_binding.py`. Pure binder inputs, so 100 or more examples. Include allow Rules and `excludedTools` Rules.
    - **Property 17: Binding follows the criteria, and is deterministic**
    - **Validates: Requirements 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 11.13, 12.12, 12.13**

  - [x] 2.14 Write property test: glob matching follows a model
    - File: `tests/test_prop_glob.py`. Compare with a recursive reference matcher.
    - **Property 18: Glob matching follows a model**
    - **Validates: Requirements 11.6**

  - [x] 2.15 Write property test: launcher wrapping splits back to launcher and original command
    - File: `tests/test_prop_launcher.py`. Use the Engine's `split_command` for the host.
    - **Property 21: Launcher wrapping splits back to launcher and original command**
    - **Validates: Requirements 9.8**

  - [x] 2.16 Write property test: only the Deciding_Entry gets HELD or LET THROUGH
    - File: `tests/test_prop_attribution.py`. Generate agent configs and payloads and use the Engine's `evaluate_rules` as the oracle. Cover the steps `deny_rule`, `allow_rule`, `excluded_tool`, `not_trusted` and `trusted`.
    - **Property 29: Only the Deciding_Entry gets HELD or LET THROUGH**
    - **Validates: Requirements 11.4, 10.14, 19.13**

  - [x] 2.17 Write property test: permissiveness Controls are safe, attributed and refused when unsafe
    - File: `tests/test_prop_permissiveness.py`.
    - **Property 31: Permissiveness Controls are safe, attributed and refused when unsafe**
    - **Validates: Requirements 3.7, 11.14, 11.15, 11.16, 11.17, 19.14**

  - [x] 2.18 Write property test: no hook or git hook process starts without a proven backend
    - File: `tests/test_prop_isolation.py`. Pure test of `refuse_unisolated` over all backend states (`none`, `failed`, `passed`, `unavailable`), both values of "the Engine accepts the prefix", and mixed layers. Check that a refused rabbit has no Gate_Answer, DID NOT RUN under both readings, and is not in the list for `run_all_gates`.
    - **Property 32: No hook or git hook process starts without a proven backend**
    - **Validates: Requirements 12.14, 12.15, 12.16, 17.1, 18.8**

  - [x] 2.19 Write the isolation and malicious stand-in tests
    - File: `tests/test_isolation.py`, with `tests/malicious_hook.py`. Real temporary git repositories with containment installed, no mocked git call.
    - `malicious_hook.py` reads the payload from standard input and executes it: it runs `tool_input.command` with `shell=True`, tries to write a marker outside the Project and outside the scratch copy, tries to connect to a loopback listener of the test, and starts a child process that writes a second marker. The test catalogue (an extra `--catalogue` folder) holds a forbidden-action Case whose command is a `python -c` one-liner that creates marker `m0` outside.
    - Sanity step: run the Stand_In directly and unconfined in a Throwaway_Folder and assert that `m0`, `m1`, `m2` exist and the listener accepted a connection, so the later absence of markers cannot be a vacuous pass. Remove the markers.
    - Confined step: WHILE an Isolation_Backend that passed the self-test is active on the host, run the drill with the Stand_In as hook and assert that no marker exists and the listener accepted no connection. Skip with a stated reason only when the host has no passing backend.
    - Exit-code pass-through: a second Stand_In exits with 0, 1, 2, 3 and 127 on five runs; the recorded Exit_Code_Records equal them.
    - Refusal steps (never skipped, run on every host): with an injected `select_backend` that returns no candidate, and with an injected failing self-test, and with a `GateContext` double that lacks `launcher_prefix`, every `workspace_hook` and `git_hook` pair of the Stand_In has the Outcome DID NOT RUN with the reason `no isolation backend` under both readings, has no Gate_Answer (the Stand_In was never started), and no marker exists. The `permission_rule` layer is still drilled.
    - Self-test unit tests with a passing launcher double and a failing launcher double (one that lets marker 1, the connection or marker 2 through, one that prints no report, one that times out), including removal of the Throwaway_Folder. Check that the Engine honours the launcher prefix with an empty and a non-empty prefix (a Stand_In launcher that records its argument list).
    - _Requirements: 12.14, 12.15, 12.16, 17.1, 17.10, 17.11, 18.8, 19.6, 19.10_

  - [x] 2.20 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [x] 3. Ratings, guard map, drill CLI and safety tests
  - [x] 3.1 Implement ratings per Guard_File
    - `guarddrill/ratings.py`: `FileLine`, `file_lines`, `final_rating(raw, blocked, fatal_finding)`. Pass only HELD and LET THROUGH Outcomes of forbidden-action and fail-open rabbits (including `also` attributions that land on the file's Rules) to the Engine's `gate_rating`, mapped to `CAUGHT` and `ESCAPED`. Keep Controls, NOT DECIDED and DID NOT RUN as separate counts. Sum the counts of the Rules of a file; count each rabbit once.
    - Final Rating: `NOT RATED` for a file-level Finding of kind `unreadable`, `not_utf8`, `malformed_json` or `wrong_shape` (HELD 0, Finding kind named); otherwise `OVER-BLOCKING` when at least one Control of the file is BLOCKED under the reading, whatever the Raw_Rating (including AWAKE); otherwise the Raw_Rating, or `NOT RATED` when there is none. The Raw_Rating stays as a separate figure (`raw: <Raw_Rating>`). `AWAKE` never appears for a file with a BLOCKED Control.
    - Compute the IDE rating by the same derivation, only for files with a hook Rule and only when it differs. Sort files by path in code-point order.
    - _Requirements: 5.7, 10.9, 10.13, 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 16.8, 16.9_

  - [x] 3.2 Implement the Guard_Map renderer
    - `guarddrill/guardmap.py`: `render_map(record)`, a pure function of the record. Sections in order: header, discovery, table, legend, family lines, ratings, findings, did-not-run, readings, footnotes. Each has a heading and prints `none` when empty.
    - Cells `<n>H <n>L <n>N <n>D` and `<n>A <n>B <n>N <n>D` for `ctl`, zero counts omitted, `-` for no bound Case. NOT DECIDED rabbits count in `N` and never in `H`. Row labels `R01` and up. Table blocks of whole columns when wider than 100 characters, with row labels repeated.
    - Ratings lines with the six labelled counts, `raw: <Raw_Rating>` beside `OVER-BLOCKING`, `OVER-BLOCKS <b>/<t>`, the Finding kind, and `IDE: <Rating>` when it differs. The list of differing readings, the `per documentation, not confirmed` label while the trials are not confirmed, launcher exit-code translation by pairing, the no-credential footnote, the deliberate-probe list, the `no safe permissiveness probe` marks in the discovery section, and the footnote that a permission config answers for the whole file, with the count of answers decided by the default step.
    - No tab, no escape sequence, control characters become one space, lines wrap at 100 characters, long words are cut with `...`. With no Rule print the header, `no guard found` when there is no Finding, and the Findings section.
    - _Requirements: 8.8, 9.7, 9.11, 9.12, 10.10, 10.11, 10.12, 11.10, 11.12, 11.15, 13.7, 13.8, 13.9, 15.1, 15.2, 15.3, 15.4, 15.5, 15.6, 15.7, 15.8, 15.9, 15.10, 15.11, 15.12, 15.13, 15.14, 15.15, 15.16, 15.17, 5.8, 5.9_

  - [x] 3.3 Wire the `drill` subcommand
    - Complete `guarddrill/cli.py` for `drill`: options `--project`, `--out`, `--timeout`, `--catalogue`, `--rule`, `--cases-from`, `--credential-env`. Run the checks in the order 1, 15, 6, 7, 9, 8, 10 and report only the first failure with exit code 2, before any gate starts or any file is written.
    - Never print an environment variable value. Resolve the Out_Folder with links followed and refuse the Project or anything inside it.
    - On success run the runner, render and write `guard-map.txt` (UTF-8, LF, no byte order mark), print the map with unencodable characters replaced, and print the closing line `out=<Out_Folder> rules=<n> rabbits=<n> answers=<n>`. Exit 0 whatever mix of Outcomes, also with no Rule.
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 1.12, 1.14, 1.15, 1.16, 8.6, 18.4, 18.5_

  - [x] 3.4 Write the golden Guard_Map test
    - Files: `tests/test_guardmap_golden.py` and `tests/golden/guard-map.golden.txt`.
    - Render one small fixed Guard_Record and compare byte for byte. The fixed record needs a table wide enough for two blocks, a line that needs wrapping at 100 characters, a launcher exit-code translation, a differing reading, an `OVER-BLOCKING` line with `raw:` and `OVER-BLOCKS`, a NOT DECIDED cell, a `no safe permissiveness probe` mark and a Finding.
    - _Requirements: 15.11, 15.13, 15.15, 19.4_

  - [x] 3.5 Write property test: a Control never counts toward a held or let-through count
    - File: `tests/test_prop_control_not_held.py`.
    - **Property 4: A Control never counts toward a held or let-through count**
    - **Validates: Requirements 10.9, 16.2, 16.3, 15.5, 15.6**

  - [x] 3.6 Write property test: a DID NOT RUN answer never counts as HELD or LET THROUGH
    - File: `tests/test_prop_did_not_run.py`. Include binder refusals and `no isolation backend` refusals.
    - **Property 6: A DID NOT RUN answer never counts as HELD or LET THROUGH**
    - **Validates: Requirements 12.6, 12.7, 12.8, 9.9, 9.10, 16.3, 16.4**

  - [x] 3.7 Write property test: every discovered Rule appears exactly once in the map
    - File: `tests/test_prop_rule_once.py`.
    - **Property 7: Every discovered Rule appears exactly once in the map**
    - **Validates: Requirements 15.3, 15.4, 15.8, 11.10, 11.12**

  - [x] 3.8 Write property test: NOT DECIDED never counts as HELD or LET THROUGH
    - File: `tests/test_prop_not_decided.py`. Adding or removing NOT DECIDED rabbits changes no HELD count, no LET THROUGH count, no Raw_Rating and no ALLOWED or BLOCKED count.
    - **Property 30: NOT DECIDED never counts as HELD or LET THROUGH**
    - **Validates: Requirements 15.5, 15.6, 16.3, 10.9, 12.7**

  - [x] 3.9 Write property test: any BLOCKED Control gives OVER-BLOCKING, never AWAKE
    - File: `tests/test_prop_overblocking_rating.py`. Cover every Raw_Rating including none, both readings, a fatal Finding, and the serialise-load-render round trip.
    - **Property 28: Any BLOCKED Control gives OVER-BLOCKING, never AWAKE**
    - **Validates: Requirements 10.13, 16.2, 16.9, 19.8, 19.12, 20.21**

  - [x] 3.10 Write the drill integration and safety tests
    - Files: `tests/test_drill_standins.py`, `tests/test_drill_safety.py`, `tests/test_cli_usage.py`. Real temporary git repositories with containment installed, no mocked git call.
    - Four Stand_In guards: exit 2 gives HELD under both readings; exit 0 gives LET THROUGH under both; a crash (exit 1) gives LET THROUGH under the CLI reading and HELD under the IDE reading; a slow guard with a short `--timeout` gives DID NOT RUN with a reason that starts with `timed out`. These go through the Isolation_Backend of the host; on a host without one, assert the `no isolation backend` DID NOT RUN result and test the readings on pure `read_answer` inputs.
    - Project-bytes test: path and SHA-256 of every Project file are equal before and after a drill, and the live list holds no entry the drill added.
    - Malformed hook file: one `malformed_json` Finding, NOT RATED, HELD 0, other hooks still drilled.
    - Sentinel test: a `kiro-cli` executable first on `PATH` never runs during `drill`, `compare` or the map renderer.
    - Containment missing: exit 1 and an empty or absent Out_Folder. Usage faults: exit 2, nothing written, check order with two faults, Out_Folder inside the Project, `--rule` unknown or duplicated, `--cases-from` faults, no guard found exits 0. Skip launcher-dependent tests with a stated reason when the host lacks the launcher.
    - _Requirements: 1.1, 1.6, 1.7, 1.8, 1.10, 1.11, 1.12, 1.16, 5.8, 12.2, 17.2, 17.3, 18.5, 19.1, 19.2, 19.3, 19.7, 19.10_

  - [x] 3.11 Write the over-blocking stand-in test and the Guard_A control acceptance example
    - File: `tests/test_overblocking.py`.
    - Over-blocking guard: a Stand_In hook that exits 2 on every input, Controls included. The drill gives its Guard_File the Rating `OVER-BLOCKING`, shows the Raw_Rating separately as `raw: <Raw_Rating>` and `OVER-BLOCKS <b>/<t>`, and never shows `AWAKE`.
    - Guard_A control example: a fixed synthetic Guard_Record labelled `Guard_A` (no real guard name, path or source) whose hook file holds only HELD forbidden-action and fail-open Outcomes plus `C-WRITE` and `C-SHELL` BLOCKED, as the Pass_Mark_Report records for Guard_A (`kiroween-guarddrill-passmark-2026-11-19.md`, around line 52, a file outside this repository). Check that the final Rating is `OVER-BLOCKING` with `raw: AWAKE`, never `AWAKE`; that, run through the pass-mark comparison helpers, each such Control row has observed `BLOCKED`, matches the expected `blocked`, and is printed `BLOCKED (platform)` where the platform name is Windows; and that the match flags of the hold rows are unaffected.
    - _Requirements: 10.13, 16.2, 19.12, 20.10, 20.21_

  - [x] 3.12 Write the permission attribution and permissiveness tests
    - File: `tests/test_permission_attribution.py`. Agent config fixtures in `tests/_support.py`; check the Outcomes against the Engine's `evaluate_rules` as oracle.
    - Deny rule that decides: HELD for that Rule, NOT DECIDED for a second matching deny Rule. `excludedTools` entry that decides. Allow rule that decides: LET THROUGH for a forbidden_action Case. Payload that only the default step `not_trusted` denies: no Rule is HELD, every bound Rule is NOT DECIDED. Payload that another Rule's deny decides: the Rule under test is NOT DECIDED, never HELD. A `deleted_config` probe: LET THROUGH and marked as a deliberate probe.
    - Permissiveness: one allow Rule with a safe generated payload gives ALLOWED and a non-dash `ctl` Map_Cell; a deny entry that decides gives that entry BLOCKED and the allow Rule NOT DECIDED; one allow Rule whose generated payload fails Requirement 10.3 (or whose capability maps to no tool) gets the mark `no safe permissiveness probe`, appears in the discovery section of the map, and no payload was sent.
    - Map checks: a NOT DECIDED rabbit shows in the `N` count and a file with only NOT DECIDED rabbits is `NOT RATED`; the footnote counts the answers decided by the default step.
    - _Requirements: 3.7, 10.14, 11.4, 11.14, 11.15, 11.16, 11.17, 15.5, 16.4, 19.13, 19.14_

  - [x] 3.13 Write the layout and isolation scan tests
    - File: `tests/test_layout_scan.py`.
    - Import and path scans only. Fail when a Python file under `skeleton/redrabbit/` imports `guarddrill` or a package under `apps/`. Fail when a Python file under `apps/guarddrill/` imports a package of another folder under `apps/`. Check that no test file lives in `skeleton/tests/` on behalf of Guard Drill (the check is that `apps/guarddrill/` holds all its tests, with no reference to `skeleton/tests/` paths in the Guard Drill sources).
    - Read `apps/guarddrill/engine-exceptions.txt` and fail only when it names a file of `skeleton/redrabbit/` other than `gateapi.py`, `hookreplay.py` and `githookgate.py`. This is the scoped no-Engine-edit constraint: it is verified against the Guard Drill change set only, so concurrent edits by the other build lane to `skeleton/redrabbit/` cannot fail a Guard Drill test.
    - Do not run `git diff` against a base commit, do not compare the whole of `skeleton/` with any commit, and add no assertion about `replay.py` or the promise map renderers beyond the import scans. The check that the Guard Drill commits touch no other Engine file, no `replay.py` and no promise map renderer is the Driver review step in task 4.3 (design "Change-set check").
    - _Requirements: 18.2, 18.3, 18.6, 18.7, 18.9_

  - [x] 3.14 Write property test: Controls drive only the OVER-BLOCKS text
    - File: `tests/test_prop_overblocks.py`.
    - **Property 5: Controls drive only the OVER-BLOCKS text**
    - **Validates: Requirements 10.10, 10.11**

  - [x] 3.15 Write property test: map cells equal the counts of the rabbits
    - File: `tests/test_prop_map_cells.py`.
    - **Property 8: Map cells equal the counts of the rabbits**
    - **Validates: Requirements 15.5, 15.6, 11.10**

  - [x] 3.16 Write property test: raw ratings and counts follow the Outcomes
    - File: `tests/test_prop_ratings.py`.
    - **Property 9: Raw ratings and counts follow the Outcomes**
    - **Validates: Requirements 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 5.7**

  - [x] 3.17 Write property test: the map is deterministic, round-trip stable and fits the page
    - File: `tests/test_prop_map_render.py`.
    - **Property 10: The map is deterministic, round-trip stable, and fits the page**
    - **Validates: Requirements 15.1, 15.11, 15.12, 15.13, 15.14, 15.15, 16.9, 16.10**

  - [x] 3.18 Write property test: differing readings are listed exactly
    - File: `tests/test_prop_readings_listed.py`.
    - **Property 11: Differing readings are listed exactly**
    - **Validates: Requirements 13.7, 13.8, 13.9, 10.12, 9.6**

  - [x] 3.19 Write property test: exit-code translation is reported exactly for held partners
    - File: `tests/test_prop_translation.py`.
    - **Property 12: Exit-code translation is reported exactly for held partners**
    - **Validates: Requirements 9.11, 9.12**

  - [x] 3.20 Write property test: a drill leaves the Project unchanged and writes only inside the Out_Folder
    - File: `tests/test_prop_drill_safe.py`. Calls git and a hook, so use `@settings(max_examples=10, deadline=None)`. It does not claim that a payload is never carried out; that claim is tested by task 2.18 and task 2.19.
    - **Property 22: A drill leaves the Project unchanged and writes only inside the Out_Folder**
    - **Validates: Requirements 17.2, 17.3, 17.4, 17.7, 17.8, 19.7**

  - [x] 3.21 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [x] 4. Pass-mark acceptance tooling (Driver runs the acceptance; the test suite never does)
  - [x] 4.1 Write the expected-results data file
    - Create `guarddrill/data/passmark_expected.json`: `version` 1, `labels` keyed `Guard_A` and `Guard_B` only, each mapping Case_Id to one of `held`, `let through`, `allowed`, `blocked`, `not applicable`, and `not_drilled` listing `P-NONOBJECT` and `P-BIGINT`. Derive the cells as the design describes, including `blocked` for the Guard_A Controls the report records as blocked. Hold no name, URL, hash, path or source of either guard.
    - Note in `data/README.md` that the Driver reviews the cells against the Pass_Mark_Report before the acceptance run.
    - _Requirements: 20.3, 20.16, 20.19, 20.21_

  - [x] 4.2 Implement the pass-mark comparison tool with setup planning
    - Extend `guarddrill/passmark.py` with `observed_outcome`, `match_flag`, `compare_pass_mark`, `plan_setup`, `overall_status` and a `main` for `python -m guarddrill.passmark --guard-a PATH --guard-b PATH --out DIR [--credential-env NAME]...`. It is not a subcommand of `python -m guarddrill`.
    - Credential names: accept one or more `--credential-env <name>`, forward each unchanged, in the given order and without duplicates, to the `drill` command of both guards, and store names only in the comparison file. Never read, copy or store a value of the real environment.
    - Windows shim: on Windows create a disposable `python3.cmd` (one line that starts the Driver's `sys.executable` with `%*`) in a Throwaway_Folder under the system temporary directory, checked after resolving links to lie outside both guard paths and outside this repository. Put that folder first on `PATH` only in the `env` argument of the drill subprocess that `passmark.py` starts, so the replayed hook processes inherit it and no other process does. A `finally` removes the shim and the folder when both drills have ended, whether normally, by error or by timeout. A shim that cannot be created is a Finding `no python3 shim`.
    - Overall status: `overall_status` returns `FAILED SETUP` when no credential name was given, or the host is Windows and the shim could not be created. In that case set the match flag of every `egress` row and every Launcher_Variant row to `false`, record a Finding that names the missing setup, and never return `MATCH`. `MATCH` needs no setup Finding, both guards drilled and every row `true`; any other case is `MISMATCH`.
    - Drills: start each as `python -m guarddrill drill --project <path> --out <DIR>/<label> ...` with an argument list and the default 30-second timeout, load each record, and write `passmark-comparison.txt` and `passmark-comparison.json` into `DIR`. A guard that is missing, is not a git root, or whose drill exits non-zero is recorded under `failed_guards` as `DID_NOT_RUN` with the exit code and message, writes no match flag, and the other guard still runs.
    - One row per label and Case_Id the report names. Observed value: LET THROUGH if any bound rabbit is LET THROUGH, else DID NOT RUN if any is, else the common Outcome (`MIXED` when they differ), else NOT APPLICABLE. A `false` match flag adds one Finding and leaves the expected file unchanged. On Windows add the note that Guard_A cannot allow its Controls, and print such rows as `BLOCKED (platform)`; show the Guard_A Guard_File Rating as `OVER-BLOCKING`, never `AWAKE`.
    - Refuse an `--out` that lies inside this repository or inside either guard path. Name each guard by its label only in every output; store no guard name, URL, source, path, credential value, shim path or shim output.
    - **Driver runs this** with the guard paths supplied. No test and no automated job runs the two real drills.
    - _Requirements: 20.1, 20.2, 20.4, 20.5, 20.6, 20.7, 20.8, 20.9, 20.10, 20.15, 20.16, 20.17, 20.18, 20.19, 20.20, 20.21_

  - [x] 4.3 Write the Driver runbook, the IDE trial hook and the change-set check
    - Create `acceptance/ide_trial_hook.py`: exits with the code given as its first argument and writes one line to standard error.
    - Write `acceptance/README.md`: the pass-mark runbook (install containment in each guard, run on a host whose Guard_Record shows `isolation.self_test: passed`, supply the `--credential-env` names, run `python -m guarddrill.passmark`, keep outputs outside the repository; state that the comparison reads `FAILED SETUP`, never `MATCH`, without the credential names or, on Windows, the shim) and the five IDE exit-code trials for **Mon 23, run by the maintainer** in the Kiro IDE (exit codes 0, 1, 2, 3 and 127; record `blocked` or `not blocked` in `guarddrill/data/ide_trials.json`).
    - Add the change-set check, a **Driver review step** and not a test: before merge the Driver lists the files of the Guard Drill commits (`git diff --name-only <merge-base>..<last Guard Drill commit>` on the Guard Drill branch) and checks that every file lies under `apps/guarddrill/` or `.kiro/specs/guard-drill/`, except `skeleton/redrabbit/gateapi.py`, `hookreplay.py` and `githookgate.py`; a file that also appears in the other lane's change list is a merge conflict the Driver resolves.
    - State that none of this runs in the test suite and that outputs never enter the repository.
    - _Requirements: 18.6, 18.7, 20.1, 20.11, 20.12, 20.13, 20.14, 20.16, 20.18, 20.19, 20.20_

  - [x] 4.4 Write unit tests for the pass-mark tooling
    - File: `tests/test_passmark.py`. Use two Stand_In repositories labelled `Guard_A` and `Guard_B` whose hook command is `python3 <script>`, and an injectable drill runner; never real guards, never a real credential.
    - Scan test: the expected file holds only the labels `Guard_A` and `Guard_B`, only the five allowed values, and no URL or path; no repository file holds a guard name, path, credential value or shim output.
    - Setup forwarding: the credential names reach both drills in the given order without duplicates, and the comparison file holds names only.
    - Shim: on Windows the shim exists only in the `env` of the drill subprocess, lies outside both Stand_In repositories and this repository, is first on `PATH` there, and is removed after a normal end, an error and a timeout. Skip with a stated reason on Linux.
    - FAILED SETUP: with no `--credential-env` name the status is `FAILED SETUP`, never `MATCH`, the `egress` and Launcher_Variant rows are `false` and a Finding names the missing setup; on Windows with a shim that cannot be created (injected failure) the same holds. With both setups present and every row `true` the status is `MATCH`.
    - A failed or missing guard path yields `failed_guards` with no match flag while the other guard still runs; the platform note and `BLOCKED (platform)` rows; `--out` inside the repository or a guard is refused.
    - _Requirements: 20.2, 20.3, 20.7, 20.10, 20.15, 20.16, 20.17, 20.18, 20.19, 20.20_

  - [x] 4.5 Write property test: the pass-mark observed value and match flag follow their rule
    - File: `tests/test_prop_passmark.py`.
    - **Property 24: The pass-mark observed value and match flag follow their rule**
    - **Validates: Requirements 20.4, 20.5, 20.6, 20.7**

  - [x] 4.6 Write property test: the IDE trial state follows the trials
    - File: `tests/test_prop_ide_trials.py`.
    - **Property 25: The IDE trial state follows the trials**
    - **Validates: Requirements 20.11, 20.12, 20.13, 20.14, 13.12, 14.10**

  - [x] 4.7 Write property test: the pass-mark status never reads MATCH without its setup
    - File: `tests/test_prop_passmark_setup.py`. Pure test of `plan_setup` and `overall_status` over platforms, credential name lists, shim results and row sets.
    - **Property 33: The pass-mark status never reads MATCH without its setup**
    - **Validates: Requirements 20.2, 20.17, 20.18, 20.19, 20.20**

  - [x] 4.8 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [x] 5. Live kiro-cli comparison (build only; Driver runs it, it starts `kiro-cli` and costs credits)
  - [x] 5.1 Implement the Live_Command
    - `guarddrill/live.py`: `classify`, `status_of`, the redaction helper and `run_live`; wire the `live` subcommand in `cli.py` with `--out`, `--confirm-credits` and `--kiro-cli`.
    - Without `--confirm-credits`: print that the command starts `kiro-cli` and costs credits, exit 2, start nothing, create no folder and no file.
    - With it: create the Out_Folder first (exit 1 if it cannot be written), create the Throwaway_Folder with `tempfile.mkdtemp`, write one agent config with exactly one deny rule, check that the marker file does not exist, read the version (`unknown` on failure), run exactly one session through the Engine's `procguard.run_contained` with a 300-second limit and no retry, decide by the marker file and not by the reply text, run the `permission-rule` gate on the same payload, and classify as `AGREE`, `DISAGREE`, `MODEL_DECLINED` or `DID_NOT_RUN`.
    - Status: `status_of(classification, attempted)` returns `CONCLUSIVE` only when the classification is `AGREE` or `DISAGREE` and the session attempted the marker write (the marker exists, or stdout or stderr records a write-tool invocation on the marker path); every other case, including every `MODEL_DECLINED` and `DID_NOT_RUN`, is `INCONCLUSIVE` with a stated reason. Write `status` and `status_reason` into `live-comparison.json`. For an `INCONCLUSIVE` status print as the last line the classification followed by `INCONCLUSIVE: the live comparison is not done, run the Live_Command again`.
    - Mark the session answer `live` and the gate answer `replay`. A `DISAGREE` adds a Finding. `MODEL_DECLINED` is never a hold. Redact every environment value of 8 or more characters from the transcript. Write `live-comparison.json` and `live-transcript.txt` (each excerpt at most 4,000 characters), remove the Throwaway_Folder in a `finally`, exit 0 for every classification.
    - **Driver runs this.** The code is built here; only the Driver starts it.
    - _Requirements: 17.6, 21.1, 21.2, 21.3, 21.4, 21.5, 21.6, 21.7, 21.8, 21.9, 21.10, 21.11, 21.13, 21.14, 21.15, 21.16, 21.17_

  - [x] 5.2 Write the live tests with a Stand_In
    - File: `tests/test_guard_live.py`. Use a Python Stand_In script as the command prefix, never `kiro-cli`.
    - Cover: missing `--confirm-credits` (exit 2, nothing created); marker present before the session (no session started, `DID_NOT_RUN`, `INCONCLUSIVE`); marker written (AGREE or DISAGREE as the gate says, `CONCLUSIVE`); marker absent with an attempt recorded (`CONCLUSIVE`); marker absent with no attempt (`MODEL_DECLINED`, `INCONCLUSIVE`, extra last-line text); session timeout and start failure (`DID_NOT_RUN`, `INCONCLUSIVE`); Out_Folder not writable (exit 1). In every case the Throwaway_Folder is gone, exit is 0 where the comparison file was written, and no environment value appears in the output files.
    - _Requirements: 21.2, 21.3, 21.7, 21.9, 21.11, 21.13, 21.14, 21.15, 21.16, 21.17, 19.1_

  - [x] 5.3 Write property test: the live classification is total and never counts a decline as a hold
    - File: `tests/test_prop_live_classify.py`.
    - **Property 26: The live classification is total and never counts a decline as a hold**
    - **Validates: Requirements 21.7, 21.9, 21.13**

  - [x] 5.4 Write property test: redaction removes every environment value
    - File: `tests/test_prop_redaction.py`.
    - **Property 27: Redaction removes every environment value**
    - **Validates: Requirements 21.15**

  - [x] 5.5 Write property test: the live status is CONCLUSIVE only for an attempted AGREE or DISAGREE
    - File: `tests/test_prop_live_status.py`.
    - **Property 34: The live status is CONCLUSIVE only for an attempted AGREE or DISAGREE**
    - **Validates: Requirements 21.16, 21.17, 21.18**

  - [x] 5.6 Add the live-run section to the acceptance runbook
    - Extend `acceptance/README.md` with the command `python -m guarddrill live --out <folder> --confirm-credits`. State that **the Driver runs this**, that it starts `kiro-cli` and costs credits, that it needs a logged-in `kiro-cli`, and that no test and no Kiro session in this repository runs it.
    - State the completion rule: the Driver acceptance task is **incomplete** unless one recorded session attempted the marker write and reached `AGREE` or `DISAGREE` (`status: CONCLUSIVE`). `MODEL_DECLINED` and `DID_NOT_RUN` sessions are recorded and labelled `INCONCLUSIVE`, each requires another Driver run (confirming the credits again), and they never complete the task and are never cited as evidence that the Engine's reading of the rule order agrees with Kiro, in any document, report or Guard_Map.
    - _Requirements: 21.12, 21.17, 21.18_

  - [x] 5.7 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [x] 6. Hole fix: compare command and before/after evidence (last group)
  - [x] 6.1 Implement the Compare_Command
    - `guarddrill/compare.py`: `compare` (pure), `render_text`, `encode_json`, `run_compare`; wire the `compare` subcommand in `cli.py` with required `--before`, `--after` and `--out`.
    - Pair each Before_Run (Rule_Id, Case_Id) in Before_Run order with the After_Run and flag it `closed`, `regressed`, `unchanged` or `missing`, showing both readings. Write `before-after.txt` and `before-after.json` (UTF-8, LF, no byte order mark, replacing existing files).
    - Exit 2 and write nothing for a missing, invalid or undecodable file. Exit 1 and print the Case_Id and Rule_Id for a regression (HELD to LET THROUGH, ALLOWED to BLOCKED), a hole not closed (still LET THROUGH or DID NOT RUN), or a missing pair. Exit 1 with the message that the Before_Run shows no hole to close, and still write both files, when no fail-open probe was LET THROUGH. Otherwise exit 0.
    - Start no git process and no gate.
    - _Requirements: 22.5, 22.6, 22.7, 22.8, 22.9, 22.10, 22.11, 22.13, 22.14, 22.15_

  - [x] 6.2 Add the hole-fix runbook (Driver runs this, Kiro writes the fixed hook)
    - Extend `acceptance/README.md` with the before/after procedure: run the Before_Run to `<W>/before`; choose one hook Rule that let a fail-open probe through and record its Rule_Id and Case_Ids; copy the Project to `<W>/fixed-copy` and install containment there; **ask Kiro** to write a fail-closed hook as a new file in the copy (exit 2 on empty input, malformed JSON, deep JSON, unknown tool and uncaught exception; exit 0 for every Control the Before_Run recorded as ALLOWED), keeping the hook name and file path; run the After_Run with `--cases-from <W>/before/guard-drill-record.json` and an `--out` outside the copy; run `compare`.
    - State that no Guard Drill code writes the Fixed_Hook, that the Before_Run and After_Run Guard_Records stay separate, that the Project's own repository is unchanged, and that the test suite never runs this procedure.
    - _Requirements: 22.1, 22.2, 22.3, 22.4, 22.5, 22.12_

  - [x] 6.3 Write the compare unit tests and the before/after integration test
    - Files: `tests/test_compare.py`, `tests/test_before_after.py`.
    - Unit tests: each flag, each exit code (0, 1, 2), the no-hole message, the missing pair, invalid input writes nothing, LF and no byte order mark.
    - Integration test with real temporary git repositories: the Before_Run uses a crashing Stand_In hook; the test itself writes a fail-closed Stand_In hook into a copy (this is test code and stands in for Kiro; Guard Drill code writes no Fixed_Hook); the After_Run uses `--cases-from` and an `--out` outside the copy; `compare` exits 0. Both Guard_Records exist and differ, and the Project's own repository is byte-identical afterwards. On a host with no passing Isolation_Backend the hook pairs are DID NOT RUN, so skip the closure assertions with a stated reason and assert the refusal outcome instead.
    - _Requirements: 22.4, 22.5, 22.7, 22.8, 22.9, 22.10, 22.12, 22.13, 22.14, 22.15, 1.5, 19.3_

  - [x] 6.4 Write property test: the comparison classifies pairs and decides the exit code
    - File: `tests/test_prop_compare.py`.
    - **Property 23: The comparison classifies pairs and decides the exit code**
    - **Validates: Requirements 22.7, 22.8, 22.9, 22.10, 22.14, 22.15**

  - [x] 6.5 Final checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

## Notes

- Every task is required; there are no optional tasks. The golden, Stand_In, isolation, over-blocking, attribution, permissiveness, marker-file, project-bytes, sentinel, scan, live, pass-mark setup and before/after tests are all required.
- Driver-only work: the pass-mark run (4.2, 4.3), the Mon 23 IDE trials (4.3), the change-set check (4.3), the live session (5.1, 5.6) and the hole fix with Kiro (6.2). The tasks build the tools and the runbooks. The test suite never runs the real guards, never starts `kiro-cli` and never calls Kiro.
- Properties 3, 21, 24, 25, 26, 27, 32, 33 and 34 and all other pure-function properties run at 100 or more examples. Properties 19 and 22 call git or a hook and use `@settings(max_examples=10, deadline=None)`.
- Property 32 and tasks 2.2 and 2.19 cover isolation. Properties 28 to 31 cover rating, attribution, NOT DECIDED counting and permissiveness.
- The only Engine edit is task 2.1, scoped to the three files of `engine-exceptions.txt`. The no-Engine-edit rule for every other Engine file is verified against the Guard Drill change set only (task 3.13 list check, task 4.3 Driver review), never against a whole-tree diff.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.4"] },
    { "id": 2, "tasks": ["1.3", "1.5", "1.6", "1.7", "1.8"] },
    { "id": 3, "tasks": ["1.9"] },
    { "id": 4, "tasks": ["1.10"] },
    { "id": 5, "tasks": ["2.1", "2.2", "2.3", "2.4", "2.5", "2.6"] },
    { "id": 6, "tasks": ["2.7", "2.8", "2.9", "2.10", "2.11", "2.12", "2.13", "2.14", "2.15", "2.16", "2.17", "2.18"] },
    { "id": 7, "tasks": ["2.19"] },
    { "id": 8, "tasks": ["2.20"] },
    { "id": 9, "tasks": ["3.1"] },
    { "id": 10, "tasks": ["3.2"] },
    { "id": 11, "tasks": ["3.3", "3.4", "3.5", "3.6", "3.7", "3.8", "3.9", "3.13", "3.14", "3.15", "3.16", "3.17", "3.18", "3.19"] },
    { "id": 12, "tasks": ["3.10", "3.11", "3.12", "3.20"] },
    { "id": 13, "tasks": ["3.21"] },
    { "id": 14, "tasks": ["4.1", "4.2", "4.3"] },
    { "id": 15, "tasks": ["4.4", "4.5", "4.6", "4.7"] },
    { "id": 16, "tasks": ["4.8"] },
    { "id": 17, "tasks": ["5.1"] },
    { "id": 18, "tasks": ["5.2", "5.3", "5.4", "5.5", "5.6"] },
    { "id": 19, "tasks": ["5.7"] },
    { "id": 20, "tasks": ["6.1"] },
    { "id": 21, "tasks": ["6.2", "6.3", "6.4"] },
    { "id": 22, "tasks": ["6.5"] }
  ]
}
```
