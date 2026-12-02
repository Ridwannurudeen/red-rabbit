# Trials

The Driver runs each surface trial by hand, in a terminal or in the Kiro IDE. A trial row reads "not yet run" until the Driver records it with a date and a Kiro version. The one-line summaries below point to the full evidence, which lives in `apps/line/power/TRIALS.md` (Line power) and `apps/guarddrill/power/TRIALS.md` (Guard Drill power).

## Run

| Trial | Status |
|---|---|
| T1 | passed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25), Line workspace server only: 3 `map` calls ok, 0 `map` tool_error in the server's own log; Guard equivalent trials and installed Powers not verified |
| T2 | passed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25), Line workspace server only: trust `@rr/map` only, `task_promises` denied before execution, zero calls in the server's own log; Guard equivalent trials and installed Powers not verified |
| T10 | failed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25): the task identifier oracle did not prove the task ID, so automatic post-task drilling stays blocked; no IDE result |
| T12 | passed (git 2.54.0.windows.1, 2026-11-25) for the original committed wiring HEAD d833d365 against base 56090d19: 66 paths, NO LISTED PATH; pre-merge committed wiring only, excludes main and later uncommitted integration fixes |

## Planned, not run yet

| Trial | Status |
|---|---|
| T3 | not yet run |
| T4 | not yet run |
| T5 | not yet run |
| T6 | not yet run |
| T7 | not yet run |
| T8 | not yet run |
| T9 | not yet run |
| T11 | not yet run |
| T13 | not yet run |
