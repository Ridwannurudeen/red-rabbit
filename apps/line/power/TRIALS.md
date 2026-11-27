# Driver trials (Line power)

Line format: `<trial> | <surface> | <Kiro version> | <date> | <passed, failed or not run> | <evidence>`

T1 | CLI V3 | kiro-cli 3.5.0 | 2026-11-25 | passed | workspace server `rr` (absolute cmd shim launching the existing venv module); trust set to `@rr/map`; the server's own log shows exactly 3 `map` calls with outcome ok and 0 `map` calls with outcome tool_error; one separate initial non-map protocol_error is not a map result; result not inferred from exit code; Line workspace result only, Guard equivalent trials and installed Powers not verified
T2 | CLI V3 | kiro-cli 3.5.0 | 2026-11-25 | passed | trust set to `@rr/map` only; the attempted `task_promises` call was denied before execution (approval was unavailable in non-interactive mode; the server was never called; the transcript said the permission request failed before anyone answered it, and the denial was the test oracle); the server's own log contains zero `task_promises` calls; Line workspace result only, Guard equivalent trials and installed Powers not verified
T3 | - | - | - | not run | -
T4 | - | - | - | not run | -
T5 | - | - | - | not run | -
T6 | - | - | - | not run | -
T7 | - | - | - | not run | -
T8 | - | - | - | not run | -
T9 | - | - | - | not run | -
T10 | CLI V3 | kiro-cli 3.5.0 | 2026-11-25 | failed | three spec-mode runs fired PostTaskExec (payload: session_id, hook_event_name, cwd, spec_name, task_name, task_success); TASK_ID_CANDIDATE task2 none, task3 none, task4 the full task title (numbered, with its description), not the literal id; no id inferred; TASK_ID_SOURCE: UNPROVEN, hook stays BLOCKED; T6, T7, T11 not run; interactive CLI and IDE untested
T11 | - | - | - | not run | -
T12 | n/a (git) | git 2.54.0.windows.1 | 2026-11-25 | passed | original committed wiring HEAD d833d365ca192ce4bc97f2f457b69346f7f9aa46 against base 56090d19025e03228f1bec2e83db880c60e6944e: 66 changed paths, NO LISTED PATH; sees the pre-merge committed wiring only and excludes main and the subsequent uncommitted integration fixes; says nothing about the current whole merged tree
T13 | - | - | - | not run | -
