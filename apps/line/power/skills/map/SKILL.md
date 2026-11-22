---
name: map
description: Read a finished Red Rabbit drill record with the map tool and show the promise map without running anything.
---

# Map

Use the MCP tools of the `red-rabbit` server only. Never run `python -m redrabbit`, `kiro-cli`, `git worktree` or any other shell command. Write no drill output into the repository.

## Steps

1. Ask the user for the absolute path of the `drill-record.json` file if it is not known.
2. Call `map` with `record` set to that path. The tool reads the file, writes nothing and starts nothing.
3. Show the returned text map as it is. Change no verdict word.
4. When the tool answers with an error, report the error text and the file name. Report the map as `DID_NOT_RUN` with that reason, never as a pass.
5. When the user wants a new drill, use the `drill` skill instead.
