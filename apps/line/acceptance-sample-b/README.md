# Acceptance sample B

This folder holds the rabbit set for the acceptance run against the `retry-backoff` spec in `red-rabbit-sample-b`.

Owner paths in the stored drill record and its rendered HTML map use `<home>`, `<repo>` and `<temp>` placeholders. The recorded outcomes are unchanged.

- `b-rabbit-1.diff` to `b-rabbit-5.diff`: five patches copied byte for byte (LF line endings) from `red-rabbit-spike/tools`.
- `rabbits.json`: the manifest. Each entry names one diff, the criterion it breaks and a one-line description.

## How each criterion was chosen

Each diff was read against `.kiro/specs/retry-backoff/requirements.md`.

| Diff | Criterion | Reason |
| --- | --- | --- |
| `b-rabbit-1.diff` | AC-1 | Adds a sleep after a successful attempt, which AC-1 forbids. |
| `b-rabbit-2.diff` | AC-2 | Sleeps before a non-retryable exception propagates, which AC-2 forbids. |
| `b-rabbit-3.diff` | AC-3 | Loops `max_attempts + 1` times, so `fn` runs more than `max_attempts` times. |
| `b-rabbit-4.diff` | AC-4 | Changes the delay to `2**k`, not `2**(k-1)`. |
| `b-rabbit-5.diff` | AC-5 | Raises for `max_delay == 0`, but AC-5 only rejects a negative value. |

## Running it

The same folder serves as `--rabbits` and `--out`. The driver starts the acceptance run (task 6.2). It starts the real `kiro-cli` and costs credits. No test runs it. Its drill command line uses the default gates, which include `reviewer`, so it carries `--confirm-credits`; without the flag the drill prints its plan and exits 2 before it starts anything:

```
python -m redrabbit drill --repo "<sample B repo>" --spec .kiro/specs/retry-backoff --rabbits apps/line/acceptance-sample-b --reviewer-agent .kiro/agents/rr-reviewer.json --out apps/line/acceptance-sample-b --confirm-credits
```

The agent file named by `--reviewer-agent` is `.kiro/agents/rr-reviewer.json` **in the Sample B repository** (`<sample B repo>`). It is not in this repository, whose `.kiro/agents/` holds `red-rabbit-reviewer.json` instead. The stored record's `reviewer_settings` matches the Sample B file: agent `rr-reviewer`, `config_path` `.kiro/agents/rr-reviewer.json`, `config_sha256` `33fdf30c371be49776e723b8d528b50ff346fca8ecb1ad14f285168d73aa7f8e`.

## Checking the set

`python -m line acceptance set` checks this folder without git and without starting any process: `rabbits.json` against the diff files and the criteria of `drill-record.json`, LF line endings, the recorded rabbit ids and patches against the diff files, and `planted_count`. `python -m line acceptance commands` prints the drill command line for this set.
