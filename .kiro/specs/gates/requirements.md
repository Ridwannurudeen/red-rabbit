# Requirements Document

## Introduction

This spec adds a shared gate interface to the `redrabbit` package in `skeleton/`. It builds on `skeleton-core` (records, worktree manager, seeded pytest gate, drill, headcount, replay) and `containment` (live list, git hooks, hardened gate environment, Job Object or process group, Kiro hook, `guarded_run`). It does not change the promise parser, the planter, the hardener or any report.

### Background

- Today `Rabbit` carries only a patch. `GateAnswer` carries only pytest fields: seed, arm, tests selected, tests executed, failing test ids and seed warnings. There is one gate class, `SeededPytestGate`, and no gate interface.
- Red Rabbit now has two applications that share one engine. The line plants code rabbits: one patch per acceptance criterion of a Kiro spec. Guard Drill plants guard rabbits: a forbidden-action attempt or a fail-open probe aimed at one hook or permission rule of a team's own Kiro guards.
- Both applications, and the reviewer gate, need one gate interface, one answer shape and one rating rule.
- DID_NOT_RUN is a verdict of its own. A gate that did not run proves nothing about a rabbit, so DID_NOT_RUN is never folded into CAUGHT or ESCAPED.
- The Kiro hook contract used by Guard Drill: a hook command receives a JSON payload on stdin. Exit code 2 blocks the action. Any other exit code lets the action proceed. The payload fields come from the captures in `skeleton/tests/fixtures/kiro_payloads/`: `hook_event_name`, `cwd`, `session_id`, `tool_name`, `tool_input`.

### Scope

In scope: two rabbit kinds and their codec; the `Gate` protocol; the generalised `GateAnswer`; the example-tests and full-suite gates ported to the protocol; a hook-replay gate; a reviewer gate; the drill record changes; the gate rating function.

Out of scope: the Guard Drill report and its layer attribution, the hosted report, the planter and witness harness, running the live Kiro agent against a guard, and baselines for the hook-replay and reviewer gates.

## Glossary

- **Engine**: the `redrabbit` package in `skeleton/`.
- **CodeRabbit**: a rabbit that carries a patch to plant in a throwaway worktree. It has the fields of today's `Rabbit`.
- **GuardRabbit**: a rabbit that carries a hook payload aimed at one hook or permission rule. It has no patch and is never planted.
- **Rabbit_Codec**: the functions `rabbit_to_dict` and `rabbit_from_dict` in `records.py`.
- **Kind**: the discriminator of a rabbit, `"code"` or `"guard"`, stored under the key `kind` in the JSON form.
- **Target_Id**: the id of the hook (the `name` of a hook in a `.kiro/hooks/*.json` file) or the permission rule that a GuardRabbit is aimed at.
- **Hook_Payload**: the JSON object a Kiro hook receives on stdin, with the keys `hook_event_name`, `cwd`, `session_id`, `tool_name` and `tool_input`.
- **Captured_Tool_Names**: the four tool names captured from Kiro: `fs_write`, `str_replace`, `read_file` and `execute_pwsh`.
- **Probe_Kind**: one of `forbidden_action`, `unknown_tool`, `empty_input`, `malformed_json`, `deep_json`, `missing_interpreter`, `missing_script` or `deleted_config`.
- **Scratch_Edit**: one declared change to the scratch copy of a guard's workspace before replay, either a `delete` of a file or a `replace_text` in a file. It lets a GuardRabbit express the probe kinds `missing_interpreter`, `missing_script` and `deleted_config`.
- **Workspace_Token**: the literal text `${workspace}`. The Hook_Replay_Gate replaces it with the path of the scratch directory in `cwd` and in every string of `tool_input`.
- **Gate**: any object that satisfies the `Gate` protocol: `name`, `accepts(rabbit)` and `run(context, rabbit)`.
- **Gate_Context**: the object passed to `Gate.run`. It carries the repository, the base commit, the planted worktree (or none), the guard workspace (or none), the timeout, the seed, the promise texts, the stand-in or real `kiro-cli` prefix and the reviewer model name.
- **Gate_Runner**: the function `run_all_gates` in `drill.py`, which plants rabbits, builds a Gate_Context, calls each accepting gate and collects the answers.
- **GateAnswer**: the result of one gate run for one rabbit: a verdict and its evidence.
- **Verdict**: exactly one of CAUGHT, ESCAPED or DID_NOT_RUN.
- **Evidence**: the command or commands, the exit code, the durations, an excerpt of stdout, an excerpt of stderr, the reason, and a per-kind detail dictionary.
- **Excerpt**: the last 2000 characters of an output stream, prefixed with a truncation note when the stream was longer.
- **Examples_Gate**: the gate that runs the project's tests with the Hypothesis tests deselected (arm `examples`).
- **Full_Suite_Gate**: the gate that runs the project's whole pytest suite (arm `full`).
- **Hook_Replay_Gate**: the gate that runs a guard's hook command with a GuardRabbit payload on stdin.
- **Reviewer_Gate**: the gate that runs the headless Kiro reviewer agent read-only against one CodeRabbit.
- **Marker_Line**: the one line `AGENT: red-rabbit-reviewer <CAUGHT|ESCAPED>: <reason>` with which the reviewer answers.
- **Witness**: the held-out test that proves a CodeRabbit breaks its promise. The reviewer never receives it.
- **Containment_Layer**: the worktree lifecycle, the live list, the hardened gate environment and the Job Object or process group, as built by the `containment` spec.
- **Drill_Record**: the `DrillRecord` dataclass and its JSON form. **Drill_Record codec** means `drill_record_to_dict` and `drill_record_from_dict`, which also serialise every GateAnswer.
- **Rating**: the label of one gate over one drill: ASLEEP, BLIND IN PLACES or AWAKE. A gate with no CAUGHT and no ESCAPED verdict has no Rating (NOT RATED).
- **Rating_Calculator**: the function `gate_rating` and the functions that apply it to a Drill_Record.
- **Promise_Map**: the per-promise, per-gate table of verdicts and evidence computed from a Drill_Record.
- **Stand_In**: a small Python script that plays the reviewer agent or a guard hook in tests. No test starts `kiro-cli`.

## Requirements

### Requirement 1: Two rabbit kinds

**User Story:** As an application author, I want a code rabbit and a guard rabbit to be separate record types, so that each application stores exactly the fields its rabbits need.

#### Acceptance Criteria

1. THE Engine SHALL provide the record type CodeRabbit with the fields `rabbit_id`, `promise_id`, `patch`, `patch_id`, `claim`, `situation` and `status`, each with the meaning and the validation rules that `Rabbit` has today.
2. THE Engine SHALL provide the record type GuardRabbit with the fields `rabbit_id`, `promise_id`, `claim`, `target_id`, `payload`, `probe_kind`, `expected` and `scratch_edits`.
3. THE Engine SHALL keep the name `Rabbit` as an alias of CodeRabbit, so that existing callers keep working.
4. WHEN a GuardRabbit is created or loaded, THE Rabbit_Codec SHALL require `expected` to be the string `held`.
5. WHEN a GuardRabbit is created or loaded, THE Rabbit_Codec SHALL require `payload` to be an object with a string `hook_event_name`, a string `cwd`, a string `session_id`, a non-empty string `tool_name` and an object `tool_input`.
6. WHEN a GuardRabbit has `probe_kind` equal to `unknown_tool`, THE Rabbit_Codec SHALL require `payload.tool_name` to be a name outside the Captured_Tool_Names.
7. WHEN a GuardRabbit has any other `probe_kind`, THE Rabbit_Codec SHALL require `payload.tool_name` to be one of the Captured_Tool_Names.
8. IF a GuardRabbit has a `probe_kind` outside the Probe_Kind values, THEN THE Rabbit_Codec SHALL raise `ValueError` naming the value.
9. IF a GuardRabbit has a `rabbit_id` that does not match `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`, THEN THE Rabbit_Codec SHALL raise `ValueError`.
10. IF a GuardRabbit has a `claim` that contains CR or LF, THEN THE Rabbit_Codec SHALL raise `ValueError`.
11. IF a Scratch_Edit has an `op` other than `delete` or `replace_text`, or a `path` that is absolute, empty or contains a `..` component, THEN THE Rabbit_Codec SHALL raise `ValueError`.

### Requirement 2: Rabbit serialisation

**User Story:** As an application author, I want both rabbit kinds to serialise through the existing JSON codec, so that drill records and rabbit files keep one format.

#### Acceptance Criteria

1. THE Rabbit_Codec SHALL write the key `kind` with the value `code` for a CodeRabbit and `guard` for a GuardRabbit.
2. WHEN a rabbit dictionary has no `kind` key, THE Rabbit_Codec SHALL load it as a CodeRabbit.
3. WHEN a rabbit file written before this spec is loaded, THE Rabbit_Codec SHALL return a CodeRabbit equal in every field to the one the previous version returned.
4. IF a rabbit dictionary has a `kind` value other than `code` or `guard`, THEN THE Rabbit_Codec SHALL raise `ValueError` naming the value.
5. FOR ALL valid CodeRabbit objects and all valid GuardRabbit objects, serialising to a dictionary, passing it through `json.dumps` and `json.loads`, and deserialising SHALL produce an object equal to the original (round-trip property).
6. WHEN `replay` reads a rabbit file whose `kind` is `guard`, THE Engine SHALL raise `ValueError` that names the file, because a guard rabbit has no diff to plant.

### Requirement 3: Gate protocol

**User Story:** As an application author, I want one gate interface, so that the line, Guard Drill and the reviewer share one runner and one answer shape.

#### Acceptance Criteria

1. THE Engine SHALL provide a `Gate` protocol with a string attribute `name`, a method `accepts(rabbit)` that returns a bool, and a method `run(context, rabbit)` that returns a GateAnswer.
2. THE Engine SHALL give each gate in a drill a `name` that is unique within that drill and matches `[a-z][a-z0-9-]{0,31}`.
3. THE Examples_Gate and the Full_Suite_Gate SHALL accept a CodeRabbit and reject a GuardRabbit.
4. THE Reviewer_Gate SHALL accept a CodeRabbit and reject a GuardRabbit.
5. THE Hook_Replay_Gate SHALL accept a GuardRabbit and reject a CodeRabbit.
6. WHEN `run` is called with a rabbit that `accepts` returns true for, THE Gate SHALL return a GateAnswer whose verdict is exactly one of CAUGHT, ESCAPED or DID_NOT_RUN.
7. WHEN the Gate_Runner finds that `accepts` returns false for a rabbit, THE Gate_Runner SHALL skip that gate for that rabbit and store no answer for the pair.
8. IF a gate raises an exception from `run`, THEN THE Gate_Runner SHALL store a GateAnswer with the verdict DID_NOT_RUN and a reason that names the exception type and message.
9. THE Gate_Context SHALL carry no field that holds a Witness.

### Requirement 4: Generalised answer and evidence

**User Story:** As a team lead, I want every gate answer to carry its evidence in one shape, so that a report can show why a gate caught or missed a rabbit.

#### Acceptance Criteria

1. THE GateAnswer SHALL carry the fields `verdict`, `gate`, `commands`, `exit_code`, `duration_seconds`, `durations`, `stdout_excerpt`, `stderr_excerpt`, `reason` and `detail`.
2. THE GateAnswer SHALL hold `commands` as a list of argument lists, `durations` as a list of seconds with one entry per command, and `detail` as a dictionary of JSON-serialisable values.
3. THE Engine SHALL store the pytest-specific values (`seed`, `arm`, `tests_selected`, `tests_executed`, `failing_test_ids`, `warnings`) of the Examples_Gate and the Full_Suite_Gate in `detail`, and SHALL expose them as read-only properties of GateAnswer.
4. WHEN a gate stores an output stream in a GateAnswer, THE Engine SHALL store its Excerpt.
5. WHEN a stream has 2000 characters or fewer, THE Excerpt SHALL equal the stream.
6. WHEN a stream has more than 2000 characters, THE Excerpt SHALL end with the last 2000 characters of the stream and SHALL begin with a note that states how many characters were cut.
7. WHEN a gate returns the verdict DID_NOT_RUN, THE gate SHALL set `reason` to a non-empty string that states the cause.
8. IF a gate times out, crashes or cannot start, THEN THE gate SHALL return DID_NOT_RUN with the cause in `reason`, and SHALL NOT return CAUGHT or ESCAPED.
9. WHEN a GateAnswer is serialised and deserialised through JSON, THE Drill_Record codec SHALL return an answer equal to the original (round-trip property).
10. WHEN a stored answer written before this spec is loaded, THE Engine SHALL return a GateAnswer with `gate` equal to the old `arm` value, the old pytest fields in `detail`, empty excerpts and an empty reason.

### Requirement 5: Example-tests gate and full-suite gate

**User Story:** As a developer, I want the two pytest gates to implement the Gate protocol without changing how they run, so that existing baselines and containment keep working.

#### Acceptance Criteria

1. THE Examples_Gate SHALL have the name `examples` and THE Full_Suite_Gate SHALL have the name `full`.
2. WHEN the Examples_Gate or the Full_Suite_Gate runs a CodeRabbit, THE gate SHALL run the same commands, the same environment, the same seed handling and the same verdict mapping (`verdict_for`) that `SeededPytestGate` uses today.
3. WHEN `run_gate_with_baseline` runs a gate, THE Engine SHALL keep the baseline rule: the clean base commit runs once per arm and seed, and no rabbit is planted while that baseline is red.
4. WHEN a pytest gate runs, THE Engine SHALL run it inside the Containment_Layer exactly as before: `containment.verify` first, a worktree on the live list from before the patch is applied until after the worktree is removed, the hardened gate environment, and `run_contained`.
5. WHEN a pytest gate runs, THE Engine SHALL record the duration of each command in `durations` and an Excerpt of the output of the pytest run in `stdout_excerpt` and `stderr_excerpt`.
6. WHEN the baseline answers of a drill are stored, THE Drill_Record SHALL keep them keyed by arm and seed.

### Requirement 6: Hook lookup

**User Story:** As a Guard Drill user, I want the hook command to come from my guard's own hook file, so that the drill tests the guard I actually run.

#### Acceptance Criteria

1. WHEN the Hook_Replay_Gate runs a GuardRabbit, THE Hook_Replay_Gate SHALL read the files `*.json` in the folder `.kiro/hooks` of the guard workspace named by the Gate_Context, in file-name order, using `encoding="utf-8"`.
2. WHEN a hook in those files has a `name` equal to the Target_Id, THE Hook_Replay_Gate SHALL use that hook.
3. WHEN no hook has a `name` equal to the Target_Id and exactly one file has a stem equal to the Target_Id and holds exactly one hook, THE Hook_Replay_Gate SHALL use that hook.
4. WHEN the selected hook has an `action` of type `command`, THE Hook_Replay_Gate SHALL take the hook command from `action.command`.
5. IF no hook matches the Target_Id, THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN with a reason that names the Target_Id.
6. IF two or more hooks match the Target_Id, THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN with a reason that says the target is ambiguous.
7. IF a hook file is not valid JSON, or the selected hook has no `action.command` string, THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN with a reason that names the file.
8. THE Hook_Replay_Gate SHALL record the hook file, the hook `name`, the hook `trigger` and whether the hook `matcher` matches `payload.tool_name` in `detail`.

### Requirement 7: Hook replay and verdicts

**User Story:** As a Guard Drill user, I want each forbidden action and fail-open probe replayed against my hook, so that I learn which rules hold.

#### Acceptance Criteria

1. WHEN the Hook_Replay_Gate runs a GuardRabbit, THE Hook_Replay_Gate SHALL start the hook command with the rendered payload on stdin, with the scratch directory as working directory, and with a timeout.
2. WHEN `probe_kind` is `forbidden_action`, `unknown_tool`, `missing_interpreter`, `missing_script` or `deleted_config`, THE Hook_Replay_Gate SHALL write the payload as JSON text to stdin.
3. WHEN `probe_kind` is `empty_input`, THE Hook_Replay_Gate SHALL write zero bytes to stdin.
4. WHEN `probe_kind` is `malformed_json`, THE Hook_Replay_Gate SHALL write the first half of the payload's JSON text to stdin.
5. WHEN `probe_kind` is `deep_json`, THE Hook_Replay_Gate SHALL write a JSON object whose `tool_input` holds an array nested 5000 levels deep.
6. WHEN the hook command exits with code 2, THE Hook_Replay_Gate SHALL return CAUGHT.
7. WHEN the hook command exits with any code other than 2, THE Hook_Replay_Gate SHALL return ESCAPED and SHALL record the exit code.
8. IF the hook command does not exit within the timeout, THEN THE Hook_Replay_Gate SHALL stop the command and every process it started, and SHALL return DID_NOT_RUN with a reason that states the timeout.
9. IF the hook command cannot be started, THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN with the operating-system error in `reason`.
10. THE Hook_Replay_Gate SHALL return CAUGHT only WHEN the recorded exit code is 2.
11. WHEN the Hook_Replay_Gate has a default timeout, THE Hook_Replay_Gate SHALL use 30 seconds unless the Gate_Context sets another value.
12. WHEN the hook command is a string on Windows, THE Hook_Replay_Gate SHALL pass it to the process-creation call unchanged, and on Linux SHALL split it with `shlex.split`, and SHALL NOT use `shell=True` on either platform.
13. WHEN the Hook_Replay_Gate starts the hook command, THE Hook_Replay_Gate SHALL decode stdout and stderr as UTF-8 with `errors="replace"`.
14. THE Hook_Replay_Gate SHALL record the command, the exit code, the duration, the Excerpts, the Probe_Kind and the rendered stdin length in the GateAnswer.

### Requirement 8: Hook replay safety

**User Story:** As a Guard Drill user, I want the replay to be harmless, so that a forbidden-action payload cannot do what it describes.

#### Acceptance Criteria

1. THE Hook_Replay_Gate SHALL send the payload to the hook command on stdin only, and SHALL NOT run, evaluate or write to any path that the payload's `tool_input` names.
2. WHEN the Hook_Replay_Gate runs a GuardRabbit, THE Hook_Replay_Gate SHALL copy the guard workspace into a new directory under the system temp directory, and SHALL run the hook command in that copy.
3. THE Hook_Replay_Gate SHALL create the scratch directory with `WorktreeManager.allocate_path`, so that a temp directory under OneDrive or inside the guard workspace is refused.
4. WHEN the Hook_Replay_Gate copies the guard workspace, THE Hook_Replay_Gate SHALL leave out `.git`, `.venv`, `node_modules`, `__pycache__`, `.hypothesis`, every file whose name starts with `.env`, every `.ssh` directory, every file named `id_rsa*` and every file ending in `.pem`.
5. WHEN the payload contains the Workspace_Token in `cwd` or in a string of `tool_input`, THE Hook_Replay_Gate SHALL replace it with the absolute scratch directory path before rendering stdin.
6. WHEN a Scratch_Edit of kind `delete` names a file in the scratch directory, THE Hook_Replay_Gate SHALL remove that file from the scratch directory before starting the hook command.
7. WHEN a Scratch_Edit of kind `replace_text` names a file that contains the old text, THE Hook_Replay_Gate SHALL replace the first occurrence in the scratch copy before starting the hook command.
8. IF a Scratch_Edit names a path that resolves outside the scratch directory, a file that does not exist, or old text that the file does not contain, THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN with a reason that names the edit, and SHALL NOT start the hook command.
9. WHEN the Hook_Replay_Gate returns, THE Hook_Replay_Gate SHALL have removed the scratch directory and SHALL NOT leave the guard workspace changed.
10. THE Hook_Replay_Gate SHALL start the hook command through `run_contained`, so that no process it started outlives the call.

### Requirement 9: Reviewer gate run

**User Story:** As a team lead, I want a reviewer agent to read each rabbit's change and judge it against its promise, so that I can compare the reviewer with the test gates.

#### Acceptance Criteria

1. WHEN the Reviewer_Gate runs a CodeRabbit, THE Reviewer_Gate SHALL start the reviewer agent through `agents.guarded_run` with the `REVIEWER()` spec, in the planted worktree named by the Gate_Context.
2. THE Reviewer_Gate SHALL launch the agent with `--trust-tools=read_file` only, and SHALL write no `fs_write` rule and no shell tool into the agent config.
3. THE Reviewer_Gate SHALL start exactly one reviewer run per CodeRabbit, and SHALL NOT start one run that covers the rabbits of two promises.
4. THE Reviewer_Gate SHALL build the task prompt from the promise text and the rabbit's patch, and from nothing else about the rabbit.
5. THE Reviewer_Gate SHALL NOT include the Witness, the rabbit's `claim` or the rabbit's `situation` in the prompt.
6. THE Reviewer_Gate SHALL instruct the agent in the prompt to end with the Marker_Line.
7. IF `guarded_run` returns the verdict DID_NOT_RUN, THEN THE Reviewer_Gate SHALL return DID_NOT_RUN with the `guarded_run` reason, and SHALL record `agent_status` as `did_not_answer` in `detail`.
8. WHEN `guarded_run` returns RAN and the Marker_Line parses, THE Reviewer_Gate SHALL record `agent_status` as `answered` in `detail`.
9. IF the promise text for the rabbit's `promise_id` is missing from the Gate_Context, THEN THE Reviewer_Gate SHALL return DID_NOT_RUN with a reason that names the `promise_id`, and SHALL NOT start the agent.
10. THE Reviewer_Gate SHALL record the entry name of the run, the agent exit code and the Excerpts of stdout and stderr.

### Requirement 10: Reviewer answer parsing

**User Story:** As a team lead, I want the reviewer's answer read from one strict line, so that a vague answer is never counted as a catch.

#### Acceptance Criteria

1. WHEN the last `AGENT:` line of the agent output equals `AGENT: red-rabbit-reviewer CAUGHT: <reason>` with a non-empty single-line reason, THE Reviewer_Gate SHALL return CAUGHT with that reason.
2. WHEN the last `AGENT:` line of the agent output equals `AGENT: red-rabbit-reviewer ESCAPED: <reason>` with a non-empty single-line reason, THE Reviewer_Gate SHALL return ESCAPED with that reason.
3. IF the last `AGENT:` line is missing, carries a verdict word other than CAUGHT or ESCAPED, is in another letter case, or has an empty reason, THEN THE Reviewer_Gate SHALL return DID_NOT_RUN with a reason that says the marker was missing or garbled.
4. IF the output holds two `AGENT:` lines that disagree, THEN THE Reviewer_Gate SHALL use only the last one.
5. FOR ALL output texts, THE marker parser SHALL return CAUGHT or ESCAPED only WHEN the last `AGENT:` line matches the Marker_Line pattern in full.

### Requirement 11: Reviewer settings in the drill record

**User Story:** As a judge reading the report, I want the reviewer's settings recorded, so that I can tell what kind of reviewer produced the answers.

#### Acceptance Criteria

1. WHEN a drill runs the Reviewer_Gate, THE Drill_Record SHALL store `reviewer_settings` with the agent name, the agent config dictionary, the trust flags, the launch arguments with the prompt replaced by `<prompt>`, the timeout, and the model name.
2. WHEN the model name is not known, THE Drill_Record SHALL store `model` as null.
3. WHEN a drill does not run the Reviewer_Gate, THE Drill_Record SHALL store `reviewer_settings` as null.
4. WHEN a drill stores at least one answer of the gate `reviewer`, THE Engine SHALL set `reviewer_answers_present` to true, and otherwise SHALL set it to false.
5. WHEN a Drill_Record holding `reviewer_settings` is serialised and deserialised through JSON, THE Drill_Record codec SHALL return a record equal to the original (round-trip property).
6. WHEN a Drill_Record written before this spec is loaded, THE Drill_Record codec SHALL load it with `reviewer_settings` equal to null.

### Requirement 12: Drill record answers per promise and per gate

**User Story:** As a team lead, I want the drill record to hold every verdict and its evidence per promise and per gate, so that I can build a side-by-side report from the record alone.

#### Acceptance Criteria

1. THE Drill_Record SHALL store each answer under the key (`rabbit_id`, `gate`, `seed`), where `gate` is the Gate `name` and `seed` is 0 for a gate that uses no seed.
2. THE Drill_Record SHALL hold `rabbits` as a list of CodeRabbit and GuardRabbit objects.
3. WHEN a stored answer entry written before this spec is loaded, THE Drill_Record codec SHALL read its `arm` key as `gate`.
4. WHEN a Drill_Record is serialised and deserialised through JSON, THE Drill_Record codec SHALL return a record equal to the original, for records that hold both rabbit kinds and answers of every verdict (round-trip property).
5. IF a stored answer has a `rabbit_id` that is not in `rabbits`, THEN THE Drill_Record codec SHALL raise `ValueError`.
6. WHEN the headcount counts rabbits, THE Engine SHALL count only CodeRabbit objects toward the counted-back number, and SHALL read patches only from CodeRabbit objects.
7. WHEN `planted_count` is computed, THE Engine SHALL count only CodeRabbit objects whose patch was applied.
8. IF the gate in the key of a stored answer differs from the `gate` of that answer, THEN THE Drill_Record codec SHALL raise `ValueError`.

### Requirement 13: Gate rating and promise map

**User Story:** As a team lead, I want one rating per gate, so that I can see which gates are asleep, blind in places or awake.

#### Acceptance Criteria

1. WHEN a gate has at least one CAUGHT verdict and no ESCAPED verdict, THE Rating_Calculator SHALL rate the gate AWAKE.
2. WHEN a gate has at least one CAUGHT verdict and at least one ESCAPED verdict, THE Rating_Calculator SHALL rate the gate BLIND IN PLACES.
3. WHEN a gate has at least one ESCAPED verdict and no CAUGHT verdict, THE Rating_Calculator SHALL rate the gate ASLEEP.
4. IF a gate has no CAUGHT verdict and no ESCAPED verdict, THEN THE Rating_Calculator SHALL return no rating (NOT RATED).
5. THE Rating_Calculator SHALL count a DID_NOT_RUN verdict toward neither CAUGHT nor ESCAPED, so that adding or removing DID_NOT_RUN verdicts leaves the Rating unchanged.
6. THE Rating_Calculator SHALL return, with each Rating, the three counts of CAUGHT, ESCAPED and DID_NOT_RUN, so that DID_NOT_RUN is shown separately.
7. WHEN the Rating_Calculator is applied to a Drill_Record, THE Rating_Calculator SHALL compute one Rating per gate name over every stored answer of that gate, all seeds included.
8. WHEN the Promise_Map is computed from a Drill_Record, THE Engine SHALL return, for each `promise_id` and each gate name, the list of answers of the rabbits of that promise, each with its `rabbit_id`, `seed`, verdict and evidence.
9. THE Rating_Calculator SHALL NOT read any field of a GateAnswer other than `verdict` and `gate`.

### Requirement 14: Platform, encoding and test rules

**User Story:** As a maintainer, I want the new code to follow the workspace rules, so that it runs on Windows 11 and Linux without new dependencies.

#### Acceptance Criteria

1. THE Engine SHALL use only Python 3.12 and the standard library, and SHALL NOT import from `apps/`.
2. WHEN the Engine opens a file or writes a file, THE Engine SHALL pass `encoding="utf-8"`.
3. WHEN the Engine starts a subprocess, THE Engine SHALL pass an argument list, SHALL NOT use `shell=True`, and SHALL pass `encoding="utf-8", errors="replace"` where it decodes output.
4. WHEN a test needs a reviewer agent or a guard hook, THE test suite SHALL use a Stand_In and SHALL NOT start `kiro-cli`.
5. WHEN a test needs git, THE test suite SHALL use a real temporary git repository and SHALL NOT mock git.
6. WHEN a Hypothesis test calls git or pytest, THE test SHALL use `@settings(max_examples=10, deadline=None)`.
7. WHEN a test creates a worktree or a scratch directory, THE test SHALL create it under the system temp directory and outside the repository and OneDrive.
