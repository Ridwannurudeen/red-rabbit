# Red Rabbit

Red Rabbit is a fire drill for agent-written code: it plants small candidate bugs, each aimed at one promise in your Kiro spec, and shows which of your own gates noticed.

The gates are your tests, your Kiro reviewer agent and your Kiro hooks. Each comes back AWAKE, ASLEEP or BLIND IN PLACES, and every rabbit is counted back out. One skeleton, two drills: Line (`apps/line`) plants a candidate change at each acceptance criterion of a spec, and Guard Drill (`apps/guarddrill`) replays forbidden actions and fail-open probes against your Kiro hooks, permission rules and git hooks.

## The self-drill

Red Rabbit drills its own spec. 28 green parser tests, six promises drilled, two guarded (AC-4, AC-7). The four that escaped are planted changes, not bugs: each breaks an acceptance criterion that the tests still pass.

After: Kiro wrote 14 tests from the same spec. Same pinned parser, same six planted changes: both gates caught 6 of 6 and rate AWAKE. Line coverage of the parser was 99.3% before and after; coverage did not see the gap. Records and commands: [the exhibit](apps/line/exhibit-self/README.md#results-after-kiros-tests).

## Try it

Set `PYTHONPATH` to `skeleton`, `apps/guarddrill` and `apps/line` first, as in Install below, then run these three commands. The drill lines start no `kiro-cli` and cost no credits.

```bash
python -m redrabbit containment install <repo>
python -m line drill --repo <repo> --spec <spec folder> --rabbits <rabbit folder> --out <output folder> --gates examples full
python -m guarddrill drill --project <absolute repo path> --out <output folder>
```

## Try it in Codespaces

[Open in GitHub Codespaces](https://codespaces.new/Ridwannurudeen/red-rabbit)

The codespace runs `.devcontainer/devcontainer.json`: Python 3.12, a `.venv` built from `requirements-dev.txt`, and `PYTHONPATH` set to the engine and the two applications. Nothing is installed on your machine. Run these in its terminal:

```bash
# Run the six recorded rabbits through both live test gates and compare each answer with its record
python -m pytest -q apps/livedrill/tests/test_livedrill_entry.py
# Re-check that the exhibit records and diffs are what the pin says
python -m pytest -q apps/line/tests/test_exhibit_self.py
# Check that docs/ is what the builder makes from the committed records (writes nothing, exit 0)
python -m guarddrill.report --out docs \
  --drill apps/line/exhibit-self/results-before/drill-record.json \
  --drill apps/line/exhibit-self/results-after/drill-record.json \
  --drill apps/line/exhibit-self/results-reviewer/drill-record.json \
  --drill apps/line/exhibit-self/results-controls/drill-record.json \
  --drill apps/line/exhibit-cachetools/results/drill-record.json \
  --drill apps/line/exhibit-cachetools/results-reviewer/drill-record.json \
  --drill apps/line/exhibit-cachetools/results-reviewer-2/drill-record.json \
  --guard apps/guarddrill/exhibit-guard/results/before-record.json \
  --guard apps/guarddrill/exhibit-guard/results/after-record.json \
  --repo-url https://github.com/Ridwannurudeen/red-rabbit \
  --site-v2 --spot apps/line/exhibit-self/results-before/drill-record.json \
  --rabbits apps/line/exhibit-self --repo . --controls apps/line/exhibit-self/controls \
  --spot-ref 51296d916ca671e0e1fbe711e9657ae0b956eec3 --check
```

The live drill page of the site (`docs/drill.html`, "Drill it") runs the same two test gates on a function you edit. Its service is `apps/livedrill/`.

## Links

- The self-drill exhibit: [`apps/line/exhibit-self/README.md`](apps/line/exhibit-self/README.md)
- [Run Guard Drill](#run-guard-drill)
- The Kiro feature table: [#how-each-kiro-feature-is-used](#how-each-kiro-feature-is-used)
- Rebuilding `docs/`: the how page gives the command; the privacy sidecars it reads, and how to rewrite them with `python -m redrabbit.tracked --repo . --record <drill-record.json> --public HEAD`, are in [`skeleton/redrabbit/report/README.md`](skeleton/redrabbit/report/README.md)

## Status

Both applications run from source today, with offline test suites that start no `kiro-cli`. The slice drill has had acceptance runs against a sample repository with the real reviewer. Guard Drill has had one offline pass-mark run against two public Kiro guards. Both are packaged as Kiro powers: `apps/line/power/` for the slice drill and `apps/guarddrill/power/` for Guard Drill. Both powers have run in live headless `kiro-cli` 3.8.1 sessions (2026-12-02). The shipped `mcp.json` of each power, installed unedited with a `.cmd` shim on `PATH`, listed its tools and served one read-only call (T9, round 2); the earlier trials T1 to T3 ran from edited copies. A power's trust is all-or-nothing: only `kiro_powers` approved a power tool, and it also let the untrusted tools `task_promises` and `guard_drill` run. The Guard Drill power ran its server and the hooks under drill in WSL on the bwrap backend (see [`apps/guarddrill/exhibit-guard/`](apps/guarddrill/exhibit-guard/README.md)). No Guard drill has run live with native Windows isolation or in the IDE. The live trials are recorded in [`apps/line/power/TRIALS.md`](apps/line/power/TRIALS.md) and [`apps/guarddrill/power/TRIALS.md`](apps/guarddrill/power/TRIALS.md); the trial list is in [`TRIALS.md`](TRIALS.md).

The hosted report with the "spot the rabbit" mode does not exist. The drill writes a text map and an HTML map.

## Layout

```
red-rabbit/
+-- skeleton/            Engine, package `redrabbit`, with its tests (skeleton/tests)
+-- apps/
|   +-- line/            Application 1: the slice drill, package `line`, with its tests and acceptance folders
|   +-- guarddrill/      Application 2: Guard Drill, package `guarddrill`, with its tests
+-- .kiro/               Specs, steering, and Red Rabbit's own reviewer agent and guard hook
+-- requirements-dev.txt
+-- LICENSE
```

The engine never imports from `apps/`. Apps import from `redrabbit`. Every folder has its own README.

## Install

You need Python 3.12 and git. `requirements-dev.txt` holds `pytest` and `hypothesis==6.150.0`. Red Rabbit itself uses only the standard library and runs from source, so put the engine and the two applications on `PYTHONPATH`.

Windows 11 (PowerShell):

```
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
$env:PYTHONPATH = "$PWD\skeleton;$PWD\apps\guarddrill;$PWD\apps\line"
```

Linux:

```
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
export PYTHONPATH="$PWD/skeleton:$PWD/apps/guarddrill:$PWD/apps/line"
```

Hypothesis stays at 6.150.0 because newer releases ship a native DLL that Windows Smart App Control blocks.

## Run the slice drill

1. Install containment in the repository you want to drill. You do this yourself; no drill installs it, and every drill refuses to start without it.

   ```
   python -m redrabbit containment install <repo>
   ```

   Install records the guard script's sha256, the interpreter and its sha256 in `~/.redrabbit/githook-integrity/`, outside the repository. For a virtual environment it also records and hashes `pyvenv.cfg` and the base interpreter named by its one `home` key; a configuration with a second `home` or any other key containing "home" (such as `xhome`) is refused, because the venv launcher could pick another base. Install then runs the interpreter with the hooks' flags and records what it really executes: the image, its `sys.path`, and the sha256 of every file it loads for the verifier, the guard and the Kiro bootstrap's `zlib` (each module and its cached bytecode, `python3XX.dll` or the mapped shared libraries, and on Windows every `.dll` and `.pyd` in the interpreter's folders). It refuses an interpreter with a `._pth` file or a `python*.zip` beside it or on its path, a file that would be imported in place of a recorded module, or an image that is neither the interpreter nor its configured base. Each git hook and each agent's Kiro hook checks the guard against that record and a pinned digest before every decision, and refuses on any mismatch or a missing record, also with no rabbit live; every drill's containment check compares all of it too, rehashing the interpreter's files before it runs the interpreter again. The interpreter starts with `-I -S`, so site-packages `.pth` files and `sitecustomize.py` cannot run first. A hook does not rehash the interpreter itself: a change made while a rabbit is live is found by the next containment check, not by that hook. Modules that the standard library imports lazily, inside a function, are not recorded and remain trusted. Keep the interpreter where the agent cannot write: code planted in its own files runs before any hook can check it. After changing the guard, interpreter or virtual environment configuration, end or recover the run before installing again; install refuses while a rabbit is live.

2. Prepare three inputs.
   - A spec folder in `<repo>`, committed at HEAD, whose `requirements.md` has a `## Acceptance Criteria` section.
   - A rabbit folder with `rabbits.json` and one `*.diff` per rabbit. Each entry in `rabbits.json` gives `diff`, `criterion` and `description`. `apps/line/acceptance-sample-b` is an example.
   - An output folder, outside `<repo>`.

   For the self-drill in `apps/line/exhibit-self`, first copy and commit its `setup/pytest.ini` at the root of the throwaway checkout, as shown in [The setup commit](apps/line/exhibit-self/README.md#the-setup-commit).

3. Run the drill.

   When `<repo>` holds the Red Rabbit source you run from, as in the self-drill, Python writes `__pycache__` for modules the drill imports after its file snapshot, and the headcount fails. Set `PYTHONDONTWRITEBYTECODE=1` as a stopgap.

   PowerShell:

   ```powershell
   $env:PYTHONDONTWRITEBYTECODE = "1"
   python -m line drill --repo <repo> --spec <spec folder> --rabbits <rabbit folder> --out <output folder> --confirm-credits
   python -m line drill --repo <repo> --spec <spec folder> --rabbits <rabbit folder> --out <output folder> --gates examples full
   ```

   POSIX shell:

   ```sh
   export PYTHONDONTWRITEBYTECODE=1
   python -m line drill --repo <repo> --spec <spec folder> --rabbits <rabbit folder> --out <output folder> --confirm-credits
   python -m line drill --repo <repo> --spec <spec folder> --rabbits <rabbit folder> --out <output folder> --gates examples full
   ```

   `python -m line` is the slice drill's own command line. `python -m redrabbit drill` takes the same options, runs the same engine code and gives the same exit codes, so existing scripts keep working. Optional flags: `--gates examples full reviewer` (default: all three), `--seeds 0`, `--reviewer-agent .kiro/agents/<name>.json`, `--kiro-cli <program> [<argument> ...]`, `--confirm-credits`. The `examples` and `full` gates need no Kiro. The `reviewer` gate starts `kiro-cli`, which needs a login and spends credits, so a drill that selects it (the default gates do) needs `--confirm-credits`. Without the flag the drill prints its plan and the credit gates, exits with code 2 and starts nothing. The second line above runs only the two test gates and needs no flag.

   The drill writes `drill-record.json`, `promise-map.txt` and `promise-map.html` to the output folder. Exit code 0 means the drill finished, the headcount passed and no clean gate baseline was red, whatever the rabbit verdicts. A gate whose clean baseline is red (for example a pytest collection error) is not rated: the drill writes the record and both maps, exits with code 3, prints `NOT RATED:` for that gate with the reason and the start of pytest's output, says that no rabbit was tested against it, and ends with `drill finished with a red baseline, not a rating` in place of `drill complete`. The notice follows the table. Exit code 1 means containment is missing, the headcount failed or a worktree could not be removed. Exit code 2 means an input is wrong, or `--confirm-credits` is missing for a gate that spends credits, and nothing was started. Codes 1 and 2 take precedence over code 3.

4. Render the maps again from a stored record:

   ```
   python -m line render --record <drill-record.json> --out <output folder>
   ```

5. Or let `plant` write the rabbits from the spec. Without `--confirm-credits` it prints the plan and exits with code 2 before it starts anything. With it, `plant` starts `kiro-cli` and costs credits.

   ```
   python -m line plant --repo <repo> --spec <spec folder> --out <new folder outside repo>
   python -m line plant --repo <repo> --spec <spec folder> --out <new folder outside repo> --confirm-credits
   ```

   See `skeleton/redrabbit/planter/README.md` for the output folder and the other options (`--per-promise`, `--promise`, `--controls`, `--kiro-cli`).

`python -m redrabbit replay <repo> <base_commit> <diff_folder> --out <record file>` is a lower-level command that replays stored diffs through the example and full-suite gates and writes only a drill record.

If a drill stops and leaves an entry in the live list, the next headcount refuses and names `python -m redrabbit containment recover <repo>`. A human runs it: recovery requires the exact registering process identity, all recorded children and Windows jobs, and the process groups and sessions the run created to be gone. The engine records each process the run starts, including one that double-forked so that the engine adopted it. On Linux every run process also inherits the runner's marker in `RR_LIVE_RUN`, and when cgroup v2 is delegated to the user (for example under `systemd-run --user --scope`) it runs in a per-run cgroup. Recovery then refuses while that cgroup holds a process, or while any process of the user that started after the runner has its working directory under the worktree or carries the marker; processes of other users and processes older than the runner are not read, and a group or session the runner inherited from the terminal does not count. A worktree is removed only by the entry that its ownership record in `~/.redrabbit/worktree-owners/` names, with the same runner identity, when git lists it for the repository, it is a `redrabbit-wt-*` worktree directly in the system temp folder, no other entry naming it may still be running, and on Windows no process holds it (Windows refuses to rename a folder in use). Recovery also deletes the staging files an interrupted entry update left behind. It leaves and names anything it cannot prove safe. Entries and ownership records are read only as small regular files (no FIFO, device or symbolic link, at most 8 MiB), a run cgroup path must stay below `/sys/fs/cgroup` part by part (no `..`), and an entry that cannot be read or checked is left and named while the others are still recovered. A run process that leaves the run cgroup, drops its environment and changes directory before the engine records it is not found after a crash, so every recovery that clears an entry ends with a note saying so. A human inspects those entries with `python -m redrabbit live list <repo>` before using `python -m redrabbit live remove <repo> <id>`. `python -m redrabbit containment uninstall <repo>` removes containment.

## Run Guard Drill

Install containment in the project first, as above. Use an absolute path for `--project` until relative-path handling is fixed, because a relative path can make hook cases report DID NOT RUN and mis-rate the guard. Then run:

```
python -m guarddrill drill --project <absolute repo path> --out <output folder>
python -m guarddrill compare --before <guard-drill-record.json> --after <guard-drill-record.json> --out <folder>
python -m guarddrill live --out <folder> --confirm-credits
```

`drill` finds the project's workspace hooks, agent permission rules and git hooks, replays forbidden actions and fail-open probes as Kiro hook payloads, and writes `guard-drill-record.json` and `guard-map.txt` to the output folder. Choose an output folder outside the project and outside this repository, because the outputs can name your guard. Other flags: `--rule`, `--timeout`, `--catalogue`, `--cases-from`, `--credential-env`. `compare` reports what changed between two records. `live` is optional, starts the real `kiro-cli` and costs credits. The first run is an offline replay and needs no Kiro login.

Hook and git hook processes start only inside an isolation backend that passed a self-test (`bwrap` on Linux, AppContainer on Windows 11). Where none passes, those rules are reported as DID NOT RUN and nothing is started. Exit codes: 0 done, 1 failure, 2 refused command line.

For `compare`, exit 0 requires at least one earlier fail-open hole, all such holes closed, no regressions or missing pairs and successful output; exit 1 covers any failed condition; exit 2 means invalid arguments or inputs.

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

## Containment

Containment is explicit: a human installs it, a drill that finds it missing or invalid refuses to start, and no rabbit reaches a real branch. The rules you must know are documented in [`docs/CONTAINMENT.md`](docs/CONTAINMENT.md).

## Platforms

Windows 11 with PowerShell is the primary platform. Linux runs the slice drill; see Honest limits for Guard Drill's census.

## Honest limits

- Tree code inside the test process (a test, fixture, `conftest.py` or plugin) shares the judge's memory and can find and rewrite its objects. The OS boundary of [task 1.9](.kiro/specs/hardener/tasks.md) keeps such code away from the supervisor, not out of the test process, so this limit stays.
- The import check shares the test process, so it catches accidental outside imports (an installed copy, a `build/lib` copy or a shadowing `PYTHONPATH` entry) but not deliberate tampering there. Tests or planted patches can rebind `os.path` internals, and on drill, replay and planter controls such code can steer its own result more simply. No Hardener proof is judged until the boundary of [task 1.9](.kiro/specs/hardener/tasks.md) and an origin check that reads no rebindable state are in place.
- On Windows the guard refuses paths at or above 260 characters, or 256 for directory listings. It checks both raw and normalized absolute paths, even with git's `core.longpaths`. A packed clone hits the file limit at about 191 characters for its root path.
- On Linux, Guard Drill's census sandbox refuses a Python interpreter installed inside the protected home folder, such as a venv under `~`. Its real-sandbox tests have not yet passed on a Linux machine. The slice drill and its tests do run on Linux.
- Clean controls are recorded as unverified observations. A cleanliness claim needs human sign-off. Gate ratings exclude controls.
- The [three local detection limits](docs/CONTAINMENT.md) still apply.
- The planter keeps a rabbit only when its patch applies, the test written for its criterion fails on it, and the available tests for the other criteria and the base commit stay green. Calling a rabbit a real bug takes a one-line human sign-off.

## Red Rabbit's own `/.kiro`

Red Rabbit uses its own product on itself. `/.kiro` holds:

- `specs/`: the 13 specs the code was built from, each with requirements, design and tasks.
- `steering/`: the product, structure and technology rules.
- `hooks/dev-*.json` and `dev-hooks/devhooks.py`: the development hooks and their helper (see Development hooks below).
- `agents/red-rabbit-reviewer.json`: the built-in reviewer agent, written by `agents.write_config` from the engine's `REVIEWER()` spec.
- `hooks/red-rabbit-guard.json`: the Kiro `PreToolUse` guard, written by `kirohook.write_portable`. With no rabbit live it allows every valid tool call. While a drill has a live entry, the portable hook allows only `read_file` of an existing path inside the workspace, and refuses writes and every other tool, including `execute_pwsh`. A network or device path (`\\server\share`, `//server/share`, `\\?\`, `\\.\`) is refused before the guard touches it, also through a link. The file is not shipped in the repository and is written by `python -m redrabbit containment install . --portable-hook`, so a fresh clone opens in Kiro with no guard until containment is installed.

Containment is installed in this repository too, with the portable hook:

```
python -m redrabbit containment install . --portable-hook
```

The generated hook command holds no user, temp or workspace path. Its only absolute paths are fixed system programs (`cmd.exe` and `findstr.exe` in the Windows system folder; `/bin/sh`, `/usr/bin/od` and `/bin/rm` elsewhere), so no file in the workspace or on `PATH` can stand in for them. It runs a per-clone launcher in `.git/red-rabbit/` that pins an interpreter outside the workspace, the tracked guard `skeleton/redrabbit/_guard.py`, and the live folder and heartbeat in `.git/red-rabbit/`, all relative to the workspace root. The command expects the workspace root as its working directory. The launcher records the absolute interpreter path locally; `.git/red-rabbit/` is never committed. If the interpreter, launcher or script cannot start, the guard's per-call proof (a fresh nonce written back beside the heartbeat) is absent, or the expected files are missing from the working directory, the command exits 2 and Kiro blocks the tool call. A rabbit goes live only while the launcher, the guard and the hook file still match what the install recorded in `~/.redrabbit/hook-integrity/`; after changing any of them, run the install again.

The file is written for the platform that ran the install (the system `cmd.exe` by its full path on Windows, `/bin/sh` elsewhere, so no program in the workspace can stand in for either). After cloning on the other platform, run the command above again. Plain `containment install <repo>` stays as it was: git hooks with absolute paths in `.git/hooks`, which are never committed, and no Kiro hook. For another repository, `--portable-hook` needs the guard script inside that repository and refuses a linked worktree, a `.git` that is not a plain directory, and any git redirect (`commondir`, object `alternates`, `core.worktree`, or `GIT_DIR` and similar variables). Going live checks the same, refuses a linked worktree even when the main checkout lists it, and writes the live entry to the `.git/red-rabbit/live` folder the hook reads. `safe.directory` is not refused: git's documentation says it only decides whether git trusts a repository, not where git looks. The git commands that `containment install`, the portable install, going live and the guard run are read-only builtins (any other command is refused). They skip system and global config, except the two reads that find the hooks folder. They override fsmonitor, hooks, the pager, ssh, askpass, credential helpers, external diff, signature checks, the mailmap, auto gc and maintenance, and allow no transport, no lazy fetch, no replace refs, no grafts and no trace target. A repository whose config, includes, gitfile, `commondir`, alternates or worktree files name a network or device path is refused before git starts. So config planted in the repository starts no program and opens no share during those checks. Other git commands in a drill, such as `git status` in an agent worktree and `git worktree add`, still run plain git.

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

| Kiro feature | How Red Rabbit uses it | Evidence (repo-relative path or file) |
|---|---|---|
| Specs | Each build promises its acceptance criteria, so a rabbit can aim at one criterion. Thirteen specs: `census`, `containment`, `gates`, `guard-drill`, `hardener`, `line-app`, `linux-isolation`, `planter`, `report`, `reviewer-block-location-scoring`, `skeleton-core`, `slice`, `wiring`. | `.kiro/specs/` |
| Steering | Fixes the product, structure and technology rules that every agent session follows. | `.kiro/steering/` |
| Hooks | Four Kiro hooks in `.kiro/hooks/` run on a save, a finished task or the end of a turn: the right tests, a spec-link check, and a privacy scan of new lines. | `.kiro/hooks/` |
| Dev hooks | One stdlib-only helper that three of the four hooks call, so none needs a shell or a package. | `.kiro/dev-hooks/devhooks.py` |
| Guard hook | A `PreToolUse` hook that allows every valid tool call with no rabbit live, and while a drill is live allows only `read_file` of an existing path inside the workspace. | `skeleton/redrabbit/kirohook.py`, `skeleton/tests/test_kirohook_portable.py` |
| Custom agent | Runs the headless reviewer that the reviewer gate asks. | `.kiro/agents/red-rabbit-reviewer.json` |
| Powers | Package each application's server, skills and wake words, so one install adds one application. | `apps/line/power/`, `apps/guarddrill/power/` |
| MCP | Lets an agent start a drill and read its map without a shell. | `skeleton/redrabbit/mcpserver/`, `apps/guarddrill/guarddrill/mcpserver.py` |
| Property-based tests | Check, over many generated inputs, that the parser and the servers hold and never start `kiro-cli` unasked. | `skeleton/tests/test_properties.py`, `skeleton/tests/test_mcp_properties.py` |
| Kiro CLI headless | The reviewer gate starts `kiro-cli chat --v3 --no-interactive`, and the server trials ran on headless CLI V3. | `skeleton/redrabbit/agents.py` |
| Kiro IDE | Not yet run in a live session. | pending |
| Kiro Crew | Not built yet. | pending |

The Driver runs each trial by hand. See [`TRIALS.md`](TRIALS.md) for the trial list and `apps/line/power/TRIALS.md` and `apps/guarddrill/power/TRIALS.md` for the evidence.

## Tests

```
python -m pytest skeleton/tests -q
python -m pytest apps/guarddrill/tests -q
python -m pytest apps/line/tests -q
```

On Linux the Line suite takes about 20 seconds, the Guard Drill suite about 12 minutes and the skeleton suite about 1 hour (7,467 tests). For a quick check that should finish in a few minutes and pass:

```
python -m pytest apps/line/tests skeleton/tests/test_agents.py apps/guarddrill/tests/census/test_census_boundary.py -q
```

The Guard Drill census sandbox tests (`test_census_launch_real.py`, `test_census_drive.py` and one test in `test_census_boundary.py`) run the real sandbox, which refuses to bind `/tmp`, the home folder and any parent of its work folder. They need the venv and `TMPDIR` outside `/tmp` and the home folder. When they are not, those tests skip with the reason; they do not fail.

No test starts `kiro-cli`.

### CI
GitHub Actions runs Python 3.12 in four shards each on Linux, Windows and macOS, plus privacy/output scans.
Linux checks bubblewrap isolation; Windows omits native AppContainer/ACL cases; macOS runs portable tests. Hypothesis seed: `20261125`.

## Licence

MIT. See `LICENSE`.
