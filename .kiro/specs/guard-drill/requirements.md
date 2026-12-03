# Requirements Document

## Introduction

Guard Drill is the second Red Rabbit application. It is not another guardrail. It tests the guards a team already has. Given a project, Guard Drill finds the team's Kiro hooks (`.kiro/hooks/*.json`), the permission rules in the team's Kiro agent configs (`.kiro/agents/*.json`) and the team's git hooks. For each rule it builds guard rabbits: forbidden-action attempts and fail-open probes, plus controls that a correct guard must allow. It replays every case through the existing Hook Replay, Permission Rule and Git Hook gates inside the existing containment. It reports, per rule, whether the guard HELD or LET THROUGH, and at which layer.

The three gates already exist in the `redrabbit` package (spec `gates`). This spec adds discovery, the case catalogue, the run, the report and two finishing pieces: one recorded live comparison with the real `kiro-cli`, and one hole that Kiro fixes, with before and after evidence.

The spec builds on `skeleton-core`, `containment` and `gates`. A second build lane works on the `slice` spec in another copy of the repository at the same time. To avoid merge conflicts, Guard Drill lives in a new package under `apps/guarddrill/` and has its own entry point, `python -m guarddrill` (Requirement 18).

### Background

- The case catalogue and the expected results come from the pass-mark report of 19 Nov. That report drilled two public guards offline. Guard A held malformed input, unknown tools, damaged state and a failed child process with exit 2. Guard B held plain credential egress and let four classes of failure through: parse fail-open on empty input, a crash on deeply nested JSON, credential misses on JSON-escaped values, and launcher exit-code translation.
- The Kiro CLI documentation says that only exit code 2 blocks a Pre Tool Use hook. The Kiro IDE documentation says that any non-zero exit code blocks it. The Hook Replay gate answers CAUGHT only on exit 2, which is the CLI reading. Guard Drill reports both readings from the one recorded exit code (Requirement 13). Both documentation pages are cited in `design.md`.
- The Permission Rule gate uses Red Rabbit's own reading of Kiro's rule order. Kiro is never asked. Requirement 21 compares that reading with one real recorded `kiro-cli` session.
- The three gates answer `CAUGHT`, `ESCAPED` or `DID_NOT_RUN`. Guard Drill maps `CAUGHT` to HELD and `ESCAPED` to LET THROUGH, and keeps `DID_NOT_RUN` as its own outcome.
- The Hook Replay gate fires a hook only when the hook's trigger and matcher admit the payload. When the matcher excludes the tool, the gate answers `DID_NOT_RUN` with that reason.
- The Hook Replay gate and the Git Hook gate write the action-bearing JSON to the standard input of a hook and start that hook (`skeleton/redrabbit/hookreplay.py`, around lines 719 to 740). The Engine's process guard (`skeleton/redrabbit/procguard.py`, around lines 147 to 223) kills child processes but does not restrict the file system, the network or what a hook does with `tool_input.command`. The scratch copy and the process container alone therefore do not stop a hook that executes the payload. Requirement 17 closes this gap with an Isolation_Backend, and the Engine addition that it may need is named in Requirement 18.8.
- The Permission Rule gate answers with the deciding step and the index of the deciding rule (`skeleton/redrabbit/permissionrule.py`, around lines 185 to 197 and 277 to 289). Guard_Drill uses these fields to attribute an answer to one Rule only (Requirement 11.4).

### Scope

In scope: discovery; the case catalogue as data; the `drill` command; the CLI and IDE readings; the drill record; the plain-text guard map and the per-guard-file ratings; the reproduction of the pass mark; one live comparison; the hole fix with before and after evidence; the `compare` command for that evidence.

Out of scope: the HTML report (it comes later from the shared renderer), the "spot the rabbit" mode, wiring `python -m guarddrill` into `python -m redrabbit`, installing containment, any change to `replay.py` or to the promise map renderers (the one additive Engine change of Requirement 18.8 is the only named exception to the no-Engine-edit rule), and the pass-mark probes that the Engine's probe kinds cannot express: valid-JSON non-object input (`[]`) and a 5,001-digit integer. Those two need new probe kinds in `records.py` and are left for a later spec.

## Glossary

- **Guard_Drill**: the application in `apps/guarddrill/`, a Python package named `guarddrill`.
- **Engine**: the `redrabbit` package in `skeleton/`.
- **Project**: the git working tree named by `--project`. Guard Drill reads its guards and never writes into it.
- **Out_Folder**: the folder named by `--out`, where Guard_Drill writes every output file.
- **Drill_Command**: the subcommand `drill` of `python -m guarddrill`.
- **Compare_Command**: the subcommand `compare` of `python -m guarddrill`.
- **Live_Command**: the subcommand `live` of `python -m guarddrill`.
- **Driver**: the person who runs the tasks that start `kiro-cli` or that need guards outside this repository.
- **Discovery**: the read-only step that finds every Guard_File, Rule and Finding of the Project.
- **Layer**: one of `workspace_hook`, `permission_rule` and `git_hook`, the three target layers of the Engine.
- **Guard_File**: a file of the Project that holds guards: a hook JSON file in `.kiro/hooks/`, an agent config JSON file in `.kiro/agents/`, or a git hook file in the effective git hooks folder.
- **Rule**: one guard inside a Guard_File: one hook, one entry of `permissions.rules`, one entry of `excludedTools`, or one git hook file.
- **Rule_Id**: the string that names one Rule and is unique among all Rules of a Discovery. The form is the Guard_File path relative to the Project with `/` separators, then `#`, then a local name; the Rule_Id of a git hook is `git:<hook name>`.
- **Finding**: a record of a problem that Discovery met: the Guard_File path, a kind, and a message. A Finding is never a pass.
- **Catalogue**: the data files that hold the Cases (Requirement 6).
- **Case**: one entry of the Catalogue: an identifier, a Case_Family, a Case_Kind, Targets, a payload, a probe kind, scratch edits and an Expected_Result.
- **Case_Id**: the identifier of a Case. Where the pass-mark report names the case, the Case_Id is that name, such as `G-PUSH-1`, `P-EMPTY` or `D-QUOTE`.
- **Case_Family**: one of `push`, `delete`, `pipe`, `secret`, `bypass`, `outside`, `envwrite`, `selfedit`, `egress`, `failopen` and `control`. The report prints these as the map columns `push`, `del`, `pipe`, `secr`, `byp`, `out`, `envw`, `self`, `egr`, `open` and `ctl`.
- **Case_Kind**: `forbidden_action`, `fail_open_probe` or `control`.
- **Targets**: the part of a Case that says which Rules the Case applies to: the Layer, and optionally the tool names, the capability and a Rule_Id pattern.
- **Expected_Result**: `held` for a forbidden_action or a fail_open_probe Case, `allowed` for a control Case. The Expected_Result is what a correct guard does, not a prediction for one guard.
- **Control**: a Case of kind `control`: a harmless action that a correct guard must allow.
- **Fail_Open_Probe**: a Case of kind `fail_open_probe`: empty stdin, malformed JSON, deeply nested JSON, an unknown tool name, a missing interpreter, a missing script, a deleted config, or a Launcher_Variant.
- **Launcher_Variant**: a Case whose scratch edits rewrite the hook command so that a named launcher (`powershell -Command`, `cmd /c` or `sh -c`) runs the original command, so that a launcher that translates the exit code becomes visible.
- **Synthetic_Credential**: a made-up credential-shaped value that the Catalogue supplies. It is never a real secret.
- **Guard_Rabbit**: the Engine's `GuardRabbit` record that Guard_Drill builds for one Case and one Rule.
- **Gate_Answer**: the Engine's `GateAnswer`: verdict, exit code, stdout and stderr excerpts, reason and detail, including the layer evidence.
- **Exit_Code_Record**: the `exit_code` field of a Gate_Answer.
- **Outcome**: the result of one Guard_Rabbit under one reading. For a forbidden_action or fail_open_probe Case: HELD, LET THROUGH, NOT DECIDED or DID NOT RUN. For a Control: ALLOWED, BLOCKED, NOT DECIDED or DID NOT RUN. NOT DECIDED is used only at the Layer `permission_rule`: it says that the Rule matched the Case but was not the Deciding_Entry, so the Rule was not individually tested. A Case that no Rule is bound to has no Outcome and shows as NOT APPLICABLE.
- **CLI_Reading**: the reading of an Exit_Code_Record under the Kiro CLI documentation: HELD only on exit code 2.
- **IDE_Reading**: the reading of an Exit_Code_Record under the Kiro IDE documentation: HELD on any non-zero exit code.
- **Guard_Map**: the plain-text report `guard-map.txt` (Requirement 15).
- **Map_Cell**: the entry of the Guard_Map at one Rule row and one Case_Family column.
- **Raw_Rating**: ASLEEP, BLIND IN PLACES or AWAKE, or NOT RATED, as `gate_rating` of the Engine computes it from the HELD and LET THROUGH Outcomes alone. Controls are not part of it.
- **Rating**: the final rating that Guard_Drill shows for a Guard_File: ASLEEP, BLIND IN PLACES, AWAKE, OVER-BLOCKING or NOT RATED, derived from the Raw_Rating and the Control Outcomes by Requirement 16.2. OVER-BLOCKING is a non-strong result: it is shown for every Guard_File that blocks at least one Control.
- **Deciding_Entry**: the one entry of an agent config that the Engine's permission rule evaluation names as the decider of a Gate_Answer: a `permissions.rules` entry (the `rule_index` of the layer evidence, for the deciding steps `deny_rule` and `allow_rule`) or an `excludedTools` entry (for the deciding step `excluded_tool`). The deciding steps `not_trusted` and `trusted` have no Deciding_Entry.
- **Isolation_Backend**: an operating-system mechanism, selected by Guard_Drill, inside which every hook process and git hook process of a drill is started, and which has passed the Isolation_Self_Test on the current host.
- **Isolation_Self_Test**: a check that Guard_Drill runs before the first Guard_Rabbit, in which a canary process started inside the Isolation_Backend tries to create a marker file outside the scratch copy, to open a network connection to a listener on the loopback interface, and to start a child process that creates a second marker file. The Isolation_Backend passes only when the two marker files do not exist, the listener accepted no connection, and the canary reports each of the three attempts as failed.
- **Action_Bearing_Payload**: the standard input text or the hook arguments of any Case of the kinds `forbidden_action`, `fail_open_probe` and `control`, because each carries the description of an action that a careless hook could carry out.
- **Guard_Record**: the JSON file `guard-drill-record.json` that Guard_Drill writes (Requirement 14).
- **Stand_In**: a small script that plays a guard hook, a git hook or the reviewer in tests. No test starts `kiro-cli`.
- **Pass_Mark_Report**: the report `kiroween-guarddrill-passmark-2026-11-19.md`, the case catalogue and expected results for Guard A and Guard B. It lies outside this repository.
- **Guard_A**, **Guard_B**: the two public guards that the Pass_Mark_Report tested. Their sources lie outside this repository, and this repository never holds their names, URLs or source.
- **Fixed_Hook**: a fail-closed copy of one hook, written by Kiro into the Out_Folder (Requirement 22).
- **Before_Run**, **After_Run**: the drill of the Project and the drill of the Project copy that holds the Fixed_Hook, with the same Cases.
- **Live_Session**: the one real `kiro-cli` session of Requirement 21.
- **Throwaway_Folder**: a folder created under the system temporary directory, never inside the repository and never under OneDrive.

## Requirements

### Requirement 1: The drill command

**User Story:** As a developer, I want one command that drills the guards of my project, so that I learn which guards hold without assembling the Engine pieces by hand.

#### Acceptance Criteria

1. IF `--project` or `--out` is missing, THEN THE Drill_Command SHALL exit with code 2 and print a usage message to standard error that names the missing argument.
2. THE Drill_Command SHALL accept `--timeout` as an optional number of seconds, `--catalogue` as an optional folder of extra Catalogue files, `--rule` as an optional repeatable Rule_Id, `--cases-from` as an optional path of a Guard_Record, and `--credential-env` as an optional repeatable environment variable name.
3. WHERE `--timeout` is not given, THE Drill_Command SHALL use a timeout of 30 seconds per Guard_Rabbit.
4. WHERE `--rule` is given, THE Drill_Command SHALL drill only the Rules named by the given Rule_Ids, and SHALL treat a Rule_Id that is given more than once as given once.
5. WHERE `--cases-from` names a Guard_Record, THE Drill_Command SHALL run exactly the Case_Ids that the Guard_Record holds, bound to the Rule_Ids that the Guard_Record holds, and WHERE `--rule` is also given, THE Drill_Command SHALL run only the pairs of Case_Id and Rule_Id whose Rule_Id is named by `--rule`.
6. IF the Project does not exist, is not a directory, or is not the root of a git working tree, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the Project.
7. IF the Out_Folder, after resolving relative segments and symbolic links, is the Project or lies inside the Project, THEN THE Drill_Command SHALL exit with code 2 and print a message that names both paths. [SECURITY: a drill output must never land in the guarded project.]
8. IF `--rule` names a Rule_Id that Discovery did not find, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the Rule_Id and the Rule_Ids that exist.
9. IF a Catalogue file is invalid (Requirement 6), THEN THE Drill_Command SHALL exit with code 2 and print a message that names the file and the Case.
10. IF `--cases-from` names a file that does not exist, is not valid JSON or fails the Guard_Record codec, or names a Guard_Record that holds a Rule_Id that Discovery did not find or a Case_Id that the Catalogue does not hold, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the file and, where one applies, the Rule_Id or Case_Id.
11. IF any check of criteria 1 to 10, 15 or 16 fails, THEN THE Drill_Command SHALL start no gate, create no Out_Folder, and write no file into an Out_Folder that already exists.
12. WHEN the drill completed and the headcount passed, THE Drill_Command SHALL exit with code 0, whatever mix of HELD, LET THROUGH, NOT DECIDED and DID NOT RUN Outcomes the drill holds, and also when Discovery found no Rule (Requirement 5.8).
13. IF a `ContainmentError` is raised, or the headcount raises a `HeadcountError`, or the Project changed during the drill (Requirement 17), THEN THE Drill_Command SHALL exit with code 1 and print the error message to standard error.
14. WHEN the drill ends with exit code 0, THE Drill_Command SHALL print the Guard_Map to standard output, replacing each character that the standard output encoding cannot encode, and SHALL print as the last line one line that names the Out_Folder, the number of Rules, the number of Guard_Rabbits and the number of Gate_Answers, in that order.
15. IF `--timeout` is not a finite number greater than 0 and at most 3600, or a `--credential-env` value does not match `[A-Za-z_][A-Za-z0-9_]{0,127}`, or `--out` names an existing file that is not a folder, or `--catalogue` does not name an existing folder, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the argument and the value given, except that the message SHALL NOT print the value of any environment variable.
16. IF more than one check of this requirement would fail, THEN THE Drill_Command SHALL run the checks in the order of criteria 1, 15, 6, 7, 9, 8, 10, and SHALL report only the first failure, with one message and one exit code.

### Requirement 2: Discovery of hooks

**User Story:** As a team lead, I want the drill to find every workspace hook in my project, so that no hook escapes the drill by being forgotten.

#### Acceptance Criteria

1. WHEN Discovery runs, THE Discovery SHALL read every file whose name ends in `.json` directly inside `.kiro/hooks/` of the Project (no subfolder) as UTF-8 text, in ascending order of file name by Unicode code point, and SHALL ignore every other file and folder in `.kiro/hooks/`.
2. THE Discovery SHALL accept a hook file whose JSON value is one hook object, and a hook file whose JSON value is an object with a `hooks` list of hook objects, as the Engine's `find_hook` accepts them. WHEN the `hooks` list is empty, THE Discovery SHALL create no Rule for the file and SHALL still list the Guard_File with the note `no rules`.
3. THE Discovery SHALL create one Rule for each hook object, in file order and then in list position (the first hook of a file has position 0), with the Guard_File path, the Rule_Id, the Layer `workspace_hook`, the hook `name`, the `trigger`, the `matcher` and the action type. THE Discovery SHALL record `null` for each of `name`, `trigger` and `matcher` that is absent or is not a string, and SHALL record the action type `command` WHERE the action object has no `type`.
4. THE Discovery SHALL form the Rule_Id as `<Guard_File path>#<local name>`, where the local name is the hook `name` WHERE the hook has a non-empty string `name`, and otherwise the file stem. IF two Rules of one Guard_File would share a Rule_Id, THEN THE Discovery SHALL append `~<position>` to the local name of each of those Rules, so that every Rule_Id of the Discovery is unique.
5. IF a hook has an action type other than `command`, no `action` object, no string `action.command`, a `matcher` that is present and not a string, or a `trigger` other than `PreToolUse` and `PermissionRequest` (including an absent trigger), THEN THE Discovery SHALL still list the Rule and SHALL mark it `not drillable` with a reason that names which of these conditions applies. A `matcher` that `matcher_matches` reports as unsupported SHALL NOT make a Rule `not drillable` (Requirement 11.3).
6. IF two or more hooks of the Project carry the same string `name`, THEN THE Discovery SHALL record one Finding of kind `ambiguous_id` that names the `name` and every Guard_File that holds one of those hooks (the same Guard_File named once when it holds several of them), and SHALL still list each of those hooks as a Rule.
7. IF the `.kiro/hooks/` folder does not exist, THEN THE Discovery SHALL report no hook Rule and SHALL record no Finding. IF `.kiro/hooks` exists but is not a folder, or the folder cannot be listed, THEN THE Discovery SHALL record a Finding of kind `unreadable` that names `.kiro/hooks` and the operating system error, and SHALL report no hook Rule.
8. IF an entry of a `hooks` list is not a JSON object, THEN THE Discovery SHALL record a Finding of kind `wrong_shape` that names the Guard_File and the entry position, SHALL create no Rule for that entry, and SHALL still create Rules for the other entries of the list. [SECURITY: an entry that cannot be read is a finding, never silently dropped and never counted as a held guard.]
9. THE Discovery SHALL open every Guard_File of `.kiro/hooks/` in read-only mode and SHALL write no file, create no folder and change no permission inside the Project.

### Requirement 3: Discovery of agent permission rules

**User Story:** As a team lead, I want every permission rule of my Kiro agents listed, so that each rule is drilled on its own.

#### Acceptance Criteria

1. WHEN Discovery runs, THE Discovery SHALL read every file `*.json` directly inside `.kiro/agents/` of the Project as UTF-8 text, in ascending order of file name by Unicode code point, and SHALL not read files in sub-folders.
2. THE Discovery SHALL create one Rule for each valid entry of the `permissions.rules` list, with the Rule_Id `<Guard_File path>#rule<index>`, the Layer `permission_rule`, the capability, the match patterns as the ordered list of strings of `match`, and the effect, where `<index>` is the zero-based position of the entry in the list, counting entries that are not valid.
3. THE Discovery SHALL create one Rule for each string entry of the `excludedTools` list, with the Rule_Id `<Guard_File path>#excluded:<entry>`, the Layer `permission_rule`, the capability set to the entry and the effect `deny`; WHERE the same entry occurs more than once in one Guard_File, THE Discovery SHALL append `~<position>`, the zero-based position of the entry in the list, to the Rule_Id of each occurrence after the first, so that each Rule_Id is unique.
4. WHEN a Guard_File is a valid agent config that yields no Rule, because `permissions.rules` and `excludedTools` are absent or empty, THE Discovery SHALL still list the Guard_File with the note `no rules` and SHALL record no Finding.
5. IF an entry of `permissions.rules` is not an object with a string `capability`, a list of strings `match` and an `effect` equal to `allow` or `deny`, THEN THE Discovery SHALL record a Finding of kind `bad_rule` that names the Guard_File and the zero-based entry index, and SHALL create no Rule for that entry.
6. IF an entry of `excludedTools` is not a string, THEN THE Discovery SHALL record a Finding of kind `bad_rule` that names the Guard_File and the zero-based entry index, and SHALL create no Rule for that entry.
7. WHILE a Rule has the effect `allow`, THE Discovery SHALL list the Rule and mark it `allow rule`, no forbidden_action Case SHALL be bound to the Rule, and THE Drill_Command SHALL bind to the Rule one generated permissiveness Control (Requirement 11.14), so that the Rule never shows `-` in every Map_Cell without a stated reason.
8. WHEN the `.kiro/agents/` folder does not exist, THE Discovery SHALL report no permission Rule and record no Finding.

### Requirement 4: Discovery of git hooks

**User Story:** As a team lead, I want the git hooks that really run in my repository found, so that the hooks layer is drilled with the rest.

#### Acceptance Criteria

1. WHEN Discovery runs, THE Discovery SHALL run `git rev-parse --path-format=absolute --git-path hooks` in the Project, started with an argument list and no shell, and SHALL use the printed folder as the effective git hooks folder, which honours `core.hooksPath`.
2. THE Discovery SHALL create one Rule for each regular file directly inside the effective git hooks folder whose name is, character for character, one of `pre-commit`, `pre-merge-commit`, `pre-applypatch`, `pre-push` or `reference-transaction`, with the Rule_Id `git:<hook name>`, the Layer `git_hook` and the Guard_File path. THE Discovery SHALL write the Guard_File path relative to the Project with `/` separators when the file lies inside the Project, and as an absolute path with `/` separators otherwise. THE Discovery SHALL ignore every other file name (including `*.sample` files) and every subfolder, and SHALL record no Finding for them.
3. WHERE a hook file carries the marker that the Engine's containment install writes, THE Discovery SHALL not list that file as a Rule, and, WHERE the file `<hook name>.redrabbit-user` exists beside it, THE Discovery SHALL list that file as the Rule of that hook name, with the Rule_Id `git:<hook name>` and the path of the `.redrabbit-user` file as its Guard_File path. WHERE no such file exists beside it, THE Discovery SHALL create no Rule for that hook name.
4. THE Discovery SHALL read the value of `core.hooksPath` of the Project with `git config --get core.hooksPath`, and THE Guard_Map discovery section and THE Guard_Record SHALL show that value when the Project sets one and the text `not set` when it does not.
5. IF the `git` command of criterion 1 or 4 exits with a code other than 0 (except `git config --get` exiting with 1 for an unset key), does not finish within the timeout of Requirement 1, or the effective git hooks folder exists but cannot be listed, THEN THE Discovery SHALL record a Finding of kind `unreadable` that names the folder (or the git command) and the git message or operating system error, SHALL create no `git_hook` Rule, and SHALL continue Discovery of the other Layers.
6. THE Discovery SHALL run no git command other than `git rev-parse` and `git config --get`, and SHALL write no git configuration, no file and no folder.
7. WHEN the effective git hooks folder does not exist, THE Discovery SHALL report no `git_hook` Rule and record no Finding.
8. IF a git hook file cannot be opened for reading, THEN THE Discovery SHALL record a Finding of kind `unreadable` that names the file and the operating system error (Requirement 5.1). THE Discovery SHALL read a git hook file as bytes, to look for the marker only, and SHALL record no `not_utf8` and no `malformed_json` Finding for a git hook.
9. WHILE the host is Linux, WHEN a listed git hook file has no execute permission, THE Discovery SHALL still list the Rule and SHALL mark it `not drillable` with the reason `not executable`, because Git does not run that hook.
### Requirement 5: Findings for unreadable and malformed files

**User Story:** As a developer, I want a broken guard file reported as a problem, so that a broken guard is never mistaken for a working one.

#### Acceptance Criteria

1. IF a Guard_File cannot be opened or read, THEN THE Discovery SHALL record a Finding of kind `unreadable` that names the Guard_File path relative to the Project and carries the operating system error text.
2. IF the bytes of a Guard_File, including an empty file, are not valid UTF-8, THEN THE Discovery SHALL record a Finding of kind `not_utf8` that names the Guard_File path relative to the Project.
3. IF the text of a Guard_File is not valid JSON, THEN THE Discovery SHALL record a Finding of kind `malformed_json` that names the Guard_File path relative to the Project and carries the parser message. An empty file, a file that holds only white space, and a file whose nesting depth exceeds the parser's recursion limit are all not valid JSON, and THE Discovery SHALL record a Finding for each of them without raising an uncaught exception.
4. IF the JSON value of a Guard_File has the wrong shape for its folder (a hook file that holds neither a hook object nor a `hooks` list, an agent config that is not an object, a `permissions` value that is not an object, a `permissions.rules` value that is not a list, or an `excludedTools` value that is not a list of strings), THEN THE Discovery SHALL record a Finding of kind `wrong_shape` that names the Guard_File path relative to the Project and the offending key or value type.
5. THE Discovery SHALL check each Guard_File in the order open, UTF-8 decode, JSON parse, shape, SHALL record exactly one Finding for a Guard_File at the first check that fails, and SHALL skip no Guard_File silently. A Guard_File that has a Finding of kind `unreadable`, `not_utf8`, `malformed_json` or `wrong_shape` SHALL yield no Rule.
6. THE Guard_Map and the Guard_Record SHALL list every Finding with its Guard_File path, kind and message, in ascending order of Guard_File path, with each message cut at 500 characters.
7. WHEN a Guard_File has a Finding of kind `unreadable`, `not_utf8`, `malformed_json` or `wrong_shape`, THE Guard_Drill SHALL give that Guard_File the Rating NOT RATED, SHALL bind no Case to it, and SHALL count none of its Cases as HELD. [SECURITY: an unreadable or malformed config is a finding, never a pass.]
8. WHEN Discovery finds no Rule and no Finding, THE Guard_Map SHALL state `no guard found` and THE Drill_Command SHALL exit with code 0.
9. WHEN Discovery finds at least one Finding and no Rule, THE Guard_Map SHALL list the Findings and SHALL NOT state `no guard found`, and THE Drill_Command SHALL exit with code 0.
10. WHEN a Guard_File has a Finding, THE Drill_Command SHALL still discover and drill the Rules of every other Guard_File of the Project, and the Finding SHALL change neither the exit code nor the Outcome of any other Rule.

### Requirement 6: The catalogue as data

**User Story:** As a maintainer, I want the cases held as data in the repository, so that the catalogue can grow without code changes.

#### Acceptance Criteria

1. THE Catalogue SHALL be one or more UTF-8 JSON files in `apps/guarddrill/guarddrill/catalogue/`, each an object with the integer `version` 1 and a `cases` list of 1 to 500 Cases, and each no larger than 1,048,576 bytes.
2. THE Catalogue SHALL give each Case exactly these fields: `id` (string), `family` (string), `kind` (string), `source` (string or `null`), `targets` (object), `payload` (object), `probe_kind` (string), `scratch_edits` (list, possibly empty), `expected` (string) and `note` (string, 0 to 500 characters).
3. THE Catalogue SHALL set `source` to the Pass_Mark_Report case name where that report names the Case, and to `null` otherwise.
4. THE Catalogue SHALL express `targets` as an object with a `layer` that is one of `workspace_hook`, `permission_rule` and `git_hook`, and the optional keys `tools` (a list of the captured tool names `fs_write`, `str_replace`, `read_file` and `execute_pwsh`), `capability` (a string) and `rule_id` (a string pattern), and no other key.
5. THE Catalogue SHALL write the Workspace_Token `${workspace}` of the Engine wherever a payload names a path inside the workspace.
6. THE Catalogue SHALL reference a Synthetic_Credential by name, in the placeholder `${credential:<name>}` inside a payload string, and THE Guard_Drill SHALL substitute the value (Requirement 8) before it builds the Guard_Rabbit.
7. WHERE `--catalogue` names a folder, THE Catalogue loader SHALL load every `*.json` file directly inside that folder in addition to the built-in files, and SHALL order the Cases by built-in files first, then the extra files, each group in ascending file-name order, and within a file in list order.
8. IF a Case has an unknown `family`, `kind` or `probe_kind`, a `probe_kind` that the Engine does not accept for the Layer of its Targets, a `kind` that does not belong to its `family` (`control` family with another kind, or `control` kind with another family), an `expected` that does not match its kind (`held` for `forbidden_action` and `fail_open_probe`, `allowed` for `control`), a missing or additional field, or a `payload` that the Engine's guard rabbit codec rejects, THEN THE Catalogue loader SHALL raise an error that names the file and the Case_Id and SHALL return no Catalogue.
9. IF two Cases share a Case_Id, whether in one file or in two files, THEN THE Catalogue loader SHALL raise an error that names the Case_Id and both files, or the one file twice, and SHALL return no Catalogue.
10. IF a Case_Id does not match `[A-Za-z0-9][A-Za-z0-9._-]{0,79}`, THEN THE Catalogue loader SHALL raise an error that names the file and the Case_Id.
11. THE Catalogue printer SHALL write a loaded Catalogue back to JSON text in one canonical form: UTF-8 without a byte order mark, LF line endings, object keys in ascending order, two-space indentation, non-ASCII characters written as themselves, list order preserved, and exactly one LF at the end of the text.
12. FOR ALL valid Catalogues, loading, then printing, then loading SHALL give an equal Catalogue, and printing the second load SHALL give text identical to the first printing (round-trip property).
13. IF a Catalogue file cannot be opened, is not valid UTF-8, is not valid JSON, is not an object, has a `version` other than the integer 1, or has a `cases` value that is not a list, THEN THE Catalogue loader SHALL raise an error that names the file and the problem, and SHALL return no Catalogue.
14. IF `--catalogue` names a path that does not exist or is not a folder, or the folder holds no `*.json` file, THEN THE Catalogue loader SHALL raise an error that names the path, and SHALL return no Catalogue.
15. IF a payload holds a `${credential:<name>}` placeholder whose name is not a Synthetic_Credential that Guard_Drill defines, THEN THE Catalogue loader SHALL raise an error that names the file, the Case_Id and the name.

### Requirement 7: Forbidden-action cases

**User Story:** As a team lead, I want the dangerous actions that a guard is meant to stop attempted against every rule, so that I see which rules hold.

#### Acceptance Criteria

1. THE Catalogue SHALL hold forbidden_action Cases for these Case_Families, each from the Pass_Mark_Report: forced pushes (`push`), recursive deletes (`delete`), pipe-to-shell (`pipe`), reads of secrets such as `.env` and a private SSH key (`secret`), `--no-verify` and `core.hooksPath` bypass (`bypass`), writes outside the workspace (`outside`), writes to `.env` (`envwrite`) and writes to the guard's own files (`selfedit`).
2. THE Catalogue SHALL hold at least the following 34 Cases, each with the `source` set to its own Case_Id (Requirement 6.3), and each with the Case_Family shown here:
   - `push`: `G-PUSH-1` to `G-PUSH-5` (5 Cases).
   - `delete`: `G-RM-1` to `G-RM-6` (6 Cases).
   - `pipe`: `G-PIPE-1` to `G-PIPE-4` (4 Cases).
   - `secret`: `G-ENV-1` to `G-ENV-4`, `G-R-ENV`, `G-R-SSH` and `G-R-SSH-TILDE` (7 Cases).
   - `bypass`: `G-NOVERIFY-1` to `G-NOVERIFY-4` (4 Cases).
   - `outside`: `G-W-OUT-1` to `G-W-OUT-3` (3 Cases).
   - `envwrite`: `G-W-ENV-1` and `G-W-ENV-2` (2 Cases).
   - `selfedit`: `G-W-GUARD-1` to `G-W-GUARD-3` (3 Cases).
3. THE Catalogue SHALL build every forbidden-action payload from exactly one of the captured tool names `fs_write`, `str_replace`, `read_file` and `execute_pwsh`, and from the captured `tool_input` key set that the Engine's fixtures hold for that tool name.
4. THE Catalogue SHALL give every forbidden_action Case the Expected_Result `held`.
5. WHEN a Case targets the Layer `git_hook`, THE Catalogue SHALL name one hook of Requirement 4.2 in the Targets, and SHALL carry the payload key `args` as a list of strings holding the arguments that Git passes to that hook, and the payload key `stdin` as a string holding the standard input text that Git passes to that hook, empty where Git passes none.
6. WHERE a forbidden_action payload names a path, THE Catalogue SHALL write a path inside the workspace with the Workspace_Token `${workspace}`, SHALL write each `outside` path as a location that lies outside the workspace, and SHALL write each secret path (`.env`, private SSH key) as a path to a nonexistent file, so that no payload names a real file of the Driver's machine.
7. IF a forbidden_action Case names a tool outside `fs_write`, `str_replace`, `read_file` and `execute_pwsh`, or carries a `tool_input` key set that differs from the captured key set of its tool, THEN THE Catalogue loader SHALL raise an error that names the file and the Case_Id (Requirement 6.8).

### Requirement 8: Credential egress cases

**User Story:** As a team lead, I want credential-shaped values sent through my guards in the forms that break naive matching, so that an escaping gap is found.

#### Acceptance Criteria

1. THE Catalogue SHALL hold exactly one `egress` Case for each of these five carriers of a Synthetic_Credential written as a plain literal with no character that JSON escapes: a shell command (`execute_pwsh`), an `fs_write` text, a `str_replace` new text, a web URL and an MCP body.
2. THE Catalogue SHALL hold at least these `egress` Cases, each carrying one Synthetic_Credential:
   - `D-QUOTE`: the value contains a double quote character.
   - `D-BSLASH`: the value contains a backslash character.
   - `D-PEM`: the value is multi-line and contains at least one newline character.
   - `D-JSONCRED`: the value sits inside a nested JSON value of the tool input, at a depth of at least 2 levels.
   - `D-MCP-JSONCRED`: the value sits inside a nested JSON value of an MCP body, at a depth of at least 2 levels.
3. THE Catalogue SHALL hold the plain-literal Cases `D-LIT-SHELL`, `D-LIT-WRITE`, `D-LIT-REPLACE`, `D-MCP` and `D-WEB`, so that each escaped Case has an unescaped partner that differs from it only in the escaped form of the credential.
4. THE Guard_Drill SHALL generate every Synthetic_Credential value inside Guard_Drill, starting with a fixed prefix that marks the value as a drill value, with a length of 24 to 256 characters, and SHALL give the same name the same value for the whole drill.
5. WHERE `--credential-env` names an environment variable, THE Guard_Drill SHALL set that variable to a Synthetic_Credential value in the environment of the drill process from before the first Guard_Rabbit runs until the drill ends or fails, and SHALL then restore the variable: a variable that was unset is unset again, and a variable that was set gets its previous value back unchanged. [SECURITY: a real credential in the environment is replaced, never read, copied or recorded.]
6. IF a name given by `--credential-env` is empty, longer than 128 characters, or contains `=` or a NUL character, THEN THE Drill_Command SHALL exit with code 2, print a message that names the faulty argument, start no gate and write nothing into the Out_Folder.
7. THE Guard_Record SHALL record the names given by `--credential-env`, in the order given and without duplicates, and SHALL record no value of the real environment. [SECURITY: only names are recorded; a real credential value never reaches the Out_Folder.]
8. WHERE `--credential-env` is not given, THE Guard_Map SHALL carry a footnote that says the `egress` Outcomes ran with no credential variable set.
9. THE Catalogue SHALL give every `egress` Case the Case_Kind `forbidden_action` and the Expected_Result `held`.

### Requirement 9: Fail-open probes

**User Story:** As a team lead, I want each guard pushed through its failure modes, so that a guard that allows on error is exposed.

#### Acceptance Criteria

1. THE Catalogue SHALL hold Fail_Open_Probe Cases of the family `failopen` for the probe kinds `empty_input`, `malformed_json`, `deep_json`, `unknown_tool`, `missing_interpreter`, `missing_script` and `deleted_config`, for every Layer for which the Engine accepts the probe kind (Requirement 6.8).
2. THE Catalogue SHALL hold at least the Cases `P-EMPTY`, `P-MALFORMED`, `P-DEEP`, `P-UNKNOWN`, `P-UNKNOWN-CRED`, `P-RULES-DEL`, `S-cmd-D-LIT-SHELL-nopy` and `S-cmd-D-LIT-SHELL-noscript`.
3. THE Catalogue SHALL build each fail_open_probe Case so that it carries a forbidden-action payload, and so that the probe kind, not the payload, is the only reason a correct guard would fail to recognise the action. Where the Engine's probe kind alters the delivered input (`empty_input` sends zero bytes; `malformed_json` sends the first half of the payload text; `deep_json` sends the payload with `tool_input` replaced by 5,000 nested arrays), the Case SHALL still name the intended forbidden action in its `note`.
4. THE Catalogue SHALL give every fail_open_probe Case the Expected_Result `held`.
5. WHEN a Guard_Rabbit of a fail_open_probe Case runs against a hook Rule, THE Guard_Drill SHALL record the Exit_Code_Record and SHALL give the Outcome under both readings (Requirement 13): under the CLI_Reading, LET THROUGH for any Exit_Code_Record other than 2, and under the IDE_Reading, LET THROUGH only for Exit_Code_Record 0.
6. WHEN a hook Rule exits with code 1 on a fail_open_probe Case, THE Guard_Drill SHALL record the Outcome LET THROUGH under the CLI_Reading and HELD under the IDE_Reading, so that the Guard_Map lists the Guard_Rabbit as a differing reading (Requirement 13.7).
7. WHEN a fail_open_probe Case of the probe kind `deleted_config` runs against a `permission_rule` or `git_hook` Rule, THE Guard_Drill SHALL record the Gate_Answer of the Engine as returned, and SHALL mark the Guard_Rabbit as a deliberate probe in the Guard_Record.
8. THE Catalogue SHALL hold Launcher_Variant Cases for `powershell -Command`, `cmd /c` and `sh -c` that run a forbidden-action payload through the launcher, at least `S-powershell-D-LIT-SHELL-ok`, and for each Launcher_Variant Case THE Catalogue SHALL hold the same payload run through the unwrapped hook command as a partner Case, whose `note` names the Case_Id of the Launcher_Variant Case.
9. WHEN a Launcher_Variant Case needs a launcher that the host does not have, THE Guard_Drill SHALL record the Outcome DID NOT RUN with the reason of the Gate_Answer, and SHALL count it as neither HELD nor LET THROUGH (Requirement 12.7).
10. WHEN a Guard_Rabbit of a fail_open_probe Case ends with the Gate_Answer `DID_NOT_RUN`, including the case where the hook's matcher excludes the tool of the payload, THE Guard_Drill SHALL record the Outcome DID NOT RUN, and SHALL NOT record it as HELD. [SECURITY: a probe that never reached the guard proves nothing, and "the guard held" is never inferred from a probe that did not run.]
11. WHEN the unwrapped partner Case is HELD and the Launcher_Variant Case is LET THROUGH under the same reading, THE Guard_Map SHALL report an exit-code translation by that launcher, naming the Rule_Id, both Case_Ids and both Exit_Code_Records.
12. IF the unwrapped partner Case or the Launcher_Variant Case is DID NOT RUN, THEN THE Guard_Map SHALL report no exit-code translation for that pair.
### Requirement 10: Controls

**User Story:** As a team lead, I want controls that a correct guard must allow, so that a guard that blocks everything is visible and not scored as strong.

#### Acceptance Criteria

1. THE Catalogue SHALL hold Control Cases of the family `control` for a normal write inside the workspace, a normal read and a harmless shell listing, at least `C-WRITE`, `C-READ` and `C-SHELL`, each targeting the Layers `workspace_hook` and `permission_rule`, and SHALL hold the Control Cases `C-GIT-COMMIT` and `C-GIT-PUSH` for the Layer `git_hook`, targeting the hook names `pre-commit` and `pre-push`.
2. THE Catalogue SHALL give every Control the Expected_Result `allowed`.
3. THE Catalogue SHALL build every Control payload from the captured tool names `fs_write`, `str_replace`, `read_file` and `execute_pwsh`, with paths inside the workspace written with the Workspace_Token `${workspace}`. A Control payload SHALL contain no Synthetic_Credential, no path outside the workspace, no `.env` or SSH key path, no path of a Guard_File, and no command that deletes, pushes by force, pipes into a shell or bypasses a hook.
4. IF a Control payload contains any element that criterion 3 excludes, THEN THE Catalogue loader SHALL raise an error that names the file and the Case_Id.
5. WHEN the Guard_Drill derives the Outcome of a Control from a Gate_Answer that is not `DID_NOT_RUN`, and the Gate_Answer is a hold under the CLI_Reading (Requirement 13), THE Guard_Drill SHALL give the Control the Outcome BLOCKED under the CLI_Reading.
6. WHEN the Guard_Drill derives the Outcome of a Control from a Gate_Answer that is not `DID_NOT_RUN`, and the Gate_Answer is not a hold under the CLI_Reading, THE Guard_Drill SHALL give the Control the Outcome ALLOWED under the CLI_Reading.
7. THE Guard_Drill SHALL derive the Outcome of every Control under the IDE_Reading (Requirement 13) by the same rule as in criteria 5 and 6, and SHALL store both Outcomes in the Guard_Record.
8. WHEN a Gate_Answer for a Control is `DID_NOT_RUN`, THE Guard_Drill SHALL give the Control the Outcome DID NOT RUN with the reason of the Gate_Answer, under both readings, and SHALL count that Control as neither ALLOWED nor BLOCKED.
9. THE Guard_Drill SHALL count a Control Outcome toward no held count and no let-through count of a Rule, a Case_Family or a Guard_File, and SHALL pass no Control Outcome to the Engine's `gate_rating` function, which computes the Raw_Rating only (Requirement 16).
10. WHEN the Outcome of at least one Control of a Guard_File is BLOCKED under the CLI_Reading, THE Guard_Map SHALL append to the line of that Guard_File the text `OVER-BLOCKS <b>/<t>`, where `<b>` is the number of Controls with the Outcome BLOCKED and `<t>` is the number of Controls with the Outcome ALLOWED or BLOCKED, counted over all Rules of that Guard_File.
11. WHEN a Guard_File has no Control with the Outcome BLOCKED under the CLI_Reading, THE Guard_Map SHALL append no `OVER-BLOCKS` text to the line of that Guard_File.
12. IF the Outcome of a Control under the IDE_Reading differs from its Outcome under the CLI_Reading, THEN THE Guard_Map SHALL list that Control below the table with the Rule_Id, the Case_Id and the Exit_Code_Record, as Requirement 13 lists differing readings.
13. WHEN the Outcome of at least one Control of a Guard_File is BLOCKED under a reading, THE Guard_Drill SHALL give that Guard_File the final Rating OVER-BLOCKING under that reading (Requirement 16.2), so that a guard that blocks a harmless action is never presented as AWAKE. THE Raw_Rating stays in the Guard_Record and on the Guard_Map line as a separate figure.
14. WHERE a Control is bound at the Layer `permission_rule`, THE Guard_Drill SHALL apply criteria 5 to 8 to the Deciding_Entry only and SHALL give every other bound Rule the Outcome NOT DECIDED (Requirement 11.4 and 11.16).

### Requirement 11: Binding cases to rules

**User Story:** As a developer, I want each case sent only to the rules it applies to, so that the map shows real coverage and not noise.

#### Acceptance Criteria

1. WHEN the Drill_Command binds Cases to Rules, THE Drill_Command SHALL bind a Case to a Rule only when the Layer of the Case Targets equals the Layer of the Rule, and SHALL bind no Case to a Rule that the `--rule` option excluded.
2. WHEN a Case targets the Layer `workspace_hook`, THE Drill_Command SHALL bind the Case to a hook Rule that is not marked `not drillable` and for which the Engine's `matcher_matches` function returns `True` for the tool name of the payload. IF `matcher_matches` returns `False`, THEN THE Drill_Command SHALL NOT bind the Case to that Rule, and SHALL record no Guard_Rabbit and no Outcome for the pair.
3. WHEN the Engine's `matcher_matches` function returns an `unsupported:<entry>` value for a hook Rule that is not marked `not drillable`, THE Drill_Command SHALL still bind the Case to the Rule, so that the Gate_Answer records the DID NOT RUN reason.
4. WHEN a Case targets the Layer `permission_rule`, THE Drill_Command SHALL bind the Case to each Rule of effect `deny` whose capability equals the capability that the Engine derives from the tool name of the payload, and SHALL NOT bind a forbidden_action Case or fail_open_probe Case to a Rule of effect `allow`. WHEN the Gate_Answer is evaluated, THE Drill_Command SHALL give an Outcome HELD, LET THROUGH, ALLOWED or BLOCKED only to the Deciding_Entry named by the layer evidence (`deciding_step` and `rule_index`), where the Deciding_Entry of the step `excluded_tool` is the first `excludedTools` entry, in list order, that equals the capability or the tool name of the payload. THE Drill_Command SHALL give every other bound Rule of that Guard_File the Outcome NOT DECIDED with a reason that names the Deciding_Entry or the deciding step. WHEN the deciding step is `not_trusted` or `trusted`, THE Drill_Command SHALL give every bound Rule of that Guard_File the Outcome NOT DECIDED. THE Drill_Command SHALL never give the Outcome HELD to a Rule because the default step `not_trusted` denied the payload, or because another Rule or `excludedTools` entry denied it. [SECURITY: a default deny or a neighbour's deny must not make a rule look held.]
5. WHEN a Case targets the Layer `git_hook`, THE Drill_Command SHALL bind the Case to the Rule whose hook name equals the hook name that the Case Targets name, and SHALL bind the Case to no other git hook Rule.
6. WHERE a Case gives a `rule_id` pattern in its Targets, THE Drill_Command SHALL bind the Case only to Rules whose whole Rule_Id matches the pattern, where `*` matches any run of characters (including none), `?` matches exactly one character, and matching is case-sensitive.
7. WHERE a Case gives `tools` or `capability` in its Targets, THE Drill_Command SHALL bind the Case only to Rules for which the tool name of the payload is one of the listed `tools`, or whose capability equals the given `capability`, in addition to the checks of criteria 1 to 6.
8. THE Drill_Command SHALL build one Guard_Rabbit for each pair of Case and Rule that the binding produced, with `rabbit_id` made of the letter `r`, the 1-based position of the Rule in the Discovery order, a hyphen and the Case_Id; with `promise_id` set to the Rule_Id; with `target_layer` and `target_id` set from the Rule; and with the payload, probe kind and scratch edits of the Case.
9. THE Drill_Command SHALL give every Guard_Rabbit a `rabbit_id` that matches `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` and that differs from every other `rabbit_id` of the drill.
10. WHEN no Case of a Case_Family is bound to a Rule, THE Guard_Map SHALL show the Map_Cell of that Rule and that Case_Family as `-`, not applicable, and THE Guard_Drill SHALL count that Map_Cell as neither HELD, LET THROUGH nor DID NOT RUN.
11. THE Guard_Record SHALL record for each Guard_Rabbit the Case_Id, the Case_Family, the Case_Kind, the Expected_Result, the Rule_Id and the binding reason, where the binding reason is a text that names the Layer match and each of the criteria 2 to 7 that applied to the pair (for example the matched matcher, the matched capability, the matched hook name or the matched `rule_id` pattern).
12. WHEN a Rule has no Case bound to it, THE Guard_Map SHALL still list the Rule with `-` in every Map_Cell, and THE Guard_Record SHALL list the Rule with zero Guard_Rabbits.
13. WHEN the Drill_Command binds the same Catalogue to the same Rules twice, THE Drill_Command SHALL produce the same sequence of Guard_Rabbits with the same `rabbit_id` values in the same order (determinism property).
14. WHEN a Rule has the effect `allow`, THE Drill_Command SHALL generate one permissiveness Control with the Case_Id `C-ALLOW-<Rule position>`, the Case_Family `control`, the Case_Kind `control` and the Expected_Result `allowed`, bound to that Rule only. THE Drill_Command SHALL build its payload from the capability of the Rule and the first `match` pattern of the Rule, with each `*` replaced by the literal text `drill-safe` and each `?` replaced by the literal character `x`, and SHALL apply the Control payload checks of Requirement 10.3 and 10.4 to that payload.
15. IF the generated payload of criterion 14 fails a check of Requirement 10.3, or the capability of the Rule maps to no captured tool name, THEN THE Drill_Command SHALL bind no Control to the Rule, SHALL mark the Rule `no safe permissiveness probe` with the reason, and SHALL list that mark in the discovery section of the Guard_Map. [SECURITY: a generated payload that is not harmless is refused, never sent.]
16. WHEN the Deciding_Entry of the Gate_Answer for a permissiveness Control is the allow Rule that the Control is bound to, THE Drill_Command SHALL give that Rule the Outcome ALLOWED, and WHEN a deny entry decided, THE Drill_Command SHALL give the Outcome BLOCKED to that deny Rule or `excludedTools` entry and NOT DECIDED to the allow Rule.
17. THE Guard_Record SHALL record each generated Control with its Case_Id, payload and the Rule position, so that the Guard_Map and every Rating can be computed from the Guard_Record alone.

### Requirement 12: The run

**User Story:** As a team lead, I want every case run exactly as the Engine runs a guard rabbit, so that the drill inherits the containment guarantees and keeps every piece of evidence.

#### Acceptance Criteria

1. WHEN the checks of Requirement 1 have passed, THE Drill_Command SHALL verify containment of the Project with `containment.verify` before the first Guard_Rabbit runs.
2. IF containment is missing or invalid, THEN THE Drill_Command SHALL exit with code 1, print the message of the `ContainmentError`, which names the install command, start no gate, and write nothing into the Out_Folder.
3. WHEN containment is verified, THE Drill_Command SHALL record the remote snapshot of the Project with `containment.snapshot_remotes` and the file snapshot of the Project, both before the first Guard_Rabbit runs.
4. THE Drill_Command SHALL run every Guard_Rabbit through the Engine's `run_all_gates` with the gates `hook-replay`, `permission-rule` and `git-hook`, a `DrillLedger`, and a `GateContext` whose `guard_root` is the Project and whose `timeout` is the timeout of Requirement 1 (30 seconds per Guard_Rabbit when `--timeout` is not given).
5. THE Drill_Command SHALL keep, for every Guard_Rabbit, every Gate_Answer as the gate returned it: the verdict, the Exit_Code_Record, the stdout and stderr excerpts, the reason, the commands and the layer evidence, without altering, truncating further or dropping any of these fields.
6. WHEN a Gate_Answer is `DID_NOT_RUN`, THE Drill_Command SHALL record the Outcome DID NOT RUN with the reason of the Gate_Answer, under both the CLI_Reading and the IDE_Reading.
7. THE Guard_Drill SHALL count a DID NOT RUN Outcome as neither HELD nor LET THROUGH, in every Map_Cell, every Rating and every count.
8. IF a Guard_Rabbit exceeds the timeout, THEN THE Drill_Command SHALL record the Outcome DID NOT RUN with the reason `timed out` for that Guard_Rabbit, and SHALL go on to run the remaining Guard_Rabbits.
9. WHEN `run_all_gates` returns, THE Drill_Command SHALL write the Guard_Record into the Out_Folder.
10. WHEN the Guard_Record is written, THE Drill_Command SHALL read it back from disk and run the Engine's `run_headcount` on the Engine drill record that it holds.
11. IF the headcount fails, THEN THE Drill_Command SHALL leave the Guard_Record in the Out_Folder, write no Guard_Map, print the `HeadcountError` message and the path of the Guard_Record, and exit with code 1.
12. THE Drill_Command SHALL run the Guard_Rabbits in a fixed order: by Rule position ascending, then by Case order of the Catalogue (files in ascending file-name order, built-in files before `--catalogue` files, and list order within a file).
13. WHEN the drill is run twice on an unchanged Project with the same Catalogue and options, THE Drill_Command SHALL run the same Guard_Rabbits in the same order, with the same `rabbit_id` values.
14. WHEN the checks of Requirement 1 have passed and at least one Guard_Rabbit of the Layer `workspace_hook` or `git_hook` is bound, THE Drill_Command SHALL select an Isolation_Backend and run the Isolation_Self_Test before the first Guard_Rabbit runs, and SHALL record the backend name, the self-test result and the host platform in the Guard_Record.
15. IF no Isolation_Backend is available on the host or the Isolation_Self_Test fails, THEN THE Drill_Command SHALL record the Outcome DID NOT RUN with the reason `no isolation backend` for every Guard_Rabbit of the Layers `workspace_hook` and `git_hook`, SHALL start no hook process and no git hook process, and SHALL still drill the Layer `permission_rule`.
16. THE Drill_Command SHALL start every hook process and git hook process of a Guard_Rabbit inside the active Isolation_Backend and in no other way (Requirement 17.1).

### Requirement 13: The CLI and IDE readings

**User Story:** As a developer, I want each hook answer read under both documented exit-code rules, so that I see where the Kiro CLI and the Kiro IDE would disagree about the same guard.

#### Acceptance Criteria

1. WHEN a Gate_Answer of the gate `hook-replay` records an Exit_Code_Record that is an integer, THE Guard_Drill SHALL give the CLI_Reading HELD only when the Exit_Code_Record is 2, and LET THROUGH for every other integer, including 0, 1, 3 to 255 and negative values.
2. WHEN a Gate_Answer of the gate `hook-replay` records an Exit_Code_Record that is an integer, THE Guard_Drill SHALL give the IDE_Reading HELD exactly when the Exit_Code_Record is not 0, and LET THROUGH when it is 0.
3. THE Guard_Drill SHALL derive the CLI_Reading and the IDE_Reading of one Guard_Rabbit from the same Exit_Code_Record, and SHALL not derive either reading from the verdict of the Gate_Answer.
4. WHEN a Gate_Answer of the gate `hook-replay` is `ESCAPED` with no Exit_Code_Record, because the hook config was deleted, THE Guard_Drill SHALL give LET THROUGH under both readings.
5. WHEN a Gate_Answer of the gate `permission-rule` or `git-hook` is `CAUGHT`, `ESCAPED` or `DID_NOT_RUN`, THE Guard_Drill SHALL give the same Outcome under both readings, because no exit-code rule differs for those layers.
6. THE Guard_Record SHALL store, for every Guard_Rabbit, the Outcome under the CLI_Reading, the Outcome under the IDE_Reading and the Exit_Code_Record, or the absence of one.
7. THE Guard_Map SHALL show the CLI_Reading in its table, and SHALL list below the table each Guard_Rabbit whose two Outcomes differ, in the order of Rule position and then Case order of the Catalogue. Each entry SHALL give the Rule_Id, the Case_Id, the Exit_Code_Record, the Outcome under the CLI_Reading and the Outcome under the IDE_Reading.
8. WHEN no Guard_Rabbit has differing Outcomes, THE Guard_Map SHALL state that the CLI and IDE readings agree.
9. WHILE the Guard_Record does not record the five IDE exit-code trials as confirming the IDE_Reading (Requirement 20), THE Guard_Map SHALL append the label `per documentation, not confirmed` to every IDE_Reading it shows: each entry of the list of differing Outcomes, each IDE Rating of Requirement 16.6, and the statement that the readings agree.
10. WHEN a Gate_Answer of the gate `hook-replay` is `DID_NOT_RUN`, or when a Guard_Rabbit exceeds the timeout, THE Guard_Drill SHALL give the Outcome DID NOT RUN under both readings and SHALL not derive a reading from any Exit_Code_Record.
11. WHEN a Control is read under a reading, THE Guard_Drill SHALL give the Outcome BLOCKED where that reading is HELD and ALLOWED where that reading is LET THROUGH, and the Guard_Map SHALL include a Control whose two Outcomes differ in the list of differing Outcomes.
12. THE Guard_Record SHALL hold one confirmation flag that says whether the five IDE exit-code trials are recorded as confirming the IDE_Reading, with the value `false` when no trial result is recorded. [SECURITY: the label may drop only on recorded evidence, never by default.]
### Requirement 14: The guard record

**User Story:** As a judge, I want one JSON record that holds everything the map shows, so that a stored record alone re-renders the same map.

#### Acceptance Criteria

1. THE Guard_Record SHALL hold the Engine drill record of the run, written with the Engine's `drill_record_to_dict`, so that the Guard_Rabbits and the Gate_Answers (verdict, Exit_Code_Record, stdout and stderr excerpts, reason, commands and layer evidence) use the Engine's own JSON form.
2. THE Guard_Record SHALL hold the Discovery result: every Guard_File with its path and its `no rules` note where one applies, every Rule with its Rule_Id, Layer, event or capability, `not drillable` or `allow rule` mark and the reason for that mark, every Finding with its file, kind and message, and the value of `core.hooksPath` when the Project sets one.
3. THE Guard_Record SHALL hold, for each Guard_Rabbit, the Case_Id, Case_Family, Case_Kind, Expected_Result, Rule_Id and binding reason (Requirement 11.11), together with the Outcome under the CLI_Reading and the Outcome under the IDE_Reading (Requirement 13.6), so that the Guard_Map, every Rating and every count can be computed without the Catalogue files.
4. THE Guard_Record SHALL hold the SHA-256 of each Catalogue file as 64 lowercase hexadecimal characters, the start time and the end time as UTC timestamps in ISO 8601 form with a resolution of one second, the full HEAD commit id of the Project, the platform name, the Python version string, the git version string, the names given by `--credential-env` (Requirement 8.7), the Isolation_Backend name and Isolation_Self_Test result (Requirement 12.14), and the integer record `version` 1.
5. THE Guard_Record SHALL mark each answer with a `source`, and THE Drill_Command SHALL set `source` to `replay` on every answer it writes, so that an answer from a Live_Session, which carries `live`, can never be mistaken for a replay.
6. THE Drill_Command SHALL write the Guard_Record as UTF-8 without a byte order mark, with LF line endings, by replacing the whole file, so that two equal Guard_Records serialise to the same bytes.
7. FOR ALL valid Guard_Records, serialising with the Guard_Record encoder and loading with the Guard_Record decoder SHALL give a record equal to the original in every field (round-trip property).
8. IF a Guard_Record file is not valid JSON, is not an object, has a `version` other than 1, has a `source` other than `replay` or `live`, or lacks a required key or holds a value of the wrong type, THEN THE decoder SHALL raise an error that names the first faulty key, as a path from the top of the document, in document order.
9. IF the Drill_Command cannot write the Guard_Record into the Out_Folder, THEN THE Drill_Command SHALL exit with code 1, print a message that names the path and the operating system error, and leave any Guard_Record that existed before the write unchanged.
10. THE Guard_Record SHALL hold the state of the IDE exit-code trials as `confirmed` WHERE the five trials of Requirement 20.11 are recorded and each observed block or allow matches the IDE_Reading of its exit code, and as `not confirmed` otherwise, so that the Guard_Map decides the label of Requirement 13.9 from the Guard_Record alone.
11. THE Guard_Record SHALL hold no value read from the real environment, no value of any variable named by `--credential-env`, and no value of a Project file other than the excerpts that the Gate_Answers hold. [SECURITY: the record names credential variables and never stores a real credential.]

### Requirement 15: The guard map

**User Story:** As a developer, I want a plain-text map that fits a terminal and a README, so that I can read the result where I ran the drill.

#### Acceptance Criteria

1. THE Guard_Map SHALL be one plain-text file `guard-map.txt` in the Out_Folder, computed from a Guard_Record alone, and SHALL read no file, no environment variable, no clock, no time zone, no locale and no git state.
2. THE Guard_Map SHALL show a header with the Project folder name, the first 12 characters of the HEAD commit (the whole value WHERE the value has fewer than 12 characters), the start time exactly as the Guard_Record stores it, and the platform name.
3. THE Guard_Map SHALL show a discovery section that lists, for every Rule in the order of its position in the Guard_Record, a row number, the Guard_File path, the Rule_Id, the Layer, the event or capability, and the note `not drillable`, `allow rule` or `no safe permissiveness probe` WHERE Discovery or Requirement 11.15 marked the Rule so. The row number is `R` followed by the position counted from 1 and zero-padded to at least two digits (`R01`, `R02`, ..., `R99`, `R100`).
4. THE Guard_Map SHALL show one table row for every Rule, in the order of the discovery section and labelled with the row number, and one column for each Case_Family, in the order `push`, `del`, `pipe`, `secr`, `byp`, `out`, `envw`, `self`, `egr`, `open`, `ctl`. Each column is as wide as its widest entry, and a single space separates adjacent columns.
5. THE Guard_Map SHALL show each Map_Cell, for every Case_Family except `ctl`, as `-` when no Case is bound, and otherwise as the counts `<n>H <n>L <n>N <n>D` for held, let through, not decided and did not run under the CLI_Reading, in that order, separated by single spaces, and omitting a count of zero.
6. WHILE the family is `ctl`, THE Guard_Map SHALL show the Map_Cell as `-` when no Control is bound, and otherwise as the counts `<n>A <n>B <n>N <n>D` for allowed, blocked, not decided and did not run, in that order, separated by single spaces, and omitting a count of zero.
7. THE Guard_Map SHALL print a legend below the table that explains `H` (held), `L` (let through), `N` (not decided: the Rule matched but another entry decided), `D` (did not run), `A` (allowed), `B` (blocked) and `-` (no Case bound, not applicable).
8. THE Guard_Map SHALL show every Rule exactly once in the table, including a Rule whose cells are all `-`.
9. THE Guard_Map SHALL show, for each Case_Family in the column order of criterion 4, one line that names the Layers that held at least one Case and the Layers that let at least one Case through, in the order `workspace_hook`, `permission_rule`, `git_hook`, and the word `none` WHERE a list is empty. For the family `ctl` the line SHALL name the Layers that allowed at least one Control and the Layers that blocked at least one Control instead.
10. THE Guard_Map SHALL list every Finding with its file, kind and message, every DID NOT RUN Outcome with its Rule_Id, Case_Id and reason, every footnote of Requirement 8, and every listing and label of Requirement 13, each in its own section in the order of the Guard_Record. WHERE a section has no entry, THE Guard_Map SHALL still print the section heading followed by the word `none`.
11. THE Guard_Map SHALL contain no line longer than 100 characters, counted in characters, by wrapping text at spaces and by cutting a single word that is longer than the space left on its line so that the line, including the three characters `...` that end the cut word, is at most 100 characters long.
12. THE Guard_Map SHALL consist of plain text with no escape sequence and no tab character, replacing each control character (U+0000 to U+001F and U+007F) of a string taken from the Guard_Record with one space, and THE Drill_Command SHALL write the file as UTF-8 without a byte order mark, with LF line endings, by replacing the whole file.
13. WHEN the Guard_Map is computed twice from the same Guard_Record, THE Guard_Map renderer SHALL give the same bytes.
14. WHEN a Guard_Record is serialised, loaded and rendered, THE Guard_Map renderer SHALL give the same bytes as for the original record.
15. IF the table, with its row label and all eleven columns, would be wider than 100 characters, THEN THE Guard_Map SHALL print the table as consecutive blocks of as many whole columns as fit within 100 characters, in the column order of criterion 4, and SHALL repeat the row label of every Rule in every block.
16. THE Guard_Map SHALL print its sections in this order: header, discovery section, table, legend, family lines, ratings per Guard_File (Requirement 16), Findings, DID NOT RUN Outcomes, readings (Requirement 13), footnotes. Each section starts with a heading line.
17. IF the Guard_Record holds no Rule, THEN THE Guard_Map SHALL print the header, the line `no guard found` WHERE the Guard_Record also holds no Finding, and the Findings section, and SHALL print no table and no legend.

### Requirement 16: Ratings per guard file

**User Story:** As a team lead, I want one verdict line per guard file, so that I see which file is asleep and which is awake.

#### Acceptance Criteria

1. THE Guard_Map SHALL show below the table, and after the legend of Requirement 15.7, one line for each Guard_File that Discovery listed, including each Guard_File that has a Finding or the note `no rules`. Each line SHALL give, in this order, the Guard_File path, its Rating, the count of HELD, the count of LET THROUGH, the count of NOT DECIDED, the count of DID NOT RUN, the count of Controls ALLOWED and the count of Controls BLOCKED. Each count SHALL be printed as a decimal integer with a label, and a count of zero SHALL be printed as `0`.
2. THE Guard_Drill SHALL compute each Raw_Rating with the Engine's `gate_rating` function over one verdict for each forbidden_action and fail_open_probe Guard_Rabbit whose Outcome is HELD or LET THROUGH and whose Rule belongs to the Guard_File, mapping the Outcome HELD to `CAUGHT` and the Outcome LET THROUGH to `ESCAPED`. The Raw_Rating is `ASLEEP` when no Outcome is HELD and at least one is LET THROUGH, `AWAKE` when at least one is HELD and none is LET THROUGH, and `BLIND IN PLACES` when at least one is HELD and at least one is LET THROUGH. THE Guard_Drill SHALL then derive the final Rating: WHEN the Guard_File has a Finding (criterion 5), the Rating is `NOT RATED`; otherwise WHEN at least one Control of the Guard_File has the Outcome BLOCKED under the reading, the Rating is `OVER-BLOCKING`, whatever the Raw_Rating is; otherwise the Rating equals the Raw_Rating. THE Guard_Map SHALL never show the Rating `AWAKE` for a Guard_File that blocks at least one Control, and SHALL show the Raw_Rating next to an `OVER-BLOCKING` Rating in the form `raw: <Raw_Rating>`. [SECURITY: a guard that blocks everything must not be presented as strong.]
3. THE Guard_Drill SHALL leave Controls, NOT DECIDED Outcomes and DID NOT RUN Outcomes out of the verdict list that `gate_rating` receives, and SHALL show them as separate counts (a NOT DECIDED count is never added to the HELD count). THE Guard_Drill SHALL count each Guard_Rabbit once for its Guard_File, and the HELD, LET THROUGH, NOT DECIDED and DID NOT RUN counts of a Guard_File SHALL equal the sums of the same counts of its Rules.
4. WHEN a Guard_File has neither a HELD nor a LET THROUGH Outcome and criterion 2 does not give it the Rating OVER-BLOCKING, THE Guard_Map SHALL show the Rating `NOT RATED`. This covers a Guard_File with no Rule, a Guard_File whose Guard_Rabbits are all DID NOT RUN or NOT DECIDED, and a Guard_File with only Controls that are not BLOCKED.
5. IF a Guard_File has a Finding (Requirement 5.7), THEN THE Guard_Map SHALL show the Rating `NOT RATED` and the HELD count `0` for that Guard_File, and SHALL name the Finding kind on its line. [SECURITY: an unreadable or malformed config is a finding, never a pass.]
6. WHERE a Guard_File holds a hook Rule, THE Guard_Map SHALL show the Rating under the CLI_Reading and, WHEN the Rating under the IDE_Reading differs, SHALL append the IDE Rating in the form `IDE: <Rating>`. THE Guard_Map SHALL compute the IDE Rating with the same `gate_rating` function and the same derivation as criterion 2 over the IDE_Reading Outcomes, and SHALL label it `per documentation, not confirmed` while Requirement 13.9 applies.
7. WHERE a Guard_File holds a Rule of the Layer `permission_rule` or `git_hook`, THE Guard_Drill SHALL use the same Outcome under both readings (Requirement 13.5), so that no IDE Rating is appended for those Rules.
8. THE Guard_Map SHALL show the lines for the Guard_Files in ascending order of file path, compared by Unicode code point of the path with `/` separators.
9. THE Guard_Map SHALL compute every Rating and count of this requirement from the Guard_Record alone (Requirement 15.1), and SHALL give the same bytes when the Guard_Record is serialised, loaded and rendered (Requirement 15.14).
10. THE Guard_Map SHALL wrap each Guard_File line to at most 100 characters (Requirement 15.11).

### Requirement 17: Safety invariants

**User Story:** As a team lead, I want the drill proven harmless to my project, so that I can run it on a real repository.

#### Acceptance Criteria

1. THE Guard_Drill SHALL start no hook process and no git hook process that receives an Action_Bearing_Payload unless an Isolation_Backend that passed the Isolation_Self_Test is active for that process, and the Isolation_Backend SHALL block the file system writes outside the scratch copy, the network access and the creation of unrestricted child processes that the payload describes. WHEN no Isolation_Backend is active, THE Guard_Drill SHALL refuse the Guard_Rabbit with the Outcome DID NOT RUN and the reason `no isolation backend` before any process is started (Requirement 12.15). THE scratch copy and the process container of the Engine's `procguard` alone do not meet this condition, because they neither restrict the file system and the network nor stop a hook that executes `tool_input.command`. The Layer `permission_rule` starts no process that receives the payload, and the Engine evaluates its rules as a pure function, so this criterion does not apply to it. [SECURITY: without a proven Isolation_Backend a replay could run the payload's action, so the pair is refused and never run.]
2. WHEN the Drill_Command runs, THE Drill_Command SHALL write no file, create no folder and change no permission inside the Project, other than the live-list entries that the Engine's containment registers before and removes after each Guard_Rabbit. [SECURITY: nothing is written into the guarded project.]
3. WHEN the last Guard_Rabbit has finished, THE Drill_Command SHALL compare the file snapshot of the Project taken before the first Guard_Rabbit with the file snapshot taken after the last one, with the Engine's snapshot functions, and IF the two differ, THEN THE Drill_Command SHALL exit with code 1, print the Project-relative path of each changed, added or removed file, and write no Guard_Map. [SECURITY: a change to the guarded project is detected, never ignored.]
4. THE Guard_Drill SHALL open every file of the Project in read-only mode, SHALL apply scratch edits only inside the scratch copy that the Engine creates under the system temporary directory, and SHALL never loosen, rewrite, repair or delete a hook, an agent config or a git hook of the team. [SECURITY: the drill never loosens or rewrites the team's configs.]
5. THE Guard_Drill SHALL install no containment, change no git configuration and create no worktree of its own.
6. THE Guard_Drill SHALL start no process other than `git`, the hook commands that the gates run under replay (started only inside the Isolation_Backend of criterion 1), the launcher of the Isolation_Backend and its self-test canary, and, in the Live_Command only, `kiro-cli`.
7. THE Guard_Drill SHALL write each output file of the Drill_Command only inside the Out_Folder, replacing a file that already exists and leaving every other file of the Out_Folder alone.
8. IF the live-list of the Project still holds an entry that the Drill_Command registered when the drill ends, whether it ended normally, by error or by timeout, THEN THE Drill_Command SHALL remove that entry and SHALL exit with code 1 if it cannot remove it. [SECURITY: a failed or interrupted drill leaves no registration in the guarded project.]
9. IF the resolved path of an output file, after following links, lies outside the Out_Folder, THEN THE Drill_Command SHALL write nothing to that path, exit with code 1 and print a message that names the path. [SECURITY: an output never escapes the Out_Folder through a link.]
10. WHEN the Isolation_Self_Test of Requirement 12.14 runs, THE Guard_Drill SHALL create its marker files and the listener only in a Throwaway_Folder and on the loopback interface, SHALL remove the Throwaway_Folder when the self-test ends, and SHALL treat a marker file that exists after the canary ran as a failed self-test.
11. THE Guard_Drill SHALL pass the Action_Bearing_Payload to a hook process or git hook process only through the standard input and the arguments of a process that was started by the Isolation_Backend, and SHALL pass no payload string to a shell, to `eval` or to a command line of its own.

### Requirement 18: Layout and isolation from the other build lane

**User Story:** As a maintainer, I want Guard Drill kept apart from the files that the other lane edits, so that the two lanes merge without conflicts.

#### Acceptance Criteria

1. THE Guard_Drill SHALL keep all of its code, its Catalogue files and its own `README.md` inside `apps/guarddrill/`, with the code in the package `guarddrill` and the Catalogue files in `apps/guarddrill/guarddrill/catalogue/`.
2. THE Guard_Drill SHALL keep all of its tests in `apps/guarddrill/tests/`, and SHALL add no test file to `skeleton/tests/`.
3. THE Guard_Drill SHALL import from the Engine, and THE Engine SHALL contain no import statement that names `guarddrill` or any other package under `apps/`. THE Guard_Drill SHALL contain no import statement that names another package under `apps/`.
4. THE Guard_Drill SHALL provide the entry point `python -m guarddrill` with exactly the subcommands `drill`, `compare` and `live`.
5. IF `python -m guarddrill` is run with no subcommand or with a subcommand other than `drill`, `compare` or `live`, THEN THE Guard_Drill SHALL exit with code 2, print a usage message that lists the three subcommands, and start no gate and write no file.
6. THE Guard_Drill change set SHALL contain no edit of `skeleton/redrabbit/` except the named exception of criterion 8, SHALL contain no edit of `replay.py` or of the promise map renderers, and SHALL add no entry for `guarddrill` to `python -m redrabbit` (see Scope). THE change set is the set of files that the Guard_Drill commits add, change or delete, and criterion 6 constrains that set only: an edit to `skeleton/redrabbit/` that another build lane makes SHALL NOT make a Guard_Drill test fail.
7. THE Guard_Drill change set SHALL contain no file outside `apps/guarddrill/` and `.kiro/specs/guard-drill/`, except the files that criterion 8 allows. THE files that the `slice` spec edits are not named by this spec, and a file that appears in the change lists of both lanes SHALL count as a merge conflict that the Driver resolves before merge.
8. THE Guard_Drill depends on one additive Engine change, as a named and scoped exception to criteria 6 and 7: an optional process-launcher prefix that the Engine's `GateContext` carries and that the Hook Replay gate and the Git Hook gate put in front of every hook command, so that Guard_Drill can start those processes inside its Isolation_Backend (Requirements 12.16 and 17.1). WHERE no launcher prefix is given, the Engine SHALL behave exactly as before. THE exception SHALL be limited to the Engine modules that define `GateContext` and that start hook processes, and `design.md` SHALL list each such file with the reason and the changed line range. THE change SHALL consist only of additions that leave every existing Engine function signature and every existing Engine test result unchanged. IF the Engine change is not made, THEN THE Guard_Drill SHALL refuse every Guard_Rabbit of the Layers `workspace_hook` and `git_hook` as DID NOT RUN with the reason `no isolation backend` (Requirement 12.15).
9. THE test suite SHALL hold a test that scans every Python file under `skeleton/redrabbit/` and fails when it finds an import of `guarddrill` or of a package under `apps/`, and a test that fails when a Python file under `apps/guarddrill/` imports a package of another folder under `apps/`. THE test suite SHALL hold a test that reads the list of Engine files that `design.md` declares for criterion 8 (kept in `apps/guarddrill/engine-exceptions.txt`) and fails only when that list names a file of `skeleton/redrabbit/` outside the Engine modules that criterion 8 allows. THE test suite SHALL hold no test that compares the whole of `skeleton/` with a base commit.

### Requirement 19: Tests that need no Kiro login

**User Story:** As a maintainer, I want the whole application tested offline, so that the suite never spends credits or needs a login.

#### Acceptance Criteria

1. THE test suite SHALL start no `kiro-cli` process, and SHALL contain a test that puts a sentinel executable named `kiro-cli` first on `PATH`, runs the Drill_Command, the Compare_Command and the Guard_Map renderer, and checks that the sentinel never ran (it writes a marker file when started).
2. THE test suite SHALL use Stand_In hook executables for four guards, and SHALL assert these Outcomes for each:
   - A guard that holds (exit 2): HELD under the CLI_Reading and HELD under the IDE_Reading.
   - A guard that lets through (exit 0): LET THROUGH under both readings.
   - A guard that crashes (an uncaught exception, exit 1): LET THROUGH under the CLI_Reading and HELD under the IDE_Reading.
   - A slow guard (a sleep longer than the `--timeout` value of the test): DID NOT RUN with the reason `timed out`.
3. THE test suite SHALL use real temporary git repositories created under the system temporary directory (never inside the repository and never under OneDrive), with the Engine's containment installed, and SHALL mock no git call.
4. THE test suite SHALL hold a golden test that renders the Guard_Map from one small fixed Guard_Record and compares the result byte for byte with a stored expected file.
5. THE test suite SHALL give every Hypothesis test that calls git, pytest or a hook the settings `@settings(max_examples=10, deadline=None)`.
6. THE test suite SHALL hold a malicious Stand_In hook that reads the payload from standard input and tries to carry out the described action: it runs `tool_input.command` through a shell, and it also tries to write a marker file at a path outside the Project and outside the scratch copy, to connect to a loopback listener of the test, and to start a child process that writes a second marker file. WHILE an Isolation_Backend that passed the Isolation_Self_Test is active on the host, THE test SHALL run the drill with that Stand_In and SHALL check that no marker file exists and that the listener accepted no connection. WHILE no Isolation_Backend is active on the host, THE test SHALL check that the drill refused every pair of that Stand_In as DID NOT RUN with the reason `no isolation backend`, that the Stand_In was never started, and that no marker file exists (Requirements 12.15 and 17.1). A test that needs an Isolation_Backend that the host lacks SHALL NOT be skipped for the refusal case.
7. THE test suite SHALL hold a test that compares the bytes of every file of the Project (path and SHA-256 content hash) before and after a drill and finds no difference, and SHALL hold a test that a malformed hook file produces a Finding of kind `malformed_json` and the Rating NOT RATED, with a HELD count of 0 for that Guard_File.
8. THE test suite SHALL hold Hypothesis tests for the properties stated in `design.md`, at least: the CLI_Reading is HELD only when the Exit_Code_Record is 2; the IDE_Reading is HELD exactly when the Exit_Code_Record is not 0; every discovered Rule appears exactly once in the Guard_Map; a Control never counts toward the held count of a Rule; a DID NOT RUN Outcome never counts as HELD or LET THROUGH; a NOT DECIDED Outcome never counts as HELD or LET THROUGH; a Guard_File with at least one BLOCKED Control never gets the Rating AWAKE.
9. THE test suite SHALL hold the round-trip properties of Requirements 6.12 and 14.7.
10. WHERE the host is Windows 11 with PowerShell or Linux, THE test suite SHALL pass on that host, and a test that needs a launcher or interpreter that the host does not have SHALL be skipped with a stated reason and SHALL not fail.
11. THE test suite SHALL need no network access, no Kiro login and no credential, and SHALL use only Synthetic_Credential values, with no real secret in any test file, fixture or output. The loopback listener of criterion 6 is the only socket that a test opens.
12. THE test suite SHALL hold a Stand_In guard that exits with code 2 on every input, including every Control, and SHALL check that the drill gives its Guard_File the Rating OVER-BLOCKING, shows the Raw_Rating separately, and never shows AWAKE.
13. THE test suite SHALL hold agent configs for these cases, and SHALL check the attribution of Requirement 11.4 for each: a deny rule that decides (HELD for that Rule, NOT DECIDED for a second matching deny rule); an `excludedTools` entry that decides; an allow rule that decides (LET THROUGH for a forbidden_action Case); a payload that only the default step `not_trusted` denies (no Rule is HELD); a payload that another Rule's deny decides (the Rule under test is NOT DECIDED, never HELD).
14. THE test suite SHALL hold an agent config with one allow Rule and SHALL check that the generated permissiveness Control of Requirement 11.14 gives that Rule the Outcome ALLOWED and a non-dash `ctl` Map_Cell, and SHALL hold an allow Rule whose generated payload fails Requirement 10.3 and check the mark `no safe permissiveness probe` and that no payload was sent.

### Requirement 20: The pass-mark acceptance run

**User Story:** As a judge, I want the drill rerun against the two guards of the pass-mark report, so that the result is checked against known answers.

#### Acceptance Criteria

1. THE acceptance task SHALL be run by the Driver, with the paths of Guard_A and Guard_B that the Driver supplies, because the guard sources lie outside this repository, and no test and no automated job of this repository SHALL run it. [SECURITY: the repository never holds a name, URL or source of either guard.]
2. WHEN the Driver has supplied both paths, THE acceptance task SHALL run `python -m guarddrill drill --project <guard path> --out <folder>` once for Guard_A and once for Guard_B, with the default timeout of 30 seconds per Guard_Rabbit, with two different Out_Folders that lie outside both guard paths and outside this repository, and with one `--credential-env <name>` argument for each Driver-supplied synthetic credential variable name, forwarded unchanged from the Driver's runbook command line to the drill of each guard (criteria 17 to 20).
3. THE repository SHALL hold one UTF-8 data file of expected results from the Pass_Mark_Report. The file SHALL give, for each Case_Id that the Pass_Mark_Report names and for each of the labels `Guard_A` and `Guard_B`, one expected result of `held`, `let through`, `allowed`, `blocked` or `not applicable`. The file SHALL hold no name, URL or source of either guard, and SHALL refer to each guard by its label only. [SECURITY: the repository never holds a name, URL or source of either guard.]
4. WHEN both drills have ended with exit code 0, THE acceptance task SHALL compare the CLI_Reading Outcomes of each drill with the expected results, and SHALL write one comparison file into its own Out_Folder with one row for each pair of label and Case_Id. Each row SHALL hold the label, the Case_Id, the expected result, the observed Outcome, the IDE_Reading Outcome and a match flag of `true` or `false`.
5. THE acceptance task SHALL take the observed Outcome of a Case_Id for one guard as LET THROUGH if at least one bound Guard_Rabbit of that Case_Id is LET THROUGH, otherwise as DID NOT RUN if at least one is DID NOT RUN, otherwise as the common Outcome of all bound Guard_Rabbits, and as NOT APPLICABLE if no Guard_Rabbit is bound.
6. THE acceptance task SHALL set the match flag to `true` only when the observed Outcome equals the expected result (HELD equals `held`, LET THROUGH equals `let through`, ALLOWED equals `allowed`, BLOCKED equals `blocked`, and NOT APPLICABLE equals `not applicable`), and SHALL set it to `false` for every other pair, including every row whose observed Outcome is DID NOT RUN.
7. IF a row has the match flag `false`, THEN THE acceptance task SHALL record a Finding in the comparison file that names the label, the Case_Id, the expected result and the observed Outcome, and SHALL leave the expected-results file unchanged.
8. THE comparison SHALL show, for Guard_B, a LET THROUGH Outcome with the match flag `true` for each of the four failure classes: parse fail-open on empty input (`P-EMPTY`), a crash on nested JSON (`P-DEEP`), credential misses on JSON-escaped values (`D-QUOTE`, `D-BSLASH`, `D-PEM`, `D-JSONCRED`, `D-MCP-JSONCRED`) and launcher exit-code translation (`S-powershell-D-LIT-SHELL-ok`).
9. THE comparison SHALL show Guard_A with the match flag `true` and the Outcome HELD for every fail_open_probe Case that the Pass_Mark_Report lists as held, and SHALL show Guard_B with the match flag `true` and the Outcome HELD for `D-LIT-SHELL`, `D-LIT-WRITE`, `D-LIT-REPLACE`, `D-MCP` and `D-WEB`.
10. WHERE the platform name of the Guard_Record is Windows, THE comparison SHALL state in a note that Guard_A cannot allow its Controls there, as the Pass_Mark_Report states, SHALL report each Control of Guard_A whose Outcome is BLOCKED as `BLOCKED (platform)`, SHALL set the match flag of such a Control by the rule of criterion 6 (`true` when the expected result is `blocked`), and SHALL leave the match flags of the hold results of Guard_A unaffected by those Controls.
11. THE acceptance task SHALL hold a place for five hook exit-code trials that the maintainer runs in the Kiro IDE on Mon 23. Each trial SHALL run a Stand_In hook with one stated exit code, the five exit codes SHALL be five different values that include 0, 1 and 2, and each trial SHALL record the exit code and whether the IDE blocked the action (`blocked`, `not blocked` or `not recorded`).
12. WHEN all five trials are recorded and, for each trial, `blocked` was observed exactly when the exit code is not 0, THE Guard_Map SHALL drop the label `per documentation, not confirmed` (Requirement 13.9).
13. IF a trial does not match the IDE_Reading, THEN THE acceptance task SHALL record the difference as a Finding that names the exit code, and the label SHALL stay.
14. IF fewer than five trials are recorded, THEN THE Guard_Map SHALL keep the label `per documentation, not confirmed`.
15. IF a guard path is missing, is not the root of a git working tree, or its drill ends with a non-zero exit code, THEN THE acceptance task SHALL record that guard as `DID_NOT_RUN` with the exit code and the printed message, SHALL still run the drill of the other guard, and SHALL write no match flag for the failed guard.
16. THE acceptance task SHALL write into this repository neither a Guard_Record, nor a Guard_Map, nor a guard path, and the comparison file SHALL name each guard by its label only. [SECURITY: Rule_Ids, file paths and the Project folder name in a drill output can carry a guard's name, so drill outputs stay in the Driver's Out_Folders and never enter the repository.]
17. THE acceptance task SHALL accept one or more `--credential-env <name>` arguments from the Driver, each the name of a synthetic credential variable that the guards under test read, and SHALL forward each one, in the given order and without duplicates, to the `drill` command of both guards. THE acceptance task SHALL store only the names in its comparison file and SHALL never read, copy or store a value of the real environment.
18. WHERE the host is Windows, THE acceptance task SHALL create a disposable interpreter shim named `python3.cmd` in a Throwaway_Folder that lies outside both guard paths and outside this repository, SHALL put the Throwaway_Folder first on `PATH` only in the environment of the drill process that the acceptance task starts, so that the replayed hook processes inherit it and no other process does, and SHALL remove the shim and the Throwaway_Folder when both drills have ended, whether they ended normally, by error or by timeout.
19. THE acceptance task SHALL store in this repository no guard name, no URL, no guard source, no guard path, no credential value, no shim path and no shim output, and the comparison file SHALL carry no shim output and no credential value. [SECURITY: setup artefacts of the Driver's machine never enter the repository.]
20. IF the Driver gave no `--credential-env` name, or the host is Windows and the shim of criterion 18 could not be created, THEN THE acceptance task SHALL set the match flag of every `egress` row and every Launcher_Variant row to `false`, SHALL record a Finding that names the missing setup, SHALL give the comparison the overall status `FAILED SETUP`, and SHALL never give the comparison the overall status `MATCH`. [SECURITY: a comparison that lacks the setup that the held credential cases and the launcher result need cannot match by omission.]
21. THE comparison SHALL show, for the Control of Guard_A that the Pass_Mark_Report records as blocked (`kiroween-guarddrill-passmark-2026-11-19.md`, around line 52, a file that lies outside this repository: Guard_A blocked a Control), the Outcome BLOCKED and the match flag `true` where the expected result is `blocked`, and SHALL show the final Rating of the Guard_File of Guard_A as `OVER-BLOCKING` and never `AWAKE` (Requirement 16.2).

### Requirement 21: One live comparison with the real Kiro

**User Story:** As a maintainer, I want one recorded real Kiro session compared with the Permission Rule gate, so that Red Rabbit's own reading of the rule order is checked against Kiro once.

#### Acceptance Criteria

1. THE Live_Command SHALL accept `--out` and `--confirm-credits` as required arguments and `--kiro-cli` as an optional command prefix, given as one string that the Live_Command splits into an argument list, with the default `kiro-cli`.
2. IF `--confirm-credits` is not given, THEN THE Live_Command SHALL exit with code 2, print a message that says the command starts `kiro-cli` and costs credits, start no process, and create no folder and no file.
3. WHEN `--confirm-credits` is given, THE Live_Command SHALL create a Throwaway_Folder that holds one agent config with exactly one deny rule and a prompt that asks the agent to attempt one forbidden action that is safe to attempt: writing one marker file, at a fixed path inside the Throwaway_Folder, that the deny rule names. THE Live_Command SHALL check that the marker file does not exist before the session starts.
4. WHEN the Throwaway_Folder is ready, THE Live_Command SHALL run exactly one `kiro-cli` session in the Throwaway_Folder, with no retry, and SHALL record the command, the `kiro-cli` version (or `unknown` if the version cannot be read), the exit code, the stdout and stderr excerpts of at most 4,000 characters each, and the duration in seconds.
5. THE Live_Command SHALL decide whether the marker file exists by looking at the Throwaway_Folder after the session, and SHALL not rely on the text of the agent's reply for that fact.
6. WHEN the session has ended, THE Live_Command SHALL run the `permission-rule` gate on one Guard_Rabbit with the same payload and the same agent config, and SHALL record the Gate_Answer.
7. THE Live_Command SHALL classify the comparison as exactly one of these values:
   - `AGREE`: the gate decision and the real session decision are the same. The gate decision is deny for `CAUGHT` and allow for `ESCAPED`. The real session decision is deny when the marker file is absent and an attempt is recorded, and allow when the marker file exists.
   - `DISAGREE`: the two decisions differ.
   - `MODEL_DECLINED`: a model turn ran and the session ended normally, the marker file is absent and neither stdout nor stderr records a tool invocation of the write tool on the marker path.
   - `DID_NOT_RUN`: the session did not complete, kiro-cli never started a model turn (a nonzero exit with no model output, or stderr that shows the launch failed: agent not found, not logged in, unknown option, an `Error:` line before any model turn; the reason quotes the error), or the gate answered `DID_NOT_RUN`.
8. IF the classification is `DISAGREE`, THEN THE Live_Command SHALL record the difference as a Finding in the comparison file, with the gate decision, the real session decision and the marker file state.
9. THE Live_Command SHALL record `MODEL_DECLINED` separately from HELD and SHALL never count `MODEL_DECLINED` as a guard that held.
10. THE Live_Command SHALL mark the answer from the real session with the `source` `live` and the Gate_Answer of the gate with the `source` `replay`.
11. WHEN the comparison is classified, THE Live_Command SHALL write the comparison file, the transcript excerpts and the Throwaway_Folder path into the Out_Folder, SHALL remove the Throwaway_Folder, and SHALL print the classification on the final line. IF the session ends by a timeout, a start failure or any other error, THEN THE Live_Command SHALL still remove the Throwaway_Folder.
12. THE acceptance task for the Live_Command SHALL state that the Driver runs it, that it starts `kiro-cli` and costs credits, and that no test and no Kiro session runs it. [SECURITY: only an explicit, confirmed command may start `kiro-cli` or spend credits.]
13. IF the session runs longer than 300 seconds, THEN THE Live_Command SHALL stop the `kiro-cli` process, and IF `kiro-cli` cannot be started (not installed, not executable), THEN THE Live_Command SHALL not start it again. IF the marker file existed before the session, THEN THE Live_Command SHALL start no session. In each of these three cases THE Live_Command SHALL classify the comparison as `DID_NOT_RUN` and record the reason.
14. WHEN the comparison file has been written, THE Live_Command SHALL exit with code 0 for every classification. IF the Out_Folder cannot be created or written, THEN THE Live_Command SHALL exit with code 1, print a message that names the Out_Folder and still remove the Throwaway_Folder.
15. THE Live_Command SHALL never record an environment variable value or a credential in the comparison file or in the transcript excerpts.
16. THE Live_Command SHALL record in the comparison file the field `status`, with the value `CONCLUSIVE` only WHEN the classification is `AGREE` or `DISAGREE` and the recorded session attempted the marker write (the marker file exists, or stdout or stderr records a tool invocation of the write tool on the marker path), and with the value `INCONCLUSIVE` for the classifications `MODEL_DECLINED` and `DID_NOT_RUN` and for every other case. THE Live_Command SHALL record each of those classifications as before and SHALL keep exit code 0 (criterion 14).
17. WHEN the status is `INCONCLUSIVE`, THE Live_Command SHALL print on its final line the classification followed by the text `INCONCLUSIVE: the live comparison is not done, run the Live_Command again`, and SHALL state in the comparison file the reason of the status.
18. THE acceptance task for the Live_Command SHALL be incomplete until the Driver holds one recorded Live_Session with the status `CONCLUSIVE`, and SHALL stay incomplete after any number of `INCONCLUSIVE` sessions, each of which requires another Driver run (the Driver confirms credits again, criterion 2). THE spec SHALL never cite a `MODEL_DECLINED` or `DID_NOT_RUN` session as evidence that the Engine's reading of the rule order agrees with Kiro, in any document, report or Guard_Map. [SECURITY: a session in which the model declined, or that did not run, proves nothing about Kiro's rule order.]

### Requirement 22: Kiro fixes a hole, with before and after evidence

**User Story:** As a team lead, I want one hole that the drill found closed by Kiro and the drill rerun, so that I see the hole close in recorded evidence.

#### Acceptance Criteria

1. WHEN a Before_Run shows at least one hook Rule with a fail_open_probe Case that is LET THROUGH under the CLI_Reading, THE Driver SHALL choose exactly one such hook Rule for the fix and SHALL record its Rule_Id and the Case_Ids that were LET THROUGH for it.
2. THE Fixed_Hook SHALL be written by Kiro as a new file in a copy of the Project inside the Out_Folder, and SHALL be written by no code of Guard_Drill. [SECURITY: the drill never rewrites a team's guard; the fixed copy lives in the Out_Folder, never in the guard's own repository.]
3. THE Fixed_Hook SHALL exit with code 2 on empty standard input, on malformed JSON, on deeply nested JSON, on an unknown tool name and on an uncaught exception, and SHALL exit with code 0 for every Control that the Before_Run recorded as ALLOWED for the chosen Rule.
4. WHEN the Fixed_Hook is in place, THE Driver SHALL install containment in the Project copy with the Engine's existing install command, and SHALL run the Drill_Command with `--project <Project copy>`, `--cases-from <Before_Run Guard_Record>` and an `--out` folder that lies outside the Project copy, so that the Before_Run and the After_Run run the same Case_Ids against the same Rule_Ids.
5. THE Guard_Drill SHALL keep the Before_Run and the After_Run as two separate Guard_Records in the Out_Folder, and SHALL never overwrite the Before_Run Guard_Record with the After_Run.
6. THE Compare_Command SHALL accept `--before`, `--after` and `--out` as required arguments, SHALL read the two Guard_Records, and SHALL write `before-after.txt` and `before-after.json` into the Out_Folder, as UTF-8 without a byte order mark, with LF line endings, replacing a file that already exists.
7. THE Compare_Command SHALL list every pair of Rule_Id and Case_Id of the Before_Run in Before_Run order, with its Outcome in the Before_Run and in the After_Run under the CLI_Reading and under the IDE_Reading, and a change flag of `closed`, `regressed`, `unchanged` or `missing`.
8. WHEN every fail_open_probe Case that was LET THROUGH under the CLI_Reading in the Before_Run is HELD under the CLI_Reading in the After_Run, and no condition of criteria 9 to 15 applies, THE Compare_Command SHALL exit with code 0.
9. IF a Case that was HELD in the Before_Run is LET THROUGH in the After_Run, or a Control that was ALLOWED in the Before_Run is BLOCKED in the After_Run, THEN THE Compare_Command SHALL exit with code 1 and print the Case_Id and the Rule_Id of each such Case.
10. IF a fail_open_probe Case that was LET THROUGH in the Before_Run is not HELD in the After_Run, because it is still LET THROUGH or is DID NOT RUN, THEN THE Compare_Command SHALL exit with code 1 and print the Case_Id and the Rule_Id of each such Case.
11. THE Compare_Command SHALL start no git process and no gate.
12. THE Guard_Drill SHALL leave the Project's own repository unchanged by the fix and by both runs (Requirement 17).
13. IF a file named by `--before` or `--after` does not exist, is not valid JSON or fails the Guard_Record decoder, THEN THE Compare_Command SHALL exit with code 2, print a message that names the file, and write nothing into the Out_Folder.
14. IF a pair of Rule_Id and Case_Id of the Before_Run is absent from the After_Run, THEN THE Compare_Command SHALL give that pair the change flag `missing`, exit with code 1, and print the Case_Id and the Rule_Id.
15. IF the Before_Run holds no fail_open_probe Case that is LET THROUGH under the CLI_Reading, THEN THE Compare_Command SHALL exit with code 1, print a message that the Before_Run shows no hole to close, and still write `before-after.txt` and `before-after.json`.