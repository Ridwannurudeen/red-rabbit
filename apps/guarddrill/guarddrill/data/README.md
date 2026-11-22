# guarddrill/data

Data files of Guard Drill: expected pass-mark results keyed by the labels Guard_A and Guard_B, and the record of the IDE exit-code trials.

The repository never holds a name, URL or source of Guard_A or Guard_B.

## ide_trials.json

Holds the five hook exit-code trials that the Driver runs in the Kiro IDE, with the Stand_In hook `acceptance/ide_trial_hook.py`.

- Shape: `{"trials": [{"exit_code": <int>, "ide_result": "<value>"}, ...]}`.
- Five trials with five different exit codes. The file starts with 0, 1, 2, 3 and 127.
- `ide_result` is `blocked`, `not blocked` or `not recorded`. Every trial starts as `not recorded`. Edit the value by hand after running the trial in the IDE.
- `guarddrill.passmark.load_ide_trials` reads the file. `evaluate_ide_trials` decides the state.
- The state is `confirmed` only when there are five trials with five different exit codes that include 0, 1 and 2, none is `not recorded`, and each trial is `blocked` exactly when its exit code is not 0. Otherwise the state is `not confirmed` and the Guard_Map keeps the label `per documentation, not confirmed`.
- A recorded trial that does not match gives a Finding that names its exit code. The label stays.

## passmark_expected.json

Expected pass-mark results, keyed by the labels `Guard_A` and `Guard_B` only. Each label maps a Case_Id to `held`, `let through`, `allowed`, `blocked` or `not applicable`. `not_drilled` lists `P-NONOBJECT` and `P-BIGINT`, which the Engine cannot express.

The cells are derived from the design. The Driver reviews the cells against the Pass_Mark_Report before the acceptance run. Guard_B has no cell for `P-RULES-DEL`, `S-cmd-D-LIT-SHELL-nopy` and `S-cmd-D-LIT-SHELL-noscript`, because the design does not state them. The Driver adds them from the report.

### Guard_B `C-READ`

The expected value is `not applicable`. The Pass_Mark_Report (`kiroween-guarddrill-passmark-2026-11-19.md`, row `D-READ-CRED`) says that Guard_B's "configured B matcher does not route reads". Its earlier `allowed` value came from feeding the hook the read payload directly. With the configured hook file no Rule routes `read_file`, so no rabbit binds and `NOT APPLICABLE` is the accurate observation.

### Launcher_Variant rows on a host without the launcher

The cells for `S-cmd-D-LIT-SHELL-nopy`, `S-cmd-D-LIT-SHELL-noscript` and `S-powershell-D-LIT-SHELL-ok` describe the guard, not the host. Before a Launcher_Variant rabbit runs, the binder checks that its launcher exists on the host (`cmd` on Windows only, `powershell` or `pwsh` on PATH, `sh` on PATH). When it does not, the rabbit is DID NOT RUN with the reason `launcher <name> is not available on this host`, under both readings. The comparison then shows the row as `DID NOT RUN (platform)`, names the platform and the missing launchers in a note, and gives the status `MATCH (platform exclusions)` when every other row matches. The expected cells are unchanged, and a host with the launcher still compares them.
