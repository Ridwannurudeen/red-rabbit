# apps/guarddrill

Guard Drill drills a team's own Kiro guards: workspace hooks, agent permission rules and the git hooks layer. It replays forbidden-action attempts and fail-open probes as real Kiro hook payloads and reports, per rule, HELD (exit 2 on record) or LET THROUGH (exit 0 or 1).

The first run is an offline hook replay. It needs no Kiro login and no credits.

## Commands

Run from this folder (or with `PYTHONPATH` set to it):

```
python -m guarddrill drill ...
python -m guarddrill compare ...
python -m guarddrill live ...
```

With no subcommand, or an unknown one, the command prints a usage message that lists the three subcommands and exits with code 2.

Use an absolute path for `drill --project` until relative-path handling is fixed, because a relative path can make hook cases report DID NOT RUN and mis-rate the guard.

For `compare`, exit 0 requires at least one earlier fail-open hole, all such holes closed, no regressions or missing pairs and successful output; exit 1 covers any failed condition; exit 2 means invalid arguments or inputs.

The MCP server `guarddrill-mcp` (module `guarddrill/mcpserver.py`) serves the tools `guard_drill`, `guard_drill_status` and `guard_map`, and the Guard Drill power in `apps/guarddrill/power/` installs it.

## Reference: the Line post-task hook (copy)

The post-task drill hook is below, identical to `apps/line/docs/post-task-drill.json`. The hook needs the Line power and the Line server installed, and it applies only to the acceptance criteria of a Line spec task. Guard Drill owns no hook.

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

## Do not commit drill outputs

Drill outputs (the Guard_Record, the Guard_Map, guard paths and shim paths) may name a team's guard. They must never be committed. Write them to an output folder outside the drilled project and outside this repository.

## Layout

- `guarddrill/`: the package. `catalogue/` holds the case files, `data/` holds expected results and trial records.
- `acceptance/`: runbooks and helpers for the steps that the Driver runs by hand.
- `tests/`: the offline test suite.

## Tests

```
.venv/Scripts/python -m pytest apps/guarddrill/tests -q
```

The suite starts no `kiro-cli` process.

## Engine changes

Guard Drill makes one additive change to the Engine: an optional launcher prefix, so hook and git hook processes start inside an isolation backend. With an empty prefix (the default) both gates run the commands they ran before. `engine-exceptions.txt` lists the three files.

| File | Lines (after change) | Reason |
|---|---|---|
| `skeleton/redrabbit/gateapi.py` | 42 | New field `launcher_prefix: tuple[str, ...] = ()` on `GateContext`. |
| `skeleton/redrabbit/hookreplay.py` | 724 to 731 (the `session.run` call and its `except`) | With a prefix, start `[*launcher_prefix, *split_command(command)]` as an argument list with `command_string=False`. `SplitError` is also caught. |
| `skeleton/redrabbit/githookgate.py` | 385 to 388 (the `session.run` call) | With a prefix, start `[*launcher_prefix, *cmd]`. |

Behind a prefix, the start of the launcher proves nothing about the hook, and a launcher setup refusal exits 125 as a hook may. So both gates classify the exit only when the launcher left a completion receipt (`skeleton/redrabbit/launchreceipt.py`, Requirement 19.7 of `.kiro/specs/gates`). `isolate.py` (AppContainer) and the shared supervisor (bwrap and the census launcher) write it after the hook's own exit is known; a launcher without it gets DID_NOT_RUN.

## Status

Guard Drill runs from source and its offline suite passes. The five IDE exit-code trials are not recorded yet, so the map labels the IDE reading `per documentation, not confirmed`. The `live` subcommand is optional, starts the real `kiro-cli` and costs credits. It launches `kiro-cli chat --v3 --no-interactive ...` because kiro-cli 3.5.0 runs the V2 engine by default in headless mode, and V2 cannot load a project agent (`Mode 'guarddrill-live' not found`).
