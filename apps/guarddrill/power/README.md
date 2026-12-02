# Guard Drill power

This power drills a team's own Kiro guards (workspace hooks, agent permission rules and the git hooks layer) through an MCP server. It packages the `guarddrill-mcp` server and the skill `drill-guards`.

## Prerequisites

- Python 3.12 and git.
- `kiro-cli` is not needed for the first run, which is an offline replay of hook payloads. It is needed only for an optional live run with the real agent.

## Install

Windows (PowerShell):

```powershell
python -m pip install --user -e skeleton
python -m pip install --user -e apps/guarddrill
```

Linux:

```sh
python -m pip install --user -e skeleton
python -m pip install --user -e apps/guarddrill
```

## Check the install

Run the Handshake_Probe. It starts the server, sends the handshake and lists the tools:

```sh
python -m redrabbit.mcpserver.probe guarddrill-mcp
```

It prints `PASS` and exactly the three Guard tools.

If Kiro cannot find the script, put the script's folder first on `PATH`. On kiro-cli 3.8.1 a `command` that holds `/` or `\` loaded no server (`t3c-abs.out`), so keep the bare command in `mcp.json`. If Application Control blocks the script (`[WinError 4551]`), use a `.cmd` shim on `PATH` that runs `python -I -m guarddrill.mcpserver`.

## Server name and trust

The server is called `red-rabbit-guard` in `mcp.json`. The 2026-12-02 trials used the trust-entry name `power-red-rabbit-guard-drill-red-rabbit-guard`. On kiro-cli 3.8.1 (trial T3 in `TRIALS.md`, 2026-12-02) the session lists the tools as `plugin::red-rabbit-guard-drill::tool::red-rabbit-guard::<tool>` and shows each call as `@red-rabbit-guard-drill/red-rabbit-guard/<tool>`. The trust entry `@power-red-rabbit-guard-drill-red-rabbit-guard/guard_map` alone did not approve a call in a headless session. Only `--trust-tools=kiro_powers` did, and that entry approved `guard_drill` too (trial T2 failed).

On kiro-cli 3.8.1 the shipped `mcp.json` (bare command `guarddrill-mcp`, no `autoApprove`) installed by local path, with a `.cmd` shim on `PATH`, listed the three Guard tools and served one `guard_map` call (trial T9, round 2, `TRIALS.md`). The 2026-12-02 round 1 trials used an edited copy with the command `wsl`; the earlier sessions listed only the skill and no tool (`t3-guard_map-try2.out`, `try3`, `try5`) and the cause was not saved.

## Tools

| Tool | What it does | Needs `confirm_credits` |
|---|---|---|
| `guard_drill` | Replays forbidden-action and fail-open payloads against the guards of a project and starts a Job. | No. The argument is accepted and ignored. |
| `guard_drill_status` | Reads the state and the result of a Job. | No |
| `guard_map` | Renders a stored drill record. | No |

No tool is auto-approved. Headless 3.8.1 approves power tools only via `--trust-tools=kiro_powers`, which approves every tool, including `guard_drill`. Per-tool entries are denied.

## Behaviour

The power starts nothing until a tool is called.

This power ships no Post_Task_Hook, because Criterion_Ids and task links exist only for the Line drill, and Guard Drill has none.

## Reference: the Line post-task hook (copy)

The Line post-task hook is below, identical to `apps/line/docs/post-task-drill.json`. The hook needs the Line power and server, and it applies only to the criteria of a Line spec task. Guard Drill owns no hook, and this folder holds no hook file.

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

## Driver trial results

See `TRIALS.md`. Every trial reads `not run` until the Driver records it.
