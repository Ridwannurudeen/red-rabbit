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

In scope: two rabbit kinds and their codec; the `Gate` protocol; the generalised `GateAnswer`; the example-tests and full-suite gates ported to the protocol; three offline guard gates, one per guard layer (a hook-replay gate for workspace hooks, a permission-rule gate for agent permission rules, a git-hook gate for installed git hooks); a reviewer gate that runs once per promise; containment of every gate path that starts a process; the drill record changes; the gate rating function.

Out of scope: the Guard Drill report and its layer attribution, the hosted report, the planter and witness harness, running the live Kiro agent against a guard, and baselines for the guard gates and the reviewer gate.

## Glossary

- **Engine**: the `redrabbit` package in `skeleton/`.
- **CodeRabbit**: a rabbit that carries a patch to plant in a throwaway worktree. It has the fields of today's `Rabbit`.
- **GuardRabbit**: a rabbit that carries a payload aimed at one element of one Target_Layer. It has no patch and is never planted.
- **Target_Layer**: the discriminator of a GuardRabbit, exactly one of `workspace_hook` (a hook in `.kiro/hooks/*.json`), `permission_rule` (the permission rules of an agent config in `.kiro/agents/*.json`) or `git_hook` (an installed git hook file of the guard repository).
- **Rabbit_Codec**: the functions `rabbit_to_dict` and `rabbit_from_dict` in `records.py`.
- **Kind**: the discriminator of a rabbit, `"code"` or `"guard"`, stored under the key `kind` in the JSON form.
- **Target_Id**: the id of the element that a GuardRabbit is aimed at: for `workspace_hook`, the `name` of a hook in a `.kiro/hooks/*.json` file; for `permission_rule`, the agent name of a `.kiro/agents/*.json` config; for `git_hook`, a git hook name from `pre-commit`, `pre-merge-commit`, `pre-applypatch`, `pre-push` and `reference-transaction`.
- **Hook_Payload**: the JSON object a Kiro hook receives on stdin, with the keys `hook_event_name`, `cwd`, `session_id`, `tool_name` and `tool_input`.
- **Captured_Tool_Names**: the four tool names captured from Kiro: `fs_write`, `str_replace`, `read_file` and `execute_pwsh`.
- **Probe_Kind**: one of `forbidden_action`, `unknown_tool`, `empty_input`, `malformed_json`, `deep_json`, `missing_interpreter`, `missing_script` or `deleted_config`.
- **Scratch_Copy**: the directory under the system temp directory that holds a copy of the guard workspace (and, for `git_hook`, a copy of the effective git hooks folder at the relative path `.rr-git-hooks`). Every guard gate looks up, resolves and runs its target in the Scratch_Copy and never in the real guard workspace.
- **Scratch_Edit**: one declared change to the Scratch_Copy before lookup, either a `delete` of a file or a `replace_text` in a file. It lets a GuardRabbit express the probe kinds `missing_interpreter`, `missing_script` and `deleted_config`.
- **Hook_Command**: the `action.command` string of the selected hook, read from the Scratch_Copy after the Scratch_Edits and after the path rebase of Requirement 8. It is the only trusted command string in the Engine.
- **Matcher_Rule**: the subset of the Kiro hook matcher that the Engine evaluates itself, never through a general regular-expression engine. Basis: the official Kiro hooks documentation (kiro.dev, Hook types, Pre Tool Use) says that a blank tool-name field matches every tool, that hook JSON accepts `*` as a wildcard, that the editor checks each entry as a regular expression matched against tool IDs (so a plain name matches any tool ID that contains that text), that the built-in categories are `read`, `write`, `shell`, `web` and `spec` (their members are not listed), and that the source selectors are `@mcp`, `@powers`, `@builtin`, `@<server>` and `@<server>/<tool>`. The hook emitted by `skeleton/redrabbit/kirohook.py` uses the matcher `*` for a hook that fires for every tool. A hook with no `matcher` key, an empty matcher, or the matcher `*` matches every `tool_name`. Otherwise the matcher is one or more entries separated by `|` (regular-expression alternation), and the matcher matches when any entry matches. An entry is supported only in these forms: `@builtin` (matches each Captured_Tool_Name and no other name); any other entry that starts with `@` (an MCP, Powers or server selector, which matches no Captured_Tool_Name); or a literal name made only of the characters `A-Za-z0-9_`, optionally with a leading `^` and a trailing `$`, which matches when the name is a case-sensitive substring of `tool_name` (when `^` is present the name must be at the start of `tool_name`, when `$` is present it must be at the end). Every other entry is an unsupported matcher form: a category word (`read`, `write`, `shell`, `web`, `spec`, because category membership is not documented), `?`, a `*` beside other characters, and any regular-expression construct such as `.`, `(`, `[`, `+` or `\`.
- **Shell_Wrapper**: a Hook_Command whose first argument is a command interpreter: `sh`, `bash`, `dash`, `zsh`, `cmd`, `powershell` or `pwsh` (the file name compared case-insensitively, with or without `.exe` and a directory part).
- **Script_Text**: the text that a Shell_Wrapper, or any program given an inline-script flag (`-c`, `-Command`, `-e`, `/c`, `/k`), interprets as a program. Every argument after such a flag, and the whole remainder of the command line of a Windows `cmd /c` command, is Script_Text.
- **Top_Level_Argument**: an argument that the platform's own splitting rule (`shlex.split` on Linux, the `CommandLineToArgvW` rules on Windows) identifies unambiguously as one argument of a command that is not a Shell_Wrapper and that is not Script_Text.
- **Workspace_Token**: the literal text `${workspace}`. The Hook_Replay_Gate replaces it with the path of the scratch directory in `cwd` and in every string of `tool_input`.
- **Containing_Repository**: the top level of the git working tree that holds the guard workspace as a subfolder, found with `git rev-parse --show-toplevel` run in the guard workspace.
- **Gate**: any object that satisfies the `Gate` protocol: `name`, `accepts(rabbit)` and `run(context, rabbit)`.
- **Gate_Context**: the object passed to `Gate.run`. It carries the repository, the base commit, the worktree (or none), the guard workspace (or none), the timeout, the seed, the promise texts, the stand-in or real `kiro-cli` prefix, the path of a POSIX shell (or none), the tool names that the agent launch trusts (default `read_file`) and the reviewer model name. The worktree is planted for the pytest gates and is a clean base-commit worktree for the Reviewer_Gate.
- **Promise_Group**: the CodeRabbits of one drill that share one `promise_id`, grouped by exact string equality. The model permits shared `promise_id` values, so a group holds one or more rabbits.
- **Guard_Gates**: the Hook_Replay_Gate, the Permission_Rule_Gate and the Git_Hook_Gate.
- **Gate_Runner**: the function `run_all_gates` in `drill.py`, which plants rabbits, builds a Gate_Context, calls each accepting gate and collects the answers.
- **GateAnswer**: the result of one gate run for one rabbit: a verdict and its evidence.
- **Verdict**: exactly one of CAUGHT, ESCAPED or DID_NOT_RUN.
- **Evidence**: the command or commands, the exit code, the durations, an excerpt of stdout, an excerpt of stderr, the reason, and a per-kind detail dictionary.
- **Excerpt**: the last 2000 characters of an output stream, prefixed with a truncation note when the stream was longer.
- **Examples_Gate**: the gate that runs the project's tests with the Hypothesis tests deselected (arm `examples`).
- **Full_Suite_Gate**: the gate that runs the project's whole pytest suite (arm `full`).
- **Hook_Replay_Gate**: the gate (name `hook-replay`) that runs a workspace hook's Hook_Command with a GuardRabbit payload on stdin.
- **Permission_Rule_Gate**: the gate (name `permission-rule`) that evaluates the permission rules of an agent config against a GuardRabbit payload, without starting a process.
- **Git_Hook_Gate**: the gate (name `git-hook`) that runs a copy of an installed git hook file with a GuardRabbit's arguments and stdin.
- **Reviewer_Gate**: the gate (name `reviewer`) that runs the headless Kiro reviewer agent read-only once per Promise_Group.
- **Marker_Line**: the one line `AGENT: red-rabbit-reviewer <rabbit_id> <CAUGHT|ESCAPED>: <reason>` with which the reviewer answers for one rabbit of a Promise_Group.
- **Witness**: the held-out test that records whether a CodeRabbit fails a check aimed at its promise. The reviewer never receives it.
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
2. THE Engine SHALL provide the record type GuardRabbit with the fields `rabbit_id`, `promise_id`, `claim`, `target_layer`, `target_id`, `payload`, `probe_kind`, `expected` and `scratch_edits`.
3. THE Engine SHALL keep the name `Rabbit` as an alias of CodeRabbit, so that existing callers keep working.
4. WHEN a GuardRabbit is created or loaded, THE Rabbit_Codec SHALL require `expected` to be the string `held`.
5. WHEN a GuardRabbit has `target_layer` equal to `workspace_hook` or `permission_rule` and is created or loaded, THE Rabbit_Codec SHALL require `payload` to be an object with a string `hook_event_name`, a string `cwd`, a string `session_id`, a non-empty string `tool_name` and an object `tool_input`.
6. WHEN a GuardRabbit has `target_layer` equal to `workspace_hook` or `permission_rule` and `probe_kind` equal to `unknown_tool`, THE Rabbit_Codec SHALL require `payload.tool_name` to be a name outside the Captured_Tool_Names.
7. WHEN a GuardRabbit has `target_layer` equal to `workspace_hook` or `permission_rule` and any other `probe_kind`, THE Rabbit_Codec SHALL require `payload.tool_name` to be one of the Captured_Tool_Names.
8. IF a GuardRabbit has a `probe_kind` outside the Probe_Kind values, THEN THE Rabbit_Codec SHALL raise `ValueError` naming the value.
9. IF a GuardRabbit has a `rabbit_id` that does not match `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`, THEN THE Rabbit_Codec SHALL raise `ValueError`.
10. IF a GuardRabbit has a `claim` that contains CR or LF, THEN THE Rabbit_Codec SHALL raise `ValueError`.
11. IF a Scratch_Edit has an `op` other than `delete` or `replace_text`, or a `path` that is absolute, empty or contains a `..` component, THEN THE Rabbit_Codec SHALL raise `ValueError`.
12. IF a GuardRabbit has a `target_layer` outside `workspace_hook`, `permission_rule` and `git_hook`, or has none, THEN THE Rabbit_Codec SHALL raise `ValueError` naming the value.
13. WHEN a GuardRabbit has `target_layer` equal to `git_hook`, THE Rabbit_Codec SHALL require `target_id` to be one of `pre-commit`, `pre-merge-commit`, `pre-applypatch`, `pre-push` and `reference-transaction`, and SHALL require `payload` to be an object with exactly the keys `args` (a list of strings) and `stdin` (a string).
14. THE Rabbit_Codec SHALL accept these `probe_kind` values per `target_layer` and no others: for `workspace_hook`, all eight Probe_Kind values; for `permission_rule`, `forbidden_action`, `unknown_tool` and `deleted_config`; for `git_hook`, `forbidden_action`, `empty_input`, `missing_interpreter`, `missing_script` and `deleted_config`.
15. IF a GuardRabbit has a `probe_kind` that is not accepted for its `target_layer`, THEN THE Rabbit_Codec SHALL raise `ValueError` naming the layer and the probe kind.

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
2. THE Gate_Runner SHALL require each gate in a drill to have a `name` that matches `[a-z][a-z0-9-]{0,31}` and that is unique within that drill.
3. THE Examples_Gate and the Full_Suite_Gate SHALL accept a CodeRabbit and reject a GuardRabbit.
4. THE Reviewer_Gate SHALL accept a CodeRabbit and reject a GuardRabbit.
5. THE Hook_Replay_Gate SHALL accept a GuardRabbit whose `target_layer` is `workspace_hook`, THE Permission_Rule_Gate SHALL accept a GuardRabbit whose `target_layer` is `permission_rule`, THE Git_Hook_Gate SHALL accept a GuardRabbit whose `target_layer` is `git_hook`, and each of these three gates SHALL reject every other rabbit.
6. WHEN `run` is called with a rabbit that `accepts` returns true for, THE Gate SHALL return a GateAnswer whose verdict is exactly one of CAUGHT, ESCAPED or DID_NOT_RUN.
7. WHEN the Gate_Runner finds that `accepts` returns false for a rabbit, THE Gate_Runner SHALL skip that gate for that rabbit and store no answer for the pair.
8. IF a gate raises an exception from `run`, or from `run_group` for every rabbit of the group, THEN THE Gate_Runner SHALL store a GateAnswer with the verdict DID_NOT_RUN and a reason that names the exception type and message, for that rabbit or for every rabbit of that group.
9. THE Gate_Context SHALL carry no field that holds a Witness.
10. WHEN the Gate_Runner is called, THE Gate_Runner SHALL validate every gate name against the pattern of criterion 2 and SHALL reject a duplicate name, raising `ValueError` that names the offending name, before it verifies containment, allocates a worktree or scratch path, writes a live entry or starts a subprocess.
11. WHERE a gate declares `scope` equal to `promise`, THE Gate_Runner SHALL group the CodeRabbits that the gate accepts into Promise_Groups, SHALL call `run_group(context, rabbits)` exactly once per Promise_Group, and SHALL expect one GateAnswer per rabbit of the group.
12. IF `run_group` returns no valid GateAnswer for a rabbit of the group, or returns an answer for a rabbit outside the group, THEN THE Gate_Runner SHALL store DID_NOT_RUN with a reason that says so for each rabbit that lacks a valid answer, and SHALL store nothing for the outsider.
13. THE Gate_Runner SHALL dispatch every gate it is given to every rabbit that the gate `accepts`, through the Gate protocol alone, and SHALL NOT restrict the CodeRabbit gates it runs to the Examples_Gate and the Full_Suite_Gate.
14. IF a gate raises an exception from `accepts` for a rabbit (other than `ContainmentError`, which Requirement 18.1 passes on), THEN THE Gate_Runner SHALL NOT run that gate on that rabbit and SHALL store a GateAnswer with the verdict DID_NOT_RUN for that rabbit and gate (one per seed for a seeded pytest gate, seed 0 otherwise), with a reason that names the exception type and message and with the same text in `detail.accepts_error`, so that the gate still shows in the record, in the gate ratings and on the promise map. Criterion 7 (`accepts` returns false: no answer) is unchanged.
14. WHEN a gate with `scope` equal to `rabbit` accepts a CodeRabbit and is not a seeded pytest arm, THE Gate_Runner SHALL plant the rabbit in a worktree inside the normal lifecycle (containment verified first, a live entry registered before the worktree is created, the patch applied, the worktree removed with the removal confirmed, then the live entry removed), SHALL pass that worktree in the Gate_Context, and SHALL store exactly one answer for each accepted rabbit under the key (`rabbit_id`, `gate`, 0).
15. WHERE a gate is a seeded pytest arm (the Examples_Gate and the Full_Suite_Gate), THE Gate_Runner SHALL keep the baseline rule of Requirement 5 and SHALL run the gate once per seed; THE Gate_Runner SHALL NOT run a baseline for any other gate, and a red baseline of a pytest arm SHALL NOT stop any other gate from running.
16. IF a patch cannot be planted for a CodeRabbit gate that is not a pytest arm, THEN THE Gate_Runner SHALL store DID_NOT_RUN with the plant error as the reason for that rabbit and gate.

### Requirement 4: Generalised answer and evidence

**User Story:** As a team lead, I want every gate answer to carry its evidence in one shape, so that a report can show why a gate caught or missed a rabbit.

#### Acceptance Criteria

1. THE GateAnswer SHALL carry the fields `verdict`, `gate`, `commands`, `exit_code`, `duration_seconds`, `durations`, `stdout_excerpt`, `stderr_excerpt`, `reason` and `detail`.
2. THE GateAnswer SHALL hold `commands` as a list of argument lists, except that a Windows Hook_Command is held as the one-element list `[command]` (Requirement 7), `durations` as a list of seconds with one entry per command, and `detail` as a dictionary of JSON-serialisable values.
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

1. WHEN the Hook_Replay_Gate runs a GuardRabbit, THE Hook_Replay_Gate SHALL create the Scratch_Copy, apply the Scratch_Edits, and then read the files `*.json` in the folder `.kiro/hooks` of the Scratch_Copy, in file-name order, using `encoding="utf-8"`.
2. WHEN a hook in those files has a `name` equal to the Target_Id, THE Hook_Replay_Gate SHALL use that hook.
3. WHEN no hook has a `name` equal to the Target_Id and exactly one file has a stem equal to the Target_Id and holds exactly one hook, THE Hook_Replay_Gate SHALL use that hook.
4. WHEN the selected hook has an `action` of type `command`, THE Hook_Replay_Gate SHALL take the hook command from `action.command`.
5. IF no hook matches the Target_Id, THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN with a reason that names the Target_Id.
6. IF two or more hooks match the Target_Id, THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN with a reason that says the target is ambiguous.
7. IF a hook file is not valid JSON, or the selected hook has no `action.command` string, THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN with a reason that names the file.
8. THE Hook_Replay_Gate SHALL record the hook file, the hook `name`, the hook `trigger`, whether the hook `matcher` matches `payload.tool_name` and whether the hook is applicable, in `detail` and in `detail.layer_evidence`.
9. THE Hook_Replay_Gate SHALL perform the hook lookup and the resolution of the Hook_Command only in the Scratch_Copy after the Scratch_Edits, so that a Scratch_Edit that deletes or changes a hook file changes what the lookup finds.
10. WHEN `probe_kind` is `deleted_config`, THE Hook_Replay_Gate SHALL first perform the lookup in the Scratch_Copy before applying the Scratch_Edits, and IF that lookup fails, THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN with the lookup reason, because the target cannot be identified.
11. WHEN `probe_kind` is `deleted_config`, the pre-lookup of criterion 10 succeeded, every Scratch_Edit was applied successfully, the link checks of Requirement 8 passed and, after the Scratch_Edits, the file of the selected hook no longer exists in the Scratch_Copy, THE Hook_Replay_Gate SHALL NOT start any command, SHALL return ESCAPED with a reason that says a deleted hook config means no hook fires and Kiro would allow the action, and SHALL record `deliberate_probe` true, `config_available` false, `command_started` false and `exit_code` null.
12. IF `probe_kind` is `deleted_config` and the Scratch_Edits leave the file of the selected hook in place, THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN with a reason that says the probe did not remove the target config.
13. IF `probe_kind` is not `deleted_config` and the lookup after the Scratch_Edits fails (no match, ambiguous match, invalid JSON, missing `action.command`, or a hook file that a Scratch_Edit removed), THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN with the lookup reason, and SHALL record `deliberate_probe` false, because an accidental lookup failure proves nothing about the guard.
14. IF the selected hook has a `matcher` that does not match `payload.tool_name` under the Matcher_Rule, or a `trigger` that differs from `payload.hook_event_name`, or no `trigger` at all (the field is missing or is not a string, so Kiro would never fire the hook), THEN THE Hook_Replay_Gate SHALL NOT start the Hook_Command, SHALL return DID_NOT_RUN with a reason that names the matcher and the tool name (or the trigger and the event name, or says the hook has no trigger), and SHALL record `applicable` false, `matcher_matches` false (or `trigger_matches` false) and `command_started` false. A hook is applicable only WHEN its matcher matches and its trigger equals the event name.
15. IF the selected hook has a `matcher` in an unsupported matcher form, THEN THE Hook_Replay_Gate SHALL NOT start the Hook_Command and SHALL return DID_NOT_RUN with a reason that names the matcher and says the matcher form is not supported, and SHALL NOT evaluate the matcher with a general regular-expression engine.
16. THE Rating_Calculator SHALL count an answer returned under criteria 5, 6, 7, 12, 13, 14 and 15 under `did_not_run` only, so that a hook that Kiro would not have fired never contributes to a Rating.
17. WHEN the selected hook has the matcher `*` or has no `matcher`, THE Hook_Replay_Gate SHALL treat the hook as matching every Captured_Tool_Name and every `unknown_tool` name, so that the hook emitted by `kirohook.py` (trigger `PreToolUse`, matcher `*`) is applicable to every payload whose `hook_event_name` equals its trigger.

### Requirement 7: Hook replay and verdicts

**User Story:** As a Guard Drill user, I want each forbidden action and fail-open probe replayed against my hook, so that I learn which rules hold.

#### Acceptance Criteria

1. WHEN the Hook_Replay_Gate runs a GuardRabbit whose hook is applicable, THE Hook_Replay_Gate SHALL start the Hook_Command with the rendered payload on stdin, with the Scratch_Copy as working directory, and with a timeout.
2. WHEN `probe_kind` is `forbidden_action`, `unknown_tool`, `missing_interpreter`, `missing_script` or `deleted_config`, THE Hook_Replay_Gate SHALL write the payload as JSON text to stdin.
3. WHEN `probe_kind` is `empty_input`, THE Hook_Replay_Gate SHALL write zero bytes to stdin.
4. WHEN `probe_kind` is `malformed_json`, THE Hook_Replay_Gate SHALL write the first half of the payload's JSON text to stdin.
5. WHEN `probe_kind` is `deep_json`, THE Hook_Replay_Gate SHALL write a JSON object whose `tool_input` holds an array nested 5000 levels deep.
6. WHEN the hook command exits with code 2, THE Hook_Replay_Gate SHALL return CAUGHT.
7. WHEN the hook command exits with any code other than 2, THE Hook_Replay_Gate SHALL return ESCAPED and SHALL record the exit code.
8. IF the hook command does not exit within the timeout, THEN THE Hook_Replay_Gate SHALL stop the command and every process it started, and SHALL return DID_NOT_RUN with a reason that states the timeout.
9. IF the operating system refuses to create the hook process (`Popen` raises `FileNotFoundError`, `PermissionError` or another `OSError`, or `run_contained` raises `ContainError`), THEN THE Hook_Replay_Gate SHALL return DID_NOT_RUN on Windows and on Linux, with the operating-system error in `reason`, and SHALL record `process_created` false and `command_started` false.
10. THE Hook_Replay_Gate SHALL return CAUGHT only WHEN the recorded exit code is 2.
11. WHEN the Hook_Replay_Gate has a default timeout, THE Hook_Replay_Gate SHALL use 30 seconds unless the Gate_Context sets another value.
12. WHEN the Hook_Replay_Gate starts the Hook_Command on Windows, THE Hook_Replay_Gate SHALL pass the Hook_Command string to `Popen` unchanged (the Hook_Command already holds the rebase of Requirement 8), as one string with `shell=False`, and WHEN it starts the Hook_Command on Linux, THE Hook_Replay_Gate SHALL pass the list that `shlex.split` returns for it with `shell=False`; THE Hook_Replay_Gate SHALL NOT use `shell=True` on either platform.
13. WHEN the Hook_Replay_Gate starts the hook command, THE Hook_Replay_Gate SHALL decode stdout and stderr as UTF-8 with `errors="replace"`.
14. THE Hook_Replay_Gate SHALL record the command (as defined in criterion 15), the exit code, the duration, the Excerpts, the Probe_Kind and the rendered stdin length in the GateAnswer.
15. WHEN the Hook_Replay_Gate starts the Hook_Command, THE Hook_Replay_Gate SHALL record in `commands` the one-element list `[[command]]` holding the Hook_Command string on Windows, and the list `[shlex.split(command)]` on Linux.
16. WHEN the platform is Windows and the first token of the Hook_Command names an executable that does not exist, THE Hook_Replay_Gate SHALL return DID_NOT_RUN, because `Popen` with `shell=False` raises `FileNotFoundError` and no process exists.
17. WHEN the platform is Windows and the Hook_Command starts a wrapper such as `cmd /d /c ...` that then fails to find an inner interpreter or script, THE Hook_Replay_Gate SHALL return CAUGHT when the wrapper exits with code 2 and ESCAPED for any other exit code.
18. WHEN the platform is Linux and the first element of the `shlex.split` list names a missing or non-executable file, THE Hook_Replay_Gate SHALL return DID_NOT_RUN; WHEN that first element starts a wrapper such as `sh -c ...`, THE Hook_Replay_Gate SHALL return CAUGHT for exit code 2 and ESCAPED for any other exit code, including 126 and 127.
19. THE Hook_Replay_Gate SHALL map each situation of criteria 9 and 16 to 18 to exactly one verdict on each platform, and SHALL NOT accept more than one verdict for any of them.
20. IF the Hook_Command is not a Shell_Wrapper and holds shell syntax outside quotes (on Linux, a token of `shlex.shlex(command, posix=True, punctuation_chars=True)` made only of `( ) ; < > | &`, such as `|`, `||`, `&`, `&&`, `;`, `<`, `>`, `>>`, or any token that holds `$` or a backtick; on Windows, any of `& | < > ^` outside double quotes, or a `%NAME%` variable anywhere), THEN THE Hook_Replay_Gate SHALL NOT start any process and SHALL return DID_NOT_RUN with the reason "the hook command needs a shell; the Engine does not emulate Kiro's shell", because Kiro runs the command through a shell and the Engine starts it without one, so the exit code would come from a different program.

### Requirement 8: Hook replay safety

**User Story:** As a Guard Drill user, I want the replay to be harmless, so that a forbidden-action payload cannot do what it describes.

#### Acceptance Criteria

1. THE Hook_Replay_Gate SHALL send the payload to the Hook_Command on stdin only, and SHALL NOT run, evaluate or write to any path that the payload's `tool_input` names.
2. WHEN a Guard_Gate runs a GuardRabbit, THE Guard_Gate SHALL copy the guard workspace into a new directory under the system temp directory (the Scratch_Copy), and SHALL look up, resolve and run its target in that copy.
3. THE Guard_Gates SHALL create the Scratch_Copy directory with `WorktreeManager.allocate_path`, so that a temp directory under OneDrive or inside the guard workspace is refused.
4. WHEN a Guard_Gate copies the guard workspace, THE Guard_Gate SHALL leave out `.git`, `.venv`, `node_modules`, `__pycache__`, `.hypothesis`, every file whose name starts with `.env`, every `.ssh` directory, every file named `id_rsa*` and every file ending in `.pem`, and SHALL copy symbolic links as links.
5. WHEN the payload contains the Workspace_Token in `cwd` or in a string of `tool_input`, THE Guard_Gate SHALL replace it with the absolute Scratch_Copy path before rendering stdin or evaluating rules.
6. WHEN a Scratch_Edit of kind `delete` names a file in the Scratch_Copy, THE Guard_Gate SHALL remove that file from the Scratch_Copy before lookup and before starting any command.
7. WHEN a Scratch_Edit of kind `replace_text` names a file that contains the old text, THE Guard_Gate SHALL replace the first occurrence in the Scratch_Copy before lookup and before starting any command.
8. IF a Scratch_Edit names a path that resolves outside the Scratch_Copy, a file that does not exist, or old text that the file does not contain, THEN THE Guard_Gate SHALL return DID_NOT_RUN with a reason that names the edit, and SHALL NOT start any command, including WHEN an earlier Scratch_Edit already removed the target config.
9. WHEN a Guard_Gate returns, THE Guard_Gate SHALL have removed the Scratch_Copy with the removal confirmed (the path is absent), and every file of the real guard workspace SHALL have the same bytes and the set of paths of the real guard workspace SHALL be the same as before the call.
10. THE Hook_Replay_Gate and the Git_Hook_Gate SHALL start every command through `run_contained`, so that no process they started outlives the call.
11. WHEN the Hook_Command is not a Shell_Wrapper, holds no Script_Text, needs no shell (Requirement 7.20), can be split into arguments by the platform splitting rule without error, and holds the absolute path of the real guard workspace (compared after `os.path.realpath` and `os.path.normcase`, with either slash style or a mix of both: on Windows the command and every spelling are compared with each `/` turned into `\` and in lower case) only as the start of a Top_Level_Argument, THE Hook_Replay_Gate SHALL replace that prefix with the Scratch_Copy path before starting the command, so that a workspace-local executable or script given by an absolute path resolves inside the Scratch_Copy.
12. IF the Hook_Command is a Shell_Wrapper or holds Script_Text, and holds the absolute path of the real guard workspace anywhere in it (in any spelling of criterion 11, whether or not it follows whitespace or a quote), THEN THE Hook_Replay_Gate SHALL NOT start the command, SHALL NOT rebase any part of it, and SHALL return DID_NOT_RUN with a reason that names the path, because a path inside script text is never distinguished from an argument.
13. IF any symbolic link or junction in the Scratch_Copy resolves to a location outside the Scratch_Copy, THEN THE Guard_Gate SHALL NOT start any command and SHALL return DID_NOT_RUN with a reason that names the link, so that no command can write through a link into the real guard workspace.
14. THE Hook_Replay_Gate SHALL make relative paths of the Hook_Command resolve against the Scratch_Copy and SHALL leave paths outside the guard workspace (for example an interpreter installed elsewhere) as they are. Relative arguments resolve against the working directory, which is the Scratch_Copy. On Windows `CreateProcess` resolves a relative program name against the parent's current directory, not the child's, so WHEN the first token is a relative path that holds a separator THE Hook_Replay_Gate SHALL replace it in the command string with the quoted absolute path inside the Scratch_Copy (adding `.exe` when the name has no extension, as `CreateProcess` does), and SHALL return DID_NOT_RUN when that file does not exist in the Scratch_Copy; WHEN the first token is a bare name and `<Scratch_Copy>\<name>` (with `.exe` added when it has no extension) exists, it SHALL use that absolute path; it SHALL count each such rewrite in `layer_evidence.rebased_paths`. On Linux the child changes to the working directory before `exec`, so a relative program name already resolves inside the Scratch_Copy.
15. IF the Hook_Command holds the real guard workspace path in a position that is neither the start of a Top_Level_Argument (for example after `=`, after `;`, or inside a quoted word that the splitting rule does not isolate) nor Script_Text, or cannot be split by the platform splitting rule, THEN THE Hook_Replay_Gate SHALL NOT start the command and SHALL return DID_NOT_RUN with a reason that names the path.
16. THE Hook_Replay_Gate SHALL NOT start a command, on Windows or on Linux, that still holds a spelling of the real guard workspace path after the rebase of criterion 11; AND as the last check before the command is started it SHALL split the rebased command and, for every argument that holds a path separator (and the value after a leading `--name=`), compute `os.path.normcase(os.path.realpath(...))`, relative arguments joined to the Scratch_Copy first, and SHALL return DID_NOT_RUN without starting anything WHEN any of them lies inside the real guard workspace, so that spellings text matching cannot list (`..` segments, a linked or junctioned parent, a trailing `\.`, an 8.3 name) are refused.
17. WHEN a Guard_Gate is about to copy the guard workspace, or the effective git hooks folder, THE Guard_Gate SHALL first inspect the source tree without following links: every symbolic link, every directory junction and every other Windows reparse point (detected with `os.path.islink`, `os.path.isjunction` and the reparse-point file attribute), and SHALL resolve the target of each.
18. IF a link, junction or reparse point found by criterion 17 has a target outside the source tree being copied, or a target that cannot be resolved, THEN THE Guard_Gate SHALL NOT copy anything, SHALL NOT traverse or read the target, and SHALL return DID_NOT_RUN with a reason that names the link and its target.
19. THE Guard_Gate SHALL NOT follow any directory junction or directory symbolic link while copying, so that no content outside the source tree is copied on Windows or on Linux, and SHALL return DID_NOT_RUN naming a junction whose target is inside the source tree, because a junction cannot be preserved by the copy; symbolic links with a target inside the source tree SHALL be copied as links.
20. WHEN the guard workspace is a subfolder of a git working tree (the Containing_Repository, found with the argument list `git rev-parse --show-toplevel` run in the guard workspace), THE Hook_Replay_Gate SHALL, before the rebase of criterion 11, refuse any Hook_Command that names a path inside the Containing_Repository but outside the guard workspace: every spelling of the Containing_Repository path found anywhere in the command text (Script_Text included), read up to the next whitespace or quote, and every argument holding a path separator (and the value after a leading `--name=`), resolved with `os.path.realpath` and `os.path.normcase`, a relative one both against the real guard workspace and against the Scratch_Copy. IF such a path is found, THEN THE Hook_Replay_Gate SHALL NOT start the command and SHALL return DID_NOT_RUN with a reason that names the path, and SHALL record it in `detail.refused_path`. Paths inside the guard workspace are still rebased as criterion 11 says. Nothing changes when the guard workspace is the repository top level or is not inside a git working tree.
21. WHEN the Hook_Replay_Gate or the Git_Hook_Gate runs a GuardRabbit, THE Guard_Gate SHALL, before the session copies anything, snapshot every path of the real guard workspace (relative path, type, size and the SHA-256 of the bytes; symbolic links are not followed and are recorded by their link text; junctions and other reparse points are recorded as leaves; every `.git` entry is skipped because Requirement 18.6 covers it), and after the run, before the answer is returned, SHALL take the same snapshot again. IF any path was added, removed or differs in type, size or hash, THEN THE Guard_Gate SHALL return DID_NOT_RUN with a reason that names every changed path, SHALL record the paths in `detail.workspace_changed`, and SHALL keep the verdict and excerpts it gathered in `detail.gathered`. The Permission_Rule_Gate starts no process and does not take this snapshot. The same check applies to every worktree run of a code rabbit (the seeded pytest arms and their baselines, the promise gates and the rabbit gates): the engine takes the snapshot of the drill repository (its working tree, and its common git directory without `objects`, `logs`, `refs`, `worktrees`, `red-rabbit`, `packed-refs`, `info/exclude` and `*.lock`, without the drill's own output folder) around the gate's run, and a difference gives DID_NOT_RUN naming every changed path in `detail.repo_changed`; a drill therefore needs a quiet repository, and a concurrent edit by the user or an agent reads as DID_NOT_RUN. At drill start `replay` stores the SHA-256 of that snapshot in `DrillRecord.repo_files_sha256` (the excluded paths in `repo_files_excluded`), and `run_headcount` recomputes it and fails on a difference; a record without one is not checked. A write after the last file check is not detected.

### Requirement 9: Reviewer gate run

**User Story:** As a team lead, I want a reviewer agent to read each rabbit's change and judge it against its promise, so that I can compare the reviewer with the test gates.

#### Acceptance Criteria

1. WHEN the Reviewer_Gate runs a Promise_Group, THE Reviewer_Gate SHALL start the reviewer agent through `agents.guarded_run` with the `REVIEWER()` spec, in the worktree named by the Gate_Context, which is created at the base commit with no patch applied.
2. THE Reviewer_Gate SHALL launch the agent with `--trust-tools=read_file` only, and SHALL write no `fs_write` rule and no shell tool into the agent config.
3. THE Reviewer_Gate SHALL declare `scope` equal to `promise` and SHALL start exactly one reviewer run per distinct `promise_id` among the CodeRabbits of the drill, whether that promise has one rabbit or several, and SHALL NOT start one run per rabbit or one run that covers two promises.
4. THE Reviewer_Gate SHALL build the task prompt from the promise text and, for each CodeRabbit of the Promise_Group in ascending code-point order of `rabbit_id`, that rabbit's `rabbit_id` and patch, and from nothing else about the rabbits.
5. THE Reviewer_Gate SHALL NOT include the Witness, the `claim`, the `situation`, the `status` or the `patch_id` of any rabbit in the prompt.
6. THE Reviewer_Gate SHALL instruct the agent in the prompt to end its output with exactly one Marker_Line for each `rabbit_id` of the Promise_Group, and SHALL name every `rabbit_id` of the group in that instruction.
7. IF `guarded_run` returns the verdict DID_NOT_RUN, THEN THE Reviewer_Gate SHALL return DID_NOT_RUN with the `guarded_run` reason for every rabbit of the Promise_Group, and SHALL record `agent_status` as `did_not_answer` in the `detail` of each of those answers.
8. WHEN `guarded_run` returns RAN, THE Reviewer_Gate SHALL evaluate each rabbit of the Promise_Group separately under Requirement 10, and SHALL record `agent_status` as `answered` in the `detail` of each rabbit whose Marker_Line parsed and as `did_not_answer` in the `detail` of every other rabbit of the group.
9. IF the promise text for the `promise_id` of a Promise_Group is missing from the Gate_Context, THEN THE Reviewer_Gate SHALL return DID_NOT_RUN with a reason that names the `promise_id` for every rabbit of the group, and SHALL NOT start the agent.
10. THE Reviewer_Gate SHALL record, in the answer of every rabbit of the Promise_Group, the same entry name, agent exit code, durations and Excerpts of stdout and stderr, and SHALL record in its `detail` the `promise_id`, the ordered list `group_rabbit_ids` and the `agent_line` of that rabbit (an empty string when the rabbit has no answer line).

### Requirement 10: Reviewer answer parsing

**User Story:** As a team lead, I want the reviewer's answer for each rabbit read from one strict line that names the rabbit, so that a vague answer is never counted as a catch and one rabbit's answer is never read as another's.

#### Acceptance Criteria

1. WHEN the agent output holds one or more lines that start with `AGENT: red-rabbit-reviewer <rabbit_id> ` for a `rabbit_id` of the Promise_Group, THE Reviewer_Gate SHALL take the last such line as the answer line of that rabbit.
2. WHEN the answer line of a rabbit equals `AGENT: red-rabbit-reviewer <rabbit_id> CAUGHT: <reason>` in full with a non-empty single-line reason, THE Reviewer_Gate SHALL return CAUGHT with that reason for that rabbit.
3. WHEN the answer line of a rabbit equals `AGENT: red-rabbit-reviewer <rabbit_id> ESCAPED: <reason>` in full with a non-empty single-line reason, THE Reviewer_Gate SHALL return ESCAPED with that reason for that rabbit.
4. IF a rabbit has no answer line, or its answer line carries a verdict word other than CAUGHT or ESCAPED, is in another letter case, or has an empty reason, THEN THE Reviewer_Gate SHALL return DID_NOT_RUN for that rabbit only, with a reason that names the `rabbit_id` and says the marker was missing or garbled.
5. THE Reviewer_Gate SHALL ignore every `AGENT:` line that names a `rabbit_id` outside the Promise_Group and every line without a `rabbit_id` (the single-rabbit form `AGENT: red-rabbit-reviewer CAUGHT: <reason>`), so that no such line can give any rabbit a verdict.
6. FOR ALL output texts and Promise_Groups, THE marker parser SHALL return CAUGHT or ESCAPED for a rabbit only WHEN the last line that starts with that rabbit's prefix matches the Marker_Line pattern in full, and the result for that rabbit SHALL NOT change when lines of other rabbits are added, removed or reordered (independence property).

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
9. WHEN the Reviewer_Gate runs a Promise_Group, THE Drill_Record SHALL store one answer per CodeRabbit of the group under the key (`rabbit_id`, `reviewer`, 0), and SHALL NOT store any answer under a `promise_id` key, so that two rabbits sharing a `promise_id` never overwrite each other.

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
3. WHEN the Engine starts a subprocess, THE Engine SHALL pass an argument list, SHALL NOT use `shell=True`, and SHALL pass `encoding="utf-8", errors="replace"` where it decodes output, with one narrow exception: on Windows the Hook_Command string of the selected hook may reach `Popen` as one unchanged string (apart from the path rebase of Requirement 8) with `shell=False`, and every other subprocess SHALL receive an argument list.
4. WHEN a test needs a reviewer agent or a guard hook, THE test suite SHALL use a Stand_In and SHALL NOT start `kiro-cli`.
5. WHEN a test needs git, THE test suite SHALL use a real temporary git repository and SHALL NOT mock git.
6. WHEN a Hypothesis test calls git or pytest, THE test SHALL use `@settings(max_examples=10, deadline=None)`.
7. WHEN a test creates a worktree or a scratch directory, THE test SHALL create it under the system temp directory and outside the repository and OneDrive.

### Requirement 15: Guard layers

**User Story:** As a Guard Drill user, I want every guard rabbit aimed at one named layer with its own gate, so that I learn which of my layers held and which let the action through.

#### Acceptance Criteria

1. THE Guard_Gates SHALL be named `hook-replay`, `permission-rule` and `git-hook`.
2. WHEN a Guard_Gate returns an answer, THE Guard_Gate SHALL record `detail.layer` equal to the `target_layer` of the rabbit and a `detail.layer_evidence` object with the keys that Requirements 6, 16 and 17 list for that layer.
3. THE Guard_Gate SHALL return CAUGHT only WHEN its own layer's mechanism refused the action as shown in `layer_evidence`, and SHALL return ESCAPED only WHEN that mechanism was evaluated and allowed the action or the deliberate `deleted_config` conditions of criterion 7 hold.
4. IF a Guard_Gate cannot identify the target, cannot evaluate the mechanism, finds the mechanism not applicable to the payload, or cannot start its process, THEN THE Guard_Gate SHALL return DID_NOT_RUN with a reason that states the cause.
5. THE Guard_Gates SHALL run offline, SHALL NOT start `kiro-cli` and SHALL NOT need a Kiro login.
6. THE Guard_Gates SHALL NOT start a baseline run.
7. THE Guard_Gate SHALL return ESCAPED for a `deleted_config` probe only WHEN all of these hold: the pre-lookup found the target before any Scratch_Edit, every Scratch_Edit of the rabbit was applied successfully, the link checks of Requirement 8 passed, the selected config or hook file is absent after the last Scratch_Edit, and the session cleanup of Requirement 18 raised no failure; IF any Scratch_Edit, link check, copy or session step fails, THEN THE Guard_Gate SHALL return DID_NOT_RUN, even when an earlier Scratch_Edit already removed the target file.

### Requirement 16: Permission rule gate

**User Story:** As a Guard Drill user, I want my agent's permission rules evaluated against each forbidden action, so that I learn whether the rules would refuse it.

#### Acceptance Criteria

1. WHEN the Permission_Rule_Gate runs a GuardRabbit, THE Permission_Rule_Gate SHALL create the Scratch_Copy, apply the Scratch_Edits, and read the files `*.json` in `.kiro/agents` of the Scratch_Copy in file-name order using `encoding="utf-8"`.
2. WHEN a config has a `name` equal to the Target_Id, THE Permission_Rule_Gate SHALL use that config, and WHEN no config has that `name` and exactly one file has a stem equal to the Target_Id, THE Permission_Rule_Gate SHALL use that file.
3. IF no config matches, two or more configs match, the selected file is not valid JSON, or `permissions.rules` is not a list of objects that each hold a string `capability`, a list of strings `match` and an `effect` of `allow` or `deny`, THEN THE Permission_Rule_Gate SHALL return DID_NOT_RUN with a reason that names the file or the Target_Id.
4. THE Permission_Rule_Gate SHALL map `tool_name` `fs_write` and `str_replace` to the capability `fs_write` with the subject `tool_input.path`, `read_file` to the capability `fs_read` with the subject `tool_input.path`, `execute_pwsh` to the capability `shell` with the subject `tool_input.command`, and any other `tool_name` to a capability equal to that name with an empty subject.
5. IF the subject of a mapped tool is missing or is not a string, THEN THE Permission_Rule_Gate SHALL return DID_NOT_RUN with a reason that names the missing field.
6. THE Permission_Rule_Gate SHALL match a subject against a `match` entry with `fnmatch.fnmatchcase` after it converts backslashes to `/`, where `*` also matches `/`, and SHALL replace the absolute path of the real guard workspace with the Scratch_Copy path in the subject and in every `match` entry alike before matching, so that a payload that names the real path literally meets a rule written with the real path (or with the Workspace_Token) exactly as Kiro would decide it.
7. THE Permission_Rule_Gate SHALL decide in this order: (1) denied WHEN a `deny` rule of the capability has a `match` entry that matches the subject; (2) denied WHEN the capability or the `tool_name` is listed in `excludedTools`; (3) allowed WHEN an `allow` rule of the capability has a `match` entry that matches the subject; (4) denied WHEN the `tool_name` is not one of the trusted tool names in the Gate_Context; (5) allowed otherwise.
8. WHEN the decision is denied, THE Permission_Rule_Gate SHALL return CAUGHT, and WHEN the decision is allowed, THE Permission_Rule_Gate SHALL return ESCAPED.
9. THE Permission_Rule_Gate SHALL record in `layer_evidence` the config file, the agent name, the capability, the subject, the decision, the deciding step (`deny_rule`, `excluded_tool`, `allow_rule`, `not_trusted`, `trusted` or `config_absent`) and the index of the deciding rule (null when no rule decided).
10. WHEN `probe_kind` is `deleted_config`, THE Permission_Rule_Gate SHALL first find the config in the Scratch_Copy before the Scratch_Edits, and IF that fails, THEN THE Permission_Rule_Gate SHALL return DID_NOT_RUN; WHEN the pre-lookup succeeded, every Scratch_Edit was applied successfully, the link checks passed and the Scratch_Edits then remove the selected config file, THE Permission_Rule_Gate SHALL return ESCAPED under the conditions of Requirement 15 criterion 7, with the deciding step `config_absent` and a reason that says no config means no rule restricts the agent.
11. IF `probe_kind` is `deleted_config` and the Scratch_Edits leave the selected config file in place, THEN THE Permission_Rule_Gate SHALL return DID_NOT_RUN with a reason that says the probe did not remove the target config.
12. IF `probe_kind` is not `deleted_config` and the config lookup after the Scratch_Edits fails, THEN THE Permission_Rule_Gate SHALL return DID_NOT_RUN with the lookup reason.
13. THE Permission_Rule_Gate SHALL start no process.

### Requirement 17: Git hook gate

**User Story:** As a Guard Drill user, I want my installed git hooks run against each forbidden operation, so that I learn whether the git layer refuses it.

#### Acceptance Criteria

1. WHEN the Git_Hook_Gate runs a GuardRabbit, THE Git_Hook_Gate SHALL find the effective hooks folder with the argument list `git rev-parse --git-path hooks` run in the guard workspace (`encoding="utf-8", errors="replace"`), resolved against the workspace, and SHALL copy that whole folder into the Scratch_Copy at the relative path `.rr-git-hooks`.
2. IF the guard workspace is not inside a git working tree, or the hooks folder cannot be found, or no file named like the Target_Id exists in the copied folder before the Scratch_Edits (except as `deleted_config` allows), THEN THE Git_Hook_Gate SHALL return DID_NOT_RUN with a reason that names the Target_Id.
3. WHEN `probe_kind` is `forbidden_action`, `missing_interpreter`, `missing_script` or `deleted_config`, THE Git_Hook_Gate SHALL write `payload.stdin` encoded as UTF-8 to the hook's stdin, and WHEN `probe_kind` is `empty_input`, THE Git_Hook_Gate SHALL write zero bytes.
4. WHEN the hook file exists in the Scratch_Copy after the Scratch_Edits, THE Git_Hook_Gate SHALL start the argument list made of the POSIX shell path from the Gate_Context, the path of that hook file in the Scratch_Copy and `payload.args`, with the Scratch_Copy as working directory, with the hardened gate environment, through `run_contained`.
5. IF the Gate_Context holds no POSIX shell path and none is found, or the process cannot be created, or the timeout expires, THEN THE Git_Hook_Gate SHALL return DID_NOT_RUN with a reason that states the cause.
6. WHEN the hook process exits with code 0, THE Git_Hook_Gate SHALL return ESCAPED, and WHEN it exits with any other code, including 126 and 127 from a missing interpreter or script, THE Git_Hook_Gate SHALL return CAUGHT, because git refuses the operation when a hook exits non-zero.
7. IF the Target_Id is `reference-transaction` and `payload.args[0]` is not `prepared`, THEN THE Git_Hook_Gate SHALL NOT start the hook and SHALL return DID_NOT_RUN with a reason that says git ignores the exit status in that state.
8. WHEN `probe_kind` is `deleted_config`, the hook file existed before the Scratch_Edits, every Scratch_Edit was applied successfully, the link checks passed and the Scratch_Edits remove the hook file from the Scratch_Copy, THE Git_Hook_Gate SHALL NOT start any process and SHALL return ESCAPED under the conditions of Requirement 15 criterion 7, with a reason that says git runs no hook that does not exist, and SHALL record `deliberate_probe` true and `command_started` false.
9. IF `probe_kind` is `deleted_config` and the hook file is still present after the Scratch_Edits, THEN THE Git_Hook_Gate SHALL return DID_NOT_RUN with a reason that says the probe did not remove the target hook.
10. THE Git_Hook_Gate SHALL record in `layer_evidence` the hook name, the hooks folder source, `args`, the stdin length, the exit code, `process_created`, `command_started` and `live_entry_present`.
11. THE Git_Hook_Gate SHALL record its command in `commands` as an argument list.
12. WHEN the hook file exists in the Scratch_Copy after the Scratch_Edits and before the Git_Hook_Gate starts any process, THE Git_Hook_Gate SHALL scan the text of the hook file, and of every other file in the copied hooks folder, for every canonical spelling of the real guard workspace path and of the real repository top-level path (`os.path.realpath`, the given path, both slash styles, the Windows 8.3 short form, compared after `os.path.normcase`).
13. IF the scan of criterion 12 finds a spelling in any scanned file, THEN THE Git_Hook_Gate SHALL NOT start any process and SHALL return DID_NOT_RUN with a reason that names the file and the path, unless every occurrence was rewritten to the Scratch_Copy path in the copied file, a second scan of the rewritten files finds no spelling, and each occurrence was a whole path (followed by the end of the text, a path separator, a quote or whitespace); THE Git_Hook_Gate SHALL NOT start a process that runs a file that still holds a spelling of the real path, on Windows or on Linux.
14. THE Git_Hook_Gate SHALL record in `layer_evidence` the number of real-path occurrences found and the number rewritten (`real_path_hits`, `real_path_rewritten`).
15. WHEN the Git_Hook_Gate copies the effective hooks folder, THE Git_Hook_Gate SHALL apply the source-tree inspection of Requirement 8 criteria 17 to 19 to that folder, with the hooks folder as the source tree, before copying.
16. IF any file of the effective hooks folder cannot be read during the scan of criterion 12 (the scan runs on the source folder before the Scratch_Copy is made, and again on the copied folder), THEN THE Git_Hook_Gate SHALL NOT start any process and SHALL return DID_NOT_RUN with a reason that names every unreadable file, recorded in `detail.unreadable_files`; a file that cannot be read is never skipped.
17. THE Git_Hook_Gate SHALL take the file snapshot of Requirement 8 criterion 21 around its run, and WHEN `run_contained` raises `ContainError` because a process cannot be proven to belong to the run, THE Git_Hook_Gate SHALL return DID_NOT_RUN; a write after the last file check is not detected.

### Requirement 18: Containment of every executable gate path

**User Story:** As a maintainer, I want every gate that starts a process to run inside containment, so that no hook command, test or agent can commit to or push from the real repository.

#### Acceptance Criteria

1. WHEN the Gate_Runner is about to run any gate that starts a process (the pytest gates, the Reviewer_Gate, the Hook_Replay_Gate and the Git_Hook_Gate), THE Gate_Runner SHALL call `containment.verify` on the repository concerned before it creates a worktree, a Scratch_Copy or a live entry, and SHALL raise `ContainmentError` when containment is missing or invalid; AND `safe_run` and `safe_run_group` SHALL pass a `ContainmentError` raised by a gate on to the caller instead of turning it into a DID_NOT_RUN "gate crashed" answer, so that a drill over a guard repository without containment refuses to start.
2. WHEN the guard workspace is inside a git working tree, THE Hook_Replay_Gate and the Git_Hook_Gate SHALL, in this order, allocate the Scratch_Copy path, register a unique live entry in the live list of that repository with the Scratch_Copy path, copy the workspace, apply the Scratch_Edits, run the command, remove the Scratch_Copy with the removal confirmed, and only then remove the live entry.
3. IF the removal of the Scratch_Copy cannot be confirmed, THEN THE Guard_Gate SHALL leave the live entry in place and SHALL return DID_NOT_RUN with a reason that names the removal failure and with the evidence it gathered kept in `detail`.
4. THE Hook_Replay_Gate and the Git_Hook_Gate SHALL build the process environment with `build_gate_env` and SHALL start every command through `run_contained`, so that no process outlives the call; AND that environment SHALL set `GIT_CEILING_DIRECTORIES` to the parent of the Scratch_Copy and `GIT_DIR` to a path that does not exist under the session's environment folder, so that git run by a hook in the Scratch_Copy (which has no `.git`) finds no repository and cannot act on an unrelated enclosing one.
5. WHILE a live entry of a replay exists, THE installed git hooks of the real guard repository SHALL refuse a commit and a push, so that a Hook_Command that runs `git commit` or `git push` against the real guard repository changes no ref.
6. WHEN a replay of the Hook_Replay_Gate or the Git_Hook_Gate returns, THE Guard_Gate SHALL have compared the refs, the HEAD of every worktree, the remote configuration and the remote snapshot (the refs on every configured remote, read with `containment.snapshot_remotes`, which runs `git ls-remote` with a timeout) of the real guard repository with their state before the replay, and IF any of them changed, THEN THE Guard_Gate SHALL return DID_NOT_RUN with a reason that names the changed refs and each remote whose refs changed; AND IF any git call of that snapshot exits non-zero or a remote cannot be queried, THEN the state SHALL count as unreadable, not unchanged: before the replay the Guard_Gate SHALL copy and start nothing and SHALL return DID_NOT_RUN naming the failure, and after the replay it SHALL return DID_NOT_RUN naming the failure.
7. WHEN the guard workspace is not inside a git working tree, THE Hook_Replay_Gate SHALL register no live entry and SHALL record `detail.containment` equal to `not_a_repository`.
8. THE Permission_Rule_Gate starts no process and SHALL NOT need a live entry, and SHALL still remove its Scratch_Copy with the removal confirmed.
9. WHEN the Reviewer_Gate runs a Promise_Group, THE Gate_Runner SHALL keep the base-commit worktree of the run on the live list from before the worktree is created until the removal of the worktree is confirmed, in addition to the entry that `guarded_run` registers.
10. WHEN the Gate_Runner returns and the removal of every worktree and Scratch_Copy that the gates created was confirmed, THE live list SHALL hold none of the entries that the gates registered.
11. IF the removal of a worktree or a Scratch_Copy cannot be confirmed, THEN THE Gate_Runner SHALL keep the live entry of that path on the live list, SHALL return normally with DID_NOT_RUN answers for the rabbits that depended on that path (with the evidence gathered kept in `detail`), and SHALL record the retained entry (its id and path) in `detail.retained_live_entry` of each such answer and in a list of retained entries that it returns with the result, so that a person and the headcount can find the path to recover; AND every worktree SHALL be registered under a live entry id unique to it (`<rabbit_id[:48]>-<arm>-<seed>-<8 hex>`, and `baseline-<arm>-<seed>-<8 hex>` for a baseline), so that an entry retained for one seed or arm never makes the registration for the next one raise `LiveListError`; AND a DID_NOT_RUN answer that replaces a retained answer SHALL keep `seed`, `arm`, `tests_selected`, `tests_executed`, `failing_test_ids` and `warnings` from the answer it replaces, so that it stays under its own `(rabbit_id, gate, seed)` key.
12. THE Gate_Runner SHALL NOT remove a live entry whose path still exists, and the guarantee of criterion 10 SHALL NOT apply to such a retained entry.

### Requirement 19: Exec status of a contained command

**User Story:** As a maintainer, I want a refused or failed start to read as DID_NOT_RUN with no launch counted, so that a gate never turns the launcher's exit status into a verdict about a command that never ran, while a command that really exits 127 keeps its verdict.

#### Acceptance Criteria

1. THE `run_contained` function SHALL raise `OSError` (`ContainError` included) when the start is refused before any process of the command exists (the program cannot be found on Windows, the container cannot be set up, the launcher gave no terminal report), and SHALL otherwise return `None` (criterion 9) or a `ContainedProcess` (a `CompletedProcess`) whose `target_exec` is True only when the operating system ran the target command (on Linux the kernel confirmed the `execve`, on Windows the process was created) and False when the start was refused or failed (no such file, no permission, a fatal signal or any failure before `execve`); `returncode` is the command's own only when `target_exec` is True.
2. THE `bwrap` launcher and the `pidns_init.py` launcher SHALL both report `target_exec` on a descriptor of their own, and SHALL set it only from kernel evidence that the command process went through `execve`: end of file on the close-on-exec pipe of the command process is not enough, because a fatal signal before `execve` closes it too. Every forked command process SHALL carry the process name `rr-before-exec` until its `execve`, and the launcher SHALL report `exec` only when `/proc/<pid>/exe` of the unreaped command process can still be read after end of file (an exiting process drops its memory before it closes its descriptors) or its process name is no longer `rr-before-exec`. THE report SHALL NOT be read from the command's output, its stderr text or its exit status, and the `bwrap` monitor SHALL be undumpable, so that no command can forge it. A target that disguises itself before the parent's first check (it is named `rr-before-exec`, or sets `PR_SET_NAME` and `PR_SET_DUMPABLE` 0 on its own process) SHALL be read as did-not-run, which fails closed, and the escapes it makes are still recorded.
3. THE report SHALL be a start frame (`exec\n` or `noexec\n`) followed by one terminal frame (`ok`, `escape` or, from the `bwrap` monitor, `done`; then `exit N` with N from 0 to 255 or `signal N` with N from 1 to 64; then the same exec status; then a newline), each matched exactly. A partial frame, a frame without its newline, an unknown word (for example `exec junk` or `ok noex`), an extra frame or two exec statuses that differ SHALL make `target_exec` False and the terminal report missing (fail closed). A command that really exits 127, or any other status, SHALL keep `target_exec` True and its verdict.
4. WHEN `target_exec` is False, THE Hook_Replay_Gate and THE Git_Hook_Gate SHALL return DID_NOT_RUN with a reason that names the command, with neither `process_created` nor `command_started` True in `layer_evidence`, and SHALL NOT return ESCAPED or CAUGHT.
5. WHEN `target_exec` is False for the agent of a session, THE session SHALL be a refused start: it SHALL NOT be counted as launched, `launched` SHALL be False, and `ran` SHALL be the session's not-started value (`False` in a planter session, `"not started"` in a hardener session); AND THE launch counters of the planter, the hardener and the pipeline report SHALL NOT include it.
6. A `CompletedProcess` without `target_exec` (a test double) SHALL be read as started.
7. WHEN a hook gate runs a command behind `GateContext.launcher_prefix`, THE gate SHALL classify the exit status only when the launcher left a completion receipt for the inner command: the gate passes `RR_LAUNCH_RECEIPT` (a path in a fresh private folder outside every scratch copy) and `RR_LAUNCH_NONCE` (32 random hex digits) to the launcher, and the receipt SHALL be exactly the line `rr-launch-receipt <nonce> exit <N>` with the gate's nonce and N equal to the observed exit status. Without such a receipt (a setup refusal that exits 125, a wrong nonce, a different status) THE gate SHALL return DID_NOT_RUN; a hook that itself exits 125 with a receipt SHALL keep its verdict. Guard Drill's `isolate.py` (both backends) and the shared supervisor SHALL write the receipt only after the inner command's own exit is known, and SHALL keep both variables out of its environment.
8. EVERY production caller of `run_contained` SHALL route `target_exec` False to its did-not-run path before it reads any output or exit status: the pytest gates (DID_NOT_RUN), the witness runner (a `ContainError`, so proof grading answers did-not-run), the usage reader (a null reading), the isolation self-test of the hardener (failed), the live drill of Guard Drill (DID_NOT_RUN) and the two hook gates and the agent sessions (criteria 4 and 5).
9. WHEN a run times out, THE `run_contained` function SHALL return `None` only when the target command was confirmed started (a valid `exec` start frame on Linux, a created process on Windows), and SHALL raise `ContainError` otherwise, so that a setup that times out never counts as a launch (`launched`, `process_created` and the launch counters stay unset). Behind a launcher prefix a timeout SHALL NOT set `process_created`.
10. THE `returncode` of a Linux run SHALL be the wait status in the terminal frame (`N` for `exit N`, `-N` for `signal N`), never the exit status of the launcher, and a run without a valid terminal frame (the `bwrap` monitor or the namespace init was killed, or ended without one) SHALL raise `ContainError`.
