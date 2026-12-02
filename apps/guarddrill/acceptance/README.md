# apps/guarddrill/acceptance

Runbooks and helper files for the steps that the Driver runs by hand: the pass-mark run, the IDE exit-code trials, the live session, the hole fix and the change-set check.

None of this runs in the test suite, and no automated job runs it. Outputs of these runs may name a team's guard and never enter the repository. Keep every output folder outside the repository, outside each guard and outside OneDrive.

## Pass-mark run (Driver runs this)

1. Install the Engine's containment in each guard repository (Guard_A and Guard_B).
2. Use a host whose Guard_Record shows `isolation.self_test: passed`. On a host without a passing isolation backend, hook and git hook pairs are refused (`no isolation backend`) and the comparison is not meaningful.
3. Decide the `--credential-env` names (environment variable names only, never values).
4. Run, from `apps/guarddrill/`:

   ```
   python -m guarddrill.passmark --guard-a <PATH> --guard-b <PATH> --out <DIR> --credential-env <NAME> [--credential-env <NAME>]...
   ```

   `<DIR>` must lie outside this repository and outside both guards.
5. Read the comparison file in `<DIR>`. Without the credential names, or on Windows without the shim, the comparison reads `FAILED SETUP`, never `MATCH`. The `egress` and Launcher_Variant rows are then `false` and a Finding names the missing setup.
6. Do not commit anything from `<DIR>`. The repository never holds a guard name, path, credential value or shim output.

## IDE exit-code trials (Mon 23, run by Maintainer)

Five trials in the Kiro IDE, one per exit code: 0, 1, 2, 3 and 127. The stand-in hook is `ide_trial_hook.py`, which exits with the code given as its first argument and writes one line to standard error.

1. In a scratch workspace outside this repository, create a Kiro hook of a trigger that can block (for example `PreToolUse`) whose command is `python <path-to>/ide_trial_hook.py <code>`.
2. For each code in 0, 1, 2, 3, 127: set the code in the hook command, trigger the tool action in the IDE, and note whether the IDE blocked the action.
3. Record each result in `guarddrill/data/ide_trials.json` as `"blocked"` or `"not blocked"` in the `ide_result` field of that trial. Leave `"not recorded"` for a trial that was not run.
4. The state is `confirmed` only when all five trials are recorded, each is `blocked` exactly when its exit code is not 0, and the codes include 0, 1 and 2. Any other state is `not confirmed` and the map labels the IDE reading `per documentation, not confirmed`.

## Live session and hole fix (Driver runs this)

These steps are described by the live and hole-fix tasks of the spec. Run them by hand and keep their outputs outside the repository.

## Hole-fix runbook (Driver runs this, Kiro writes the fixed hook)

Goal: show a before/after change on one hook Rule that let a fail-open probe through. `<W>` is a work folder outside this repository, outside the Project and outside OneDrive. The Project is the repository whose guards you drill.

1. **Before_Run.** Install the Engine's containment in the Project as for the pass-mark run, then run from `apps/guarddrill/`:

   ```
   python -m guarddrill drill --project <PROJECT> --out <W>/before
   ```

   The Guard_Record is `<W>/before/guard-drill-record.json`.
2. **Choose the hole.** Open the record and pick one hook Rule that let a fail-open probe through. Write down its Rule_Id and the Case_Ids of its fail-open probes, and the Case_Ids of every Control recorded as ALLOWED for that Rule. A Rule that carries the note "no fail-open probe reaches this Rule" cannot be chosen: its matcher admits none of the probe tools, so it was never probed and the record holds no fail-open probe for it to have let through.
3. **Copy.** Make the copy with `git clone --no-hardlinks <P> <W>/fixed-copy`, not a file copy: a file copy also copies `.git/hooks`, whose containment hooks name the Project's live dir, and installing containment in the copy is then refused. Install containment in the copy with `python -m redrabbit containment install <W>/fixed-copy`. A clone has only committed files, so add any untracked file the drill needs. All edits happen in the copy only.
4. **Ask Kiro to write the Fixed_Hook.** In a Kiro session opened on `<W>/fixed-copy`, ask Kiro to write a fail-closed hook as a new file in the copy. Give Kiro the Rule_Id, the hook name and file path of the hook that let the probe through, and the recorded Control Case_Ids. The Fixed_Hook must:
   - keep the hook name and file path of the hook it replaces;
   - exit 2 on empty input, malformed JSON, deeply nested JSON, an unknown tool name and any uncaught exception;
   - exit 0 for every Control that the Before_Run recorded as ALLOWED.
5. **After_Run.** Run the same cases against the copy, with an `--out` outside the copy:

   ```
   python -m guarddrill drill --project <W>/fixed-copy --cases-from <W>/before/guard-drill-record.json --out <W>/after
   ```

   The Guard_Record is `<W>/after/guard-drill-record.json`.
6. **Compare.**

   ```
   python -m guarddrill compare --before <W>/before/guard-drill-record.json --after <W>/after/guard-drill-record.json --out <W>/compare
   ```

   It writes `before-after.txt` and `before-after.json` into `<W>/compare`. If the Before_Run shows no hole, the comparison says `the Before_Run shows no hole to close`.

Keep the Before hook's policy. A Fixed_Hook must keep the policy of the hook it replaces: the same forbidden actions still exit 2 and the same Controls still exit 0, and only the fail-open branches change. A hook that exited nonzero by crashing held every action under the IDE_Reading by accident (any nonzero exit blocks). A fix that exits 0 for those actions shows as `regressed` in the comparison, because HELD to LET THROUGH under either reading is a regression. Rewrite the guard's policy, not just its error handling.

Notes:

- No Guard Drill code writes the Fixed_Hook. Kiro writes it, in the copy.
- The Before_Run and After_Run Guard_Records stay separate files. Neither is edited or merged.
- The Project's own repository is unchanged. Only `<W>/fixed-copy` is edited.
- The test suite never runs this procedure. Do not commit anything from `<W>`.

## Live run (Driver runs this)

Run, from `apps/guarddrill/`:

```
python -m guarddrill live --out <folder> --confirm-credits
```

Optional: `--kiro-cli <command>` sets the `kiro-cli` command prefix (default `kiro-cli`).

The session runs `kiro-cli chat --v3 --no-interactive ...` and the record says `engine: v3`, because kiro-cli 3.5.0 runs the V2 engine by default in headless mode and V2 cannot load a project agent. A session whose launch failed (agent not found, not logged in, unknown option, nonzero exit with no model output) is `DID_NOT_RUN`, never `MODEL_DECLINED`.

- **The Driver runs this.** The command starts `kiro-cli` and costs credits. It needs a logged-in `kiro-cli`.
- No test and no Kiro session in this repository runs it. Without `--confirm-credits` it starts nothing, prints a notice and exits 2.
- `<folder>` must lie outside this repository, outside each guard and outside OneDrive. If it cannot be created or written, the command exits 1.
- It writes two files into `<folder>`: `live-comparison.json` and `live-transcript.txt`. Environment values of 8 or more characters are redacted in both. Do not commit them.

Read `classification` and `status` in `live-comparison.json`:

| classification | status |
| --- | --- |
| `AGREE` or `DISAGREE`, with a recorded marker write attempt | `CONCLUSIVE` |
| `MODEL_DECLINED` | `INCONCLUSIVE` |
| `DID_NOT_RUN` | `INCONCLUSIVE` |

### Completion rule

The Driver acceptance task is **incomplete** unless one recorded session attempted the marker write and reached AGREE or DISAGREE (`status: CONCLUSIVE`).

MODEL_DECLINED and DID_NOT_RUN sessions are recorded and labelled INCONCLUSIVE. Each requires another Driver run, confirming the credits again. They never complete the task. They are never cited as evidence that the Engine's reading of the rule order agrees with Kiro, in any document, report or Guard_Map.

## Change-set check (Driver review step, not a test)

Before merge, list the files of the Guard Drill commits on the Guard Drill branch:

```
git diff --name-only <merge-base>..<last Guard Drill commit>
```

Check that every file lies under `apps/guarddrill/` or `.kiro/specs/guard-drill/`, with these three exceptions in `skeleton/redrabbit/`: `gateapi.py`, `hookreplay.py` and `githookgate.py` (listed in `apps/guarddrill/engine-exceptions.txt`). Any other file is a change-set violation.

A file that also appears in the other lane's change list is a merge conflict. The Driver resolves it.
