# Implementation Plan: gates

## Overview

This plan implements `requirements.md` and `design.md` in this folder: two rabbit kinds with a target-layer discriminator, the `Gate` protocol and generalised `GateAnswer`, the two pytest gates ported to the protocol, three offline guard gates (hook replay, permission rule, git hook) behind one contained scratch session, a reviewer gate that runs once per promise, gate-keyed drill records, the runner with gate-name validation, and the gate rating function.

Each numbered group heading is a plain heading, not a task. Under it sit one to three task items. Tests sit in the same group as the code they cover. The order inside a group follows dependency.

Rules for every task:

- Python 3.12, standard library plus `pytest` and `hypothesis==6.150.0` only. Use the existing `.venv`. Never install or upgrade a package.
- Every `open()` and every file write passes `encoding="utf-8"`.
- Every subprocess is started with an argument list, never `shell=True`, and decodes output with `encoding="utf-8", errors="replace"`. The single exception is the Windows hook command, a string that goes to `Popen` unchanged (after the path rebase) through `run_contained(..., command_string=True)`.
- Tests use real temporary git repositories from `skeleton/tests/_gitutil.py`. No test mocks git. No test starts `kiro-cli`; stand-in scripts play the reviewer agent, the guard hooks and the git hooks.
- Any Hypothesis test that calls git, pytest or a subprocess uses `@settings(max_examples=10, deadline=None)`. Tests build directories inside the test body.
- Worktrees and scratch directories live under the system temp directory, never inside the repository or under OneDrive.
- `skeleton/` never imports from `apps/`.
- Do not run `git commit` in the real repository while doing these tasks.
- Property numbers refer to the 18 properties in `design.md`.

## Tasks

### 1. Rabbit kinds

- [ ] 1.1 Add CodeRabbit, GuardRabbit and ScratchEdit with the layer-aware codec
  - In `skeleton/redrabbit/records.py` rename the `Rabbit` dataclass to `CodeRabbit` and add `Rabbit = CodeRabbit` and `AnyRabbit = CodeRabbit | GuardRabbit`.
  - Add `CAPTURED_TOOL_NAMES`, `PROBE_KINDS`, `TARGET_LAYERS`, `PROBE_KINDS_BY_LAYER`, `GIT_HOOK_NAMES`, `WORKSPACE_TOKEN`, `ScratchEdit` and `GuardRabbit` (with `target_layer` and `target_id`) as in the design.
  - `rabbit_to_dict` writes `kind`. `rabbit_from_dict` reads `kind` (default `code`), rejects other values with `ValueError`, and validates a guard rabbit by the eight ordered checks in the design: id and claim, `expected`, `target_layer` (named in the error, or reported missing), `probe_kind` value, the layer and probe-kind pair, the Hook_Payload shape with the `unknown_tool` and captured-name rule for `workspace_hook` and `permission_rule`, the `git_hook` rule (`target_id` in `GIT_HOOK_NAMES`, payload keys exactly `args` and `stdin`), and the scratch edits.
  - Write `skeleton/tests/test_rabbit_kinds.py`: one good and one bad example per rule of Requirement 1, including every accepted and every rejected (layer, probe kind) pair, a missing and an unknown `target_layer`, each git hook name, a bad git payload (extra key, non-string arg); a rabbit dictionary without `kind` loads as `CodeRabbit`; a file written by the old code loads equal; an unknown `kind` raises; `Rabbit is CodeRabbit`.
  - **Property 3: The rabbit codec round-trips both kinds.** In `skeleton/tests/test_gates_properties.py` add strategies for `CodeRabbit` and for `GuardRabbit` on all three layers (JSON-safe payloads, only the probe kinds the layer accepts, a `tool_name` that matches the kind, git `args` and `stdin`, scratch edits). Assert the JSON round trip, the dropped-`kind` case and that an unaccepted layer and probe-kind pair raises `ValueError`.
  - Keep `test_records.py` and `test_properties.py` passing.
  - _Requirements: 1.1 to 1.15, 2.1 to 2.5_

- [ ] 1.2 Make headcount and replay aware of the two kinds
  - In `headcount.py` read patches only from `CodeRabbit` objects and compute `counted_back_count` from `CodeRabbit` objects minus the skipped ones.
  - In `replay._load_rabbits` raise `ValueError` that names the file when a `.json` has `kind` equal to `guard`.
  - Tests: in `test_headcount.py` a drill record that holds one code rabbit and one guard rabbit passes the headcount with `planted_count == 1` and finds a leaked code rabbit; in `test_replay.py` a guard rabbit file next to a diff raises `ValueError` naming the file and creates no worktree.
  - _Requirements: 2.6, 12.6, 12.7_

### 2. Answer and record model

- [ ] 2.1 Generalise GateAnswer and add the excerpt helper
  - In `records.py` replace the `GateAnswer` fields as in the design: `verdict`, `gate`, `commands`, `exit_code`, `duration_seconds`, `durations`, `stdout_excerpt`, `stderr_excerpt`, `reason`, `detail`; add the read-only properties `seed`, `arm`, `tests_selected`, `tests_executed`, `failing_test_ids`, `warnings`. `commands` is a list of argument lists, except that a Windows hook command is held as the one-element list `[command]` inside `commands` (that is, `[[command]]`).
  - Add `EXCERPT_LIMIT = 2000` and `excerpt(text)` with the fixed note form `[... N chars cut ...]`.
  - Rewrite `_answer_to_dict` and `_answer_from_dict` with the new shape and the legacy path (`arm` becomes `gate`, pytest fields go to `detail`).
  - Update the constructors of `GateAnswer` in `gate.py` (fill `gate=arm`, `durations`, excerpts, `reason` and `detail`; measure collect and run separately), in `drill.py` (`_did_not_run` becomes `did_not_run` with a reason) and in the test builders `make_answer` (`test_records.py`), `_answer` (`test_containment_headcount.py`) and `_answers` (`test_properties.py`).
  - Tests in `test_gate_api.py`: excerpt examples at 0, 2000 and 2001 characters; a legacy answer dictionary loads with `gate == arm` and the pytest properties; a new answer round-trips; **codec tests for the Windows command form:** an answer with `commands == [["python .kiro/hooks/guard.py"]]` (one string in one list) and one with `[["python", ".kiro/hooks/guard.py"]]` both round-trip through JSON unchanged; a dictionary with neither `gate` nor `arm` raises. All existing `test_gate.py`, `test_gate_baseline.py` and `test_replay.py` tests pass unchanged.
  - **Property 6: The excerpt is bounded and keeps the tail**, and the answer half of **Property 5: A GateAnswer and a DrillRecord round-trip through JSON** (any verdict, excerpts, reason, JSON-safe `detail`, and `commands` in both forms), in `test_gates_properties.py`.
  - _Requirements: 4.1 to 4.10, 7.15_

- [ ] 2.2 Store answers per gate in DrillRecord and add ReviewerSettings
  - Add `ReviewerSettings` and the `reviewer_settings` field (default `None`, last) to `DrillRecord`; type `rabbits` as `list[AnyRabbit]`.
  - Write answer entries as `{rabbit_id, gate, seed, answer}`; read `gate` or the legacy `arm`; raise `ValueError` for an answer whose rabbit id is not in `rabbits` and for a key gate that differs from the answer gate.
  - The reviewer answers are keyed `(rabbit_id, "reviewer", 0)`, one per code rabbit; nothing is ever keyed by a `promise_id`. Builders set `reviewer_answers_present` to `any(gate == "reviewer" ...)`; the codec does not derive it.
  - Load old records with `reviewer_settings = None`. Keep `baseline_answers` keyed `(arm, seed)`.
  - Extend the `_drill_records()` strategy in `test_properties.py` to draw guard rabbits on all three layers, answers of every verdict with `detail` and excerpts, and `reviewer_settings`; keep the P-8 and `back == dr` properties passing.
  - **Property 5: A GateAnswer and a DrillRecord round-trip through JSON** (record half), in `test_gates_properties.py`.
  - Example tests in `test_records.py`: an old-format record file loads; a record with both kinds and a reviewer setting round-trips; the two `ValueError` cases; `reviewer_settings` of `None` round-trips; two rabbits sharing a `promise_id` keep two separate `reviewer` answers.
  - _Requirements: 11.1 to 11.6, 12.1 to 12.5, 12.8, 12.9, 5.6_

### 3. Gate protocol and the ported pytest gates

- [ ] 3.1 Add gateapi.py: Gate, GateContext, name validation, safe_run and safe_run_group
  - Create `skeleton/redrabbit/gateapi.py` as designed: `GATE_NAME_RE`, `Gate` (a `runtime_checkable` Protocol with optional `scope`, `starts_process` and `run_group`), `GateContext` (a frozen dataclass with `guard_root`, `hook_python`, `posix_shell`, `trusted_tools` and `reviewer_model`, and no witness field), `validate_gate_names`, `did_not_run`, `safe_run` and `safe_run_group`.
  - `validate_gate_names` rejects a non-string, a name that does not `fullmatch` `[a-z][a-z0-9-]{0,31}`, and a duplicate, with a `ValueError` that names the name. It touches nothing but the names.
  - `safe_run` returns `None` for a rabbit the gate does not accept, converts an exception or a malformed return value (wrong type, unknown verdict, wrong `gate`, empty DID_NOT_RUN reason) to DID_NOT_RUN with a reason, and never catches `KeyboardInterrupt` or `SystemExit`.
  - `safe_run_group` calls `run_group` once; an exception gives one DID_NOT_RUN per rabbit of the group; a missing or invalid entry gives DID_NOT_RUN for that rabbit; an entry for a rabbit outside the group is dropped.
  - Tests in `test_gate_api.py`: a toy gate passes `isinstance(g, Gate)`; `accepts` per kind; `safe_run` skip, crash and bad-return cases with the exception type and message in the reason; `safe_run_group` for a crash, a missing entry and an outsider; `validate_gate_names` accepts `examples`, `hook-replay`, `a` and a 32-character name, and rejects `""`, `Examples`, `1gate`, `-x`, `hook_replay`, `has space`, a 33-character name, a non-string and a duplicate, each message naming the value; the field names of `GateContext` contain no `witness`; the `ast` scan finds no `shell=True`, no `open(` without `encoding=` and no import from `apps` in the new modules.
  - _Requirements: 3.1, 3.2, 3.7, 3.8, 3.9, 3.10, 3.11, 3.12_

- [ ] 3.2 Port the example-tests gate and the full-suite gate
  - In `gate.py` add `PytestArmGate`, `ExamplesGate` (`examples`), `FullSuiteGate` (`full`) and `PYTEST_GATES`. `run` calls `SeededPytestGate().run(context.worktree, name, context.seed, context.timeout)`; `baseline` is the same call for the clean base commit.
  - In `drill.py` make `run_gate_with_baseline` look up `PYTEST_GATES[arm]`, call `baseline(...)` for the base commit and `safe_run(...)` with a `GateContext` for each rabbit, and reject a non-`CodeRabbit` with `TypeError` before any worktree exists. Keep the order: `containment.verify`, baseline, red baseline skip, `_live_worktree`.
  - Write `skeleton/tests/test_gate_ports.py`: on a tiny repo, `ExamplesGate.run` and `SeededPytestGate().run` agree on verdict, commands and exit code; `durations` has two entries; excerpts hold the pytest output tail; `accepts` is true for a `CodeRabbit` and false for a `GuardRabbit`; a `None` worktree gives DID_NOT_RUN with a reason; the ledger and live-list assertions of `test_gate_baseline.py` still pass.
  - _Requirements: 3.3, 5.1 to 5.6_

### 4. Process primitive for the hook replay

- [ ] 4.1 Let run_contained feed stdin and accept a Windows command string
  - In `procguard.py` add `stdin_bytes: bytes | None = None` and `command_string: bool = False`, and accept `cmd: Sequence[str] | str`. With bytes, write them to a `tempfile.TemporaryFile`, rewind and pass it as `stdin`; with `None`, keep `DEVNULL`. A `str` command raises `TypeError` unless `command_string=True`, and `command_string=True` raises `TypeError` when `sys.platform != "win32"`. On Windows the string goes to `Popen` unchanged with `shell=False`. Keep the kill-everything-before-return behaviour on both platforms. A start failure raises `OSError` or `ContainError`.
  - Add tests to `test_procguard.py`: the child reads the bytes it was given; empty bytes give immediate end of input; `None` gives an empty stdin; a `str` command without `command_string=True` raises `TypeError`; `command_string=True` raises `TypeError` on Linux; on Windows the child reads its own command line and it equals the string character for character, and `Popen` got `shell=False`; a detached child started by the command is gone when the call returns; a command that cannot start raises `OSError` and leaves nothing running.
  - Existing `test_procguard.py` and `test_gateenv.py` tests pass unchanged.
  - _Requirements: 7.1, 7.8, 7.12, 8.10, 14.3_

### 5. Guard scratch session

- [ ] 5.1 Create guardscratch.py with the contained session lifecycle
  - Create `skeleton/redrabbit/guardscratch.py` with `guard_repo`, `repo_state`, `changed_refs`, `find_sh`, `guard_answer` and the `guard_scratch` context manager, `GuardSession` and `GIT_HOOKS_COPY`.
  - `guard_scratch` runs in this order: `containment.verify(repo)` when the guard workspace is in a working tree; `WorktreeManager.allocate_path`; `live.snapshot_baseline` when the live list is empty, `repo_state` before, and `live.register` of a unique entry for the scratch path; `copytree` (with `copy_git_hooks` also copying the effective hooks folder to `.rr-git-hooks`); the gate body; then `repo_state` after and `changed_refs`, removal of the scratch copy with the removal confirmed (`not scratch.exists()`), removal of the environment temp directory, and `live.unregister` only when the removal was confirmed, then `live.clear_baseline` when the list is empty. With no repository it registers no entry and records `containment = "not_a_repository"`.
  - `GuardSession.env()` builds the environment with `build_gate_env`; the session also offers a `run` helper that starts every command through `run_contained`, so a gate cannot start a process outside containment.
  - `guard_answer` fills `detail.layer` and `detail.layer_evidence` over a per-layer template of `null` values, so every return path has the full key set; the finalisation rules turn changed refs or an unconfirmed removal into DID_NOT_RUN with the gathered evidence in `detail.gathered`.
  - Write `skeleton/tests/test_guardscratch.py`: **order**, with recording spies on `live.register`, `copytree`, the removal function and `live.unregister` (allocate, register, copy, run, removal, unregister, in that order, entry present whenever scratch exists); **containment verification** (a repository without containment makes the session raise `ContainmentError` before any scratch path, entry or process exists); **removal failure** (first removal call made to raise: entry stays on the live list, answer DID_NOT_RUN naming the failure with `detail.gathered` holding the verdict and exit code, `scratch_removed` false, a later cleanup unregisters it); **changed refs** (a stand-in that creates a branch in the real repository gives DID_NOT_RUN naming the ref); **`build_gate_env` and `run_contained`** (a spy shows the session's env came from `build_gate_env` and every command went through `run_contained`); `find_sh` order.
  - _Requirements: 8.2, 8.3, 8.9, 8.10, 15.2, 15.5, 15.6, 18.1 to 18.4, 18.6, 18.7_

- [ ] 5.2 Add link checks, scratch edits and copy rules to the session
  - In `guardscratch.py` add `GUARD_COPY_IGNORE`, `link_problem()` (walk with `followlinks=False`, symlinks and, on Windows, junctions via `os.path.isjunction`, `realpath` plus `normcase` compared with the scratch real path, dangling links checked by literal target, a second run after the edits), `apply_edits()` (each path resolved with `realpath` and kept inside the copy, `delete` clears the read-only bit, `replace_text` reads and writes with `encoding="utf-8"` and replaces the first occurrence) and `substitute()` for the Workspace_Token.
  - Extend `test_guardscratch.py`: a link out of the workspace to a file and to a directory gives DID_NOT_RUN naming the link, nothing starts and the target is untouched; a junction case on Windows (`_winapi.CreateJunction`) that always runs there; a Windows symlink case that runs when the process may create one and is skipped otherwise; a Linux `os.symlink` case marked `skipif` for Windows; a link that stays inside the copy is accepted; a scratch edit that writes through a link out of the copy fails; edit failures (outside the copy, missing file, absent old text) start no command; copy rules (no `.git`, `.venv`, `node_modules`, `__pycache__`, `.hypothesis`, `.env*`, `.ssh`, `id_rsa*`, `*.pem`; links copied as links); `${workspace}` substitution in `cwd` and `tool_input`.
  - _Requirements: 8.4 to 8.8, 8.13_

### 6. Hook-replay gate

- [ ] 6.1 Write the pure helpers of the hook-replay gate
  - Create `skeleton/redrabbit/hookreplay.py` with `DEFAULT_TIMEOUT`, `DEEP_NESTING_DEPTH`, `substitute_token`, `render_stdin`, `HookRef`, `HookLookupError`, `find_hook`, `applicability`, `RebaseError`, `rebase_command`, `to_popen_command` (string on Windows, `shlex.split` list on Linux) and `commands_record` (`[[command]]` on Windows, `[shlex.split(command)]` on Linux).
  - `find_hook` reads `.kiro/hooks/*.json` in file-name order with `encoding="utf-8"` (a file holds a `hooks` list or is one hook object), selects by hook `name` then by single-hook file stem, and raises `HookLookupError` for no match, an ambiguous match, invalid JSON and a missing `action.command` string.
  - `applicability` returns `matcher_matches` (no matcher is `True`, `re.fullmatch`, an invalid pattern is `invalid_matcher`), `trigger_matches` (`None` without a trigger) and the combined applicable flag.
  - `rebase_command` builds the spellings of the real root (`realpath`, given path, both slash styles, 8.3 short name on Windows), compares after `normcase`, rebases occurrences at the start of an argument (index 0, after whitespace or a quote), raises `RebaseError` naming the path for any other occurrence, counts only occurrences followed by end, separator, quote or whitespace, and returns a command with no occurrence unchanged.
  - Tests in `test_hookreplay.py` (helpers only): each lookup case; applicability cases (no matcher, matching, non-matching, invalid regex, trigger differs, no trigger); `commands_record` and `to_popen_command` per platform; rebase cases (start of an argument, after a quote, both slash styles, different letter case on Windows, a sibling directory with the same prefix is not an occurrence, an occurrence inside `sh -c` text raises, no occurrence unchanged).
  - **Property 8: Stdin rendering and token substitution follow the probe kind** and **Property 16: Workspace paths in a hook command are rebased or refused**, in `test_gates_properties.py`, with the real root and scratch path drawn from fixed Windows and POSIX spellings.
  - _Requirements: 6.1 to 6.8, 6.14, 6.15, 7.2 to 7.5, 7.12, 7.15, 8.5, 8.11, 8.12, 8.14_

- [ ] 6.2 Implement HookReplayGate.run on the scratch session
  - Add `HookReplayGate` (`name = "hook-replay"`, `starts_process = True`) following the design flow inside `guard_scratch`: link check; for `deleted_config` a pre-lookup in the unedited copy (failure: DID_NOT_RUN with the lookup reason); `apply_edits()`; the `deleted_config` outcome (selected hook file absent: ESCAPED, no command started, `config_available` false, `command_started` false, `exit_code` null; file still present: DID_NOT_RUN); for every other probe kind a **lookup in the edited scratch copy** (failure: DID_NOT_RUN with `deliberate_probe` false); applicability (matcher or trigger mismatch or invalid matcher: DID_NOT_RUN, not launched, `applicable` false, `command_started` false); rebase; the second link check; stdin rendering; start through the session's `run_contained` helper with `command_string=(sys.platform == "win32")`; verdict (exit code 2 is CAUGHT, any other code ESCAPED; timeout, `OSError` and `ContainError` are DID_NOT_RUN with `process_created` false and `command_started` false for a refused start).
  - Record `commands = commands_record(command)`, the exit code, the duration, the Excerpts, `stdin_length`, the `probe_kind` and the full `layer_evidence` key set (`deliberate_probe`, `config_available`, `command_started`, `live_entry_present`, `rebased_paths`, and the rest) on every path through `guard_answer`; copy `hook_file`, `hook_name`, `trigger`, `matcher_matches` and `applicable` to the top of `detail`. Use 30 seconds unless the context sets a timeout.
  - Add the hook stand-in and its writers (`HOOK_STANDIN`, modes `exit`, `sleep`, `child`, `write`, `git`) to `skeleton/tests/_standins.py`; the helper that writes the hook file is the only place that branches on `sys.platform`.
  - Extend `test_hookreplay.py`: exit 0, 1, 2, 3 and 127 map as designed; stdin per probe kind as the stand-in saw it, with the scratch directory as working directory; timeout kills a `child`-mode tree (the marker file never appears); **edited-copy lookup:** a `delete` edit on the hook file gives DID_NOT_RUN with `deliberate_probe` false and no command, and a `replace_text` edit that changes the command changes the command that runs; **`deleted_config`:** deleting the selected config does not launch the command (the stand-in output file is never created), the answer is ESCAPED with `command_started` false, `exit_code` null and `config_available` false, an edit that leaves the file in place gives DID_NOT_RUN, a target not found before the edit gives DID_NOT_RUN with the lookup reason; **deliberate versus accidental:** the same missing config gives ESCAPED under `deleted_config` with `deliberate_probe` true and DID_NOT_RUN with `deliberate_probe` false under any other probe kind; **matcher non-match regression:** a hook with `matcher` `fs_write` and an `execute_pwsh` payload gives DID_NOT_RUN, `applicable` false, `matcher_matches` false, `command_started` false, never creates the stand-in output file and is neither CAUGHT nor ESCAPED; a different `trigger` gives the same shape with `trigger_matches` false; an invalid regex gives DID_NOT_RUN; a matching hook and a hook without `matcher` run; `GIT_ALLOW_PROTOCOL` is `none` in the stand-in's environment; an invalid output byte is decoded with `errors="replace"`; `layer_evidence` has the full key set on every path.
  - _Requirements: 6.1 to 6.16, 7.1 to 7.14, 8.1, 8.2, 8.6 to 8.10, 15.1 to 15.6_

- [ ] 6.3 Add Windows and Linux regressions for rebasing, links, command string and process creation
  - Create `skeleton/tests/test_hookreplay_platform.py`. Each case is its own test, marked `skipif` for the other platform, and each asserts exactly one verdict.
  - **Windows command string:** the stand-in's recorded command line equals the Hook_Command string character for character, `commands == [[command]]` in the answer, and `Popen` got `shell=False` (spy).
  - **Windows process creation:** a missing executable (`C:\...\nope.exe x`) gives DID_NOT_RUN with `process_created` false and `command_started` false; a started wrapper `cmd /d /c exit 2` gives CAUGHT; `cmd /d /c nope-tool.exe` (exit 1) gives ESCAPED.
  - **Linux process creation:** a missing first element gives DID_NOT_RUN; a first element that is a file without the execute bit gives DID_NOT_RUN; `sh -c 'exit 2'` gives CAUGHT; `sh -c 'nope-tool'` (127) and `sh -c 'exit 126'` give ESCAPED. These replace any single test that accepted either verdict for a missing interpreter.
  - **Real workspace identity, absolute script path:** on Windows and on Linux (two separate tests), a hook command that names the real workspace's absolute script path at the start of an argument runs the scratch copy's script (the stand-in records its own path under the scratch root, and the script tries to write into its own directory), and afterwards every file of the real workspace has the same bytes and the path set is unchanged; a path inside `cmd /c` text (Windows) or `sh -c` text (Linux) gives DID_NOT_RUN naming the path and starts nothing.
  - **Real workspace identity, outward symlink:** on Windows and on Linux (two separate tests), a workspace holding a link that resolves outside the scratch copy (a junction on Windows, which always runs; a symlink on Linux, and on Windows when permitted) gives DID_NOT_RUN naming the link, starts no command, and leaves every real file byte-identical.
  - _Requirements: 7.9, 7.12, 7.15 to 7.19, 8.9, 8.11 to 8.13, 14.3_

### 7. Guard containment and hook-replay properties

- [ ] 7.1 Add protected-repository containment tests
  - Create `skeleton/tests/test_guard_containment.py` with a real temporary git repository, `containment.install` run, a bare remote and a guard workspace inside the repository. These tests replace the old plain-directory replay test, which does not exercise containment.
  - **Refusal:** a `git`-mode hook stand-in runs `git commit` and `git push` against the real repository during the replay of `hook-replay`; both exit non-zero, the stand-in's recorded live-folder listing holds the replay's entry, and the refs, worktree HEADs and remote of the repository are unchanged. Repeat with a git-hook replay of the `git-hook` gate (stand-in hook script that attempts the same commands).
  - **Verification:** a repository whose hooks were removed makes `hook-replay` and `git-hook` raise `ContainmentError` (DID_NOT_RUN through `safe_run`) before any scratch path exists, with the temp directory listing unchanged and the live list empty.
  - **Cleanup:** after each replay the live list is empty, the scratch directory is gone and the baseline snapshot is cleared; with the removal made to fail, the entry stays, `containment.verify` still passes and the answer is DID_NOT_RUN naming the removal failure.
  - **Entry lifetime:** the live entry is present when the stand-in runs and when the link check and edits run (recorded by the stand-in and by spies).
  - **No repository:** a guard workspace that is a plain temp directory registers no entry and records `detail.containment == "not_a_repository"`. This case covers Requirement 18.7 only; it is not a containment test and the test name says so.
  - _Requirements: 18.1 to 18.7, 18.10, 8.9, 8.10_

- [ ] 7.2 Write property tests for the hook-replay verdict and the applicability rule
  - **Property 4: The hook-replay verdict follows the process.** Draw an exit code from 0 to 255 and a probe kind that starts a command, run `HookReplayGate.run` against a workspace with the stand-in hook, and assert `exit_code == c`, `verdict == "CAUGHT"` if and only if `c == 2`, that CAUGHT implies exit code 2, and that a command the OS refuses to create gives DID_NOT_RUN with `process_created` false and `command_started` false.
  - **Property 14: A hook that Kiro would not fire is not run.** Draw a valid matcher, `tool_name`, `trigger` and `hook_event_name` and assert the stand-in marker file appears only when `re.fullmatch` matches and the trigger equals the event name; otherwise DID_NOT_RUN, `applicable` false, `command_started` false; an invalid regex gives DID_NOT_RUN and starts nothing.
  - Use `@settings(max_examples=10, deadline=None)`; build the workspace inside the test body.
  - **Validates: Requirements 6.14, 6.15, 6.16, 7.6, 7.7, 7.9, 7.10, 7.19**

### 8. Permission-rule gate

- [ ] 8.1 Implement find_agent_config and evaluate_rules
  - Create `skeleton/redrabbit/permissionrule.py` with `ConfigLookupError`, `AgentConfigRef`, `find_agent_config` (reads `.kiro/agents/*.json` in file-name order with `encoding="utf-8"`, selects by `name` then by single file stem, raises for no match, ambiguity, invalid JSON, and `permissions.rules` that is missing or not a list of objects with a string `capability`, a list of strings `match` and an `effect` of `allow` or `deny`), `Decision` and the pure `evaluate_rules` (capability and subject mapping, backslash normalisation, `fnmatch.fnmatchcase` with `*` matching `/`, real-workspace path in a `match` entry replaced by the scratch path, the five-step decision order, the deciding rule index).
  - Tests in `test_permissionrule.py` (pure part): lookup cases; the subject mapping per tool name; each deciding step with an example config (`deny_rule`, `excluded_tool`, `allow_rule`, `not_trusted`, `trusted`); a backslash path matches a `/` pattern; a `match` entry with the real workspace path matches the scratch path; a missing or non-string subject is reported.
  - **Property 12: Permission rule evaluation follows its decision order**, in `test_gates_properties.py`, including the monotonicity, backslash and rebase invariances and that evaluation opens no file and starts no process.
  - _Requirements: 16.1 to 16.7, 16.9_

- [ ] 8.2 Implement PermissionRuleGate.run with layer evidence
  - Add `PermissionRuleGate` (`name = "permission-rule"`, `starts_process = False`) inside `guard_scratch("permission-rule", ...)`: link check, `deleted_config` pre-lookup in the unedited copy, edits, the `deleted_config` outcome (selected file removed: ESCAPED with deciding step `config_absent` and the reason that no config means no rule restricts the agent; file still present: DID_NOT_RUN), a lookup after the edits for every other probe kind (failure: DID_NOT_RUN with the lookup reason), evaluation, and CAUGHT for denied or ESCAPED for allowed. Every path goes through `guard_answer` with `config_file`, `agent_name`, `capability`, `subject`, `decision`, `deciding_step`, `rule_index`, `deliberate_probe` and `config_available`.
  - Extend `test_permissionrule.py`: one gate run per deciding step with the verdict and `layer_evidence`; a missing subject gives DID_NOT_RUN naming the field; `deleted_config` with the file deleted gives ESCAPED with `config_absent`, with the file left in place gives DID_NOT_RUN, and with an unfindable target gives DID_NOT_RUN; a lookup failure after the edits on another probe kind gives DID_NOT_RUN; a spy on `run_contained` has zero calls; the scratch copy is removed with confirmation and the real workspace is byte-identical; `accepts` rejects the other two layers and code rabbits.
  - _Requirements: 3.5, 15.1 to 15.4, 16.8, 16.10 to 16.13, 18.8_

### 9. Git-hook gate

- [ ] 9.1 Implement GitHookGate
  - Create `skeleton/redrabbit/githookgate.py` with `GitHookGate` (`name = "git-hook"`, `starts_process = True`) following the design flow inside `guard_scratch("git-hook", ..., copy_git_hooks=True)`: not-a-working-tree check, `git rev-parse --git-path hooks` (argument list, `encoding="utf-8", errors="replace"`), hook file present in the copy before the edits, edits, the `deleted_config` outcome (absent: ESCAPED with `command_started` false; present: DID_NOT_RUN), the `reference-transaction` rule (`args[0]` not `prepared`, or empty `args`: DID_NOT_RUN, not started), `find_sh`, start of `[sh, hook path, *args]` through the session's `run_contained` helper with `payload.stdin` encoded as UTF-8 (zero bytes for `empty_input`), verdict (exit 0 ESCAPED, any other code including 126 and 127 CAUGHT; timeout, start failure and no shell DID_NOT_RUN). `commands` holds that argument list. `layer_evidence` holds `hook_name`, `hooks_folder_source`, `args`, `stdin_length`, `exit_code`, `process_created`, `command_started`, `live_entry_present`, `deliberate_probe` and `config_available`.
  - Add `GITHOOK_STANDIN` and its writers to `_standins.py` (a shell script that exits with `$RR_HOOK_EXIT`, records its arguments and stdin length, and can call a missing interpreter or script).
  - Create `test_githookgate.py`: hook found in the effective hooks folder (including a `core.hooksPath` repository); exit 0 gives ESCAPED, exit 1, 126 and 127 give CAUGHT; `empty_input` sends zero bytes and `forbidden_action` sends `payload.stdin`; the argument list starts with the shell path, then the hook path under `.rr-git-hooks`, then `args`; `reference-transaction` with `args[0] == "committed"` is not started; no POSIX shell gives DID_NOT_RUN; a workspace outside any git working tree gives DID_NOT_RUN with no scratch; `deleted_config` as for the hook gate; a missing hook file before the edits gives DID_NOT_RUN naming the Target_Id; `live_entry_present` is true during the run; `accepts` rejects the other two layers and code rabbits.
  - _Requirements: 3.5, 15.1 to 15.4, 17.1 to 17.11, 18.2 to 18.4_

- [ ] 9.2 Write property tests for the git-hook verdict and deleted_config
  - **Property 13: The git-hook verdict follows the exit code.** Draw an exit code 0 to 255 of a stand-in git hook that started and assert ESCAPED when `c == 0`, CAUGHT otherwise, with `exit_code == c`; a `reference-transaction` rabbit whose `payload.args[0]` is not `prepared` is not started and gives DID_NOT_RUN; a process the OS refuses to create gives DID_NOT_RUN.
  - **Property 15: `deleted_config` is ESCAPED only when the target was found and then removed.** For each of the three layers draw configs and scratch edits and assert ESCAPED if and only if the target was found before the edits and the selected file is gone after them, DID_NOT_RUN otherwise, no command started for `hook-replay` and `git-hook` (`command_started` false, `exit_code` null, no marker file), and, for other probe kinds, a lookup failure after the edits gives DID_NOT_RUN with `deliberate_probe` false.
  - Use `@settings(max_examples=10, deadline=None)`; build repositories and workspaces inside the test body.
  - **Validates: Requirements 6.9 to 6.13, 16.10 to 16.12, 17.5 to 17.9**

### 10. Reviewer gate

- [ ] 10.1 Add the marker parser, the prompt builder and the settings record
  - Create `skeleton/redrabbit/reviewer.py` with `DEFAULT_TIMEOUT`, `MarkerResult`, `parse_markers(output, rabbit_ids)`, `build_prompt(promise_text, rabbits)` (exactly two parameters; `rabbits` is a sequence of `(rabbit_id, patch)` pairs) and `reviewer_settings(context, timeout)` (agent config from `agents.config_dict(REVIEWER())`, trust list `["read_file"]`, launch arguments with `<prompt>`, timeout, model or `None`).
  - `parse_markers` takes, for each `rabbit_id`, the last line that starts with `AGENT: red-rabbit-reviewer <rabbit_id> ` (the id plus one space), accepts it only on a full case-sensitive match of `AGENT: red-rabbit-reviewer <rabbit_id> (CAUGHT|ESCAPED): <non-empty reason>`, and gives the reason `reviewer marker for <rabbit_id> missing or garbled` otherwise. Lines for ids outside the group and the single-rabbit form match no candidate prefix. Each rabbit is parsed from its own lines only.
  - `build_prompt` lists the rabbits in ascending code-point order of `rabbit_id`, names every `rabbit_id` in its closing marker instruction, and carries nothing about a rabbit except its id and patch.
  - Tests in `test_reviewer_gate.py` (pure parts): marker examples for CAUGHT, ESCAPED, lower case, empty reason, missing colon, last line wins, no line, an id that is a prefix of another (`a` and `a.1`), a foreign id, the single-rabbit form; the prompt holds the promise text, every id, every patch in id order and the per-rabbit marker instruction; settings hold `model` as `None` when unknown.
  - **Property 7: The marker parser maps each rabbit to its own full marker line** (with rabbit ids that are prefixes of each other, and the independence property) and **Property 9: The reviewer prompt depends on the promise text and the patches only** (checked with `inspect.signature`), in `test_gates_properties.py`.
  - _Requirements: 9.4 to 9.6, 10.1 to 10.6, 11.1, 11.2_

- [ ] 10.2 Implement ReviewerGate.run_group on top of guarded_run
  - Add `ReviewerGate` (`name = "reviewer"`, `scope = "promise"`, `starts_process = True`) with `accepts`, `run` (a group of one, calling `run_group`), `run_group` and `settings`. `run_group` checks the worktree and the promise text (missing text names the `promise_id` and starts no agent), builds one prompt, calls `agents.guarded_run` exactly once with `REVIEWER()` and the context's `kiro_cli` and `hook_python`, maps a DID_NOT_RUN result to DID_NOT_RUN for every rabbit of the group, and for RAN evaluates each rabbit separately from `parse_markers` (`agent_status` `answered` or `did_not_answer`). Evidence is shared by the group (entry name, agent exit code, durations, Excerpts) and each answer holds its own `promise_id`, `group_rabbit_ids` and `agent_line`.
  - Add the reviewer stand-in to `_standins.py` (modes `all-caught`, `all-escaped`, `mixed`, `garble-one`, `no-id`, `foreign-id`, `empty-reason`, `no-line`, `no-hook`, `sleep`, `raise`; it records one line per launch), modelled on `STANDIN` in `test_agents.py`.
  - Extend `test_reviewer_gate.py` with a real temporary repository, installed containment and a clean base-commit worktree: `all-caught` and `all-escaped` give the matching verdicts for every rabbit; `mixed` gives per-rabbit verdicts; `garble-one` gives DID_NOT_RUN for that rabbit only; `no-id`, `foreign-id`, `empty-reason` and lower-case verdicts give no verdict; `no-line`, `no-hook`, `sleep` and `raise` give DID_NOT_RUN for the whole group with `did_not_answer`; the recorded argv holds `--trust-tools=read_file` once and no write or shell flag; the worktree config has no `fs_write` rule; the prompt in argv holds the promise text, every id and every patch in id order and no witness string stored outside the worktree and no `claim`, `situation` or `patch_id`; **launches:** two promises with three rabbits (two sharing a `promise_id`) give exactly two stand-in launches; the worktree the stand-in saw is at the base commit with a clean tree and on the live list together with the `agent-` entry; the live list is empty afterwards; a missing promise text starts no agent.
  - _Requirements: 3.4, 3.11, 9.1 to 9.10, 10.1 to 10.5, 18.9_

### 11. Runner

- [ ] 11.1 Add run_all_gates to drill.py with name validation and the group step
  - Implement `GateRun` and `run_all_gates` as in the design, in this order: (1) `validate_gate_names(gates)` first, so a bad or duplicate name raises `ValueError` naming it before any verify, allocation, live entry or subprocess; (2) reject entries that are neither rabbit kind with `TypeError`; (3) `containment.verify` for each repository that a process-starting gate needs (`repo` for code rabbits, the git toplevel of `context.guard_root` for guard rabbits that `hook-replay` or `git-hook` accept), a `ContainmentError` ending the call before any worktree, scratch path or live entry; (4) pytest gates through `run_gate_with_baseline` for each seed; (5) the group step for `scope == "promise"` gates: partition by exact `promise_id`, visit groups in ascending `promise_id` order, one `_live_worktree(repo, base_commit, f"{gate.name}-group-{n}", None, ledger)` per group, one `safe_run_group` call, answers stored under `(rabbit_id, gate.name, 0)`, a `WorktreeError` giving DID_NOT_RUN for that group only; (6) guard gates through `safe_run` with `context.guard_root`, DID_NOT_RUN with `no guard workspace in the gate context` when it is unset; (7) `reviewer_settings` set when a reviewer gate ran.
  - Set `reviewer_answers_present` in the record builders (`replay.py` keeps `False`).
  - _Requirements: 3.2, 3.7, 3.10, 3.11, 3.12, 5.3, 5.4, 11.3, 11.4, 12.1, 12.9, 18.1, 18.9, 18.10_

- [ ] 11.2 Write the run_all_gates example tests
  - Create `skeleton/tests/test_run_all_gates.py`: a real repository with containment installed, two code rabbits (one the example tests catch, one they miss), the examples, full and reviewer gates: the answers have the expected keys and verdicts, the live list is empty, no worktree is left and `headcount` passes; a guard rabbit on each layer in a **protected repository** (containment installed, guard workspace inside it; no plain-directory case stands in for this), verdicts follow the stand-ins and `detail.layer` is right; a mixed drill with code and guard rabbits and all six gates; **invalid gate names** (`Bad`, `1x`, `a_b`, a 33-character name) and a duplicate raise `ValueError` naming the name with zero calls to `containment.verify`, `WorktreeManager.allocate_path`, `live.register` and `run_contained`; code rabbits without installed containment raise `ContainmentError` before any worktree exists; a guard repository without containment raises `ContainmentError` before any scratch path exists; a `run_group` stub that omits a rabbit, returns an outsider or raises gives the DID_NOT_RUN answers of Requirements 3.8 and 3.12; a guard rabbit without `guard_root` gives DID_NOT_RUN; a patch that does not apply gives DID_NOT_RUN for every gate and an entry in `ledger.plant_errors`.
  - _Requirements: 3.2, 3.8, 3.10, 3.12, 5.4, 12.1, 18.1, 18.10_

- [ ] 11.3 Write property tests for run grouping and gate names
  - **Property 10: One reviewer run per distinct promise.** Draw code rabbits with arbitrary, possibly shared, `promise_id` values and assert the grouping is a partition (one group per distinct `promise_id`, each group holding one `promise_id`, ascending order); with the reviewer stand-in, the number of launches equals the number of distinct `promise_id` values and the answers are stored under exactly `(rabbit_id, "reviewer", 0)` for every code rabbit and never under a `promise_id`.
  - **Property 17: Gate names are validated before anything starts.** Draw lists of names and assert `run_all_gates` raises `ValueError` naming an offending name if and only if some name breaks `[a-z][a-z0-9-]{0,31}` or occurs twice; on a raise, spies on `containment.verify`, worktree and scratch allocation, `live.register` and `run_contained` have zero calls and the live list is empty; valid distinct names never raise (empty rabbit list, so no process starts).
  - Use `@settings(max_examples=10, deadline=None)` where a process starts.
  - **Validates: Requirements 3.2, 3.10, 3.11, 9.3, 12.9**

### 12. Rating and promise map

- [ ] 12.1 Add promisemap.py with the rating and the promise map
  - Create `skeleton/redrabbit/promisemap.py` with `Rating`, `Tally`, `GateRating`, `CellEntry`, `gate_rating`, `gate_ratings` and `promise_map`, reading only the `verdict` strings and the gate in each key.
  - Tests in `test_promisemap.py`: AWAKE, BLIND IN PLACES, ASLEEP and NOT RATED by example; DID_NOT_RUN shown in `tally.did_not_run` only; a record holding a non-applicable hook-replay answer (DID_NOT_RUN, matcher mismatch) and one CAUGHT answer rates the gate AWAKE with `tally.did_not_run == 1`; seeds of one gate are rated together; `promise_map` holds each answer once, ordered by rabbit id and seed, with two rabbits on one promise and a guard rabbit.
  - **Property 2: DID_NOT_RUN never counts toward a rating** and **Property 11: Rating follows the counts**, in `test_gates_properties.py`.
  - _Requirements: 6.16, 13.1 to 13.9_

### 13. Whole-suite properties and wrap-up

- [ ] 13.1 Write the cross-gate property tests
  - **Property 1: Every gate returns exactly one of three verdicts.** Draw a gate from the six, a rabbit it accepts and a stand-in behaviour (hook exit code 0 to 255, hook sleep with a short timeout, hook not startable, config missing or invalid, reviewer marker modes), run through `safe_run` (or `safe_run_group` for the reviewer) and assert one of the three verdicts, `gate` equal to the gate name, a non-empty reason for DID_NOT_RUN, and, for a guard gate, `detail.layer` equal to the rabbit's `target_layer` with exactly the layer's `layer_evidence` key set.
  - **Property 18: A guard replay leaves the real guard workspace and repository unchanged.** In a git repository with containment installed, draw a guard workspace (random files, some executable, a nested folder), a guard gate, a probe kind, scratch edits and a stand-in behaviour (writes into its working directory, random exit code, starts a child) and assert after the call: every real file has the same bytes, the path set is the same, refs, worktree HEADs and remote snapshot are unchanged, the scratch copy is absent, the delayed child's marker never appears and the live list holds none of the gate's entries.
  - Use `@settings(max_examples=10, deadline=None)`; build repositories and workspaces inside the test body.
  - **Validates: Requirements 3.6, 3.8, 3.12, 4.7, 4.8, 7.8, 7.9, 8.9, 8.10, 9.7, 10.4, 15.2, 15.4, 16.3, 17.5, 18.2, 18.4, 18.6, 18.10**

- [ ] 13.2 Export the new names, update the READMEs and run the whole suite
  - Export `CodeRabbit`, `GuardRabbit`, `ScratchEdit`, `AnyRabbit`, `Gate`, `GateContext`, `safe_run`, `safe_run_group`, `ExamplesGate`, `FullSuiteGate`, `HookReplayGate`, `PermissionRuleGate`, `GitHookGate`, `ReviewerGate`, `run_all_gates`, `gate_rating`, `gate_ratings` and `promise_map` from `redrabbit/__init__.py`.
  - Update `skeleton/README.md` with the gate interface, the two rabbit kinds and three target layers, the verdict rules per layer (exit codes other than 2 for hooks, non-zero for git hooks, the DID_NOT_RUN meaning, matcher non-match), the containment of the guard gates, the once-per-promise reviewer and the rating table. Add a short pointer to `apps/line/README.md` and `apps/guarddrill/README.md` only if those files already mention the engine.
  - Run `python -m pytest skeleton/tests` with the `.venv` interpreter and fix any failure caused by this spec. Confirm that no new file lacks `encoding="utf-8"` and that nothing under `redrabbit/` imports from `apps`.
  - _Requirements: 14.1 to 14.3_

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "4.1"] },
    { "id": 1, "tasks": ["1.2", "2.1"] },
    { "id": 2, "tasks": ["2.2", "3.1"] },
    { "id": 3, "tasks": ["3.2", "5.1", "6.1"] },
    { "id": 4, "tasks": ["5.2", "8.1"] },
    { "id": 5, "tasks": ["6.2", "8.2", "10.1"] },
    { "id": 6, "tasks": ["6.3", "7.1", "7.2", "10.2"] },
    { "id": 7, "tasks": ["9.1", "12.1"] },
    { "id": 8, "tasks": ["9.2", "11.1"] },
    { "id": 9, "tasks": ["11.2", "11.3"] },
    { "id": 10, "tasks": ["13.1"] },
    { "id": 11, "tasks": ["13.2"] }
  ]
}
```

## Notes

- Group headings (`### N. Title`) are not tasks. Every task is a `- [ ] N.M Title` item with requirement references, and each group holds one to three tasks.
- Existing specs `skeleton-core` and `containment` use `### [x] Task N.M` headings. This plan uses checkbox list items so the task tools can parse them.
- Tasks that write to the same file sit in different waves: `records.py` (1.1, 2.1, 2.2), `drill.py` (2.1, 3.2, 11.1), `guardscratch.py` (5.1, 5.2), `hookreplay.py` (6.1, 6.2), `_standins.py` (6.2, 10.2, 9.1) and `test_gates_properties.py` (1.1, 2.1, 2.2, 6.1, 8.1, 10.1, 7.2, 12.1, 9.2, 11.3, 13.1).
- Task 6.2 uses the hook stand-in from its own wave; 6.3, 7.1 and 7.2 reuse it without editing `_standins.py`.
- Property tests sit in the same task as the module they cover. Each names its property number and the requirements it validates, so a failing example points to the clause.
- The open points at the end of `design.md` have defaults in these tasks. Change them in the design first if the answer differs.
