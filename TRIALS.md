# Trials

The Driver runs each surface trial by hand, in a terminal or in the Kiro IDE. A trial row reads "not yet run" until the Driver records it with a date and a Kiro version. The one-line summaries below point to the full evidence, which lives in `apps/line/power/TRIALS.md` (Line power) and `apps/guarddrill/power/TRIALS.md` (Guard Drill power).

## Run

| Trial | Status |
|---|---|
| T1 | passed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25), Line workspace server only: 3 `map` calls ok, 0 `map` tool_error in the server's own log. Guard power: passed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02), installed power, edited copy only, 3 `guard_map` calls ok in the server's own log; the approving trust entry was `kiro_powers` |
| T2 | passed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25), Line workspace server only: trust `@rr/map` only, `task_promises` denied before execution, zero calls in the server's own log. Guard power: failed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02): with `kiro_powers` trusted, an untrusted `guard_drill` call ran (server log `guard_drill ... outcome=ok`) |
| T10 | failed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25): the task identifier oracle did not prove the task ID, so automatic post-task drilling stays blocked; no IDE result |
| T3 | Guard power: failed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02): installed server `power-red-rabbit-guard-drill-red-rabbit-guard`, tool id `plugin::red-rabbit-guard-drill::tool::red-rabbit-guard::guard_map`; the trust entry `@power-red-rabbit-guard-drill-red-rabbit-guard/guard_map` alone did not approve the call (0 lines in the server log); Line power not covered here |
| T5 | Guard form: passed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02): live `guard_drill` summaries equal the `python -m guarddrill drill` K2 records, 48 of 48 pairs Before and After, bwrap backend in WSL; Line form not covered here |
| T9 | Guard power: failed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02): only an edited copy of the power (bare command `wsl`, no `autoApprove`) loaded and listed `plugin::red-rabbit-guard-drill::tool::red-rabbit-guard::{guard_drill,guard_drill_status,guard_map}` (`t9-listing.out`); the shipped files were not shown to load; Line power not covered here |
| T12 | passed (git 2.54.0.windows.1, 2026-11-25) for the original committed wiring HEAD d833d365 against base 56090d19: 66 paths, NO LISTED PATH; pre-merge committed wiring only, excludes main and later uncommitted integration fixes |
| T13 | Guard server: failed (guarddrill 0.1.0, 2026-12-02): the spec probes `guarddrill-mcp`, and the Windows console script `guarddrill-mcp.exe` was blocked by Application Control (`[WinError 4551]`); no probe output was saved; Line server not covered here |

## Planned, not run yet

For Guard Drill, T4, T6, T7, T8, T10, T11 and T12 stay not run on 2026-12-02; the reasons are in `apps/guarddrill/power/TRIALS.md`.

| Trial | Status |
|---|---|
| T4 | not yet run |
| T6 | not yet run |
| T7 | not yet run |
| T8 | not yet run |
| T11 | not yet run |
