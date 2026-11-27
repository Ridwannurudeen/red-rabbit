# Red Rabbit

Red Rabbit plants known-bad changes, called rabbits, and shows which of a team's own gates catch them. It runs each rabbit in a throwaway git worktree, so no rabbit reaches a real branch.

It has two applications on one engine. The slice drill (`apps/line`) plants one rabbit per acceptance criterion of a Kiro spec and sends it through example tests, the full test suite and a headless Kiro reviewer agent. Guard Drill (`apps/guarddrill`) replays forbidden actions and fail-open probes against a team's own Kiro hooks, agent permission rules and git hooks.

## Status

Both applications run from source today. The engine, the slice drill and Guard Drill have offline test suites that start no `kiro-cli`. The slice drill has had acceptance runs against a sample repository with the real reviewer. Guard Drill has had one offline pass-mark run against two public Kiro guards. Both applications are packaged as Kiro powers: `apps/line/power/` for the slice drill and `apps/guarddrill/power/` for Guard Drill. Neither power has been run in a live Kiro session yet (see the trial list below).

Not done yet:

- The hosted report with the "spot the rabbit" mode does not exist. The drill writes a text map and an HTML map.
- The five IDE exit-code trials of Guard Drill are not recorded. The map labels the IDE reading `per documentation, not confirmed`.
- Nothing plants rabbits for you. You supply the diffs.

## Layout

```
red-rabbit/
+-- skeleton/            Engine, package `redrabbit`, with its tests (skeleton/tests)
+-- apps/
|   +-- line/            Application 1: the slice drill (README and one acceptance rabbit set)
|   +-- guarddrill/      Application 2: Guard Drill, package `guarddrill`, with its tests
+-- .kiro/               Specs, steering, and Red Rabbit's own reviewer agent and guard hook
+-- requirements-dev.txt
+-- LICENSE
```

The engine never imports from `apps/`. Apps import from `redrabbit`. Every folder has its own README.

## Install

You need Python 3.12 and git. `requirements-dev.txt` holds `pytest` and `hypothesis==6.150.0`. Red Rabbit itself uses only the standard library and runs from source, so put the engine and Guard Drill on `PYTHONPATH`.

Windows 11 (PowerShell):

```
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
$env:PYTHONPATH = "$PWD\skeleton;$PWD\apps\guarddrill"
```

Linux:

```
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
export PYTHONPATH="$PWD/skeleton:$PWD/apps/guarddrill"
```

Hypothesis stays at 6.150.0 because newer releases ship a native DLL that Windows Smart App Control blocks.

## Run the slice drill

1. Install containment in the repository you want to drill. You do this yourself; no drill installs it, and every drill refuses to start without it.

   ```
   python -m redrabbit containment install <repo>
   ```

2. Prepare three inputs.
   - A spec folder in `<repo>`, committed at HEAD, whose `requirements.md` has a `## Acceptance Criteria` section.
   - A rabbit folder with `rabbits.json` and one `*.diff` per rabbit. Each entry in `rabbits.json` gives `diff`, `criterion` and `description`. `apps/line/acceptance-sample-b` is an example.
   - An output folder, outside `<repo>`.

3. Run the drill.

   ```
   python -m redrabbit drill --repo <repo> --spec <spec folder> --rabbits <rabbit folder> --out <output folder>
   ```

   Optional flags: `--gates examples full reviewer` (default: all three), `--seeds 0`, `--reviewer-agent .kiro/agents/<name>.json`, `--kiro-cli <program> [<argument> ...]`. The `examples` and `full` gates need no Kiro. The `reviewer` gate starts `kiro-cli`, which needs a login and spends credits.

   The drill writes `drill-record.json`, `promise-map.txt` and `promise-map.html` to the output folder. Exit code 0 means the drill finished and the headcount passed, whatever the verdicts. Exit code 1 means containment is missing, the headcount failed or a worktree could not be removed. Exit code 2 means an input is wrong and nothing was started.

4. Render the maps again from a stored record:

   ```
   python -m redrabbit render --record <drill-record.json> --out <output folder>
   ```

`python -m redrabbit replay <repo> <base_commit> <diff_folder> --out <record file>` is a lower-level command that replays stored diffs through the example and full-suite gates and writes only a drill record.

If a drill stops and leaves an entry in the live list, a human clears it with `python -m redrabbit live list <repo>` and `python -m redrabbit live remove <repo> <id>`. `python -m redrabbit containment uninstall <repo>` removes containment.

## Run Guard Drill

Install containment in the project first, as above. Then run:

```
python -m guarddrill drill --project <repo> --out <output folder>
python -m guarddrill compare --before <guard-drill-record.json> --after <guard-drill-record.json> --out <folder>
python -m guarddrill live --out <folder> --confirm-credits
```

`drill` finds the project's workspace hooks, agent permission rules and git hooks, replays forbidden actions and fail-open probes as Kiro hook payloads, and writes `guard-drill-record.json` and `guard-map.txt` to the output folder. Choose an output folder outside the project and outside this repository, because the outputs can name your guard. Other flags: `--rule`, `--timeout`, `--catalogue`, `--cases-from`, `--credential-env`. `compare` reports what changed between two records. `live` is optional, starts the real `kiro-cli` and costs credits. The first run is an offline replay and needs no Kiro login.

Hook and git hook processes start only inside an isolation backend that passed a self-test (`bwrap` on Linux, AppContainer on Windows 11). Where none passes, those rules are reported as DID NOT RUN and nothing is started. Exit codes: 0 done, 1 failure, 2 refused command line.

## What the answers mean

Every gate gives one of four answers for each rabbit.

| Answer | Meaning |
| --- | --- |
| `CAUGHT` | The gate stopped the rabbit: a test failed, the reviewer named the broken promise, or the guard exited 2. |
| `ESCAPED` | The gate let the rabbit through. |
| `DID_NOT_RUN` | The gate produced no evidence: a timeout, a start failure, a reply without a valid verdict line, a changed file or an unattributable process. It never counts for or against a gate. |
| `BLOCKED_ELSEWHERE` | Shown as BLOCKED ELSEWHERE. A user reviewer BLOCK that carries a location pointed away from this rabbit's changed file and new-side hunk (3 lines of tolerance). It is tallied separately, is never CAUGHT, ESCAPED or DID_NOT_RUN, and counts as a miss for the rating. |

Guard Drill words the same answers per rule: HELD is CAUGHT, LET THROUGH is ESCAPED, DID NOT RUN is DID_NOT_RUN. It adds NOT DECIDED for a rule that matched but was decided by another entry of the same permission config. The map also keeps "the model refused to try" apart from "the guard held".

A gate with CAUGHT answers and no ESCAPED or BLOCKED_ELSEWHERE answers rates AWAKE. A gate with no CAUGHT answers and any ESCAPED or BLOCKED_ELSEWHERE answer rates ASLEEP. A gate with CAUGHT answers and any ESCAPED or BLOCKED_ELSEWHERE answer rates BLIND IN PLACES. A gate with only DID_NOT_RUN answers, or no decisions, rates NOT RATED. The ESCAPED and BLOCKED_ELSEWHERE counts stay separate in the tally.

## Reviewer engine

The reviewer agent runs on Kiro's V3 engine: every launch is `kiro-cli chat --v3 --no-interactive --agent <name> --trust-tools=read_file <prompt>`. The V2 engine in kiro-cli 3.5 does not load project agents in headless mode. The drill record stores `engine: v3`.

## Containment rules you must know

- Containment is explicit. A human installs it, and a drill that finds it missing or invalid exits 1.
- Run drills on a quiet repository. Around each run the engine compares the repository's files before and after. A difference, including an edit you make while the drill runs, answers DID_NOT_RUN.
- A contained run takes a machine-wide turn. Only one contained run goes at a time per machine and session (Windows), so a second drill waits for the first.
- On Windows, a process launched through WMI or the Task Scheduler that the engine cannot attribute to the run makes the answer DID_NOT_RUN. On Linux, a live child of the engine that is new since the run began and cannot be attributed does the same. The engine never kills such a process, because it may be yours.
- So run drills on a quiet machine with no other heavy jobs, and start no scheduled tasks during a drill.
- Agents get no shell. A hook that cannot start counts as no block in Kiro, so the engine runs a preflight probe before each agent and checks a heartbeat file.
- Three things cannot be detected locally: a push by URL to an unconfigured remote, rabbit code that pushes to a configured remote and deletes what it pushed before the gate exits, and a process launched through a system service under another account. `skeleton/README.md` has the full threat model.

## Platforms

Windows 11 with PowerShell is the primary platform. Linux is supported.

## Red Rabbit's own `/.kiro`

Red Rabbit uses its own product on itself. `/.kiro` holds:

- `specs/`: the specs the code was built from (`skeleton-core`, `containment`, `gates`, `slice`, `guard-drill`), each with requirements, design and tasks.
- `steering/`: the product, structure and technology rules.
- `hooks/dev-*.json` and `dev-hooks/devhooks.py`: the development hooks and their helper (see Development hooks below).
- `agents/red-rabbit-reviewer.json`: the built-in reviewer agent, written by `agents.write_config` from the engine's `REVIEWER()` spec.
- `hooks/red-rabbit-guard.json`: the Kiro `PreToolUse` guard, written by `kirohook.write_portable`. With no rabbit live it allows every tool call. While a drill has a live entry, it allows only `read_file`, `fs_write` and `str_replace`, and refuses everything else, including `execute_pwsh`. The file is not shipped in the repository and is written by `python -m redrabbit containment install . --portable-hook`, so a fresh clone opens in Kiro with no guard until containment is installed.

Containment is installed in this repository too, with the portable hook:

```
python -m redrabbit containment install . --portable-hook
```

The committed hook command holds no user, temp or absolute path. It runs `python` (`python3` off Windows) from `PATH`, the tracked guard `skeleton/redrabbit/_guard.py`, and the live folder and heartbeat in `.git/red-rabbit/`, all relative to the workspace root, which Kiro uses as the working directory of a workspace hook. `.git/red-rabbit/` is per clone and never committed. If the interpreter or the script cannot start, or the hook runs from another folder, the command exits 2 and Kiro blocks the tool call.

The file is written for the platform that ran the install (`cmd /d /c` on Windows, `sh -c` elsewhere). After cloning on the other platform, run the command above again. Plain `containment install <repo>` stays as it was: git hooks with absolute paths in `.git/hooks`, which are never committed, and no Kiro hook. For another repository, `--portable-hook` needs the guard script inside that repository and refuses a linked worktree.

## Development hooks

Four Kiro hooks are committed in `.kiro/hooks/` for people who work on Red Rabbit itself. They are separate from the run-time guard `red-rabbit-guard.json` above, which stays untracked. None of them blocks a tool call or a clone. The three that run a command call one stdlib-only helper, `.kiro/dev-hooks/devhooks.py`, through `python3`, then `python`, from the workspace root. If neither is on `PATH`, or git, pytest or hypothesis is missing, the hook prints one line saying it was skipped and exits 0. File names are passed as arguments, never inside a shell string, and no hook holds a user name or an absolute path.

| Hook file | When it fires | What it does |
|---|---|---|
| `dev-focused-tests.json` | A Python file under `skeleton/redrabbit/` or `apps/` is saved. | Runs only the test files of that module (`skeleton/tests/test_<module>*.py`, or `apps/<app>/tests/test_<module>*.py`; a saved test file runs itself), with the strict Git profile `GIT_CONFIG_PARAMETERS="'safe.bareRepository=explicit' 'core.fsmonitor='"` and `PYTHONPATH` set to `skeleton` and `apps/guarddrill`. It runs at most 8 files and prints the last lines of the pytest output. |
| `dev-task-done-reminder.json` | A spec task is completed. | Reminds the agent to run the tests of the files the task changed, to tick the box in that spec's `tasks.md` only when those tests passed, and to keep the task's `_Requirements:` line pointing at criteria that exist. It runs no command. |
| `dev-privacy-check.json` | The agent finishes its turn. | Uses `git status` to find changed files, scans only added lines from `git diff -U0 HEAD` for tracked files (staged and unstaged together), and scans whole untracked text files for user and scratch paths. Reports each hit with file and line on stderr on every invocation while those additions remain. It emits no Stop decision and always exits 0. |
| `dev-spec-links.json` | `requirements.md`, `design.md` or `tasks.md` under `.kiro/specs/` is saved. | Checks that tasks and design only cite criterion ids (`N.M`, or `AC-n` in specs that use those labels) that `requirements.md` defines, and lists criterion ids that neither `tasks.md` nor `design.md` cites. It reports only. |

To turn a hook off, toggle it in Kiro's Agent Hooks panel using its per-hook `enabled` flag. Toggling rewrites the committed JSON file in your checkout, so review that change before committing it. You can also delete its file from `.kiro/hooks/` in your clone (`git restore` brings it back) or move it out of that folder. Do not commit the deletion unless the team agreed. The guard hook is not affected. `skeleton/tests/test_dev_hooks.py` checks every committed hook file for the format, for absolute paths and for the skip-and-exit-0 behaviour.

Guard Drill lists these four development hooks as `workspace_hook` rules marked "not drillable"; they do not change verdicts.

## How each Kiro feature is used

| Kiro feature | Its one job here | The file that proves it |
|---|---|---|
| Specs | State what each build promises, so that each acceptance criterion gets one rabbit and each task names the criteria it implements. | `.kiro/specs/` |
| Steering | Fix the language, input and output, worktree and product rules that every agent session follows. | `.kiro/steering/` |
| Custom agents | Run the headless reviewer that the reviewer gate asks. | `.kiro/agents/red-rabbit-reviewer.json` |
| Hooks | Act on a Kiro event with no person in the loop: refuse a forbidden tool call (the guard hook is not tracked: `python -m redrabbit containment install . --portable-hook` writes it locally; plain `containment install` writes no Kiro hook), and drill a finished task (blocked: the task ID is unproven, see T10). | `skeleton/redrabbit/kirohook.py`, `skeleton/tests/test_kirohook_portable.py`, `apps/line/docs/post-task-drill.json` |
| MCP server | Let an agent start a drill and read its map without a shell. | `skeleton/redrabbit/mcpserver/`, `apps/guarddrill/guarddrill/mcpserver.py` |
| Powers | Package each application's server, skills and wake words, so that one install adds one application. | `apps/line/power/`, `apps/guarddrill/power/` |
| Property tests | Check, for many generated inputs, that the server refuses bad arguments and never starts `kiro-cli` unasked. | `skeleton/tests/test_mcp_properties.py` |

Verified in a live session, or not yet run. The Driver runs each trial by hand and records it in `apps/line/power/TRIALS.md` and `apps/guarddrill/power/TRIALS.md`. When a trial is run, its line there gives the date and the Kiro version.

| Trial | Status |
|---|---|
| T1 | passed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25), Line workspace server only: 3 `map` calls ok, 0 `map` tool_error in the server's own log; Guard equivalent trials and installed Powers not verified |
| T2 | passed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25), Line workspace server only: trust `@rr/map` only, `task_promises` denied before execution, zero calls in the server's own log; Guard equivalent trials and installed Powers not verified |
| T3 | not yet run |
| T4 | not yet run |
| T5 | not yet run |
| T6 | not yet run |
| T7 | not yet run |
| T8 | not yet run |
| T9 | not yet run |
| T10 | failed on headless CLI V3 (kiro-cli 3.5.0, 2026-11-25): the task identifier oracle did not prove the task ID, so automatic post-task drilling stays blocked; no IDE result |
| T11 | not yet run |
| T12 | passed (git 2.54.0.windows.1, 2026-11-25) for the original committed wiring HEAD d833d365 against base 56090d19: 66 paths, NO LISTED PATH; pre-merge committed wiring only, excludes main and later uncommitted integration fixes |
| T13 | not yet run |

## Tests

```
python -m pytest skeleton/tests -q
python -m pytest apps/guarddrill/tests -q
```

No test starts `kiro-cli`.

## Licence

MIT. See `LICENSE`.