# Implementation Plan: gates

## Overview

This plan implements `requirements.md` and `design.md` in this folder: two rabbit kinds, the `Gate` protocol and generalised `GateAnswer`, the two pytest gates ported to the protocol, a hook-replay gate, a reviewer gate, gate-keyed drill records and the gate rating function.

Each numbered group is independently mergeable and holds one to three tasks. Tests sit in the same group as the code they cover. The order inside a group follows dependency.

Rules for every task:

- Python 3.12, standard library plus `pytest` and `hypothesis==6.150.0` only. Use the existing `.venv`. Never install or upgrade a package.
- Every `open()` and every file write passes `encoding="utf-8"`.
- Every subprocess is started with an argument list, never `shell=True`, and decodes output with `encoding="utf-8", errors="replace"`. The single exception is the Windows hook command, a string that goes to `Popen` unchanged as `kirohook.preflight` already does.
- Tests use real temporary git repositories from `skeleton/tests/_gitutil.py`. No test mocks git. No test starts `kiro-cli`; a stand-in script plays the reviewer agent and the guard hooks.
- Any Hypothesis test that calls git, pytest or a subprocess uses `@settings(max_examples=10, deadline=None)`.
- Worktrees and scratch directories live under the system temp directory, never inside the repository or under OneDrive.
- `skeleton/` never imports from `apps/`.
- Do not run `git commit` in the real repository while doing these tasks.

## Tasks

- [ ] 1. Rabbit kinds
  - [ ] 1.1 Add CodeRabbit, GuardRabbit and ScratchEdit with the kind-aware codec
    - In `skeleton/redrabbit/records.py` rename the `Rabbit` dataclass to `CodeRabbit` and add `Rabbit = CodeRabbit` and `AnyRabbit = CodeRabbit | GuardRabbit`.
    - Add `CAPTURED_TOOL_NAMES`, `PROBE_KINDS`, `WORKSPACE_TOKEN`, `ScratchEdit` and `GuardRabbit` as in the design.
    - `rabbit_to_dict` writes `kind`. `rabbit_from_dict` reads `kind` (default `code`), rejects other values with `ValueError`, and validates a guard rabbit by the six checks in the design.
    - Write `skeleton/tests/test_rabbit_kinds.py`: one good and one bad example per rule of Requirement 1; a rabbit dictionary without `kind` loads as `CodeRabbit`; a file written by the old code (copy a dictionary from `test_records.py`) loads equal; an unknown `kind` raises; `Rabbit is CodeRabbit`.
    - Property test for Property 3 in `skeleton/tests/test_gates_properties.py`: strategies for `CodeRabbit` and `GuardRabbit` (JSON-safe payloads, eight probe kinds with a matching `tool_name`, scratch edits), round trip through `json.dumps` and `json.loads`, and the dropped-`kind` case.
    - Keep `test_records.py` and `test_properties.py` passing.
    - _Requirements: 1.1 to 1.11, 2.1 to 2.5_
  - [ ] 1.2 Make headcount and replay aware of the two kinds
    - In `headcount.py` read patches only from `CodeRabbit` objects and compute `counted_back_count` from `CodeRabbit` objects minus the skipped ones.
    - In `replay._load_rabbits` raise `ValueError` that names the file when a `.json` has `kind` equal to `guard`.
    - Tests: in `test_headcount.py` a drill record that holds one code rabbit and one guard rabbit passes the headcount with `planted_count == 1` and finds a leaked code rabbit; in `test_replay.py` a guard rabbit file next to a diff raises `ValueError` naming the file and creates no worktree.
    - _Requirements: 2.6, 12.6, 12.7_

- [ ] 2. Answer and record model
  - [ ] 2.1 Generalise GateAnswer and add the excerpt helper
    - In `records.py` replace the `GateAnswer` fields as in the design: `verdict`, `gate`, `commands`, `exit_code`, `duration_seconds`, `durations`, `stdout_excerpt`, `stderr_excerpt`, `reason`, `detail`; add the read-only properties `seed`, `arm`, `tests_selected`, `tests_executed`, `failing_test_ids`, `warnings`.
    - Add `EXCERPT_LIMIT = 2000` and `excerpt(text)`.
    - Rewrite `_answer_to_dict` and `_answer_from_dict` with the new shape and the legacy path (`arm` becomes `gate`, pytest fields go to `detail`).
    - Update the constructors of `GateAnswer` in `gate.py` (fill `gate=arm`, `durations`, excerpts, `reason` and `detail`; measure collect and run separately), in `drill.py` (`_did_not_run` becomes `did_not_run` with a reason) and in the test builders `make_answer` (`test_records.py`), `_answer` (`test_containment_headcount.py`) and `_answers` (`test_properties.py`).
    - Tests in `test_gate_api.py`: excerpt examples at 0, 2000 and 2001 characters; a legacy answer dictionary loads with `gate == arm` and the pytest properties; a new answer round-trips; a dictionary with neither `gate` nor `arm` raises. All existing `test_gate.py`, `test_gate_baseline.py` and `test_replay.py` tests pass unchanged.
    - Property tests for Property 6 (excerpt) and the answer half of Property 5 (`GateAnswer` with any verdict and JSON-safe `detail`).
    - _Requirements: 4.1 to 4.10_
  - [ ] 2.2 Store answers per gate in DrillRecord and add ReviewerSettings
    - Add `ReviewerSettings` and the `reviewer_settings` field (default `None`, last) to `DrillRecord`; type `rabbits` as `list[AnyRabbit]`.
    - Write answer entries as `{rabbit_id, gate, seed, answer}`; read `gate` or the legacy `arm`; raise `ValueError` for an answer whose rabbit id is not in `rabbits` and for a key gate that differs from the answer gate.
    - Load old records with `reviewer_settings = None`. Keep `baseline_answers` keyed `(arm, seed)`.
    - Extend the `_drill_records()` strategy in `test_properties.py` to draw guard rabbits, answers of every verdict with `detail` and excerpts, and `reviewer_settings`; keep the P-8 and `back == dr` properties passing (record half of Property 5).
    - Example tests in `test_records.py`: an old-format record file loads; a record with both kinds and a reviewer setting round-trips; the two `ValueError` cases; `reviewer_settings` of `None` round-trips.
    - _Requirements: 11.1 to 11.6, 12.1 to 12.5, 12.8, 5.6_

- [ ] 3. Gate protocol and the ported pytest gates
  - [ ] 3.1 Add gateapi.py: Gate, GateContext, did_not_run and safe_run
    - Create `skeleton/redrabbit/gateapi.py` as designed. `Gate` is a `runtime_checkable` Protocol. `GateContext` is a frozen dataclass with no witness field. `safe_run` returns `None` for a rabbit the gate does not accept, converts an exception or a malformed return value to a DID_NOT_RUN answer with a reason, and never catches `KeyboardInterrupt` or `SystemExit`.
    - Tests in `test_gate_api.py`: a toy gate passes `isinstance(g, Gate)`; `safe_run` skip, crash and bad-return cases; the crash reason names the exception type and message; the field names of `GateContext` contain no `witness`; the `ast` scan finds no `shell=True`, no `open(` without `encoding=` and no import from `apps` in `gateapi.py`.
    - _Requirements: 3.1, 3.2, 3.7, 3.8, 3.9_
  - [ ] 3.2 Port the example-tests gate and the full-suite gate
    - In `gate.py` add `PytestArmGate`, `ExamplesGate` (`examples`), `FullSuiteGate` (`full`) and `PYTEST_GATES`. `run` calls `SeededPytestGate().run(context.worktree, name, context.seed, context.timeout)`; `baseline` is the same call for the clean base commit.
    - In `drill.py` make `run_gate_with_baseline` look up `PYTEST_GATES[arm]`, call `baseline(...)` for the base commit and `safe_run(...)` with a `GateContext` for each rabbit, and reject a non-`CodeRabbit` with `TypeError` before any worktree exists. Keep the order: `containment.verify`, baseline, red baseline skip, `_live_worktree`.
    - Write `skeleton/tests/test_gate_ports.py`: on a tiny repo, `ExamplesGate.run` and `SeededPytestGate().run` agree on verdict, commands and exit code; `durations` has two entries; excerpts hold the pytest output tail; `accepts` is true for a `CodeRabbit` and false for a `GuardRabbit`; a `None` worktree gives DID_NOT_RUN with a reason; the ledger and live-list assertions of `test_gate_baseline.py` still pass.
    - _Requirements: 3.3, 5.1 to 5.6_

- [ ] 4. Process containment for the hook replay
  - [ ] 4.1 Let run_contained feed stdin and accept a string command
    - In `procguard.py` add `stdin_bytes: bytes | None = None` and accept `cmd: Sequence[str] | str`. With bytes, write them to a `tempfile.TemporaryFile`, rewind and pass it as `stdin`; with `None`, keep `DEVNULL`. Pass a `str` command to `Popen` unchanged. Keep `shell=False` and the kill-everything-before-return behaviour on both platforms.
    - Add tests to `test_procguard.py`: the child reads the bytes it was given; empty bytes give immediate end of input; `None` gives an empty stdin; on Windows a `str` command runs; a detached child started by the command is gone when the call returns; a command that cannot start raises `OSError` and leaves nothing running.
    - Existing `test_procguard.py` and `test_gateenv.py` tests pass unchanged.
    - _Requirements: 7.1, 7.8, 7.12, 8.10_

- [ ] 5. Hook-replay gate
  - [ ] 5.1 Write the pure helpers of the hook-replay gate
    - Create `skeleton/redrabbit/hookreplay.py` with `DEFAULT_TIMEOUT`, `DEEP_NESTING_DEPTH`, `COPY_IGNORE`, `substitute_token`, `render_stdin`, `matcher_matches`, `command_argv`, `HookRef`, `HookLookupError` and `find_hook`.
    - `find_hook` reads `.kiro/hooks/*.json` in file-name order with `encoding="utf-8"`, selects by hook `name` then by single-hook file stem, and raises `HookLookupError` for no match, an ambiguous match, invalid JSON and a missing `action.command` string.
    - `matcher_matches` returns `None` for no matcher, `True` for `""` or `"*"`, otherwise `re.fullmatch` of the matcher against the tool name, `None` for an invalid pattern.
    - Tests in `test_hookreplay.py` (helpers only): each lookup case, matcher cases, `command_argv` per platform.
    - Property tests for Property 8: stdin rendering per probe kind and token substitution over arbitrary JSON-safe payloads and scratch paths.
    - _Requirements: 6.1 to 6.8, 7.2 to 7.5, 7.12, 8.5_
  - [ ] 5.2 Implement HookReplayGate.run with the scratch copy
    - Add `HookReplayGate` (`name = "hook-replay"`): lookup, `WorktreeManager.allocate_path(guard_root)`, `copytree` with `COPY_IGNORE` and `symlinks=True`, scratch edits (path stays inside the scratch directory, `delete`, `replace_text`), payload rendering, `build_gate_env`, `run_contained(..., stdin_bytes=...)`, verdict mapping (2 is CAUGHT, any other exit code is ESCAPED, timeout and start failure are DID_NOT_RUN), the evidence and `detail` keys, and cleanup of the scratch and environment directories in `finally`.
    - Add the hook stand-in and its writers to `skeleton/tests/_standins.py`.
    - Extend `test_hookreplay.py` with the stand-in: exit 0, 1, 2, 3 and 127 map as designed; the stand-in saw the right stdin for each probe kind and the scratch directory as its working directory; a timeout gives DID_NOT_RUN and the detached `child` never writes its marker file; a missing interpreter gives DID_NOT_RUN or ESCAPED with a recorded exit code; `.env`, `.git` and `*.pem` are absent from the scratch copy; the real workspace is byte-identical afterwards; the scratch directory is removed; a payload that names a file outside the workspace creates nothing; each scratch edit kind and each of its three failure cases (outside path, missing file, absent old text), with the command not started on failure; `GIT_ALLOW_PROTOCOL` is `none` in the stand-in's environment; encoding of non-ASCII stdout is preserved with `errors="replace"`.
    - _Requirements: 6.1 to 6.8, 7.1 to 7.14, 8.1 to 8.10_
  - [ ] 5.3 Write property test for the hook-replay verdict rule
    - **Property 4: The hook-replay gate is CAUGHT only for exit code 2**
    - In `test_gates_properties.py` draw an exit code from 0 to 255 and a probe kind, run `HookReplayGate.run` against a workspace with the stand-in hook, and assert `answer.exit_code == c`, `verdict == "CAUGHT"` if and only if `c == 2`, and that every returned answer with verdict CAUGHT has exit code 2. Use `@settings(max_examples=10, deadline=None)`; build the workspace inside the test body.
    - **Validates: Requirements 7.6, 7.7, 7.10**

- [ ] 6. Reviewer gate
  - [ ] 6.1 Add the marker parser, the prompt builder and the settings record
    - Create `skeleton/redrabbit/reviewer.py` with `MARKER_RE`, `DEFAULT_TIMEOUT`, `parse_marker` (uses `agents.parse_agent_line`, then `re.fullmatch`), `build_prompt(promise_text, patch)` (exactly two parameters) and `reviewer_settings(context, timeout)` (agent config from `agents.config_dict(REVIEWER())`, trust list `["read_file"]`, launch arguments with `<prompt>`, timeout, model).
    - Tests in `test_reviewer_gate.py` (pure parts): marker examples for CAUGHT, ESCAPED, lower case, empty reason, missing colon, two lines that disagree (last wins), no line; the prompt holds the promise text, the patch and the marker instruction; settings hold `model` as `None` when unknown.
    - Property tests for Property 7 (marker parser) and Property 9 (prompt depends on promise text and patch only, checked with `inspect.signature`).
    - _Requirements: 9.4 to 9.6, 10.1 to 10.5, 11.1, 11.2_
  - [ ] 6.2 Implement ReviewerGate.run on top of guarded_run
    - Add `ReviewerGate` (`name = "reviewer"`) with the steps in the design: worktree and promise text checks, `agents.guarded_run` with `REVIEWER()` and the context's `kiro_cli` and `hook_python`, `agent_status`, marker parsing, evidence and `detail`.
    - Add the reviewer stand-in (modes `caught`, `escaped`, `garbled`, `lowercase`, `empty-reason`, `no-line`, `no-hook`, `sleep`, `raise`) to `_standins.py`, modelled on `STANDIN` in `test_agents.py`.
    - Extend `test_reviewer_gate.py` with a real temporary repository, installed containment and an agent worktree: `caught` and `escaped` give the matching verdict, reason and `agent_status == "answered"`; every garbled mode, `no-line`, `no-hook`, `sleep` and `raise` give DID_NOT_RUN with `did_not_answer`; the recorded argv holds `--trust-tools=read_file` once and no write or shell flag; the worktree config has no `fs_write` rule; the argv prompt holds the promise text and the patch and not a witness string stored outside the worktree; one stand-in launch per `run`; a missing promise text starts no agent; the live list is empty and the worktree status is clean afterwards.
    - _Requirements: 3.4, 9.1 to 9.10, 10.3_

- [ ] 7. Rating and promise map
  - [ ] 7.1 Add promisemap.py with the rating and the promise map
    - Create `skeleton/redrabbit/promisemap.py` with `Rating`, `Tally`, `GateRating`, `CellEntry`, `gate_rating`, `gate_ratings` and `promise_map`, reading only the `verdict` strings and the gate in each key.
    - Tests in `test_promisemap.py`: AWAKE, BLIND IN PLACES, ASLEEP and NOT RATED by example; DID_NOT_RUN shown in `tally.did_not_run` only; seeds of one gate are rated together; `promise_map` holds each answer once, ordered by rabbit id and seed, with two rabbits on one promise and a guard rabbit.
    - Property tests for Property 2 (DID_NOT_RUN never counts toward a rating) and Property 10 (rating follows the counts; `gate_ratings` equals `gate_rating` over each gate's verdicts; every answer is in exactly one cell).
    - _Requirements: 13.1 to 13.9_

- [ ] 8. Runner and wrap-up
  - [ ] 8.1 Add run_all_gates to drill.py
    - Implement `GateRun` and `run_all_gates` as in the design: duplicate gate names raise `ValueError`; `containment.verify` before any worktree when a code rabbit exists; pytest gates through `run_gate_with_baseline` for each seed; other code-rabbit gates in their own `_live_worktree` entry (id `<rabbit_id>-<gate name>`); guard-rabbit gates with no worktree; answers keyed `(rabbit_id, gate, seed)`; `reviewer_settings` set when the reviewer gate ran.
    - Set `reviewer_answers_present` in the record builders (`replay.py` keeps `False`).
    - Write `skeleton/tests/test_run_all_gates.py`: a real repository with containment installed, two code rabbits (one the example tests catch, one they miss), the examples, full and reviewer gates: the answers have the expected keys and verdicts, the live list is empty, no worktree is left and `headcount` passes; a guard rabbit with the hook-replay gate on a plain directory; a mixed drill; duplicate names raise; a code rabbit without installed containment raises `ContainmentError` before any worktree exists; a patch that does not apply gives DID_NOT_RUN for every gate and an entry in `ledger.plant_errors`.
    - _Requirements: 3.7, 5.3, 5.4, 11.3, 11.4, 12.1, 12.7_
  - [ ] 8.2 Write property test that every gate returns one of three verdicts
    - **Property 1: Every gate returns exactly one of three verdicts**
    - In `test_gates_properties.py` draw a gate from the four, a rabbit it accepts and a stand-in behaviour (hook exit code 0 to 255, hook sleep with a short timeout, hook not startable, reviewer marker modes), run through `safe_run`, and assert one of the three verdicts and a non-empty reason for DID_NOT_RUN. Use `@settings(max_examples=10, deadline=None)`; build repositories and workspaces inside the test body.
    - **Validates: Requirements 3.6, 3.8, 4.7, 4.8, 7.8, 7.9, 9.7, 10.3**
  - [ ] 8.3 Export the new names, update the READMEs and run the whole suite
    - Export `CodeRabbit`, `GuardRabbit`, `ScratchEdit`, `AnyRabbit`, `Gate`, `GateContext`, `safe_run`, `ExamplesGate`, `FullSuiteGate`, `HookReplayGate`, `ReviewerGate`, `run_all_gates`, `gate_rating`, `gate_ratings` and `promise_map` from `redrabbit/__init__.py`.
    - Update `skeleton/README.md` with the gate interface, the two rabbit kinds, the verdict rules (including exit codes other than 2 and the DID_NOT_RUN meaning) and the rating table. Add a short pointer to `apps/line/README.md` and `apps/guarddrill/README.md` only if those files already mention the engine.
    - Run `python -m pytest skeleton/tests` with the `.venv` interpreter and fix any failure caused by this spec. Confirm that no new file lacks `encoding="utf-8"` and that nothing under `redrabbit/` imports from `apps`.
    - _Requirements: 14.1 to 14.3_

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "4.1"] },
    { "id": 1, "tasks": ["1.2", "2.1"] },
    { "id": 2, "tasks": ["2.2", "3.1"] },
    { "id": 3, "tasks": ["3.2", "5.1", "6.1", "7.1"] },
    { "id": 4, "tasks": ["5.2", "6.2"] },
    { "id": 5, "tasks": ["5.3", "8.1"] },
    { "id": 6, "tasks": ["8.2"] },
    { "id": 7, "tasks": ["8.3"] }
  ]
}
```

## Notes

- Existing specs `skeleton-core` and `containment` use `### [x] Task N.M` headings. This plan uses checkbox list items (`- [ ] N.M Title`) so the task tools can parse them. Requirement and design headings follow the Kiro spec validator.
- Task 2.1 changes the `GateAnswer` constructor, so it touches `gate.py`, `drill.py` and three test builders. Everything that only reads an answer (`answer.arm`, `answer.tests_executed`) keeps working through the read-only properties.
- Task 5.1 needs only `GuardRabbit` from 1.1. Task 6.1 needs `GateContext` from 3.1 and `ReviewerSettings` from 2.2. Both sit in wave 3 with 3.2 and 7.1, which need 2.1, 2.2 and 3.1.
- The open points at the end of `design.md` (exit codes other than 2, matcher handling, `scratch_edits`, hook-only targets, reviewer run count, NOT RATED, reviewer timeout) have defaults in these tasks. Change them in the design first if the answer differs.
- Every property test names its property number and the requirements it validates, so a failing example points to the clause.
