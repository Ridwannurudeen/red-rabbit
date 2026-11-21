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
