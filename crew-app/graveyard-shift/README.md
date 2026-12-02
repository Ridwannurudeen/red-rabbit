# Graveyard Shift

A Kiro Crew app. Every night it runs a [Red Rabbit](#requirements) drill on one repository you choose and posts a short report: which planted bugs your tests caught, which got through, and which tests stopped catching a bug they caught the night before.

Red Rabbit plants known bugs ("rabbits"), one aimed at each acceptance criterion of a Kiro spec, in throwaway git worktrees. It sends each rabbit through your gates (`examples`, `full`, and an optional `reviewer`) and records what each gate said. Graveyard Shift runs that every night, keeps each night's record, and compares tonight with the last good night. A gate that caught a rabbit yesterday and lets it escape today is listed first, as **fell asleep**. A verdict where the gate did not run for that rabbit on at least one of the two nights is not compared, and the report counts those on a "Not compared" line.

```
# Graveyard Shift: payments, 2026-11-25 02:00 UTC
Commit bbbbbbbbbbbb. Gates: examples, full. Kiro credits: none used.
Compared with 2026-11-24 02:00 UTC (commit aaaaaaaaaaaa): 2 rabbits paired, gates compared: examples, full.
The code changed between the nights, so a fall can come from the code as well as from a weaker test.

## Fell asleep (1)
- examples caught r1 (AC-1) last night and now says escaped. "Sleeps after a successful call."

## Woke up (1)
- full now catches r2 (AC-2); last night: escaped.

## Got through (2)
- r1 (AC-1) got past examples. Caught by: full. "Sleeps after a successful call."
- r3 (AC-3) got past examples, full. "Re-raises the wrong error."

## Totals
- examples: caught 2, escaped 2, did not run 0 (of 4)
- full: caught 2, escaped 1, did not run 1 (of 4)

A verdict is an observation of one planted bug. A gate that did not run has proven nothing.
```

All numbers come from the drill records. The report is built to hold no absolute path, no user name, no e-mail address, no secret and no log text. The scrubbing is pattern-based; "Honest limits" below says what it can miss.

## What is in the package

| Part | File | What it does |
|------|------|--------------|
| Manifest | `app.json` | Declares the agent, skill, MCP server, cron and UI page |
| Agent | `agents/shift-reporter.json` | Explains a night's result when asked. Its pre-approved tools are read-only |
| Skill | `skills/read-the-report/SKILL.md` | How to read a report, section by section |
| Cron | `app.json`, `crons` | Every night at 02:00 asks the agent to call `run_nightly` and post the report |
| Server | `server.py`, `graveyard_shift/` | A stdio MCP server (standard library only) with `run_nightly`, `latest_report`, `list_nights`, `get_night`, `check_config` |
| Script | `python -m graveyard_shift nightly` | The same job with no model, for an operating-system scheduler |
| UI page | `ui/` | Optional page that shows the latest report. It must be built first |
| Spec | `.kiro/specs/graveyard-shift/` | Requirements (EARS), design with correctness properties, tasks |

The app works without the UI page.

## Requirements

- Kiro Crew with the App Kit (`kirocrew` on your path), and Python 3.12 or later.
- Red Rabbit installed for the Python that runs the app, so that `python -m redrabbit drill --help` works. Graveyard Shift calls it only as that command, and never imports it.
- A git repository with a Kiro spec folder that holds `requirements.md`, committed. The drill plants rabbits at `HEAD`, so uncommitted code is not drilled.
- A rabbits folder prepared with Red Rabbit (the `--rabbits` input of `drill`). Keep it stable: a rabbit is compared across nights only when its id and patch id are unchanged.

## Install

```
# optional: the UI page (see "The UI page" below)
cd ui && npm install && npm run build && cd ..

kirocrew app install /path/to/graveyard-shift
kirocrew app enable graveyard-shift
```

### Trusting a third-party app

Crew disables third-party apps by default. Read the code first: it is small, and `app.json`, `server.py` and `graveyard_shift/` are the whole runtime. Then trust the app in the Crew settings (Settings, Security, Third-party apps). Trusting it lets its MCP server run on your machine with your user rights. What this app does with that right: it reads its config file, runs `python -m redrabbit drill` as an argument list, and writes inside its own output folder.

### The UI page

`npm install` downloads packages and `npm run build` writes `ui/dist/index.mjs`. These are steps for you to approve and run. They were not run when this package was written, so the page is untested. `ui/README.md` says which two places to adapt if the scaffold from `kirocrew app init --ui` differs.

## Config

Create a JSON file at `~/.graveyard-shift/config.json`, or point `GRAVEYARD_SHIFT_CONFIG` at another file.

```json
{
  "repo": "/path/to/your/repository",
  "spec": ".kiro/specs/my-feature",
  "rabbits": "/path/to/rabbits-folder",
  "out_dir": "/path/to/graveyard-shift-output",
  "gates": ["examples", "full"],
  "seeds": [0],
  "label": "payments",
  "timeout_secs": 3600,
  "keep_runs": 30
}
```

| Key | Required | Rule |
|-----|----------|------|
| `repo` | yes | Absolute path to an existing git repository. Not a network path |
| `spec` | yes | Folder inside the repository, written relative to it. No `..`, no absolute path |
| `rabbits` | yes | Absolute path to an existing folder. Not a network path |
| `out_dir` | no | Absolute path where the app writes. Not inside the repository, and not a parent of it. Default `~/.graveyard-shift/out` |
| `gates` | no | Any of `examples`, `full`, `reviewer`. Default `["examples", "full"]` |
| `seeds` | no | 1 to 5 integers. Default `[0]` |
| `label` | no | Name shown in the report. Default: the repository folder name |
| `timeout_secs` | no | 60 to 21600. Default 3600 |
| `keep_runs` | no | Nights kept, 2 to 365. Default 30 |
| `python` | no | Absolute path to a `python` executable that has Red Rabbit. Default: the Python that runs the app |

Unknown keys are rejected. The gates, the repository and the credit setting come only from this file. No tool argument and no chat message can change them. Check the file with `python -m graveyard_shift check-config`.

The schedule is `0 2 * * *` in `app.json`. Edit `cron_expr` there to change it. The Crew documentation read for this project does not say which time zone a cron uses.

## The credit rule

- The nightly job runs with `--gates examples full`. These gates run pytest and spend no Kiro credits.
- The `reviewer` gate starts kiro-cli and spends credits. It is opt-in: add `"reviewer"` to `gates`. Then the job passes `--confirm-credits` to Red Rabbit, exactly once, and the report says `Kiro credits: USED.`
- Without `reviewer` the flag is never passed, and `--kiro-cli` and `--reviewer-agent` are never passed.
- The app sets no auto-approval anywhere. Crew asks for approval per tool call by default, so you approve each `run_nightly` call, or you run the script entry from your own scheduler. `run_nightly` is not on the agent's pre-approved list.
- The cron is a message to the agent, so each cron run spends model requests on your Kiro plan, even with the free gates. To spend none, leave the cron out and run the script:

```
python -m graveyard_shift nightly
```

  The script starts no model. Schedule it with Task Scheduler or cron. Use `report` to print the last report and `check-config` to validate.

## Safety

- The app runs the drill only as `python -m redrabbit drill ...`. Red Rabbit runs the rabbits in throwaway worktrees and has its own containment.
- It never writes to the drilled repository, the spec folder or the rabbits folder. It writes only under `out_dir`: `nights/<id>/` (the drill output, `drill.log`, `report.md`, `report.json`), `latest-report.md` and a lock file.
- Before it writes, deletes or reads anything under `out_dir`, it checks every entry from `out_dir` down to the target without following links. A symlink, a junction, a hard-linked file, or a real path outside `out_dir` is refused. A refused night ends as `NIGHT FAILED: unsafe_output` and stores nothing more; a refused read is a tool error. The drill's `--out` folder is created and checked before the drill starts. Each file is written through a fresh staging file opened with `O_CREAT|O_EXCL`.
- It deletes only real folders named like a night id under `out_dir/nights`, only to keep the newest `keep_runs`, and never the newest good night. It never follows or deletes a link. On Windows the delete walks the tree iteratively (never by recursion), opens each entry through a handle that does not follow reparse points, and removes it through that same handle; a subfolder swapped for a junction mid-delete is removed as a link, not followed into. An entry the app reaches only by name is re-checked for identity on its open handle before it is deleted.
- Raw drill output stays in `drill.log` inside the night folder. It is never posted.
- Text taken from a record (rabbit ids, claims) is cut to 4,096 characters, scrubbed of paths, e-mail addresses and secret shapes, and stripped of runs of capitalised words that may be a person's full name. Then the finished report is scanned again. Paths include drive, UNC, `file:`, rooted Windows paths with no drive (`\Users\...`), profile folders whose user name holds a space (`C:\Users\First Last\...`), `~user/`, POSIX roots, and `host:/path` remote paths (`server1:/home/x`, `10.0.0.5:/data`); secret shapes include URL credentials with dotless hosts (`redis://:pw@cache`), `Authorization:` headers with a `Basic`, `Bearer` or `Digest` credential, and GitLab `glpat-` tokens. E-mail addresses may be non-ASCII (`adä@example.com`), a lone surrogate in a claim is dropped rather than posted.
- A config, record or request that is JSON nested too deeply is rejected with a clear message. The MCP server keeps running after any bad line.

## Tests

```
python -m pytest tests -q
```

The tests need `pytest` and `hypothesis`. They use a stand-in `redrabbit` module on a temporary `PYTHONPATH` that writes canned records, so no real drill and no kiro-cli runs. They check the manifest against the documented fields, the cron and permission settings, config validation with hostile inputs, the command line for every gate set, the report from stored sample records, and the server.

## Honest limits

- The app has not been installed into a running Crew. It was built from the public App Kit description, and `kirocrew` was not started. Manifest details that the description did not cover are listed in `REPORT.md` of the build run, and may need adjusting.
- It has not been run against the real Red Rabbit. The tests use a stand-in that writes records shaped like Red Rabbit's. The fields read are `rabbits`, `answers`, `base_commit`, `plant_errors` and `skipped_rabbit_ids`.
- "Posts a report" means the agent's reply in the Crew session, plus the files under `out_dir`. The app has no chat-bot or webhook delivery of its own.
- The cron needs your approval for each run, or the script entry. Nothing here makes an unattended Crew run bypass approval.
- A timeout stops the drill process, not necessarily every process it started. Red Rabbit may leave a worktree under the system temp folder.
- Across seeds, a rabbit counts as caught if any seed caught it. This is this app's rule, and it may differ from how a Red Rabbit map rolls seeds up.
- A gate verdict is an observation about one planted bug. It is not proof that the code has no bugs.
- The scrubber uses patterns. It can cut harmless text, and a secret in an unusual shape could pass. Keep secrets out of spec text and rabbit claims.
- Name removal is a heuristic: it replaces runs of two or more name words, so it also replaces a Title Case phrase. It covers capitalised words, all-caps words (`ADA LOVELACE`), an honorific and a name (`Dr. Lovelace`), and two names joined by a comma (`Lovelace, Ada`). It still misses a single name on its own, a lowercase name, and a path that ends in a spaced user folder with nothing after it. Keep personal names out of rabbit claims.
- Pruning pins the checked `nights` directory throughout deletion. Windows tests exercise junction swaps with per-entry handles and identity checks. Linux tests, run as a plain user in WSL Ubuntu-24.04 with Python 3.12, exercise real renames and symlink swaps after the containment check and before deletion: outside content survives. On POSIX, the parent is opened with `O_DIRECTORY|O_NOFOLLOW`, its device/inode must match the check, and each night's identity is checked relative to that fd before `shutil.rmtree(name, dir_fd=fd)`. macOS has not been tested. Writing checks the staging file's identity before `os.replace`, and reading checks the opened file's identity; these checks do not prove safety against every ancestor rename. Keep `out_dir` writable by you only.
- Network-path detection: UNC and device paths, Windows drives of remote type, and Linux mounts of common network file systems. Other mounts are not detected.
- One repository per install. Run a second copy of the app for a second repository.
- The MCP command is `python`. If your system only has `python3`, change `command` in `app.json`.
- The UI page is unbuilt and untested.

## License

Apache-2.0 is the intended license. Add a `LICENSE` file before you publish.
