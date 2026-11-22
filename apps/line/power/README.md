# Red Rabbit Line power

This Kiro power gives an agent four tools to drill your AI coding pipeline: it plants known bugs per acceptance criterion, sends them through your gates and shows which promises each gate let through. The power starts nothing until a tool is called.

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

## Fallback: absolute path

If Kiro cannot find `redrabbit-mcp`, find the script with `where.exe redrabbit-mcp` (Windows) or `command -v redrabbit-mcp` (Linux). Put that absolute path in the `command` field of your copy of `mcp.json`, and probe the same path:

```
python -m redrabbit.mcpserver.probe <absolute path of redrabbit-mcp>
```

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

`drill_status`, `task_promises` and `map` are read-only and set to auto-approve in `mcp.json`.

## Skills

- `drill`: run a drill for a spec task or a whole spec.
- `map`: show the map of a finished drill record.

## Notes

- GitHub-URL install is documented for the IDE only. CLI V3 installs by catalog name or local path.
- Trial results are recorded in `TRIALS.md`.
