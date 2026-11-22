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

It prints `PASS` and exactly the three Guard tools. If the command is not found, give the absolute path of the `guarddrill-mcp` script instead, for example:

```sh
python -m redrabbit.mcpserver.probe C:\Users\<you>\AppData\Roaming\Python\Python312\Scripts\guarddrill-mcp.exe
```

## Server name and trust

The server is called `red-rabbit-guard` in `mcp.json`. Once the power is installed, Kiro names it `power-red-rabbit-guard-drill-red-rabbit-guard`. A trust entry for a read-only tool has the form `@power-red-rabbit-guard-drill-red-rabbit-guard/guard_map`. The form is settled by trial T3 in `TRIALS.md`.

## Tools

| Tool | What it does | Needs `confirm_credits` |
|---|---|---|
| `guard_drill` | Replays forbidden-action and fail-open payloads against the guards of a project and starts a Job. | No. The argument is accepted and ignored. |
| `guard_drill_status` | Reads the state and the result of a Job. Auto-approved. | No |
| `guard_map` | Renders a stored drill record. Auto-approved. | No |

`guard_drill` is never auto-approved: it replays hook payloads against your own guards, so a person approves it once per session.

## Behaviour

The power starts nothing until a tool is called.

This power ships no Post_Task_Hook, because Criterion_Ids and task links exist only for the Line drill, and Guard Drill has none.

## Reference: the Line post-task hook (copy)

The Line post-task hook is in `apps/line/docs/post-task-drill.json`. The hook needs the Line power and server, and it applies only to the criteria of a Line spec task. Guard Drill owns no hook, and this folder holds no hook file.

## Driver trial results

See `TRIALS.md`. Every trial reads `not run` until the Driver records it.
