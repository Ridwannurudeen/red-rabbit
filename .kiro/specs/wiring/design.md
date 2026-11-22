# Design Document

## Overview

This design makes Kiro use Red Rabbit the Kiro way. An agent runs a drill through one MCP tool and no shell. Each application ships as a Kiro power whose MCP server is Red Rabbit's own. One workspace hook drills the promises of a finished spec task. The root README then states the one job of each Kiro feature with the file that proves it.

The design adds no gate, no rabbit logic and no containment code. Every drill still runs through the existing commands `python -m redrabbit drill` and `python -m guarddrill drill`, started as a contained child process of the server. Containment, the live list, the hardened gate environment and the headcount therefore apply exactly as they do on the command line (Requirement 4.6, 4.7).

New pieces:

- A stdio MCP server framework, `skeleton/redrabbit/mcpserver/` (standard library only, no MCP SDK), with the Line tool set.
- A second server, `apps/guarddrill/guarddrill/mcpserver.py`, that builds on the framework and serves the Guard tool set.
- Two powers: `apps/line/power/` and `apps/guarddrill/power/`.
- One hook file for users to copy: `apps/line/docs/post-task-drill.json`.
- One added section and two changed lines in the root `README.md`.
- Offline tests, and the Driver trials with a record file in each power folder.

### Research summary

Sources were fetched on 18 Nov and are quoted from the requirements Background. Nothing in this section is new research; each item is a constraint that shapes a decision.

| Finding | Source | Effect on the design |
|---|---|---|
| A power is a directory with `plugin.json` and the optional `skills/` and `mcp.json`. `keywords` wake the power. A skill is `skills/<name>/SKILL.md` with `name` and `description`. Kiro renames each server of `mcp.json` on install (`power-<power>-<server>`). Hooks and steering exist only in the older POWER.md format. | https://kiro.dev/docs/powers and https://kiro.dev/docs/powers/create | The powers hold no hook and no steering file. The hook is a separate file that the user copies. The hook prompt names the installed server name (D8). |
| GitHub-URL install is documented for the IDE only. CLI V3 installs by catalog name or local path. | same | The README says so. The CLI path is tried by local path only (Requirement 15.12). |
| `Post Task Execution` is a supported trigger in the IDE and CLI V3. The page gives no payload for the task triggers. The schema in the IDE lists `PostTaskExec` and the action types `command` and `agent`. | https://kiro.dev/docs/hooks/types/ | The hook uses `PostTaskExec` and `agent`, both marked `UNVERIFIED IN A LIVE SESSION` until the Driver trial records a firing (D9). The prompt does not rely on a payload field. |
| MCP docs name `timeout` and `timeoutMs` as the connection timeout. No tool-call timeout is named. | https://kiro.dev/docs/mcp/configuration/ | A drill is never one long blocking call by default. The server starts a Job and the agent polls (D2). `wait_seconds` is a named constant that the Driver trial can change. |
| V3 names an MCP tool `mcp_<server>_<tool>` in hook and permission events and `@<server>/<tool>` in a headless trust list. Confirmed live for server `rr`, tool `rr_ping` (`hookreplay.CONFIRMED_MCP_IDS`). | live trial on kiro-cli 3.5.0 | The trust-list trial reuses this pair (Requirement 15.2). |
| `drillcmd.execute` prints the text map and a summary line to standard output. | `skeleton/redrabbit/drillcmd.py` | The server cannot call `execute` in its own process, because those lines would reach the protocol channel. It runs the drill as a child process with captured output (D3). |
| The drill reads the spec and plants every rabbit at `HEAD`. | `drillcmd.prepare`, `inputs.resolve_repo` | A task whose changes are not committed is not in the drilled code. `require_clean` makes that visible (D10). |

## Architecture

```mermaid
flowchart LR
    subgraph Kiro
        A[Agent] -->|tools/call| M[MCP client]
        H[PostTaskExec hook] -->|agent prompt| A
    end
    M <-->|stdio JSON-RPC| LS[Line_Server<br/>redrabbit-mcp]
    M <-->|stdio JSON-RPC| GS[Guard_Server<br/>guarddrill-mcp]
    subgraph skeleton/redrabbit/mcpserver
        FW[framework<br/>loop, dispatch]
        CK[argcheck<br/>paths]
        JB[jobs<br/>child process, tree kill]
        LT[linetools]
    end
    LS --- FW
    GS --- FW
    FW --> CK
    FW --> JB
    LS --- LT
    JB -->|argv list, shell=False| D1[python -m redrabbit drill]
    JB -->|argv list, shell=False| D2[python -m guarddrill drill]
    D1 --> R1[(drill-record.json)]
    D2 --> R2[(guard-drill-record.json)]
    LT -->|rendercmd.load_record, build_map_view| R1
    GS -->|record.load_record| R2
```

### Flow of one drill call

1. The Server reads a Request_Line, parses it, and answers at once for `initialize`, `ping`, `tools/list` and every fault.
2. For `tools/call` it runs the fixed check order of "Argument checking" on a worker thread, so the read loop keeps answering `ping` and status calls (Requirement 7.9).
3. A passed call registers a Job. The Job table starts the child process, with an argument list and `shell=False`, and waits for it for at most Wait_Seconds.
4. If the child ends in time, the Server reads the stored record and answers with the summary. If not, it answers `running` with the Job_Id, and the agent calls the status tool.
5. A reader thread drains the child's standard output and standard error into bounded buffers, so a chatty child can never block on a full pipe or write to the protocol channel.

### Module layout

```
skeleton/redrabbit/mcpserver/            # NEW package. Never imports from apps/.
  __init__.py       # docstring only
  __main__.py       # Line_Server entry: main(argv) -> int; also the console script target
  consts.py         # PROTOCOL_VERSIONS, DEFAULT_WAIT_SECONDS = 20, MAX_WAIT_SECONDS = 120, limits
  protocol.py       # encode_line / decode_line, error codes, bounded line reader (pure + stdin reader)
  framework.py      # ToolSpec, Server (loop, dispatch, tool registry, stdout binding, shutdown)
  argcheck.py       # check_arguments(spec, arguments) -> checked dict | ToolFault; path helpers
  jobs.py           # JobTable, Job, ChildRun (Popen, drain threads, tree kill)
  childcmd.py       # drill_argv(...), guard_argv(...), plant_argv(...) (pure)
  summary.py        # drill_summary(record) -> dict, guard_summary(record) -> dict (pure)
  critfilter.py     # filter_rabbits(folder, ids, dest) -> list[str] (the Criterion_Ids that matched)
  taskpromises.py   # find_task, split_requirements (pure)
  linetools.py      # drill, drill_status, task_promises, map; build_line_server()
  plantool.py       # plant tool; added by one late task only (Requirement 5.13)
  README.md
apps/guarddrill/guarddrill/
  mcpserver.py      # NEW module: guard_drill, guard_drill_status, guard_map; main(argv)
apps/line/
  power/            # NEW: plugin.json  mcp.json  README.md  TRIALS.md  skills/drill/SKILL.md  skills/map/SKILL.md
  docs/post-task-drill.json   # NEW: the hook file users copy
apps/guarddrill/
  power/            # NEW: plugin.json  mcp.json  README.md  TRIALS.md  skills/drill-guards/SKILL.md
skeleton/tests/
  test_mcp_protocol.py  test_mcp_argcheck.py  test_mcp_jobs.py  test_mcp_linetools.py
  test_mcp_session.py   test_mcp_credits.py   test_mcp_powers.py  test_mcp_hookfile.py
  test_mcp_readme.py    test_mcp_scans.py     test_mcp_properties.py
  _mcp_client.py  _mcp_standins.py
apps/guarddrill/tests/test_mcpserver.py
```

Edited files outside the new modules:

| File | Edit | Why |
|---|---|---|
| `skeleton/pyproject.toml` | Add `redrabbit-mcp = "redrabbit.mcpserver.__main__:main"` under `[project.scripts]`. | Requirement 8.5. The existing `packages.find` pattern `redrabbit*` already includes the new package. |
| `apps/guarddrill/pyproject.toml` | Add a `[build-system]` (setuptools), `[tool.setuptools.packages.find]` with `include = ["guarddrill*"]`, `dependencies = ["redrabbit"]` and `[project.scripts] guarddrill-mcp = "guarddrill.mcpserver:main"`. | Requirement 8.5. Today the file has no build system, so `pip install` cannot install it. |
| `README.md` (root) | One new section, the Kiro_Feature_Table, plus the Status lines of Requirement 13.6. | Requirement 13. |
| `apps/guarddrill/README.md`, `skeleton/README.md` | One sentence each that names the server and the power. | Every folder has its own README. |

Dependencies flow upward only: `mcpserver/` imports from the rest of `redrabbit`; `guarddrill/mcpserver.py` imports from `redrabbit.mcpserver` and `guarddrill`; nothing in `skeleton/` imports `guarddrill` or anything under `apps/`.

### Off-limits files (planter lane)

The `planter` spec is built at the same time in another lane. This spec edits, creates, renames and deletes none of these files. It imports from them and calls the `python -m redrabbit` command line only. The list is taken from the planter design ("Engine edits" and the module tree) and from the Background of the requirements.

| Path | Planter change |
|---|---|
| `skeleton/redrabbit/replay.py` | registers `plant` |
| `skeleton/redrabbit/drill.py` | public alias `live_worktree` |
| `skeleton/redrabbit/procguard.py` | public alias `exclusive_run` |
| `skeleton/redrabbit/agents.py` | `AgentRun.launched`, `read_root` |
| `skeleton/redrabbit/kirohook.py` | `read_root` |
| `skeleton/redrabbit/_guard.py` | `--read-root` check |
| `skeleton/redrabbit/records.py` | `DrillRecord.not_tested` |
| `skeleton/redrabbit/drillcmd.py` | reads `planter-record.json`, prints the `ctl-` notice |
| `skeleton/redrabbit/mapview.py`, `maptext.py`, `maphtml.py` | the `NOT TESTED` cell |
| `skeleton/redrabbit/outfiles.py` | `write_bytes_file` |
| `skeleton/redrabbit/planter/` (whole folder) | created |
| `skeleton/redrabbit/launchfail.py` | created |
| `skeleton/tests/test_plant_*.py`, `skeleton/tests/_plant_*.py` | created |
| `apps/line/README.md` | names `plant` |
| `apps/line/acceptance-planter-sample-b/` | created by the Driver's run |
| `apps/line/tests/test_check_acceptance.py` | created |

Consequences for this design:

- The README of the Line_Power lives in `apps/line/power/README.md`, a new file, so `apps/line/README.md` stays untouched. The hook file lives in the new folder `apps/line/docs/`. The Line_Power is mentioned in the root README only.
- The test of Requirement 14.19 holds this list as a literal tuple, `PLANTER_OFF_LIMITS`, and asserts two things without any `git diff` call: no new file of this spec has a path in the list, and no new test or module of this spec contains an `open(` or `write` call whose target path is in the list. The Driver checks the commit stat by eye before the merge.
- `mcpserver/` imports only `inputs`, `rendercmd`, `mapview`, `maptext`, `records`, `manifest`, `parser`, `drillcmd` (the constants `DEFAULT_GATES`, `RECORD_NAME`, `TEXT_NAME`, `HTML_NAME` only) and `replay` (never). It imports none of the planter's new names, with one exception: `plantool.py` finds `redrabbit.planter` through `importlib.util.find_spec` and starts it as a child process, and never imports it.
- `drillcmd.DEFAULT_GATES`, `RECORD_NAME`, `TEXT_NAME` and `HTML_NAME` are public module constants that the planter lane leaves in place. A scan test pins that each of them exists, so a rename in the other lane fails loudly (the same pattern as the planter's own pin test).

## Design decisions

### D1. One framework, one server per app (Requirement 8)

The framework is one package, `redrabbit.mcpserver`. Each app builds its own tool set on it and ships its own console script.

| Option | Result |
|---|---|
| One server with both tool sets | A Line user sees Guard tools, and the server needs `guarddrill` installed. Both powers would list the same server. Rejected. |
| Two unrelated servers | The JSON-RPC loop, argument checker, Job table and stdout discipline would be written twice. Rejected. |
| **One framework, one server per app** | Each power lists exactly its own tools (Requirement 11.6). The Guard server needs `guarddrill` and `redrabbit`; the Line server needs `redrabbit` only. Chosen. |

### D2. Job start plus status, not one blocking call (Requirement 7)

The MCP docs name a connection timeout and no tool-call timeout. A drill takes minutes (the reviewer gate starts `kiro-cli` sessions). A tool that blocks for minutes may be cut by a client limit nobody documented. The design therefore starts the drill as a Job, waits at most Wait_Seconds (default 20), and returns `running` with a Job_Id. The agent calls `drill_status` (which waits again).

The default is one named constant, `consts.DEFAULT_WAIT_SECONDS = 20`. The Driver trial of Requirement 15.6 measures whether a blocking call of more than 120 seconds survives in the IDE and in CLI V3. If it does, the constant is raised (and the cap `MAX_WAIT_SECONDS` stays 120, as the requirement says), and no tool code changes. The start-and-poll shape stays either way, because it also lets a client that cancels a call leave the drill running.

### D3. The drill is a child process (Requirement 4.6)

`drillcmd.execute` writes the text map and a summary line to standard output. An in-process call would put those lines on the protocol channel. The server instead starts `[sys.executable, "-m", "redrabbit", "drill", ...]` with `stdin=DEVNULL`, `stdout=PIPE`, `stderr=PIPE`, `encoding="utf-8"`, `errors="replace"`, `shell=False`. This also keeps every Containment check in force without the server calling `containment.verify` itself, and keeps a crashing drill from taking the server down.

The server never builds the result from the child's text. It reads the record file the child wrote (`rendercmd.load_record`) and builds the summary from it with `mapview.build_map_view` (Requirement 5.5).

### D4. Console scripts and how Kiro finds the server (Requirement 8.5 to 8.8)

`mcp.json` holds `command` equal to one executable name and no `args`. A name is the same on Windows and Linux and needs no shell. The scripts are `redrabbit-mcp` and `guarddrill-mcp`.

README recommendation (Open Design Question 3):

- **Windows 11:** `pipx install` is not part of the standard library toolchain, so the README gives the plain route first: `python -m pip install --user <path>\skeleton` then `<path>\apps\guarddrill`. The user Scripts folder is on the `PATH` that the IDE inherits only after a restart, so the README says so and gives the fallback.
- **Linux:** the same commands; `~/.local/bin` is normally on the `PATH`.
- **Fallback on both:** replace `command` by the absolute path of the console script (`where.exe redrabbit-mcp` or `command -v redrabbit-mcp` prints it).
- **Check:** `redrabbit-mcp --list-tools` and `guarddrill-mcp --list-tools` print the tool names and exit without reading standard input (Requirement 2.11).

The Driver trial of Requirement 15.5 records which route worked, and the README is updated with the result. The design does not install anything itself (tech rule: never install or upgrade packages).

### D5. Tool names, descriptions and the credits rule (Requirement 4)

A Credit_Tool_Call is a call that would start `kiro-cli`: `drill` with `reviewer` among its gates (the default gate list includes it, so a bare `drill` call is one) and `plant`. A Credit_Tool_Call needs `confirm_credits` to be the JSON boolean `true`. The string `"true"`, `1` and a missing flag all give `NOT STARTED:`. The check sits after the type checks and before any file system check, so a refused call touches nothing (no folder, no child, no worktree).

There is no `kiro_cli`, `command`, `env` or `shell` property in any schema. `childcmd.py` never passes `--kiro-cli`, so the child uses its own default, the literal `kiro-cli` (Requirement 3.13). `additionalProperties: false` rejects any such argument by name.

### D6. `plant` is conditional (Requirement 5.1, 5.13, Open Design Question 4)

At start the Line_Server calls `importlib.util.find_spec("redrabbit.planter")`. If it is found, the tool `plant` is registered. If not, it is not listed. `find_spec` imports no planter code, so the server never depends on the planter's internals. The tool only starts `[sys.executable, "-m", "redrabbit", "plant", ...]`, whose flags are read from the planter's published command line (`planter/cli.py`) at build time of the late task.

The build reads the state of the `planter` branch when it starts. If the module is absent, the group that builds the Line tools registers four tools and one late task adds `plantool.py` plus the `plant` lines of the Line_Power skills. That task touches only new modules and skill files (Requirement 5.13). The tool list is data (a registry in `linetools.build_line_server`), so adding `plant` is one registry line.

### D7. Selecting criteria for a drill (Requirement 5.3, Open Design Question 2)

`critfilter.filter_rabbits(folder, ids, dest)` reads `rabbits.json` as `{"rabbits": [...]}`, keeps entries whose `criterion` is in `ids`, writes `rabbits.json` into a new folder `<system temp>/red-rabbit-mcp-<32 hex>/rabbits` with the three keys of each kept entry unchanged, and copies each kept `*.diff` byte for byte (`shutil.copyfile`). If `planter-record.json` exists in the source folder it is copied unchanged, so the drill's own handling of it applies. `manifest.load_rabbits` reads the folder with no change: it sees a manifest and exactly the diffs the manifest names.

The folder is removed by the Job when the child ends (in a `finally`), and by the shutdown path for a Job that was ended. A folder is never created before all argument checks passed.

### D8. Server naming and the hook (Requirement 12.4, Open Design Question 5)

Kiro renames the server on install. The installed name is `power-<plugin name>-<server key>`, so `power-red-rabbit-line-red-rabbit` for the Line_Power and `power-red-rabbit-guard-drill-red-rabbit-guard` for the Guard_Power. The README and the hook prompt both name it. A test derives the name from `plugin.json` and `mcp.json` and asserts that the README and the hook prompt contain it, so the three files cannot drift. The Driver trial records the name that Kiro really used, and if it differs, the test constant and the three files change together in one commit.

### D9. The hook is a user-copied file, with unverified markers (Requirement 12)

Powers hold no hook (the docs list hooks only in the older POWER.md format). The hook is one JSON file the user copies into `.kiro/hooks/`. The trigger name `PostTaskExec` and the action type `agent` come from two in-session sources that give no payload. The README therefore carries the marker `UNVERIFIED IN A LIVE SESSION` next to both until the Driver trial records a firing, and then replaces it by the surface (CLI V3 or IDE), the Kiro version and the date. A golden test fails when a README line holds the marker and `TRIALS.md` holds a `passed` line for the hook trial, so a stale marker is caught.

### D10. Clean tree before a hook drill (Requirement 4.10)

The drill plants rabbits at `HEAD`. A task whose edits are uncommitted would be drilled against the code from before the task. The hook sets `require_clean` to true, so the call refuses with `NOT STARTED:` and the paths when anything is changed, and the agent reports `DID_NOT_RUN`. The result of every started call names the first 12 characters of `HEAD` and `repo_dirty` (Requirement 4.11), so a reader of any other drill still knows which code was covered.

Known risk, stated here and not hidden: a finished task also changes the checkbox in `tasks.md`, which is a change under the repo. With `require_clean` as written in Requirement 4.10 the hook reports `DID_NOT_RUN` for every uncommitted task. A user who commits after each task gets a drill. The Driver trial of Requirement 15.8 shows how often this bites. The design keeps the requirement as written and records the risk in the Power README.

### D11. Where `tasks.md` is read from (Requirement 5.8, Open Design Question 6)

`task_promises` reads `tasks.md` and `requirements.md` from the working tree, because the task status changes there. It lists `matched` and `unmatched` and also returns `requirements_source: "working tree"`. When the working tree and `HEAD` hold different criteria, the later `drill` call checks the ids against `HEAD` (Requirement 3.10) and refuses an id that `HEAD` lacks, with the list of ids that exist. The hook reports that as `DID_NOT_RUN`. The mismatch is therefore visible and never silent.

### D12. Ending a Job and its children (Requirement 7.7, Open Design Question 7)

| Platform | Start | End |
|---|---|---|
| Windows | `creationflags=CREATE_NEW_PROCESS_GROUP` | `taskkill /PID <pid> /T /F` as an argument list, then `Popen.wait(30)` |
| Linux | `start_new_session=True` | `os.killpg(pgid, SIGTERM)`, wait up to 5 seconds, then `SIGKILL`, then `Popen.wait(30)` |

A Windows job object would need `ctypes` and gives a stronger guarantee, but `taskkill /T` is standard on every Windows 11 and is enough because the drill's own `run_contained` already ends its process trees. The test checks that no child survives with a heartbeat: the stand-in child spawns a grandchild that touches a marker file every 0.2 seconds; after the server stops, the file's mtime stops moving within a bounded time.

A Job that the Server ended is `failed` with reason `interrupted` and is never reported as a drill result (Requirement 7.8). The Server writes one line to standard error that names the Job_Id and says that leftover worktrees are named by the live list of the Repo.

## Components and Interfaces

### protocol.py

```python
MAX_LINE_BYTES = 1_048_576
ERR_PARSE, ERR_REQUEST, ERR_METHOD, ERR_PARAMS = -32700, -32600, -32601, -32602

def encode_line(message: dict) -> bytes: ...
    # json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n", encoded as UTF-8.
    # ensure_ascii=False keeps text readable; U+2028 and U+2029 are escaped by hand because some
    # line readers split on them. No CR and no embedded LF can survive json.dumps.

def decode_line(raw: bytes) -> object: ...
    # UTF-8 decode (strict), strip, json.loads. Raises LineError(code, message).

class LineReader:                      # bounded reader over a binary stream
    def read(self) -> bytes | None: ...  # next line without LF; None at end of file
    # Reads with readline(MAX_LINE_BYTES + 1). A longer line is consumed to its LF in chunks and
    # reported as OverlongLine, so memory stays bounded.

def error_response(id_, code: int, message: str) -> dict: ...
def result_response(id_, result: dict) -> dict: ...
```

### framework.py

```python
@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    properties: dict[str, dict]          # JSON Schema property objects
    required: tuple[str, ...]
    handler: Callable[[ToolContext, dict], ToolResult]
    credit: Callable[[dict], bool] = lambda args: False   # is this call a Credit_Tool_Call
    read_only: bool = False

@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False

class ToolFault(Exception): ...          # raised by checks and handlers; becomes a Tool_Error

class Server:
    def __init__(self, name: str, version: str, tools: Sequence[ToolSpec], jobs: JobTable): ...
    def serve(self, stdin: BinaryIO, stdout_fd_dup: BinaryIO) -> int: ...   # the loop; returns 0
    def handle(self, message: object) -> dict | None: ...                  # pure dispatch for tests
```

`serve` binds the protocol output first thing: `proto = os.fdopen(os.dup(1), "wb", buffering=0)`, then `os.dup2(2, 1)` and `sys.stdout = sys.stderr`. After that, code in the process and any child that inherits descriptor 1 writes to standard error. Children are started with `stdout=PIPE` in any case. A `threading.Lock` guards `proto.write`, so lines from worker threads never interleave.

`handle` is a pure function of the message and the tool registry plus the Job table. It returns the response dict or `None` for a notification. The read loop calls `handle` inline for everything except `tools/call`, which goes to a worker thread (a `ThreadPoolExecutor(max_workers=4)`, daemon-style shutdown). A worker never raises: the wrapper catches `Exception`, logs the traceback to standard error and answers a Tool_Error that names the exception type (Requirement 2.8).

Method table:

| Method | Answer |
|---|---|
| `initialize` | `{"protocolVersion": <negotiated>, "capabilities": {"tools": {}}, "serverInfo": {"name": ..., "version": ...}}`. Negotiation: the requested version when it is in `PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")`, else `2025-06-18`. |
| `ping` | `{}` |
| `tools/list` | `{"tools": [{"name", "description", "inputSchema"}...]}` |
| `tools/call` | `{"content": [{"type": "text", "text": ...}], "isError": bool}` |
| `notifications/initialized`, `notifications/cancelled` | none |
| anything else with an `id` | Protocol_Error -32601. An unknown notification (no `id`) gets no answer. |

`serverInfo.version` comes from `importlib.metadata.version("redrabbit")` (and `"guarddrill"`), with a fallback that reads the `pyproject.toml` next to the source tree when the package is run from a checkout. A test compares it with `pyproject.toml`.

Message validation order (Requirement 1.9): not an object, or no string `method` → -32600 (id echoed when readable, else null); `params` present and not an object → -32602.

### argcheck.py

```python
def check_arguments(spec: ToolSpec, arguments: object) -> dict: ...   # raises ToolFault; pure
def check_path(name: str, value: object, *, absolute: bool) -> Path: ... # pure: type, empty, length, NUL, absolute
def check_out(out: Path | None, anchor: Path, label: str) -> Path: ...   # inside-anchor, existing-entry checks
def check_wait(value: object) -> int: ...
```

Argument checking order (Requirement 3.11). The first fault is reported and the checks create no folder, start no child and register no Job:

1. `arguments` is an object; no property missing; no property undeclared; each property has the right JSON type (a Python `bool` is not accepted where an integer is declared).
2. Each path argument: a string, not empty, at most 4096 characters, no NUL.
3. Absolute-path rule: `repo`, `project`, `rabbits`, `out`, `record`, `reviewer_agent` absolute; `spec` absolute or relative to the Repo.
4. `wait_seconds` an integer from 0 to 120; `timeout` a finite number greater than 0 and at most 3600 (Guard).
5. `gates` and `seeds` through `inputs.check_gate_names` and `inputs.check_seeds`; `criteria` a non-empty list of distinct strings; `rules` a list of distinct strings.
6. The credits rule (a Credit_Tool_Call without `confirm_credits is True` stops here).
7. Existence of `repo`, `project`, `rabbits`, `spec`, `record`, `reviewer_agent` where the tool needs them. A `project` must hold a `.git` entry (the same check as the Guard Drill command line).
8. `out`: resolved through `os.path.realpath`; refused if it equals or lies inside the Repo (via `textutil.is_inside` for Guard Drill and an equivalent pure helper in `argcheck` for Line, because `skeleton/` cannot import `guarddrill`); refused if it is an existing file or an existing non-empty folder. An absent `out` becomes a new folder `<tmp>/red-rabbit-out/<32 hex>`, created only at Job start.
9. `criteria` against the Requirements_File at `HEAD` (via `inputs.read_requirements`): an unknown id lists the ids that exist.
10. `require_clean` via `git status --porcelain` (the only git call that precedes the start; it is read-only).
11. The filtered Rabbit_Folder (D7). If no entry matches, the call ends with `NOT TESTED:` and the missing ids.

The module keeps one function per check, in this order, in a list `LINE_DRILL_CHECKS`, so a test can assert the order and that no check with side effects precedes the last check.

### jobs.py

```python
class JobState(str, Enum): RUNNING = "running"; DONE = "done"; FAILED = "failed"

@dataclass
class Job:
    job_id: str                 # uuid4().hex, 32 lowercase hex characters
    kind: str                   # "drill" | "guard_drill" | "plant"
    argv: tuple[str, ...]
    out: Path
    started: float
    state: JobState
    result: dict | None         # the final tool result, once DONE or FAILED
    stderr_tail: str
    cleanup: tuple[Path, ...]   # temp folders to remove at the end

class JobTable:
    def __init__(self, runner: Callable[..., ChildRun], keep_finished: int = 20): ...
    def start(self, kind, argv, out, cleanup, finish: Callable[[Job, int], dict]) -> Job: ...
        # raises ToolFault when a Job is running (names its job_id)
    def wait(self, job_id: str, seconds: int) -> Job: ...
        # raises ToolFault for an unknown job_id; returns when the Job ends or the time is up
    def stop_all(self, grace: int = 30) -> list[str]: ...
```

`ChildRun` wraps one `Popen` and two drain threads. Standard output is kept to its last 64 KiB, standard error to its last 64 KiB (the tool reports the last 2000 characters). `finish(job, exit_code)` is the tool-specific function that reads the record and builds the summary; it runs on the watcher thread when the child ends, so `wait` never touches the file system.

One Job at a time per Server process (Requirement 7.5). Finished Jobs are kept in an `OrderedDict` of at most 20; the oldest is dropped. A status call for a finished Job returns `job.result` unchanged, so it is idempotent (Requirement 7.6). The `runner` argument lets tests inject a fake child that ends on command, so the table's rules are tested without processes.

### childcmd.py

```python
def drill_argv(repo, spec, rabbits, out, gates, seeds, reviewer_agent) -> list[str]: ...
def guard_argv(project, out, timeout, rules) -> list[str]: ...
def plant_argv(repo, spec, out, per_promise, promise, controls) -> list[str]: ...
```

Each returns a list that starts with `sys.executable, "-m", <module>, <subcommand>`, where every element is a `str` and every value is passed as its own element (`--gates examples full`, not `--gates "examples full"`). No element comes from a string that was split. There is no `--kiro-cli`. A user value that starts with `-` can still not become a flag: every value follows its own flag name, and argparse reads the element after a flag that takes a value as the value, but a path starting with `-` is refused earlier because all paths are absolute (`repo`, `rabbits`, `out`, `reviewer_agent`) or resolved to an absolute path before use (`spec`).

### summary.py

```python
def drill_summary(record: DrillRecord, gates: Sequence[str]) -> dict: ...
def guard_summary(record) -> dict: ...
```

`drill_summary` is built from `mapview.build_map_view(record)` alone: for each `RowView` one entry `{"criterion": id, "cells": {gate: label}}` with the labels of `MapView.columns`, and per `GateLineView` the counts `caught`, `escaped`, `did_not_run` and the `rating`. No verdict is computed here. `guard_summary` reads the per-rule verdicts from the Guard_Record as `guardmap` does and adds no verdict of its own (Requirement 6.9).

### linetools.py: the Line tool set

`build_line_server(jobs=None, find_planter=...)` returns a `Server` with the tools below.

| Tool | Required | Optional | Credit | Read-only |
|---|---|---|---|---|
| `drill` | `repo`, `spec`, `rabbits` | `out`, `gates`, `seeds`, `reviewer_agent`, `criteria`, `require_clean`, `confirm_credits`, `wait_seconds` | when `reviewer` is in `gates` (default gates include it) | no |
| `drill_status` | `job_id` | `wait_seconds` | no | yes |
| `task_promises` | `repo`, `spec`, `task` | none | no | yes |
| `map` | `record` | none | no | yes |
| `plant` (when present) | `repo`, `spec`, `out`, `confirm_credits` | `per_promise`, `promise`, `controls`, `wait_seconds` | always | no |

`drill_status` takes no `repo`; it finds the Job by `job_id` in the table. `task_promises` takes `spec` as a path (absolute or relative to `repo`).

`taskpromises.find_task(tasks_text, task_id)` scans checkbox lines (`- [ ]`, `- [x]`, `- [-]`, at any indent), takes the first token after the checkbox as the id (trailing `.` removed), and returns the following indented lines up to the next checkbox. It picks the line that starts with `_Requirements:` (the closing `_` optional), strips the markers, and splits on commas, trimming blanks. `matched` holds the tokens that equal a Criterion_Id (as `parser.parse_requirements` returns them, in the order of the line, each once), and `unmatched` holds the other tokens in order. A token such as `AC-3` matches. Free text such as `package layout is in place and importable` is one `unmatched` token.

### guarddrill/mcpserver.py: the Guard tool set

`build_guard_server(jobs=None)` registers `guard_drill` (required `project`; optional `out`, `rules`, `timeout`, `wait_seconds`, `confirm_credits`), `guard_drill_status` (required `job_id`; optional `wait_seconds`) and `guard_map` (required `record`). `confirm_credits` is accepted and ignored (Requirement 6.2), because the tool starts no `kiro-cli`. There is no tool for `live` or `compare`.

The `guard_drill` checks run in the same fixed order. `project` is checked as `cli._check_drill_args` checks it (a folder that holds a `.git` entry). `rules` are not validated against Discovery in the server: the child's own command line does that check and exits 2 with its message, which becomes the Tool_Error (Requirement 4.8). This keeps Discovery out of the check phase and the check phase free of side effects.

### Results: data shapes

A tool result is one text item. A Tool_Error is plain lines. A success is one JSON object serialised with `json.dumps(obj, indent=2, ensure_ascii=False)`, so the agent reads it as text.

```jsonc
// drill / drill_status while running
{ "state": "running", "job_id": "<32 hex>", "waited_seconds": 20,
  "next": "call drill_status with this job_id",
  "repo_head": "0123456789ab", "repo_dirty": false }

// drill / drill_status, done
{ "state": "done", "job_id": "<32 hex>", "repo_head": "0123456789ab", "repo_dirty": false,
  "gates": ["examples", "full"],
  "counts": { "rabbits": 5, "answers": 10 },
  "criteria": [ { "criterion": "AC-1", "cells": { "examples": "caught", "full": "caught" } } ],
  "gate_lines": [ { "gate": "examples", "rating": "...", "caught": 3, "escaped": 1, "did_not_run": 1 } ],
  "files": { "record": "<out>/drill-record.json", "text": "<out>/promise-map.txt", "html": "<out>/promise-map.html" } }

// status for a Job that failed or was ended
{ "state": "failed", "job_id": "<32 hex>", "reason": "interrupted" }
// or, for a non-zero child exit, a Tool_Error:
//   "drill failed: exit code 1\n<last 2000 characters of the child's standard error>"

// task_promises
{ "task": "1.2", "matched": ["AC-3", "AC-4"], "unmatched": [], "requirements_source": "working tree" }

// guard_drill, done
{ "state": "done", "job_id": "<32 hex>",
  "counts": { "rules": 12, "rabbits": 60, "answers": 180 },
  "rules": [ { "rule_id": "...", "verdict": "HELD", "layer": "workspace_hook" } ],
  "files": { "record": "<out>/guard-drill-record.json", "map": "<out>/guard-map.txt" } }
```

`files` lists a path only when the file exists. The Guard `rules` entries hold the verdict string as the Guard_Record holds it (`HELD`, `LET THROUGH`, `NOT DECIDED`, `DID NOT RUN`) and the layer that held, and the model-refusal case stays a separate field exactly as `guardmap.render_map` separates it; the summary function copies the record's own fields and names none of its own.

`map` and `guard_map` return the rendered text (`maptext.render_text`, `guardmap.render_map`) as the result text, write no file and start no child process.

### Error messages

- `NOT STARTED: <reason>` for the credits rule and for `require_clean`. The credits text says the tool starts `kiro-cli`, costs credits, and needs `confirm_credits` set to true.
- `NOT TESTED: no rabbit names <ids>` when `criteria` match nothing.
- `invalid argument <name>: <reason>` for every other fault, naming the property and, for a path, the path.
- A Containment failure of the child gives the message of the command line unchanged, behind `drill failed: exit code N`.

## The power folders

### Plugin manifest (Requirement 9), golden shape

`apps/line/power/plugin.json`:

```json
{
  "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
  "name": "red-rabbit-line",
  "version": "0.1.0",
  "description": "Plants one known bug per acceptance criterion in a throwaway worktree and reports which gates caught it, through the tools drill, drill_status, task_promises and map.",
  "author": { "name": "Red Rabbit" },
  "keywords": ["red rabbit", "rabbit", "promise map", "drill", "acceptance criteria", "mutation", "gate"],
  "homepage": "https://github.com/OWNER/red-rabbit",
  "repository": "https://github.com/OWNER/red-rabbit",
  "license": "MIT"
}
```

`apps/guarddrill/power/plugin.json` has `name` `red-rabbit-guard-drill`, `version` equal to the Guard Drill `pyproject.toml` version, a description of at most 200 characters that names `guard_drill`, `guard_drill_status` and `guard_map`, and the keywords `red rabbit`, `guard drill`, `guard`, `hook`, `fail-open`, `permission rule`, `kiro hook`. The two keyword lists share only `red rabbit` (Requirement 9.6). `OWNER` and the licence string are the values of the root `LICENSE` and the repository URL at the time of the build; a test reads the licence name from `LICENSE`.

`plugin.json` holds no file path and no hook. The files are written as UTF-8 with no byte order mark and LF endings.

### MCP configuration (Requirement 11), golden shape

`apps/line/power/mcp.json`:

```json
{
  "$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
  "mcpServers": {
    "red-rabbit": {
      "type": "stdio",
      "command": "redrabbit-mcp",
      "autoApprove": ["map", "task_promises", "drill_status"]
    }
  }
}
```

`apps/guarddrill/power/mcp.json` has the one server `red-rabbit-guard`, `command` `guarddrill-mcp`, and `autoApprove` `["guard_map", "guard_drill_status"]`. `autoApprove` names only read-only tools. `drill`, `plant` and `guard_drill` are never auto-approved: `drill` and `plant` may cost credits, and `guard_drill` replays hook payloads against the user's own guards, so a person approves it once per session. No file holds an absolute path, a user name, a `${...}` reference or an `env` entry.

### SKILL.md (Requirement 10), golden shape

`apps/line/power/skills/drill/SKILL.md`:

```markdown
---
name: drill
description: Run the Red Rabbit promise drill on a spec through the MCP tools and report each verdict with its criterion id.
---

# Drill a spec

Use only the MCP tools of this power. Never run `python -m redrabbit`, `kiro-cli`, `git worktree` or any other shell command to run a drill.

1. If a spec task is the subject, call `task_promises` with `repo`, `spec` and `task`. Drill only the `matched` ids and tell the user the `unmatched` tokens.
2. Call `drill` with `repo`, `spec`, `rabbits` and `criteria`. Use `gates` of `examples` and `full` unless the user asked for the reviewer.
3. Set `confirm_credits` to true only when the user said in this conversation that the call may cost credits.
4. While the state is `running`, call `drill_status` with the `job_id`. Stop at `done` or `failed`.
5. Report each criterion with its id, each gate cell, and the first 12 characters of the commit.
6. A drill that did not run is `DID_NOT_RUN` with the reason. Never report it as a pass.
7. Drill output can name a team's code. Write none of it into the repository and commit none.
```

`skills/map/SKILL.md` calls the `map` tool on a stored `drill-record.json` and states the same rules (no shell, no output committed, `DID_NOT_RUN` is not a pass). `apps/guarddrill/power/skills/drill-guards/SKILL.md` calls `guard_drill` then `guard_drill_status`, reports each rule as HELD or LET THROUGH with the layer that held, says the first run is an offline replay that needs no Kiro login and no credits, and forbids the same shell commands (including `python -m guarddrill`). The powers hold no `scripts/` folder.

### Power README

Each README holds, in this order: install prerequisites (Python 3.12, git, `kiro-cli` only for the credit tools), the pip commands, the `--list-tools` check, the absolute-path fallback, the installed server name and the trust entry (`@power-red-rabbit-line-red-rabbit/map` as an example, replaced by the recorded value), the tool list with the tools that need `confirm_credits`, the sentence "the power starts nothing until a tool is called", and the Driver trial results. The Line README also holds the hook JSON and its copy commands (see below). The Guard README says that the power ships no Post_Task_Hook, because Criterion_Ids and task links exist only for the Line drill.

## The post-task hook

`apps/line/docs/post-task-drill.json` (UTF-8, no byte order mark):

```json
{
  "version": "v1",
  "hooks": [
    {
      "name": "Red Rabbit: drill the promises of the finished task",
      "trigger": "PostTaskExec",
      "action": {
        "type": "agent",
        "prompt": "A spec task just finished. Drill the promises that it implemented, in this order, and use only MCP tools. Do not run a shell command and do not edit a file.\n1. Call the tool `task_promises` of the MCP server `power-red-rabbit-line-red-rabbit` with `repo` (the absolute workspace root), `spec` (the spec folder, `.kiro/specs/<name>`) and `task` (the id of the task that just finished, as written in its tasks.md).\n2. If `matched` is empty, reply `RED RABBIT: DID_NOT_RUN: no criterion of this task matched` followed by the `unmatched` tokens, and stop.\n3. Call `drill` of the same server with `repo`, `spec`, `rabbits` (the absolute path of `<spec folder>/rabbits`), `criteria` set to `matched`, `gates` set to [\"examples\", \"full\"] and `require_clean` set to true. Never include `reviewer` in `gates` and never set `confirm_credits`: this hook must cost no credits.\n4. While the state is `running`, call `drill_status` with the `job_id` until the state is `done` or `failed`.\n5. Start your report with the line `RED RABBIT: RAN`. Then write one line per criterion and gate cell, as `<criterion id> <gate>: <cell label>`, and the first 12 characters of the commit.\n6. If any tool returns an error, or a tool is not found, or the Job is `failed`, or the rabbits folder does not exist, reply `RED RABBIT: DID_NOT_RUN: <reason>` with the text of the error. Report no verdict and never report a pass in that case."
      }
    }
  ]
}
```

Notes on the hook:

- No `matcher` is set: the docs state that task triggers match every task and give no payload field, so the prompt tells the agent to read the task id from the task that just finished and does not name a payload field. The Driver trial records whether the event carries the task id (Requirement 15.9).
- The `RED RABBIT:` line is the only line the user reads first. `RAN` and `DID_NOT_RUN` are the only two words after it, so a test and a reader can tell them apart at once.
- The hook can reach no real branch: every rabbit runs in a throwaway worktree that the drill discards (the product invariant). `require_clean` adds a second reason that the drilled code is the committed code.
- The README repeats the same JSON between two marker comments, and a test compares the fenced block to the file byte for byte after normalising LF. The copy commands:

```powershell
New-Item -ItemType Directory -Force .kiro\hooks | Out-Null
Copy-Item apps\line\docs\post-task-drill.json .kiro\hooks\post-task-drill.json
```

```sh
mkdir -p .kiro/hooks && cp apps/line/docs/post-task-drill.json .kiro/hooks/post-task-drill.json
```

## The Kiro_Feature_Table

The root README gets one section with this table. Each row names one job, and no two rows name the same job. Each path is repository-relative, in code format, and exists when the build is done (the property-test file is created by this spec).

| Kiro feature | Its one job here | The file that proves it |
|---|---|---|
| Specs | State what each build promises, so that each acceptance criterion gets one rabbit and each task names the criteria it implements. | `.kiro/specs/` |
| Steering | Fix the language, input and output, worktree and product rules that every agent session follows. | `.kiro/steering/` |
| Custom agents | Run the headless reviewer that the reviewer gate asks. | `.kiro/agents/red-rabbit-reviewer.json` |
| Hooks | Act on a Kiro event with no person in the loop: refuse a forbidden tool call, and drill a finished task. | `.kiro/hooks/red-rabbit-guard.json`, `apps/line/docs/post-task-drill.json` |
| MCP server | Let an agent start a drill and read its map without a shell. | `skeleton/redrabbit/mcpserver/`, `apps/guarddrill/guarddrill/mcpserver.py` |
| Powers | Package each application's server, skills and wake words, so that one install adds one application. | `apps/line/power/`, `apps/guarddrill/power/` |
| Property tests | Check, for many generated inputs, that the server refuses bad arguments and never starts `kiro-cli` unasked. | `skeleton/tests/test_mcp_properties.py` |

The section also holds a short "verified in a live session / not yet run" list that mirrors the `TRIALS.md` files (Requirement 13.7): each Driver trial appears with `passed`, `failed` or `not yet run`, and the date and Kiro version when run. The Status section names both powers as packaged, and the lines that say the slice drill is not packaged as a Kiro power are removed. The edit is one added section and those line changes only.

A test parses the table (a header row of three columns, seven rows), checks the first column holds the seven feature names, and checks that every backticked path in the third column exists.

## The Driver trials

The Driver runs these once, by hand, in a terminal or in the IDE. No test and no Kiro session starts them (Requirement 15.1). Results are written by hand into `TRIALS.md` of the power folder, one line per trial:

`<trial id> | <surface: CLI V3 or IDE> | <Kiro version> | <date YYYY-MM-DD> | passed / failed / not run | <evidence>`

| Id | Trial | Passes when | Written to |
|---|---|---|---|
| T1 | Trust list: three `map` calls with `--trust-tools=@<server>/map` | the Server's own log (standard error file via `2> log`) shows three completed `map` calls with `isError` false | `apps/line/power/TRIALS.md` |
| T2 | Untrusted tool: one `task_promises` call with the same trust list | the log shows no completed `task_promises` call | same |
| T3 | Names: server and tool ID forms for a workspace `.kiro/settings/mcp.json` server and for an installed power | both forms recorded | both `TRIALS.md`; both READMEs updated |
| T4 | Long call: `drill` on `red-rabbit-sample-b` (spec `.kiro/specs/retry-backoff`) with the five stored rabbits of `apps/line/acceptance-sample-b/`, gates `examples` and `full`; a test server option holds a call open for N seconds | records whether a blocking call over 120 seconds survives in the IDE and in CLI V3; sets `DEFAULT_WAIT_SECONDS` | same |
| T5 | Result equality: the `drill` result against `python -m redrabbit drill` for the same run inputs | every cell label of every criterion and gate is equal | same |
| T6 | Hook fires: copy the hook into sample B's `.kiro/hooks/`, finish one task of `retry-backoff` whose `_Requirements:` line names a criterion | the hook fires exactly once and the report starts with `RED RABBIT:`; the surface, trigger name, action behaviour, whether the event carries the task id, and the report text are recorded | same |
| T7 | Hook with the tool unavailable (server disabled) | the report starts with `RED RABBIT: DID_NOT_RUN` | same |
| T8 | IDE import of both powers from the GitHub URL (Ridwan, after the repository is public) | the keywords wake each power and the tools are listed | both `TRIALS.md` |
| T9 | CLI V3 install by local path | the tools are listed | both `TRIALS.md` |

Rules of the trials:

- Success is read from the Server's own log, never from the exit code of `kiro-cli`, because `kiro-cli` exits with 0 when a tool is denied or a hook blocks (Requirement 15.4). The Server logs one line per call: tool name, Job_Id when there is one, and the outcome (`ok`, `tool_error`, `protocol_error`), and no argument value (Requirement 2.7). A test pins the log line shape so the trial script can grep it.
- A trial that was not run is written as `not run`, never omitted.
- T3 settles the trust-entry text and the installed server name of D8. T4 settles D2. T6 and T7 settle D9 and remove or keep the `UNVERIFIED IN A LIVE SESSION` marker.
- The trials need a Kiro login and may cost credits. The reviewer gate is not part of any trial (the gates are `examples` and `full`), so T1 to T7 cost the credits of the agent session only.

## Data Models

```python
@dataclass(frozen=True)
class ToolSpec: ...        # see framework.py: name, description, properties, required, handler, credit, read_only

@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False

@dataclass
class Job: ...             # see jobs.py: job_id, kind, argv, out, started, state, result, stderr_tail, cleanup

@dataclass(frozen=True)
class TaskPromises:
    task: str
    matched: tuple[str, ...]
    unmatched: tuple[str, ...]
```

JSON Schema of a tool is generated from the `ToolSpec`: `{"type": "object", "properties": {...}, "required": [...], "additionalProperties": false}`. The property types are:

| Property | Schema |
|---|---|
| `repo`, `project`, `rabbits`, `out`, `record`, `reviewer_agent`, `spec`, `task`, `job_id` | `{"type": "string"}` with a description (absolute path, or relative to the Repo for `spec`) |
| `gates` | `{"type": "array", "items": {"enum": ["examples", "full", "reviewer"]}, "minItems": 1, "uniqueItems": true}` |
| `seeds` | `{"type": "array", "items": {"type": "integer"}, "minItems": 1, "uniqueItems": true}` |
| `criteria`, `rules`, `promise` | `{"type": "array", "items": {"type": "string"}, "minItems": 1, "uniqueItems": true}` |
| `require_clean`, `confirm_credits` | `{"type": "boolean"}` |
| `wait_seconds` | `{"type": "integer", "minimum": 0, "maximum": 120}` |
| `timeout` | `{"type": "number", "exclusiveMinimum": 0, "maximum": 3600}` |
| `per_promise`, `controls` | `{"type": "integer", "minimum": 0}` (bounds taken from the planter command line when the late task is built) |

The schema is documentation for the client. The server checks every rule itself and does not rely on the client having obeyed the schema.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Reflection on the prework: the argument checks of Requirement 3 (types, paths, `wait_seconds`, `gates`, `seeds`, `criteria`) are one input class, "a call that fails a check", so they are one property (Property 1). The credits rule and the child command builder are separate because they have different inputs (Properties 2 and 11). The stdout rule of 2.5 and 2.6 is separate from the stay-alive rule of 2.1 to 2.4 because one needs tools that print and the other needs hostile bytes (Properties 3 and 5). The `initialize` negotiation and the codec round trip are cheap pure properties (Properties 6 and 7). The criteria filter, the summary and `task_promises` each test one pure function (Properties 8, 9 and 10). The Job table rules of 7.2 to 7.6 are one model-based property (Property 12).

### Property 1: A failed argument check is a Tool_Error and nothing else

*For any* tool of either Server and *for any* arguments value that fails a check of Requirement 3 (generated: not an object, a missing required property, an undeclared property, a wrong JSON type, an empty, over-long or NUL-holding path, a relative path where an absolute one is required, a folder that does not exist, `wait_seconds` out of range, a bad `gates`, `seeds` or `criteria` list, any of the properties `kiro_cli`, `command`, `env` and `shell`), the answer is a `tools/call` result with `isError` true and a text that names the faulty argument, no child process is started, no Job is registered, no folder is created, and every byte written to standard output over the session is a Protocol_Line.

**Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13**

### Property 2: `kiro-cli` is never started without `confirm_credits` true

*For any* argument object of the tools `drill` and `plant` in which `confirm_credits` is not the JSON boolean `true` (absent, `false`, the string `"true"`, an integer, `null`, a list), and *for any* `gates` value that includes `reviewer` or is absent, the answer is a Tool_Error that starts with `NOT STARTED:`, the Stand_In `kiro-cli` on the test `PATH` records no launch, no child process is started, no worktree is created and no `out` folder is created. *For any* `guard_drill` call the Stand_In records no launch either, whatever `confirm_credits` holds.

**Validates: Requirements 4.1, 4.2, 4.3, 4.4, 5.12, 6.2**

### Property 3: A bad request line never stops the Server

*For any* byte string that is not a valid JSON-RPC object line (arbitrary bytes, invalid UTF-8, a JSON array, a JSON scalar, an object with no string `method`, an object whose `params` is not an object, a line longer than 1 048 576 bytes, a blank line) followed by a valid `ping` request, the Server writes at most one error line for the bad line (none for a blank line), then answers the `ping` with an empty result and the same id, and the process is still running afterwards.

**Validates: Requirements 1.9, 2.1, 2.2, 2.3, 2.4**

### Property 4: The response id equals the request id

*For any* request id that is a string or an integer and *for any* method (known or unknown), the response carries an `id` equal to the request id, byte for byte after JSON decoding, and no response is written for a notification (a message with no `id`).

**Validates: Requirements 1.6, 1.7, 1.10**

### Property 5: Standard output holds only Protocol_Lines

*For any* session of requests (generated sequences of `initialize`, `ping`, `tools/list`, `tools/call` for the read-only tools and for tools whose child process or handler prints to standard output or standard error, and bad lines), every byte on the Server's standard output parses, line by line, as exactly one compact JSON object that ends with LF alone, and no line holds a CR.

**Validates: Requirements 2.5, 2.6, 14.6**

### Property 6: The Protocol_Line codec round-trips

*For any* JSON-RPC response object (generated from JSON values with Unicode text, including U+2028, U+2029, control characters and surrogate-free emoji), parsing the line that `encode_line` wrote gives an object equal to the original, and the line holds no LF other than its last byte.

**Validates: Requirements 1.1, 2.5**

### Property 7: Protocol version negotiation

*For any* string or non-string `protocolVersion` in an `initialize` request, the answer holds that version when it is one of `2025-06-18`, `2025-03-26`, `2024-11-05`, and `2025-06-18` in every other case, including an absent value.

**Validates: Requirements 1.2, 1.3**

### Property 8: `out` inside the Repo is always refused

*For any* `repo` (a temporary git repository), *for any* relative path below it (including `..` segments that return into the repo, trailing separators, and symbolic links that point into the repo where the platform allows them), and *for any* of the tools `drill`, `plant` and `guard_drill`, a call whose `out` equals the Repo or resolves to a path inside it is answered with a Tool_Error that names both paths, and nothing is created.

**Validates: Requirements 3.5, 6.5**

### Property 9: The criteria filter keeps exactly the matching rabbits

*For any* valid `rabbits.json` with diff files of random bytes and *for any* non-empty list of distinct ids, `filter_rabbits` writes a folder whose manifest holds exactly the entries whose `criterion` is in the list, in the original order, each with its three keys unchanged, and whose diff files are byte-equal to the sources and are the only diffs in the folder; the folder loads through `manifest.load_rabbits` without error. If no entry matches, the drill call ends with `NOT TESTED:` listing the ids that no rabbit names and starts no child process.

**Validates: Requirements 3.10, 5.3, 5.4**

### Property 10: The summary comes from the stored record

*For any* valid Drill_Record (generated with the existing record strategies), `drill_summary(record)` holds, for each criterion row and each gate column, a cell label equal to the label of `mapview.build_map_view(record)`, and, for each gate, counts equal to the `GateLineView` counts; and `guard_summary` holds the verdicts of the Guard_Record without adding or changing any. The `map` and `guard_map` tools return text equal to `maptext.render_text` and `guardmap.render_map` of the same record.

**Validates: Requirements 5.5, 5.6, 5.10, 6.6, 6.7, 6.9**

### Property 11: Child commands are argument lists with no override

*For any* valid checked arguments, `drill_argv`, `guard_argv` and `plant_argv` return a list of `str` that starts with `sys.executable, "-m", <module>, <subcommand>`, in which each user value is its own element (a value that holds spaces, quotes, `;`, `&`, backticks or `$()` is one element, unchanged), which holds no element `--kiro-cli`, and which a `shell=False` start passes unchanged.

**Validates: Requirements 3.13, 4.6**

### Property 12: Job table rules

*For any* sequence of operations on a Job table with a fake child (start, finish with exit code, status with wait 0, status with an unknown id, start again), the following hold: a start while a Job is `running` is refused and names the running Job_Id; a status call for an id that was never started is a Tool_Error; a status call for a finished Job returns the same result every time; at most the last 20 finished Jobs are kept; and a Job that `stop_all` ended is `failed` with reason `interrupted` and never `done`.

**Validates: Requirements 7.2, 7.3, 7.4, 7.5, 7.6, 7.8**

### Property 13: `task_promises` splits requirement tokens exactly

*For any* generated `tasks.md` (tasks with ids, checkbox states, `_Requirements:` lines holding any mix of criterion ids and free text) and *for any* `requirements.md` with a set of criterion ids, the result for a task id that exists has `matched` equal to the tokens of its `_Requirements:` line that equal a criterion id, in order, `unmatched` equal to the other tokens in order, and the concatenation of the two in the original order is the full token list; a task id that does not exist, or a task with no `_Requirements:` line, gives a Tool_Error that names the id.

**Validates: Requirements 5.8, 5.9**

### Property 14: Tool sets are disjoint and complete per server

*For any* Server (Line with and without the planter, Guard), `tools/list` names exactly the tools of its own app, each `inputSchema` has `type` `object`, a `properties` object, a `required` list that is a subset of the property names, and `additionalProperties` false, no schema declares `kiro_cli`, `command`, `env` or `shell`, and the Line and Guard tool name sets share no name.

**Validates: Requirements 1.4, 3.13, 5.1, 6.1, 8.4, 11.6**

## Error Handling

| Condition | Behaviour |
|---|---|
| Request line not JSON, not UTF-8, not an object, over the limit | Protocol_Error (-32700 or -32600), `id` null, next line is read (Property 3). |
| Unknown method with an `id` | -32601 with the same id. Unknown notification: no answer. |
| Unknown tool in `tools/call` | -32602 that names the tool; nothing runs. |
| Argument fault | Tool_Error naming the argument, first fault only, no side effect (Property 1). |
| Credits not confirmed, tree not clean | Tool_Error starting `NOT STARTED:`, no side effect (Property 2). |
| No rabbit for `criteria` | Tool_Error starting `NOT TESTED:`, no child process. |
| A Job is running | Tool_Error that names the running Job_Id. |
| Child exits with a code other than 0 | Tool_Error with the exit code and the last 2000 characters of the child's standard error. A Containment failure shows the command line's message unchanged. |
| Child exits 0 and the record is missing or invalid | The Job is `failed`; the Tool_Error names the record path and holds the reason of `rendercmd.load_record` (or `record.load_record`). |
| Handler raises an unhandled exception | Tool_Error that names the exception type; the traceback goes to standard error only. |
| End of file on standard input or a termination signal | Every running child is ended (D12), the Server waits at most 30 seconds, writes the Job_Id line to standard error, flushes and exits with 0. |
| `record` over 16 777 216 bytes, not UTF-8 JSON, not a valid record | Tool_Error naming the file. The size is checked with `os.stat` before the read. |
| `kiro-cli` missing for a Credit_Tool_Call that passed all checks | The child reports it. The Server relays the child's message as the Tool_Error and adds no verdict. |
| A Job's temp folder cannot be removed | One line to standard error. The result of the Job is not changed. |

Standard output never receives anything but Protocol_Lines. Logs go to standard error and name the tool, the Job_Id and the outcome, never an argument value. A path is not a credential, but a value that looks like one is never logged because no argument value is logged.

## Testing Strategy

PBT applies to this feature. The Server, the codec, the argument checker, the child command builder, the criteria filter, the summary and `task_promises` are code with clear input and output over a large input space. The power files, the hook file and the README table are fixed files and are checked with golden tests. The Driver trials need a live Kiro and are never part of the suite.

### Rules from the steering files

- Python 3.12, standard library plus `pytest` and `hypothesis==6.150.0`. The `.venv` is used; nothing is installed.
- Every `open()` and every write passes `encoding="utf-8"`. Every subprocess uses an argument list, never `shell=True`, and passes `encoding="utf-8", errors="replace"`.
- Every Hypothesis test that calls git or pytest, or starts a Server process, uses `@settings(max_examples=10, deadline=None)`. Every other Hypothesis test uses `@settings(max_examples=100, deadline=None)`.
- No test starts `kiro-cli`. The tests put a Stand_In script named `kiro-cli` (and `kiro-cli.cmd` on Windows) on a temporary `PATH`. The Stand_In writes a launch marker file and exits. A test where the real `kiro-cli` would be reached through `PATH` is a test that sets `PATH` to the temp folder only.
- Temporary git repositories are created in the system temporary directory (`tempfile.mkdtemp()`). Worktrees are created by the child under the system temporary directory, never inside the repo and never under OneDrive. A fixture asserts that the temporary path does not contain `OneDrive`.

### Test harness

`_mcp_client.py` starts a Server as `[sys.executable, "-m", "redrabbit.mcpserver"]` (or `-m guarddrill.mcpserver`) with `stdin=PIPE`, `stdout=PIPE`, `stderr=PIPE`, `shell=False`, `encoding="utf-8", errors="replace"` for text sessions and a binary pipe for the byte-level tests, and offers `send(obj)`, `send_bytes(raw)`, `read_line(timeout)` and `close()`. A background thread reads standard error into a list, so a full pipe never blocks the Server. `_mcp_standins.py` holds the `kiro-cli` Stand_In and a slow child (`python -c` script that sleeps, prints noise on both streams, and spawns a heartbeat grandchild).

### Unit and example tests

- `initialize` for each of the three versions and for an unknown one; `tools/list` of each Server; `ping`; notifications; unknown method; unknown tool; end of file with exit 0; `--list-tools`.
- One invalid-argument example for every tool and every fault kind: missing, extra, wrong type, relative path, missing folder, `out` inside the Repo, `out` an existing file, `out` a non-empty folder, `wait_seconds` 121, `-1`, `1.5`, `true`.
- The credits rule: `drill` with default gates and no flag, `plant` with `false`, and the flag as the string `"true"` each give `NOT STARTED:`; the Stand_In marker is absent; no `out` folder exists.
- `drill` on a real temporary repository with one spec and one rabbit and gates `examples` and `full`: the Job starts, `drill_status` returns `done`, the summary equals the Drill_Record of `python -m redrabbit drill` with the same inputs, and the Repo has the same branches, refs and working tree afterwards (a snapshot of `git for-each-ref`, `git status --porcelain` and a hash of the tracked files).
- `guard_drill` on a real temporary repository with one workspace hook returns the same verdicts as `python -m guarddrill drill`, with the isolation backend that the test host offers; a host with none skips the test with a reason, as the Guard Drill tests do.
- Jobs: a second start while a Job runs is refused; `wait_seconds` 0 returns `running` at once; a status call for an unknown id is a Tool_Error; end of file on standard input ends the child and its grandchild (heartbeat check); the Server answers `ping` while a Job runs.
- `require_clean` with a dirty tree (`NOT STARTED:` with the changed paths) and a clean tree; `repo_dirty` and the 12-character head in the result.
- A Containment failure of the child (a repo with the containment hooks removed) is relayed unchanged.
- Golden tests: each `plugin.json` and `mcp.json` (valid UTF-8 JSON, no BOM, the fields of Requirements 9 and 11, version equal to the `pyproject.toml` version, keyword rules, `mcp.json` lists only its own server, `autoApprove` holds only the read-only tools of its own app, no absolute path, no `${`); each `SKILL.md` (front matter `name` equals the folder name, a `description`, numbered steps, every tool named exists in the Server's tool set, the text forbids a shell, no `scripts/` folder); the hook file (valid JSON, trigger `PostTaskExec`, action type `agent`, the prompt names `task_promises`, `drill`, `drill_status`, `DID_NOT_RUN`, `RED RABBIT:`, the installed server name derived from the power files, and holds no `confirm_credits`, no `reviewer` in a gate list and no instruction to run a shell); the README fenced JSON equals the hook file; `UNVERIFIED IN A LIVE SESSION` appears next to the trigger name and the action type until `TRIALS.md` holds a `passed` line for the hook trial.
- README: the table has the three columns and the seven features, each path exists, and no two `Its one job here` cells are equal.
- Neither power folder holds a hook file or a steering file.
- Scans over the new modules and tests: no `open(` without `encoding=`, no `shell=True`, no `--trust-all-tools`, no import from `apps` in `skeleton/`, and no write path from the `PLANTER_OFF_LIMITS` tuple.

### Property-based tests

Each property of the section above is one Hypothesis test, tagged with a comment of the form **Feature: wiring, Property N: <title>**. The files are `skeleton/tests/test_mcp_properties.py` (all properties) and `apps/guarddrill/tests/test_mcpserver.py` (the Guard instances of Properties 1, 2, 8 and 14).

| Property | Test | Settings | Starts a process |
|---|---|---|---|
| 1 | arguments strategy per tool; in-process `handle` for the check phase, plus one session test that also reads standard output bytes | `max_examples=10` for the process test, `100` for the in-process test | in the process test |
| 2 | gates and `confirm_credits` strategies; Stand_In on a temporary `PATH`; in-process `handle` with a recording runner, plus the process test | `10` | yes |
| 3 | `st.binary()` plus constructed bad objects, followed by a `ping` | `10` | yes |
| 4 | ids from `st.one_of(st.text(), st.integers())`, methods from known and random names | `100` | no |
| 5 | session sequences against the process with a chatty child | `10` | yes |
| 6 | JSON response objects | `100` | no |
| 7 | `st.one_of(st.text(), st.none(), st.integers())` | `100` | no |
| 8 | relative path segments under a temporary repo | `10` | uses git |
| 9 | manifests and random diff bytes in a temporary folder | `100` | no |
| 10 | the existing Drill_Record and Guard_Record strategies | `100` | no |
| 11 | argument values with shell metacharacters | `100` | no |
| 12 | a rule-based state machine over a fake child (`hypothesis.stateful`) | `100` | no |
| 13 | generated `tasks.md` and `requirements.md` text | `100` | no |
| 14 | all Server configurations | `100` | no |

The in-process tests call `Server.handle` and the tool handlers with an injected runner that records any start request. This keeps the 100-example tests free of processes while the 10-example tests prove the same rules through a real Server process and its real standard output.

### Why no property test for the rest

The `plugin.json`, `mcp.json`, `SKILL.md`, hook file and README table are fixed configuration, so they are checked by golden tests (schema-style checks on a fixed file). The Driver trials need a live Kiro and are procedures, not code. The Job end-of-file behaviour and the Driver-visible timing are process behaviour with a few fixed cases, so they are example tests.

## Open limitations

- The trigger name `PostTaskExec`, the `agent` action on that trigger and the presence of a task id in the event are unverified until trial T6 (D9). The hook may need a rewrite if the trial shows a different payload.
- With `require_clean` as written, a task whose edits (including the `tasks.md` checkbox) are uncommitted gives `DID_NOT_RUN` (D10). A requirement change that ignores the spec folder's own `tasks.md` would remove this, and is outside this spec.
- `taskkill /T` ends a process tree by process parent links; a child that detached from its parent before the kill would survive. The drill's own `run_contained` keeps its children in its tree, and the heartbeat test checks the case that matters.
- The `plant` tool's argument names (`per_promise`, `promise`, `controls`) follow the planter requirements; if the planter lane renames a flag, the late task of Requirement 5.13 is the only place that changes.
- The `wait_seconds` default of 20 is a guess until T4.
