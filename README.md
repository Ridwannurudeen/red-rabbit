# RedRabbit

**RedRabbit audits what your green tests actually protect.**

On one pinned parser, the full parser gate caught 2 of 6 planted requirement violations with 28 tests. Kiro added 14 tests from the same spec. The 42 tests caught all six. Parser line coverage stayed at 140/141 (99.3%). [Before record][before] · [After record][after] · [Coverage measurement][coverage]

One change turned `ac-1` into `AC-1`. The spec says to keep the label exactly as written. The original suite passed. The added test failed on that change. [The planted change][ac2diff] · [The exact test][ac2test] · [Its recorded failure][ac2failure]

Judges: [`TESTING.md`](TESTING.md) has one button, one command and the platform table.

## Try it in 30 seconds

1. Open the [live drill](https://redrabbit.watch/drill.html). Pick **AC-2**, select **Load the recorded rabbit**, then press **Run**. **Tests before**, the original tests, answers `ESCAPED`. **Tests after**, with Kiro's tests, answers `CAUGHT`. Nothing to install, no sign-in.
2. [Open in GitHub Codespaces](https://codespaces.new/Ridwannurudeen/red-rabbit) and run `python -m pytest -q apps/livedrill/tests/test_livedrill_entry.py`. It replays the six recorded rabbits and compares every answer with its record.

## How each Kiro feature is used

| Kiro feature | How Red Rabbit uses it | Evidence (repo-relative path or file) |
|---|---|---|
| Specs | Gives Line a written acceptance criterion to target with each planted change, so a rabbit aims at one written criterion and a miss names the promise it broke. | `.kiro/specs/` |
| Steering | Fixes the product, structure and technology rules that every agent session follows, so sessions keep worktrees in the system temp folder and Hypothesis at its pinned version. | `.kiro/steering/` |
| Hooks | Four Kiro hooks in `.kiro/hooks/` run on a save, a finished task or the end of a turn: the right tests, a spec-link check, and a privacy scan of new lines, so a failing test or a private path shows up in the turn that caused it. | `.kiro/hooks/` |
| Dev hooks | Three hooks invoke a standard-library helper through the shell, which prints one line and exits 0 when Python, git, pytest or hypothesis is missing. | `.kiro/dev-hooks/devhooks.py` |
| Guard hook | A `PreToolUse` hook that allows every valid tool call with no rabbit live, and while a drill is live allows only `read_file` of an existing path inside the workspace, so an agent cannot write files or run commands through Kiro tools while a rabbit is live. | `skeleton/redrabbit/kirohook.py`, `skeleton/tests/test_kirohook_portable.py` |
| Custom agent | Runs the headless reviewer that the reviewer gate asks, so the reviewer gets its own verdict beside the two test gates. | `.kiro/agents/red-rabbit-reviewer.json` |
| Powers | Package each application's server, skills and wake words into a power, which starts nothing until a tool is called. Each power requires its Python server installed on PATH. | `apps/line/power/`, `apps/guarddrill/power/` |
| MCP | Lets an agent start a drill and read its map without a shell, so the server, not the agent, asks for credit consent before starting Kiro. | `skeleton/redrabbit/mcpserver/`, `apps/guarddrill/guarddrill/mcpserver.py` |
| Property-based tests | Check, over many generated inputs, that the parser and the servers hold and never start `kiro-cli` unasked, so the no-start rule is checked beyond hand-written examples. | `skeleton/tests/test_properties.py`, `skeleton/tests/test_mcp_properties.py` |
| Kiro CLI headless | The reviewer gate starts `kiro-cli chat --v3 --no-interactive`, and the server trials ran on headless CLI V3, which lets a drill run the reviewer without an open Kiro session. | `skeleton/redrabbit/agents.py` |
| Kiro IDE | Not run in a live session. Disclosed under Honest limits. | pending |
| Kiro Crew | Graveyard Shift has one recorded night and no verified Crew scheduler run. Disclosed under Honest limits. | pending |

The Driver runs each trial by hand. See [`TRIALS.md`](TRIALS.md) for the trial list and `apps/line/power/TRIALS.md` and `apps/guarddrill/power/TRIALS.md` for the evidence.

## Who wrote this code

Kiro wrote the code, tests and specs through spec tasks, hooks and steering. Many fix rounds and some earlier pieces were written by other AI coding tools: OpenAI Codex, Claude Opus and DeepSeek. Kiro is rewriting that code from the specs, module by module, with the tests frozen.

Kiro's share of the lines at trunk commit `261131d`:

- Product code: 77.9% (62,558 Kiro lines, 17,726 other).
- Tests: 72.3% (92,367 Kiro lines, 35,381 other).
- Specs: 90.7% (20,143 Kiro lines, 2,073 other).
- Overall: 76.0%.

These shares will be measured again on the submitted commit.

How it was measured: `git blame` of every tracked line on that commit gives each line to the commit that last wrote it. A commit counts as Kiro's when it was made inside a recorded Kiro run on that branch, or, before 25 Nov 2026, when its message says Kiro wrote it. Lines edited by both within minutes, and merge lines, are left out of both sides.

How to check it: Rewrite commits name the spec task or requirement they close, for example `15e9fcd` (task 12.2, the Output_Scan rewrite). You can follow a requirement to its task, commit and code in [`.kiro/specs/`](.kiro/specs/) and `git log`.

## Try Line live

[Open the live drill](https://redrabbit.watch/drill.html). Choose **AC-2**, select **Load the recorded rabbit**, then select **Run**.

The change is recorded. The test run is live. A container runs the submitted function, and a trusted grader checks its answers. For this change, **Tests before** says `ESCAPED`. **Tests after** says `CAUGHT` and names the test that caught it. [How the live grader works][live-service] · [Test against the records][replay-test]

**Recorded fallback.** [Read the saved results](https://redrabbit.watch/drill.html#recorded). The Kiro reviewer verdict shown there comes from a recorded run.

## See Guard Drill

[See the missing-policy case](https://redrabbit.watch/guard.html#fix-h). What should a guard do when its policy file is missing? The original guard allowed the action. The revised guard refused it. The recorded answers are `LET THROUGH` and `HELD`.

The fix closed 1 of 5 holes in that comparison. Four stayed open, including the case where the hook itself was missing. A later offline run closed 2 of the original 5. The missing hook and both missing interpreter cases still let the action through. [Comparison shown on the site][guard-first] · [Recorded Kiro run][guard-live-record] · [Later offline comparison][guard-later]

## Try it in Codespaces

[Open in GitHub Codespaces](https://codespaces.new/Ridwannurudeen/red-rabbit). Run `python -m pytest -q apps/livedrill/tests/test_livedrill_entry.py` to replay the recorded changes through the grader and compare the verdicts, failing test names and counts. This check runs without Docker. [Replay test][replay-test]

Run `python -m pytest -q apps/line/tests/test_exhibit_self.py` to check the exhibit files against the pin. [Exhibit checks][exhibit-test]

The codespace runs `.devcontainer/devcontainer.json`: Python 3.12, a `.venv` built from `requirements-dev.txt`, and `PYTHONPATH` set to the engine and the two applications. Nothing is installed on your machine.

## Install

To run Line or Guard Drill on your own checkout, install Python 3.12 and Git. Create a virtual environment, install `requirements-dev.txt`, and put the engine and both apps on `PYTHONPATH`. [Development environment][devcontainer] · [Dependencies][dependencies]

`requirements-dev.txt` holds `pytest` and `hypothesis==6.150.0`. Pytest gates require the development dependencies.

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

## How the skeleton is shared

A rabbit gives a check something it should catch. A gate adapter runs the check. The drill record keeps the answer and the evidence behind it.

```text
Shared skeleton
    Rabbit format → Gate adapter → Drill record → Gate rating
                                                  AWAKE
                                                  BLIND IN PLACES
                                                  ASLEEP
                                                  NOT RATED

Line adds spec targeting.      Plant a change against a written criterion.
Guard Drill adds hook replay.  Try an action that a rule should refuse.
```

Line ties a missed change to the criterion it breaks and the gate that missed it. Guard Drill records what each rule did. Its report uses `HELD` for a catch and `LET THROUGH` for a miss. [Engine record][engine-record] · [Guard record][guard-record] · [Shared rating rule][rating] · [Guard use of that rule][guard-rating]

## How Kiro built it

Kiro wrote the specs, steering files and development hooks. The current root `.kiro` tree has 15 spec folders. Fourteen contain requirements, design and tasks. The reviewer location scoring spec uses a bugfix document. Three steering files set the product, structure and technology rules. [Spec tree][specs] · [Live drill requirements][live-spec] · [Reviewer bugfix spec][bugfix-spec] · [Steering files][steering]

Four development hooks run focused tests, check spec links, scan new text for private paths or remind the builder to verify a finished task. Three call the same helper. One custom reviewer agent reads a planted change and gives a verdict. The reviewer runs through headless `kiro-cli` V3. [Hook files][hooks] · [Hook helper][hook-helper] · [Reviewer definition][reviewer] · [CLI launch][cli-launch]

Line and Guard Drill each ship a Kiro power with an MCP server. Hypothesis generates parser inputs and checks that the server asks for credit consent before starting Kiro. [Line power][line-power] · [Guard Drill power][guard-power] · [Parser properties][parser-properties] · [Server consent property][consent-property]

The power trials found a permission boundary worth checking. On `kiro-cli` 3.8.1, approving `kiro_powers` to read a map also admitted tools outside the requested list. Line’s `task_promises` reached its server and returned a task lookup error. Guard Drill’s `guard_drill` ran. In a separate trial, each shipped power served one map read with its manifest installed unchanged. [Line trials][line-trials] · [Guard Drill trials][guard-trials]

The detailed setup is under [Kiro setup in this repository](#kiro-setup-in-this-repository). The feature table is under [How each Kiro feature is used](#how-each-kiro-feature-is-used).

## Prior art

mutmut, Stryker, PIT and Cosmic Ray change code to see whether tests catch it, and Meta’s ACH pairs targeted faults with tests generated by a language model. RedRabbit uses a written acceptance criterion as the unit of evidence, names the test or reviewer gate that missed it, and applies the same drill to hooks and permission rules. [mutmut][mutmut] · [Stryker][stryker] · [PIT][pit] · [Cosmic Ray][cosmic] · [Meta ACH][ach]

## Status

The [hosted report](https://redrabbit.watch/) is available. You can play Spot the Rabbit, [run Line live](https://redrabbit.watch/drill.html), or [read the recorded Guard Drill comparison](https://redrabbit.watch/guard.html#fix-h). Both apps also run from source and ship as Kiro powers. [Line power in `apps/line/power/`][line-power] · [Guard Drill power in `apps/guarddrill/power/`][guard-power]

The offline test suites start no `kiro-cli`. The recorded Guard Drill ran in WSL on the bwrap backend (see [`apps/guarddrill/exhibit-guard/`](apps/guarddrill/exhibit-guard/README.md)). The trial list is in [`TRIALS.md`](TRIALS.md). The limits are under [Honest limits](#honest-limits).

## Go deeper

[Parser exhibit][coverage] · [Run the slice drill](#run-the-slice-drill) · [Run Guard Drill](#run-guard-drill) · [What the answers mean](#what-the-answers-mean) · [Rebuild the report](https://redrabbit.watch/how.html#rebuild) · [Containment][containment]

## Rebuild the report

The privacy sidecars the builder reads, and how to rewrite them with `python -m redrabbit.tracked --repo . --record <drill-record.json> --public HEAD`, are in [`skeleton/redrabbit/report/README.md`](skeleton/redrabbit/report/README.md). This command checks that `docs/` is what the builder makes from the committed records. It writes nothing and exits 0 when they match:

```bash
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

The engine never imports from `apps/`. Apps import from `redrabbit`.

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

   PowerShell:

   ```powershell
   python -m line drill --repo <repo> --spec <spec folder> --rabbits <rabbit folder> --out <output folder> --confirm-credits
   python -m line drill --repo <repo> --spec <spec folder> --rabbits <rabbit folder> --out <output folder> --gates examples full
   ```

   POSIX shell:

   ```sh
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

Hook and git hook processes start only inside an isolation backend that passed a self-test (`bwrap` on Linux, the native Windows AppContainer backend is unfinished and does not pass). Guard Drill skips hook execution when isolation fails. Permission rules can still run. The skipped hook and git hook rules are reported as DID NOT RUN. Exit codes: 0 done, 1 failure, 2 refused command line.

For `compare`, exit 0 requires at least one earlier fail-open hole, all such holes closed, no regressions or missing pairs and successful output; exit 1 covers any failed condition; exit 2 means invalid arguments or inputs.

## What the answers mean

Every gate gives one of four answers for each rabbit.

| Answer | Meaning |
| --- | --- |
| `CAUGHT` | The gate stopped the rabbit: a test failed, the reviewer named the broken promise, or the guard exited 2. |
| `ESCAPED` | The gate let the rabbit through. |
| `DID_NOT_RUN` | The gate produced no evidence: a timeout, a start failure, a reply without a valid verdict line, a changed file or an unattributable process. Refused target launches produce `DID_NOT_RUN` and count zero starts. It never counts for or against a gate. |
| `BLOCKED_ELSEWHERE` | Shown as BLOCKED ELSEWHERE. A user reviewer BLOCK that carries a location pointed away from this rabbit's changed file and new-side hunk (3 lines of tolerance). It is tallied separately, is never CAUGHT, ESCAPED or DID_NOT_RUN, and counts as a miss for the rating. |

Guard Drill words the same answers per rule: HELD is CAUGHT, LET THROUGH is ESCAPED, DID NOT RUN is DID_NOT_RUN. It adds NOT DECIDED for a rule that matched but was decided by another entry of the same permission config. The map also keeps "the model refused to try" apart from "the guard held".

A gate with CAUGHT answers and no ESCAPED or BLOCKED_ELSEWHERE answers rates AWAKE. A gate with no CAUGHT answers and any ESCAPED or BLOCKED_ELSEWHERE answer rates ASLEEP. A gate with CAUGHT answers and any ESCAPED or BLOCKED_ELSEWHERE answer rates BLIND IN PLACES. A gate with only DID_NOT_RUN answers, or no decisions, rates NOT RATED. The ESCAPED and BLOCKED_ELSEWHERE counts stay separate in the tally.

## Reviewer engine

The reviewer agent runs on Kiro's V3 engine: every launch is `kiro-cli chat --v3 --no-interactive --agent <name> --trust-tools=read_file <prompt>`. The V2 engine in kiro-cli 3.5 does not load project agents in headless mode. The drill record stores `engine: v3`.

## Containment

Containment is explicit: a human installs it, a drill that finds it missing or invalid refuses to start, and no rabbit reaches a real branch. The rules you must know are documented in [`docs/CONTAINMENT.md`](docs/CONTAINMENT.md).

## Platforms

Linux runs the slice drill and its offline tests. Windows 11 with PowerShell runs the offline tests, but native Windows isolation for Guard Drill is unfinished and fails closed (see [Honest limits](#honest-limits)). [`TESTING.md`](TESTING.md) names what is tested where.

## Kiro setup in this repository

Red Rabbit uses its own product on itself. The runtime guard and the hooks of `/.kiro` are set up as follows. The narrative is under [How Kiro built it](#how-kiro-built-it).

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

## Tests

```
python -m pytest skeleton/tests -q
python -m pytest apps/guarddrill/tests -q
python -m pytest apps/line/tests -q
```

These are historical Linux timings and counts. On Linux the Line suite took about 20 seconds, the Guard Drill suite about 12 minutes and the skeleton suite about 1 hour (7,467 tests). For a quick check that should finish in a few minutes and pass:

```
python -m pytest apps/line/tests skeleton/tests/test_agents.py apps/guarddrill/tests/census/test_census_boundary.py -q
```

The Guard Drill census sandbox tests (`test_census_launch_real.py`, `test_census_drive.py` and one test in `test_census_boundary.py`) run the real sandbox, which refuses to bind `/tmp`, the home folder and any parent of its work folder. They need the venv and `TMPDIR` outside `/tmp` and the home folder. When they are not, those tests skip with the reason; they do not fail.

No test starts `kiro-cli`.

### CI
GitHub Actions runs Python 3.12 in four shards each on Linux, Windows and macOS, plus privacy/output scans.
Linux checks bubblewrap isolation; Windows omits native AppContainer/ACL cases; macOS runs portable tests. Hypothesis seed: `20261125`.
The last recorded public Linux and macOS CI runs, at commit `128efa0`, failed. No CI rerun result after the CI fix is recorded in this repository; see the Actions tab for the current result.

## Licence

RedRabbit uses the MIT licence. The cachetools source lines reproduced in the exhibit diffs retain the upstream MIT licence and copyright of Thomas Kemmer. [RedRabbit licence][licence] · [Exhibit attribution][cachetools] · [cachetools licence at the exhibit pin][ct-licence]

## Honest limits

- Tree code inside the test process (a test, fixture, `conftest.py` or plugin) shares the judge's memory and can find and rewrite its objects. The OS boundary of [task 1.9](.kiro/specs/hardener/tasks.md) keeps such code away from the supervisor, not out of the test process, so this limit stays.
- The import check shares the test process, so it catches accidental outside imports (an installed copy, a `build/lib` copy or a shadowing `PYTHONPATH` entry) but not deliberate tampering there. Tests or planted patches can rebind `os.path` internals, and on drill, replay and planter controls such code can steer its own result more simply. Hardener's boundary and origin checks exist. Test code can still influence its verdict.
- On Windows the guard refuses paths at or above 260 characters, or 256 for directory listings. It checks both raw and normalized absolute paths, even with git's `core.longpaths`. A packed clone hits the file limit at about 191 characters for its root path.
- On Linux, Guard Drill's census sandbox refuses a Python interpreter installed inside the protected home folder, such as a venv under `~`. Four real census checks passed in WSL. Codespaces isolation, Landlock ABI 0 and 4+, ARM64 and musl remain unverified. Guard records omit layer details. The slice drill and its tests do run on Linux.
- Clean controls are recorded as unverified observations. A cleanliness claim needs human sign-off. Gate ratings exclude controls.
- The [three local detection limits](docs/CONTAINMENT.md) still apply.
- The planter keeps a rabbit only when its patch applies, the test written for its criterion fails on it, and the available tests for the other criteria and the base commit stay green. Calling a rabbit a real bug takes a one-line human sign-off.

- **Native Windows isolation.** Native Windows isolation for Guard Drill (AppContainer) is unfinished and does not pass. Guard Drill skips hook execution when isolation fails. Permission rules can still run. The separate Windows Hardener probe timed out, refused proof and left profiles and access grants. The recorded Guard Drill ran in WSL on the bwrap backend. Windows 11 runs the offline tests. See [`TESTING.md`](TESTING.md) for what is tested where.
- **Records and runs.** Sign-off is editable record text. Collection or fixture failures can leave no evidence. Git checks can miss ignored or index-hidden changes and follow local pointers. Large configurations and link walks can exceed deadlines. Slice drills have no default deadline. Tracking can miss brief children or brokered work. Recovery can take minutes. Use an absolute project path and temporary storage outside OneDrive. The browser waits 75 seconds against a 90-second queue. Paid Planter Sample B remains unverified. The second Guard record predates today’s hook.
- **Scope.** The headline experiment covers six planted changes to one parser. Each change breaks a written promise. The records show which of those changes escaped the selected tests. [Exhibit and coverage][coverage]
- **Foreign code.** The cachetools exhibit shows that Line works on another project. Its four changes reintroduce behavior already covered by upstream regression tests. Credit for the original fixes belongs upstream. [Changes and upstream tests][cachetools]
- **Reviewer.** In one recorded trial the Kiro reviewer caught all six planted changes. In the accompanying clean control run it let seven changes through and returned no usable verdict on the eighth. The public browser runs the test gates. It displays the reviewer’s saved answer for a recorded rabbit. The Kiro reviewer result on the site is recorded, not live. [Reviewer record][review-record] · [Control record][control-record] · [Browser drill][live-service]
- **Live service.** The live drill service account belongs to the Docker group. That group has root equivalent access on the shared host. This is a property of the service account even though each submitted function runs inside a restricted container. [Service unit][service-unit] · [Deployment notes][deployment]
- **Kiro surfaces.** The recorded Guard Drill ran in WSL with bubblewrap. A live Guard Drill with native Windows isolation remains unverified. Kiro IDE has not been run in a live session. Graveyard Shift has a Crew manifest, a drill runner and one recorded night. No run of it by the Crew scheduler has been verified. [Guard Drill trials][guard-trials] · [Graveyard Shift][crew]
- **Report check.** A build account named `agent` collides with public phrases such as “reviewer agent.” The privacy scanner refused five report pages in the outside review. The same check passed there under a neutral build identity. [Login rule][login-rule] · [Final scan][final-scan]
- **Authorship.** Kiro and other AI tools contributed. [Who wrote this code](#who-wrote-this-code) gives the measured share, how it was measured and how to check it.

[before]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/line/exhibit-self/results-before/drill-record.json
[after]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/line/exhibit-self/results-after/drill-record.json
[coverage]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/line/exhibit-self/README.md#results
[ac2diff]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/line/exhibit-self/sc-rabbit-2.diff
[ac2test]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/line/exhibit-self/setup-after/test_parser.py.after#L250-L254
[ac2failure]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/line/exhibit-self/results-after/drill-record.json#L535-L545
[live-service]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/livedrill/README.md#L24-L33
[replay-test]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/livedrill/tests/test_livedrill_entry.py#L74-L84
[guard-first]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/guarddrill/exhibit-guard/results/before-after.txt
[guard-live-record]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/guarddrill/exhibit-guard/results-live/before-after.txt
[guard-later]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/guarddrill/exhibit-guard/README.md#L225-L235
[exhibit-test]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/line/tests/test_exhibit_self.py
[devcontainer]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/.devcontainer/devcontainer.json
[dependencies]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/requirements-dev.txt
[engine-record]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/skeleton/redrabbit/records.py
[guard-record]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/guarddrill/guarddrill/record.py#L69
[rating]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/skeleton/redrabbit/promisemap.py#L40-L65
[guard-rating]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/guarddrill/guarddrill/ratings.py#L61
[specs]: .kiro/specs/
[live-spec]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/.kiro/specs/live-drill/requirements.md
[bugfix-spec]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/.kiro/specs/reviewer-block-location-scoring/bugfix.md
[steering]: https://github.com/Ridwannurudeen/red-rabbit/tree/128efa0/.kiro/steering
[hooks]: https://github.com/Ridwannurudeen/red-rabbit/tree/128efa0/.kiro/hooks
[hook-helper]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/.kiro/dev-hooks/devhooks.py
[reviewer]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/.kiro/agents/red-rabbit-reviewer.json
[cli-launch]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/skeleton/redrabbit/agents.py#L174
[line-power]: https://github.com/Ridwannurudeen/red-rabbit/tree/128efa0/apps/line/power
[guard-power]: https://github.com/Ridwannurudeen/red-rabbit/tree/128efa0/apps/guarddrill/power
[parser-properties]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/skeleton/tests/test_properties.py#L199
[consent-property]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/skeleton/tests/test_mcp_properties.py#L1802
[line-trials]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/line/power/TRIALS.md
[guard-trials]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/guarddrill/power/TRIALS.md
[mutmut]: https://mutmut.readthedocs.io/en/latest/
[stryker]: https://stryker-mutator.io/docs/
[pit]: https://pitest.org/
[cosmic]: https://cosmic-ray.readthedocs.io/en/latest/index.html
[ach]: https://engineering.fb.com/2025/02/05/security/revolutionizing-software-testing-llm-powered-bug-catchers-meta-ach/
[containment]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/docs/CONTAINMENT.md
[cachetools]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/line/exhibit-cachetools/README.md
[review-record]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/line/exhibit-self/results-reviewer/drill-record.json
[control-record]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/line/exhibit-self/results-controls/drill-record.json
[service-unit]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/livedrill/deploy/livedrill.service
[deployment]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/apps/livedrill/deploy/README.md#L15
[crew]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/crew-app/graveyard-shift/README.md#L3
[licence]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/LICENSE
[ct-licence]: https://github.com/tkem/cachetools/blob/eba200635273fe45b67e669b84cb45f995b27c24/LICENSE
[login-rule]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/.kiro/specs/report/requirements.md#L328
[final-scan]: https://github.com/Ridwannurudeen/red-rabbit/blob/128efa0/skeleton/redrabbit/report/cli.py#L499-L525
