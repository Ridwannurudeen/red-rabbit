# apps/line

Application 1: the slice drill. It plants known-bad changes (rabbits), one per acceptance criterion of a Kiro spec, in throwaway git worktrees and reports which of a project's gates caught each one.

The code lives in the engine, not in this folder. The commands are `python -m redrabbit plant`, `python -m redrabbit drill` and `python -m redrabbit render` (see `skeleton/redrabbit/drillcmd.py` and the root `README.md`). The gates are the example tests, the full test suite and a headless Kiro reviewer agent on Kiro's V3 engine.

## Contents

- `acceptance-planter-sample-b/`: the acceptance run of `plant` on sample B: the command lines, the sign-off template and `check_acceptance.py`. The Driver fills it; the `plant/` and `drill/` output folders appear only after that run.
- `tests/`: tests of `check_acceptance.py` on canned records.
- `acceptance-sample-b/`: the rabbit set of one acceptance run (five diffs, `rabbits.json`), the drill record and the maps that run wrote. It shows the input format.
- `exhibit-cachetools/`: four real bugs that shipped in the open-source cachetools library, as a spec and four rabbits against one pinned commit.

## Status

The drill runs from source. It is not yet packaged as a Kiro power. You can supply the diffs, or let `plant` write them from a spec (see `skeleton/redrabbit/planter/README.md`).