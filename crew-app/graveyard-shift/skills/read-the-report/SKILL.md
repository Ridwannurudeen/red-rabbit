---
name: read-the-report
description: Read a Graveyard Shift night report and explain which planted bugs the tests caught, which got through, and which gates fell asleep.
---

# Read the report

Use the tools of the `graveyard-shift` server. `latest_report`, `list_nights`, `get_night` and `check_config` only read stored files. `run_nightly` starts a drill and needs the user's approval for each call.

## Steps

1. Call `latest_report`. For an older night, call `list_nights`, then `get_night` with an id from that list.
2. Read the sections in this order:
   - **Fell asleep**: a gate caught this rabbit the night before and let it escape tonight. This is the finding to lead with.
   - **Not compared** (a line under Fell asleep, when present): verdicts where the gate did not run for that rabbit on at least one of the nights. They are neither losses nor gains.
   - **Woke up**: a gate let it escape before and catches it now.
   - **Got through**: a planted bug no gate caught, with its promise id and the gates that missed it.
   - **Totals**: caught, escaped and did not run, per gate.
3. Report counts exactly as written. A gate that did not run has proven nothing, so never call it a pass.
4. Say whether Kiro credits were used. The report states it.
5. For each escaped rabbit, name the acceptance criterion (the promise id) that needs a test.
6. When the report says it is the first night, say there is nothing to compare yet.
7. When the report says the code changed between nights, say that a fall can come from the code change as well as from a weaker test.
8. When the night failed, give the category and exit code from the report. Do not guess a cause.

## Limits

- A gate verdict is an observation of one planted bug, not proof that the code is free of bugs.
- Do not call `run_nightly` unless the user asks for a drill in this conversation. Do not change the config or any approval setting.
