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

The MCP server `guarddrill-mcp` (module `guarddrill/mcpserver.py`) serves the tools `guard_drill`, `guard_drill_status` and `guard_map`, and the Guard Drill power in `apps/guarddrill/power/` installs it.

## Reference: the Line post-task hook (copy)

The post-task drill hook lives in `apps/line/docs/post-task-drill.json`. Copy it from there. The hook needs the Line power and the Line server installed, and it applies only to the acceptance criteria of a Line spec task. Guard Drill owns no hook.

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

## Status

Guard Drill runs from source and its offline suite passes. The five IDE exit-code trials are not recorded yet, so the map labels the IDE reading `per documentation, not confirmed`. The `live` subcommand is optional, starts the real `kiro-cli` and costs credits. It launches `kiro-cli chat --v3 --no-interactive ...` because kiro-cli 3.5.0 runs the V2 engine by default in headless mode, and V2 cannot load a project agent (`Mode 'guarddrill-live' not found`).
