# Guard Drill power: Driver trials

The Driver runs each trial once, by hand, in a terminal or in the IDE. No test and no Kiro session starts them. Success is read from the server's own log, never from the exit code of `kiro-cli`.

Line format:

`<trial id> | <surface: CLI V3 or IDE> | <Kiro version> | <date YYYY-MM-DD> | passed / failed / not run | <evidence>`

T1 | CLI V3 | kiro-cli 3.8.1 | 2026-12-02 | passed | installed power `red-rabbit-guard-drill` (local-path install), server in WSL Ubuntu-24.04; 3 headless sessions with `--trust-tools=kiro_powers,@power-red-rabbit-guard-drill-red-rabbit-guard/guard_map`, one `guard_map` call each on `exhibit-guard/results/before-record.json`; the server's own log holds exactly 3 lines `call tool=guard_map job=- outcome=ok` and 0 tool_error; each reply quoted `== Header ==`, `Project: before-project`; the entry that approved the calls was `kiro_powers` (see T2 and T3)
T2 | CLI V3 | kiro-cli 3.8.1 | 2026-12-02 | failed | same trust list `kiro_powers,@power-red-rabbit-guard-drill-red-rabbit-guard/guard_map`; a `guard_drill` call (not in the list) was approved by `kiro_powers`: server log `call tool=guard_drill job=35f443c24dda4dcdbc191fdd65aa6172 outcome=ok`; `kiro_powers` approved `guard_drill` too, and the `@server/tool` entry did not narrow it; without `kiro_powers` the call is denied even for a listed tool (T3), so no trust list admits `guard_map` and refuses `guard_drill` for the installed power in a non-interactive session
T3 | CLI V3 | kiro-cli 3.8.1 | 2026-12-02 | failed | server name used in the trust entries `power-red-rabbit-guard-drill-red-rabbit-guard` (`t1-commands.txt`); catalogue tool id `plugin::red-rabbit-guard-drill::tool::red-rabbit-guard::guard_map`; tool-use line `@red-rabbit-guard-drill/red-rabbit-guard/guard_map`; the permission check runs as tool `kiro_powers`, capability `power`, resource `red-rabbit-guard-drill/red-rabbit-guard/guard_map`; `--trust-tools=@power-red-rabbit-guard-drill-red-rabbit-guard/guard_map` alone and `--trust-tools=@red-rabbit-guard-drill/red-rabbit-guard/guard_map` alone were each denied ("tool permission approval is not supported in non-interactive mode. Use --trust-tools=kiro_powers"), server log 0 `guard_map` lines; workspace control server `rrg` (same WSL launcher): `--trust-tools=@rrg/guard_map`, tool id `tool::rrg::guard_map`, 1 `guard_map ok`
T4 | - | - | - | not run | -
T5 | CLI V3 | kiro-cli 3.8.1 | 2026-12-02 | passed | Guard form: live `guard_drill` on the exhibit-guard Before and After projects (WSL, `isolation.backend` bwrap, `self_test` passed) against the K2 records written by `python -m guarddrill drill` (`exhibit-guard/results/`, separate run and project copies, same day); `guard_summary` entries equal for 48 of 48 pairs on each side; totals Before 13 HELD, 28 LET THROUGH, 6 DID NOT RUN, 1 ALLOWED, After 14 HELD, 27 LET THROUGH, 6 DID NOT RUN, 1 ALLOWED; server log `guard_drill ... outcome=ok` once per session; records in `exhibit-guard/results-live/`
T6 | - | - | - | not run | -
T7 | - | - | - | not run | -
T8 | - | - | - | not run | -
T9 | CLI V3 | kiro-cli 3.8.1 | 2026-12-02 | failed | only an edited copy loaded: `kiro-cli powers install <local copy of apps/guarddrill/power>` printed `Installed power "red-rabbit-guard-drill"`; a session with nothing trusted listed `plugin::red-rabbit-guard-drill::tool::red-rabbit-guard::guard_drill`, `...::guard_drill_status`, `...::guard_map` and `plugin::red-rabbit-guard-drill::skill::drill-guards`; cross-check T1 (3 `guard_map ok` in the server log); the loaded `mcp.json` was an edited copy (`installed-mcp.json`: bare command `wsl`, no `autoApprove`); earlier sessions (`t3-guard_map-try2.out`, `try3`, `try5`) listed the skill `drill-guards` and no tool, and the cause was not saved; the shipped `mcp.json` was not shown to load (see notes)
T10 | - | - | - | not run | -
T11 | - | - | - | not run | -
T12 | - | - | - | not run | -
T13 | n/a (probe) | guarddrill 0.1.0 | 2026-12-02 | failed | the spec probes `guarddrill-mcp`; the console script `guarddrill-mcp.exe` could not start on Windows: `[WinError 4551] An Application Control policy has blocked this file`; no probe output was saved

## Notes on the 2026-12-02 run (kiro-cli 3.8.1, headless CLI V3)

- Server: the power's `mcp.json` copy started `wsl -d Ubuntu-24.04 -- <launcher>`, a two-line shell launcher that runs `python -B -m guarddrill.mcpserver` from a Linux venv with a cleared environment (the K2 recipe) and appends standard error to the server log. Hooks and guard code ran only through the drill's bwrap backend in WSL. Native Windows isolation was off and was not used.
- Only an edited copy of `mcp.json` (`installed-mcp.json`: bare command `wsl`, no `autoApprove`) was shown to load: the session with it listed the three Guard tools (`t9-listing.out`), while the earlier sessions `t3-guard_map-try2.out`, `try3` and `try5` listed only the skill and no tool. The saved evidence does not show why; no kiro.log lines were saved. The shipped `mcp.json` was not shown to load.
- `guard_drill` is meant to need a person's approval once per session. On kiro-cli 3.8.1 a headless session can only approve a power tool through `kiro_powers`, and that entry also approves `guard_drill` (T2).
- T4: the live `guard_drill` calls returned `done` inside their first call (the records span 51 and 54 seconds), so no call was held for more than 120 seconds. The stand-in `hold` trial belongs to the shared framework and was not run here.
- T6, T7, T10, T11: Line hook trials. Guard Drill ships no Post_Task_Hook.
- T12: Line wiring-lane git check.
- T8: IDE import from the GitHub URL. No IDE was used in this run.
- A Guard drill with the server on native Windows was not run. It would need native Windows isolation, which is off on this machine.
