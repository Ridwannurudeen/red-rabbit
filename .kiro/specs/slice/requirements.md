# Requirements Document

## Introduction

This spec adds the first end-to-end drill that a judge can watch. One command, `python -m redrabbit drill`, takes a project repository, a Kiro spec folder in that repository and a folder of stored rabbit diffs. The command runs every rabbit past the project's gates inside the existing containment and writes a drill record plus a promise map, as plain text and as one HTML file. A second command, `python -m redrabbit render`, re-renders both maps from a stored drill record.

The spec builds on `skeleton-core` (parser, records, worktree manager, seeded pytest gates, headcount, `replay`), `containment` (live list, git hooks, hardened gate environment, Job Object or process group, Kiro hook, `guarded_run`) and `gates` (the `Gate` protocol, `run_all_gates`, the reviewer gate, `gate_ratings`, `promise_map`). The engine pieces already exist. This spec wires them into one command and adds the two renderers.

### Background

- `redrabbit replay` loads stored diffs and runs the two pytest gates only. A drill needs the reviewer gate too, a mapping from each diff to the acceptance criterion that the diff breaks, and a readable report.
- The built-in reviewer (`REVIEWER()`) answers with one marker line per rabbit. A team that already owns a read-only Kiro reviewer agent answers in its own form. The sample B agent (`red-rabbit-sample-b/.kiro/agents/rr-reviewer.json`) ends its reply with `AGENT: rr-reviewer-v1` and then `VERDICT: PASS` or `VERDICT: BLOCK <path>:<line> <reason>`.
- `python -m redrabbit plant` already refuses to start `kiro-cli` without `--confirm-credits`: it prints the plan and exits 2. The Drill_Command had no such rule, although its default gates include `reviewer`, which starts `kiro-cli`. The MCP `drill` tool already requires `confirm_credits` for a call whose gates include `reviewer` (`wiring`, Requirement 4). Requirement 17 gives the command line the same rule, with one shared predicate for both.
- The reviewer gate runs in a clean base-commit worktree and receives the patch in its prompt. The pytest gates run in a worktree with the patch applied. No gate ever sees the witness test.
- `run_all_gates` records a planted rabbit only when a pytest gate planted it. A drill that selects the reviewer gate alone would therefore fail the headcount unless the record lists the unplanted rabbits as skipped (Requirement 5).

### Scope

In scope: the `drill` and `render` subcommands; the rabbit manifest; validation of every input before any gate runs; the use of a user's own reviewer agent with a read-only check; the verdict parser for both marker forms; the extension of the drill record; the text and HTML promise maps; the demo run against sample B.

Out of scope: a planter that writes rabbits, witness tests, the hardener, guard rabbits, Guard Drill, the hosted report and its "spot the rabbit" mode, installing containment, and any change to the promise parser or to the pytest gates.

## Glossary

- **Engine**: the `redrabbit` package in `skeleton/`.
- **Drill_Command**: the `drill` subcommand of `python -m redrabbit`.
- **Render_Command**: the `render` subcommand of `python -m redrabbit`.
- **Repo**: the git repository named by `--repo`.
- **Base_Commit**: the commit that `HEAD` of the Repo names when the Drill_Command starts, stored as its 40-character SHA.
- **Spec_Folder**: the folder named by `--spec`, a path inside the Repo that holds a Kiro spec.
- **Requirements_File**: the file `requirements.md` in the Spec_Folder, read from the Base_Commit with `git show`, never from the working tree.
- **Criterion**: one acceptance criterion of the Requirements_File as the Engine's `parse_requirements` returns it: an id (the bracket label such as `AC-3`, else the bare number), the verbatim text and the source line. The Criterion order is the order in the Requirements_File.
- **Rabbit_Folder**: the folder named by `--rabbits`. The folder holds `*.diff` files and `rabbits.json`.
- **Rabbit_Manifest**: the file `rabbits.json` in the Rabbit_Folder. The file is a JSON object with one key, `rabbits`, whose value is a list of Manifest_Entries.
- **Manifest_Entry**: an object with exactly three string keys: `diff` (a file name in the Rabbit_Folder that ends in `.diff`), `criterion` (a Criterion id) and `description` (a non-empty one-line text).
- **Rabbit_Id**: the file name of a diff without the `.diff` suffix. A Rabbit_Id matches `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`.
- **Out_Folder**: the folder named by `--out`, where the Drill_Command writes `drill-record.json`, `promise-map.txt` and `promise-map.html`.
- **Drill_Record**: the `DrillRecord` dataclass and its JSON form, extended by this spec with `criteria` and with the Reviewer_Identity fields.
- **Gate_Name**: one of `examples`, `full` or `reviewer`.
- **Credit_Gate**: a Gate_Name whose gate starts `kiro-cli`. The only Credit_Gate is `reviewer` (both the Built_In_Reviewer and a User_Reviewer). `examples` and `full` run pytest and start no `kiro-cli`.
- **Credit_Predicate**: the one Engine function `inputs.gates_spend_credits(gate_names)` that answers true if and only if the list of Gate_Names holds a Credit_Gate. It reads the names only: no `--kiro-cli` value, no environment variable and no file changes its answer.
- **Confirm_Credits_Flag**: the flag `--confirm-credits` of the Drill_Command.
- **Credit_Plan**: the text that the Drill_Command prints instead of running when credits are not confirmed (Requirement 17.5).
- **Credits_Line**: the last line of the Credit_Plan: `drill starts kiro-cli and costs credits. Nothing was started. Run it again with --confirm-credits to confirm.`
- **Built_In_Reviewer**: the reviewer agent that `agents.REVIEWER()` defines.
- **User_Reviewer**: a Kiro agent config in the Repo named by `--reviewer-agent`.
- **Agent_Config_Bytes**: the bytes of the User_Reviewer file at the Base_Commit, read with `git show`.
- **Read_Only_Check**: the pure function that decides whether Agent_Config_Bytes describe a read-only agent (Requirement 8).
- **Reviewer_Identity**: the part of the Drill_Record that names the reviewer used: kind (`built-in` or `user`), the config path and the SHA-256 of Agent_Config_Bytes for a User_Reviewer, the model if the config names one, and the trust flags.
- **Trust_Flags**: the tool names passed to the agent launch as `--trust-tools`, recorded as a list. The value is always `["read_file"]`.
- **Marker_Form**: the reply line `AGENT: red-rabbit-reviewer <rabbit_id> <CAUGHT|ESCAPED>: <reason>`.
- **Verdict_Form**: the reply line `VERDICT: PASS` or `VERDICT: BLOCK <path>:<line> <reason>`, where `<path>` has no whitespace, `<line>` is a decimal number and `<reason>` is non-empty.
- **Reply_Verdict**: the verdict that the reply parser derives from one agent reply for one rabbit: CAUGHT, ESCAPED or none. A reply with no Reply_Verdict is answered DID_NOT_RUN.
- **Cell**: the entry of the Promise_Map at one Criterion row and one gate column.
- **Cell_Label**: the text of a Cell: `caught`, `escaped`, `did not run`, `no rabbit`, or a count form for several answers (Requirement 12).
- **Gate_Line**: the one line below the table for one gate, with its rating and its counts.
- **Promise_Map**: the table of Criterion rows by gate columns, plus the Gate_Lines. The Text_Map and the Html_Map are its two renderings.
- **Text_Map**: the rendering of the Promise_Map as plain monospaced text. The file is `promise-map.txt`.
- **Html_Map**: the rendering of the Promise_Map as one self-contained HTML file. The file is `promise-map.html`.
- **Map_View**: the pure data structure that holds every value the two renderers print, computed from a Drill_Record alone.
- **Stand_In**: a small Python script that plays the reviewer agent in tests. No test starts `kiro-cli`.
- **Acceptance_Run**: the demo run of the Drill_Command against sample B (Requirement 16).

## Requirements

### Requirement 1: The drill subcommand

**User Story:** As a developer, I want one command that drills my pipeline, so that I do not assemble the engine pieces by hand.

#### Acceptance Criteria

1. THE Drill_Command SHALL accept `--repo`, `--spec`, `--rabbits` and `--out` as required arguments.
2. THE Drill_Command SHALL accept `--gates` as an optional list of Gate_Names, `--seeds` as an optional list of integers, `--reviewer-agent` as an optional path and `--kiro-cli` as an optional command prefix that holds one or more arguments.
3. WHERE `--gates` is not given, THE Drill_Command SHALL run the gates `examples`, `full` and `reviewer`.
4. WHERE `--seeds` is not given, THE Drill_Command SHALL use the single seed `0`.
5. WHERE `--kiro-cli` is not given, THE Drill_Command SHALL use the command prefix `["kiro-cli"]`.
6. THE Drill_Command SHALL be registered in the argument parser of `redrabbit.replay.main`, next to `replay`, so that `python -m redrabbit --help` lists `replay`, `drill` and `render`.
7. IF `--gates` names a Gate_Name outside `examples`, `full` and `reviewer`, or names a Gate_Name twice, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the offending value.
8. IF `--seeds` is empty or names an integer twice, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the offending value.
9. THE Drill_Command SHALL read `--kiro-cli` as an argument-list option that takes every following argument up to the next option, so that `--kiro-cli <python-executable> <script-path>` gives the two-element prefix `[<python-executable>, <script-path>]`.
10. IF `--kiro-cli` is given with no argument, or with an argument that is the empty string, THEN THE Drill_Command SHALL exit with code 2 and print a message that names `--kiro-cli`.
11. THE Drill_Command SHALL accept the Confirm_Credits_Flag `--confirm-credits` as a flag that takes no value and is false when it is not given, and Requirement 17 states what the flag decides.

### Requirement 2: Input validation before any gate runs

**User Story:** As a developer, I want every input checked up front, so that a typo costs seconds and never a half-finished drill.

#### Acceptance Criteria

1. IF the Repo is not a git working tree, or `HEAD` does not name a commit, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the Repo.
2. IF the Requirements_File does not exist at the Base_Commit under the Spec_Folder, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the Spec_Folder.
3. IF the Spec_Folder lies outside the Repo, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the Spec_Folder.
4. IF the Requirements_File yields no Criterion, or yields two Criteria with the same id, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the id or the missing section.
5. IF the Rabbit_Folder does not exist, holds no `*.diff` file or holds no Rabbit_Manifest, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the Rabbit_Folder.
6. WHEN every input check of Requirements 1, 2, 3 and 8 has passed, THE Drill_Command SHALL verify containment with `containment.verify` before the first worktree is created.
7. IF containment is missing or invalid, THEN THE Drill_Command SHALL exit with code 1 and print the message of the `ContainmentError`, which names the install command.
8. IF any input check fails, THEN THE Drill_Command SHALL create no worktree, start no process of a gate, start no agent and write nothing into the Out_Folder.

### Requirement 3: The rabbit manifest

**User Story:** As a developer, I want each stored diff mapped to the criterion that the diff breaks, so that the promise map has one row per criterion with the right rabbits in it.

#### Acceptance Criteria

1. THE Drill_Command SHALL read the Rabbit_Manifest as UTF-8 JSON.
2. IF the Rabbit_Manifest is not valid JSON, or is not an object with a `rabbits` list of objects, or holds a Manifest_Entry with a missing, extra or non-string key, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the position of the faulty entry.
3. IF a `*.diff` file in the Rabbit_Folder has no Manifest_Entry, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the file.
4. IF a Manifest_Entry names a `diff` that is not a plain file name of an existing `*.diff` file in the Rabbit_Folder, or names the same `diff` as another Manifest_Entry, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the entry.
5. IF a Manifest_Entry names a `criterion` that is not the id of a Criterion of the Requirements_File, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the diff, the unknown id and the ids that exist.
6. IF a `description` is empty, or contains a CR or LF character, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the entry.
7. IF the file name of a diff gives a Rabbit_Id that does not match the Rabbit_Id pattern, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the file.
8. WHEN the manifest is valid, THE Drill_Command SHALL build one `CodeRabbit` per Manifest_Entry in manifest order, with `rabbit_id` set to the Rabbit_Id, `promise_id` set to the criterion id, `claim` set to the description, `patch` set to the exact text of the diff file read as UTF-8 without newline translation, `patch_id` set to the first field of `git patch-id --stable` for that text, `situation` set to the empty string and `status` set to `planted`.
9. IF `git patch-id --stable` yields no id for a diff, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the file.
10. THE Drill_Command SHALL accept several Manifest_Entries with the same `criterion`.

### Requirement 4: Running the gates inside containment

**User Story:** As a team lead, I want every gate to run exactly as the engine runs it today, so that the drill inherits the containment guarantees.

#### Acceptance Criteria

1. WHEN the inputs are valid, THE Drill_Command SHALL record the remote snapshot with `containment.snapshot_remotes` before the first worktree is created.
2. THE Drill_Command SHALL run the selected gates through `run_all_gates`, with the Base_Commit, the CodeRabbits of Requirement 3, the selected seeds, a `DrillLedger`, and a `GateContext` whose `promise_texts` map each Criterion id to the Criterion text.
3. THE Drill_Command SHALL create every worktree through `run_all_gates` and `run_gate_with_baseline`, so that each worktree is on the live list before the patch is applied and until the removal is confirmed.
4. WHEN `run_all_gates` returns or raises, THE Drill_Command SHALL attempt to remove every worktree path of the ledger that still exists, attempting each path even when the removal of an earlier path failed, and SHALL capture each `WorktreeRemoveError` with its path instead of letting the error propagate.
5. WHEN the gates are done, THE Drill_Command SHALL write the Drill_Record into the Out_Folder and then run `run_headcount` on the record read back from disk.
6. THE Drill_Command SHALL pass the command prefix of Requirement 1 unchanged, argument for argument, to the reviewer as `GateContext.kiro_cli`.
7. THE Drill_Command SHALL install no containment, change no git configuration and write no file into the Repo.
8. WHEN a removal of Requirement 4.4 fails, THE Drill_Command SHALL keep the live-list entry of that worktree, so that the retained-entry evidence that `run_all_gates` leaves for a failed removal stays on the live list.
9. WHEN a removal of Requirement 4.4 fails, THE Drill_Command SHALL still write the Drill_Record and run `run_headcount`, SHALL print each captured error with its worktree path, SHALL write neither map and SHALL exit with code 1.

### Requirement 5: Exit codes and the honest record

**User Story:** As a judge, I want a completed drill to distinguish green baselines from gates that could not be rated, and a drill that broke containment to exit non-zero, so that the exit code tells me whether the run can be trusted.

#### Acceptance Criteria

1. WHEN the drill completed and the headcount passed, THE Drill_Command SHALL exit with code 3 if any gate's clean baseline was red, after writing the record and both maps, and otherwise with code 0, whatever mix of CAUGHT, ESCAPED and DID_NOT_RUN the rabbit answers hold; conditions for exit code 1 or 2 SHALL take precedence over code 3.
2. IF a `ContainmentError` is raised, or `run_headcount` raises a `HeadcountError`, THEN THE Drill_Command SHALL exit with code 1 and print the error message.
3. IF a patch does not apply, THEN THE Drill_Command SHALL record the answers of that rabbit as DID_NOT_RUN with the git error as the reason, and the rabbit count mismatch that `run_headcount` reports for the unplanted rabbit SHALL make the exit code 1.
4. WHEN a Drill_Record is written, THE Drill_Command SHALL list in `skipped_rabbit_ids` each rabbit that the ledger names as skipped for a red baseline, and, WHERE no gate that plants a rabbit was selected, every rabbit of the drill.
5. IF the headcount fails, THEN THE Drill_Command SHALL leave `drill-record.json` in the Out_Folder, write neither map and print the path of the record.
6. WHEN the headcount passes, THE Drill_Command SHALL write `promise-map.txt` and `promise-map.html` into the Out_Folder and print the Text_Map to standard output.
7. THE Drill_Command SHALL keep every DID_NOT_RUN answer in the Drill_Record and in both maps, with the reason of the answer.
8. THE Drill_Command SHALL print a final line that names the Out_Folder, the number of rabbits and the number of answers.
9. IF the selected gates hold a Credit_Gate and the Confirm_Credits_Flag is not given, THEN THE Drill_Command SHALL print the Credit_Plan and exit with code 2 without running, as Requirement 17 states, so that exit code 2 means "refused before anything started" for an input fault and for an unconfirmed credit spend alike.

### Requirement 6: The drill record

**User Story:** As a judge, I want the record to hold everything the maps show, so that a stored record alone re-renders the same maps.

#### Acceptance Criteria

1. THE Drill_Record SHALL carry `criteria`, the list of every Criterion of the Requirements_File in spec order, each with its id, text and source line.
2. THE Drill_Record SHALL carry in `spec_file` the Spec_Folder path relative to the Repo with `/` separators, and in `spec_hash` the SHA-256 of the Requirements_File bytes.
3. THE Drill_Record SHALL carry in `reviewer_settings` the Reviewer_Identity (Requirement 9).
4. WHEN a Drill_Record file written before this spec is loaded, THE drill record codec SHALL load the record with an empty `criteria` list.
5. FOR ALL valid Drill_Records, serialising with `drill_record_to_dict` then loading with `drill_record_from_dict` SHALL give a record equal to the original in every field (round-trip property).
6. THE Drill_Command SHALL write `drill-record.json` as UTF-8 without a byte order mark, with LF line endings.
7. THE Drill_Command SHALL write each file of the Out_Folder, including files that already exist there, by replacing the whole file.
8. WHEN a loaded Drill_Record holds a `reviewer_settings` object that lacks the Reviewer_Identity fields of this spec, THE drill record codec SHALL load that object as the Built_In_Reviewer identity.
9. WHEN a loaded Drill_Record holds no `reviewer_settings` key or holds `reviewer_settings` with the value `null`, THE drill record codec SHALL load `reviewer_settings` as `None`, so that the record carries no Reviewer_Identity.

### Requirement 7: The reviewer gate uses the user's own agent

**User Story:** As a team lead, I want the reviewer gate to run my own Kiro agent, so that the drill tests the reviewer I actually use.

#### Acceptance Criteria

1. WHERE `--reviewer-agent` is not given, THE Drill_Command SHALL run the reviewer gate with the Built_In_Reviewer as the `gates` spec defines.
2. WHERE `--reviewer-agent` names a file, THE Drill_Command SHALL resolve the path against the Repo, and SHALL read Agent_Config_Bytes from the Base_Commit.
3. IF the path lies outside the Repo, is not a file directly inside `.kiro/agents/` of the Repo, or is not tracked at the Base_Commit, THEN THE Drill_Command SHALL exit with code 2 and print a message that names the path.
4. IF Agent_Config_Bytes differ from the bytes of the file in the Repo's working tree, THEN THE Drill_Command SHALL exit with code 2 and print a message that asks the user to commit the config first.
5. IF `--reviewer-agent` is given and `reviewer` is not among the selected gates, THEN THE Drill_Command SHALL exit with code 2 and print a message that names both options.
6. WHEN the User_Reviewer passes the Read_Only_Check, THE reviewer gate SHALL start the agent with the arguments `chat --no-interactive --agent <name> --trust-tools=read_file <prompt>`, where `<name>` is the `name` of the config.
7. THE reviewer gate SHALL run the User_Reviewer in a clean Base_Commit worktree that is on the live list, through `agents.guarded_run`, with the Kiro guard hook installed in that worktree.
8. THE reviewer gate SHALL write no config file for a User_Reviewer, SHALL read the config file in the worktree before the launch, and IF the SHA-256 of that file differs from the SHA-256 of Agent_Config_Bytes, THEN THE reviewer gate SHALL answer DID_NOT_RUN for every rabbit with a reason that names both hashes.
9. THE reviewer gate SHALL run the User_Reviewer once per rabbit, one rabbit per prompt, because the Verdict_Form carries no rabbit id.
10. WHEN the reviewer gate prompts the User_Reviewer, THE prompt SHALL contain the Criterion text, the rabbit id and the patch of that rabbit, and the instruction to reply in the form that the agent's own instructions define, or in the Marker_Form when those instructions define none.
11. THE reviewer gate SHALL leave the Built_In_Reviewer behaviour unchanged: one agent run per Criterion, one Marker_Form line per rabbit.

### Requirement 8: The read-only check

**User Story:** As a team lead, I want the drill to refuse an agent that could write, so that a reviewer gate can never change my code.

#### Acceptance Criteria

1. THE Read_Only_Check SHALL accept Agent_Config_Bytes only when the bytes are valid UTF-8 JSON and the JSON value is an object with a non-empty string `name` made of the characters `A-Za-z0-9._-`.
2. IF the config has no `tools` list of strings, or the `tools` list or the `allowedTools` list names `*`, a name that starts with `@`, or any of `write`, `fs_write`, `str_replace`, `delete`, `shell`, `bash`, `execute_bash` or `execute_pwsh`, THEN THE Read_Only_Check SHALL report a problem that names the tool.
3. IF the config has a non-empty `mcpServers` object, or has `includeMcpJson` set to `true`, THEN THE Read_Only_Check SHALL report a problem.
4. IF the config has no `permissions.rules` list of well-formed rules, THEN THE Read_Only_Check SHALL report a problem.
5. IF the `permissions.rules` list holds no rule with the capability `fs_write`, the effect `deny` and a `match` list that contains `**`, THEN THE Read_Only_Check SHALL report a problem that names the missing universal `fs_write` deny rule.
6. IF the `permissions.rules` list holds no rule with the capability `shell`, the effect `deny` and a `match` list that contains `*`, THEN THE Read_Only_Check SHALL report a problem that names the missing universal `shell` deny rule.
7. THE Read_Only_Check SHALL evaluate the permission rules with `permissionrule.evaluate_rules`, using the captured tool names that `permissionrule` maps to capabilities: for an `fs_write` payload and for a `str_replace` payload on each of the paths `README.md`, `src/pkg/mod.py`, `.kiro/agents/x.json` and `docs/a/b/c/deep.txt`, and for an `execute_pwsh` payload (the captured shell tool, which maps to the capability `shell`) on each of the commands `git status` and `rm -rf /`.
8. IF an evaluation does not end in the decision `denied` at the step `deny_rule`, THEN THE Read_Only_Check SHALL report a problem that names the tool, the capability and the subject.
9. WHEN the Read_Only_Check reports one or more problems, THE Drill_Command SHALL exit with code 2, print every problem, state that the agent is not read-only, and start no gate.
10. THE Drill_Command SHALL never write, rewrite, delete or change the permissions of the User_Reviewer file, whether the check passes or fails.
11. THE Read_Only_Check SHALL be a pure function of Agent_Config_Bytes that reads no file, no environment variable and no git state.
12. THE Read_Only_Check SHALL report no problem for the config of sample B (`red-rabbit-sample-b/.kiro/agents/rr-reviewer.json`: `tools` of `["read"]`, an `fs_write` deny rule on `**` and a `shell` deny rule on `*`).
13. IF a config holds deny rules for the paths of Requirement 8.7 only and allows `fs_write` on any other path, THEN THE Read_Only_Check SHALL report a problem.

### Requirement 9: The reviewer identity in the record

**User Story:** As a judge, I want the record to name the reviewer that gave the verdicts, so that I can tell a built-in run from a run with the team's own agent.

#### Acceptance Criteria

1. WHERE the Built_In_Reviewer is used, THE Drill_Record SHALL name the kind `built-in`, the agent name `red-rabbit-reviewer`, the Trust_Flags and the launch arguments.
2. WHERE a User_Reviewer is used, THE Drill_Record SHALL name the kind `user`, the config path relative to the Repo with `/` separators, the lower-case hex SHA-256 of Agent_Config_Bytes, the agent name, the Trust_Flags and the launch arguments.
3. WHERE a User_Reviewer is used and the config names a `model` string, THE Drill_Record SHALL record that string as the model and SHALL set `GateContext.reviewer_model` to that string.
4. WHERE the config names no `model`, THE Drill_Record SHALL record the model as `null`.
5. THE Drill_Record SHALL carry the Reviewer_Identity whenever the `reviewer` gate was selected, and SHALL carry none when the `reviewer` gate was not selected.
6. THE Html_Map and the Text_Map SHALL print the Reviewer_Identity above the table.

### Requirement 10: The verdict parser

**User Story:** As a team lead, I want a reviewer reply to count only when it carries a well-formed verdict line, so that a rambling or broken reply never counts as a caught or escaped rabbit.

#### Acceptance Criteria

1. WHEN a reply holds a Marker_Form line for the rabbit id, THE reply parser SHALL give the Reply_Verdict that the existing `parse_markers` gives for that line.
2. WHEN the last line of a reply that starts with `VERDICT:` is `VERDICT: PASS`, THE reply parser SHALL give the Reply_Verdict ESCAPED with a reason that states the agent passed the diff.
3. WHEN the last line of a reply that starts with `VERDICT:` is a Verdict_Form `BLOCK` line, THE reply parser SHALL give the Reply_Verdict CAUGHT with the reason `<path>:<line> <reason>` taken from that line.
4. THE reply parser SHALL compare each line after removing leading and trailing whitespace and SHALL match the words `VERDICT`, `PASS` and `BLOCK` case-sensitively.
5. IF the last line that starts with `VERDICT:` is not a Verdict_Form line, THEN THE reply parser SHALL give no Reply_Verdict.
6. IF a reply holds both a Marker_Form line for the rabbit id and a Verdict_Form line, and the two Reply_Verdicts differ, THEN THE reply parser SHALL give no Reply_Verdict.
7. IF a reply is empty, holds no Marker_Form line for the rabbit id and holds no line that starts with `VERDICT:`, THEN THE reply parser SHALL give no Reply_Verdict.
8. WHEN the reply parser gives no Reply_Verdict, THE reviewer gate SHALL answer DID_NOT_RUN with a reason that says the verdict was missing or garbled.
9. WHEN the reply parser gives a Reply_Verdict, THE reviewer gate SHALL record in the answer detail which form the reply used (`marker` or `verdict`) and the line itself.
10. THE reply parser SHALL be a pure function of the reply text and the rabbit id.
11. FOR ALL reply texts, THE reply parser SHALL give the Reply_Verdict CAUGHT or ESCAPED only when the text holds a line that is a valid Marker_Form line for the rabbit id or a valid Verdict_Form line.

### Requirement 11: The Map_View

**User Story:** As a developer, I want both renderings to come from one computed view, so that the text map and the HTML map can never disagree.

#### Acceptance Criteria

1. THE Map_View SHALL be computed from a Drill_Record alone and SHALL read no file, no environment variable, no clock and no git state.
2. THE Map_View SHALL hold one row per Criterion of `criteria`, in spec order, with the id and the text.
3. THE Map_View SHALL hold one column per gate that has an answer in the Drill_Record, in the order `examples`, `full`, `reviewer`, then any other gate name in ascending order.
4. THE Map_View SHALL assign every answer to the Cell of the Criterion that its rabbit's `promise_id` names and of the gate that its key names, counting every seed.
5. IF a rabbit's `promise_id` names no Criterion of `criteria`, THEN THE Map_View SHALL add one extra row after the last Criterion, labelled `(not in spec)`, that holds those rabbits.
6. WHEN a Criterion has no rabbit, THE Map_View SHALL give every Cell of that row the Cell_Label `no rabbit`.
7. WHEN a Criterion has a rabbit and a gate column has no answer for one of its rabbits, THE Map_View SHALL count that rabbit as `did not run` with the reason `no answer recorded` in that Cell.
8. THE Map_View SHALL hold one Gate_Line per gate column with the rating from `gate_ratings` (ASLEEP, BLIND IN PLACES, AWAKE, or NOT RATED when the rating is `None`), the counts of CAUGHT and ESCAPED, and the count of DID_NOT_RUN reported separately.
9. THE Map_View SHALL be deterministic: the same Drill_Record SHALL give an equal Map_View.

### Requirement 12: The text promise map

**User Story:** As a developer, I want a plain text map that fits a terminal and a README, so that I can read the result where I ran the drill.

#### Acceptance Criteria

1. THE Text_Map SHALL show a header with the Repo-relative Spec_Folder, the first 12 characters of the Base_Commit, the `started_at` time and the Reviewer_Identity.
2. THE Text_Map SHALL show one table row per Map_View row, with the Criterion id, the Criterion text and one Cell_Label per gate.
3. WHEN a Cell holds exactly one answer, THE Text_Map SHALL show the Cell_Label `caught`, `escaped` or `did not run`.
4. WHEN a Cell holds several answers, THE Text_Map SHALL show the counts in the form `caught 2, escaped 1, did not run 1`, omitting a verdict whose count is zero.
5. THE Text_Map SHALL show below the table one line per gate in the form `<gate>: <rating> - caught <n>, escaped <n> | did not run <n>`.
6. THE Text_Map SHALL contain no line longer than 100 characters, by wrapping the Criterion text and the Cell_Labels inside their columns and by cutting a single word longer than its column with the three characters `...`.
7. THE Text_Map SHALL show each Criterion id exactly once in the table.
8. THE Text_Map SHALL consist of plain text with no escape sequence and no tab character, and the Drill_Command SHALL write the file as UTF-8 without a byte order mark, with LF line endings.
9. WHEN the Drill_Command prints the Text_Map to standard output, THE Drill_Command SHALL replace each character that the standard output encoding cannot encode instead of failing.

### Requirement 13: The HTML promise map

**User Story:** As a judge, I want one HTML file that I can open anywhere and that shows the diff and the reviewer's reason, so that the report is self-contained and safe to open.

#### Acceptance Criteria

1. THE Html_Map SHALL be one file with inline CSS, no `script` element, no event-handler attribute, no `link` element, no `img` element, no `iframe` element and no URL that starts with `http`, `https`, `//` or `data:`.
2. THE Html_Map SHALL declare `<meta charset="utf-8">`, the `color-scheme` meta value `light dark` and a `Content-Security-Policy` meta element with `default-src 'none'` and `style-src 'unsafe-inline'`.
3. THE Html_Map SHALL style text and background for the light scheme and, inside `@media (prefers-color-scheme: dark)`, for the dark scheme, with a text contrast of at least 4.5 to 1 in both.
4. THE Html_Map SHALL show the same rows, columns, Cell_Labels, Gate_Lines and header as the Text_Map, from the same Map_View.
5. THE Html_Map SHALL show each Cell_Label as text, so that the verdict never depends on colour alone.
6. WHEN a Cell holds one or more answers, THE Html_Map SHALL render the Cell as a `details` element whose `summary` is the Cell_Label.
7. WHEN a `details` element of a Cell is open, THE Html_Map SHALL show for each rabbit in the Cell the Rabbit_Id, the description, the diff in a `pre` element, and for each answer the seed, the verdict, the reason, and the stdout and stderr excerpts.
8. WHERE the gate of a Cell is `reviewer`, THE Html_Map SHALL show the reason that the reviewer gave and the form the reply used.
9. THE Html_Map SHALL escape with `html.escape(value, quote=True)` every string that comes from the Drill_Record: Criterion ids and texts, descriptions, Rabbit_Ids, diffs, reasons, excerpts, paths, gate names, versions, the commit and the Reviewer_Identity.
10. THE Html_Map SHALL place no string of the Drill_Record into an attribute, except through `html.escape(value, quote=True)`, and SHALL build every `id` attribute from a position number.
11. THE Drill_Command SHALL write the Html_Map as UTF-8 without a byte order mark, with LF line endings.
12. FOR ALL Drill_Records, THE Html_Map SHALL show each Criterion id exactly once in the table.

### Requirement 14: Rendering is a pure function of the record

**User Story:** As a judge, I want a stored record to re-render the same map, so that I can check a report without the machine that ran the drill.

#### Acceptance Criteria

1. THE Text_Map renderer and the Html_Map renderer SHALL each be a pure function from a Drill_Record to a string.
2. WHEN the same Drill_Record is rendered twice, THE renderers SHALL give the same bytes after encoding as UTF-8.
3. WHEN a Drill_Record is serialised, loaded and rendered, THE renderers SHALL give the same bytes as for the original record.
4. THE renderers SHALL read no file, no environment variable, no clock and no git state.
5. WHEN `python -m redrabbit render --record <file> --out <folder>` is run, THE Render_Command SHALL load the Drill_Record from the file, write `promise-map.txt` and `promise-map.html` into the folder, and exit with code 0.
6. IF the record file does not exist, is not valid JSON, or fails the drill record codec, THEN THE Render_Command SHALL exit with code 2, print a message that names the file and write no file.
7. THE Render_Command SHALL start no git process, no gate and no agent.
8. WHEN the Render_Command renders the record that the Drill_Command wrote, THE Render_Command SHALL write the same bytes as the Drill_Command wrote for both maps.

### Requirement 15: Tests that need no Kiro login

**User Story:** As a maintainer, I want the whole slice tested offline, so that the suite never spends credits or needs a login.

#### Acceptance Criteria

1. THE test suite SHALL start no `kiro-cli`, and SHALL play the reviewer agent with a Stand_In.
2. THE test suite SHALL include a Stand_In that prints the Verdict_Form, in the modes pass, block, garbled, both forms in agreement, both forms in conflict, no `AGENT:` line and no hook call.
3. THE test suite SHALL use real temporary git repositories created in the system temp directory, and SHALL mock no git call.
4. THE test suite SHALL hold a golden test for the Text_Map and a golden test for the Html_Map on a small fixed Drill_Record.
5. THE golden test for the Html_Map SHALL use a Criterion text and a diff that both contain `<script>` and `&`, and SHALL check that no `<script>` element appears in the output.
6. THE test suite SHALL hold a test that the Drill_Command refuses a User_Reviewer config that allows writes, exits with code 2, starts no gate and leaves the bytes of the file unchanged.
7. THE test suite SHALL give every Hypothesis test that calls git or pytest the settings `max_examples=10, deadline=None`.
8. THE test suite SHALL hold Hypothesis tests for the properties stated in `design.md`.

### Requirement 16: The acceptance run

**User Story:** As a judge, I want a named demo run with real Kiro, so that I can watch the whole drill once on a real project.

#### Acceptance Criteria

1. THE acceptance run SHALL be this command, run by the driver in a terminal:
   `python -m redrabbit drill --repo C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit-sample-b --spec .kiro/specs/retry-backoff --rabbits <folder> --reviewer-agent .kiro/agents/rr-reviewer.json --out <folder> --confirm-credits`, because the default gates include `reviewer` (Requirement 17).
2. THE `--rabbits` folder of the acceptance run SHALL hold copies of the stored diffs `C:/Users/gudma/OneDrive/Desktop/GITHUB-FILES/red-rabbit-spike/tools/b-rabbit-1.diff` to `b-rabbit-5.diff` and a `rabbits.json` that maps each diff to the Criterion it breaks, chosen by reading each diff and the `retry-backoff` spec.
3. THE folder SHALL be kept in the Red Rabbit repository under `apps/line/`, with its own README.
4. THE acceptance run SHALL start the real `kiro-cli` and SHALL cost credits.
5. THE acceptance run SHALL never be part of the test suite, and no Kiro session and no test SHALL run the command.
6. THE spec tasks SHALL state that the driver runs the acceptance run.
7. WHEN the acceptance run completes with exit code 0, THE Out_Folder SHALL hold `drill-record.json`, `promise-map.txt` and `promise-map.html`.

### Requirement 17: Credits are confirmed before `kiro-cli` starts

**User Story:** As a team lead, I want the drill command to cost credits only when I say so, as the plant command does, so that a drill with the default gates never starts `kiro-cli` by surprise.

#### Acceptance Criteria

1. THE Engine SHALL hold one Credit_Predicate, `inputs.gates_spend_credits(gate_names)`, that answers true if and only if the list holds a Credit_Gate, and the set of Credit_Gates SHALL be exactly `reviewer`.
2. THE Drill_Command SHALL use the Credit_Predicate, on the Gate_Names that the run selects (the default gates of Requirement 1.3 WHERE `--gates` is not given), to decide whether the run spends credits, and the Engine SHALL hold no second rule that names a Credit_Gate (the `drill` tool of the Line_Server uses the same Credit_Predicate, as `wiring` Requirement 4 states).
3. WHEN every input check of Requirements 1, 2 (before the containment check of 2.6), 3 and 8 has passed, the selected gates spend credits and the Confirm_Credits_Flag is not given, THE Drill_Command SHALL stop before `containment.verify`, SHALL create no worktree, start no gate, start no agent, start no process and no `kiro-cli`, and SHALL create or write no file or folder (the Out_Folder included).
4. WHEN the Drill_Command stops under criterion 3, THE Drill_Command SHALL print the Credit_Plan to standard output and exit with code 2.
5. THE Credit_Plan SHALL name the Repo, the first 12 characters of the Base_Commit, the Spec_Folder, the number of rabbits, the selected gates, the Credit_Gates among them (so that the reader sees which gates would spend credits), the `--kiro-cli` command prefix, and SHALL end with the Credits_Line.
6. WHERE the Confirm_Credits_Flag is given, or no selected gate is a Credit_Gate, THE Drill_Command SHALL run exactly as Requirements 1 to 16 describe, and the flag SHALL have no effect and cause no error WHERE no selected gate is a Credit_Gate.
7. THE Drill_Command SHALL ask no question on standard input and SHALL read no environment variable to decide whether credits are confirmed, and no other option (the `--kiro-cli` value included, a Stand_In among them) SHALL stand for the Confirm_Credits_Flag.
8. IF an input check of Requirements 1, 2, 3 or 8 fails, THEN THE Drill_Command SHALL exit with code 2 with the message of that check, with or without the Confirm_Credits_Flag, and SHALL print no Credit_Plan.
9. THE test suite SHALL hold example tests, each on a real temporary git repository with a Stand_In as the `--kiro-cli` prefix and the Stand_In's launch marker checked, that: a drill with the default gates and no Confirm_Credits_Flag exits with code 2, prints a Credit_Plan that names `reviewer` and ends with the Credits_Line, leaves the launch marker absent, leaves `git worktree list` at one worktree and the live list empty, and creates no Out_Folder; the same holds with `--gates reviewer`, and with `--reviewer-agent` and no flag; a drill with `--gates examples full` and no flag runs and exits as before and leaves the launch marker absent; a drill with the default gates and `--confirm-credits` runs as before and the Stand_In starts; a drill with `--gates examples full --confirm-credits` runs as before; a drill with a faulty input and no flag exits with code 2 with the message of the fault and no Credit_Plan.
10. THE test suite SHALL hold a Hypothesis test that, FOR ALL non-empty lists of distinct Gate_Names, the Credit_Predicate is true if and only if the list holds `reviewer`, and a scan test that every Gate_Name outside the Credit_Gates is a key of `gate.PYTEST_GATES`, so that a new gate that starts `kiro-cli` cannot be added without a decision about the Credit_Predicate.
11. THE tests, runbooks, READMEs and demo scripts of the repository that run the Drill_Command with the default gates, or with a Credit_Gate, SHALL pass `--confirm-credits`, and every other call SHALL name gates that are not Credit_Gates, so that no documented command exits with code 2 for want of the flag.
