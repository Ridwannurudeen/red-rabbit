# Implementation Plan: Wiring (MCP servers, powers, post-task hook)

## Overview

The plan has seven groups (the seventh, added later, aligns the Line tools with the credit rule of the drill command line), written as numbered headings (a group is not a checkbox): (1) the MCP framework, Job table, envelope and lifecycle rules, server loop and install probe; (2) the Line tools, the checkbox allowance and the Job and shutdown tests; (3) the Guard Drill server; (4) the two powers and their golden tests; (5) the post-task hook file, the Kiro_Feature_Table, the scan and lane-conflict tests, and the conditional `plant` tool; (6) the Driver trials, which come last and are run by the Driver by hand.

Rules that apply to every task:

- Python 3.12, standard library plus `pytest` and `hypothesis==6.150.0` only. Use the existing `.venv`. Never install or upgrade a package.
- The framework is `skeleton/redrabbit/mcpserver/`. It never imports from `apps/`. The Guard server is `apps/guarddrill/guarddrill/mcpserver.py` and imports the framework from `redrabbit`.
- Every `open()` and every file write passes `encoding="utf-8"`. Every subprocess uses an argument list, never `shell=True`, with `encoding="utf-8", errors="replace"`. JSON files the spec ships are UTF-8 with no byte order mark and LF endings.
- Neither Server takes an argument. Any argument gives one usage line on standard error and exit code 2. There is no `--list-tools` and no other start mode that writes anything but Protocol_Lines to standard output. The install check is the Handshake_Probe client of design D15 (`python -m redrabbit.mcpserver.probe <command>`).
- Every session test performs the handshake (`initialize`, then `notifications/initialized`) before `tools/list` or `tools/call` (Requirement 14.4). A test that sends a message before the handshake does so on purpose and says so.
- Tests use real temporary git repositories under `tempfile.mkdtemp()`. No test mocks a git call. No worktree is created inside the repository or under OneDrive.
- No test starts the real `kiro-cli`. A test that needs one puts a Stand_In named `kiro-cli` (and `kiro-cli.cmd` on Windows) on a temporary `PATH` that holds nothing else.
- Any Hypothesis test that calls git or pytest, or starts a Server process, uses `@settings(max_examples=10, deadline=None)`. Every other Hypothesis test uses `@settings(max_examples=100, deadline=None)`. Each Hypothesis test carries the comment `Feature: wiring, Property <n>: <title>`.
- Property tests of the skeleton go in `skeleton/tests/test_mcp_properties.py` and those of Guard Drill in `apps/guarddrill/tests/test_mcpserver.py`, as the design says. Tasks that write the same file sit in different waves of the dependency graph.
- Windows 11 with PowerShell is the primary platform and Linux must also work. A test that needs something the host lacks (an isolation backend, a symbolic link) is skipped with a stated reason.
- Lane rule: this spec edits, creates, renames and deletes none of the files of the Off_Limits_Tuple (design "Off-limits files (planter lane)"): `skeleton/redrabbit/replay.py`, `drill.py`, `procguard.py`, `agents.py`, `kirohook.py`, `_guard.py`, `records.py`, `drillcmd.py`, `mapview.py`, `maptext.py`, `maphtml.py`, `outfiles.py`, `launchfail.py`, the folder `skeleton/redrabbit/planter/`, `skeleton/tests/test_plant_*.py`, `skeleton/tests/_plant_*.py`, `skeleton/README.md`, `apps/line/README.md`, the folder `apps/line/acceptance-planter-sample-b/` and `apps/line/tests/test_check_acceptance.py`. It imports from them and calls the `python -m redrabbit` command line only. Documentation goes in new files (`skeleton/redrabbit/mcpserver/README.md`, `apps/line/power/README.md`, `apps/line/docs/README.md`) and in the root `README.md`, `apps/guarddrill/README.md`.
- Every task is required. The checkbox form of every task is `- [ ] N.M Title`. A group is a numbered heading and never a checkbox.

Decision (design D10, Requirements 4.10 to 4.15, 12.3, 12.13, 12.14, 15.14, 15.15): `require_clean` stays HEAD-based and refuses any change, with exactly one exception, the Metadata_Only_Allowance (the checkbox line of the identified task in that spec's `tasks.md` going from `[ ]` or `[-]` to `[x]`, nothing else changed). It is built in tasks 2.2 and 2.3. The hook is blocked on the Task_Id: until the Driver trial T10 proves how the hook agent learns the id, the hook prompt carries the placeholder `TASK_ID_SOURCE: UNPROVEN`, the Line power README says `BLOCKED: task identifier unproven, UNVERIFIED IN A LIVE SESSION`, and an unavailable id gives `RED RABBIT: DID_NOT_RUN: task identifier unavailable`. The documentation says that implementation changes are committed before the task is marked complete, and never tells the user to commit after completion. No requirements change is needed.

Driver-only steps (group 6) are not run by a Kiro session or by the test suite. Each says **Driver runs this**.

## Tasks

### 1. MCP framework, Job table, envelope and lifecycle rules, server loop and install probe

- [x] 1.1 Create the package scaffold, constants, protocol codec and test support
  - Create `skeleton/redrabbit/mcpserver/` with `__init__.py` (docstring only), `consts.py` (`PROTOCOL_VERSIONS`, `DEFAULT_WAIT_SECONDS = 20`, `MAX_WAIT_SECONDS = 120`, `MAX_LINE_BYTES = 1_048_576`, path and size limits) and `protocol.py` (`encode_line`, `decode_line`, `is_request_id` that refuses booleans, `LineReader` with a bounded read, `error_response`, `result_response`, the error codes including -32002). Escape U+2028 and U+2029 by hand.
  - Create `skeleton/redrabbit/mcpserver/README.md` (the Line_Server documentation; later tasks extend it).
  - Create `skeleton/tests/_mcp_client.py` (start a Server as a child with `shell=False`, pipes, a stderr drain thread, `send`, `send_bytes`, `read_line`, `handshake()` that sends `initialize` then `notifications/initialized`, `close`) and `skeleton/tests/_mcp_standins.py` (the `kiro-cli` Stand_In with a launch marker, a slow child that prints on both streams and spawns a heartbeat grandchild that touches a marker file every 0.2 seconds).
  - A fixture asserts that the temporary path holds no `OneDrive`.
  - _Requirements: 1.1, 2.5, 2.9, 2.10, 7.10, 14.1, 14.2, 14.3_

- [x] 1.2 Implement the Job_Table, the child runner and the child command builders
  - Create `jobs.py` as design D14 and D12 state. One `threading.Condition` over one lock protects every start, wait, completion, status, retention and shutdown operation. Types: frozen `JobInfo` (job_id, kind, out, record_path, repo_head, repo_dirty, allowance), frozen `JobResult` (state, text, is_error, reason), `Job`, `Ticket`, `JobTable`.
  - `register(info)` is one critical section that checks the Shutdown_State, checks that no Job is `running` (the error names the running Job_Id) and adds the Job as `running` with no child. `launch(job, argv, finish, ticket)` is a second critical section that re-checks the Shutdown_State (a registered Job with no child becomes `failed` with reason `interrupted` and the call answers `NOT STARTED: server stopping`) and only then starts the child through the injectable `runner`. A `Popen` `OSError` moves the Job to `failed` through the same lock. `issue_ticket()` fails at once with `NOT STARTED: server stopping` after shutdown began.
  - The watcher builds the complete `JobResult` outside the lock, then assigns result and state and calls `notify_all()` in one critical section, so a status reader sees `running` with no result or the complete result. Finished Jobs are kept for the life of the process: no eviction and no `keep_finished` setting. An unknown `job_id` is a Tool_Error that says this process never started it.
  - Every answer that holds a `job_id` (running, `done`, `failed`; start and status alike) holds `out`, `record`, `record_written` (a file-exists probe), `metadata_only_allowance`, and for `drill` also `repo_head` and `repo_dirty`. A running answer is built from the immutable `JobInfo` at call time.
  - `stop_all(grace=30)` runs once, in the order of D12: set the Shutdown_State and notify; wait until the open tickets are 0 (workers that have not launched); take a snapshot of the registered children and set `interrupt_requested`; terminate every tree outside the lock; wait and join the watchers (a watcher whose Job has `interrupt_requested` publishes `failed` with reason `interrupted`, never a drill result); write one line per ended Job to standard error that names the Job_Id and the live list. Joining a watcher before its child is terminated is the hang to avoid.
  - Tree end: Windows starts with `CREATE_NEW_PROCESS_GROUP` and ends with `taskkill /PID <pid> /T /F` as an argument list; Linux starts with `start_new_session=True` and ends with `os.killpg` (`SIGTERM`, 5 seconds, `SIGKILL`). `ChildRun` wraps one `Popen` with `stdin=DEVNULL`, drains standard output and standard error on threads into the last 64 KiB each. `JobTable` takes `runner` and the optional `before_register` and `before_launch` test hooks.
  - Create `childcmd.py`: `drill_argv`, `guard_argv`, `plant_argv`, each a list that starts `sys.executable, "-m", <module>, <subcommand>`, one element per value, never `--kiro-cli`, and never the `task` argument.
  - _Requirements: 2.6, 3.13, 4.6, 4.7, 4.8, 4.9, 4.14, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9, 7.11, 7.12, 7.13, 7.14, 7.15, 7.16_

- [x] 1.3 Implement the Server loop, envelope and id checks, lifecycle gate, dispatch and entry point
  - Create `framework.py`: `ToolSpec` (with `credit`, `read_only`, `starts_job`), `ToolResult`, `ToolFault`, `Lifecycle` (`new`, `initialized-pending`, `ready`), `Outcome` (response, `after_write`, call), `Server` with `handle` (pure dispatch with no I/O, no tool run and no Job), `run_call` and `serve`.
  - `handle` applies the exact order of design D13: not an object (-32600, id null); `jsonrpc` not `"2.0"` (-32600); `method` absent or not a string (-32600); an `id` member that is not a Request_Id (null, boolean, float including 1.0, object, array) gives -32600 with `id` null; no `id` and a method starting `notifications/` is handled as a notification and never answered; no `id` and any other method (`tools/call`, `initialize`, `tools/list`, `ping`, an unknown method) gives exactly one -32600 with `id` null and dispatches nothing; `params` present and not an object gives -32602; then the lifecycle gate.
  - Lifecycle table of D13: `ping` is answered in every state; `initialize` validates `params` in the order params object, string `protocolVersion`, object `capabilities`, `clientInfo` with string `name` and `version` (-32602 naming the member, state stays `new`), answers in state `new` only and sets `initialized-pending` through `after_write` after the response line was written, and a second `initialize` gives -32600 `server is already initialized`; `tools/list` and `tools/call` before `ready` give -32002 `server not initialized` with no argument checked and nothing run; `notifications/initialized` moves `initialized-pending` to `ready` and is ignored in every other state; any other `notifications/*` is ignored; any other method with a valid id gives -32601. The lifecycle value is touched on the reader thread only.
  - `tools/call` after the gate: `params.name` must be a string and a known tool (else -32602 naming it), then the call goes to a worker (`ThreadPoolExecutor(max_workers=4)`); a tool that `starts_job` first takes a call ticket from the Job_Table. A worker never raises: an unhandled exception becomes a Tool_Error that names the type, with the traceback on standard error only.
  - `serve` binds the protocol output to a duplicate of descriptor 1 first, points descriptor 1 and `sys.stdout` at standard error, guards writes with a lock, logs one line per call (tool name, Job_Id, outcome `ok`, `tool_error` or `protocol_error`, no argument value), installs the signal handlers of D12 (a `ShutdownRequested` exception derived from `BaseException` for SIGTERM and SIGINT, SIGBREAK on Windows, and a `SetConsoleCtrlHandler` handler that runs `stop_all`, flushes and ends with `os._exit(0)`), always runs `stop_all` in its `finally`, and returns 0 only after no registered child is left running.
  - Implement the method table: `initialize` (version negotiation over `PROTOCOL_VERSIONS`), `ping`, `tools/list` (schema generated from the `ToolSpec`), `tools/call`, the notifications, -32601, -32602, -32600, -32700, the overlong line and the invalid UTF-8 line.
  - Create `__main__.py` with `main()` that takes no arguments: any argument writes one usage line to standard error and exits with code 2 before it binds the protocol channel. There is no `--list-tools`. Take `serverInfo.version` from `importlib.metadata`, with a `pyproject.toml` fallback for a checkout.
  - Add `redrabbit-mcp = "redrabbit.mcpserver.__main__:main"` to `[project.scripts]` of `skeleton/pyproject.toml`.
  - Create `skeleton/tests/_mcp_standin_server.py`: a Server built from the framework with stand-in tools (`hold(seconds)`, a tool that prints to standard output, a Job tool whose child is the slow script and whose `block_at` argument makes a worker wait on a release file inside validation or inside launch through the `before_register` and `before_launch` hooks, and tools named `drill` and `plant` that only record a start request). It is also the server of trial T4.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 1.10, 1.11, 1.12, 1.13, 1.14, 1.15, 1.16, 1.17, 1.18, 1.19, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 2.11, 7.9, 7.15, 7.16, 8.1, 8.5, 14.24_

- [x] 1.4 Implement the Handshake_Probe client
  - Create `skeleton/redrabbit/mcpserver/probe.py` as design D15 states: `ProbeResult` (ok, protocol_version, server_name, server_version, tool_names, problems), `run_probe(argv, timeout=15.0)` and `main(argv)` (exit 0 pass, 1 probe failed, 2 usage). It uses the standard library only, resolves `argv[0]` with `shutil.which`, starts the command with an argument list and `shell=False`, sends `initialize` (version `2025-06-18`, empty capabilities, a `clientInfo`), reads the answer, sends `notifications/initialized`, sends `tools/list`, reads the answer, closes standard input and waits up to 30 seconds for exit code 0.
  - It fails with a named problem when the command is not found (the message points to the absolute-path fallback), a standard output line is not one JSON object, an answer is a Protocol_Error, the `tools/list` answer lacks `tools`, a line does not arrive within the timeout, or the process exits early or with a non-zero code. `main` prints the server name and version, the protocol version, one line per tool name, then `PASS`, or the problems then `FAIL`. The probe is a client, so it may print.
  - Document `python -m redrabbit.mcpserver.probe <command>` in `skeleton/redrabbit/mcpserver/README.md`.
  - _Requirements: 2.11, 8.7, 11.6, 14.26, 15.17_

- [x] 1.5 Implement the argument checker and its example tests
  - Create `argcheck.py`: `check_arguments`, `check_path`, `check_out`, `check_wait`, a pure inside-the-Repo helper (the skeleton cannot import `guarddrill`), and one function per check, in the fixed order of the design held in the list `LINE_DRILL_CHECKS`, so a test can assert the order and that no check with a side effect precedes the last check. Booleans are not accepted as integers.
  - Reject `kiro_cli`, `command`, `env` and `shell` by the undeclared-property rule.
  - Create `skeleton/tests/test_mcp_argcheck.py`: one example per fault kind (missing, extra, wrong type, empty, over-long, NUL, relative path, missing folder, `out` inside the Repo, `out` an existing file, `out` a non-empty folder, `wait_seconds` 121, -1, 1.5 and `true`, `task` of the wrong type) and the order of the checks.
  - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.11, 3.13, 14.4_

- [x] 1.6 Write property test for the Protocol_Line codec round trip
  - File: `skeleton/tests/test_mcp_properties.py` (this is the file the README table names).
  - **Property 6: The Protocol_Line codec round-trips**
  - **Validates: Requirements 1.1, 2.5, 14.16**

- [x] 1.7 Write property test for protocol version negotiation
  - File: `skeleton/tests/test_mcp_properties.py`. Include a non-string `protocolVersion` giving -32602 that names it, with the lifecycle state staying `new`.
  - **Property 7: Protocol version negotiation**
  - **Validates: Requirements 1.2, 1.3, 1.16**

- [x] 1.8 Write property test for response ids and notifications
  - File: `skeleton/tests/test_mcp_properties.py`. Ids from strings, integers, booleans, floats, null, objects and arrays; every method; every lifecycle state; a message without `id` whose method starts with `notifications/` gets no response.
  - **Property 4: The response id equals the request id, and only valid ids are echoed**
  - **Validates: Requirements 1.6, 1.7, 1.10, 1.13, 1.14**

- [x] 1.9 Write property test for a bad request line never stopping the Server
  - File: `skeleton/tests/test_mcp_properties.py`. Starts a Server process, so use `@settings(max_examples=10, deadline=None)`. The bad line is followed by a `ping`, which is answered in every state.
  - **Property 3: A bad request line never stops the Server**
  - **Validates: Requirements 1.6, 1.9, 2.1, 2.2, 2.3, 2.4, 14.15**

- [x] 1.10 Write property test for standard output holding only Protocol_Lines
  - File: `skeleton/tests/test_mcp_properties.py`. Starts a Server process with the stand-in tool that prints, so use `@settings(max_examples=10, deadline=None)`.
  - **Property 5: Standard output holds only Protocol_Lines**
  - **Validates: Requirements 2.5, 2.6, 2.11, 14.6**

- [x] 1.11 Write property test for envelope, id and lifecycle faults dispatching nothing
  - File: `skeleton/tests/test_mcp_properties.py`. 100 examples in process through `Server.handle` with a recording runner, in every lifecycle state, and one process test that reads standard output bytes with `@settings(max_examples=10, deadline=None)`. Generated faults: not an object, bad `jsonrpc`, bad `method`, bad `params`, ids that are null, boolean, float, object or array, a missing `id` on a method that does not start with `notifications/` (`tools/call` included), `tools/list` or `tools/call` before `ready`, a second `initialize`, an `initialize` with an invalid member. Assert at most one Protocol_Error with the code of D13, no tool run, no Job registered, no file written, no `out` folder, no child, the Stand_In marker absent, and `tools/call` before `ready` gives -32002 with no argument checked.
  - **Property 15: A message that fails the envelope, id or lifecycle rules dispatches nothing**
  - **Validates: Requirements 1.9, 1.13, 1.14, 1.15, 1.16, 1.17, 1.18, 1.19, 14.23**

- [x] 1.12 Write the protocol example tests
  - File: `skeleton/tests/test_mcp_protocol.py`. After the handshake: `initialize` (both version branches), `tools/list`, `ping`, a notification, an unknown method, an unknown tool, end of file with exit code 0, `serverInfo.version` equal to `pyproject.toml`, and a Server started with an argument exits with code 2 and an empty standard output.
  - A line that is not JSON (the next request is answered), an empty line, a line over 1 048 576 bytes, invalid UTF-8, a JSON array, a request with a non-object `params`.
  - _Requirements: 1.2, 1.3, 1.5, 1.6, 1.7, 1.8, 1.9, 1.11, 1.12, 2.1, 2.2, 2.3, 2.4, 2.11, 14.4, 14.5_

- [x] 1.13 Write the envelope and id example tests
  - File: `skeleton/tests/test_mcp_envelope.py`, against the stand-in server whose tools are named `drill` and `plant`.
  - A `tools/call` without `id` (a notification) gives one -32600 with `id` null, and the Stand_In `kiro-cli` marker stays absent, no Job exists, no file is written and no `out` folder is created. A `tools/call` for `drill` and for `plant` with `id` `null`, `true`, `1.0` and an object each give -32600 and run nothing. A message without `"jsonrpc": "2.0"` and one with a wrong value give -32600. `initialize`, `tools/list`, `ping` and an unknown method sent without `id` each give one -32600 with `id` null. `notifications/initialized` sent with an `id` is a request with an unknown method and gets -32601 with the same id. A `notifications/*` message with no `id` gets no line.
  - _Requirements: 1.9, 1.10, 1.13, 1.14, 14.22_

- [x] 1.14 Write the lifecycle and session example tests
  - File: `skeleton/tests/test_mcp_session.py`. Every test that is not about the handshake performs the handshake first.
  - Lifecycle (Requirement 14.21): `tools/list` and `tools/call` before `initialize` and after `initialize` but before `notifications/initialized` each give -32002 and run nothing; a second `initialize` gives -32600 `server is already initialized` in both later states; `initialize` with no `params`, with a non-object `params`, and with each of a non-string `protocolVersion`, a non-object `capabilities` and a bad `clientInfo` gives -32602, leaves the state `new`, and a later valid `initialize` succeeds; `notifications/initialized` before `initialize` is ignored (a following `tools/list` still gives -32002); `ping` is answered in all three states; the valid order `initialize`, `notifications/initialized`, `tools/list` works; the state moves to `initialized-pending` only after the `initialize` response line was written.
  - Every byte on standard output over a whole session, including a tool that prints and a child that prints, parses as one Protocol_Line ending in LF alone with no CR.
  - Pin the shape of the per-call log line on standard error (tool name, Job_Id, outcome, no argument value) so the Driver runbook can grep it.
  - _Requirements: 1.2, 1.12, 1.15, 1.16, 1.17, 1.18, 1.19, 2.5, 2.6, 2.7, 14.4, 14.6, 14.21, 15.4_

- [x] 1.15 Write the Handshake_Probe example tests
  - File: `skeleton/tests/test_mcp_probe.py`. `run_probe` against the Line_Server lists exactly its own tools and no tool of the other app; against stand-in commands that print a non-JSON line, answer `initialize` with an error, never answer, or exit early, it returns `ok` false with a named problem; `main` exits 0 on a pass and 1 on a failure; a command that does not exist fails with the message that points to the absolute-path fallback. The Guard side of the probe test is in task 3.7.
  - _Requirements: 8.7, 11.6, 14.26, 15.17_

- [x] 1.16 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 2. Line tools, checkbox allowance, Job and shutdown tests

- [x] 2.1 Implement the summary, criteria filter and task-promises modules
  - Create `summary.py` (`drill_summary` built from `mapview.build_map_view`, `guard_summary` copying the record's own verdicts and layers, no verdict and no layer of its own).
  - Create `critfilter.py` (`filter_rabbits`: keep matching entries of `rabbits.json` with their keys unchanged, copy `*.diff` byte for byte into `<system temp>/red-rabbit-mcp-<32 hex>/rabbits`, copy `planter-record.json` unchanged when present, return the matched ids, and have the caller remove the folder at Job end in a `finally`).
  - Create `taskpromises.py` (`find_task` returning a `TaskBlock` with `line_index`, checkbox state and the `_Requirements:` line, `split_requirements`, `TaskPromises`): the checkbox id is the first token after the checkbox, the `_Requirements:` line is split on commas, `matched` equals criterion ids in order, `unmatched` holds the rest, and `requirements_source` is `working tree`.
  - _Requirements: 3.10, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 6.6, 6.9_

- [x] 2.2 Implement the Metadata_Only_Allowance
  - Create `allowance.py` as design D10 states: `checkbox_transition_only(head: bytes, work: bytes, task_id)` (decode as UTF-8, split on `"\n"` only so a line ending change is a differing line, same number of lines, exactly one differing line, that line is the checkbox line of the task found by `taskpromises.find_task` on the `HEAD` text, it was `[ ]` or `[-]` and is now `[x]` with every other byte equal) and `metadata_allowance(repo, spec_folder, task_id)` (read-only `git status --porcelain=v1 -z --untracked-files=all` and `git show HEAD:<path>`; exactly one entry, status ` M`, path `<spec folder>/tasks.md`; staged, renamed, deleted, untracked and merge states give no allowance). Returns `Allowance(path, task)` or `None`.
  - Document in `skeleton/redrabbit/mcpserver/README.md` the two safe refusals: a `tasks.md` that git converts between LF and CRLF, and a staged checkbox change.
  - _Requirements: 4.10, 4.12, 4.13, 4.14, 4.15_

- [x] 2.3 Implement the Line tools and the Line_Server
  - Create `linetools.py` with `drill`, `drill_status`, `task_promises`, `map` and `build_line_server(jobs=None, find_planter=...)`, and wire `__main__.py` to it. Register `plant` only through a registry line guarded by `importlib.util.find_spec("redrabbit.planter")` (the tool itself is task 5.6). The Line_Server lists no Guard tool.
  - `drill`: the fixed check order of design (the `task` property is declared), the credits rule (`NOT STARTED:` unless `confirm_credits is True`, default gates include `reviewer`), `criteria` checked against the Requirements_File at `HEAD`, `NOT TESTED:` when no rabbit matches, `repo_head` (12 characters) and `repo_dirty` in every answer, and a Job with a wait of `wait_seconds`. The summary is read from the stored record with `rendercmd.load_record`. Output paths only when the file exists.
  - `require_clean`: HEAD-based. No change passes. When `task` is given, `allowance.metadata_allowance` decides: an allowed transition lets the call proceed and every answer that holds a `job_id` carries `metadata_only_allowance` `{"path", "task"}` (and `null` in every other case, including `require_clean` false). Every other dirty path, every other change in `tasks.md`, a wrong task, an untracked or deleted file, or a missing `task` gives `NOT STARTED:` with up to 20 changed paths.
  - `drill_status`, `task_promises` and `map` as designed. `map` checks the size with `os.stat` before the read and writes no file and starts no child. The Job fields come from task 1.2.
  - Run no git command that changes a branch, ref, index or working tree, and create no worktree.
  - Add the Line tool list and the install notes to `skeleton/redrabbit/mcpserver/README.md`.
  - _Requirements: 3.5, 3.6, 3.7, 3.9, 3.10, 4.1, 4.2, 4.3, 4.5, 4.6, 4.7, 4.8, 4.9, 4.10, 4.11, 4.12, 4.13, 4.14, 4.15, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 5.11, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.11, 8.4_

- [x] 2.4 Write property test for child commands being argument lists
  - File: `skeleton/tests/test_mcp_properties.py`.
  - **Property 11: Child commands are argument lists with no override**
  - **Validates: Requirements 3.13, 4.6**

- [x] 2.5 Write property test for the Job table rules
  - File: `skeleton/tests/test_mcp_properties.py`. Use `hypothesis.stateful` with a fake child: register and launch, finish with an exit code, status with wait 0, status with an unknown id, start again; invariants at every step (one running at most, a finished Job answers the same text however many Jobs finished after it with no eviction, no partial result, every answer with a `job_id` holds `out`, `record`, `record_written` and `metadata_only_allowance`, `record_written` false while the file does not exist, a Job ended by `stop_all` is `failed` with reason `interrupted`).
  - **Property 12: Job table rules**
  - **Validates: Requirements 4.14, 7.2, 7.3, 7.4, 7.5, 7.6, 7.8, 7.11, 7.14**

- [x] 2.6 Write property test for concurrent starts and shutdown
  - File: `skeleton/tests/test_mcp_properties.py`. Generated worker counts (1 to 8) and shutdown points (queued, validating, between registration and launch, launching, running) over a Job table with a fake child that blocks on events. Assert exactly one registers and launches, the others get the running-Job Tool_Error, no launch follows the Shutdown_State, a worker that had not launched answers `NOT STARTED: server stopping`, a registered Job with no child is `failed` with reason `interrupted`, and `stop_all` returns only when no registered fake child is live.
  - **Property 16: Concurrent starts register one Job, and shutdown leaves no child**
  - **Validates: Requirements 1.12, 7.5, 7.7, 7.13, 7.15, 7.16**

- [x] 2.7 Write property test for the criteria filter
  - File: `skeleton/tests/test_mcp_properties.py`.
  - **Property 9: The criteria filter keeps exactly the matching rabbits**
  - **Validates: Requirements 3.10, 5.3, 5.4**

- [x] 2.8 Write property test for task-promises splitting
  - File: `skeleton/tests/test_mcp_properties.py`.
  - **Property 13: `task_promises` splits requirement tokens exactly**
  - **Validates: Requirements 5.8, 5.9**

- [x] 2.9 Write property test for the summary coming from the stored record
  - File: `skeleton/tests/test_mcp_properties.py`. Reuse the existing Drill_Record strategies; the `map` tool part runs in process.
  - **Property 10: The summary comes from the stored record**
  - **Validates: Requirements 5.5, 5.6, 5.10, 6.6, 6.7, 6.9**

- [x] 2.10 Write property test for a failed argument check being a Tool_Error
  - File: `skeleton/tests/test_mcp_properties.py`. The check phase runs in process with a recording runner (100 examples); one session test, after the handshake, reads standard output bytes through a Server process (`@settings(max_examples=10, deadline=None)`).
  - **Property 1: A failed argument check is a Tool_Error and nothing else**
  - **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13, 14.13**

- [x] 2.11 Write property test for `kiro-cli` never starting without `confirm_credits`
  - File: `skeleton/tests/test_mcp_properties.py`. Uses the Stand_In on a temporary `PATH`, so use `@settings(max_examples=10, deadline=None)`. Cover `plant` only when the tool is registered.
  - **Property 2: `kiro-cli` is never started without `confirm_credits` true**
  - **Validates: Requirements 4.1, 4.2, 4.3, 4.4, 5.12, 6.2, 14.14**

- [x] 2.12 Write property test for `out` inside the Repo
  - File: `skeleton/tests/test_mcp_properties.py`. Uses real temporary git repositories, so use `@settings(max_examples=10, deadline=None)`. Use symbolic links only where the host allows them.
  - **Property 8: `out` inside the Repo is always refused**
  - **Validates: Requirements 3.5, 6.5**

- [x] 2.13 Write property test for the checkbox allowance
  - File: `skeleton/tests/test_mcp_properties.py`. Pure function `checkbox_transition_only` over generated `tasks.md` text, a target task and a mutation (the allowed flip, or one of the refused edits: another task's checkbox, a changed text line, an added or removed line, a changed line ending, `x` to space, space to `-`, `-` to space, two changed lines, an unknown task id).
  - **Property 17: The Metadata_Only_Allowance is exactly one checkbox transition**
  - **Validates: Requirements 4.10, 4.12, 4.13, 4.14**

- [x] 2.14 Write the Job table example tests
  - File: `skeleton/tests/test_mcp_jobs.py`.
  - A second start while a Job runs is refused and names the running Job_Id; `wait_seconds` 0 returns `running` at once with `out`, `record`, `record_written` false and `metadata_only_allowance`; an unknown `job_id` is a Tool_Error that says this process never started it and differs from a known finished Job; the Server answers `ping` while a Job runs.
  - Four workers racing on one table (a barrier releases them together) register exactly one Job and launch exactly one child, and the other three get the running-Job Tool_Error. A status reader polling `snapshot` in a tight loop while the watcher publishes sees only `running` with no result or the complete result. Twenty-one finished Jobs (a fake child that ends at once) each still return their stored text unchanged, the first included, and a repeated status call returns equal text. A launch failure (a runner that raises `OSError`) moves the registered Job to `failed` and answers a Tool_Error.
  - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.9, 7.11, 7.12, 7.13, 7.14, 14.10, 14.24_

- [x] 2.15 Write the shutdown tests
  - File: `skeleton/tests/test_mcp_shutdown.py`, using `_mcp_standin_server.py`.
  - End of file on standard input ends the child and its grandchild (the heartbeat file stops moving within a bounded time) and the Server exits with 0. End of file while a worker is blocked inside validation starts no child and the late worker answers `NOT STARTED: server stopping`. End of file while a worker is blocked inside launch leaves no orphan, because `stop_all` terminates the child that the worker registers after it releases the lock. A termination signal (SIGTERM on Linux; `CTRL_BREAK_EVENT` to a process started with `CREATE_NEW_PROCESS_GROUP` on Windows) during a running Job ends the Job as `failed` with reason `interrupted` and leaves no child. The order is checked with a fake child whose `wait` records that terminate was called before the watcher join, so a join-before-terminate hang fails by timeout.
  - _Requirements: 1.12, 7.7, 7.8, 7.15, 7.16, 14.10, 14.24_

- [x] 2.16 Write the allowance example tests
  - File: `skeleton/tests/test_mcp_allowance.py`, on a real temporary git repository.
  - The checkbox change from `[ ]` and from `[-]` to `[x]` of the identified task is allowed and shows in `metadata_only_allowance` (path and task) with `repo_dirty` true. Each of these gives `NOT STARTED:` with the paths: an uncommitted implementation change next to the checkbox change, any other changed line of `tasks.md`, a second changed line, another task's checkbox, a wrong `task`, an untracked file, a deleted `tasks.md`, a staged change, and a missing `task`. With `require_clean` false the field is `null`.
  - _Requirements: 4.10, 4.11, 4.12, 4.13, 4.14, 14.25_

- [x] 2.17 Write the Line tool example tests
  - File: `skeleton/tests/test_mcp_linetools.py`.
  - `map` and `task_promises` with valid arguments; an invalid argument for every Line tool; `require_clean` with a dirty and a clean tree; `repo_head` and `repo_dirty`; a Containment failure of the child is relayed unchanged.
  - A `drill` with `gates` of `examples` and `full` on a real temporary repository with one spec and one rabbit: the Job starts, `drill_status` returns `done`, the summary equals the Drill_Record of `python -m redrabbit drill` for the same inputs, and branches, refs, working tree and tracked-file hash are unchanged afterwards.
  - _Requirements: 4.7, 4.8, 4.9, 4.10, 4.11, 5.5, 5.8, 5.10, 14.4, 14.8_

- [x] 2.18 Write the credits example tests and extend the envelope tests to the Line_Server
  - Files: `skeleton/tests/test_mcp_credits.py` and `skeleton/tests/test_mcp_envelope.py`.
  - Credits: default gates with no flag, `plant` with `false` (when registered), and the flag as the string `"true"` each give `NOT STARTED:`, leave the Stand_In marker absent and create no `out` folder; a `kiro-cli` missing from `PATH` is also a case.
  - Envelope: repeat the `tools/call` notification, bad id and bad `jsonrpc` cases of task 1.13 against the real Line_Server tools `drill` (and `plant` when registered), after a handshake, with the Stand_In marker absent.
  - _Requirements: 1.13, 1.14, 1.19, 4.1, 4.2, 4.3, 14.7, 14.22_

- [x] 2.19 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 3. Guard Drill server

- [x] 3.1 Implement the Guard_Server and the Guard Drill packaging
  - Create `apps/guarddrill/guarddrill/mcpserver.py` with `guard_drill`, `guard_drill_status`, `guard_map`, `build_guard_server(jobs=None)` and `main()` (no arguments, no `--list-tools`). It imports the framework from `redrabbit` and registers only the Guard tools. There is no tool for `live` or `compare`.
  - `guard_drill`: `project` must be an existing folder with a `.git` entry (same check as the command line), `timeout` finite and in (0, 3600], `out` outside the project through `textutil.check_output_path`, `confirm_credits` accepted and ignored, `rules` left to the child's own check. Every answer with a `job_id` carries `out`, `record`, `record_written` and `metadata_only_allowance` `null`. On `done`, read `guard-drill-record.json` with `record.load_record` and return counts, per-rule verdicts and layers (a layer only when the stored result has one), and the paths of the record and `guard-map.txt`.
  - `guard_map`: size check, `record.load_record`, `guardmap.render_map`, no file written, no child started.
  - Edit `apps/guarddrill/pyproject.toml`: add `[build-system]`, `[tool.setuptools.packages.find]` with `include = ["guarddrill*"]`, `dependencies = ["redrabbit"]` and `guarddrill-mcp = "guarddrill.mcpserver:main"`.
  - Edit `apps/guarddrill/README.md` only: add one sentence that names the server and the power, and a section titled `Reference: the Line post-task hook (copy)` that points to `apps/line/docs/post-task-drill.json`, says that the hook needs the Line power and the Line server installed, applies only to the acceptance criteria of a Line spec task, and that Guard Drill owns no hook. Task 5.1 replaces the pointer by the identical hook JSON. Do not edit `skeleton/README.md`.
  - _Requirements: 4.4, 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 6.9, 7.11, 8.2, 8.3, 8.4, 8.5, 8.10, 12.12_

- [x] 3.2 Write property test for Guard argument checks
  - File: `apps/guarddrill/tests/test_mcpserver.py`. Guard instance of the property; in process with a recording runner.
  - **Property 1: A failed argument check is a Tool_Error and nothing else**
  - **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.8, 3.11, 3.12, 3.13, 6.3, 6.4**

- [x] 3.3 Write property test for Guard tools never starting `kiro-cli`
  - File: `apps/guarddrill/tests/test_mcpserver.py`. Uses the Stand_In on a temporary `PATH`, so use `@settings(max_examples=10, deadline=None)`.
  - **Property 2: `kiro-cli` is never started without `confirm_credits` true**
  - **Validates: Requirements 4.4, 6.2**

- [x] 3.4 Write property test for `guard_drill` refusing `out` inside the project
  - File: `apps/guarddrill/tests/test_mcpserver.py`. Uses real temporary git repositories, so use `@settings(max_examples=10, deadline=None)`.
  - **Property 8: `out` inside the Repo is always refused**
  - **Validates: Requirements 3.5, 6.5**

- [x] 3.5 Write property test for the Guard summary and map
  - File: `apps/guarddrill/tests/test_mcpserver.py`. Reuse the existing Guard_Record strategies. A `layer` appears only for a rule whose stored result has one.
  - **Property 10: The summary comes from the stored record**
  - **Validates: Requirements 6.6, 6.7, 6.9**

- [x] 3.6 Write property test for the tool sets being disjoint and complete
  - File: `apps/guarddrill/tests/test_mcpserver.py` (it lives in `apps/` so that the skeleton never imports `guarddrill`). Covers the Line_Server with and without the planter, and the Guard_Server, in process (100 examples).
  - **Property 14: Tool sets are disjoint and complete per server**
  - **Validates: Requirements 1.4, 3.13, 5.1, 5.2, 6.1, 8.4, 11.6**

- [x] 3.7 Write the Guard server example tests
  - File: `apps/guarddrill/tests/test_mcpserver.py`. Every session starts with the handshake.
  - `tools/list` lists exactly the three Guard tools; an invalid argument for every tool; `guard_map` with a valid and an invalid record; a Handshake_Probe (`run_probe`) against `guarddrill-mcp` (or `python -m guarddrill.mcpserver`) lists exactly the Guard tools and none of the Line tools.
  - A `guard_drill` on a real temporary repository with one workspace hook returns the same verdicts as `python -m guarddrill drill` for the same inputs, with the isolation backend that the host offers (skip with a reason if none).
  - The Stand_In records no launch for any Guard call; a second start while a Job runs is refused; the running answer holds `out`, `record` and `record_written`.
  - _Requirements: 4.4, 6.1, 6.2, 6.3, 6.6, 6.7, 6.8, 7.5, 7.11, 11.6, 14.4, 14.9, 14.26_

- [x] 3.8 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 4. Powers and golden tests

- [x] 4.1 Create the Line_Power
  - Create `apps/line/power/` with `plugin.json`, `mcp.json`, `README.md`, `TRIALS.md` and `skills/drill/SKILL.md` and `skills/map/SKILL.md`. Write the files in the golden shapes of the design. Do not edit `apps/line/README.md` (planter lane).
  - `plugin.json`: `$schema`, `name` `red-rabbit-line`, `version` equal to the `skeleton/pyproject.toml` version, a description of at most 200 characters, `author`, `keywords` (including `red rabbit`, `rabbit`, `promise map`, `drill`, `acceptance criteria`, `mutation`, `gate`), `homepage`, `repository`, `license` read from the root `LICENSE`. No file path and no hook.
  - `mcp.json`: one server `red-rabbit`, `type` `stdio`, `command` `redrabbit-mcp`, no `args`, no `env`, `autoApprove` of `map`, `task_promises`, `drill_status` only, no absolute path, no `${`.
  - Skills: front matter `name` equal to the folder name and a one-sentence `description`, numbered steps that name the MCP tools, forbid `python -m redrabbit`, `kiro-cli`, `git worktree` and any shell, set `confirm_credits` only when the user said so, call `drill_status` until `done` or `failed`, report `DID_NOT_RUN` with the reason and never as a pass, and write no drill output into the repo. The `drill` skill holds the step that the implementation changes of the task are committed before the task is marked complete. No `scripts/` folder.
  - README in the order of Requirement 8.7: prerequisites, pip commands (Windows `python -m pip install --user`, Linux the same), the install check `python -m redrabbit.mcpserver.probe redrabbit-mcp` (the Handshake_Probe), the absolute-path fallback, the installed server name `power-red-rabbit-line-red-rabbit` and its trust entry, the tool list and which tools need `confirm_credits`, the sentence that the Power starts nothing until a tool is called, and the sentence that GitHub-URL install is documented for the IDE only. No `--list-tools` anywhere.
  - `TRIALS.md`: the line format and one `not run` line for each of T1 to T13.
  - _Requirements: 4.15, 8.6, 8.7, 8.8, 9.1, 9.2, 9.3, 9.4, 9.5, 9.7, 9.8, 10.1, 10.2, 10.3, 10.4, 10.5, 10.7, 10.8, 11.1, 11.2, 11.3, 11.4, 11.5, 11.7, 15.12, 15.13_

- [x] 4.2 Create the Guard_Power
  - Create `apps/guarddrill/power/` with `plugin.json`, `mcp.json`, `README.md`, `TRIALS.md` and `skills/drill-guards/SKILL.md`. The folder holds no hook file.
  - `plugin.json`: `name` `red-rabbit-guard-drill`, `version` equal to the `apps/guarddrill/pyproject.toml` version, keywords `red rabbit`, `guard drill`, `guard`, `hook`, `fail-open`, `permission rule`, `kiro hook`. The two keyword lists share only `red rabbit`.
  - `mcp.json`: one server `red-rabbit-guard`, `command` `guarddrill-mcp`, `autoApprove` of `guard_map` and `guard_drill_status` only.
  - Skill `drill-guards` in the golden text of the design: say the first run is an offline replay that needs no Kiro login and no credits; call `guard_drill` then `guard_drill_status` until `done` or `failed`; report the verdict of every rule verbatim as the stored result holds it (`HELD`, `LET THROUGH`, `NOT DECIDED`, `DID NOT RUN`) and change no word; `DID NOT RUN` is not a pass, keep it apart from `HELD` and say the rule was not tested; name a layer only when the stored result of that rule has one, never invent or fill one in; keep "the model refused to try" apart from "the guard held"; forbid `python -m guarddrill`, `kiro-cli`, `git worktree` and any shell; write no drill output into the repo.
  - README as for the Line_Power, with the install check `python -m redrabbit.mcpserver.probe guarddrill-mcp`, the installed name `power-red-rabbit-guard-drill-red-rabbit-guard`, the sentence that this Power ships no Post_Task_Hook because Criterion_Ids and task links exist only for the Line drill, and a section titled `Reference: the Line post-task hook (copy)` that points to `apps/line/docs/post-task-drill.json`, says that the hook needs the Line power and server and applies only to the criteria of a Line spec task, and that Guard Drill owns no hook. Task 5.1 replaces the pointer by the identical hook JSON.
  - `TRIALS.md` as for the Line_Power.
  - _Requirements: 8.6, 8.7, 8.8, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 10.1, 10.2, 10.3, 10.6, 10.7, 10.8, 11.1, 11.2, 11.3, 11.4, 11.5, 11.7, 12.12, 15.12, 15.13_

- [x] 4.3 Write the golden tests for the powers
  - File: `skeleton/tests/test_mcp_powers.py` (reads files; runs the Handshake_Probe `run_probe` for the Line side and for the Guard side only when `guarddrill` is importable, otherwise skips with a reason). No test passes `--list-tools`.
  - Each `plugin.json` and `mcp.json`: valid UTF-8 JSON, no byte order mark, the required fields, `version` equal to the matching `pyproject.toml`, keyword rules, only its own server, `autoApprove` only read-only tools of its own app, no absolute path, no `${`, no `env`.
  - Each `SKILL.md`: front matter with `name` equal to the folder name, numbered steps, every tool named exists in the tool set of its Server, the text forbids a shell, no `scripts/` folder. The `drill` skill holds the commit-before-mark step. The `drill-guards` skill holds each of the four verdict words `HELD`, `LET THROUGH`, `NOT DECIDED`, `DID NOT RUN` verbatim, the sentence that `DID NOT RUN` is not a pass, the rule that a layer is named only when the stored result has one, and the names `guard_drill` and `guard_drill_status`.
  - A probe of the command of each `mcp.json` lists exactly that app's tools and none of the other app's. No README, skill or test mentions `--list-tools`, and each Power README names `python -m redrabbit.mcpserver.probe`.
  - Neither Power folder holds a hook file, a `*.json` hook or a steering file. The installed server name is derived from `plugin.json` and `mcp.json` and appears in the README.
  - _Requirements: 8.6, 9.2, 9.3, 9.4, 9.5, 9.6, 9.8, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.8, 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 12.12, 14.11, 14.12, 14.26_

- [x] 4.4 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 5. Hook file, Kiro_Feature_Table, lane tests and the conditional plant tool

- [x] 5.1 Create the post-task hook file and document it
  - Create `apps/line/docs/post-task-drill.json` in the exact shape of the design: version `v1`, trigger `PostTaskExec`, action type `agent`, a prompt that names `task_promises`, `drill`, `drill_status`, the installed server name `power-red-rabbit-line-red-rabbit`, `DID_NOT_RUN`, `RED RABBIT:` (`RAN` or `DID_NOT_RUN`), the exact text `RED RABBIT: DID_NOT_RUN: task identifier unavailable`, the placeholder `TASK_ID_SOURCE: UNPROVEN`, the argument `task` set to the Task_Id, `require_clean` true, gates `examples` and `full` only, no `confirm_credits`, no shell, no file edit. The prompt forbids inferring the task from `tasks.md`, the checkbox states, git or the conversation. A `NOT STARTED:` error is a reason for `DID_NOT_RUN` with the listed paths. UTF-8, no byte order mark.
  - Create `apps/line/docs/README.md` (new folder README): one paragraph that names the hook file and says it is copied into `.kiro/hooks/`.
  - Edit `apps/line/power/README.md`: the same JSON in a fenced block between two marker comments, the PowerShell and Linux copy commands, the sentence that the Power itself holds no hook, the markers `UNVERIFIED IN A LIVE SESSION` next to the trigger name and the action type, the text `BLOCKED: task identifier unproven, UNVERIFIED IN A LIVE SESSION` next to the hook (the hook is not presented as working), the rule that the implementation changes of a task are committed before the task is marked complete because the hook fires after the mark, and the one change that `require_clean` tolerates (the checkbox line of the identified task). It never tells the user to commit after completion.
  - Replace the pointers in the `Reference: the Line post-task hook (copy)` sections of `apps/guarddrill/power/README.md` and `apps/guarddrill/README.md` by the identical hook JSON in a fenced block, keeping the sentences about the Line power and server and about Line task criteria. The Guard_Power folder still holds no hook file.
  - _Requirements: 4.10, 4.12, 4.15, 8.10, 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7, 12.8, 12.9, 12.10, 12.11, 12.12, 12.13, 12.14_

- [x] 5.2 Write the golden test for the hook file
  - File: `skeleton/tests/test_mcp_hookfile.py`.
  - Valid UTF-8 JSON without a byte order mark; trigger `PostTaskExec`; action type `agent`; the prompt holds `task_promises`, `drill`, `drill_status`, `DID_NOT_RUN`, `RED RABBIT:`, the exact text `RED RABBIT: DID_NOT_RUN: task identifier unavailable`, the argument `task` and the installed server name derived from the power files; it holds no `confirm_credits`, no `reviewer` in a gate list and no instruction to run a shell.
  - The fenced JSON of the Line power README, of the Guard power README and of `apps/guarddrill/README.md` each equals the hook file after parsing both as JSON.
  - The Line power README holds the commit-before-mark rule and never tells the user to commit after completion. The texts `UNVERIFIED IN A LIVE SESSION` and `BLOCKED:` and the placeholder `TASK_ID_SOURCE: UNPROVEN` are present exactly while `TRIALS.md` has no `passed` T10 line and no `passed` hook trial line, and the test fails in the other direction too (a `passed` T10 and a leftover placeholder).
  - The Guard_Power folder holds no hook file.
  - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.7, 12.8, 12.9, 12.10, 12.12, 12.13, 12.14, 14.11_

- [x] 5.3 Add the Kiro_Feature_Table to the root README
  - Edit `README.md`: one added section with the table of the design (columns `Kiro feature`, `Its one job here`, `The file that proves it`; rows specs, steering, custom agents, hooks, MCP server, powers, property tests; paths in code format, repository-relative; the property-test row names `skeleton/tests/test_mcp_properties.py`).
  - Add the short verified or `not yet run` list that mirrors the `TRIALS.md` files (T1 to T13), mark the two Powers as packaged in the Status section, and remove the lines that say the slice drill is not packaged as a Kiro power. Make no other edit.
  - If a path named in the table does not exist (for example `.kiro/hooks/red-rabbit-guard.json` or `.kiro/agents/red-rabbit-reviewer.json`), do not create it; report the path in the task result so the user can decide.
  - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 13.7, 13.8_

- [x] 5.4 Write the README table test
  - File: `skeleton/tests/test_mcp_readme.py`.
  - The table has three columns and the seven feature names, no two `Its one job here` cells are equal, every backticked path in the last column exists, and the Status section no longer says the slice drill is not packaged.
  - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5, 13.6, 14.12_

- [x] 5.5 Write the scan tests and the static planning check
  - File: `skeleton/tests/test_mcp_scans.py`.
  - Scan the new modules and tests for `open(` without `encoding=`, `shell=True`, `--trust-all-tools`, an import from `apps` inside `skeleton/`, `--list-tools` anywhere, a `print(` in a Server module (the probe module is exempt), and a `--kiro-cli` argument in `childcmd.py`.
  - Pin that `drillcmd.DEFAULT_GATES`, `RECORD_NAME`, `TEXT_NAME` and `HTML_NAME` exist, so a rename in the planter lane fails loudly.
  - Static planning check with no `git diff` call: hold the literal tuple `PLANTER_OFF_LIMITS` of the design (file paths, folder prefixes ending in `/`, and `fnmatch` patterns for `test_plant_*.py` and `_plant_*.py`), including `skeleton/README.md` and `apps/line/README.md`. Read every path that the declaration lines of `.kiro/specs/wiring/tasks.md` and the "Edited files" table of the design name as created or edited, and fail naming the path when one equals a tuple file, lies under a tuple folder or matches a tuple pattern. The docstring and the README say honestly that this detects a wrong declaration in the plan only and cannot detect an actual edit to an existing off-limits file; the actual-edit check is the Driver trial T12.
  - Assert that `pytest` and `hypothesis==6.150.0` are the only third-party imports of the new tests.
  - _Requirements: 2.10, 2.11, 3.13, 8.3, 8.10, 14.18, 14.19, 14.20_

- [x] 5.6 Add the `plant` tool (conditional on the planter state)
  - At the start of this task, check whether `redrabbit.planter` can be found (`importlib.util.find_spec`, no import). If it is found, add `skeleton/redrabbit/mcpserver/plantool.py` and register `plant` in `linetools.build_line_server` by one registry line. If it is not found, add the module anyway but leave it unregistered, and say so in the task result so the user can finish this task after the planter merges.
  - `plant`: required `repo`, `spec`, `out`, `confirm_credits`; optional `per_promise`, `promise`, `controls`, `wait_seconds`. It is always a Credit_Tool_Call and runs `[sys.executable, "-m", "redrabbit", "plant", ...]` as a Job with the same rules as `drill` (record `null`, `record_written` false). Read the flag names from the planter's published command line at this time.
  - Add the `plant` lines to the Line_Power skill files and README tool list only when the tool is registered.
  - Touch only new modules of this spec, `linetools.py`, and Line_Power files. Edit no file of the planter lane.
  - Write `skeleton/tests/test_mcp_plant.py`: after the handshake, `tools/list` has `plant` exactly when the planter is present; `plant` with `confirm_credits` false or missing gives `NOT STARTED:` and leaves the Stand_In marker absent.
  - _Requirements: 4.1, 4.2, 5.1, 5.12, 5.13, 7.11, 14.7_

- [x] 5.7 Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

### 6. Driver trials

- [x] 6.1 Build the Driver runbook
  - Create `apps/line/docs/driver-trials.md`: for T1 to T13, the exact command (for example `kiro-cli chat --v3 --no-interactive --trust-workspace --trust-tools=@<server>/map` with the server's standard error sent to a log file), the pass condition read from the Server's own log and never from the exit code of `kiro-cli`, and the `TRIALS.md` line to write (`<trial id> | <surface> | <Kiro version> | <date> | passed / failed / not run | <evidence>`). T4 uses the stand-in server `skeleton/tests/_mcp_standin_server.py` with its tool `hold(seconds)`, registered in the `.kiro/settings/mcp.json` of the sample project for the trial only. T13 uses `python -m redrabbit.mcpserver.probe`. No trial uses `--list-tools`, and neither Server has an option for the trials.
  - The order is T10 before T6 and T11. Trials never run in the test suite and never start from a Kiro session.
  - _Requirements: 2.7, 7.10, 15.1, 15.2, 15.4, 15.6, 15.14, 15.15, 15.16, 15.17_

- [ ] 6.2 Run trials T1, T2 and T3 (trust list and names)
  - **Driver runs this.** T1: three `map` calls with `--trust-tools=@<server>/map`, pass when the Server log shows three completed calls with `isError` false. T2: one `task_promises` call with the same trust list, pass when the log shows no completed call. T3: record the server and tool ID forms (`@<server>/<tool>` and `mcp_<server>_<tool>`) for a workspace `.kiro/settings/mcp.json` server and for an installed Power.
  - Write one line per trial to `apps/line/power/TRIALS.md` and `apps/guarddrill/power/TRIALS.md`. Update both Power READMEs with the recorded names. If the installed name differs from the design, change the test constant, the README and the hook prompt together in one commit.
  - _Requirements: 8.8, 15.1, 15.2, 15.3, 15.4, 15.5, 15.10, 15.13_

- [ ] 6.3 Run trials T4 and T5 (long calls and result equality)
  - **Driver runs this.** T4: on `red-rabbit-sample-b` (spec `.kiro/specs/retry-backoff`) with the five stored rabbits of `apps/line/acceptance-sample-b/` and gates `examples` and `full`, use the stand-in server tool `hold(seconds)` to record whether a blocking call over 120 seconds survives in the IDE and in CLI V3. Set `DEFAULT_WAIT_SECONDS` in `consts.py` from the result; keep the cap at 120.
  - T5: pass only when every cell label of every Criterion_Id and gate of the `drill` tool result equals the Drill_Record of `python -m redrabbit drill` for the same run inputs.
  - Record both in the two `TRIALS.md` files.
  - _Requirements: 7.10, 15.6, 15.7, 15.10, 15.13_

- [ ] 6.4 Run trial T10 (task identifier, blocking)
  - **Driver runs this.** In a live CLI V3 or IDE session, find the exact context or correlation mechanism by which the hook agent learns the Task_Id of the task that just finished (the field or value, its name, its form). Pass only when the Task_Id read by the agent equals the id of the task marked complete in three runs on three different tasks. When the agent has to infer the task the trial is `failed`, the hook stays `BLOCKED` and reports `RED RABBIT: DID_NOT_RUN: task identifier unavailable`.
  - On `passed`: replace the placeholder `TASK_ID_SOURCE: UNPROVEN` in the hook file by the proven source, update its three README copies, and remove the README `BLOCKED:` text, in one commit (the golden test of task 5.2 checks both directions). On `failed`: change nothing.
  - Record the line in `apps/line/power/TRIALS.md`.
  - _Requirements: 12.3, 12.13, 15.10, 15.13, 15.14_

- [ ] 6.5 Run trials T6 and T7 (the hook)
  - **Driver runs this**, after T10 passed. T6: copy the hook into `.kiro/hooks/` of sample B and run both outcomes in a CLI V3 or IDE session. Run A: commit the implementation changes of one `retry-backoff` task whose `_Requirements:` line names a Criterion_Id, then mark the task complete. Pass when the hook fires exactly once, the agent uses the Task_Id of T10, the report starts with `RED RABBIT: RAN`, and the `drill` result holds a `metadata_only_allowance` that names the `tasks.md` path and the task (the allowed checkbox-only transition). Run B: change an implementation file without committing it, then mark a task complete. Pass when the `drill` call returns `NOT STARTED:` with the dirty path and the report is `RED RABBIT: DID_NOT_RUN`. Record the surface, the trigger name shown, whether the `agent` action runs, the Task_Id_Source and the report text.
  - T7: repeat with the Line server disabled. Pass when the report starts with `RED RABBIT: DID_NOT_RUN`.
  - On a pass, replace `UNVERIFIED IN A LIVE SESSION` in the Line power README by the surface, version and date. If the trigger or action differs, report it and rewrite the hook file, its README copies and its golden test together.
  - _Requirements: 4.12, 4.13, 12.10, 12.13, 15.8, 15.9, 15.10, 15.13_

- [ ] 6.6 Run trial T11 (checkbox allowance)
  - **Driver runs this**, after T10 passed. Mark a task complete with its implementation committed: pass when the `drill` call succeeds with a `metadata_only_allowance` that names the `tasks.md` path and the Task_Id. Repeat with one extra dirty path and again with a second changed line in `tasks.md`: pass when each gives `NOT STARTED:` and the report `RED RABBIT: DID_NOT_RUN`.
  - Record the line in `apps/line/power/TRIALS.md`.
  - _Requirements: 4.12, 4.13, 4.14, 15.10, 15.13, 15.15_

- [ ] 6.7 Run trials T12 and T13 (off-limits baseline and install probe)
  - **Driver runs this.** T12, before the merge: run `git diff --name-only <merge-base>..HEAD` on the wiring lane and compare the output with the `PLANTER_OFF_LIMITS` tuple. Pass when no listed path appears. Write in the record that this sees only the commits of the wiring lane and does not detect an edit that the `planter` lane makes.
  - T13: run `python -m redrabbit.mcpserver.probe redrabbit-mcp` and `python -m redrabbit.mcpserver.probe guarddrill-mcp`. Pass when each prints `PASS` and lists exactly the tools of that app. Use no `--list-tools` argument.
  - Record T12 in `apps/line/power/TRIALS.md` and T13 in both `TRIALS.md` files.
  - _Requirements: 8.7, 14.19, 15.10, 15.13, 15.16, 15.17_

- [ ] 6.8 Run trials T8 and T9 (install paths)
  - **Driver runs this.** T9: install each Power in CLI V3 by local path and check that the tools are listed. T8 (the maintainer, after the repository is public on Mon 30): import each Power from the GitHub URL in the IDE (Add Custom Power, Import power from GitHub), check that the keywords wake the Power and the tools are listed.
  - Record both in the two `TRIALS.md` files and the two READMEs. A trial not run is written as `not run`.
  - _Requirements: 15.10, 15.11, 15.12, 15.13_

- [ ] 6.9 Record the final trial status in the READMEs
  - Update the verified or `not yet run` list in the root `README.md` from the `TRIALS.md` files (trial, `passed`, `failed` or `not yet run`, surface, version, date), and name the trials that failed or were not run in each Power README. Run `skeleton/tests/test_mcp_readme.py`, `test_mcp_hookfile.py` and `test_mcp_powers.py` to confirm the files agree.
  - _Requirements: 13.7, 15.10, 15.13_

### 7. The drill command line now needs `--confirm-credits`

- [x] 7.1 Use the shared Credit_Predicate and pass the flag to the `drill` child
  - Run after the `slice` task 7.1 (the predicate `inputs.gates_spend_credits`) and the `slice` task 7.2 (the flag in the Drill_Command).
  - In `skeleton/redrabbit/mcpserver/linetools.py` make `_drill_is_credit` return `inputs.gates_spend_credits(DEFAULT_GATES if gates is None else gates)` and delete its own `"reviewer" in ...` rule. In `skeleton/redrabbit/mcpserver/childcmd.py` give `drill_argv` the parameter `confirm_credits: bool = False` that appends `--confirm-credits` (as `plant_argv` does), and pass `confirm_credits=v.get("confirm_credits") is True` from `_start_drill`.
  - Touch only `linetools.py`, `childcmd.py` and tests named `test_mcp_*`; no file of the Off_Limits_Tuple (the callers in those files are updated by `slice` task 7.4).
  - Write the tests of Requirement 14.27 in `skeleton/tests/test_mcp_credits.py` and `test_mcp_jobs.py` (the existing `drill_argv` assertion is extended), and extend Property 2 in `skeleton/tests/test_mcp_properties.py` with the predicate agreement and the child flag (it starts a Server process, so `@settings(max_examples=10, deadline=None)`).
  - Run `test_mcp_credits.py`, `test_mcp_linetools.py`, `test_mcp_jobs.py`, `test_mcp_properties.py` and `test_mcp_envelope.py`.
  - _Requirements: 4.2, 4.16, 4.17, 14.14, 14.27_

## Notes

- Property tests are separate sub-tasks, one per property. As the design states, the skeleton properties are in `skeleton/tests/test_mcp_properties.py` and the Guard instances in `apps/guarddrill/tests/test_mcpserver.py`, so tasks that write the same file sit in different waves.
- Property 14 lives in `apps/guarddrill/tests/` so that no file in `skeleton/` imports `guarddrill`.
- Task 5.6 is the late, conditional `plant` task of Requirement 5.13. It touches only new modules of this spec, `linetools.py` and Line_Power files.
- The Metadata_Only_Allowance is built in tasks 2.2 and 2.3 and tested in 2.13 and 2.16. The hook stays blocked until trial T10 (task 6.4) passes.
- The lane test of task 5.5 is a static planning check. It cannot detect an edit to an existing off-limits file; trial T12 (task 6.7) covers the wiring lane's commits only.
- Checkpoints ensure incremental validation.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.4"] },
    { "id": 2, "tasks": ["1.3"] },
    { "id": 3, "tasks": ["1.5", "1.6", "1.12", "1.13", "1.14", "1.15"] },
    { "id": 4, "tasks": ["1.7"] },
    { "id": 5, "tasks": ["1.8"] },
    { "id": 6, "tasks": ["1.9"] },
    { "id": 7, "tasks": ["1.10"] },
    { "id": 8, "tasks": ["1.11"] },
    { "id": 9, "tasks": ["1.16"] },
    { "id": 10, "tasks": ["2.1"] },
    { "id": 11, "tasks": ["2.2"] },
    { "id": 12, "tasks": ["2.3"] },
    { "id": 13, "tasks": ["2.4", "2.14"] },
    { "id": 14, "tasks": ["2.5", "2.15"] },
    { "id": 15, "tasks": ["2.6", "2.16"] },
    { "id": 16, "tasks": ["2.7", "2.17"] },
    { "id": 17, "tasks": ["2.8", "2.18"] },
    { "id": 18, "tasks": ["2.9"] },
    { "id": 19, "tasks": ["2.10"] },
    { "id": 20, "tasks": ["2.11"] },
    { "id": 21, "tasks": ["2.12"] },
    { "id": 22, "tasks": ["2.13"] },
    { "id": 23, "tasks": ["2.19"] },
    { "id": 24, "tasks": ["3.1"] },
    { "id": 25, "tasks": ["3.2"] },
    { "id": 26, "tasks": ["3.3"] },
    { "id": 27, "tasks": ["3.4"] },
    { "id": 28, "tasks": ["3.5"] },
    { "id": 29, "tasks": ["3.6"] },
    { "id": 30, "tasks": ["3.7"] },
    { "id": 31, "tasks": ["3.8"] },
    { "id": 32, "tasks": ["4.1", "4.2"] },
    { "id": 33, "tasks": ["4.3"] },
    { "id": 34, "tasks": ["4.4"] },
    { "id": 35, "tasks": ["5.1"] },
    { "id": 36, "tasks": ["5.2", "5.3", "5.6"] },
    { "id": 37, "tasks": ["5.4", "5.5"] },
    { "id": 38, "tasks": ["5.7"] },
    { "id": 39, "tasks": ["6.1"] },
    { "id": 40, "tasks": ["6.2"] },
    { "id": 41, "tasks": ["6.3"] },
    { "id": 42, "tasks": ["6.4"] },
    { "id": 43, "tasks": ["6.5"] },
    { "id": 44, "tasks": ["6.6"] },
    { "id": 45, "tasks": ["6.7"] },
    { "id": 46, "tasks": ["6.8"] },
    { "id": 47, "tasks": ["6.9"] },
    { "id": 48, "tasks": ["7.1"] }
  ]
}
```
