# apps/line

Application 1: the slice drill. It plants known-bad changes (rabbits), one per acceptance criterion of a Kiro spec, in throwaway git worktrees and reports which of a project's gates caught each one.

The code lives in the engine, not in this folder. The commands are `python -m redrabbit drill` and `python -m redrabbit render` (see `skeleton/redrabbit/drillcmd.py` and the root `README.md`). The gates are the example tests, the full test suite and a headless Kiro reviewer agent on Kiro's V3 engine.

## Contents

- `acceptance-sample-b/`: the rabbit set of one acceptance run (five diffs, `rabbits.json`), the drill record and the maps that run wrote. It shows the input format.

## Status

The drill runs from source. It is not yet packaged as a Kiro power. You supply the diffs; nothing plants them for you.