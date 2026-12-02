# Graveyard Shift: write-up for the Best Kiro Crew App prize (draft)

Repository: `[PLACEHOLDER: public GitHub URL of this repository]`
Created: `[PLACEHOLDER: date of the first commit, inside the Submission Period]`
Demo video: `[PLACEHOLDER: link, if one is made]`

## What it is

Graveyard Shift is a Kiro Crew app. Every night it runs a Red Rabbit drill on a repository you choose and posts a short report. Red Rabbit plants known bugs ("rabbits"), one aimed at each acceptance criterion of a Kiro spec, in throwaway git worktrees, and records whether each of your gates caught each one. The report says which planted bugs the tests caught, which got through, and which gate stopped catching a bug it caught the night before.

## Why it is useful

A test suite weakens quietly: a test is deleted, a mock hides a branch, a check is loosened. Nothing fails, so nobody notices until a real bug ships. Graveyard Shift measures the suite every night against bugs whose location is known, and compares each night with the last. The first line a reader sees is the gate that fell asleep, the day it fell.

## Features and functionality

All of these are in the code and covered by the tests in `tests/`.

- **Nightly drill.** One cron (`0 2 * * *`, `permissions.cron: true`) asks the agent to call the `run_nightly` tool and post the report.
- **Night-over-night comparison.** Each night's drill record is stored. The report pairs rabbits by id and patch id, and gates that ran on both nights, and lists "fell asleep" (caught last night, not tonight) and "woke up". It says when the code changed between nights, and says "first night" when there is nothing to compare.
- **Counts from records only.** Per gate: caught, escaped, did not run. A verdict the app does not recognise counts as did not run, never as caught. Control rabbits are left out of the counts.
- **A clean report.** Text taken from a record is scrubbed of absolute paths, e-mail addresses and secret shapes, and the finished report is scanned again. No log text is posted. A hostile claim in a record cannot put a path or token in the message (property tests).
- **Failed nights are reported as failed.** Rejected input, a missing Red Rabbit, a timeout, no record and an unreadable record each give a short notice with the category and exit code. A failed night is never used as the baseline for the next one.
- **Credit rule.** The default gates, `examples` and `full`, spend no Kiro credits. The `reviewer` gate is opt-in in the config. When it is on, the job passes `--confirm-credits` exactly once and the report says credits were used. The app sets no auto-approval, and `run_nightly` is not on the agent's pre-approved tool list. A test checks the command line for every gate set.
- **Containment.** The app runs the drill only as `python -m redrabbit drill ...`, as an argument list with no shell. The configuration is validated before anything starts: absolute paths, no network paths, the spec inside the repository, gates from the allowed list, an output folder outside the repository, unknown keys rejected. The app writes only to its own output folder, and a test compares the repository and rabbits folders before and after a night. Every write, delete and read under the output folder refuses symlinks, junctions and hard-linked files on the way, so a planted link cannot redirect a night, a deletion or a read outside it.
- **One agent, one skill.** The `shift-reporter` agent explains a night from stored reports, with read-only tools pre-approved. The `read-the-report` skill says how to read each section.
- **A small MCP server in the standard library.** Five tools: `run_nightly`, `latest_report`, `list_nights`, `get_night`, `check_config`. It answers malformed input with JSON-RPC errors and keeps running. `run_nightly` takes no arguments, so a model cannot change the repository, the gates or the credit setting.
- **Works without a model.** `python -m graveyard_shift nightly` runs the same job from an operating-system scheduler and spends no Kiro requests.
- **Optional UI page.** React source under `ui/` shows the latest report and the list of nights through the read-only tools. It has to be built by the owner (`npm install && npm run build`) and is untested.
- **Built spec-first.** `.kiro/specs/graveyard-shift/` holds the EARS requirements, the design with 15 correctness properties, and the task list. The tests follow the spec.

## Technical idea

The idea is to turn a mutation-style drill into a standing check that runs on a Crew schedule. The pieces that make it safe to leave running are the ones above: a closed config, the credit rule enforced in the command builder and not by a model's judgment, report text built from structured fields and scrubbed, and a comparison rule that cannot call a changed rabbit a regression.

## Install

```
kirocrew app install /path/to/graveyard-shift
kirocrew app enable graveyard-shift
```

Third-party apps must be trusted in the Crew settings. The README has the config, the credit rule and the limits.

## Honest limits

- It was written from the public App Kit description. It has not been installed into a running Crew, and it has not been run against the real Red Rabbit. The tests use a stand-in `redrabbit` module.
- The cron is a message to the agent, so it needs your approval for each run, and spends model requests. The script entry avoids both.
- "Posts" means the agent's reply in the Crew session plus the stored files. There is no chat-bot or webhook delivery.
- The UI page is unbuilt.

## Screenshots

- `[PLACEHOLDER: screenshot of the app's page or the posted report]`
- `[PLACEHOLDER: screenshot of a "Fell asleep" report]`
- `[PLACEHOLDER: screenshot of kirocrew app list showing the app enabled]`
