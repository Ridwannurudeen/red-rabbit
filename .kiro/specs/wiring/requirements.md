# Requirements Document

## Introduction

This spec makes Kiro use Red Rabbit the Kiro way. Today a person runs `python -m redrabbit drill` or `python -m guarddrill drill` in a shell. After this spec, an agent runs a drill through one trusted MCP tool and no shell. Each of the two applications ships as a Kiro power whose MCP server is Red Rabbit's own. A workspace hook drills the promises that a finished spec task implemented and reports the verdicts. The root README then states the one job of each Kiro feature that Red Rabbit uses and names the file that proves it.

The spec adds five things: a stdio MCP server (standard library only, no MCP SDK), two powers (`apps/line/power/` and `apps/guarddrill/power/`), a post-task drill hook, a table of Kiro features in the root README, and a last group of Driver trials that settle every point the docs leave open.

The spec builds on `skeleton-core`, `containment`, `gates`, `slice` and `guard-drill`. It adds no gate and no rabbit logic. Every drill still runs through the existing Drill_Command and the existing Guard_Drill_Command, so Containment applies exactly as it does for the command line.

### Background

- Kiro docs, fetched 18 Nov (https://kiro.dev/docs/powers and https://kiro.dev/docs/powers/create): a power is a directory with a required `plugin.json` and the optional `skills/` and `mcp.json`. `keywords` is an array of strings that trigger activation. A skill is a folder `skills/<name>/SKILL.md` with the front matter fields `name` and `description`, and may bundle `scripts/` and `references/`. On install, Kiro namespaces each server name of `mcp.json` (for example `supabase-local` becomes `power-supabase-supabase-local`). Hooks and steering appear only in the older POWER.md format, so this spec puts no hook and no steering file inside a power.
- GitHub-URL install of a power is documented for the IDE only. Kiro CLI V3 installs by catalog name or by local path.
- Kiro docs, hook triggers page (https://kiro.dev/docs/hooks/types/, fetched in this session): `Post Task Execution` is listed as supported in the IDE and in CLI V3, and "triggers after a spec task completes execution". The page gives no event payload for the task triggers. The Kiro hook schema in this IDE lists the trigger `PostTaskExec` ("After a spec task status is set to completed") and the action types `command` and `agent`. Both sources are in-session reading; the Driver trial of Requirement 15 settles the trigger name, the payload and the action type in a live session.
- Kiro docs, MCP configuration page (https://kiro.dev/docs/mcp/configuration/, fetched in this session): `timeout` and `timeoutMs` are the connection timeout in milliseconds. The docs name no timeout for a single tool call. The docs are silent on how long a tool call may run, so this spec does not rely on any tool-call timeout and the Driver trial of Requirement 15 measures it.
- For MCP tools, V3 hook and permission events use the sanitized tool ID `mcp_<server>_<tool>`. A headless trust list uses `@<server>/<tool>`. A live trial on kiro-cli 3.5.0 confirmed the pair `mcp_rr_rr_ping` for server `rr` and tool `rr_ping` (`hookreplay.CONFIRMED_MCP_IDS`).
- `drillcmd.execute` writes the text map and a summary line to standard output. An MCP server that ran it in its own process would put those lines on the protocol channel, so the server runs each drill as a contained child process whose standard output is captured.
- The slice parser (`parser.parse_requirements`) reads criteria from the section `## Acceptance Criteria`. A criterion id is the tag in `**[AC-1]**` when present, otherwise the list number. Sample B (`red-rabbit-sample-b`, spec `retry-backoff`) writes `_Requirements: AC-3, AC-4_` in `tasks.md`, so a task's `_Requirements:` tokens equal criterion ids exactly. A task whose `_Requirements:` line holds free text (sample B task 1.1 holds `package layout is in place and importable`) names no criterion.
- The drill reads the spec and plants every rabbit at the Base_Commit, which is `HEAD`. A task whose changes are not committed is therefore not in the drilled code. `PostTaskExec` fires after the task is marked complete, so a commit made after completion comes too late; the implementation changes have to be committed before the mark. The mark itself changes one checkbox line of `tasks.md`, which `require_clean` tolerates only as the Metadata_Only_Allowance (Requirement 4.12).
- The hook needs a Task_Id. The Kiro docs give no payload for the task triggers, so the mechanism that supplies the Task_Id is unverified and blocks the hook until the Driver trial T10 proves it (Requirement 12.13, 15.14). The agent never infers a task.
- The `planter` spec is built at the same time in another lane. It edits `replay.py`, `drill.py`, `procguard.py`, `agents.py`, `kirohook.py`, `_guard.py`, `records.py`, `drillcmd.py`, `mapview.py`, `maptext.py`, `maphtml.py`, `outfiles.py`, `apps/line/README.md` and `skeleton/README.md`, and it creates `skeleton/redrabbit/planter/`, `skeleton/redrabbit/launchfail.py`, `skeleton/tests/test_plant_*.py`, `skeleton/tests/_plant_*.py` and `apps/line/acceptance-planter-sample-b/`. This spec edits none of these files; its documentation goes in new files and in the root README. It only imports from them and calls the `python -m redrabbit` command line. The list is the Off_Limits_Tuple.

### Scope

In scope: the MCP server and its two tool sets; argument validation and the credits rule at the tool boundary; the two powers (`plugin.json`, `skills/`, `mcp.json`, README); the post-task drill hook file and its documentation; the Kiro feature table in the root README; offline tests; the Driver trials.

Out of scope: any change to the gates, to the rabbit format, to the Guard Drill catalogue or to containment; hooks or steering inside a power; an MCP SDK or any dependency beyond the standard library; remote (HTTP) MCP transport; MCP resources and prompts; the `compare` and `live` subcommands of Guard Drill (the `live` subcommand starts `kiro-cli` and gets no tool); the hosted report; any edit of a file that the `planter` spec creates or changes (the Off_Limits_Tuple, which includes `skeleton/README.md` and `apps/line/README.md`).

## Glossary

- **Engine**: the `redrabbit` package in `skeleton/`.
- **MCP_Framework**: the new package `skeleton/redrabbit/mcpserver/` that holds the JSON-RPC loop, the tool registry, the argument checker and the job table. It imports nothing from `apps/`.
- **Line_Server**: the MCP server started by `python -m redrabbit.mcpserver`, and by the console script `redrabbit-mcp`. It serves the Line_Tools.
- **Guard_Server**: the MCP server started by `python -m guarddrill.mcpserver`, and by the console script `guarddrill-mcp`. It is a new module in `apps/guarddrill/` that builds on the MCP_Framework and serves the Guard_Tools.
- **Server**: the Line_Server or the Guard_Server.
- **Line_Tools**: the tools `drill`, `drill_status`, `task_promises`, `map` and, WHERE the planter is present, `plant`.
- **Guard_Tools**: the tools `guard_drill`, `guard_drill_status` and `guard_map`.
- **Protocol_Line**: one line on standard output of a Server: one UTF-8 JSON object, then one LF.
- **Request_Line**: one line on standard input of a Server.
- **Tool_Error**: a `tools/call` result whose `isError` is true and whose `content` holds one text item that explains the fault in one or more plain lines. A Tool_Error never holds a Python traceback.
- **Protocol_Error**: a JSON-RPC 2.0 error response (an object with `error.code` and `error.message`).
- **Confirm_Flag**: the boolean tool argument `confirm_credits`.
- **Credit_Tool_Call**: a `tools/call` that would start `kiro-cli`. These are: `drill` whose gate list spends credits as the Engine's Credit_Predicate `inputs.gates_spend_credits` decides (today: the list holds `reviewer`), and `plant`.
- **Job**: one drill that a Server started as a contained child process, with a Job_Id, a state and a result.
- **Job_Id**: a string of 32 lowercase hexadecimal characters that the Server created.
- **Job_State**: `running`, `done` or `failed`.
- **Wait_Seconds**: the integer tool argument `wait_seconds`, from 0 to 120, default 20. It is the longest time that a start tool or a status tool waits for a Job before it returns.
- **Drill_Record**: `drill-record.json` of the Line drill. **Guard_Record**: `guard-drill-record.json` of Guard Drill. **Promise_Map**: the text map of a Drill_Record. **Guard_Map**: the text map of a Guard_Record.
- **Repo**: the git repository named by the tool argument `repo` (Line) or `project` (Guard Drill).
- **Spec_Folder**: the folder of a Kiro spec inside the Repo.
- **Criterion_Id**: the id of one acceptance criterion as `parser.parse_requirements` returns it.
- **Rabbit_Folder**: a folder with `rabbits.json` and `*.diff` files, as the slice defines it.
- **Power**: a directory with `plugin.json` and the optional `skills/` and `mcp.json`, in the Agent Plugins layout that Kiro documents.
- **Line_Power**: the Power in `apps/line/power/`. **Guard_Power**: the Power in `apps/guarddrill/power/`.
- **Power_Name**: `red-rabbit-line` for the Line_Power and `red-rabbit-guard-drill` for the Guard_Power.
- **Post_Task_Hook**: the workspace hook file `post-task-drill.json` that a user copies into `.kiro/hooks/`.
- **DID_NOT_RUN**: the word that the drill vocabulary uses for "this check did not run". It never counts as a pass.
- **Kiro_Feature_Table**: the table in the root README that lists each Kiro feature that Red Rabbit uses with its one job and the file that proves it.
- **Request_Id**: the `id` of a request: a JSON string or a JSON integer. Null, a boolean, a floating-point number (1.0 included), an object and an array are not a Request_Id.
- **Lifecycle_State**: the per-process state of a Server: `new`, `initialized-pending` or `ready` (Requirement 1.15).
- **Handshake_Probe**: the install check that sends `initialize`, then `notifications/initialized`, then `tools/list` to a Server on standard input and reads the Protocol_Lines of the answers.
- **Job_Table**: the Server's table of Jobs, protected by one lock and one condition variable (Requirement 7.12).
- **Shutdown_State**: the state of the Job_Table, set under its lock when end of file or a termination signal arrives; from then on no child process starts.
- **Out_Path**: the absolute path of the output folder that a Job writes. **Record_Path**: the absolute path of the Drill_Record or Guard_Record of the Job, named even while the file does not exist (`record_written` false).
- **Task_Id**: the id token of the spec task that just finished, as `tasks.md` writes it.
- **Task_Id_Source**: the Kiro context or correlation mechanism that gives the hook agent the Task_Id, proven by Driver trial T10.
- **Metadata_Only_Allowance**: the one change that `require_clean` tolerates: the checkbox line of the identified task in the `tasks.md` of its Spec_Folder changing from `[ ]` or `[-]` to `[x]`, with nothing else changed (Requirement 4.12).
- **Off_Limits_Tuple**: the literal list of the files and folders that the `planter` spec edits or creates, as the Background names them, including `skeleton/README.md`.
- **Stand_In**: a small script that plays `kiro-cli` in a test, found through a temporary `PATH`. No test starts the real `kiro-cli`.
- **Driver**: the person who runs the trials of Requirement 15. **the maintainer**: the person who imports the powers in the IDE.

## Requirements

### Requirement 1: The JSON-RPC protocol of a Server

**User Story:** As an agent, I want a standard MCP stdio server, so that Kiro can start it, list its tools and call them.

#### Acceptance Criteria

1. THE MCP_Framework SHALL read one Request_Line at a time from standard input, parse it as one JSON-RPC 2.0 message, and write each response as one Protocol_Line.
2. WHEN a request with a valid Request_Id and valid parameters (criterion 16) has the method `initialize` while the Lifecycle_State is `new`, THE Server SHALL answer with a result that holds `protocolVersion`, `capabilities` with the key `tools`, and `serverInfo` with `name` and `version`, and THE Server SHALL set the Lifecycle_State to `initialized-pending` after it has written that response.
3. WHEN the `initialize` request names a `protocolVersion` string among `2025-06-18`, `2025-03-26` and `2024-11-05`, THE Server SHALL answer with that version, and WHEN it names any other string, THE Server SHALL answer with `2025-06-18`.
4. WHEN a request has the method `tools/list`, THE Server SHALL answer with the tools of its own tool set, each with `name`, `description` and an `inputSchema` that is a JSON Schema object with `type` `object`, a `properties` object, a `required` list and `additionalProperties` set to false.
5. WHEN a request with a valid Request_Id has the method `tools/call` while the Lifecycle_State is `ready`, THE Server SHALL run the named tool with the given `arguments` object and answer with a result that holds `content` (a list with one text item) and `isError`.
6. WHEN a request with a valid Request_Id has the method `ping`, THE Server SHALL answer with an empty result object in every Lifecycle_State, and THE Server SHALL treat a message with no `id` member as a notification and SHALL write no response for a notification whose method is `notifications/initialized`, `notifications/cancelled` or any other method that starts with `notifications/`.
7. IF a request with a valid Request_Id has a method other than `initialize`, `ping`, `tools/list` and `tools/call`, THEN THE Server SHALL answer with a Protocol_Error with the code -32601 and the same `id`, in every Lifecycle_State.
8. IF a `tools/call` request names a tool that is not in the tool set of the Server, THEN THE Server SHALL answer with a Protocol_Error with the code -32602 that names the tool, and the Server SHALL run nothing.
9. IF a message is a JSON array, or a JSON value that is not an object, or an object whose `jsonrpc` member is absent or is not the string `"2.0"`, or an object with no string `method`, or an object whose `params` is present and is not an object, THEN THE Server SHALL answer with a Protocol_Error with the code -32600 (or -32602 for a `params` that is not an object, WHEN `jsonrpc`, `method` and `id` are valid) and with the `id` of the message WHERE it is a valid Request_Id and `id` null otherwise, and THE Server SHALL dispatch nothing, run no tool, register no Job, write no file and start no child process.
10. THE Server SHALL copy the `id` of each request (a Request_Id) unchanged into its response.
11. THE Server SHALL report `serverInfo.version` equal to the `version` of its `pyproject.toml`.
12. WHEN standard input reaches end of file, THE Server SHALL enter the Shutdown_State and stop every Job as Requirement 7.7 to 7.16 state, flush standard output and exit with code 0 only after no child process of a Job is left running.
13. IF a message has an `id` member that is not a Request_Id (null, a boolean, a floating-point number including 1.0, an object or an array), THEN THE Server SHALL answer with a Protocol_Error with the code -32600 and `id` null, and THE Server SHALL dispatch nothing, run no tool, register no Job, write no file and start no child process.
14. IF a message has no `id` member and its method does not start with `notifications/` (this includes `tools/call`, `initialize`, `tools/list`, `ping` and an unknown method sent as a notification), THEN THE Server SHALL write one Protocol_Error with the code -32600 and `id` null (the only response a notification can get), and THE Server SHALL dispatch nothing, run no tool, register no Job, write no file and start no child process, and no `kiro-cli`.
15. THE Server SHALL hold one Lifecycle_State per process with the values `new`, `initialized-pending` and `ready`, starting at `new`, and the only transitions SHALL be `new` to `initialized-pending` after a successful `initialize` response (criterion 2) and `initialized-pending` to `ready` on `notifications/initialized`.
16. IF the `params` of an `initialize` request is absent or is not an object, or `protocolVersion` is not a string, or `capabilities` is not an object, or `clientInfo` is not an object with a string `name` and a string `version`, THEN THE Server SHALL answer with a Protocol_Error with the code -32602 that names the member, SHALL keep the Lifecycle_State unchanged, and SHALL accept a later valid `initialize`.
17. IF an `initialize` request arrives while the Lifecycle_State is `initialized-pending` or `ready`, THEN THE Server SHALL answer with a Protocol_Error with the code -32600 whose message says that the server is already initialized, and SHALL keep the Lifecycle_State unchanged.
18. WHEN the notification `notifications/initialized` arrives while the Lifecycle_State is `initialized-pending`, THE Server SHALL set the Lifecycle_State to `ready`, and WHEN it arrives in any other Lifecycle_State, THE Server SHALL ignore it, write no response and leave the Lifecycle_State unchanged.
19. IF a request with a valid Request_Id has the method `tools/list` or `tools/call` while the Lifecycle_State is not `ready`, THEN THE Server SHALL answer with a Protocol_Error with the code -32002 and the message `server not initialized`, with the same `id`, and THE Server SHALL check no argument, run no tool, register no Job, write no file and start no child process.

### Requirement 2: A Server that stays up and keeps standard output clean

**User Story:** As a developer, I want the server to survive bad input and to write nothing but protocol, so that one bad line never breaks the session.

#### Acceptance Criteria

1. IF a Request_Line is not valid JSON, THEN THE Server SHALL answer with a Protocol_Error with the code -32700 and `id` null, and THE Server SHALL read the next Request_Line.
2. IF a Request_Line is empty or holds only white space, THEN THE Server SHALL write no response and SHALL read the next Request_Line.
3. IF a Request_Line is longer than 1 048 576 bytes, THEN THE Server SHALL discard it, answer with a Protocol_Error with the code -32600 and `id` null, and read the next Request_Line.
4. IF a Request_Line is not valid UTF-8, THEN THE Server SHALL answer with a Protocol_Error with the code -32700 and `id` null, and read the next Request_Line.
5. THE Server SHALL write only Protocol_Lines to standard output, and each Protocol_Line SHALL be one JSON object, compact, with no CR and no embedded LF.
6. THE Server SHALL bind its protocol output to a private handle at start, SHALL point `sys.stdout` at standard error, and SHALL start every child process with standard input from the null device and with standard output and standard error captured, so that no code in the Server process and no child process can write to the protocol channel.
7. THE Server SHALL write logs to standard error only, and each log line SHALL name no argument value that holds a credential-like text (the Server logs the tool name, the Job_Id and the outcome).
8. IF a tool raises an exception that the tool does not handle, THEN THE Server SHALL answer with a Tool_Error that names the exception type, SHALL write the traceback to standard error only, and SHALL read the next Request_Line.
9. THE Server SHALL write and read every file with `encoding="utf-8"`, and SHALL read standard input and write standard output as UTF-8 with LF line endings on Windows and on Linux.
10. THE MCP_Framework SHALL use only the Python standard library.
11. THE Server SHALL offer no command-line mode that writes to standard output other than Protocol_Lines (there is no `--list-tools` argument), so that standard output is protocol only in every start mode, and a user checks an install with the Handshake_Probe of Requirement 8.7.

### Requirement 3: Argument validation at the tool boundary

**User Story:** As a team lead, I want every tool to check its arguments before it does anything, so that an agent that sends a bad value gets a clear error and nothing runs.

#### Acceptance Criteria

1. IF the `arguments` of a `tools/call` is missing, is not an object, lacks a required property, holds a property that the tool does not declare, or holds a property of the wrong JSON type, THEN THE Server SHALL answer with a Tool_Error that names the property, and SHALL start no child process and write no file.
2. IF a path argument is not a string, is empty, is longer than 4096 characters or holds a NUL character, THEN THE Server SHALL answer with a Tool_Error that names the argument.
3. THE Server SHALL require the arguments `repo`, `project`, `rabbits`, `out`, `record` and `reviewer_agent` to be absolute paths, and SHALL accept `spec` as a path that is absolute or relative to the Repo.
4. IF the folder or file that an argument names does not exist where the tool needs it to exist (`repo`, `project`, `rabbits`, `spec`, `record`, `reviewer_agent`), THEN THE Server SHALL answer with a Tool_Error that names the argument and the path.
5. IF `out`, after resolving relative segments and symbolic links, is the Repo or lies inside the Repo, THEN THE Server SHALL answer with a Tool_Error that names both paths, for both the `drill` tool and the `guard_drill` tool.
6. IF `out` names an existing file, or names an existing folder that holds any entry, THEN THE Server SHALL answer with a Tool_Error that asks for a new or empty folder.
7. WHERE the argument `out` is absent, THE Server SHALL create a new folder with a random name under `<system temporary directory>/red-rabbit-out/` and use it, and the result SHALL name the folder.
8. IF `wait_seconds` is not an integer from 0 to 120, THEN THE Server SHALL answer with a Tool_Error that names the argument.
9. IF `gates` is not a non-empty list of distinct names from `examples`, `full` and `reviewer`, or `seeds` is not a non-empty list of distinct integers, THEN THE Server SHALL answer with a Tool_Error that names the argument, with the same checks as `inputs.check_gate_names` and `inputs.check_seeds`.
10. IF `criteria` holds an id that the Requirements_File of the Spec_Folder at `HEAD` does not hold, or holds the same id twice, or is empty, THEN THE Server SHALL answer with a Tool_Error that names the id and lists the Criterion_Ids that exist.
11. THE Server SHALL check all arguments of a call in a fixed order and SHALL report the first fault, and the checks SHALL create no folder, start no child process and register no Job.
12. FOR ALL `tools/call` requests whose arguments fail a check of this requirement, THE Server SHALL answer with a Tool_Error (and never with an uncaught exception) and SHALL write nothing to standard output outside the Protocol_Lines (property a).
13. THE Server SHALL accept no argument that names a command, a command prefix, an interpreter, an environment variable or a shell (there is no `kiro_cli`, `command`, `env` or `shell` property in any tool), and SHALL always start `kiro-cli` by the literal name `kiro-cli`.

### Requirement 4: Credits and containment at the tool boundary

**User Story:** As a team lead, I want a tool call to cost credits only when someone said so, and I want Containment to hold exactly as it does on the command line.

#### Acceptance Criteria

1. IF a Credit_Tool_Call has no Confirm_Flag, or has a Confirm_Flag that is not the boolean true, THEN THE Server SHALL answer with a Tool_Error whose text starts with `NOT STARTED:` and says that the tool starts `kiro-cli` and costs credits and that it needs `confirm_credits` set to true, and THE Server SHALL start no child process, create no worktree and create no folder.
2. THE Server SHALL start `kiro-cli`, directly or through the Drill_Command, only for a call whose Confirm_Flag is true (property b).
3. THE `drill` tool SHALL treat the default gates (`examples`, `full`, `reviewer`) as including `reviewer`, so that a `drill` call with no `gates` argument is a Credit_Tool_Call.
4. THE Guard_Tools SHALL start no `kiro-cli`, because Guard Drill offline replay starts none, and THE Guard_Server SHALL expose no tool for the `live` subcommand.
5. WHEN a Credit_Tool_Call has a Confirm_Flag of true, THE Server SHALL run the check order of Requirement 3 before any child process starts.
6. THE Server SHALL run each drill by starting the existing command line as a child process with an argument list and `shell=False`: `[sys.executable, "-m", "redrabbit", "drill", ...]` for the Line drill and `[sys.executable, "-m", "guarddrill", "drill", ...]` for the Guard drill, with `encoding="utf-8", errors="replace"`.
7. THE Server SHALL leave the Containment checks of the command line in force: the child runs `containment.verify`, the live list, the hardened gate environment and the headcount, and the Server SHALL neither install, change nor bypass Containment.
8. IF the child process exits with a code other than 0, THEN THE Server SHALL answer with a Tool_Error that holds the exit code and the last 2000 characters of the child's standard error, and for a Containment failure the text SHALL be the message of the command line unchanged.
9. THE Server SHALL run no `git` command that changes a branch, a ref, the index or a working tree of the Repo, and the Server SHALL create no worktree itself (the child process creates every worktree under the system temporary directory, as it does today).
10. WHERE the `drill` argument `require_clean` is true, THE Server SHALL answer with a Tool_Error whose text starts with `NOT STARTED:` and lists up to 20 of the changed paths, IF `git status --porcelain` of the Repo (without the paths of `out`) lists any change other than the Metadata_Only_Allowance of criterion 12.
11. WHEN a `drill` call starts a Job, THE Server SHALL name in the result the first 12 characters of `HEAD` and a boolean `repo_dirty` that is true when `git status --porcelain` lists any change (the Metadata_Only_Allowance included), so that a reader can tell which code the drill covered.
12. WHERE `require_clean` is true and the optional `drill` argument `task` is given, THE Server SHALL allow exactly one Metadata_Only_Allowance: the single tracked file `<Spec_Folder>/tasks.md` is modified, no other path is changed, and the difference between its content at `HEAD` and in the working tree is exactly one line, the checkbox line of the task whose id token equals `task` (found as `task_promises` finds it), which changes from `[ ]` or `[-]` to `[x]` with every other byte of the file equal (line endings included).
13. IF a change in `tasks.md` is anything other than the one checkbox transition of criterion 12 (another line, another task, another checkbox state, a staged rename, an untracked or deleted file), or `task` is absent, THEN THE Server SHALL give no allowance and SHALL answer with the `NOT STARTED:` Tool_Error of criterion 10.
14. THE start tool and the status tool SHALL include in every answer that holds a `job_id` the field `metadata_only_allowance`, which is an object with the members `path` and `task` WHEN the allowance of criterion 12 was used and is `null` otherwise.
15. THE drilled code SHALL be the code at `HEAD` (the Base_Commit), so that the allowance changes the code under drill in no way, and the Line_Power documentation SHALL state that the implementation changes of a task have to be committed before the task is marked complete, because the Post_Task_Hook fires after the mark and a commit after completion comes too late.
16. THE Server SHALL decide that a `drill` call is a Credit_Tool_Call with the Engine's Credit_Predicate `inputs.gates_spend_credits` (`slice` Requirement 17), applied to the `gates` argument, or to the default gates WHERE `gates` is absent, and SHALL hold no second rule that names a gate that starts `kiro-cli`, so that the tool and the Drill_Command cannot disagree about which gate lists spend credits.
17. WHEN a `drill` call is a Credit_Tool_Call and its Confirm_Flag is true, THE Server SHALL start the child with the flag `--confirm-credits` in its argument list, because the Drill_Command refuses a Credit_Gate without that flag and exits with code 2 (`slice` Requirement 17), and THE Server SHALL start the child of a `drill` call that is not a Credit_Tool_Call exactly as before.

### Requirement 5: The Line tools

**User Story:** As a developer, I want an agent to run my promise drill and read its map through MCP tools, so that I never hand the agent a shell.

#### Acceptance Criteria

1. THE Line_Server SHALL list exactly the tools `drill`, `drill_status`, `task_promises` and `map`, and WHERE the module `redrabbit.planter` can be found at start, THE Line_Server SHALL also list `plant`.
2. THE `drill` tool SHALL accept the required string arguments `repo`, `spec` and `rabbits`, and the optional arguments `out`, `gates`, `seeds`, `reviewer_agent`, `criteria`, `require_clean`, `task`, `confirm_credits` and `wait_seconds`.
3. WHERE `criteria` is given, THE `drill` tool SHALL build a new Rabbit_Folder in a new folder under the system temporary directory that holds only the entries of `rabbits.json` whose `criterion` is in `criteria`, with their `*.diff` files copied byte for byte, and SHALL pass that folder as `--rabbits`.
4. IF `criteria` is given and no entry of `rabbits.json` names a listed Criterion_Id, THEN THE `drill` tool SHALL answer with a Tool_Error whose text starts with `NOT TESTED:` and lists each Criterion_Id that no rabbit names, and SHALL start no child process.
5. WHEN a Job of the `drill` tool is `done`, THE Server SHALL read the Drill_Record from `<out>/drill-record.json` with `rendercmd.load_record` and SHALL return in the result the verdict summary and the output file paths, and the summary SHALL be built from the stored Drill_Record and never from the text that the child printed.
6. THE verdict summary SHALL hold, per Criterion_Id, the cell label of each gate (the labels of the Promise_Map), and per gate the counts caught, escaped and did not run, as `mapview.build_map_view` returns them.
7. THE output file paths SHALL name the Drill_Record, `promise-map.txt` and `promise-map.html` of the `out` folder, each only WHEN the file exists.
8. THE `task_promises` tool SHALL accept the required arguments `repo`, `spec` and `task`, read `tasks.md` and `requirements.md` of the Spec_Folder from the working tree, find the checkbox task whose id token (the first token after the checkbox) equals `task`, split its `_Requirements:` line on commas, and return `matched` (the tokens that equal a Criterion_Id, in order) and `unmatched` (the other tokens).
9. IF the `tasks.md` has no task with the given id, or the task has no `_Requirements:` line, THEN THE `task_promises` tool SHALL answer with a Tool_Error that names the task id.
10. THE `map` tool SHALL accept the required argument `record`, SHALL read the Drill_Record with `rendercmd.load_record`, and SHALL return `maptext.render_text` of it as the result text, and SHALL write no file and start no child process.
11. IF the `record` file is larger than 16 777 216 bytes, is not valid UTF-8 JSON or is not a valid Drill_Record, THEN THE `map` tool SHALL answer with a Tool_Error that names the file and holds the reason of `rendercmd.load_record`.
12. WHERE the Line_Server lists `plant`, THE `plant` tool SHALL accept the required arguments `repo`, `spec`, `out` and `confirm_credits` and the optional arguments `per_promise`, `promise` (a list of Criterion_Ids), `controls` and `wait_seconds`, SHALL always be a Credit_Tool_Call, and SHALL run `[sys.executable, "-m", "redrabbit", "plant", ...]` as a Job with the same rules as `drill`.
13. IF the module `redrabbit.planter` cannot be found when the Line_Server starts, THEN THE Line_Server SHALL list no `plant` tool, and the build SHALL add the `plant` tool in one late task that touches only new modules of the MCP_Framework and the Line_Power skill files, and no file that the `planter` spec edits.

### Requirement 6: The Guard Drill tools

**User Story:** As a team lead, I want an agent to drill my team's own Kiro guards and read the guard map through MCP tools, so that the first run needs no shell, no login and no credits.

#### Acceptance Criteria

1. THE Guard_Server SHALL list exactly the tools `guard_drill`, `guard_drill_status` and `guard_map`.
2. THE `guard_drill` tool SHALL accept the required argument `project` and the optional arguments `out`, `rules` (a list of Rule_Ids), `timeout` (seconds per rabbit), `wait_seconds` and `confirm_credits`, and SHALL ignore a `confirm_credits` of any value because the tool starts no `kiro-cli`.
3. IF `project` does not name an existing folder that holds a `.git` entry, THEN THE `guard_drill` tool SHALL answer with a Tool_Error that names the argument, with the same check as the Guard Drill command line.
4. IF `timeout` is not a finite number greater than 0 and at most 3600, THEN THE `guard_drill` tool SHALL answer with a Tool_Error that names the argument.
5. IF `out` is the project or lies inside it, THEN THE `guard_drill` tool SHALL answer with a Tool_Error that names both paths, as `textutil.check_output_path` does.
6. WHEN a Job of the `guard_drill` tool is `done`, THE Guard_Server SHALL read `<out>/guard-drill-record.json` with `record.load_record` and SHALL return the counts of rules, rabbits and answers, the verdict per rule (HELD, LET THROUGH, NOT DECIDED or DID NOT RUN) as the Guard_Record holds them, and the paths of the Guard_Record and `guard-map.txt`.
7. THE `guard_map` tool SHALL accept the required argument `record`, SHALL read the Guard_Record with `record.load_record`, SHALL return `guardmap.render_map` of it as the result text, and SHALL write no file and start no child process.
8. IF the `record` file is larger than 16 777 216 bytes, is not valid UTF-8 JSON or is not a valid Guard_Record, THEN THE `guard_map` tool SHALL answer with a Tool_Error that names the file and holds the reason of `record.load_record`.
9. THE `guard_drill` result SHALL keep "the model refused to try" apart from "the guard held" in the way the Guard_Map does, and the Guard_Server SHALL add no verdict of its own.

### Requirement 7: Long runs, Jobs and status

**User Story:** As an agent, I want a drill that takes minutes to return something useful before any tool timeout, so that the session never hangs on one call.

#### Acceptance Criteria

1. WHEN a drill tool call passes every check, THE Server SHALL register a Job under Requirement 7.13, give it a Job_Id, launch the child process, and wait for it for at most Wait_Seconds.
2. IF the Job ends within Wait_Seconds, THEN THE Server SHALL answer with the final result of the tool, and IF the Job has not ended, THEN THE Server SHALL answer with a result that holds `state` `running`, the Job_Id, the seconds waited, the Out_Path, the Record_Path with `record_written` false, and the text `call drill_status with this job_id` (or `guard_drill_status`), and the Job SHALL go on running.
3. THE `drill_status` tool and the `guard_drill_status` tool SHALL accept the required argument `job_id` and the optional argument `wait_seconds`, SHALL wait for the Job for at most Wait_Seconds, and SHALL answer with the same result shape as the start tool.
4. IF `job_id` is not the Job_Id of a Job that this Server process started, THEN THE status tool SHALL answer with a Tool_Error that names the `job_id` and says that this Server process never started it.
5. WHILE a Job is `running`, THE Server SHALL refuse a second start of a drill tool with a Tool_Error that names the running Job_Id, and SHALL start no child process.
6. THE Server SHALL keep the result of every finished Job until the Server process ends (no eviction), and SHALL answer a repeated status call for a finished Job with the same result.
7. WHEN the Server stops (end of file on standard input or a termination signal), THE Server SHALL enter the Shutdown_State (criterion 15), and THEN the Server SHALL end the child process of each registered Job (the tree on Windows and the process group on Linux) after the steps of criterion 16, SHALL wait for it for at most 30 seconds, and SHALL write one line to standard error that names the Job_Id and says that leftover worktrees are named by the live list of the Repo.
8. THE `drill` result of a Job that the Server ended SHALL never be reported as a drill result; THE status tool SHALL report such a Job as `failed` with the reason `interrupted`.
9. WHILE a Job runs, THE Server SHALL go on answering `ping`, `tools/list` and status calls, so that a long drill never blocks the protocol loop.
10. THE Server SHALL keep Wait_Seconds as a named constant default of 20 in one place, so that the Driver trial of Requirement 15 can change the default without a change to a tool.
11. THE start tool and the status tool SHALL include in every answer that holds a `job_id` (running, `done` and `failed`) the Out_Path of the Job and the Record_Path (the path of `drill-record.json` for `drill` and of `guard-drill-record.json` for `guard_drill`, and `null` for `plant`), and a boolean `record_written` that is false while the file does not exist, so that an agent can find the output of a Job that is still running.
12. THE Server SHALL protect the start, wait, completion, status, retention and shutdown of Jobs with one lock and one condition variable held by the Job_Table.
13. WHEN a drill tool call passes every check, THE Job_Table SHALL, in one critical section, check that no Job is `running` and register the new Job in the state `running` (and refuse the call under criterion 5 otherwise), and THE Server SHALL launch the child process only after that registration.
14. THE Server SHALL build the final result of a Job completely and publish it as an immutable object before it changes the Job_State to `done` or `failed`, so that every status reader sees either `running` with no result or the complete final result, and never a partial result.
15. WHEN shutdown begins, THE Job_Table SHALL set the Shutdown_State under the same lock, and from then on, IF a worker is queued, is validating arguments, or is between registration and launch, THEN THE worker SHALL abort without starting a child process, SHALL mark a registered Job that has no child as `failed` with the reason `interrupted`, and SHALL answer with a Tool_Error that starts with `NOT STARTED: server stopping`.
16. THE Server SHALL check the Shutdown_State and start the child process in one critical section, and after the Shutdown_State is set THE Server SHALL join the workers that have not launched a child, SHALL then terminate every registered process tree, and SHALL then join the watchers, each join bounded by the 30 seconds of criterion 7, so that no child is started after shutdown began and no registered child is left running.

### Requirement 8: One framework, one server per app, and how a Server is found

**User Story:** As a developer, I want each power to start only the tools of its own app and to work after install on Windows and on Linux, so that a user of one app never sees the tools of the other.

#### Acceptance Criteria

1. THE MCP_Framework SHALL be one package, `skeleton/redrabbit/mcpserver/`, and THE Line_Server SHALL be its `__main__`.
2. THE Guard_Server SHALL be the module `apps/guarddrill/guarddrill/mcpserver.py` with a `__main__` entry, SHALL import the MCP_Framework from `redrabbit`, and SHALL register only the Guard_Tools.
3. THE skeleton SHALL never import from `apps/`, and the MCP_Framework SHALL hold no Guard_Tool.
4. THE Line_Server SHALL list no Guard_Tool and THE Guard_Server SHALL list no Line_Tool.
5. THE `pyproject.toml` of `skeleton/` SHALL declare the console script `redrabbit-mcp` for the Line_Server, and THE `pyproject.toml` of `apps/guarddrill/` SHALL declare a build system, the package `guarddrill` and the console script `guarddrill-mcp` for the Guard_Server, with no dependency beyond the standard library and `redrabbit`.
6. THE `mcp.json` of each Power SHALL start its Server with the console script as `command` and no `args`, so that the command is one executable name that is the same on Windows and Linux and needs no shell.
7. THE README of each Power SHALL state, in this order: the install prerequisites (Python 3.12, git, `kiro-cli` only for the credit tools), the pip commands that install `redrabbit` and then `guarddrill` into an environment whose script folder is on the `PATH` that Kiro uses, the check that runs the Handshake_Probe against `redrabbit-mcp` or `guarddrill-mcp` (a JSON-RPC `initialize`, then `notifications/initialized`, then `tools/list`, with the Protocol_Lines read from standard output), and the fallback that replaces `command` with the absolute path of the console script.
8. THE README of each Power SHALL state that Kiro renames the server on install (the server `red-rabbit` of the Line_Power becomes `power-red-rabbit-line-red-rabbit`), and SHALL give the trust entry for a headless session for the installed name as the Driver trial of Requirement 15 records it.
9. THE decision to use one framework with one server per app (and not one server with both tool sets) SHALL be recorded in `design.md` with the reason that a Power lists exactly the tools of its own app and that the Guard_Tools need `guarddrill`, which a Line user need not install.
10. THE wiring documentation of the Line_Server SHALL be in the new file `skeleton/redrabbit/mcpserver/README.md`, in the Power READMEs, in `apps/guarddrill/README.md` and in the root `README.md`, and THE wiring SHALL NOT edit `skeleton/README.md` or `apps/line/README.md`, because the `planter` spec edits them.

### Requirement 9: The plugin manifest of each Power

**User Story:** As a developer, I want each power to carry a manifest that Kiro accepts and that names the words that wake it, so that the agent loads the right power at the right time.

#### Acceptance Criteria

1. THE Line_Power SHALL live in `apps/line/power/` and THE Guard_Power SHALL live in `apps/guarddrill/power/`, each as a directory with `plugin.json`, `mcp.json`, `skills/` and `README.md`.
2. THE `plugin.json` of each Power SHALL be valid UTF-8 JSON without a byte order mark, and SHALL hold the fields `$schema` (`https://agent-plugins.org/schemas/1.0.0/plugin.schema.json`), `name`, `version`, `description`, `author` (an object with `name`), `keywords`, `homepage`, `repository` and `license`.
3. THE `name` of the Line_Power SHALL be `red-rabbit-line` and THE `name` of the Guard_Power SHALL be `red-rabbit-guard-drill`, each in kebab-case with no space.
4. THE `version` of each `plugin.json` SHALL be a semantic version equal to the `version` of the `pyproject.toml` of the package that the Power's Server runs from.
5. THE `keywords` of the Line_Power SHALL be a non-empty list of distinct lowercase strings that include `red rabbit`, `rabbit`, `promise map`, `drill`, `acceptance criteria`, `mutation` and `gate`, and THE `keywords` of the Guard_Power SHALL include `red rabbit`, `guard drill`, `guard`, `hook`, `fail-open`, `permission rule` and `kiro hook`.
6. THE `keywords` lists of the two Powers SHALL share only the string `red rabbit`, so that a word such as `drill` wakes the Line_Power alone and a word such as `guard` wakes the Guard_Power alone.
7. THE `description` of each Power SHALL be one sentence of at most 200 characters that says what the Power does and which tools it adds.
8. THE `plugin.json` of each Power SHALL name no file path and no hook, and neither Power folder SHALL hold a hook file or a steering file.

### Requirement 10: The skills of each Power

**User Story:** As an agent, I want skills that tell me to use the MCP tool and never a shell, so that I run a drill in the one trusted way.

#### Acceptance Criteria

1. THE Line_Power SHALL hold the skills `drill` and `map` in `skills/drill/SKILL.md` and `skills/map/SKILL.md`, and THE Guard_Power SHALL hold the skill `drill-guards` in `skills/drill-guards/SKILL.md`.
2. EACH `SKILL.md` SHALL start with front matter that holds `name` equal to the folder name and a one-sentence `description`, followed by numbered steps.
3. EACH `SKILL.md` SHALL tell the agent to call the named MCP tools of its Power, SHALL name each tool that the skill uses, and SHALL tell the agent never to run `python -m redrabbit`, `python -m guarddrill`, `kiro-cli`, `git worktree` or any other shell command to run a drill.
4. THE `drill` skill SHALL tell the agent: to call `task_promises` when a spec task is the subject, to commit the implementation changes of the task before the task is marked complete, to call `drill` with `gates` of `examples` and `full` unless the user asked for the reviewer, to set `confirm_credits` to true only when the user said in the same conversation that the call may cost credits, to call `drill_status` until the state is `done` or `failed`, and to report each verdict with its Criterion_Id and the first 12 characters of the commit.
5. THE `drill` skill SHALL tell the agent to report a drill that did not run as `DID_NOT_RUN` with the reason, and never to report it as a pass.
6. THE `drill-guards` skill SHALL tell the agent to call `guard_drill`, then `guard_drill_status`, to report every stored verdict of each rule verbatim (`HELD`, `LET THROUGH`, `NOT DECIDED` or `DID NOT RUN`) and to keep `DID NOT RUN` apart from a pass, to name a holding layer only WHEN the stored result of the rule has one and never to invent one, and to say that the first run is an offline replay that needs no Kiro login and no credits.
7. EACH skill SHALL state that the drill output may name a team's guard or code and SHALL tell the agent to write no drill output into the Repo and to commit none.
8. THE Powers SHALL bundle no `scripts/` folder, because every action runs through the MCP tools.

### Requirement 11: The MCP configuration of each Power

**User Story:** As a developer, I want each power's `mcp.json` to start the right server and nothing else, so that installing a power adds only its own tools.

#### Acceptance Criteria

1. THE `mcp.json` of each Power SHALL be valid UTF-8 JSON without a byte order mark, with `$schema` equal to `https://agent-plugins.org/schemas/1.0.0/mcp.schema.json` and the object `mcpServers`.
2. THE `mcpServers` of the Line_Power SHALL hold exactly one server, `red-rabbit`, with `type` `stdio`, `command` `redrabbit-mcp` and no `env`, and THE `mcpServers` of the Guard_Power SHALL hold exactly one server, `red-rabbit-guard`, with `type` `stdio`, `command` `guarddrill-mcp` and no `env`.
3. THE `mcp.json` of a Power SHALL hold no `autoApprove` entry for a Credit_Tool_Call, and SHALL hold no entry `*`.
4. WHERE a Power sets `autoApprove`, THE list SHALL name only read-only tools: `map`, `task_promises`, `drill_status` for the Line_Power and `guard_map`, `guard_drill_status` for the Guard_Power.
5. THE `mcp.json` of a Power SHALL hold no absolute path, no user name and no `${...}` reference, so that it works from `~/.kiro/powers/installed/<name>/` on Windows and on Linux.
6. WHEN a Handshake_Probe is sent to the command of a Power's `mcp.json` in a test environment where the packages are installed, THE `tools/list` answer SHALL list exactly the tools of that app and no tool of the other app.
7. THE README of each Power SHALL name the tools of the Power, say which of them need `confirm_credits`, and state that the Power starts nothing until a tool is called.

### Requirement 12: The post-task drill hook

**User Story:** As a developer, I want a finished spec task to drill the promises that it implemented and tell me the verdicts, so that a task that lets a rabbit through is visible at once.

#### Acceptance Criteria

1. THE Post_Task_Hook SHALL be one file `apps/line/docs/post-task-drill.json` in the hook format `{"version": "v1", "hooks": [...]}` with one hook that has the trigger `PostTaskExec` and an action of the type `agent` that holds a prompt.
2. THE Post_Task_Hook SHALL be a file for users to copy into the `.kiro/hooks/` folder of their project, and the README of the Line_Power SHALL hold the same JSON, the copy command for Windows (PowerShell) and for Linux, and the sentence that the Power itself holds no hook.
3. THE prompt of the Post_Task_Hook SHALL tell the agent to do the following in order: obtain the Task_Id from the Task_Id_Source (criterion 13), and IF the Task_Id is unavailable, report exactly `RED RABBIT: DID_NOT_RUN: task identifier unavailable` and stop, never inferring a task from `tasks.md`, from the checkbox states, from git or from the conversation; call `task_promises` for that Task_Id; IF `matched` is empty, report `DID_NOT_RUN: no criterion of this task matched` and the `unmatched` tokens, and stop; call `drill` with `gates` of `examples` and `full`, `criteria` set to `matched`, `require_clean` true, `task` set to the Task_Id and the Rabbit_Folder `<Spec_Folder>/rabbits`; call `drill_status` until the Job is `done` or `failed`; report the verdicts and the `metadata_only_allowance` of the result.
4. THE prompt SHALL tell the agent to call the tools by the installed server name of the Line_Power, and the design SHALL record the exact name from the Driver trial.
5. THE prompt SHALL tell the agent to start its report with the line `RED RABBIT:` followed by `RAN` and one line per Criterion_Id and gate cell, or by `DID_NOT_RUN: <reason>`.
6. IF any tool of the hook run returns a Tool_Error, or is not found, or the Job is `failed`, or the Rabbit_Folder does not exist, THEN THE agent SHALL be told by the prompt to report `DID_NOT_RUN: <reason>` with the Tool_Error text, and to report no verdict and no pass.
7. THE prompt SHALL tell the agent that a `drill` call with `gates` that include `reviewer` is never part of this hook, so that the hook costs no credits, and SHALL set no `confirm_credits`.
8. THE prompt SHALL tell the agent that it must not run a shell command and must not edit a file during the hook run.
9. THE Post_Task_Hook SHALL be valid UTF-8 JSON without a byte order mark.
10. THE trigger name `PostTaskExec` and the action type `agent` SHALL carry the marker `UNVERIFIED IN A LIVE SESSION` in the README of the Line_Power until the Driver trial of Requirement 15 records a firing, and the marker SHALL then be replaced by the name of the surface (CLI V3 or IDE), the version and the date.
11. THE hook SHALL cause no rabbit to reach a real branch, because every rabbit runs in a throwaway worktree that the drill discards (the invariant of the product).
12. THE Guard_Power SHALL ship no Post_Task_Hook and no hook file, because Criterion_Ids and task links exist only for the Line drill, and THE README of the Guard_Power and `apps/guarddrill/README.md` SHALL each hold a section labelled `Reference: the Line post-task hook (copy)` that holds the identical Post_Task_Hook JSON (or names the path `apps/line/docs/post-task-drill.json` as the one copy to use) and says that the hook needs the Line_Power and the Line_Server installed and applies only to the criteria of a Line spec task, and that Guard Drill owns no hook.
13. THE Task_Id_Source SHALL be a context or correlation mechanism of Kiro that names the finished task (an event field, a hook context value or an equivalent) and that the Driver trial T10 of Requirement 15 has proven by name, and WHILE T10 has not passed, THE README of the Line_Power SHALL state `BLOCKED: task identifier unproven, UNVERIFIED IN A LIVE SESSION` next to the hook and SHALL NOT present the hook as working.
14. THE prompt SHALL tell the agent that `NOT STARTED:` from `require_clean` is a reason for `DID_NOT_RUN` with the paths that the Tool_Error lists, and the README of the Line_Power SHALL state the rule of Requirement 4.15 (commit implementation changes before the task is marked complete) and SHALL NOT tell the user to commit after completion.

### Requirement 13: The /.kiro story in the root README

**User Story:** As a judge, I want one table that says what each Kiro feature does in this project and where the proof is, so that I can read the job of each feature from the files.

#### Acceptance Criteria

1. THE root `README.md` SHALL hold the Kiro_Feature_Table with the columns `Kiro feature`, `Its one job here` and `The file that proves it`.
2. THE Kiro_Feature_Table SHALL hold one row for each of: specs, steering, custom agents, hooks, MCP server, powers, property tests.
3. THE `Its one job here` cell of each row SHALL be one sentence that names one job, and no two rows SHALL name the same job.
4. THE row for specs SHALL name `.kiro/specs/`, the row for steering SHALL name `.kiro/steering/`, the row for custom agents SHALL name `.kiro/agents/red-rabbit-reviewer.json`, the row for hooks SHALL name `.kiro/hooks/red-rabbit-guard.json` and `apps/line/docs/post-task-drill.json`, the row for the MCP server SHALL name `skeleton/redrabbit/mcpserver/` and `apps/guarddrill/guarddrill/mcpserver.py`, the row for powers SHALL name `apps/line/power/` and `apps/guarddrill/power/`, and the row for property tests SHALL name at least one test file that holds a Hypothesis test.
5. THE `The file that proves it` cell SHALL hold only repository-relative paths in code format, and each path SHALL exist in the repository.
6. THE root README SHALL name the Powers in its Status section as packaged, and SHALL remove the lines that say that the slice drill is not packaged as a Kiro power.
7. THE root README SHALL state which parts of the wiring are verified in a live session and which are not, using the results of Requirement 15 WHEN the Driver has recorded them, and `not yet run` otherwise.
8. THE edit of the root README SHALL be one added section plus the change of the lines named in criterion 6, and the root README is not a file that the `planter` spec edits.

### Requirement 14: Tests

**User Story:** As a maintainer, I want an offline test suite for the server, the powers and the hook, so that the wiring is checked on every run without Kiro and without credits.

#### Acceptance Criteria

1. THE test suite SHALL start each Server as a child process with an argument list, `shell=False`, `encoding="utf-8", errors="replace"`, and SHALL speak JSON-RPC to it over pipes, one JSON object per line.
2. THE test suite SHALL start no `kiro-cli`, and SHALL use a Stand_In found through a temporary `PATH` WHERE a test needs a `kiro-cli` to be launched (a `kiro-cli` that is not in the `PATH` of the test is also a case).
3. THE test suite SHALL use real temporary git repositories in the system temporary directory, SHALL mock no git call, and SHALL create every worktree outside the Repo and outside OneDrive.
4. THE test suite SHALL hold example tests for: `initialize` (both version branches); `tools/list` of the Line_Server and of the Guard_Server, each listing exactly its own tools; `tools/call` with valid arguments for `map`, `guard_map` and `task_promises`; `tools/call` with an invalid argument for every tool (missing, extra, wrong type, relative path, missing folder, `out` inside the Repo); an unknown method; an unknown tool; `ping`; a notification; and end of file on standard input. Every session test performs the handshake (`initialize`, then `notifications/initialized`) before `tools/list` or `tools/call`.
5. THE test suite SHALL hold example tests for: a Request_Line that is not valid JSON (the Server answers -32700 and answers the next request correctly); an empty line; a line over 1 048 576 bytes; a line with invalid UTF-8; a JSON array; and a request with a non-object `params`.
6. THE test suite SHALL hold an example test that every byte on standard output of a Server over a whole session (including a tool that prints and a child process that prints) parses as one Protocol_Line, and that each line ends with LF alone.
7. THE test suite SHALL hold example tests for the credits rule: a `drill` call with the default gates and no Confirm_Flag, a `plant` call with `confirm_credits` false, and a Confirm_Flag given as the string `"true"` each return a Tool_Error that starts with `NOT STARTED:`, start no child process, create no worktree, create no `out` folder, and leave the Stand_In's launch marker absent.
8. THE test suite SHALL hold an example test that a `drill` call with `gates` of `examples` and `full` against a real temporary git repository with one spec and one rabbit starts a Job, that `drill_status` returns `done`, that the summary matches the Drill_Record of the same inputs run through `python -m redrabbit drill`, and that the Repo has the same branches, refs and working tree after the call.
9. THE test suite SHALL hold an example test that a `guard_drill` call against a real temporary git repository with one workspace hook returns the same verdicts as `python -m guarddrill drill` for the same inputs, with the isolation backend that the test host offers.
10. THE test suite SHALL hold an example test for the Jobs: a second start while a Job runs is refused; `wait_seconds` of 0 returns `running` at once; a status call for an unknown `job_id` is a Tool_Error; end of file on standard input ends the child process.
11. THE test suite SHALL hold golden tests for each `plugin.json` and each `mcp.json` (valid UTF-8 JSON, no byte order mark, the required fields of Requirements 9 and 11, `mcp.json` lists only its own app's server and `autoApprove` only read-only tools of its own app), for each `SKILL.md` (front matter, the named tools exist in the tool set of its Server, the text forbids a shell), and for the Post_Task_Hook (valid JSON, trigger `PostTaskExec`, action type `agent`, the prompt names `task_promises`, `drill`, `DID_NOT_RUN` and `RED RABBIT:` and holds no `confirm_credits`).
12. THE test suite SHALL hold a test that the Kiro_Feature_Table lists the seven features and that every path in its last column exists, and a test that neither Power folder holds a hook or steering file.
13. THE test suite SHALL hold a Hypothesis test of property (a): FOR ALL tools and FOR ALL argument objects that fail a check of Requirement 3 (generated: wrong types, missing and extra properties, relative paths, missing folders, NUL characters, long strings), the answer is a Tool_Error, no child process starts, and every byte on standard output is a Protocol_Line.
14. THE test suite SHALL hold a Hypothesis test of property (b): FOR ALL `drill` and `plant` argument objects whose `confirm_credits` is not the boolean true, no `kiro-cli` launch is recorded by the Stand_In.
15. THE test suite SHALL hold a Hypothesis test of property (c): FOR ALL byte strings that are not a valid JSON object line, followed by a valid `ping`, the Server answers the `ping` and the process is still running.
16. THE test suite SHALL hold a round-trip test of the Protocol_Line codec: FOR ALL JSON-RPC response objects, parsing the written line gives an equal object.
17. THE test suite SHALL give every Hypothesis test that calls git or pytest, or starts a Server process, the settings `@settings(max_examples=10, deadline=None)`, and every other Hypothesis test the settings `@settings(max_examples=100, deadline=None)`.
18. THE test suite SHALL scan the new modules and the new tests for `open(` without `encoding=`, `shell=True`, `--trust-all-tools` and an import from `apps` in `skeleton/`, and any of them SHALL fail the test.
19. THE test suite SHALL hold a static planning check that compares every path that the tasks of this spec declare as created or edited with the Off_Limits_Tuple (a literal list in the test, with no `git diff` call), and a failure SHALL name the path; the check detects only a wrong declaration in the plan and SHALL NOT be described as a detection of an actual edit of an existing off-limits file.
20. THE test suite SHALL hold `pytest` and `hypothesis==6.150.0` as its only third-party dependencies.
21. THE test suite SHALL hold example tests for the lifecycle: `tools/list` and `tools/call` before `initialize` and before `notifications/initialized` each give -32002 and run nothing; a second `initialize` gives -32600; an `initialize` with each invalid member of Requirement 1.16 gives -32602 and leaves the state `new`; `notifications/initialized` before `initialize` is ignored; `ping` is answered in every state.
22. THE test suite SHALL hold example tests for the envelope: a `tools/call` without `id` (the Stand_In launch marker absent, no Job, no file, no `out` folder, one -32600 answer with `id` null), a `tools/call` for `drill` and for `plant` with `id` null, `true`, `1.0` and an object, and a message without `"jsonrpc": "2.0"`.
23. THE test suite SHALL hold a Hypothesis test: FOR ALL messages that fail the envelope, id or lifecycle rules of Requirement 1, no tool runs, no Job is registered, no file is written and no child process starts, and every byte on standard output is a Protocol_Line.
24. THE test suite SHALL hold tests for the Job_Table: concurrent starts from several threads register at most one Job (Requirement 7.13); a status reader sees only `running` or a complete result (7.14); a worker queued or validating when shutdown begins starts no child and answers `NOT STARTED: server stopping`; end of file leaves no child running, including a child that was registered while shutdown began (7.15, 7.16); every finished Job stays answerable after more than 20 Jobs (7.6); the `out` and Record_Path fields are present while a Job runs (7.11).
25. THE test suite SHALL hold example tests for the Metadata_Only_Allowance: the one checkbox transition from `[ ]` and from `[-]` to `[x]` is allowed and shows in `metadata_only_allowance`; a second changed line, another task's checkbox, another dirty path, an untracked file and a missing `task` each give `NOT STARTED:`.
26. THE test suite SHALL hold a test that no start mode of a Server writes anything but Protocol_Lines to standard output, and that a Handshake_Probe against each Server lists exactly its own tools.
27. THE test suite SHALL hold example tests for the credits rule of the child: `childcmd.drill_argv` with `confirm_credits` true holds `--confirm-credits` and no `--kiro-cli`, and without it holds no `--confirm-credits`; a `drill` call with the default gates, `confirm_credits` true and a Stand_In `kiro-cli` on the test `PATH` starts the child, the child does not exit with code 2 for want of the flag, and the Stand_In records its launch; and, FOR ALL subsets of the Gate_Names and for an absent `gates`, the Server's credit decision equals `inputs.gates_spend_credits` of the same list.

### Requirement 15: The Driver trials

**User Story:** As a judge, I want each claim that only a live Kiro session can settle to be tried once by a person and recorded, so that I can tell what is verified from what is documented.

#### Acceptance Criteria

1. THE Driver trials SHALL be run by the Driver in a terminal or in the IDE, SHALL start the real `kiro-cli` or the real IDE, and SHALL never be part of the test suite or be started by a Kiro session.
2. THE trial of the trust list SHALL run `kiro-cli chat --v3 --no-interactive --trust-workspace --trust-tools=@<server>/map` with a prompt that asks for the `map` tool on a stored Drill_Record, three times, and SHALL pass only WHEN the Server's own log (standard error file) records three completed `map` calls with `isError` false.
3. THE trust-list trial SHALL then run one call to a tool that is not named in `--trust-tools` (`task_promises`) and SHALL pass that part only WHEN the Server's log records no completed call of it.
4. THE trial SHALL read success from the Server's own record of each call, and SHALL not read it from the exit code of `kiro-cli`, because `kiro-cli` exits with code 0 when a tool is denied or a hook blocks.
5. THE trial SHALL record the server name and the tool ID forms that Kiro used (`@<server>/<tool>` and `mcp_<server>_<tool>`) for a workspace-level `.kiro/settings/mcp.json` server and for a server that comes from an installed Power, and the README of each Power SHALL be updated with the recorded names.
6. THE trial of long calls SHALL call `drill` on sample B (`red-rabbit-sample-b`, spec `.kiro/specs/retry-backoff`) with the five stored rabbits of `apps/line/acceptance-sample-b/` and the gates `examples` and `full`, SHALL record whether a single blocking call of more than 120 seconds survives in the IDE and in CLI V3 (a test server option holds the call open for a chosen number of seconds), and SHALL set the default of Wait_Seconds from that result.
7. THE trial SHALL compare the `drill` result with the Drill_Record of `python -m redrabbit drill` for the same run inputs, and SHALL pass only WHEN every cell label of every Criterion_Id and gate is equal.
8. THE trial of the hook SHALL copy the Post_Task_Hook into `.kiro/hooks/` of sample B, SHALL commit the implementation changes of one spec task of `retry-backoff` whose `_Requirements:` line names a Criterion_Id, SHALL then mark that task complete in a CLI V3 session or an IDE session (the record names which), and SHALL pass only WHEN the hook fires exactly once for that task, the agent uses the Task_Id of criterion 14, and the agent's report starts with `RED RABBIT:`.
9. THE hook trial SHALL record the trigger name that the surface shows, whether the `agent` action runs on that trigger, the Task_Id_Source, and the text of the report, and SHALL repeat one run with the `drill` tool made unavailable (the server disabled) and pass only WHEN the report starts with `RED RABBIT: DID_NOT_RUN`.
10. THE trial SHALL record the Kiro version and the date of each run in `apps/line/power/README.md` and in the README of Guard_Power, and SHALL name the trials that failed or were not run.
11. WHEN the repository is public (Mon 30), the maintainer SHALL import the Line_Power and the Guard_Power from the GitHub URL in the IDE (Add Custom Power, Import power from GitHub), SHALL check that the keywords wake each Power and that the tools are listed, and SHALL record the result and the date in each Power README.
12. THE CLI V3 install of a Power SHALL be tried by local path only, and the README SHALL say that GitHub-URL install is documented for the IDE only.
13. THE trial results SHALL be written in a record file in each Power folder (`apps/line/power/TRIALS.md` and `apps/guarddrill/power/TRIALS.md`) with one line per trial: the trial, the surface, the Kiro version, the date, `passed`, `failed` or `not run`, and the evidence.
14. THE blocking trial T10 (task identifier) SHALL prove, in a live CLI V3 or IDE session, the exact context or correlation mechanism by which the agent of the Post_Task_Hook learns the Task_Id of the task that just finished (the field or value, its name, and its form), SHALL pass only WHEN the Task_Id read by the agent equals the id of the task that was marked complete in three runs on three different tasks, and SHALL record `failed` WHEN the agent has to infer the task, in which case the hook stays `BLOCKED` (Requirement 12.13) and reports `RED RABBIT: DID_NOT_RUN: task identifier unavailable`.
15. THE trial T11 (checkbox allowance) SHALL, after T10 has passed, mark a task complete with its implementation committed and SHALL pass only WHEN the `drill` call of the hook succeeds with a `metadata_only_allowance` that names the `tasks.md` path and the Task_Id, and SHALL then repeat the run with one extra dirty path and with a second changed line in `tasks.md` and pass only WHEN each gives `NOT STARTED:` and the report `RED RABBIT: DID_NOT_RUN`.
16. THE trial T12 (lane baseline) SHALL be run by the Driver before the merge: the Driver SHALL run `git diff --name-only <merge-base>..HEAD` on the wiring lane, SHALL compare the output with the Off_Limits_Tuple, and SHALL pass only WHEN no listed path appears; this check detects an edit of an existing off-limits file in the wiring lane only as far as the commits of that lane go, and it does not detect an edit that the `planter` lane makes.
17. THE install trial SHALL run the Handshake_Probe (Requirement 8.7) against each console script, SHALL pass only WHEN the Protocol_Lines of `initialize` and `tools/list` list exactly the tools of that app, and SHALL use no `--list-tools` argument.

## Open Design Questions

1. **The default of Wait_Seconds and the shape of long runs.** Default: start tool, status tool and Jobs (Requirement 7), with a wait of 20 seconds because the docs name no tool-call timeout. The design may keep a start-and-poll shape, or move to a blocking call if the Driver trial of Requirement 15.6 shows that a call of more than 120 seconds survives in the IDE and in CLI V3. The trial settles it, not the design.
2. **How the Line drill is selected for a subset of criteria.** Default: a temporary Rabbit_Folder with the matching entries (Requirement 5.3). The design confirms that `manifest.load_rabbits` accepts it unchanged and says how the temporary folder is removed.
3. **How the console scripts reach the PATH that Kiro uses.** Default: pip install into a user-level or pipx-style environment, with the absolute-path fallback of Requirement 8.7. The design says which of the two the README recommends on Windows 11 and on Linux, and the Driver trial of Requirement 15.5 records which one worked.
4. **Where the `plant` tool is added.** Default: the Line_Server lists `plant` only when `redrabbit.planter` is found (Requirement 5.1). The design says whether the group that builds the Line tools registers it at once or whether a late task does (Requirement 5.13), by reading the state of the `planter` branch when the build starts.
5. **How the Server learns the installed server name for the hook prompt.** Default: the prompt names the server by the name of the Driver record (Requirement 12.4). The design says how the README and the hook file stay in step.
6. **Whether `tasks.md` is read from the working tree or from `HEAD`.** Default: the working tree, because the task status changes there (Requirement 5.8). The design says what happens WHEN the working tree and `HEAD` hold different criteria.
7. **Process-tree termination of a Job.** Default: Windows job object or `taskkill /T` and Linux process group (Requirement 7.7). The design picks one for each platform and says how the test checks that no child survives.
