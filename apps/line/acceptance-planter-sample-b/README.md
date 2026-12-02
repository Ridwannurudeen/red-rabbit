# Acceptance run of the planter on sample B

This folder holds the acceptance run of `python -m redrabbit plant` on the `retry-backoff` spec of `red-rabbit-sample-b` (the hole gate, Requirement 17 of the planter spec). The Driver runs every command below in a terminal. They start the real `kiro-cli` and cost credits. No test and no Kiro session runs them. Maintainer does the sign-off.

Folder contents:

- `check_acceptance.py`: a plain script (not a test) that reads the two output folders and prints the findings.
- `signoff.md`: Maintainer's one line per escape.
- `plant/`: the plant Out_Folder. It does not exist until the run writes it.
- `drill/`: the drill Out_Folder. It does not exist until the run writes it.

## Order

1. Task 6.2: full test suite and the `/usage` check. Paste the output below.
2. Task 6.3: the canary. Record the result below.
3. Task 6.4: the acceptance run, then `check_acceptance.py`.
4. Sign-off by Maintainer in `signoff.md`.

## Canary command line

Run it first. `<folder>` is a new empty folder under the system temp directory, never inside a repository and never under OneDrive.

```
python -m redrabbit plant --repo "<sample B repo>" --spec .kiro/specs/retry-backoff --out <folder> --promise AC-1 --per-promise 1 --confirm-credits
```

It passes only when both sessions show the result `ran` with no refusal line and no changed-path reason, `witnesses/` holds `card_w1.json` and `test_w1.py`, and the Planter_Record holds at least one Candidate with a computed diff.

## Acceptance command lines

`python -m line acceptance commands --sample-b <sample B repo>` prints these same command lines as `python -m line ...`, and `python -m line acceptance check --plant-exit <code> --drill-exit <code>` runs the check below. The `python -m redrabbit ...` lines here are equivalent. `check_acceptance.py` now forwards to `line.acceptance`.

```
python -m redrabbit plant --repo "<sample B repo>" --spec .kiro/specs/retry-backoff --out apps/line/acceptance-planter-sample-b/plant --confirm-credits --controls
```

```
python -m redrabbit drill --repo "<sample B repo>" --spec .kiro/specs/retry-backoff --rabbits apps/line/acceptance-planter-sample-b/plant --reviewer-agent .kiro/agents/rr-reviewer.json --out apps/line/acceptance-planter-sample-b/drill --confirm-credits
```

The drill needs `--confirm-credits` because its default gates include `reviewer`, which starts `kiro-cli`. Without the flag it prints the plan and exits 2 before it starts anything. To drill the `controls/` folder as well, add `--confirm-credits` to that command too, or name `--gates examples full` to spend no credits.

Then check the result, giving the two exit codes:

```
python apps/line/acceptance-planter-sample-b/check_acceptance.py --plant-exit <code> --drill-exit <code>
```

## `/usage` output

Keep the kiro-cli version, the date and the full unfiltered output of `kiro-cli chat --no-interactive --trust-workspace /usage` here.

```
(to fill)
```

## Result

| Item | Value |
| --- | --- |
| Date | (to fill) |
| Canary result | (to fill) |
| Rabbits with distinct patch ids (at least 6) | (to fill) |
| Rabbits ESCAPED from the `examples` gate (at least 2) | (to fill) |
| Rabbits ESCAPED from the `full` gate (at least 1) | (to fill) |
| Plant exit code | (to fill) |
| Drill exit code | (to fill) |
| Credits used | (to fill) |

## Holes

A hole is claimed only for an escape with a `real bug` line in `signoff.md`. Every other escape is listed here as `unsigned` or with its sign-off result (`equivalent mutant`, `wrong clause`).

| Rabbit | Gate escaped | Sign-off |
| --- | --- | --- |
| (to fill) | (to fill) | (to fill) |
