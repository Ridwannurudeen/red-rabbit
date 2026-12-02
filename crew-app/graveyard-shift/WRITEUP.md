# Graveyard Shift

Graveyard Shift combines a Crew app manifest with a Python runner that invokes Red Rabbit and reports changes between stored drill records. The manifest declares a nightly cron message asking the agent to call `run_nightly` once and return the report.

## Implemented functionality

- **Record comparison.** Rabbits are paired by rabbit id and patch id. Caught becoming escaped is reported as **Fell asleep**; escaped becoming caught is **Woke up**. A gate that did not run on either night is not compared. The report warns when base commits differ.
- **Explicit verdicts.** Per-gate totals distinguish caught, escaped and did not run. Unknown verdicts count as did not run. Controls, unplanted rabbits and unanswered rabbits are excluded. Across seeds, any caught verdict takes precedence.
- **Stored history.** The runner stores Markdown and JSON reports with drill output under its configured output directory. It compares with an earlier successful, readable record and prunes older nights while retaining the newest successful night.
- **Failure reports.** Input rejection, process errors, timeout, missing or unreadable records, locking and unsafe output paths have failure categories. Failed nights are not comparison baselines.
- **Configuration-controlled invocation.** `run_nightly` accepts no arguments. The runner builds an argument list for `python -m redrabbit drill` with `shell=False`. It adds `--confirm-credits` exactly once when the configured gates include `reviewer`, and omits it otherwise.
- **Report tools.** The stdio JSON-RPC server exposes `run_nightly`, `latest_report`, `list_nights`, `get_night` and `check_config`. The agent's `allowedTools` lists only the four tools that do not start a drill.
- **Direct CLI.** `python -m graveyard_shift nightly` calls the runner directly. `report` reads the latest report; `check-config` validates the JSON configuration.
- **UI source.** The React page requests the latest report, lists stored nights and opens a selected report through read tools. Vite is configured to build the entry referenced by the manifest.

## Evidence and limits

The implementation is in `graveyard_shift/`, with the manifest in `app.json`, agent configuration in `agents/shift-reporter.json` and UI source in `ui/src/`. The README describes configuration, commands and report semantics.

The test suite includes a stand-in `redrabbit` module and canned night records. It checks command construction, report comparisons, configuration validation, scrubbing, storage, containment and server requests. This is evidence for the tested local behavior, not a demonstration of installation in Crew or execution against real Red Rabbit.

The runner checks output paths and keeps only allowlisted words in claims and checks the finished report with an independent verifier. Those mechanisms do not prove protection against every filesystem race or every possible secret shape. Raw subprocess output tails remain in the stored drill log. The timeout does not implement separate process-tree termination.

The cron declaration does not demonstrate a running schedule. The agent tool list does not establish how Crew enforces approvals. Credit labels reflect runner configuration and status, not measured billing. UI source and build configuration do not prove SDK compatibility in a running Crew instance.

Night 1 (20261202T183908Z, first night, commit cd155f6d023c, gates examples and full, Kiro credits: none used) recorded, for the six rabbits of the exhibit-self target, examples caught 2, escaped 4, did not run 0 and full caught 2, escaped 4, did not run 0; sc-rabbit-1, sc-rabbit-2, sc-rabbit-3 and sc-rabbit-5 got through both gates. The report is kept in `nights/night-1/` (`report.md`, `report.json`).
