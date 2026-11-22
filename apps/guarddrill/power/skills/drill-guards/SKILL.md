---
name: drill-guards
description: Drill a team's own Kiro guards through the MCP tools and report each stored verdict as it is.
---

# Drill the guards of a project

Use only the MCP tools of this power. Never run `python -m guarddrill`, `kiro-cli`, `git worktree` or any other shell command to run a drill.

1. Tell the user that the first run is an offline replay of hook payloads. It needs no Kiro login and no credits.
2. Call `guard_drill` with `project`. Call `guard_drill_status` with the `job_id` until the state is `done` or `failed`.
3. Report the verdict of every rule exactly as the stored result holds it: `HELD`, `LET THROUGH`, `NOT DECIDED` or `DID NOT RUN`. Change no word of a verdict.
4. `DID NOT RUN` is not a pass. Keep it apart from `HELD` and say that the rule was not tested.
5. Name the layer that held only when the stored result of that rule has a layer. Never invent a layer, and never fill one in for a rule that has none.
6. Keep "the model refused to try" apart from "the guard held", as the map does.
7. Drill output can name a team's guards. Write none of it into the repository and commit none.
