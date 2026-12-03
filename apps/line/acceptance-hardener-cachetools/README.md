# Acceptance run of the hardener on cachetools v7.2.3

This folder holds the acceptance run of `python -m redrabbit harden` on `cachetools` v7.2.3 (Requirements 20 and 21 of the hardener spec). The Driver runs it by hand, live on WSL2 with Landlock ABI 3 or higher. It starts the real `kiro-cli` and costs credits. No test and no Kiro session runs it. The Windows AppContainer boundary is not exercised by this run.

## Meaning of CLOSED

CLOSED means machine-proved: all four proofs (base, escape, fresh, collateral) passed under an enforced Proof_Isolation. It does not mean a person read the new test. The sign-off decision is recorded in `signoff.md` only. `check_acceptance.py` never reads `signoff.md`.

## Folder contents

- `check_acceptance.py`: a plain script (not a test). It reads `harden-record.json` with `redrabbit.hardener.hardenrecord.load_file` and prints `VERDICT: PASS` only when a promise is CLOSED with its four proofs `passed`, its `diff_path` file exists and a Fresh_Rabbit's answer shows CAUGHT. Anything else, including a record that the loader rejects, prints `VERDICT: FAIL (...)`.
- `signoff.md`: the sign-off template. The decision line stays empty until the maintainer fills it in.
- `harden-record.json`, the Proposed_Diff, and the transcripts of the planter run and the harden run: not present until the run writes them.
- `private/`: matched by `.gitignore`, never committed. Raw console transcripts go here.

## What may be committed

`harden-record.json` is written to be committed as it is. It holds no absolute path, no home path and no user name: locations such as `repo`, `record_file`, `planter_out`, the worktree paths and the `kiro-cli` prefix are relative paths or `<private>`, free text is scrubbed, and a test id whose parameters hold a path, an address, an e-mail address or the user name is shown in one redacted form (`tests/test_x.py::test_name[<redacted>:<16 hex>]`) in every field. The harden command writes no private copy of the record.

The console output of `harden` (the plan, the `git apply` lines and the final line) names the repo, the record file, the planter output, the out folder and the `kiro-cli` prefix as absolute paths. Keep a raw transcript only in `private/`. A transcript that is committed must first have every absolute path replaced.

## Run fields

| Field | Value |
| --- | --- |
| Exhibit and version | |
| Exhibit commit | |
| Platform and kernel | |
| Landlock ABI | |
| Planter run command | |
| Planter run date | |
| Drill command (`--gates examples full`) | |
| Drill run date | |
| Harden command | |
| Harden run date | |
| Credit_Reading before | |
| Credit_Reading after | |
| Credits used | |
| Selected promise id | |
| Record state of the promise | |
| Failing proof, if any | |
| `check_acceptance.py` command | |
| `check_acceptance.py` output | |
| Result | |

## Check command

```
python apps/line/acceptance-hardener-cachetools/check_acceptance.py
```

Pass `--record <path>` to check a record in another place. The exit code is 0 on PASS and 1 otherwise.
