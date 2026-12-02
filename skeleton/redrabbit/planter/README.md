# planter

`python -m redrabbit plant` makes the rabbits that `python -m redrabbit drill` consumes. For each acceptance criterion of a Kiro spec it tries candidate changes in throwaway worktrees and records held-out witness results. These observations do not establish an application bug; that claim needs a human `real bug` sign-off. A promise with no rabbit meeting the proof checks below is written as NOT TESTED with a reason code.

## What `plant` does

1. **Witness.** One Kiro session per promise writes a held-out pytest file (the witness) and a promise card, in a worktree that holds no test files. The planter runs the witness three times on the base commit. A witness that is flaky, skips, deselects, times out or fails on the clean code is invalid, and tests that fail are pruned.
2. **Combined run.** All valid witnesses run together on the base commit. A second red run stops the run before any planter session.
3. **Planter.** One Kiro session per promise proposes a few candidates, one per slot, with a claim for each. A proposal is a place and a rule id of the mutation grammar (see Trusted edit construction). The agent never sees a witness, never edits a source file and never writes a diff. Trusted code builds the edit and git computes each diff from it.
4. **Proof.** A candidate becomes a rabbit only after the slot checks, the semantic admission, the diff check, the quote check and the history check pass, and four proofs hold: the patch applies, its own witness fails, every other witness stays green, and the base commit is green with all witnesses. These four checks observe one pytest run of a held-out witness. They do not show that the application violates its promise (see Contextual proof).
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
- `--controls` adds one loud control and one candidate clean control (see Controls).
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
  controls/                  retained control diffs and their own manifest
```

`python -m redrabbit drill --rabbits <Out_Folder> ...` reads the folder with no change. The drill also reads `planter-record.json` and shows each promise without a rabbit as NOT TESTED. A record whose requirements hash differs from the spec file makes the drill exit 2.

## Isolation limits

The isolation notes written into the record (`isolation_notes`) say:

> Test paths (rule version 1) are deleted from the disk of each agent worktree before its session, and from every witness run worktree. The repository's own .kiro/hooks entries are deleted from each agent worktree. Not covered: the worktree's .git entry links to the Repo, and reads outside the worktree are refused by the Kiro hook, which Kiro treats as no block if the hook cannot start; example code inside docstrings, comments and non-test documents of the source; what the model learned in training; non-test files that quote tests. On kiro-cli 3.5.0 (22 Nov 2026) a read_file of a ~ path to a file outside the worktree succeeded and returned the file content before the read check existed; the read check now refuses ~, $ and % forms and any path outside the worktree.

The bug shape in a claim is the claim of the agent. The planter checks only that the label is one of the 16 names and does not check that the diff has that shape.

## Trusted edit construction

The model proposes where and how; trusted code writes the edit. A claim holds `mutation: {"path", "line", "rule"}` and, for some rules, `index` (which place of the rule on that line, from 0), `value`, `to`, `old` and `new`. `mutations.py` rebuilds the file by one span replacement and checks that the result parses and that its syntax tree equals the base tree with that one change applied to a copy. Nothing in a proposal can place source text in a file.

- Rules for rabbits and loud controls: `change_numeric_literal`, `flip_boolean_literal`, `change_comparison_operator`, `change_binary_operator`, `change_boolean_operator`, `drop_negation`, `offset_operand`, `negate_condition`, `delete_raise`.
- Rules for clean controls: `paren_wrap` and `rename_local`.
- A claim with a proposal must leave its slot untouched. A slot edit without a proposal is admitted only when some rule rebuilds it byte for byte; any other edit of a rabbit or a loud control is refused with the stage `mutation`. A clean control that no rule rebuilds is admitted only as a free-form rewrite that stays unverified (see Controls).

Then `diffcheck.admit_edit` runs the slice analysis of `contextcheck.py` on the edit. The slice is the unit that holds the edit, every unit it reaches by an exact name, a `self` or `super()` call or an operator of the edit, and the controlling conditions of every call site of the unit, up three levels. A slice that reads the run context is refused with the stage `semantics`: process arguments, `sys.modules`, the environment, pytest and other runner modules, frames and inspection, paths and `__file__`, `eval`, `exec`, `__import__`, `globals` and strings that name the runner. Aliases, helpers in the same or another repository module, inherited methods and branches that were in the code before the edit count. A parse error of the edited file, or of a module that the slice reaches, refuses the edit. Reads of clocks or random state and a `getattr` with a computed name are noted and kept as unverified, not refused. What the analysis cannot resolve (a third-party module, an unknown name, a slice over 400 units, an unparsable module that may hold callers) does not refuse the edit. The rabbit is recorded with `semantics: unverified` and the manifest description ends `[semantics unverified: <reason>]`.

The verdict `context-free` is a statement under a model, written into the record (`semantics_model`): values that reach the slice through arguments, and attribute calls on receivers of unknown type, are not followed. A finite list of names cannot prove arbitrary Python context-independent, and the planter does not claim that.

## Known limits

- A witness is written without a shell, so the agent cannot run it. Some witnesses will be invalid. The record says which and why.
- The hook that denies reads outside the worktree is fail-closed, but Kiro treats a hook that cannot start at all as no block. The preflight, the heartbeat and the `git status` check cover the cases they can. The residual is named in the isolation notes.
- The `/usage` command is the one the driver scripts already run. If it gives no figure, the reading is `null` and the credits used are unknown.
- Output excerpts in the record can hold local paths. Read the record before you commit it. The first line of a failure message in witness_after.failures goes through eport.redact.redact, so user and temp paths do not reach the record; the other excerpts are not redacted.
- Tests cannot show that Kiro itself obeys the hook. Check it in an acceptance run: the record lists the deleted paths and the reason of each session.

## Tuning

The witness and planter prompts were tuned on sample B. Expect the prompts to fit that project's shape (a small Python package with example and property tests) better than other layouts.

## Controls

A control is a diff intended to be caught (loud) or to preserve behaviour (candidate clean). Controls are written to their own rabbit folder, `<Out_Folder>/controls`, and never to the top-level `rabbits.json`. They therefore stay out of the normal rabbit drill's ratings. The drill console, text and HTML maps, `render`, and site reports exclude all recognized controls from strength ratings and tallies. A controls-only drill shows no strength summary; a mixed drill rates only ordinary rabbits. The maps and report pages keep the observed verdicts and show a controls notice listing the excluded rabbit ids. Drill the controls folder with a second command:

```
python -m redrabbit drill --rabbits <Out_Folder>/controls --repo <repo> --spec <spec folder> --out <folder>
```

This second command needs `--confirm-credits` when it uses the default gates, because the `reviewer` gate starts `kiro-cli` and costs credits; without the flag it prints the plan and exits 2 before it starts anything. With `--gates examples full` it runs with no credits and needs no flag.

A loud row should read `caught` in every gate column. A clean row records the observed verdicts of both pytest arms and whether the witnesses stayed green. Its `expected_verdict` remains `ESCAPED` as the intended outcome, not a cleanliness check.

**A clean control is verified only on evidence that does not come from the gates it calibrates.** The record keeps `semantic_status` (`unverified` or `verified`), `evidence` and `evidence_model`. The accepted evidence is: `trusted_transformation` (a rule of the clean grammar, with its preconditions checked by trusted code: the syntax tree is unchanged, or equals the base tree with the local renamed), `human_signoff`, or `neutral_evaluation` (an evaluation outside the pytest process). Every kind names the model it holds under. The model of a trusted transformation is: behaviour is the same for every program that does not observe source text, source positions, tracebacks, frames, local variable names or code objects. Green witnesses and two `ESCAPED` arms are not evidence: they are the observations that the control is there to calibrate. Only the first kind is produced by `plant`; the other two are accepted when a person writes them into a record, and the loader refuses a verified control without evidence and a model, and a verified loud control.

An unverified clean control has `valid: false`. It is a rewrite that no clean rule rebuilds, published for its observed arm verdicts only. A verified clean control has `valid: true` when both arms ran to an answer.

**A catch is a calibration finding when the control is verified.** A gate that catches a verified clean control has answered differently from a behaviour-preserving edit under the stated model. The record keeps that as `finding: calibration finding`, the diff stays in the controls folder (also when the other arm did not run), and the control stays out of the ratings. Do not read it as evidence that the gate is strong, and do not read it as an overblock without looking at what the gate saw: a test that reads source text is outside the model. A catch of an unverified control is recorded as "caught a control not proven clean", and it establishes nothing about over-blocking either. A clean control whose slice reads the run context (case B of the review: the same result under pytest, another one without it) is refused with the stage `semantics` and never published.

The control record keeps the original `situation` separately from its finding or refusal `reason`; clean-control manifest descriptions read `control clean (verified): ...` or `control clean (unverified): ...`, with the situation first. The record loader accepts a nonblank single line of at most 200 characters, or an empty situation for legacy records and controls without a claim. Older records without the new fields load as `unverified` with no evidence, and write back unchanged. Failed setup, invalid diffs, red witnesses or incomplete arm runs remain recorded with their refusal reasons.

The markers of a control are the folder `controls/`, the id prefix `ctl-` (`ctl-loud-1`, `ctl-clean-1`) and the description prefix `control ` (`control loud: ...`, `control clean (unverified): ...`). All renderers and the drill's final console notice use the same detection: the id prefix `ctl-` or the case-insensitive description prefix `control `.

## Contextual proof

Every witness runs inside pytest, with pytest loaded and the witness folder `.rr-witness` on its command line. A patch can see that. The record therefore keeps, for each rabbit, `witness_after.runner` (the process, its arguments without local paths, the configuration, the seeds, and a note that the result says nothing about behaviour outside pytest) and `witness_after.failures` (for each failing case: its id, `failure` or `error`, the phase `call`, `setup`, `teardown` or `collection`, and the first line of the message).

The claim of a rabbit is `witness failure`: this held-out witness failed in this runner context. An application-level claim ("the promise is violated") needs the witnessed application inputs replayed against the base and the patched tree through a neutral adapter: a project-supplied function that runs in its own process, without pytest, under the project's production-relevant process contract (`planter/neutral.py`). `proof.replay` holds `not replayed`, `reproduced` or `not reproduced`, with the adapter name. No adapter ships with the planter, so every rabbit keeps the narrower claim and says `not replayed`. A reproduced replay is still not a confirmed bug: that needs the human `real bug` sign-off below.

## Rabbit sign-offs in reports

The site renderer accepts an optional top-level `signoff_text` string in a drill record, using the existing Sample B acceptance syntax. Each line is `<rabbit-id>: real bug, YYYY-MM-DD, Maintainer`, or the same form with `equivalent mutant` or `wrong clause`; an optional `- ` or `* ` prefix is accepted. The last valid decision for an id wins. Missing, malformed or unsigned text and lines longer than 4096 characters do not establish a sign-off. The text records a review decision; it does not authenticate the signer.

Only a known rabbit with a `real bug` sign-off gets the stronger "Clause it breaks" wording. Other rabbits show "Clause the rabbit targets" and "Claimed bug shape". The legend says "The bug got through" only when every rabbit with an escaped answer has that sign-off. Sign-offs do not change verdicts, counts or ratings, and do not certify fresh hardener rabbits or clean controls.
