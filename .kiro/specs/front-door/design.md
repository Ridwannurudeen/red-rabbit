# Design Document

## Overview

Two Markdown files change. No code changes. The README keeps its operating text (containment, slice drill, Guard Drill, answers, reviewer engine, development hooks, tests) and gets a new head and tail.

## README order

1. Title, claim, result, AC-2 example, link to `TESTING.md` (Requirements 1.1, 1.2).
2. Try Line live, See Guard Drill (1.2).
3. Try it in Codespaces (1.3), Install (2.2).
4. How the skeleton is shared, How Kiro built it, Prior art, Status, Go deeper (2.1, 2.4).
5. Operating sections: Run the slice drill, Run Guard Drill, What the answers mean, Reviewer engine, Containment, Layout, Platforms, Red Rabbit's own `.kiro`, Development hooks.
6. How each Kiro feature is used with its table (2.3), Who wrote this code (7.1 to 7.5), Tests, CI.
7. Licence, then Honest limits (3.1 to 3.6).

## Constraints from existing tests

- `skeleton/tests/test_mcp_readme.py` needs the table header, twelve feature rows in a fixed order, and `kiro ide` and `kiro crew` as the only `pending` rows. The two rows stay as one-line pointers to Honest limits, and the full disclosure moves to Honest limits (3.5). Editing that test is outside this lane.
- `skeleton/tests/test_report_drill.py` needs `## Try it in Codespaces`, the Codespaces link, both test commands and `--check`.
- `skeleton/redrabbit/report/trail.py` reads the table rows of the heading `## How each Kiro feature is used`.
- `skeleton/tests/test_harden_scope.py` forbids three test-double names anywhere in the README.

## Known cross-lane effect

`howpage2.py` prints the README table rows on `docs/how.html`. Changing the Specs cell and the IDE and Crew rows changes what the builder makes, so `docs/` must be rebuilt by the site lane before CI `report --check` passes.

## Measured values in TESTING.md

The result line and the WSL time come from a run in a fresh clone, not from memory. The platform table states only what was observed or what CI is configured to run, and uses the words passes, fails closed, unfinished and not run.

## Fix round 1 (Requirement 6)

The review's replacement text is used where it gives one. The refused-launch sentence and the CI rows state what the merged trunk does, as far as `skeleton/tests/test_gates_properties.py` proves it on Windows and in WSL, and the last observed CI result per platform. No CI rerun result is invented.

## Who wrote this code (Requirement 7)

The section uses only the owner's measured numbers at trunk `261131d`. It names the other AI coding tools as authors of code only. The Honest limits authorship line links to it (3.3).

## Judge path (Requirement 8)

This branch has no `## The self-drill` or `## Try it` heading: its opening paragraphs carry the self-drill result and `## Try Line live` carries the live drill. So `## Try it in 30 seconds` goes after the opening paragraphs and the `TESTING.md` line, and the Kiro feature table and Who wrote this code follow it. The README order becomes 1, Try it in 30 seconds, How each Kiro feature is used, Who wrote this code, then 2 to 5, then Tests, CI and 7.
