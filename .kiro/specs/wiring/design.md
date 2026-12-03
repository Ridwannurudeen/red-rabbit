# Design Document

## Overview

This design makes Kiro use Red Rabbit the Kiro way. An agent runs a drill through one MCP tool and no shell. Each application ships as a Kiro power whose MCP server is Red Rabbit's own. One workspace hook drills the promises of a finished spec task. The root README then states the one job of each Kiro feature with the file that proves it.

The design adds no gate, no rabbit logic and no containment code. Every drill still runs through the existing commands `python -m redrabbit drill` and `python -m guarddrill drill`, started as a contained child process of the server. Containment, the live list, the hardened gate environment and the headcount therefore apply exactly as they do on the command line (Requirement 4.6, 4.7).

New pieces:

- A stdio MCP server framework, `skeleton/redrabbit/mcpserver/` (standard library only, no MCP SDK), with the Line tool set and a client-side install probe (`probe.py`).
- A second server, `apps/guarddrill/guarddrill/mcpserver.py`, that builds on the framework and serves the Guard tool set.
- Two powers: `apps/line/power/` and `apps/guarddrill/power/`.
- One hook file for users to copy: `apps/line/docs/post-task-drill.json`.
- One added section and two changed lines in the root `README.md`, and one added section in `apps/guarddrill/README.md`.
- Offline tests, and the Driver trials with a record file in each power folder.

### Research summary

Sources were fetched on 18 Nov and are quoted from the requirements Background. Nothing in this section is new research; each item is a constraint that shapes a decision.

| Finding | Source | Effect on the design |
|---|---|---|
| A power is a directory with `plugin.json` and the optional `skills/` and `mcp.json`. `keywords` wake the power. A skill is `skills/<name>/SKILL.md` with `name` and `description`. Kiro renames each server of `mcp.json` on install (`power-<power>-<server>`). Hooks and steering exist only in the older POWER.md format. | https://kiro.dev/docs/powers and https://kiro.dev/docs/powers/create | The powers hold no hook and no steering file. The hook is a separate file that the user copies. The hook prompt names the installed server name (D8). |
| GitHub-URL install is documented for the IDE only. CLI V3 installs by catalog name or local path. | same | The README says so. The CLI path is tried by local path only (Requirement 15.12). |
| `Post Task Execution` is a supported trigger in the IDE and CLI V3 and "triggers after a spec task completes execution". The page gives no payload for the task triggers. The schema in the IDE lists `PostTaskExec` and the action types `command` and `agent`. | https://kiro.dev/docs/hooks/types/ | The hook uses `PostTaskExec` and `agent`, both marked `UNVERIFIED IN A LIVE SESSION` until the Driver trial records a firing (D9). The mechanism that gives the hook the Task_Id is unknown, so the hook is blocked until trial T10 proves it (D10). |
| MCP docs name `timeout` and `timeoutMs` as the connection timeout. No tool-call timeout is named. | https://kiro.dev/docs/mcp/configuration/ | A drill is never one long blocking call by default. The server starts a Job and the agent polls (D2). `wait_seconds` is a named constant that the Driver trial can change. |
| V3 names an MCP tool `mcp_<server>_<tool>` in hook and permission events and `@<server>/<tool>` in a headless trust list. Confirmed live for server `rr`, tool `rr_ping` (`hookreplay.CONFIRMED_MCP_IDS`). | live trial on kiro-cli 3.5.0 | The trust-list trial reuses this pair (Requirement 15.2). |
| `drillcmd.execute` prints the text map and a summary line to standard output. | `skeleton/redrabbit/drillcmd.py` | The server cannot call `execute` in its own process, because those lines would reach the protocol channel. It runs the drill as a child process with captured output (D3). |
| The drill reads the spec and plants every rabbit at `HEAD`. The finished-task mark changes one checkbox line of `tasks.md`, and `PostTaskExec` fires after that mark. | `drillcmd.prepare`, `inputs.resolve_repo`, requirements Background | A task whose changes are not committed is not in the drilled code. Implementation changes must be committed before the mark, and `require_clean` tolerates only the one checkbox line (D10). |

## Architecture

```mermaid
flowchart LR
    subgraph Kiro
        A[Agent] -->|tools/call| M[MCP client]
        H[PostTaskExec hook] -->|agent prompt| A
    end
    M <-->|stdio JSON-RPC| LS[Line_Server<br/>redrabbit-mcp]
    M <-->|stdio JSON-RPC| GS[Guard_Server<br/>guarddrill-mcp]
    P[probe.py<br/>Handshake_Probe client] -.->|initialize, initialized, tools/list| LS
    P -.-> GS
    subgraph skeleton/redrabbit/mcpserver
        FW[framework<br/>loop, envelope, lifecycle, dispatch]
        CK[argcheck<br/>paths]
        JB[jobs<br/>JobTable, child process, tree kill]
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

1. The Server reads a Request_Line, parses it, and runs the envelope checks and the lifecycle gate of D13. `initialize`, `ping`, `tools/list` and every fault are answered on the reader thread.
2. A `tools/call` that passed D13 is handed to a worker thread, so the read loop keeps answering `ping` and status calls (Requirement 7.9). A tool that starts a Job first takes a call ticket from the Job_Table (D14), which fails at once with `NOT STARTED: server stopping` when shutdown has begun.
3. The worker runs the fixed check order of "Argument checking". A passed call registers a Job in the Job_Table in one critical section that also checks that no Job is running (Requirement 7.13). Only then does the table start the child process, with an argument list and `shell=False`, in a second critical section that re-checks the Shutdown_State (Requirement 7.16). The worker then waits for the Job for at most Wait_Seconds.
4. If the child ends in time, the Server answers with the summary read from the stored record. If not, it answers `running` with the Job_Id, the Out_Path and the Record_Path, and the agent calls the status tool.
5. A reader thread drains the child's standard output and standard error into bounded buffers, so a chatty child can never block on a full pipe or write to the protocol channel. A watcher thread waits for the child, builds the final result completely, and publishes it under the lock before the state changes (D14).

### Module layout

```
skeleton/redrabbit/mcpserver/            # NEW package. Never imports from apps/.
  __init__.py       # docstring only
  __main__.py       # Line_Server entry: main() -> int; also the console script target. Takes no arguments.
  consts.py         # PROTOCOL_VERSIONS, DEFAULT_WAIT_SECONDS = 20, MAX_WAIT_SECONDS = 120, limits
  protocol.py       # encode_line / decode_line, error codes, bounded line reader (pure + stdin reader)
  framework.py      # ToolSpec, Server (loop, envelope, lifecycle, dispatch, stdout binding, shutdown)
  argcheck.py       # check_arguments(spec, arguments) -> checked dict | ToolFault; path helpers
  jobs.py           # JobTable, Job, JobInfo, JobResult, ChildRun (Popen, drain threads, tree kill)
  childcmd.py       # drill_argv(...), guard_argv(...), plant_argv(...) (pure)
  summary.py        # drill_summary(record) -> dict, guard_summary(record) -> dict (pure)
  critfilter.py     # filter_rabbits(folder, ids, dest) -> list[str] (the Criterion_Ids that matched)
  taskpromises.py   # find_task, split_requirements (pure)
  allowance.py      # checkbox_transition_only, metadata_allowance (D10)
  linetools.py      # drill, drill_status, task_promises, map; build_line_server()
  plantool.py       # plant tool; added by one late task only (Requirement 5.13)
  probe.py          # Handshake_Probe client: python -m redrabbit.mcpserver.probe <command> (D15)
  README.md         # NEW file: the wiring documentation of the Line_Server
apps/guarddrill/guarddrill/
  mcpserver.py      # NEW module: guard_drill, guard_drill_status, guard_map; main()
apps/line/
  power/            # NEW: plugin.json  mcp.json  README.md  TRIALS.md  skills/drill/SKILL.md  skills/map/SKILL.md
  docs/post-task-drill.json   # NEW: the hook file users copy
  docs/README.md              # NEW: one paragraph that names the hook file
apps/guarddrill/
  power/            # NEW: plugin.json  mcp.json  README.md  TRIALS.md  skills/drill-guards/SKILL.md
skeleton/tests/
  test_mcp_protocol.py  test_mcp_envelope.py  test_mcp_argcheck.py  test_mcp_jobs.py  test_mcp_shutdown.py
  test_mcp_allowance.py  test_mcp_linetools.py  test_mcp_session.py  test_mcp_credits.py  test_mcp_probe.py
  test_mcp_powers.py  test_mcp_hookfile.py  test_mcp_readme.py  test_mcp_scans.py  test_mcp_properties.py
  _mcp_client.py  _mcp_standins.py  _mcp_standin_server.py
apps/guarddrill/tests/test_mcpserver.py
```

Edited files outside the new modules:

| File | Edit | Why |
|---|---|---|
| `skeleton/pyproject.toml` | Add `redrabbit-mcp = "redrabbit.mcpserver.__main__:main"` under `[project.scripts]`. | Requirement 8.5. The existing `packages.find` pattern `redrabbit*` already includes the new package. |
| `apps/guarddrill/pyproject.toml` | Add a `[build-system]` (setuptools), `[tool.setuptools.packages.find]` with `include = ["guarddrill*"]`, `dependencies = ["redrabbit"]` and `[project.scripts] guarddrill-mcp = "guarddrill.mcpserver:main"`. | Requirement 8.5. Today the file has no build system, so `pip install` cannot install it. |
| `README.md` (root) | One new section, the Kiro_Feature_Table, plus the Status lines of Requirement 13.6. | Requirement 13. |
| `apps/guarddrill/README.md` | One sentence that names the server and the power, and the section `Reference: the Line post-task hook (copy)` (D9). | Requirements 8.10, 12.12. |

`skeleton/README.md` and `apps/line/README.md` are not edited by this spec, because the `planter` spec edits them (Requirement 8.10). The Line_Server documentation is the new file `skeleton/redrabbit/mcpserver/README.md`, the Line_Power README and the root README.

Dependencies flow upward only: `mcpserver/` imports from the rest of `redrabbit`; `guarddrill/mcpserver.py` imports from `redrabbit.mcpserver` and `guarddrill`; nothing in `skeleton/` imports `guarddrill` or anything under `apps/`. `probe.py` imports only the standard library.

### Off-limits files (planter lane)

The `planter` spec is built at the same time in another lane. This spec edits, creates, renames and deletes none of these files. It imports from them and calls the `python -m redrabbit` command line only. The list is taken from the planter design ("Engine edits" and the module tree) and from the Background of the requirements. It is the Off_Limits_Tuple.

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
| `skeleton/README.md` | edited (the planter documents `plant` there) |
| `apps/line/README.md` | names `plant` |
| `apps/line/acceptance-planter-sample-b/` | created by the Driver's run |
| `apps/line/tests/test_check_acceptance.py` | created |

Consequences for this design:

- The README of the Line_Power lives in `apps/line/power/README.md`, a new file, so `apps/line/README.md` stays untouched. The hook file lives in the new folder `apps/line/docs/`. The Line_Server documentation lives in `skeleton/redrabbit/mcpserver/README.md`, so `skeleton/README.md` stays untouched.
- The test of Requirement 14.19 holds this list as a literal tuple, `PLANTER_OFF_LIMITS` (file paths, folder prefixes ending in `/`, and `fnmatch` patterns for the `test_plant_*.py` and `_plant_*.py` entries), and runs a **static planning check**: it reads every path that the tasks of this spec declare as created or edited (the declaration lines of `.kiro/specs/wiring/tasks.md`, in the format the tasks document fixes and the test pins) and every path in the "Edited files" table above, and fails, naming the path, when one equals a tuple file, lies under a tuple folder or matches a tuple pattern. There is no `git diff` call. A source-text scan of new modules cannot detect an edit to an existing file, so the check is honestly limited: it detects a wrong declaration in the plan, not an actual edit.
- The actual-edit check is the Driver-run baseline comparison, trial T12: `git diff --name-only <merge-base>..HEAD` on the wiring lane, compared with the tuple. It sees only the commits of the wiring lane and does not detect an edit that the `planter` lane makes (Requirement 15.16).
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

The trial needs a call that stays open for a chosen number of seconds. The Servers have no option for that (D15: no start mode but the protocol loop). The trial instead uses the test helper `skeleton/tests/_mcp_standin_server.py`, a Server built from the framework with one extra tool `hold(seconds)`, which the Driver registers in the `.kiro/settings/mcp.json` of the sample project for the trial only.

### D3. The drill is a child process (Requirement 4.6)

`drillcmd.execute` writes the text map and a summary line to standard output. An in-process call would put those lines on the protocol channel. The server instead starts `[sys.executable, "-m", "redrabbit", "drill", ...]` with `stdin=DEVNULL`, `stdout=PIPE`, `stderr=PIPE`, `encoding="utf-8"`, `errors="replace"`, `shell=False`. This also keeps every Containment check in force without the server calling `containment.verify` itself, and keeps a crashing drill from taking the server down.

The server never builds the result from the child's text. It reads the record file the child wrote (`rendercmd.load_record`) and builds the summary from it with `mapview.build_map_view` (Requirement 5.5).

### D4. Console scripts, install check and how Kiro finds the server (Requirement 8.5 to 8.8)

`mcp.json` holds `command` equal to one executable name and no `args`. A name is the same on Windows and Linux and needs no shell. The scripts are `redrabbit-mcp` and `guarddrill-mcp`. Neither script has a mode that writes anything but Protocol_Lines to standard output: `main()` takes no arguments, and any argument makes it write one usage line to standard error and exit with code 2 before it binds the protocol channel (Requirement 2.11). There is no `--list-tools`.

README recommendation (Open Design Question 3):

- **Windows 11:** `pipx install` is not part of the standard library toolchain, so the README gives the plain route first: `python -m pip install --user <path>\skeleton` then `<path>\apps\guarddrill`. The user Scripts folder is on the `PATH` that the IDE inherits only after a restart, so the README says so and gives the fallback.
- **Linux:** the same commands; `~/.local/bin` is normally on the `PATH`.
- **Check (Handshake_Probe):** `python -m redrabbit.mcpserver.probe redrabbit-mcp` and `python -m redrabbit.mcpserver.probe guarddrill-mcp`. The probe is a JSON-RPC client (D15) that sends `initialize`, then `notifications/initialized`, then `tools/list`, and prints the tool names. It exits non-zero on any failure. `redrabbit` is a dependency of `guarddrill`, so the same module probes both scripts.
- **Fallback on both:** replace `command` by the absolute path of the console script (`where.exe redrabbit-mcp` or `command -v redrabbit-mcp` prints it), and probe that path the same way.

The Driver trials of Requirements 15.5 and 15.17 record which route worked, and the README is updated with the result. The design does not install anything itself (tech rule: never install or upgrade packages).

### D5. Tool names, descriptions and the credits rule (Requirement 4)

A Credit_Tool_Call is a call that would start `kiro-cli`: `drill` with `reviewer` among its gates (the default gate list includes it, so a bare `drill` call is one) and `plant`. A Credit_Tool_Call needs `confirm_credits` to be the JSON boolean `true`. The string `"true"`, `1` and a missing flag all give `NOT STARTED:`. The check sits after the type checks and before any file system check, so a refused call touches nothing (no folder, no child, no worktree).

The decision "does this `drill` call spend credits" is not made in `linetools.py`. `_drill_is_credit` calls the Engine's Credit_Predicate `inputs.gates_spend_credits` (`slice` design, Requirement 17.1) on the `gates` argument, or on `DEFAULT_GATES` when `gates` is absent, so the command line and the tool share one rule and one test of it. The command line now refuses a credit gate without `--confirm-credits`, so the child of a confirmed credit call gets that flag: `_start_drill` passes `confirm_credits=v.get("confirm_credits") is True` to `drill_argv`, and the child is started with `--confirm-credits` exactly when the call carried the true Confirm_Flag (Requirement 4.17). Check 6 has already refused every credit call without it, so the child never sees the flag unconfirmed.

There is no `kiro_cli`, `command`, `env` or `shell` property in any schema. `childcmd.py` never passes `--kiro-cli`, so the child uses its own default, the literal `kiro-cli` (Requirement 3.13). `additionalProperties: false` rejects any such argument by name.

### D6. `plant` is conditional (Requirement 5.1, 5.13, Open Design Question 4)

At start the Line_Server calls `importlib.util.find_spec("redrabbit.planter")`. If it is found, the tool `plant` is registered. If not, it is not listed. `find_spec` imports no planter code, so the server never depends on the planter's internals. The tool only starts `[sys.executable, "-m", "redrabbit", "plant", ...]`, whose flags are read from the planter's published command line (`planter/cli.py`) at build time of the late task.

The build reads the state of the `planter` branch when it starts. If the module is absent, the group that builds the Line tools registers four tools and one late task adds `plantool.py` plus the `plant` lines of the Line_Power skills. That task touches only new modules and skill files (Requirement 5.13). The tool list is data (a registry in `linetools.build_line_server`), so adding `plant` is one registry line.

### D7. Selecting criteria for a drill (Requirement 5.3, Open Design Question 2)

`critfilter.filter_rabbits(folder, ids, dest)` reads `rabbits.json` as `{"rabbits": [...]}`, keeps entries whose `criterion` is in `ids`, writes `rabbits.json` into a new folder `<system temp>/red-rabbit-mcp-<32 hex>/rabbits` with the three keys of each kept entry unchanged, and copies each kept `*.diff` byte for byte (`shutil.copyfile`). If `planter-record.json` exists in the source folder it is copied unchanged, so the drill's own handling of it applies. `manifest.load_rabbits` reads the folder with no change: it sees a manifest and exactly the diffs the manifest names.

The folder is removed by the Job when the child ends (in a `finally`), and by the shutdown path for a Job that was ended. A folder is never created before all argument checks passed.

### D8. Server naming and the hook (Requirement 12.4, Open Design Question 5)

Kiro renames the server on install. The installed name is `power-<plugin name>-<server key>`, so `power-red-rabbit-line-red-rabbit` for the Line_Power and `power-red-rabbit-guard-drill-red-rabbit-guard` for the Guard_Power. The README and the hook prompt both name it. A test derives the name from `plugin.json` and `mcp.json` and asserts that the README and the hook prompt contain it, so the three files cannot drift. The Driver trial (T3) records the name that Kiro really used, and if it differs, the test constant and the three files change together in one commit.

### D9. The hook is a user-copied file, with unverified markers (Requirement 12)

Powers hold no hook (the docs list hooks only in the older POWER.md format). The hook is one JSON file the user copies into `.kiro/hooks/`. The trigger name `PostTaskExec` and the action type `agent` come from two in-session sources that give no payload. The README therefore carries the marker `UNVERIFIED IN A LIVE SESSION` next to both until the Driver trial records a firing, and then replaces it by the surface (CLI V3 or IDE), the Kiro version and the date. A golden test fails when a README line holds the marker and `TRIALS.md` holds a `passed` line for the hook trial, so a stale marker is caught.

Guard Drill owns no hook and the Guard_Power folder holds no hook file (Requirement 12.12). A Guard user still needs to find the Line hook, so `apps/guarddrill/README.md` and `apps/guarddrill/power/README.md` each hold a section titled `Reference: the Line post-task hook (copy)`. The section holds the identical JSON of `apps/line/docs/post-task-drill.json` in a fenced block, and says that the hook needs the Line_Power and the Line_Server installed and applies only to the acceptance criteria of a Line spec task. A golden test compares the fenced JSON of each of the three READMEs (Line power, Guard power, `apps/guarddrill/README.md`) with the hook file after parsing both as JSON (so a line ending difference cannot fail it), and a second test asserts that the Guard_Power folder holds no `*.json` hook file.

### D10. The post-task hook: blocked on the Task_Id, and one narrow clean-tree allowance (Requirements 4.10 to 4.15, 12.3, 12.13, 12.14, 15.14, 15.15)

This decision supersedes the earlier D10, which accepted that a finished task always gave `DID_NOT_RUN`. Three facts shape the new one:

1. `PostTaskExec` fires after the task is marked complete. The mark changes one checkbox line of `tasks.md`. Nothing can be committed "after completion" in time, so the implementation changes of the task must be committed **before** the mark. The README and the `drill` skill say this and never tell the user to commit after completion (Requirements 4.15, 12.14).
2. The drill plants rabbits at `HEAD`, so the drilled code is the committed code. The allowance below changes the code under drill in no way.
3. The docs give no payload for the task triggers, so how the hook agent learns which task finished is unknown.

**Task_Id (blocking).** The hook prompt does not name a payload field. It names the Task_Id source only through the placeholder `TASK_ID_SOURCE: UNPROVEN`, which the Driver trial T10 replaces by the proven mechanism (the field or value, its name and its form). The prompt tells the agent: if the Task_Id is not available from that source, reply exactly `RED RABBIT: DID_NOT_RUN: task identifier unavailable` and stop; never infer a task from `tasks.md`, the checkbox states, git or the conversation. While T10 has not passed, the Line_Power README states `BLOCKED: task identifier unproven, UNVERIFIED IN A LIVE SESSION` next to the hook and does not present the hook as working (Requirement 12.13). A golden test fails when `TRIALS.md` has no `passed` T10 line and the README lacks the `BLOCKED:` text or the hook prompt lacks the placeholder, and fails in the other direction too (a `passed` T10 and a leftover placeholder).

**`require_clean` and the Metadata_Only_Allowance.** `require_clean` stays HEAD-based: the call is refused with `NOT STARTED:` when `git status --porcelain` lists any change. There is exactly one exception, the Metadata_Only_Allowance, and it applies only when `require_clean` is true and the `drill` argument `task` is given.

Check (`allowance.metadata_allowance`, pseudocode):

```
def metadata_allowance(repo, spec_folder, task_id) -> Allowance | None:
    entries = git status --porcelain=v1 -z --untracked-files=all    # argument list, read-only
    if len(entries) != 1:                       return None          # any other dirty path: no allowance
    xy, path = entries[0]
    if xy != " M" or path != posix(spec_folder) + "/tasks.md":  return None
        # unstaged modification of the one tracked file only; staged, renamed, deleted,
        # untracked and merge states all fail here
    head = git show HEAD:<path>   (bytes);  work = read_bytes(repo / path)
    return Allowance(path, task_id) if checkbox_transition_only(head, work, task_id) else None

def checkbox_transition_only(head: bytes, work: bytes, task_id: str) -> bool:
    try: h = head.decode("utf-8").split("\n");  w = work.decode("utf-8").split("\n")
    except UnicodeDecodeError: return False
    if len(h) != len(w): return False                       # a line added or removed
    diff = [i for i in range(len(h)) if h[i] != w[i]]
    if len(diff) != 1: return False                         # exactly one differing line
    i = diff[0]
    block = find_task(h, task_id)                           # the same finder as task_promises
    if block is None or block.line_index != i: return False # it must be the task's own checkbox line
    m = fullmatch(r"(\s*[-*+]\s+\[)([ -])(\].*)", h[i])     # was [ ] or [-]
    return m is not None and w[i] == m[1] + "x" + m[3]      # now [x], every other byte equal
```

Splitting on `"\n"` only keeps any `\r` inside the line, so a line ending change counts as a differing line and is refused. When the result is not `None`, the call proceeds and the answer holds `metadata_only_allowance: {"path": "<spec folder>/tasks.md", "task": "<task id>"}`. In every other case the field is `null`. Every other dirty path, every other change in `tasks.md` (another line, another task, another checkbox state, a second changed line), an untracked or deleted file, and a missing `task` give no allowance and the `NOT STARTED:` Tool_Error that lists up to 20 changed paths (Requirement 4.13). The agent then reports `RED RABBIT: DID_NOT_RUN: <reason>` with those paths.

Two refusals err on the safe side and are recorded in the README: a repository whose `tasks.md` is converted between LF and CRLF by git (the whole file differs, so the allowance is refused), and a `tasks.md` whose checkbox change has been staged.

**Always in the result.** Every `drill` answer names the first 12 characters of `HEAD` and `repo_dirty` (true when `git status --porcelain` lists any change, the allowance included), so a reader of any drill knows which code was covered (Requirement 4.11). Every answer that holds a `job_id` holds `metadata_only_allowance` (Requirement 4.14).

### D11. Where `tasks.md` is read from (Requirement 5.8, Open Design Question 6)

`task_promises` reads `tasks.md` and `requirements.md` from the working tree, because the task status changes there. It lists `matched` and `unmatched` and also returns `requirements_source: "working tree"`. When the working tree and `HEAD` hold different criteria, the later `drill` call checks the ids against `HEAD` (Requirement 3.10) and refuses an id that `HEAD` lacks, with the list of ids that exist. The hook reports that as `DID_NOT_RUN`. The mismatch is therefore visible and never silent. The Metadata_Only_Allowance (D10) uses the same `find_task` finder, on the `HEAD` text, so both tools find the same task line.

### D12. Shutdown and ending a Job's children (Requirements 1.12, 7.7, 7.8, 7.15, 7.16, Open Design Question 7)

This decision is rewritten around the Shutdown_State of the Job_Table (D14). The order of steps matters, because a watcher thread blocks until its child exits: joining watchers before the children are terminated would hang.

Shutdown has two entry paths that call the same function, `JobTable.stop_all()`, which runs its steps once (a second caller waits for the first to finish):

| Trigger | How it enters `stop_all` |
|---|---|
| End of file on standard input (all platforms) | The read loop ends, and `Server.serve` calls `stop_all()` in its `finally`. |
| SIGTERM or SIGINT (Linux) | A handler raises an exception that derives from `BaseException` (`ShutdownRequested`) in the main thread. A blocked pipe read is interrupted by the handler, the exception leaves the read loop, and the same `finally` runs `stop_all()`. |
| Ctrl+C, Ctrl+Break, console close (Windows) | `signal.signal` handles SIGINT and SIGBREAK the same way as on Linux. A console control handler installed with `ctypes.windll.kernel32.SetConsoleCtrlHandler` handles the close event on its own thread (a blocked pipe read cannot be interrupted there): it calls `stop_all()`, flushes standard output and ends the process with `os._exit(0)`. |

Steps of `stop_all(grace=30)`:

1. **Set the Shutdown_State** under the Job_Table lock (`begin_shutdown`), and notify the condition variable. From then on no new call ticket is issued, no registration succeeds, and no child can start (Requirement 7.15).
2. **Join the workers that have not launched a child.** A worker holds a call ticket from the time the reader thread accepted its `tools/call` until it launches a child or aborts. `stop_all` waits on the condition variable until the count of open tickets is 0, for at most 30 seconds. A queued worker, a worker that is validating arguments, and a worker between registration and launch each end without a child: the launch step re-checks the Shutdown_State in its critical section, marks a registered Job that has no child as `failed` with reason `interrupted`, and answers `NOT STARTED: server stopping`. Workers that already launched a child (they are only waiting on the Job) are not joined here.
3. **Terminate every registered process tree.** Under the lock, the table sets `interrupt_requested` on each `running` Job and takes a snapshot of the registered children. Outside the lock it ends each tree. Because step 1 closed the launch step, the snapshot is complete.
4. **Wait for the children and join the watchers**, each wait bounded by 30 seconds. A watcher whose Job has `interrupt_requested` publishes `failed` with reason `interrupted` and never a drill result (Requirement 7.8).
5. **Write one line to standard error per ended Job** that names the Job_Id and says that leftover worktrees are named by the live list of the Repo. Flush standard output. `serve` returns 0 only after step 4 has finished.

| Platform | Start | End |
|---|---|---|
| Windows | `creationflags=CREATE_NEW_PROCESS_GROUP` | `taskkill /PID <pid> /T /F` as an argument list, then `Popen.wait(30)` |
| Linux | `start_new_session=True` | `os.killpg(pgid, SIGTERM)`, wait up to 5 seconds, then `SIGKILL`, then `Popen.wait(30)` |

The children run in their own process group or session, so a terminal Ctrl+C does not reach them. The handler therefore has to end them itself, which is what the steps above do. A Windows job object would need `ctypes` and give a stronger guarantee, but `taskkill /T` is standard on every Windows 11 and is enough because the drill's own `run_contained` already ends its process trees. The tests check that no child survives with a heartbeat: the stand-in child spawns a grandchild that touches a marker file every 0.2 seconds, and after the server stops, the file's mtime stops moving within a bounded time.

A hard kill of the Server itself (`SIGKILL`, `TerminateProcess`) runs none of this. That case is listed under "Open limitations".

### D13. Envelope, id and lifecycle rules (Requirements 1.2 to 1.10, 1.13 to 1.19)

The framework checks the JSON-RPC envelope and a per-process lifecycle before it dispatches anything. A message that fails a check dispatches nothing: no tool runs, no Job is registered, no file is written, no child process (and so no `kiro-cli`) starts.

**Request_Id.** A Request_Id is a JSON string or a JSON integer. `null`, a boolean, a floating-point number (1.0 included), an object and an array are not. The check is `type(v) is str or (type(v) is int)` so that `True` (a subclass of `int` in Python) is refused.

**Exact validation order** (`Server.handle`, applied to the decoded line; the first matching rule decides):

| Step | Condition | Answer |
|---|---|---|
| 1 | The value is not a JSON object (an array, a scalar) | -32600, `id` null |
| 2 | `jsonrpc` is absent or is not the string `"2.0"` | -32600, `id` = the message's `id` if it is a Request_Id, else null |
| 3 | `method` is absent or not a string | -32600, `id` as in step 2 |
| 4 | An `id` member is present and is not a Request_Id | -32600, `id` null |
| 5 | No `id` member (a notification) and `method` starts with `notifications/` | handled as a notification (below); **never a response** |
| 6 | No `id` member and `method` does not start with `notifications/` (this includes `tools/call`, `initialize`, `tools/list`, `ping` and an unknown method) | exactly one -32600 with `id` null, no dispatch |
| 7 | `params` is present and is not an object | -32602 with the message's `id` |
| 8 | Lifecycle gate and dispatch (below) | as the table says |

Steps 1 to 4 and 6 also cover the case where the line was valid JSON: an unreadable line (not JSON, not UTF-8, over the limit) never reaches `handle`, because `protocol.decode_line` answers it with -32700 or -32600 and `id` null (Requirement 2.1 to 2.4).

**Lifecycle.** Each Server process holds one `Lifecycle` value, starting at `new`. It is read and written only on the reader thread, so it needs no lock.

```mermaid
stateDiagram-v2
    [*] --> new
    new --> initialized_pending: valid initialize answered (state set after the response is written)
    initialized_pending --> ready: notifications/initialized
    note right of initialized_pending: the value is written initialized-pending
```

| Method (with a valid Request_Id) | `new` | `initialized-pending` | `ready` |
|---|---|---|---|
| `ping` | `{}` | `{}` | `{}` |
| `initialize` | validate params (below); on success answer and move to `initialized-pending` | -32600 `server is already initialized`, state unchanged | same as pending |
| `tools/list` | -32002 `server not initialized` | -32002 | tool list |
| `tools/call` | -32002, nothing checked or run | -32002 | dispatch (below) |
| any other method | -32601 | -32601 | -32601 |

| Notification | `new` | `initialized-pending` | `ready` |
|---|---|---|---|
| `notifications/initialized` | ignored | state becomes `ready` | ignored |
| `notifications/cancelled` and any other `notifications/*` | ignored | ignored | ignored |

`initialize` parameter checks (Requirement 1.16), run after the state check, in this order: `params` absent or not an object, `protocolVersion` not a string, `capabilities` not an object, `clientInfo` not an object with a string `name` and a string `version`. The first fault gives -32602 whose message names the member. The state stays `new` and a later valid `initialize` is accepted. The version is then negotiated (Requirement 1.3). `initialize` returns an `Outcome` whose `after_write` callback sets the state to `initialized-pending`; the loop calls it only after the response line has been written (Requirement 1.2).

`tools/call` after the gate: `params.name` must be a string (else -32602), the name must be in the tool set (else -32602 that names the tool), and then the call goes to a worker. A missing or non-object `arguments` is a Tool_Error from the argument checker (Requirement 3.1), not a Protocol_Error.

### D14. The Job_Table contract: one lock, atomic registration, immutable results, no eviction (Requirements 7.1 to 7.6, 7.11 to 7.16, 4.14)

**One lock and one condition variable.** `JobTable` owns one `threading.Condition` that wraps one `threading.Lock`. Every start, wait, completion, status, retention and shutdown operation takes that lock. No other lock protects Job state.

**Types.**

```python
@dataclass(frozen=True)
class JobInfo:                      # fixed at registration, never changes
    job_id: str                     # uuid4().hex
    kind: str                       # "drill" | "guard_drill" | "plant"
    out: str                        # Out_Path (absolute)
    record_path: str | None         # Record_Path; None for "plant"
    repo_head: str | None           # first 12 characters of HEAD, for drill
    repo_dirty: bool | None
    allowance: tuple[str, str] | None   # (path, task id) or None -> metadata_only_allowance

@dataclass(frozen=True)
class JobResult:                    # the immutable final result
    state: str                      # "done" | "failed"
    text: str                       # the complete answer, already rendered as JSON text
    is_error: bool
    reason: str | None = None       # e.g. "interrupted"

class Job:                          # fields below are read and written only under the table lock
    info: JobInfo
    state: JobState                 # running | done | failed
    result: JobResult | None        # None while running
    child: ChildRun | None
    interrupt_requested: bool
    watcher: threading.Thread | None
```

The result is a frozen dataclass of immutable values (`str`, `bool`), so a status reader cannot see a half-built mapping.

**Operations.**

```python
class JobTable:
    def issue_ticket(self) -> Ticket: ...      # reader thread, at dispatch; ToolFault "NOT STARTED: server stopping" after shutdown began
    def register(self, info: JobInfo) -> Job: ...
        # ONE critical section: shutdown? -> ToolFault; any Job running? -> ToolFault naming its job_id;
        # else add Job(state=running, child=None) to the table. Nothing is launched here.
    def launch(self, job, argv, finish, ticket) -> None: ...
        # ONE critical section: if shutdown began -> job.state=failed(interrupted), ToolFault NOT STARTED: server stopping;
        # else child = runner(argv) (Popen) and start the watcher; ticket.release().
        # If Popen raises OSError -> job failed through the same lock, ToolFault with the reason.
    def wait(self, job_id: str, seconds: int) -> Job: ...    # Condition.wait_for; unknown id -> ToolFault
    def snapshot(self, job_id: str) -> tuple[JobInfo, JobState, JobResult | None]: ...
    def stop_all(self, grace: int = 30) -> list[str]: ...    # D12
```

The worker order is: check arguments (no side effect), `register` (atomic running-check plus registration), `launch` (re-check of shutdown plus Popen), `wait`. Registration comes **before** the child starts and the child starts only after registration (Requirement 7.13). The check and the registration are one critical section, so four workers racing from four threads register exactly one Job; the other three get the `NOT STARTED`-free Tool_Error that names the running Job_Id (Requirement 7.5) and start no child.

**Publishing a result.** The watcher waits for the child, then builds the complete `JobResult` outside the lock (it reads the record file, which may take time). It then takes the lock once and, in that one critical section, assigns `job.result` and then `job.state`, and calls `notify_all()`. A status reader takes the same lock, so it sees either `running` with `result is None` or the complete result, never a partial one (Requirement 7.14). A launch failure follows the same path: the registered Job moves to `failed` through the same lock.

**Retention.** Every finished Job stays in the table for the life of the Server process. There is no eviction and no `keep_finished` setting. A finished Job holds one small `JobResult`, a drill takes minutes, and one Job runs at a time, so the table stays small. A repeated status call for a finished Job returns the stored `JobResult.text` unchanged (Requirement 7.6). A `job_id` that is not in the table is a Tool_Error that names the id and says that this Server process never started it (Requirement 7.4).

**Fields of every answer that holds a `job_id`** (running, `done`, `failed`; start tool and status tool alike, Requirements 7.11, 4.14): `job_id`, `state`, `out` (the Out_Path), `record` (the Record_Path, `null` for `plant`), `record_written` (a boolean: `true` when the record file exists), `metadata_only_allowance` (the object `{"path", "task"}` or `null`), and for `drill` also `repo_head` and `repo_dirty`. For a running Job the answer is built at call time from the immutable `JobInfo` and a file-exists probe, so an agent can find the output of a Job that is still running. For a finished Job the whole answer is built once, by the watcher, and stored.

**Test hooks.** `JobTable` takes a `runner` (the Popen wrapper) and optional `before_register` and `before_launch` callables, so tests inject a fake child and block a worker inside validation or inside launch without a real process.

### D15. The install check is a client probe, not a server mode (Requirements 2.11, 8.7, 11.6, 14.26, 15.17)

A server mode that prints tool names would write something other than Protocol_Lines to standard output, which Requirement 2.11 forbids. The install check is therefore a small client: `skeleton/redrabbit/mcpserver/probe.py`, run as `python -m redrabbit.mcpserver.probe <command> [args...]`. It is a client, not a server, so it may write a human summary to standard output.

```python
@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    protocol_version: str | None
    server_name: str | None
    server_version: str | None
    tool_names: tuple[str, ...]
    problems: tuple[str, ...]          # empty when ok

def run_probe(argv: Sequence[str], timeout: float = 15.0) -> ProbeResult: ...
def main(argv: Sequence[str] | None = None) -> int: ...      # 0 pass, 1 probe failed, 2 usage
```

`run_probe` resolves `argv[0]` with `shutil.which` (so a Windows `.exe` or `.cmd` on `PATH` is found, and an absolute path works), starts the command with an argument list, `shell=False`, `stdin=PIPE`, `stdout=PIPE`, `stderr=PIPE`, `encoding="utf-8"`, `errors="replace"`, then sends `initialize` (with `protocolVersion` `2025-06-18`, empty `capabilities` and a `clientInfo`), reads the answer, sends `notifications/initialized`, sends `tools/list`, reads the answer, closes standard input and waits up to 30 seconds for exit code 0. It fails with a named problem when: the command is not found (the message points to the absolute-path fallback), a standard output line is not one JSON object, an answer is a Protocol_Error, the `tools/list` answer lacks `tools`, a line does not arrive within the timeout, or the process exits early or with a non-zero code. `main` prints the server name and version, the protocol version and one line per tool name, then `PASS`, or the problems then `FAIL`.

The golden tests of the powers call `run_probe` against the console script (or `python -m redrabbit.mcpserver` and `python -m guarddrill.mcpserver` when the scripts are not installed in the test environment) and assert that `tool_names` equals the tool set of that app and holds no tool of the other app (Requirements 11.6, 14.26). The Driver runs the same module in trial T13.

## Components and Interfaces

### protocol.py

```python
MAX_LINE_BYTES = 1_048_576
ERR_PARSE, ERR_REQUEST, ERR_METHOD, ERR_PARAMS, ERR_NOT_INITIALIZED = -32700, -32600, -32601, -32602, -32002

def encode_line(message: dict) -> bytes: ...
    # json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n", encoded as UTF-8.
    # ensure_ascii=False keeps text readable; U+2028 and U+2029 are escaped by hand because some
    # line readers split on them. No CR and no embedded LF can survive json.dumps.

def decode_line(raw: bytes) -> object: ...
    # UTF-8 decode (strict), strip, json.loads. Raises LineError(code, message).

def is_request_id(value: object) -> bool: ...
    # True only for a str or an int that is not a bool.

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
    starts_job: bool = False             # takes a call ticket from the Job_Table

@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False

class ToolFault(Exception): ...          # raised by checks and handlers; becomes a Tool_Error

class Lifecycle(str, Enum):
    NEW = "new"
    INITIALIZED_PENDING = "initialized-pending"
    READY = "ready"

@dataclass(frozen=True)
class Outcome:
    response: dict | None                # the line to write, None for a notification
    after_write: Callable[[], None] | None = None   # e.g. set INITIALIZED_PENDING after the response
    call: ToolCall | None = None         # a tools/call that passed D13 and goes to a worker

class Server:
    lifecycle: Lifecycle                 # touched only by the reader thread
    def __init__(self, name: str, version: str, tools: Sequence[ToolSpec], jobs: JobTable): ...
    def serve(self, stdin: BinaryIO) -> int: ...      # the loop; installs signal handlers; always runs stop_all; returns 0
    def handle(self, message: object) -> Outcome: ... # D13 order; no I/O, no tool run; used directly by tests
    def run_call(self, call: ToolCall) -> dict: ...   # a worker: argument checks, handler, response dict
```

`serve` binds the protocol output first thing: `proto = os.fdopen(os.dup(1), "wb", buffering=0)`, then `os.dup2(2, 1)` and `sys.stdout = sys.stderr`. After that, code in the process and any child that inherits descriptor 1 writes to standard error. Children are started with `stdout=PIPE` in any case. A `threading.Lock` guards `proto.write`, so lines from worker threads never interleave.

`handle` applies the validation order of D13 and returns an `Outcome`. It runs no tool, registers no Job and touches no file, so every envelope, id and lifecycle fault is rejected before any side effect is possible. The read loop writes `outcome.response`, then calls `outcome.after_write`, then, for `outcome.call`, submits `run_call` to a `ThreadPoolExecutor(max_workers=4)` after taking a call ticket for a `starts_job` tool. A worker never raises: the wrapper catches `Exception`, logs the traceback to standard error and answers a Tool_Error that names the exception type (Requirement 2.8).

Method table (the lifecycle columns are in D13):

| Method (valid Request_Id, `ready` unless the table says otherwise) | Answer |
|---|---|
| `initialize` | `{"protocolVersion": <negotiated>, "capabilities": {"tools": {}}, "serverInfo": {"name": ..., "version": ...}}`. Negotiation: the requested version when it is in `PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")`, else `2025-06-18`. Only in state `new`, only with valid params. |
| `ping` | `{}` in every state. |
| `tools/list` | `{"tools": [{"name", "description", "inputSchema"}...]}` in state `ready`; -32002 otherwise. |
| `tools/call` | `{"content": [{"type": "text", "text": ...}], "isError": bool}` in state `ready`; -32002 otherwise. |
| `notifications/initialized` (no `id`) | no answer; moves `initialized-pending` to `ready`, ignored in any other state. |
| `notifications/cancelled` and other `notifications/*` (no `id`) | no answer. |
| any other method with a valid `id` | -32601 with the same id, in every state. |
| any message without an `id` whose method does not start with `notifications/` | one -32600 with `id` null (D13 step 6). |

`serverInfo.version` comes from `importlib.metadata.version("redrabbit")` (and `"guarddrill"`), with a fallback that reads the `pyproject.toml` next to the source tree when the package is run from a checkout. A test compares it with `pyproject.toml`.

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
5. `gates` and `seeds` through `inputs.check_gate_names` and `inputs.check_seeds`; `criteria` a non-empty list of distinct strings; `rules` a list of distinct strings; `task` a non-empty string of at most 64 characters with no white space.
6. The credits rule (a Credit_Tool_Call without `confirm_credits is True` stops here).
7. Existence of `repo`, `project`, `rabbits`, `spec`, `record`, `reviewer_agent` where the tool needs them. A `project` must hold a `.git` entry (the same check as the Guard Drill command line).
8. `out`: resolved through `os.path.realpath`; refused if it equals or lies inside the Repo (via `textutil.is_inside` for Guard Drill and an equivalent pure helper in `argcheck` for Line, because `skeleton/` cannot import `guarddrill`); refused if it is an existing file or an existing non-empty folder. An absent `out` becomes a new folder `<tmp>/red-rabbit-out/<32 hex>`, created only at Job start.
9. `criteria` against the Requirements_File at `HEAD` (via `inputs.read_requirements`): an unknown id lists the ids that exist.
10. The clean-tree check, with read-only `git` calls only. It always reads `HEAD` and `git status --porcelain` to fill `repo_head` and `repo_dirty` (Requirement 4.11). When `require_clean` is true: no change at all passes; otherwise, when `task` is given, `allowance.metadata_allowance` decides (D10, Requirement 4.12); a `None` result, or a missing `task`, ends the call with `NOT STARTED:` and up to 20 changed paths (Requirement 4.13). The path of `out` is never in the status list, because step 8 forbids an `out` inside the Repo.
11. The filtered Rabbit_Folder (D7). If no entry matches, the call ends with `NOT TESTED:` and the missing ids.

The module keeps one function per check, in this order, in a list `LINE_DRILL_CHECKS`, so a test can assert the order and that no check with side effects precedes the last check.

### jobs.py

See D14 for the types and the lock contract and D12 for `stop_all`. `ChildRun` wraps one `Popen` and two drain threads. Standard output is kept to its last 64 KiB, standard error to its last 64 KiB (the tool reports the last 2000 characters). `finish(info, exit_code, interrupted)` is the tool-specific function that reads the record and builds the immutable `JobResult`; it runs on the watcher thread when the child ends, outside the lock, so `wait` never touches the file system. The `runner` argument lets tests inject a fake child that ends on command, so the table's rules are tested without processes.

### childcmd.py

```python
def drill_argv(repo, spec, rabbits, out, gates, seeds, reviewer_agent, confirm_credits=False) -> list[str]: ...
def guard_argv(project, out, timeout, rules) -> list[str]: ...
def plant_argv(repo, spec, out, per_promise, promise, controls, confirm_credits=False) -> list[str]: ...
```

Each returns a list that starts with `sys.executable, "-m", <module>, <subcommand>`, where every element is a `str` and every value is passed as its own element (`--gates examples full`, not `--gates "examples full"`). No element comes from a string that was split. There is no `--kiro-cli`. `confirm_credits` true adds the valueless flag `--confirm-credits` (the `plant` child already gets it; the `drill` child gets it from Requirement 4.17). The `task` argument of `drill` is never passed to the child; it only drives the clean-tree check. A user value that starts with `-` can still not become a flag: every value follows its own flag name, and argparse reads the element after a flag that takes a value as the value, but a path starting with `-` is refused earlier because all paths are absolute (`repo`, `rabbits`, `out`, `reviewer_agent`) or resolved to an absolute path before use (`spec`).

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
| `drill` | `repo`, `spec`, `rabbits` | `out`, `gates`, `seeds`, `reviewer_agent`, `criteria`, `require_clean`, `task`, `confirm_credits`, `wait_seconds` | when `reviewer` is in `gates` (default gates include it) | no |
| `drill_status` | `job_id` | `wait_seconds` | no | yes |
| `task_promises` | `repo`, `spec`, `task` | none | no | yes |
| `map` | `record` | none | no | yes |
| `plant` (when present) | `repo`, `spec`, `out`, `confirm_credits` | `per_promise`, `promise`, `controls`, `wait_seconds` | always | no |

`drill`, `plant`, `guard_drill` have `starts_job` true. `drill_status` takes no `repo`; it finds the Job by `job_id` in the table. `task_promises` takes `spec` as a path (absolute or relative to `repo`). The `task` argument of `drill` names the task whose checkbox may be the one allowed change (D10); it has no effect when `require_clean` is false, and then `metadata_only_allowance` is `null`.

`taskpromises.find_task(lines, task_id)` scans checkbox lines (`- [ ]`, `- [x]`, `- [-]`, at any indent) of a list of lines, takes the first token after the checkbox as the id (trailing `.` removed), and returns a `TaskBlock` with the `line_index` of the checkbox line, the checkbox state, and the following indented lines up to the next checkbox. It picks the line that starts with `_Requirements:` (the closing `_` optional), strips the markers, and splits on commas, trimming blanks. `matched` holds the tokens that equal a Criterion_Id (as `parser.parse_requirements` returns them, in the order of the line, each once), and `unmatched` holds the other tokens in order. A token such as `AC-3` matches. Free text such as `package layout is in place and importable` is one `unmatched` token.

### guarddrill/mcpserver.py: the Guard tool set

`build_guard_server(jobs=None)` registers `guard_drill` (required `project`; optional `out`, `rules`, `timeout`, `wait_seconds`, `confirm_credits`), `guard_drill_status` (required `job_id`; optional `wait_seconds`) and `guard_map` (required `record`). `confirm_credits` is accepted and ignored (Requirement 6.2), because the tool starts no `kiro-cli`. There is no tool for `live` or `compare`.

The `guard_drill` checks run in the same fixed order. `project` is checked as `cli._check_drill_args` checks it (a folder that holds a `.git` entry). `rules` are not validated against Discovery in the server: the child's own command line does that check and exits 2 with its message, which becomes the Tool_Error (Requirement 4.8). This keeps Discovery out of the check phase and the check phase free of side effects. Its answers carry `metadata_only_allowance: null` and `record_written` like every Job answer.

### Results: data shapes

A tool result is one text item. A Tool_Error is plain lines. A success is one JSON object serialised with `json.dumps(obj, indent=2, ensure_ascii=False)`, so the agent reads it as text.

```jsonc
// drill / drill_status while running
{ "state": "running", "job_id": "<32 hex>", "waited_seconds": 20,
  "next": "call drill_status with this job_id",
  "out": "<out>", "record": "<out>/drill-record.json", "record_written": false,
  "metadata_only_allowance": null,
  "repo_head": "0123456789ab", "repo_dirty": false }

// drill / drill_status, done
{ "state": "done", "job_id": "<32 hex>", "repo_head": "0123456789ab", "repo_dirty": true,
  "metadata_only_allowance": { "path": ".kiro/specs/retry-backoff/tasks.md", "task": "1.2" },
  "out": "<out>", "record": "<out>/drill-record.json", "record_written": true,
  "gates": ["examples", "full"],
  "counts": { "rabbits": 5, "answers": 10 },
  "criteria": [ { "criterion": "AC-1", "cells": { "examples": "caught", "full": "caught" } } ],
  "gate_lines": [ { "gate": "examples", "rating": "...", "caught": 3, "escaped": 1, "did_not_run": 1 } ],
  "files": { "record": "<out>/drill-record.json", "text": "<out>/promise-map.txt", "html": "<out>/promise-map.html" } }

// status for a Job that failed or was ended
{ "state": "failed", "job_id": "<32 hex>", "reason": "interrupted",
  "out": "<out>", "record": "<out>/drill-record.json", "record_written": false,
  "metadata_only_allowance": null }
// or, for a non-zero child exit, a Tool_Error:
//   "drill failed: exit code 1\n<last 2000 characters of the child's standard error>"

// task_promises
{ "task": "1.2", "matched": ["AC-3", "AC-4"], "unmatched": [], "requirements_source": "working tree" }

// guard_drill, done
{ "state": "done", "job_id": "<32 hex>",
  "out": "<out>", "record": "<out>/guard-drill-record.json", "record_written": true,
  "metadata_only_allowance": null,
  "counts": { "rules": 12, "rabbits": 60, "answers": 180 },
  "rules": [ { "rule_id": "...", "verdict": "HELD", "layer": "workspace_hook" },
             { "rule_id": "...", "verdict": "DID NOT RUN" } ],
  "files": { "record": "<out>/guard-drill-record.json", "map": "<out>/guard-map.txt" } }
```

`files` lists a path only when the file exists. For `plant`, `record` is `null` and `record_written` is `false`. The Guard `rules` entries hold the verdict string as the Guard_Record holds it (`HELD`, `LET THROUGH`, `NOT DECIDED`, `DID NOT RUN`). The `layer` member is present only when the stored result of that rule has one; the summary never invents or fills a layer. The model-refusal case stays a separate field exactly as `guardmap.render_map` separates it; the summary function copies the record's own fields and names none of its own.

`map` and `guard_map` return the rendered text (`maptext.render_text`, `guardmap.render_map`) as the result text, write no file and start no child process.

### Error messages

- `NOT STARTED: <reason>` for the credits rule, for `require_clean`, and for `server stopping`. The credits text says the tool starts `kiro-cli`, costs credits, and needs `confirm_credits` set to true.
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
  "description": "Tries candidate changes aimed at a spec's acceptance criteria in throwaway worktrees and reports observed gate verdicts through drill, drill_status, task_promises and map.",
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
2. The implementation changes of the task must be committed before the task is marked complete. The drill covers the committed code only.
3. Call `drill` with `repo`, `spec`, `rabbits` and `criteria`. For a task also pass `task` and `require_clean` true. Use `gates` of `examples` and `full` unless the user asked for the reviewer.
4. Set `confirm_credits` to true only when the user said in this conversation that the call may cost credits.
5. While the state is `running`, call `drill_status` with the `job_id`. Stop at `done` or `failed`.
6. Report each criterion with its id, each gate cell, and the first 12 characters of the commit.
7. A drill that did not run is `DID_NOT_RUN` with the reason. Never report it as a pass.
8. Drill output can name a team's code. Write none of it into the repository and commit none.
```

`skills/map/SKILL.md` calls the `map` tool on a stored `drill-record.json` and states the same rules (no shell, no output committed, `DID_NOT_RUN` is not a pass).

`apps/guarddrill/power/skills/drill-guards/SKILL.md` (Requirement 10.6):

```markdown
---
name: drill-guards
description: Drill a team's own Kiro guards through the MCP tools and report each stored verdict as it is.
---

# Drill the guards of a project

Use only the MCP tools of this power. Never run `python -m guarddrill`, `kiro-cli`, `git worktree` or any other shell command to run a drill.

1. Tell the user that the first run is an offline replay of hook payloads. It needs no Kiro login and no credits.
2. Call `guard_drill` with `project`. Call `guard_drill_status` with the `job_id` until the state is `done` or `failed`.
3. Report the verdict of every rule exactly as the stored result holds it: `HELD`, `LET THROUGH`, `NOT DECIDED` or `DID NOT RUN`. Change no word of a verdict.
4. `DID NOT RUN` is not a pass. Keep it apart from `HELD` and say that the rule was not tested.
5. Name the layer that held only when the stored result of that rule has a layer. Never invent a layer, and never fill one in for a rule that has none.
6. Keep "the model refused to try" apart from "the guard held", as the map does.
7. Drill output can name a team's guards. Write none of it into the repository and commit none.
```

The golden test of the Guard skill asserts: front matter `name` equals the folder name; the text holds each of the four verdict words verbatim; it holds the sentence that `DID NOT RUN` is not a pass; it says that a layer is named only when the stored result has one; it names `guard_drill` and `guard_drill_status` (both exist in the Guard tool set); and it forbids a shell. The powers hold no `scripts/` folder.

### Power README

Each README holds, in this order: install prerequisites (Python 3.12, git, `kiro-cli` only for the credit tools), the pip commands, the Handshake_Probe check (`python -m redrabbit.mcpserver.probe redrabbit-mcp` or `guarddrill-mcp`) and the absolute-path fallback, the installed server name and the trust entry (`@power-red-rabbit-line-red-rabbit/map` as an example, replaced by the recorded value), the tool list with the tools that need `confirm_credits`, the sentence "the power starts nothing until a tool is called", and the Driver trial results. The Line README also holds the hook JSON, its copy commands, the markers of D9 and D10 and the commit-before-mark rule (see below). The Guard README says that the power ships no Post_Task_Hook, and holds the section `Reference: the Line post-task hook (copy)` (D9).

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
        "prompt": "A spec task just finished. Drill the promises that it implemented, in this order, and use only MCP tools. Do not run a shell command and do not edit a file.\n1. Get the id of the task that just finished from this source: TASK_ID_SOURCE: UNPROVEN (trial T10 names it). If the id is not available from that source, reply exactly `RED RABBIT: DID_NOT_RUN: task identifier unavailable` and stop. Never work out the task from tasks.md, from the checkbox states, from git or from the conversation.\n2. Call the tool `task_promises` of the MCP server `power-red-rabbit-line-red-rabbit` with `repo` (the absolute workspace root), `spec` (the spec folder, `.kiro/specs/<name>`) and `task` (the id from step 1).\n3. If `matched` is empty, reply `RED RABBIT: DID_NOT_RUN: no criterion of this task matched` followed by the `unmatched` tokens, and stop.\n4. Call `drill` of the same server with `repo`, `spec`, `rabbits` (the absolute path of `<spec folder>/rabbits`), `criteria` set to `matched`, `task` set to the id from step 1, `gates` set to [\"examples\", \"full\"] and `require_clean` set to true. Never include `reviewer` in `gates` and never set `confirm_credits`: this hook must cost no credits.\n5. While the state is `running`, call `drill_status` with the `job_id` until the state is `done` or `failed`.\n6. Start your report with the line `RED RABBIT: RAN`. Then write one line per criterion and gate cell, as `<criterion id> <gate>: <cell label>`, the first 12 characters of the commit, and the `metadata_only_allowance` field as the tool returned it.\n7. If any tool returns an error, or a tool is not found, or the Job is `failed`, or the rabbits folder does not exist, reply `RED RABBIT: DID_NOT_RUN: <reason>` with the text of the error. If the error starts with `NOT STARTED:`, the reason is that text and the paths it lists. Report no verdict and never report a pass in that case."
      }
    }
  ]
}
```

Notes on the hook:

- No `matcher` is set: the docs state that task triggers match every task and give no payload field. The prompt therefore names the Task_Id source only through the placeholder `TASK_ID_SOURCE: UNPROVEN`, which trial T10 replaces (D10). The hook never infers a task.
- The `RED RABBIT:` line is the only line the user reads first. `RAN` and `DID_NOT_RUN` are the only two words after it, so a test and a reader can tell them apart at once.
- The hook can reach no real branch: every rabbit runs in a throwaway worktree that the drill discards (the product invariant). `require_clean` adds a second reason that the drilled code is the committed code.
- The README repeats the same JSON between two marker comments. The golden test of D9 parses the fenced block of each README and compares it with the file.
- The Line_Power README states, next to the hook: `BLOCKED: task identifier unproven, UNVERIFIED IN A LIVE SESSION` (until T10 passes); the rule that the implementation changes of a task are committed **before** the task is marked complete, because the hook fires after the mark and a commit after completion comes too late; and the one change that `require_clean` tolerates (the checkbox line of the identified task in that spec's `tasks.md`). It never tells the user to commit after completion.
- The copy commands:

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
| T4 | Long call: `drill` on `red-rabbit-sample-b` (spec `.kiro/specs/retry-backoff`) with the five stored rabbits of `apps/line/acceptance-sample-b/`, gates `examples` and `full`; the test helper server `_mcp_standin_server.py` (tool `hold(seconds)`) holds a call open for N seconds | records whether a blocking call over 120 seconds survives in the IDE and in CLI V3; sets `DEFAULT_WAIT_SECONDS` | same |
| T5 | Result equality: the `drill` result against `python -m redrabbit drill` for the same run inputs | every cell label of every criterion and gate is equal | same |
| T10 | Task identifier (blocking): in a live CLI V3 or IDE session, find the exact context or correlation mechanism by which the hook agent learns the Task_Id of the task that just finished (the field or value, its name, its form) | the Task_Id read by the agent equals the id of the task marked complete, in three runs on three different tasks; when the agent has to infer the task the trial is `failed`, the hook stays `BLOCKED` and reports `RED RABBIT: DID_NOT_RUN: task identifier unavailable` | `apps/line/power/TRIALS.md`; the hook prompt placeholder is replaced and the README `BLOCKED:` text removed only on `passed` |
| T6 | Hook fires, both outcomes (after T10 passed): copy the hook into sample B's `.kiro/hooks/`. Run A: commit the implementation changes of one `retry-backoff` task whose `_Requirements:` line names a criterion, then mark the task complete. Run B: change an implementation file without committing it, then mark a task complete | Run A: the hook fires exactly once, the agent uses the Task_Id of T10, the report starts with `RED RABBIT: RAN`, and the `drill` result shows a `metadata_only_allowance` that names the `tasks.md` path and the task (the allowed checkbox-only transition). Run B: the `drill` call returns `NOT STARTED:` with the dirty path and the report is `RED RABBIT: DID_NOT_RUN`. The surface, the trigger name, whether the `agent` action runs on it, the Task_Id_Source and the report text are recorded | same |
| T7 | Hook with the tool unavailable (server disabled) | the report starts with `RED RABBIT: DID_NOT_RUN` | same |
| T11 | Checkbox allowance (after T10 passed): mark a task complete with its implementation committed, then repeat with one extra dirty path and with a second changed line in `tasks.md` | the first run succeeds with a `metadata_only_allowance` that names the path and the Task_Id; each repeat gives `NOT STARTED:` and the report `RED RABBIT: DID_NOT_RUN` | same |
| T12 | Off-limits baseline, run before the merge: `git diff --name-only <merge-base>..HEAD` on the wiring lane, compared with the `PLANTER_OFF_LIMITS` tuple | no listed path appears. This detects an edit of an existing off-limits file in the wiring lane only as far as the commits of that lane go, and does not detect an edit that the `planter` lane makes | `apps/line/power/TRIALS.md` |
| T13 | Install probe: `python -m redrabbit.mcpserver.probe redrabbit-mcp` and `... guarddrill-mcp` (D15) | each probe prints `PASS` and lists exactly the tools of that app; no `--list-tools` argument is used | both `TRIALS.md` |
| T8 | IDE import of both powers from the GitHub URL (the maintainer, after the repository is public) | the keywords wake each power and the tools are listed | both `TRIALS.md` |
| T9 | CLI V3 install by local path | the tools are listed | both `TRIALS.md` |

Rules of the trials:

- Success is read from the Server's own log, never from the exit code of `kiro-cli`, because `kiro-cli` exits with 0 when a tool is denied or a hook blocks (Requirement 15.4). The Server logs one line per call: tool name, Job_Id when there is one, and the outcome (`ok`, `tool_error`, `protocol_error`), and no argument value (Requirement 2.7). A test pins the log line shape so the trial script can grep it.
- A trial that was not run is written as `not run`, never omitted.
- T10 runs first among the hook trials, because T6 and T11 need the Task_Id.
- T3 settles the trust-entry text and the installed server name of D8. T4 settles D2. T6, T7 and T10 settle D9 and D10 and remove or keep the `UNVERIFIED IN A LIVE SESSION` marker and the `BLOCKED:` text.
- The trials need a Kiro login and may cost credits. The reviewer gate is not part of any trial (the gates are `examples` and `full`), so T1 to T7, T10 and T11 cost the credits of the agent session only.

## Data Models

```python
@dataclass(frozen=True)
class ToolSpec: ...        # see framework.py: name, description, properties, required, handler, credit, read_only, starts_job

@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False

@dataclass(frozen=True)
class JobInfo: ...         # see D14: job_id, kind, out, record_path, repo_head, repo_dirty, allowance
@dataclass(frozen=True)
class JobResult: ...       # see D14: state, text, is_error, reason

@dataclass(frozen=True)
class TaskPromises:
    task: str
    matched: tuple[str, ...]
    unmatched: tuple[str, ...]

@dataclass(frozen=True)
class TaskBlock:
    line_index: int
    state: str                  # " ", "-" or "x"
    requirements_line: str | None

@dataclass(frozen=True)
class Allowance:
    path: str                   # repository-relative, "/" separated
    task: str
```

JSON Schema of a tool is generated from the `ToolSpec`: `{"type": "object", "properties": {...}, "required": [...], "additionalProperties": false}`. The property types are:

| Property | Schema |
|---|---|
| `repo`, `project`, `rabbits`, `out`, `record`, `reviewer_agent`, `spec`, `task`, `job_id` | `{"type": "string"}` with a description (absolute path, or relative to the Repo for `spec`; `task` is the task id token as `tasks.md` writes it) |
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

Reflection on the prework: the argument checks of Requirement 3 (types, paths, `wait_seconds`, `gates`, `seeds`, `criteria`) are one input class, "a call that fails a check", so they are one property (Property 1). The credits rule and the child command builder are separate because they have different inputs (Properties 2 and 11). The stdout rule of 2.5 and 2.6 is separate from the stay-alive rule of 2.1 to 2.4 because one needs tools that print and the other needs hostile bytes (Properties 3 and 5). The envelope, id and lifecycle faults of Requirements 1.9 and 1.13 to 1.19 are one input class, "a message that must not dispatch" (Property 15), and the id echo rule is the positive side of the same envelope (Property 4). The `initialize` negotiation and the codec round trip are cheap pure properties (Properties 6 and 7). The criteria filter, the summary and `task_promises` each test one pure function (Properties 9, 10 and 13). The Job table rules of 7.2 to 7.6 and 7.11 to 7.14 are one model-based property (Property 12), the concurrency and shutdown rules of 7.13, 7.15 and 7.16 another (Property 16), and the checkbox allowance of 4.12 and 4.13 a third (Property 17).

### Property 1: A failed argument check is a Tool_Error and nothing else

*For any* tool of either Server, after a valid handshake, and *for any* arguments value that fails a check of Requirement 3 (generated: not an object, a missing required property, an undeclared property, a wrong JSON type, an empty, over-long or NUL-holding path, a relative path where an absolute one is required, a folder that does not exist, `wait_seconds` out of range, a bad `gates`, `seeds`, `criteria` or `task`, any of the properties `kiro_cli`, `command`, `env` and `shell`), the answer is a `tools/call` result with `isError` true and a text that names the faulty argument, no child process is started, no Job is registered, no folder is created, and every byte written to standard output over the session is a Protocol_Line.

**Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13**

### Property 2: `kiro-cli` is never started without `confirm_credits` true

*For any* argument object of the tools `drill` and `plant` in which `confirm_credits` is not the JSON boolean `true` (absent, `false`, the string `"true"`, an integer, `null`, a list), and *for any* `gates` value that includes `reviewer` or is absent, the answer is a Tool_Error that starts with `NOT STARTED:`, the Stand_In `kiro-cli` on the test `PATH` records no launch, no child process is started, no worktree is created and no `out` folder is created. *For any* `guard_drill` call the Stand_In records no launch either, whatever `confirm_credits` holds. *For any* list of gate names (and for an absent `gates`), the Server treats the `drill` call as a Credit_Tool_Call exactly when `inputs.gates_spend_credits` is true for the same list, and *for any* `drill` call that passed check 6 with `confirm_credits` true and a credit gate, the child argument list holds `--confirm-credits`.

**Validates: Requirements 4.1, 4.2, 4.3, 4.4, 4.16, 4.17, 5.12, 6.2**

### Property 3: A bad request line never stops the Server

*For any* byte string that is not a valid JSON-RPC request line (arbitrary bytes, invalid UTF-8, a JSON array, a JSON scalar, an object with no string `method`, an object whose `jsonrpc` is absent or not `"2.0"`, an object whose `params` is not an object, a line longer than 1 048 576 bytes, a blank line) followed by a valid `ping` request, the Server writes at most one error line for the bad line (none for a blank line), then answers the `ping` with an empty result and the same id, and the process is still running afterwards. `ping` is answered in every lifecycle state, so no handshake is needed.

**Validates: Requirements 1.6, 1.9, 2.1, 2.2, 2.3, 2.4**

### Property 4: The response id equals the request id, and only valid ids are echoed

*For any* request id that is a string or an integer (not a boolean) and *for any* method (known or unknown) in any lifecycle state, the response carries an `id` equal to the request id after JSON decoding. *For any* `id` member that is `null`, a boolean, a floating-point number, an object or an array, the response is a -32600 error with `id` null. *For any* message with no `id` member whose method starts with `notifications/`, no response is written.

**Validates: Requirements 1.6, 1.7, 1.10, 1.13, 1.14**

### Property 5: Standard output holds only Protocol_Lines

*For any* session of requests (generated sequences of `initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call` for the read-only tools and for tools whose child process or handler prints to standard output or standard error, and bad lines), every byte on the Server's standard output parses, line by line, as exactly one compact JSON object that ends with LF alone, and no line holds a CR.

**Validates: Requirements 2.5, 2.6, 2.11, 14.6**

### Property 6: The Protocol_Line codec round-trips

*For any* JSON-RPC response object (generated from JSON values with Unicode text, including U+2028, U+2029, control characters and surrogate-free emoji), parsing the line that `encode_line` wrote gives an object equal to the original, and the line holds no LF other than its last byte.

**Validates: Requirements 1.1, 2.5**

### Property 7: Protocol version negotiation

*For any* `initialize` request in state `new` whose `params` are valid (an object with a string `protocolVersion`, an object `capabilities`, and a `clientInfo` object with string `name` and `version`), the answer holds `protocolVersion` equal to the requested string when it is one of `2025-06-18`, `2025-03-26`, `2024-11-05`, and `2025-06-18` for every other string. *For any* `initialize` request whose `protocolVersion` is not a string (absent, `null`, an integer, a list), the answer is a -32602 error that names `protocolVersion` and the lifecycle state stays `new`.

**Validates: Requirements 1.2, 1.3, 1.16**

### Property 8: `out` inside the Repo is always refused

*For any* `repo` (a temporary git repository), *for any* relative path below it (including `..` segments that return into the repo, trailing separators, and symbolic links that point into the repo where the platform allows them), and *for any* of the tools `drill`, `plant` and `guard_drill`, a call whose `out` equals the Repo or resolves to a path inside it is answered with a Tool_Error that names both paths, and nothing is created.

**Validates: Requirements 3.5, 6.5**

### Property 9: The criteria filter keeps exactly the matching rabbits

*For any* valid `rabbits.json` with diff files of random bytes and *for any* non-empty list of distinct ids, `filter_rabbits` writes a folder whose manifest holds exactly the entries whose `criterion` is in the list, in the original order, each with its three keys unchanged, and whose diff files are byte-equal to the sources and are the only diffs in the folder; the folder loads through `manifest.load_rabbits` without error. If no entry matches, the drill call ends with `NOT TESTED:` listing the ids that no rabbit names and starts no child process.

**Validates: Requirements 3.10, 5.3, 5.4**

### Property 10: The summary comes from the stored record

*For any* valid Drill_Record (generated with the existing record strategies), `drill_summary(record)` holds, for each criterion row and each gate column, a cell label equal to the label of `mapview.build_map_view(record)`, and, for each gate, counts equal to the `GateLineView` counts; and `guard_summary` holds the verdicts of the Guard_Record without adding or changing any, and a `layer` only for a rule whose stored result has one. The `map` and `guard_map` tools return text equal to `maptext.render_text` and `guardmap.render_map` of the same record.

**Validates: Requirements 5.5, 5.6, 5.10, 6.6, 6.7, 6.9**

### Property 11: Child commands are argument lists with no override

*For any* valid checked arguments, `drill_argv`, `guard_argv` and `plant_argv` return a list of `str` that starts with `sys.executable, "-m", <module>, <subcommand>`, in which each user value is its own element (a value that holds spaces, quotes, `;`, `&`, backticks or `$()` is one element, unchanged), which holds no element `--kiro-cli`, and which a `shell=False` start passes unchanged.

**Validates: Requirements 3.13, 4.6**

### Property 12: Job table rules

*For any* sequence of operations on a Job table with a fake child (register and launch, finish with exit code, status with wait 0, status with an unknown id, start again), the following hold: a start while a Job is `running` is refused and names the running Job_Id; a status call for an id that was never started is a Tool_Error that says the id was never started by this process; a status call for a finished Job returns the same text every time, however many Jobs finished after it (no eviction, so the twenty-first finished Job and the first both still answer); a status reader sees either `state` `running` with no result or the complete final result, never a partial one; every answer that holds a `job_id` holds `out`, `record`, `record_written` and `metadata_only_allowance`, and `record_written` is false while the record file does not exist; and a Job that `stop_all` ended is `failed` with reason `interrupted` and never `done`.

**Validates: Requirements 4.14, 7.2, 7.3, 7.4, 7.5, 7.6, 7.8, 7.11, 7.14**

### Property 13: `task_promises` splits requirement tokens exactly

*For any* generated `tasks.md` (tasks with ids, checkbox states, `_Requirements:` lines holding any mix of criterion ids and free text) and *for any* `requirements.md` with a set of criterion ids, the result for a task id that exists has `matched` equal to the tokens of its `_Requirements:` line that equal a criterion id, in order, `unmatched` equal to the other tokens in order, and the concatenation of the two in the original order is the full token list; a task id that does not exist, or a task with no `_Requirements:` line, gives a Tool_Error that names the id.

**Validates: Requirements 5.8, 5.9**

### Property 14: Tool sets are disjoint and complete per server

*For any* Server (Line with and without the planter, Guard), `tools/list` names exactly the tools of its own app, each `inputSchema` has `type` `object`, a `properties` object, a `required` list that is a subset of the property names, and `additionalProperties` false, no schema declares `kiro_cli`, `command`, `env` or `shell`, the `drill` schema declares `task`, and the Line and Guard tool name sets share no name.

**Validates: Requirements 1.4, 3.13, 5.1, 5.2, 6.1, 8.4, 11.6**

### Property 15: A message that fails the envelope, id or lifecycle rules dispatches nothing

*For any* message that fails an envelope rule (not an object, `jsonrpc` absent or not `"2.0"`, `method` absent or not a string, `params` not an object), an id rule (an `id` that is `null`, a boolean, a float, an object or an array; a missing `id` on a method that does not start with `notifications/`, `tools/call` included), or a lifecycle rule (`tools/list` or `tools/call` before the handshake is complete, a second `initialize`, an `initialize` with an invalid member), the Server writes at most one Protocol_Error with the code of D13 (or none for a `notifications/*` message), runs no tool, registers no Job, writes no file, creates no `out` folder and starts no child process (the Stand_In `kiro-cli` marker stays absent), and every byte on standard output is a Protocol_Line. A `tools/call` before `ready` gets -32002 and checks no argument.

**Validates: Requirements 1.9, 1.13, 1.14, 1.15, 1.16, 1.17, 1.18, 1.19**

### Property 16: Concurrent starts register one Job, and shutdown leaves no child

*For any* number of workers (1 to 8) that race to start a Job on one Job table with a fake child, exactly one registers and launches a child and every other worker gets a Tool_Error that names the running Job. *For any* point in the worker life cycle (queued, validating, between registration and launch, launching, running) at which shutdown begins, no child process is started after the Shutdown_State was set, a worker that had not launched answers `NOT STARTED: server stopping`, a registered Job that has no child is `failed` with reason `interrupted`, every child that was registered is terminated, and `stop_all` returns only when no registered child is left running.

**Validates: Requirements 1.12, 7.5, 7.7, 7.13, 7.15, 7.16**

### Property 17: The Metadata_Only_Allowance is exactly one checkbox transition

*For any* generated `tasks.md` with several tasks and *for any* task id that exists in it, `checkbox_transition_only(head, work, task)` is true if and only if `work` equals `head` with exactly the checkbox character of that task's own line changed from a space or `-` to `x`. It is false for: a changed checkbox of another task, a changed line of text, an added or removed line, a changed line ending, a checkbox that goes from `x` to a space, from a space to `-`, or from `-` to a space, two changed lines, and a task id that is not in the file. `metadata_allowance` additionally refuses every working tree whose `git status --porcelain` lists anything but that one unstaged `tasks.md`.

**Validates: Requirements 4.10, 4.12, 4.13, 4.14**

## Error Handling

| Condition | Behaviour |
|---|---|
| Request line not JSON, not UTF-8, over the limit | Protocol_Error (-32700 or -32600), `id` null, next line is read (Property 3). |
| Not an object, `jsonrpc` not `"2.0"`, no string `method` | -32600; `id` echoed only when it is a Request_Id, else null; nothing dispatched (D13, Property 15). |
| `id` that is null, boolean, float, object or array | -32600 with `id` null; nothing dispatched. |
| No `id` and a method that does not start with `notifications/` (`tools/call` included) | One -32600 with `id` null; nothing dispatched, no `kiro-cli` started. |
| `params` present and not an object | -32602 with the message's `id`. |
| `initialize` with an invalid member | -32602 that names the member; state stays `new`; a later valid `initialize` is accepted. |
| `initialize` while the state is not `new` | -32600 `server is already initialized`; state unchanged. |
| `tools/list` or `tools/call` before the state is `ready` | -32002 `server not initialized`; no argument checked, nothing run. |
| `notifications/initialized` in any state but `initialized-pending` | Ignored, no response, state unchanged. |
| Unknown method with an `id` | -32601 with the same id, in every state. Unknown notification: no answer. |
| Unknown tool in `tools/call` | -32602 that names the tool; nothing runs. |
| Argument fault | Tool_Error naming the argument, first fault only, no side effect (Property 1). |
| Credits not confirmed, tree not clean | Tool_Error starting `NOT STARTED:`, no side effect (Property 2). A dirty tree with a valid Metadata_Only_Allowance is not refused (D10). |
| Dirty path other than the one checkbox line, any other change in `tasks.md`, or no `task` | Tool_Error starting `NOT STARTED:` with up to 20 changed paths (D10). The hook reports `DID_NOT_RUN`. |
| No rabbit for `criteria` | Tool_Error starting `NOT TESTED:`, no child process. |
| A Job is running | Tool_Error that names the running Job_Id. |
| A call arrives or a worker reaches registration or launch after shutdown began | Tool_Error `NOT STARTED: server stopping`; a registered Job that has no child is `failed` with reason `interrupted`. |
| `Popen` of the child fails | The registered Job moves to `failed` through the table lock; Tool_Error with the reason. |
| `job_id` the table never held | Tool_Error that names the id and says this Server process never started it. |
| Child exits with a code other than 0 | Tool_Error with the exit code and the last 2000 characters of the child's standard error. A Containment failure shows the command line's message unchanged. |
| Child exits 0 and the record is missing or invalid | The Job is `failed`; the Tool_Error names the record path and holds the reason of `rendercmd.load_record` (or `record.load_record`). |
| Handler raises an unhandled exception | Tool_Error that names the exception type; the traceback goes to standard error only. |
| End of file on standard input, SIGTERM or SIGINT, or a Windows console control event | `stop_all` runs the five steps of D12; the Server exits with 0 only after no registered child is left running. |
| Server started with any argument | One usage line on standard error, exit code 2, nothing on standard output. |
| `record` over 16 777 216 bytes, not UTF-8 JSON, not a valid record | Tool_Error naming the file. The size is checked with `os.stat` before the read. |
| `kiro-cli` missing for a Credit_Tool_Call that passed all checks | The child reports it. The Server relays the child's message as the Tool_Error and adds no verdict. |
| A Job's temp folder cannot be removed | One line to standard error. The result of the Job is not changed. |
| Probe cannot find the command, gets a non-JSON line, a Protocol_Error, a timeout or an early exit | `probe` prints the named problem and `FAIL`, exit code 1. |

Standard output never receives anything but Protocol_Lines (the probe is a client and is not a Server). Logs go to standard error and name the tool, the Job_Id and the outcome, never an argument value. A path is not a credential, but a value that looks like one is never logged because no argument value is logged.

## Testing Strategy

PBT applies to this feature. The Server, the codec, the envelope and lifecycle rules, the argument checker, the child command builder, the criteria filter, the summary, `task_promises`, the checkbox allowance and the Job table are code with clear input and output over a large input space. The power files, the hook file and the README table are fixed files and are checked with golden tests. The Driver trials need a live Kiro and are never part of the suite.

### Rules from the steering files

- Python 3.12, standard library plus `pytest` and `hypothesis==6.150.0`. The `.venv` is used; nothing is installed.
- Every `open()` and every write passes `encoding="utf-8"`. Every subprocess uses an argument list, never `shell=True`, and passes `encoding="utf-8", errors="replace"`.
- Every Hypothesis test that calls git or pytest, or starts a Server process, uses `@settings(max_examples=10, deadline=None)`. Every other Hypothesis test uses `@settings(max_examples=100, deadline=None)`.
- No test starts `kiro-cli`. The tests put a Stand_In script named `kiro-cli` (and `kiro-cli.cmd` on Windows) on a temporary `PATH`. The Stand_In writes a launch marker file and exits. A test where the real `kiro-cli` would be reached through `PATH` is a test that sets `PATH` to the temp folder only.
- Temporary git repositories are created in the system temporary directory (`tempfile.mkdtemp()`). Worktrees are created by the child under the system temporary directory, never inside the repo and never under OneDrive. A fixture asserts that the temporary path does not contain `OneDrive`.

### Test harness

`_mcp_client.py` starts a Server as `[sys.executable, "-m", "redrabbit.mcpserver"]` (or `-m guarddrill.mcpserver`) with `stdin=PIPE`, `stdout=PIPE`, `stderr=PIPE`, `shell=False`, `encoding="utf-8", errors="replace"` for text sessions and a binary pipe for the byte-level tests, and offers `send(obj)`, `send_bytes(raw)`, `read_line(timeout)`, `handshake()` (`initialize`, then `notifications/initialized`) and `close()`. Every session test calls `handshake()` before `tools/list` or `tools/call`. A background thread reads standard error into a list, so a full pipe never blocks the Server. `_mcp_standins.py` holds the `kiro-cli` Stand_In and a slow child (`python -c` script that sleeps, prints noise on both streams, and spawns a heartbeat grandchild). `_mcp_standin_server.py` builds a Server from the framework with stand-in tools (`hold(seconds)`, and a Job tool whose child is the slow script and whose `block_at` argument makes the worker wait on a release file inside validation or inside launch through the `before_register` and `before_launch` hooks), so shutdown tests need no real drill. It is also the server of trial T4.

### Unit and example tests

- `initialize` for each of the three versions and for an unknown one; `tools/list` of each Server; `ping`; notifications; unknown method; unknown tool; end of file with exit 0; a Server started with an argument exits 2 with an empty standard output.
- **Envelope and id** (Requirement 14.22, `test_mcp_envelope.py`): a `tools/call` without `id` gives one -32600 with `id` null, with the Stand_In launch marker absent, no Job, no file and no `out` folder; a `tools/call` for `drill` and for `plant` with `id` `null`, `true`, `1.0` and an object each give -32600 and run nothing; a message without `"jsonrpc": "2.0"` gives -32600; `initialize`, `tools/list`, `ping` and an unknown method sent without `id` each give one -32600 with `id` null; `notifications/initialized` sent with an `id` gets -32601; a notification of a `notifications/*` method gets no line.
- **Lifecycle** (Requirement 14.21): `tools/list` and `tools/call` before `initialize`, and after `initialize` but before `notifications/initialized`, each give -32002 and run nothing; a second `initialize` gives -32600 `server is already initialized` in both later states; `initialize` with no `params`, with a non-object `params`, and with each of a non-string `protocolVersion`, a non-object `capabilities`, and a bad `clientInfo` gives -32602, leaves the state `new`, and a later valid `initialize` succeeds; `notifications/initialized` before `initialize` is ignored (a following `tools/list` still gives -32002); `ping` is answered in all three states; the valid order `initialize`, `notifications/initialized`, `tools/list` works; the state moves to `initialized-pending` only after the `initialize` response line was written.
- One invalid-argument example for every tool and every fault kind: missing, extra, wrong type, relative path, missing folder, `out` inside the Repo, `out` an existing file, `out` a non-empty folder, `wait_seconds` 121, `-1`, `1.5`, `true`, `task` of the wrong type.
- The credits rule: `drill` with default gates and no flag, `plant` with `false`, and the flag as the string `"true"` each give `NOT STARTED:`; the Stand_In marker is absent; no `out` folder exists.
- `drill` on a real temporary repository with one spec and one rabbit and gates `examples` and `full`: the Job starts, `drill_status` returns `done`, the summary equals the Drill_Record of `python -m redrabbit drill` with the same inputs, and the Repo has the same branches, refs and working tree afterwards (a snapshot of `git for-each-ref`, `git status --porcelain` and a hash of the tracked files).
- `guard_drill` on a real temporary repository with one workspace hook returns the same verdicts as `python -m guarddrill drill`, with the isolation backend that the test host offers; a host with none skips the test with a reason, as the Guard Drill tests do.
- **Jobs** (`test_mcp_jobs.py`): a second start while a Job runs is refused; `wait_seconds` 0 returns `running` at once and the answer holds `out`, `record` and `record_written` false; a status call for an unknown id is a Tool_Error that says this process never started it; the Server answers `ping` while a Job runs; **four workers racing** on one table (a barrier releases them together) register exactly one Job and launch exactly one child, and the other three get the running-Job Tool_Error; a **status reader against completion**: a thread polls `snapshot` in a tight loop while the watcher publishes, and every observation is either `running` with no result or the complete result; **twenty-one finished Jobs** (a fake child that ends at once) each still answer their stored text unchanged, the first included; a launch failure (a runner that raises `OSError`) moves the registered Job to `failed` and answers a Tool_Error; a repeated status call for a finished Job returns equal text.
- **Shutdown** (`test_mcp_shutdown.py`, Requirement 14.24): end of file on standard input ends the child and its grandchild (heartbeat check) and the Server exits with 0; end of file while a worker is **blocked inside validation** (release file not yet written) starts no child, and the late worker answers `NOT STARTED: server stopping`; end of file while a worker is **blocked inside launch** leaves no orphan, because the child that the worker registers is terminated by `stop_all` after the worker releases the lock; a **termination signal** (SIGTERM on Linux; `CTRL_BREAK_EVENT` to a process started with `CREATE_NEW_PROCESS_GROUP` on Windows) during a running Job ends the Job with `failed` `interrupted` and leaves no child; the order is checked with a fake child whose `wait` records that `terminate` was called before the watcher join, so a join-before-terminate hang fails the test by timeout.
- **Allowance** (`test_mcp_allowance.py`, Requirement 14.25): on a real temporary git repository, the checkbox change from `[ ]` and from `[-]` to `[x]` of the identified task is allowed and shows in `metadata_only_allowance` (path and task); each of a second changed line, another task's checkbox, another dirty path next to the checkbox change, an untracked file, a deleted `tasks.md`, a staged change, and a missing `task` gives `NOT STARTED:` with the paths; `repo_dirty` is true when the allowance was used.
- A Containment failure of the child (a repo with the containment hooks removed) is relayed unchanged.
- **Probe** (`test_mcp_probe.py`): `run_probe` against each Server lists exactly its own tools and no tool of the other app; against a stand-in command that prints a non-JSON line, answers `initialize` with an error, never answers, or exits early, it returns `ok` false with a named problem; `main` exits 0 on a pass and 1 on a failure; a command that does not exist fails with the message that points to the absolute-path fallback.
- Golden tests: each `plugin.json` and `mcp.json` (valid UTF-8 JSON, no BOM, the fields of Requirements 9 and 11, version equal to the `pyproject.toml` version, keyword rules, `mcp.json` lists only its own server, `autoApprove` holds only the read-only tools of its own app, no absolute path, no `${`); each `SKILL.md` (front matter, the named tools exist in the Server's tool set, the text forbids a shell, no `scripts/` folder; the `drill` skill holds the commit-before-mark step; the `drill-guards` skill holds the four verdict words verbatim, the sentence that `DID NOT RUN` is not a pass, and the rule that a layer is named only when the stored result has one); the hook file (valid JSON, trigger `PostTaskExec`, action type `agent`, the prompt names `task_promises`, `drill`, `drill_status`, `DID_NOT_RUN`, `RED RABBIT:`, the exact text `RED RABBIT: DID_NOT_RUN: task identifier unavailable`, the argument `task`, the installed server name derived from the power files, and holds no `confirm_credits`, no `reviewer` in a gate list and no instruction to run a shell); the fenced hook JSON of the Line power README, the Guard power README and `apps/guarddrill/README.md` each equals the hook file after parsing; the Line power README holds the commit-before-mark rule and never tells the user to commit after completion; the `UNVERIFIED IN A LIVE SESSION` and `BLOCKED:` texts and the `TASK_ID_SOURCE: UNPROVEN` placeholder are present exactly while `TRIALS.md` has no `passed` T10 line and the hook trial has no `passed` line (D9, D10); the Guard power folder holds no hook file.
- README: the table has the three columns and the seven features, each path exists, and no two `Its one job here` cells are equal. The probe commands in each Power README name `python -m redrabbit.mcpserver.probe`, and no README or skill mentions `--list-tools`.
- Neither power folder holds a hook or steering file.
- Scans over the new modules and tests: no `open(` without `encoding=`, no `shell=True`, no `--trust-all-tools`, no import from `apps` in `skeleton/`, no `--list-tools` anywhere, no `print(` in a Server module (the probe module is exempt, it is a client), and the static planning check against `PLANTER_OFF_LIMITS` (the declared paths of `tasks.md` and the "Edited files" table; it detects only a wrong declaration in the plan, never an actual edit of an existing file; the actual-edit check is trial T12).

### Property-based tests

Each property of the section above is one Hypothesis test, tagged with a comment of the form **Feature: wiring, Property N: <title>**. The files are `skeleton/tests/test_mcp_properties.py` (all properties) and `apps/guarddrill/tests/test_mcpserver.py` (the Guard instances of Properties 1, 2, 8 and 14).

| Property | Test | Settings | Starts a process |
|---|---|---|---|
| 1 | arguments strategy per tool; in-process `handle` after a handshake for the check phase, plus one session test that also reads standard output bytes | `max_examples=10` for the process test, `100` for the in-process test | in the process test |
| 2 | gates and `confirm_credits` strategies; Stand_In on a temporary `PATH`; in-process `handle` with a recording runner, plus the process test | `10` | yes |
| 3 | `st.binary()` plus constructed bad objects (no `jsonrpc`, bad `params`), followed by a `ping` | `10` | yes |
| 4 | ids from `st.one_of(st.text(), st.integers(), st.booleans(), st.floats(), st.none())`, methods from known and random names, all lifecycle states | `100` | no |
| 5 | session sequences against the process with a chatty child | `10` | yes |
| 6 | JSON response objects | `100` | no |
| 7 | valid `initialize` params with `st.text()` versions, and non-string versions | `100` | no |
| 8 | relative path segments under a temporary repo | `10` | uses git |
| 9 | manifests and random diff bytes in a temporary folder | `100` | no |
| 10 | the existing Drill_Record and Guard_Record strategies | `100` | no |
| 11 | argument values with shell metacharacters | `100` | no |
| 12 | a rule-based state machine over a fake child (`hypothesis.stateful`): rules register, launch, finish, poll, status of an unknown id; invariants hold at every step (one running at most, no eviction, no partial result) | `100` | no |
| 13 | generated `tasks.md` and `requirements.md` text | `100` | no |
| 14 | all Server configurations | `100` | no |
| 15 | generated envelope, id and lifecycle faults against `handle` in every state with a recording runner, plus one process test that reads standard output bytes | `100` in process, `10` for the process test | in the process test |
| 16 | generated worker counts and shutdown points over a Job table with a fake child that blocks on events; asserts the launch count, that no launch follows the Shutdown_State, and that `stop_all` leaves no live fake child | `100` | no |
| 17 | generated `tasks.md` text, the target task and a mutation (the allowed flip, or one of the refused edits); `checkbox_transition_only` is pure | `100` | no |

The in-process tests call `Server.handle` and the tool handlers with an injected runner that records any start request. This keeps the 100-example tests free of processes while the 10-example tests prove the same rules through a real Server process and its real standard output.

### Why no property test for the rest

The `plugin.json`, `mcp.json`, `SKILL.md`, hook file and README table are fixed configuration, so they are checked by golden tests (schema-style checks on a fixed file). The Driver trials need a live Kiro and are procedures, not code. The end-of-file and signal behaviour with real processes and the probe have a few fixed cases, so they are example tests.

## Open limitations

- The trigger name `PostTaskExec`, the `agent` action on that trigger and above all the mechanism that gives the hook the Task_Id are unverified until trials T10 and T6 (D9, D10). The hook is blocked until T10 passes, and may need a rewrite if the trials show a different payload.
- The Metadata_Only_Allowance refuses a `tasks.md` that git converts between LF and CRLF, and a staged checkbox change. Both refusals are safe, and the README says so.
- A hard kill of the Server itself (`SIGKILL` on Linux, `TerminateProcess` on Windows, a client that kills instead of closing standard input) runs no shutdown step and can leave a drill child running. The leftover worktrees are then named by the live list of the Repo.
- `taskkill /T` ends a process tree by process parent links; a child that detached from its parent before the kill would survive. The drill's own `run_contained` keeps its children in its tree, and the heartbeat test checks the case that matters.
- The `plant` tool's argument names (`per_promise`, `promise`, `controls`) follow the planter requirements; if the planter lane renames a flag, the late task of Requirement 5.13 is the only place that changes.
- The `wait_seconds` default of 20 is a guess until T4.
- The static planning check finds a wrong declaration in the plan only. It cannot see an edit of an existing off-limits file, and trial T12 sees only the commits of the wiring lane.
