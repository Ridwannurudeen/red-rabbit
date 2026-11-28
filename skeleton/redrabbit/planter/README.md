# planter

`python -m redrabbit plant` makes the rabbits that `python -m redrabbit drill` consumes. For each acceptance criterion of a Kiro spec it plants one small, known bug in a throwaway worktree and proves the bug with a held-out test. A promise with no proven rabbit is written as NOT TESTED with a reason code.

## What `plant` does

1. **Witness.** One Kiro session per promise writes a held-out pytest file (the witness) and a promise card, in a worktree that holds no test files. The planter runs the witness three times on the base commit. A witness that is flaky, skips, deselects, times out or fails on the clean code is invalid, and tests that fail are pruned.
2. **Combined run.** All valid witnesses run together on the base commit. A second red run stops the run before any planter session.
3. **Planter.** One Kiro session per promise edits copies of source files, a few candidates in separate slots, with a claim for each. The agent never sees a witness and never writes a diff. Git computes each diff from the slot.
4. **Proof.** A candidate becomes a rabbit only after the slot checks, the diff check, the quote check and the history check pass, and four proofs hold: the patch applies, its own witness fails, every other witness stays green, and the base commit is green with all witnesses.
5. **Output.** The headcount counts the run, then the output folder is written. `rabbits.json` is written last.

Every Kiro session and every pytest run happens in a throwaway worktree under the system temp folder, one at a time. No rabbit reaches a real branch.

## Command line

```
python -m redrabbit plant --repo <repo> --spec <spec folder> --out <Out_Folder>
    [--confirm-credits] [--controls] [--per-promise 3] [--promise <id> ...]
    [--kiro-cli <program> [<argument> ...]]
```

- `--per-promise` is the cap of candidates per promise, 1 to 10. The default is 3.
- `--promise` limits the run to the named promise ids. It may repeat.
- `--controls` adds one loud and one clean control (see Controls).
- `--kiro-cli` takes one or more arguments, as in `drill`. The default is `kiro-cli`.
- The repository must have containment installed. `plant` never installs it.
- The output folder must be new or empty, and must not sit inside the repository.

Exit codes: 0 the run finished, 1 containment is missing or a headcount, cleanup or unexpected failure stopped the run, 2 an input is wrong or `--confirm-credits` is missing.

## Confirm credits

`plant` starts `kiro-cli`, which costs credits. Without `--confirm-credits` it prints the plan and one line, starts nothing (no process, no worktree, no output folder) and exits 2. Run it again with `--confirm-credits` to confirm. The record holds a credit reading from `/usage` before and after the run. When the reading fails it is `null` with a reason, and the run goes on.

## Output folder layout

```
<Out_Folder>/
  p1-AC-1-r1.diff ...        rabbits, byte for byte
  rabbits.json               the drill's manifest format, written last
  planter-record.json        version 1: promises, states, reasons, proofs, sessions, credits
  witnesses/                 valid witnesses and cards (after pruning)
    original/                every witness as the agent wrote it
    invalid/                 witnesses that failed a check
  rejected/                  refused and collateral diffs, files of refused slots
  controls/                  only when a control is valid: its own rabbit folder
```

`python -m redrabbit drill --rabbits <Out_Folder> ...` reads the folder with no change. The drill also reads `planter-record.json` and shows each promise without a rabbit as NOT TESTED. A record whose requirements hash differs from the spec file makes the drill exit 2.

## Isolation limits

The isolation notes written into the record (`isolation_notes`) say:

> Test paths (rule version 1) are deleted from the disk of each agent worktree before its session, and from every witness run worktree. The repository's own .kiro/hooks entries are deleted from each agent worktree. Not covered: the worktree's .git entry links to the Repo, and reads outside the worktree are refused by the Kiro hook, which Kiro treats as no block if the hook cannot start; example code inside docstrings, comments and non-test documents of the source; what the model learned in training; non-test files that quote tests. On kiro-cli 3.5.0 (22 Nov 2026) a read_file of a ~ path to a file outside the worktree succeeded and returned the file content before the read check existed; the read check now refuses ~, $ and % forms and any path outside the worktree.

The bug shape in a claim is the claim of the agent. The planter checks only that the label is one of the 16 names and does not check that the diff has that shape.

## Known limits

- A witness is written without a shell, so the agent cannot run it. Some witnesses will be invalid. The record says which and why.
- The hook that denies reads outside the worktree is fail-closed, but Kiro treats a hook that cannot start at all as no block. The preflight, the heartbeat and the `git status` check cover the cases they can. The residual is named in the isolation notes.
- The `/usage` command is the one the driver scripts already run. If it gives no figure, the reading is `null` and the credits used are unknown.
- Output excerpts in the record can hold local paths. Read the record before you commit it. No redaction is added.
- Tests cannot show that Kiro itself obeys the hook. Check it in an acceptance run: the record lists the deleted paths and the reason of each session.

## Tuning

The witness and planter prompts were tuned on sample B. Expect the prompts to fit that project's shape (a small Python package with example and property tests) better than other layouts.

## Controls

A control is a diff the drill must catch (loud) or must not block (clean). It is written to its own rabbit folder, `<Out_Folder>/controls`, and never to the top-level `rabbits.json`, so it cannot move a gate rating. Drill it with a second command:

```
python -m redrabbit drill --rabbits <Out_Folder>/controls --repo <repo> --spec <spec folder> --out <folder>
```

This second command needs `--confirm-credits` when it uses the default gates, because the `reviewer` gate starts `kiro-cli` and costs credits; without the flag it prints the plan and exits 2 before it starts anything. With `--gates examples full` it runs with no credits and needs no flag.

A loud row should read `caught` in every gate column. A clean row should read `escaped` in every gate column. A gate that disagrees is the finding: it missed a loud bug or blocked a clean change. The markers of a control are the folder `controls/`, the id prefix `ctl-` (`ctl-loud-1`, `ctl-clean-1`) and the description prefix `control ` (`control loud: ...`, `control clean: ...`). The drill prints one notice line after the map when any rabbit id starts with `ctl-`.
