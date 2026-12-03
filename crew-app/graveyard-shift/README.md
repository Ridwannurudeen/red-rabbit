# Graveyard Shift

Graveyard Shift contains a Crew app manifest, a Python drill runner and report tools. The runner invokes Red Rabbit for one configured repository, stores the result, and compares it with an earlier successful night. The manifest declares a nightly cron message; that declaration is not evidence that the app has run in Crew.

## Package

| Part | File | Implemented behavior |
|------|------|----------------------|
| Manifest | `app.json` | Declares one agent, one skill, a Python MCP server, a cron message and a UI page |
| Agent | `agents/shift-reporter.json` | Instructs the agent to explain stored reports; `allowedTools` lists only the four read tools |
| Skill | `skills/read-the-report/SKILL.md` | Instructions for interpreting report sections |
| Server | `server.py`, `graveyard_shift/mcp_server.py` | Stdio JSON-RPC server exposing `run_nightly`, `latest_report`, `list_nights`, `get_night`, `check_config` |
| Runner | `graveyard_shift/runner.py` | Builds the drill command, stores reports and prunes old nights |
| CLI | `graveyard_shift/__main__.py` | Commands `nightly`, `report` and `check-config` |
| UI source | `ui/src/` | React page that requests the latest report, lists nights and opens a selected night's report |

The manifest's cron expression is `0 2 * * *`. Its message asks for one `run_nightly` call and the returned report. The Python runner gives stored night identifiers UTC timestamps. These are separate settings: the runner does not set the Crew scheduler's time zone.

## Configuration and CLI

Run the following commands from this directory. The configured Python must be able to run the `redrabbit` module; the app invokes it as a subprocess rather than importing it.

Configuration is JSON. The default file is `config.json` inside `.graveyard-shift` in the user's home directory. `GRAVEYARD_SHIFT_CONFIG` selects another file, and the CLI also accepts `--config`.

| Key | Required | Validation and default |
|-----|----------|------------------------|
| `repo` | yes | Absolute path to an existing directory containing a `.git` entry |
| `spec` | yes | Existing folder inside `repo`, relative to it; no `..` or absolute path |
| `rabbits` | yes | Absolute path to an existing folder |
| `out_dir` | no | Absolute path outside `repo`, neither its parent nor a filesystem root; defaults to `.graveyard-shift/out` in the user's home directory |
| `gates` | no | Nonempty list drawn from `examples`, `full`, `reviewer`; defaults to `examples`, `full` |
| `seeds` | no | List of 1 to 5 integers from 0 to 2147483647; duplicates removed; defaults to `[0]` |
| `label` | no | 1 to 40 letters, digits, spaces, dots, dashes or underscores, starting with a letter or digit; defaults to the repository folder name if valid, otherwise `repository` |
| `timeout_secs` | no | Integer from 60 to 21600; defaults to 3600 |
| `keep_runs` | no | Integer from 2 to 365; defaults to 30 |
| `python` | no | Absolute path to an existing file whose name matches a Python executable name; defaults to the interpreter running the app |

Unknown keys are rejected. Path validation rejects recognized network paths, including UNC paths, remote Windows drives and listed Linux network filesystem types. It does not detect every possible network mount.

```sh
python -m graveyard_shift check-config
python -m graveyard_shift nightly
python -m graveyard_shift report
```

`check-config` validates configuration, `nightly` starts a drill and prints its report, and `report` prints the latest stored report. The `run_nightly` MCP tool accepts no arguments: repository, gates and seeds come from configuration.

## Drill and report behavior

Before each drill the runner runs `python -m redrabbit containment install <repo>`, because the real drill refuses a repository without containment. That writes Red Rabbit's git hooks and a live folder into the configured repository's `.git` folder, and an integrity record in the home folder of the user who runs it. Point `repo` at a dedicated checkout, not at a working copy. If the install fails, the night is `containment_failed` and the drill does not start.

The command builder passes the configured repository, spec, rabbits, output directory, gates and seeds to `python -m redrabbit drill`. It adds `--confirm-credits` exactly once if `reviewer` is selected, and omits it otherwise. It never passes `--kiro-cli` or `--reviewer-agent`. The report's credit label reflects this configuration and runner status; it is not a billing receipt. The CLI calls the runner directly, without invoking a Crew agent.

The report reads structured drill records:

- Totals distinguish caught, escaped and did not run. Unknown verdicts become did not run. Control rabbits with ids starting `ctl-` are excluded, as are unplanted or unanswered rabbits.
- Across seeds, caught takes precedence over escaped, which takes precedence over did not run.
- Comparisons pair rabbits by both rabbit id and patch id. A gate is compared only when it has a caught or escaped verdict for that rabbit on both nights.
- **Fell asleep** means caught became escaped. **Woke up** means escaped became caught. **Got through** lists rabbits that escaped at least one gate, including any gates that caught them.
- The report marks the first night and warns when the recorded base commit differs. It counts paired verdicts that were not compared because a gate did not run.
- Each detail list shows at most 20 entries; totals retain the full counts.
- Failed nights produce a category and exit code rather than counts. The baseline search skips failed nights and unreadable records.

Under `out_dir`, the runner stores nights in `nights/` with each night's drill output, `drill.log`, `report.md` and `report.json`, plus a top-level `latest-report.md` and a run lock. Pruning keeps the newest configured number of nights and also preserves the newest successful night.

## Safeguards and limits

The subprocess uses an argument list with `shell=False`. Output access checks reject symlinks, junctions, hard-linked files and paths resolving outside the output directory. These checks are implementation safeguards, not proof of containment against every filesystem race or against behavior of the external drill process.

A claim is the only free text in a report. After Unicode normalization, a character outside the permitted ASCII alphabet withholds its entire line. Input words containing square brackets are replaced. A credential cue withholds the block through the next blank line or matching PEM end. Traversal and absolute paths, words of 20 or more characters, and words of at least eight characters containing both letters and digits are withheld. Remaining words must pass the repository and dictionary allowlists. Every other field has a strict grammar. An independent check then verifies the finished report text and data, and every stored report that is read back, and fails closed. The report builder does not include raw subprocess log text; captured output tails are stored in `drill.log`. Pattern matching cannot establish that arbitrary text contains no personal information or secrets.

The timeout is passed to `subprocess.run`; the app has no separate process-tree termination mechanism. The configured external drill and its descendants require their own review.

The agent's `allowedTools` excludes `run_nightly`. This file describes the manifest and agent configuration, without asserting Crew's installation, trust, approval or billing behavior.

The optional UI's build script runs Vite, configured to emit `ui/dist/index.mjs`, the entry named in `app.json`. Its source calls only `latest_report`, `list_nights` and `get_night`. Source and build configuration alone do not establish that the SDK integration works in Crew.

## Tests

From this directory, with `pytest` and `hypothesis` available:

```sh
python -m pytest tests -q
```

The tests cover manifest structure, configuration, command construction, report comparisons, scrubbing, runner storage, containment checks and server requests. Runner fixtures supply a stand-in `redrabbit` module that writes canned records. Those tests do not establish a successful real Red Rabbit drill or a working Crew installation.

Night 1 (20261202T183908Z, first night, commit cd155f6d023c, gates examples and full, Kiro credits: none used) recorded, for the six rabbits of the exhibit-self target, examples caught 2, escaped 4, did not run 0 and full caught 2, escaped 4, did not run 0; sc-rabbit-1, sc-rabbit-2, sc-rabbit-3 and sc-rabbit-5 got through both gates. The report is kept in `nights/night-1/` (`report.md`, `report.json`).
