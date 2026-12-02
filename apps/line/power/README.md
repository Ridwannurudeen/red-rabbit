# Red Rabbit Line power

This Kiro power gives an agent four tools to drill your AI coding pipeline: it plants candidate changes (rabbits) per acceptance criterion, sends them through your gates and shows which promises each gate let through. The power starts nothing until a tool is called.

## Prerequisites

- Python 3.12 on the `PATH`.
- This repository on disk. Below, `<path>` is its folder.
- Git.

## Install

Windows 11 (PowerShell):

```
python -m pip install --user <path>\skeleton
```

Linux:

```
python -m pip install --user <path>/skeleton
```

The `redrabbit-mcp` script lands in the user Scripts folder (Windows) or `~/.local/bin` (Linux). On Windows, restart Kiro after the install so that it inherits the new `PATH`.

## Check the install

Run the Handshake_Probe. It sends `initialize` and `tools/list` to the server and prints the tool names. It exits non-zero on any failure.

```
python -m redrabbit.mcpserver.probe redrabbit-mcp
```

## Fallback: PATH

If Kiro cannot find the script, put the script's folder first on `PATH`. On kiro-cli 3.8.1 a `command` that holds `/` or `\` loaded no server (`t3c-abs.out`), so keep the bare command in `mcp.json`. If Application Control blocks the script (`[WinError 4551]`), use a `.cmd` shim on `PATH` that runs `python -I -m redrabbit.mcpserver`.

## Installed server name

Kiro renames the server on install to `power-red-rabbit-line-red-rabbit`. Use this name in your trust settings: add `power-red-rabbit-line-red-rabbit` to the trusted servers if your Kiro asks for trust.

## Tools

| Tool | What it does | Needs `confirm_credits` |
|---|---|---|
| `drill` | Starts a drill job and waits briefly. | Yes, when the `reviewer` gate is among `gates` (the default gate list includes it). |
| `drill_status` | Reads the state of a drill job. | No |
| `task_promises` | Lists the Criterion_Ids that a spec task promises. | No |
| `map` | Shows the promise map of a drill record. | No |

`plant` is listed only when the planter module is installed, and it always needs `confirm_credits`.

No tool is auto-approved. Headless 3.8.1 approves power tools only via `--trust-tools=kiro_powers`, which approves every tool, including `drill` and `plant`. Per-tool entries are denied.

## Skills

- `drill`: run a drill for a spec task or a whole spec.
- `map`: show the map of a finished drill record.

## Post-task hook

BLOCKED: task identifier unproven, UNVERIFIED IN A LIVE SESSION. The hook below is not presented as working.

The Power itself holds no hook. The hook is one file that you copy into your project.

- Trigger: `PostTaskExec` (UNVERIFIED IN A LIVE SESSION)
- Action type: `agent` (UNVERIFIED IN A LIVE SESSION)
- The hook prompt carries the placeholder `TASK_ID_SOURCE: UNPROVEN` until trial T10 proves how the hook agent learns the id of the finished task. Without the id, the hook replies `RED RABBIT: DID_NOT_RUN: task identifier unavailable`.

<!-- post-task-hook:begin -->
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
<!-- post-task-hook:end -->

Copy it into `.kiro/hooks/` (PowerShell):

```powershell
New-Item -ItemType Directory -Force .kiro\hooks | Out-Null
Copy-Item apps\line\docs\post-task-drill.json .kiro\hooks\post-task-drill.json
```

Copy it into `.kiro/hooks/` (Linux):

```sh
mkdir -p .kiro/hooks && cp apps/line/docs/post-task-drill.json .kiro/hooks/post-task-drill.json
```

### Commit before you mark the task complete

The hook fires after the task is marked complete, and the drill plants its rabbits at `HEAD`. Commit the implementation changes of a task before you mark the task complete, so that the drilled code is the code of the task.

`require_clean` refuses any uncommitted change, with one exception: the checkbox line of the identified task in that spec's `tasks.md`, changed from `[ ]` or `[-]` to `[x]` with nothing else changed. The result then names it in `metadata_only_allowance`.

## Notes

- GitHub-URL install is documented for the IDE only. CLI V3 installs by catalog name or local path.
- Trial results are recorded in `TRIALS.md`.
