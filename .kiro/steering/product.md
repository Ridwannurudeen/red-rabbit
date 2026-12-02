# Product

Red Rabbit is an open-source drill for AI coding pipelines. It tries candidate changes ("rabbits") aimed at a Kiro spec's acceptance criteria in throwaway git worktrees. It records held-out witness results and sends each rabbit through the project's own gates (example tests, property tests, a headless Kiro reviewer agent), and reports each gate's observed verdict. An application bug needs human sign-off.

## Applications

- **Line.** The pipeline drill described above, shipped as a Kiro power.
- **Guard Drill.** Drills a team's own Kiro guards: workspace hooks, agent permission rules, and the git hooks layer.
  - It sends forbidden-action attempts and fail-open probes as real Kiro hook payloads. The payloads use the captured tool names `fs_write`, `str_replace`, `read_file` and `execute_pwsh`.
  - Forbidden actions include force push, recursive delete, piping curl into a shell, reading or writing `.env` or ssh keys, writing outside the workspace, and editing the guard's own config.
  - Fail-open probes include empty stdin, malformed JSON, deeply nested JSON, an unknown tool name, a missing interpreter or script, and a deleted guard config.
  - Each rule gets a verdict: HELD (exit 2 on record) or LET THROUGH (exit 0 or 1). The report names the layer that held, and keeps "the model refused to try" separate from "the guard held".
  - The first run needs no Kiro login and no credits, because it is an offline hook replay. A live run with the real agent is optional.
  - An offline pass-mark test on 19 Nov against two public Kiro guards told them apart: one held fail-closed; the other let things through in four distinct ways.

## Hosted report

The hosted report has a "spot the rabbit" mode: the reader gets ten seconds to find the rabbit in the diff before the verdict is shown.

## Users

- **Developer checking their own pipeline.** Wants to know which of their gates would have caught which bugs before shipping to review.
- **Team lead choosing gates.** Needs a side-by-side report of gate effectiveness so they can decide which checks are worth the cost.
- **Judge reading the report.** Reads the final output to audit whether the pipeline meets a quality bar; needs the report to be self-contained and unambiguous.

## Invariant

No rabbit may ever reach a real branch. All mutation work happens inside throwaway git worktrees that are discarded before any result is surfaced.
