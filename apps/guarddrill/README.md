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

## Status: under construction
