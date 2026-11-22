# Implementation Plan: Wiring (MCP servers, powers, post-task hook)

## Overview

The plan has six groups: (1) the MCP framework and server loop; (2) the Line tools and the Job table; (3) the Guard Drill server; (4) the two powers and their golden tests; (5) the post-task hook file, the Kiro_Feature_Table, the scan and lane-conflict tests, and the conditional `plant` tool; (6) the Driver trials, which come last and are run by the Driver by hand.

Rules that apply to every task:

- Python 3.12, standard library plus `pytest` and `hypothesis==6.150.0` only. Use the existing `.venv`. Never install or upgrade a package.
- The framework is `skeleton/redrabbit/mcpserver/`. It never imports from `apps/`. The Guard server is `apps/guarddrill/guarddrill/mcpserver.py` and imports the framework from `redrabbit`.
- Every `open()` and every file write passes `encoding="utf-8"`. Every subprocess uses an argument list, never `shell=True`, with `encoding="utf-8", errors="replace"`. JSON files the spec ships are UTF-8 with no byte order mark and LF endings.
- Tests use real temporary git repositories under `tempfile.mkdtemp()`. No test mocks a git call. No worktree is created inside the repository or under OneDrive.
- No test starts the real `kiro-cli`. A test that needs one puts a Stand_In named `kiro-cli` (and `kiro-cli.cmd` on Windows) on a temporary `PATH` that holds nothing else.
- Any Hypothesis test that calls git or pytest, or starts a Server process, uses `@settings(max_examples=10, deadline=None)`. Every other Hypothesis test uses `@settings(max_examples=100, deadline=None)`. Each Hypothesis test carries the comment `Feature: wiring, Property <n>: <title>`.
- Windows 11 with PowerShell is the primary platform and Linux must also work. A test that needs something the host lacks (an isolation backend, a symbolic link) is skipped with a stated reason.
- Lane rule: this spec edits and creates none of the files listed in the Background of the requirements for the `planter` spec (see "Off-limits files" in the design). It imports from them and calls the `python -m redrabbit` command line only.
- Every task is required. The checkbox form of every task is `- [ ] N.M Title`.

Decision flagged for the user (design D10): with `require_clean` as written in Requirement 4.10, a finished task whose edits (including the `tasks.md` checkbox) are uncommitted makes the hook report `DID_NOT_RUN`. Task 5.1 applies the mitigation that the design states: keep the requirement as written, tell the user in the Power README to commit after each task, and record the risk. The alternative (ignore the spec folder's own `tasks.md` in the clean check) changes Requirement 4.10 and needs a requirements change, so it is not built. Tell the Driver if you want it.

Driver-only steps (group 6) are not run by a Kiro session or by the test suite. Each says **Driver runs this**.

## Tasks

- [ ] 1. MCP framework and server loop
  - [ ] 1.1 Create the package scaffold, constants, protocol codec and test support
    - Create `skeleton/redrabbit/mcpserver/` with `__init__.py` (docstring only), `consts.py` (`PROTOCOL_VERSIONS`, `DEFAULT_WAIT_SECONDS = 20`, `MAX_WAIT_SECONDS = 120`, `MAX_LINE_BYTES = 1_048_576`, path and size limits) and `protocol.py` (`encode_line`, `decode_line`, `LineReader` with a bounded read, `error_response`, `result_response`, the error codes). Escape U+2028 and U+2029 by hand.
    - Create `skeleton/redrabbit/mcpserver/README.md`.
    - Create `skeleton/tests/_mcp_client.py` (start a Server as a child with `shell=False`, pipes, a stderr drain thread, `send`, `send_bytes`, `read_line`, `close`) and `skeleton/tests/_mcp_standins.py` (the `kiro-cli` Stand_In with a launch marker, a slow child that prints on both streams and spawns a heartbeat grandchild, and a test-only server module that registers a tool that prints to standard output).
    - A fixture asserts that the temporary path holds no `OneDrive`.
    - _Requirements: 1.1, 2.5, 2.9, 2.10, 7.10, 14.1, 14.2, 14.3_

  - [ ] 1.2 Implement the Server loop, dispatch and entry point
    - Create `framework.py`: `ToolSpec`, `ToolResult`, `ToolFault`, `Server` with `handle` (pure dispatch) and `serve`.
    - `serve` binds the protocol output to a duplicate of descriptor 1, points descriptor 1 and `sys.stdout` at standard error, guards writes with a lock, runs `tools/call` on worker threads, catches an unhandled tool exception into a Tool_Error that names the type, logs one line per call (tool name, Job_Id, outcome, no argument value) to standard error, and exits with 0 at end of file after stopping every Job.
    - Implement the method table: `initialize` (version negotiation), `ping`, `tools/list` (schema generated from the `ToolSpec`), `tools/call`, the two silent notifications, -32601, -32602, -32600, -32700, the overlong line and the invalid UTF-8 line.
    - Create `__main__.py` with `main(argv)` and `--list-tools`. Take `serverInfo.version` from `importlib.metadata`, with a `pyproject.toml` fallback for a checkout.
    - Add `redrabbit-mcp = "redrabbit.mcpserver.__main__:main"` to `[project.scripts]` of `skeleton/pyproject.toml`.
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 1.12, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 2.11, 8.1, 8.5_

  - [ ] 1.3 Implement the argument checker and its example tests
    - Create `argcheck.py`: `check_arguments`, `check_path`, `check_out`, `check_wait`, a pure inside-the-Repo helper (the skeleton cannot import `guarddrill`), and one function per check in the fixed order of the design. Booleans are not accepted as integers.
    - Reject `kiro_cli`, `command`, `env` and `shell` by the undeclared-property rule.
    - Create `skeleton/tests/test_mcp_argcheck.py`: one example per fault kind (missing, extra, wrong type, empty, over-long, NUL, relative path, missing folder, `out` inside the Repo, `out` an existing file, `out` a non-empty folder, `wait_seconds` 121, -1, 1.5 and `true`) and the order of the checks.
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.11, 3.13, 14.4_

  - [ ] 1.4 Write property test for the Protocol_Line codec round trip
    - File: `skeleton/tests/test_mcp_properties.py` (this is the file the README table names).
    - **Property 6: The Protocol_Line codec round-trips**
    - **Validates: Requirements 1.1, 2.5, 14.16**

  - [ ] 1.5 Write property test for protocol version negotiation
    - File: `skeleton/tests/test_mcp_prop_negotiation.py`.
    - **Property 7: Protocol version negotiation**
    - **Validates: Requirements 1.2, 1.3**

  - [ ] 1.6 Write property test for response id equality
    - File: `skeleton/tests/test_mcp_prop_ids.py`.
    - **Property 4: The response id equals the request id**
    - **Validates: Requirements 1.6, 1.7, 1.10**

  - [ ] 1.7 Write property test for a bad request line never stopping the Server
    - File: `skeleton/tests/test_mcp_prop_badlines.py`. Starts a Server process, so use `@settings(max_examples=10, deadline=None)`.
    - **Property 3: A bad request line never stops the Server**
    - **Validates: Requirements 1.9, 2.1, 2.2, 2.3, 2.4, 14.15**

  - [ ] 1.8 Write property test for standard output holding only Protocol_Lines
    - File: `skeleton/tests/test_mcp_prop_stdout.py`. Starts a Server process with the test-only tool that prints, so use `@settings(max_examples=10, deadline=None)`.
    - **Property 5: Standard output holds only Protocol_Lines**
    - **Validates: Requirements 2.5, 2.6, 14.6**

  - [ ] 1.9 Write the protocol and session example tests
    - Files: `skeleton/tests/test_mcp_protocol.py` and `skeleton/tests/test_mcp_session.py`.
    - `initialize` (both version branches), `tools/list`, `ping`, a notification, an unknown method, an unknown tool, end of file with exit code 0, `--list-tools`, and `serverInfo.version` equal to `pyproject.toml`.
    - A line that is not JSON (the next request is answered), an empty line, a line over 1 048 576 bytes, invalid UTF-8, a JSON array, a request with a non-object `params`.
    - Every byte on standard output over a whole session, including a tool that prints and a child that prints, parses as one Protocol_Line ending in LF alone.
    - _Requirements: 1.2, 1.3, 1.5, 1.6, 1.7, 1.8, 1.9, 1.11, 1.12, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.11, 14.4, 14.5, 14.6_

  - [ ] 1.10 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [ ] 2. Line tools and the Job table
  - [ ] 2.1 Implement the Job table, the child runner and the child command builders
    - Create `jobs.py`: `JobState`, `Job`, `JobTable` (one running Job at a time, 20 finished Jobs kept, `start`, `wait`, `stop_all`) and `ChildRun` (one `Popen`, `stdin=DEVNULL`, captured output drained by threads and kept to the last 64 KiB, an injectable runner for tests).
    - Tree end: Windows starts with `CREATE_NEW_PROCESS_GROUP` and ends with `taskkill /PID <pid> /T /F` as an argument list; Linux starts with `start_new_session=True` and ends with `os.killpg` (`SIGTERM`, 5 seconds, `SIGKILL`). Wait at most 30 seconds, write one line to standard error that names the Job_Id and the live list, and mark an ended Job `failed` with reason `interrupted`.
    - Create `childcmd.py`: `drill_argv`, `guard_argv`, `plant_argv`, each a list that starts `sys.executable, "-m", <module>, <subcommand>`, one element per value, and never `--kiro-cli`.
    - _Requirements: 2.6, 3.13, 4.6, 4.7, 4.8, 4.9, 7.1, 7.2, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9_

  - [ ] 2.2 Implement the summary, criteria filter and task-promises modules
    - Create `summary.py` (`drill_summary` built from `mapview.build_map_view`, `guard_summary` copying the record's own verdicts and layers, no verdict of its own).
    - Create `critfilter.py` (`filter_rabbits`: keep matching entries of `rabbits.json` with their keys unchanged, copy `*.diff` byte for byte into `<system temp>/red-rabbit-mcp-<32 hex>/rabbits`, copy `planter-record.json` unchanged when present, return the matched ids, and have the caller remove the folder at Job end).
    - Create `taskpromises.py` (`find_task`, `split_requirements`, `TaskPromises`): the checkbox id is the first token after the checkbox, the `_Requirements:` line is split on commas, `matched` equals criterion ids in order, `unmatched` holds the rest, and `requirements_source` is `working tree`.
    - _Requirements: 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 6.6, 6.9_

  - [ ] 2.3 Implement the Line tools and the Line_Server
    - Create `linetools.py` with `drill`, `drill_status`, `task_promises`, `map` and `build_line_server(jobs=None, find_planter=...)`, and wire `__main__.py` to it. Register `plant` only through a registry line guarded by `importlib.util.find_spec("redrabbit.planter")` (the tool itself is task 5.6).
    - `drill`: the fixed check order, the credits rule (`NOT STARTED:` unless `confirm_credits is True`, default gates include `reviewer`), `criteria` checked against the Requirements_File at `HEAD`, `NOT TESTED:` when no rabbit matches, `require_clean` with up to 20 paths, `repo_head` (12 characters) and `repo_dirty` in the result, a Job with a wait of `wait_seconds`, the summary read from the stored record with `rendercmd.load_record`, and output paths only when the file exists.
    - `drill_status`, `task_promises` and `map` as designed. `map` checks the size with `os.stat` before the read and writes no file.
    - Run no git command that changes a branch, ref, index or working tree, and create no worktree. The Line_Server lists no Guard tool.
    - `require_clean` note (design D10): implement Requirement 4.10 as written. A changed `tasks.md` counts as a change, and the `NOT STARTED:` text names the changed paths so the cause is visible.
    - _Requirements: 3.5, 3.6, 3.7, 3.9, 3.10, 4.1, 4.2, 4.3, 4.5, 4.6, 4.7, 4.8, 4.9, 4.10, 4.11, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 5.11, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 8.4_

  - [ ] 2.4 Write property test for child commands being argument lists
    - File: `skeleton/tests/test_mcp_prop_childcmd.py`.
    - **Property 11: Child commands are argument lists with no override**
    - **Validates: Requirements 3.13, 4.6**

  - [ ] 2.5 Write property test for the Job table rules
    - File: `skeleton/tests/test_mcp_prop_jobs.py`. Use `hypothesis.stateful` with a fake child.
    - **Property 12: Job table rules**
    - **Validates: Requirements 7.2, 7.3, 7.4, 7.5, 7.6, 7.8**

  - [ ] 2.6 Write property test for the criteria filter
    - File: `skeleton/tests/test_mcp_prop_critfilter.py`.
    - **Property 9: The criteria filter keeps exactly the matching rabbits**
    - **Validates: Requirements 3.10, 5.3, 5.4**

  - [ ] 2.7 Write property test for task-promises splitting
    - File: `skeleton/tests/test_mcp_prop_taskpromises.py`.
    - **Property 13: `task_promises` splits requirement tokens exactly**
    - **Validates: Requirements 5.8, 5.9**

  - [ ] 2.8 Write property test for the summary coming from the stored record
    - File: `skeleton/tests/test_mcp_prop_summary.py`. Reuse the existing Drill_Record strategies; the `map` tool part runs in process.
    - **Property 10: The summary comes from the stored record**
    - **Validates: Requirements 5.5, 5.6, 5.10, 6.6, 6.7, 6.9**

  - [ ] 2.9 Write property test for a failed argument check being a Tool_Error
    - File: `skeleton/tests/test_mcp_prop_args.py`. The check phase runs in process with a recording runner (100 examples); one session test reads standard output bytes through a Server process (`@settings(max_examples=10, deadline=None)`).
    - **Property 1: A failed argument check is a Tool_Error and nothing else**
    - **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13, 14.13**

  - [ ] 2.10 Write property test for `kiro-cli` never starting without `confirm_credits`
    - File: `skeleton/tests/test_mcp_prop_credits.py`. Uses the Stand_In on a temporary `PATH`, so use `@settings(max_examples=10, deadline=None)`. Cover `plant` only when the tool is registered.
    - **Property 2: `kiro-cli` is never started without `confirm_credits` true**
    - **Validates: Requirements 4.1, 4.2, 4.3, 4.4, 5.12, 14.14**

  - [ ] 2.11 Write property test for `out` inside the Repo
    - File: `skeleton/tests/test_mcp_prop_outpath.py`. Uses real temporary git repositories, so use `@settings(max_examples=10, deadline=None)`. Use symbolic links only where the host allows them.
    - **Property 8: `out` inside the Repo is always refused**
    - **Validates: Requirements 3.5**

  - [ ] 2.12 Write the Line tool, Job and credits example tests
    - Files: `skeleton/tests/test_mcp_linetools.py`, `skeleton/tests/test_mcp_jobs.py`, `skeleton/tests/test_mcp_credits.py`.
    - `map` and `task_promises` with valid arguments; an invalid argument for every Line tool.
    - A `drill` with `gates` of `examples` and `full` on a real temporary repository with one spec and one rabbit: the Job starts, `drill_status` returns `done`, the summary equals the Drill_Record of `python -m redrabbit drill` for the same inputs, and branches, refs, working tree and tracked-file hash are unchanged afterwards.
    - Jobs: a second start is refused, `wait_seconds` 0 returns `running` at once, an unknown `job_id` is a Tool_Error, `ping` is answered while a Job runs, end of file ends the child and its grandchild (heartbeat file stops moving).
    - Credits: default gates with no flag, `plant` with `false` (when registered), and the flag as the string `"true"` each give `NOT STARTED:`, leave the Stand_In marker absent and create no `out` folder; a `kiro-cli` missing from `PATH` is also a case.
    - `require_clean` with a dirty tree (including a changed `tasks.md`) and a clean tree; `repo_head` and `repo_dirty`; a Containment failure of the child is relayed unchanged.
    - _Requirements: 4.1, 4.2, 4.3, 4.7, 4.8, 4.9, 4.10, 4.11, 5.5, 5.8, 5.10, 7.1, 7.2, 7.3, 7.4, 7.5, 7.7, 7.9, 14.4, 14.7, 14.8, 14.10_

  - [ ] 2.13 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [ ] 3. Guard Drill server
  - [ ] 3.1 Implement the Guard_Server and the Guard Drill packaging
    - Create `apps/guarddrill/guarddrill/mcpserver.py` with `guard_drill`, `guard_drill_status`, `guard_map`, `build_guard_server(jobs=None)` and `main(argv)` (with `--list-tools`). It imports the framework from `redrabbit` and registers only the Guard tools. There is no tool for `live` or `compare`.
    - `guard_drill`: `project` must be an existing folder with a `.git` entry (same check as the command line), `timeout` finite and in (0, 3600], `out` outside the project through `textutil.check_output_path`, `confirm_credits` accepted and ignored, `rules` left to the child's own check. On `done`, read `guard-drill-record.json` with `record.load_record` and return counts, per-rule verdicts and layers, and the paths of the record and `guard-map.txt`.
    - `guard_map`: size check, `record.load_record`, `guardmap.render_map`, no file written, no child started.
    - Edit `apps/guarddrill/pyproject.toml`: add `[build-system]`, `[tool.setuptools.packages.find]` with `include = ["guarddrill*"]`, `dependencies = ["redrabbit"]` and `guarddrill-mcp = "guarddrill.mcpserver:main"`. Keep the standard library as the only other dependency.
    - Add one sentence each to `apps/guarddrill/README.md` and `skeleton/README.md` that names the server.
    - _Requirements: 4.4, 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 6.9, 8.2, 8.3, 8.4, 8.5_

  - [ ] 3.2 Write property test for the tool sets being disjoint and complete
    - File: `apps/guarddrill/tests/test_mcpserver_prop_toolsets.py` (it lives in `apps/` so that the skeleton never imports `guarddrill`). Starts both Servers with `--list-tools` and `tools/list`, so use `@settings(max_examples=10, deadline=None)` for process parts and 100 for in-process parts.
    - **Property 14: Tool sets are disjoint and complete per server**
    - **Validates: Requirements 1.4, 3.13, 5.1, 6.1, 8.4, 11.6**

  - [ ] 3.3 Write property test for Guard argument checks
    - File: `apps/guarddrill/tests/test_mcpserver_prop_args.py`. Guard instance of the property; in-process with a recording runner.
    - **Property 1: A failed argument check is a Tool_Error and nothing else**
    - **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.8, 3.11, 3.12, 3.13, 6.3, 6.4**

  - [ ] 3.4 Write property test for Guard tools never starting `kiro-cli`
    - File: `apps/guarddrill/tests/test_mcpserver_prop_credits.py`. Uses the Stand_In on a temporary `PATH`, so use `@settings(max_examples=10, deadline=None)`.
    - **Property 2: `kiro-cli` is never started without `confirm_credits` true**
    - **Validates: Requirements 4.4, 6.2**

  - [ ] 3.5 Write property test for `guard_drill` refusing `out` inside the project
    - File: `apps/guarddrill/tests/test_mcpserver_prop_outpath.py`. Uses real temporary git repositories, so use `@settings(max_examples=10, deadline=None)`.
    - **Property 8: `out` inside the Repo is always refused**
    - **Validates: Requirements 3.5, 6.5**

  - [ ] 3.6 Write property test for the Guard summary and map
    - File: `apps/guarddrill/tests/test_mcpserver_prop_summary.py`. Reuse the existing Guard_Record strategies.
    - **Property 10: The summary comes from the stored record**
    - **Validates: Requirements 6.6, 6.7, 6.9**

  - [ ] 3.7 Write the Guard server example tests
    - File: `apps/guarddrill/tests/test_mcpserver.py`.
    - `tools/list` lists exactly the three Guard tools; an invalid argument for every tool; `guard_map` with a valid and an invalid record.
    - A `guard_drill` on a real temporary repository with one workspace hook returns the same verdicts as `python -m guarddrill drill` for the same inputs, with the isolation backend that the host offers (skip with a reason if none).
    - The Stand_In records no launch for any Guard call; a second start while a Job runs is refused.
    - _Requirements: 4.4, 6.1, 6.2, 6.3, 6.6, 6.7, 6.8, 7.5, 14.4, 14.9_

  - [ ] 3.8 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [ ] 4. Powers and golden tests
  - [ ] 4.1 Create the Line_Power
    - Create `apps/line/power/` with `plugin.json`, `mcp.json`, `README.md`, `TRIALS.md` and `skills/drill/SKILL.md` and `skills/map/SKILL.md`. Write the files in the golden shapes of the design. Do not edit `apps/line/README.md` (planter lane).
    - `plugin.json`: `$schema`, `name` `red-rabbit-line`, `version` equal to the `skeleton/pyproject.toml` version, a description of at most 200 characters, `author`, `keywords` (including `red rabbit`, `rabbit`, `promise map`, `drill`, `acceptance criteria`, `mutation`, `gate`), `homepage`, `repository`, `license` read from the root `LICENSE`. No file path and no hook.
    - `mcp.json`: one server `red-rabbit`, `type` `stdio`, `command` `redrabbit-mcp`, no `args`, no `env`, `autoApprove` of `map`, `task_promises`, `drill_status` only, no absolute path, no `${`.
    - Skills: front matter `name` equal to the folder name and a one-sentence `description`, numbered steps that name the MCP tools, forbid `python -m redrabbit`, `kiro-cli`, `git worktree` and any shell, set `confirm_credits` only when the user said so, call `drill_status` until `done` or `failed`, report `DID_NOT_RUN` with the reason and never as a pass, and write no drill output into the repo. No `scripts/` folder.
    - README in the order of Requirement 8.7: prerequisites, pip commands (Windows `python -m pip install --user`, Linux the same), the `redrabbit-mcp --list-tools` check, the absolute-path fallback, the installed server name `power-red-rabbit-line-red-rabbit` and its trust entry, the tool list and which tools need `confirm_credits`, the sentence that the Power starts nothing until a tool is called, and the sentence that GitHub-URL install is documented for the IDE only.
    - `TRIALS.md`: the line format and one `not run` line for each of T1 to T9.
    - _Requirements: 8.6, 8.7, 8.8, 9.1, 9.2, 9.3, 9.4, 9.5, 9.7, 9.8, 10.1, 10.2, 10.3, 10.4, 10.5, 10.7, 10.8, 11.1, 11.2, 11.3, 11.4, 11.5, 11.7, 15.12, 15.13_

  - [ ] 4.2 Create the Guard_Power
    - Create `apps/guarddrill/power/` with `plugin.json`, `mcp.json`, `README.md`, `TRIALS.md` and `skills/drill-guards/SKILL.md`.
    - `plugin.json`: `name` `red-rabbit-guard-drill`, `version` equal to the `apps/guarddrill/pyproject.toml` version, keywords `red rabbit`, `guard drill`, `guard`, `hook`, `fail-open`, `permission rule`, `kiro hook`. The two keyword lists share only `red rabbit`.
    - `mcp.json`: one server `red-rabbit-guard`, `command` `guarddrill-mcp`, `autoApprove` of `guard_map` and `guard_drill_status` only.
    - Skill `drill-guards`: call `guard_drill` then `guard_drill_status`, report each rule as HELD or LET THROUGH with the layer that held, say the first run is an offline replay that needs no Kiro login and no credits, forbid `python -m guarddrill` and any shell, and write no drill output into the repo.
    - README as for the Line_Power, with the installed name `power-red-rabbit-guard-drill-red-rabbit-guard`, plus the sentence that this Power ships no Post_Task_Hook because Criterion_Ids and task links exist only for the Line drill.
    - _Requirements: 8.6, 8.7, 8.8, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 10.1, 10.2, 10.3, 10.6, 10.7, 10.8, 11.1, 11.2, 11.3, 11.4, 11.5, 11.7, 12.12, 15.12, 15.13_

  - [ ] 4.3 Write the golden tests for the powers
    - File: `skeleton/tests/test_mcp_powers.py` (reads files; runs `python -m guarddrill.mcpserver --list-tools` only for the Guard side and skips with a reason if `guarddrill` is not importable).
    - Each `plugin.json` and `mcp.json`: valid UTF-8 JSON, no byte order mark, the required fields, `version` equal to the matching `pyproject.toml`, keyword rules, only its own server, `autoApprove` only read-only tools of its own app, no absolute path, no `${`, no `env`.
    - Each `SKILL.md`: front matter, numbered steps, every tool named exists in the tool set of its Server, the text forbids a shell, no `scripts/` folder.
    - Running the `command` of each `mcp.json` with `--list-tools` lists exactly that app's tools.
    - Neither Power folder holds a hook file or a steering file. The installed server name is derived from `plugin.json` and `mcp.json` and appears in the README.
    - _Requirements: 8.6, 9.2, 9.3, 9.4, 9.5, 9.6, 9.8, 10.1, 10.2, 10.3, 10.8, 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 14.11, 14.12_

  - [ ] 4.4 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [ ] 5. Hook file, Kiro_Feature_Table, lane tests and the conditional plant tool
  - [ ] 5.1 Create the post-task hook file and document it
    - Create `apps/line/docs/post-task-drill.json` in the exact shape of the design: version `v1`, trigger `PostTaskExec`, action type `agent`, a prompt that names `task_promises`, `drill`, `drill_status`, the installed server name `power-red-rabbit-line-red-rabbit`, `DID_NOT_RUN`, `RED RABBIT:` (`RAN` or `DID_NOT_RUN`), `require_clean` true, gates `examples` and `full` only, no `confirm_credits`, no shell, no file edit. UTF-8, no byte order mark.
    - Add to `apps/line/power/README.md`: the same JSON in a fenced block between two marker comments, the PowerShell and Linux copy commands, the sentence that the Power itself holds no hook, and the marker `UNVERIFIED IN A LIVE SESSION` next to the trigger name and the action type.
    - Decision (design D10): keep `require_clean` as written, and add to the README the warning that a finished task changes the `tasks.md` checkbox, so the hook reports `DID_NOT_RUN` until the user commits; tell the user to commit after each task. Flag this to the user as a choice they may reverse by a requirements change.
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7, 12.8, 12.9, 12.10, 12.11, 4.10_

  - [ ] 5.2 Write the golden test for the hook file
    - File: `skeleton/tests/test_mcp_hookfile.py`.
    - Valid UTF-8 JSON without a byte order mark; trigger `PostTaskExec`; action type `agent`; the prompt holds `task_promises`, `drill`, `DID_NOT_RUN`, `RED RABBIT:` and the installed server name derived from the power files; the prompt holds no `confirm_credits`, no `reviewer` in a gate list and no instruction to run a shell.
    - The fenced JSON in the Power README equals the file after LF normalisation.
    - A README line holds `UNVERIFIED IN A LIVE SESSION` only while `TRIALS.md` has no `passed` line for the hook trial.
    - The Guard_Power folder holds no hook file.
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.7, 12.8, 12.9, 12.10, 12.12, 14.11_

  - [ ] 5.3 Add the Kiro_Feature_Table to the root README
    - Edit `README.md`: one added section with the table of the design (columns `Kiro feature`, `Its one job here`, `The file that proves it`; rows specs, steering, custom agents, hooks, MCP server, powers, property tests; paths in code format, repository-relative; the property-test row names `skeleton/tests/test_mcp_properties.py`).
    - Add the short verified or `not yet run` list that mirrors the `TRIALS.md` files, mark the two Powers as packaged in the Status section, and remove the lines that say the slice drill is not packaged as a Kiro power. Make no other edit.
    - If a path named in the table does not exist (for example `.kiro/hooks/red-rabbit-guard.json` or `.kiro/agents/red-rabbit-reviewer.json`), do not create it; report the path in the task result so the user can decide.
    - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 13.7, 13.8_

  - [ ] 5.4 Write the README table test
    - File: `skeleton/tests/test_mcp_readme.py`.
    - The table has three columns and the seven feature names, no two `Its one job here` cells are equal, every backticked path in the last column exists, and the Status section no longer says the slice drill is not packaged.
    - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 14.12_

  - [ ] 5.5 Write the scan tests and the lane-conflict test
    - File: `skeleton/tests/test_mcp_scans.py`.
    - Scan the new modules and tests for `open(` without `encoding=`, `shell=True`, `--trust-all-tools`, an import from `apps` inside `skeleton/`, and a `--kiro-cli` argument in `childcmd.py`.
    - Pin that `drillcmd.DEFAULT_GATES`, `RECORD_NAME`, `TEXT_NAME` and `HTML_NAME` exist, so a rename in the planter lane fails loudly.
    - Lane test with no `git diff` call: hold the literal tuple `PLANTER_OFF_LIMITS` of the design, and assert that no file this spec creates has a path in it and that no new module or test of this spec opens a path in it for writing.
    - Assert that `pytest` and `hypothesis==6.150.0` are the only third-party imports of the new tests.
    - _Requirements: 2.10, 3.13, 8.3, 14.18, 14.19, 14.20_

  - [ ] 5.6 Add the `plant` tool (conditional on the planter state)
    - At the start of this task, check whether `redrabbit.planter` can be found (`importlib.util.find_spec`, no import). If it is found, add `skeleton/redrabbit/mcpserver/plantool.py` and register `plant` in `linetools.build_line_server` by one registry line. If it is not found, add the module anyway but leave it unregistered, and say so in the task result so the user can finish this task after the planter merges.
    - `plant`: required `repo`, `spec`, `out`, `confirm_credits`; optional `per_promise`, `promise`, `controls`, `wait_seconds`. It is always a Credit_Tool_Call and runs `[sys.executable, "-m", "redrabbit", "plant", ...]` as a Job with the same rules as `drill`. Read the flag names from the planter's published command line at this time.
    - Add the `plant` lines to the Line_Power skill files and README tool list only when the tool is registered.
    - Touch only new modules of this spec, `linetools.py`, and Line_Power files. Edit no file of the planter lane.
    - Write `skeleton/tests/test_mcp_plant.py`: `tools/list` has `plant` exactly when the planter is present; `plant` with `confirm_credits` false or missing gives `NOT STARTED:` and leaves the Stand_In marker absent.
    - _Requirements: 4.1, 4.2, 5.1, 5.12, 5.13, 14.7_

  - [ ] 5.7 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

- [ ] 6. Driver trials (run last, by the Driver)
  - [ ] 6.1 Build the trial support and the runbook
    - Add a `--trial-hold` option to `skeleton/redrabbit/mcpserver/__main__.py` that registers one extra tool `hold` (argument `seconds`, an integer 0 to 600) that waits that long and returns. It is off by default and never listed otherwise. A test file `skeleton/tests/test_mcp_trialhold.py` checks that it is absent by default and present with the option.
    - Create `apps/line/docs/driver-trials.md`: for T1 to T9, the exact command (for example `kiro-cli chat --v3 --no-interactive --trust-workspace --trust-tools=@<server>/map` with the server's standard error sent to a log file), the pass condition read from the Server's own log and never from the exit code of `kiro-cli`, and the `TRIALS.md` line to write.
    - Pin the log line shape (tool name, Job_Id, outcome) in a test so the runbook can grep it.
    - Trials never run in the test suite and never start from a Kiro session.
    - _Requirements: 2.7, 7.10, 15.1, 15.2, 15.4, 15.6_

  - [ ] 6.2 Run trials T1, T2 and T3 (trust list and names)
    - **Driver runs this.** T1: three `map` calls with `--trust-tools=@<server>/map`, pass when the Server log shows three completed calls with `isError` false. T2: one `task_promises` call with the same trust list, pass when the log shows no completed call. T3: record the server and tool ID forms (`@<server>/<tool>` and `mcp_<server>_<tool>`) for a workspace `.kiro/settings/mcp.json` server and for an installed Power.
    - Write one line per trial to `apps/line/power/TRIALS.md` and `apps/guarddrill/power/TRIALS.md` (trial, surface, Kiro version, date, `passed`, `failed` or `not run`, evidence). Update both Power READMEs with the recorded names. If the installed name differs from the design, change the test constant, the README and the hook prompt together.
    - _Requirements: 8.8, 15.1, 15.2, 15.3, 15.4, 15.5, 15.10, 15.13_

  - [ ] 6.3 Run trials T4 and T5 (long calls and result equality)
    - **Driver runs this.** T4: on `red-rabbit-sample-b` (spec `.kiro/specs/retry-backoff`) with the five stored rabbits of `apps/line/acceptance-sample-b/` and gates `examples` and `full`, use `--trial-hold` to record whether a blocking call over 120 seconds survives in the IDE and in CLI V3. Set `DEFAULT_WAIT_SECONDS` in `consts.py` from the result; keep the cap at 120.
    - T5: pass only when every cell label of every Criterion_Id and gate of the `drill` tool result equals the Drill_Record of `python -m redrabbit drill` for the same run inputs.
    - Record both in the two `TRIALS.md` files.
    - _Requirements: 7.10, 15.6, 15.7, 15.10, 15.13_

  - [ ] 6.4 Run trials T6 and T7 (the hook)
    - **Driver runs this.** T6: copy the hook into `.kiro/hooks/` of sample B, finish one `retry-backoff` task whose `_Requirements:` line names a Criterion_Id, commit as the README says (design D10), in a CLI V3 or IDE session. Pass when the hook fires exactly once and the report starts with `RED RABBIT:`. Record the surface, the trigger name shown, whether the `agent` action runs, whether the event carries the task id, and the report text. Also run once without committing and record whether the report is `DID_NOT_RUN`, so the D10 risk is measured.
    - T7: repeat with the `drill` server disabled. Pass when the report starts with `RED RABBIT: DID_NOT_RUN`.
    - On a pass, replace `UNVERIFIED IN A LIVE SESSION` in the Line_Power README by the surface, version and date. If the trigger or action differs, report it and rewrite the hook file, its README copy and its golden test together.
    - _Requirements: 12.10, 15.8, 15.9, 15.10, 15.13_

  - [ ] 6.5 Run trials T8 and T9 (install paths)
    - **Driver runs this.** T9: install each Power in CLI V3 by local path and check that the tools are listed. T8 (Ridwan, after the repository is public on Mon 30): import each Power from the GitHub URL in the IDE (Add Custom Power, Import power from GitHub), check that the keywords wake the Power and the tools are listed.
    - Record both in the two `TRIALS.md` files and the two READMEs. A trial not run is written as `not run`.
    - _Requirements: 15.10, 15.11, 15.12, 15.13_

  - [ ] 6.6 Record the final trial status in the READMEs
    - Update the verified or `not yet run` list in the root `README.md` from the `TRIALS.md` files (trial, `passed`, `failed` or `not yet run`, surface, version, date), and name the trials that failed or were not run in each Power README. Run `skeleton/tests/test_mcp_readme.py`, `test_mcp_hookfile.py` and `test_mcp_powers.py` to confirm the files agree.
    - _Requirements: 13.7, 15.10, 15.13_

## Notes

- Property tests are separate sub-tasks, one per property, each in its own file so that parallel tasks never write the same file. `skeleton/tests/test_mcp_properties.py` holds Property 6 and is the file the README table names.
- Property 14 lives in `apps/guarddrill/tests/` so that no file in `skeleton/` imports `guarddrill`.
- Task 5.6 is the late, conditional `plant` task of Requirement 5.13. It touches only new modules of this spec, `linetools.py` and Line_Power files.
- Task 5.1 and the opening Overview record the `require_clean` decision (design D10) for the user.
- Checkpoints ensure incremental validation.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["1.3", "1.4", "1.5", "1.6", "1.7", "1.8", "1.9"] },
    { "id": 3, "tasks": ["1.10"] },
    { "id": 4, "tasks": ["2.1", "2.2"] },
    { "id": 5, "tasks": ["2.3"] },
    { "id": 6, "tasks": ["2.4", "2.5", "2.6", "2.7", "2.8", "2.9", "2.10", "2.11", "2.12"] },
    { "id": 7, "tasks": ["2.13"] },
    { "id": 8, "tasks": ["3.1"] },
    { "id": 9, "tasks": ["3.2", "3.3", "3.4", "3.5", "3.6", "3.7"] },
    { "id": 10, "tasks": ["3.8"] },
    { "id": 11, "tasks": ["4.1", "4.2"] },
    { "id": 12, "tasks": ["4.3"] },
    { "id": 13, "tasks": ["4.4"] },
    { "id": 14, "tasks": ["5.1", "5.3", "5.6"] },
    { "id": 15, "tasks": ["5.2", "5.4", "5.5"] },
    { "id": 16, "tasks": ["5.7"] },
    { "id": 17, "tasks": ["6.1"] },
    { "id": 18, "tasks": ["6.2"] },
    { "id": 19, "tasks": ["6.3"] },
    { "id": 20, "tasks": ["6.4"] },
    { "id": 21, "tasks": ["6.5"] },
    { "id": 22, "tasks": ["6.6"] }
  ]
}
```
