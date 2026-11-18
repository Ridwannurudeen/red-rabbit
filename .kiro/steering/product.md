# Product

Red Rabbit is an open-source drill for AI coding pipelines. It plants one small, known bug ("rabbit") per acceptance criterion of a Kiro spec inside a throwaway git worktree, proves each rabbit with a held-out witness test, sends it through the project's own gates (example tests, property tests, a headless Kiro reviewer agent), and reports which promises each gate would have let through.

## Users

- **Developer checking their own pipeline.** Wants to know which of their gates would have caught which bugs before shipping to review.
- **Team lead choosing gates.** Needs a side-by-side report of gate effectiveness so they can decide which checks are worth the cost.
- **Judge reading the report.** Reads the final output to audit whether the pipeline meets a quality bar; needs the report to be self-contained and unambiguous.

## Invariant

No rabbit may ever reach a real branch. All mutation work happens inside throwaway git worktrees that are discarded before any result is surfaced.
