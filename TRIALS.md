# Trials

The Driver runs each surface trial by hand, in a terminal or in the Kiro IDE. A trial row reads "not yet run" until the Driver records it with a date and a Kiro version. The one-line summaries below point to the full evidence, which lives in `apps/line/power/TRIALS.md` (Line power) and `apps/guarddrill/power/TRIALS.md` (Guard Drill power).

## Run

| Trial | Status |
|---|---|
| T1 | passed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25), Line workspace server only: 3 `map` calls ok, 0 `map` tool_error in the server's own log. Line installed power: passed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02), 3 `map` calls ok, 0 tool_error, but only from an edited copy of the power (see T9) and only with `kiro_powers` in the trust list. Guard power: passed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02), installed power, edited copy only, 3 `guard_map` calls ok in the server's own log; the approving trust entry was `kiro_powers` |
| T2 | passed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25), Line workspace server only: trust `@rr/map` only, `task_promises` denied before execution, zero calls in the server's own log. Line installed power: failed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02): with `kiro_powers,@power-red-rabbit-line-red-rabbit/map` the untrusted `task_promises` ran (1 tool_error line in the server's log); without `kiro_powers` every power tool is denied, `map` included. Guard power: failed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02): with `kiro_powers` trusted, an untrusted `guard_drill` call ran (server log `guard_drill ... outcome=ok`) |
| T3 | failed for the Line installed power on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02): `@power-red-rabbit-line-red-rabbit/map` alone admits no call; recorded forms `plugin::red-rabbit-line::tool::red-rabbit::map`, `@red-rabbit-line/red-rabbit/map`, consent server `power-red-rabbit-line-red-rabbit`; workspace form `tool::rr::map`. Guard power: failed (same version and date): installed server `power-red-rabbit-guard-drill-red-rabbit-guard`, tool id `plugin::red-rabbit-guard-drill::tool::red-rabbit-guard::guard_map`; the trust entry `@power-red-rabbit-guard-drill-red-rabbit-guard/guard_map` alone did not approve the call (0 lines in the server log) |
| T4 | passed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02), Part A only: stand-in `hold` 150 s survived (1 `hold` ok in the server's log, `held 150` returned, 164 s elapsed per the session store); Part B (`drill` on sample B) and the IDE not run |
| T5 | Guard form: passed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02): live `guard_drill` summaries equal the `python -m guarddrill drill` K2 records, 48 of 48 pairs Before and After, bwrap backend in WSL |
| T9 | passed on headless CLI V3 (kiro-cli 3.8.1, 2026-12-02, round 2) for the shipped files of both powers, after the `autoApprove` entries were deleted: `kiro-cli powers install` of the unedited `apps/line/power` and `apps/guarddrill/power` folders, bare commands `redrabbit-mcp` and `guarddrill-mcp` resolved to `.cmd` shims on `PATH` (the pip `.exe` launchers are blocked, see T13), `--trust-tools=kiro_powers`: the Line session listed `drill`, `drill_status`, `map`, `plant`, `task_promises` and one `map` call returned `Red Rabbit promise map` (server log: `call tool=map ... outcome=ok`); the Guard session listed `guard_drill`, `guard_drill_status`, `guard_map` and one `guard_map` call returned (server log: `call tool=guard_map ... outcome=ok`). Before the fix both shipped folders failed: the Line shipped copy listed no tools (`t9-shipped.out`, round 1), and without `autoApprove` the copy listed 5 tools and `map` returned ok (`t9.out`); an absolute `command` listed no tools (`t3c-abs.out`); the Guard shipped files were never shown to load |
| T10 | failed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25): the task identifier oracle did not prove the task ID, so automatic post-task drilling stays blocked; no IDE result |
| T12 | passed (git 2.54.0.windows.1, 2026-11-25) for the original committed wiring HEAD d833d365 against base 56090d19: 66 paths, NO LISTED PATH; pre-merge committed wiring only, excludes main and later uncommitted integration fixes |
| T13 | failed for the Line server (redrabbit 0.1.0, 2026-12-02): Windows Application Control blocks the pip-generated `redrabbit-mcp.exe` (WinError 4551); the same server started as `python -I -m redrabbit.mcpserver` from a cmd shim passes the probe with 5 tools. Guard server: failed (guarddrill 0.1.0, 2026-12-02): the spec probes `guarddrill-mcp`, and the Windows console script `guarddrill-mcp.exe` was blocked by Application Control (`[WinError 4551]`); no probe output was saved |

## Planned, not run yet

For Guard Drill, T4, T6, T7, T8, T10, T11 and T12 stay not run on 2026-12-02; the reasons are in `apps/guarddrill/power/TRIALS.md`.

| Trial | Status |
|---|---|
| T6 | not yet run: needs the Task_Id source that T10 did not prove |
| T7 | not yet run: needs the Task_Id source that T10 did not prove |
| T8 | not yet run: IDE import from the GitHub URL; no IDE run and the repository is not public |
| T11 | not yet run: needs the Task_Id source that T10 did not prove |
