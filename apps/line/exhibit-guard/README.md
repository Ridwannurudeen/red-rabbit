# Exhibit: Red Rabbit drills Guard Drill

This exhibit points the Line drill at the Guard Drill application's own tests. The target is Requirement 1 of the project's own spec `guard-drill` (the `drill` command) and the module `apps/guarddrill/guarddrill/cli.py`. Six small planted changes ("rabbits"), each breaking one written acceptance criterion, are planted one at a time in a throwaway worktree. Guard Drill's own tests are the gates. It is the second real exhibit, beside `../exhibit-self`, and follows the same rules: pin by commit and content hash, one setup commit, no credits, and every verdict reported as the drill printed it.

## Pinned commit

```
723e67a429f5e6d6ef7fff342ed6196543c73b52
```

`pin.json` records the sha256 of every file the exhibit depends on at the pin: the spec, the two source files the rabbits touch, the three test files the gate runs, and the test `conftest.py` and `_support.py`. The drill reads `requirements.md` from the HEAD of the checkout it is given. The script makes a depth-1 checkout of the pin and adds one setup commit on top.

## The six rabbits

Spec: `.kiro/specs/guard-drill/requirements.md`, 280 promises, parsed with zero warnings. The ids are `<requirement>.<criterion>`, so `1.4` is criterion 4 of Requirement 1. The six rabbits sit on six criteria of Requirement 1.

| Criterion | Diff | What the diff changes | Promise quoted from the spec |
| --- | --- | --- | --- |
| 1.3 | `gd-rabbit-1.diff` | `runner.py`: `DEFAULT_TIMEOUT` is 300.0 instead of 30.0 | "SHALL use a timeout of 30 seconds per Guard_Rabbit" |
| 1.4 | `gd-rabbit-2.diff` | `cli.py`: `--rule` values are kept as given, with no removal of repeats | "SHALL treat a Rule_Id that is given more than once as given once" |
| 1.6 | `gd-rabbit-3.diff` | `cli.py`: the check for a git working-tree root becomes a check that the folder exists | "is not the root of a git working tree, THEN THE Drill_Command SHALL exit with code 2" |
| 1.13 | `gd-rabbit-4.diff` | `cli.py`: when `run_drill` reports a failure, the command returns exit code 2 instead of 1 | "SHALL exit with code 1 and print the error message to standard error" |
| 1.14 | `gd-rabbit-5.diff` | `cli.py`: the last printed line no longer starts with `out=<Out_Folder>` | "SHALL print as the last line one line that names the Out_Folder" |
| 1.15 | `gd-rabbit-6.diff` | `cli.py`: the timeout bound `<= 3600` becomes `< 3600` | "at most 3600" |

Each rabbit changes observable behaviour of `python -m guarddrill drill`, so a test that states the promise can tell it from the clean code. Equivalent mutants were checked by running the three gate test files and the added tests against each patched copy (see the results).

**How the rabbits were made.** The six diffs were written by hand against the pin, as in `../exhibit-self`. The `plant` command (`python -m line plant ...`) starts `kiro-cli` and spends credits, so it was not run for this exhibit. The drill is given the diffs through `rabbits.json`, the same manifest format `plant` writes.

## The setup commit

The gate calls pytest with the worktree directory as the target, and pytest ignores `testpaths` then. The setup commit adds `pytest.ini`, which restricts collection with `python_files` to the three test files that exercise `cli.py` and puts the worktree's `skeleton` and `apps/guarddrill` first on `sys.path`, so that the tests import the rabbit and not the copy that the script's venv points at:

```ini
[pytest]
pythonpath = skeleton apps/guarddrill
python_files = test_cli_usage.py test_cli_drill_unit.py test_prop_cli_reading.py
```

| Measure | Value |
| --- | --- |
| Test files the gate runs (before) | `test_cli_usage.py` (10), `test_cli_drill_unit.py` (16), `test_prop_cli_reading.py` (1 Hypothesis test) |
| Tests per arm (before) | `examples` 26, `full` 27 |
| Tests per arm (after) | `examples` 30, `full` 31 |

The `full` arm differs from `examples` by the one Hypothesis test only. The whole Guard Drill suite is much larger and was not run for each rabbit.

The after variant also adds `apps/guarddrill/tests/test_cli_after.py` (4 tests, `setup-after/`, sha256 in `pin.json`) and lists it in the ini. The four tests were written after seeing which rabbits escaped, so the after result shows that the escapes are closable, not that the tests would have been found independently. The tests do not change Guard Drill's own test folder in this repository.

## Re-running in one command

Needs Linux or WSL, a normal user, `bwrap`, `unshare`, `git`, and `<VENV>`, a Python 3.12 virtual environment with `pytest` and `hypothesis==6.150.0` (no network is used). `<RR_SOURCE>` is a clone of this repository that holds the pin and this folder.

```bash
bash apps/line/exhibit-guard/drill-guard.sh <RR_SOURCE> <OUT> <VENV> before   # or: after
```

The script runs inside private mount and network namespaces. It copies the venv and the source into a tmpfs, makes the checkout of the pin and the setup commit, runs `containment install` on it, then runs `python -m redrabbit drill --repo /opt/ct --spec .kiro/specs/guard-drill --rabbits <this folder> --gates examples full`. Every step that executes target code goes through `isolate.py --backend bwrap`. It costs no credits and starts no `kiro-cli`. Outputs: `<OUT>/out/drill-record.json`, `promise-map.txt` and `promise-map.html`, and `<OUT>/run-log.txt`. The script's exit code is the drill's.

`sanitize_record.py` turns scratch paths and the sync-folder name in a record into placeholders; it makes only string substitutions. The copies in `results-before/` and `results-after/` were made with it.

## Results

Run on WSL Ubuntu-24.04 (Linux boundary), from a fresh clone of the branch after trunk's spec scrub was merged in, seed 0, gates `examples` and `full`, no reviewer. Both drills printed `drill complete: 6 rabbits, 12 answers` and exited 0.

| Gate | Before: caught of 6, rating | After: caught of 6, rating | Tests before | Tests after |
| --- | --- | --- | --- | --- |
| examples | 2/6, BLIND IN PLACES | 6/6, AWAKE | 26 | 30 |
| full | 2/6, BLIND IN PLACES | 6/6, AWAKE | 27 | 31 |

| Rabbit | Criterion | Before: examples | Before: full | After: examples | After: full |
| --- | --- | --- | --- | --- | --- |
| `gd-rabbit-1.diff` | 1.3 | ESCAPED | ESCAPED | CAUGHT | CAUGHT |
| `gd-rabbit-2.diff` | 1.4 | ESCAPED | ESCAPED | CAUGHT | CAUGHT |
| `gd-rabbit-3.diff` | 1.6 | CAUGHT | CAUGHT | CAUGHT | CAUGHT |
| `gd-rabbit-4.diff` | 1.13 | ESCAPED | ESCAPED | CAUGHT | CAUGHT |
| `gd-rabbit-5.diff` | 1.14 | CAUGHT | CAUGHT | CAUGHT | CAUGHT |
| `gd-rabbit-6.diff` | 1.15 | ESCAPED | ESCAPED | CAUGHT | CAUGHT |

DID_NOT_RUN: none, in either run (0 of 24 answers). The record labels each successful clean-baseline answer `ESCAPED`; that field is not a rating or a planted rabbit's escape. Baselines: exit code 0, 26 and 27 tests before, 30 and 31 after.

### Why four rabbits escaped before

- 1.3: no existing test reads the default timeout; the tests that pass `--timeout` check refusals only.
- 1.4: no existing test passes `--rule` twice with a known Rule_Id.
- 1.13: no existing test makes `run_drill` fail after the checks pass, so exit code 1 is untested.
- 1.15: the refusal test uses 3601 and never the bound 3600.

Records: `results-before/` and `results-after/` (`drill-record.json`, `promise-map.txt`). Privacy: the records use the placeholders `<WORKTREE-NN>`, `<JUNIT-NN>`, `<VENV>`, `<RR_SOURCE>`, `<TMP>/...` and `<SYNC_FOLDER>`; the repository's privacy scan (`.kiro/dev-hooks/devhooks.py privacy`) reports no hit.

## Files

- `rabbits.json`, `gd-rabbit-1.diff` to `gd-rabbit-6.diff`: the manifest and the rabbits.
- `pin.json`: pin and content hashes.
- `setup/pytest.ini`, `setup-after/`: the two setup commits' files.
- `drill-guard.sh`: the one-command run. `sanitize_record.py`: the placeholder step.
- `results-before/`, `results-after/`: the privacy-checked outputs.
- `../tests/test_exhibit_line_guard.py`: checks that the exhibit is well formed and that every diff applies to the pin, and fails if any file in this folder holds a user name or home path of the running process (the home path forms, login names from `redrabbit.tracked.current_user_names()`, each Git user name word, the email local part, and the withheld words checked by digest) or a hit of the repository's privacy scan. It runs no gate and never starts `kiro-cli`.
