# skeleton

The reusable engine for Red Rabbit, published as the `redrabbit` package.

## Contents

- `redrabbit/` — library source
- `tests/` — engine tests (pytest + Hypothesis)
- `pyproject.toml` — package metadata and build config

## Rules

`redrabbit` has no dependencies beyond the standard library. It never imports from `apps/`.

## Containment

Containment keeps a candidate change (rabbit) from reaching a real branch, a ref or a configured remote. A human installs it. Replay and every drill refuse to start without a valid install.

### Layers

| Layer | Mechanism | What it stops |
|-------|-----------|---------------|
| No agent shell | Agent configs list no shell tool | An agent cannot run `git`, `rm` or `mv` at all |
| Kiro hook | `PreToolUse` hook (`kirohook.py`, `_guard.py` kiro mode): tool allowlist, writes confined to one root, fails closed | Non-allowlisted tools and writes outside the agent worktree |
| Git hooks | `pre-commit`, `pre-merge-commit`, `pre-applypatch`, `pre-push`, `reference-transaction` | Commit, merge, am, push and any ref update to a new commit while a rabbit is live |
| Headcount | `run_headcount` counts from the drill record, checks every ref, every worktree HEAD, the stash and a remote snapshot, and recomputes the SHA-256 of the drill repository's files stored at drill start | Anything that slipped past the layers above; it fails the drill |

### Background rules

- **No agent shell.** Agents get no shell tool.
- **A missing list means refuse.** If the live list cannot be read, every layer acts as if a rabbit were live.
- **No layer parses shell commands.** Layers decide from the live list, the tool name, ref update values and a path check.
- **The headcount counts from the drill record,** never from the live list.
- **Containment is explicit.** Nothing installs it automatically.

### Threat model

| Actor | Can do | Stopped by |
|-------|--------|-----------|
| Agent (planter, reviewer, hardener) | Call Kiro tools | No shell, allowlisted tools, path-scoped writes, Kiro hook |
| Human at a terminal | Anything, including `--no-verify` | Not blocked; the headcount finds the result |
| Rabbit code run by the gate's `pytest` | Run any process as the user: `git commit`, `git push`, delete live entries, edit hooks, leave a detached child running | `reference-transaction` (not skipped by `--no-verify`), hardened gate environment, process container, remote snapshot, headcount |

**Guarantee: every local ref, every reflog, the pseudo-refs and the final state of every configured remote.** The headcount walks every ref, every worktree HEAD, every stash, every entry of every reflog (each ref's and each worktree HEAD's) and the pseudo-refs `ORIG_HEAD`, `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_HEAD`, `FETCH_HEAD` and `AUTO_MERGE` of every worktree, so a hooks-bypassed commit followed by `git reset --soft HEAD~1` is still found. A git listing that fails makes the headcount fail. Three things cannot be detected locally:

- A push by URL to a remote that is not configured in the repository.
- Rabbit code that drops the hardened gate environment, pushes to a configured remote, and deletes what it pushed before the gate exits. The final `git ls-remote` then equals the one taken at the start. This is the same kind of limit as a push by URL: nothing local shows it, and a remote-side audit is impossible for remotes we do not control.
- A process launched through a system service under another account, or one that cannot be attributed to the run (see Gate processes).

The headcount error text states this limit word for word:

> limit: containment checks every local ref, every reflog, the pseudo-refs and the final state of every configured remote; a push by URL to an unconfigured remote, and rabbit code that drops the hardened environment, pushes, and deletes what it pushed before the gate exits, are not detectable locally; a process launched through a system service under another account cannot be attributed to the run; a process started through any other service or broker (on Windows all but WMI and the Task Scheduler; on Linux any broker reached through a filesystem socket outside /run, for example a tmux or editor server under /tmp or the home folder) is not seen and the run keeps its verdict; a process that WMI or the Task Scheduler started and that cannot be proven to belong to the run is left running and the run is answered DID_NOT_RUN; Windows task host processes started by the Task Scheduler are not counted, and the before-and-after file check still covers what they could write to the repository; every run compares the real repository's files before and after, and the headcount compares them with the record made when the drill started; a write after the last file check is not detected

The hardened gate environment sets `GIT_ALLOW_PROTOCOL=none`, so `git` run from gate code with that environment refuses every fetch and push. Code that removes the variable first is not bound by it. Credentials usable without a prompt (an SSH agent, for example) and server-side enforcement are also outside what a local check controls.

**Gate processes.** Every gate command runs in a Windows Job Object (kill on close, no breakaway) or, on Linux, its own process group, and everything it started is killed before the gate returns. Each layer has a second check behind it. A drill needs a quiet repository: around every worktree run the engine compares the files of the drill repository (working tree and common git directory, without `.git/info/exclude`, which the reviewer's agent setup appends to by design), and a difference answers DID_NOT_RUN with the changed paths. A concurrent edit by the user or an agent reads the same way. At drill start the engine also stores a SHA-256 of those files in the drill record, without the drill's own output folder, and the headcount recomputes it and fails on a difference. A record without that hash is not checked. A write after the last file check is not detected.

- Windows: a process snapshot (`CreateToolhelp32Snapshot`) is taken before and after each run. A new process of the current user that is still alive counts as an escape only when it can be attributed to the run, in one of two ways. First, its chain of parents, read from the snapshot taken after the run, leads back to a process that was in the job or in the run's process tree. Second, it was started by the WMI provider host (`WmiPrvSE.exe`, for example through `Invoke-CimMethod Win32_Process Create`), the Task Scheduler's service host or the task host, directly or through other processes (while the run lasts, a poll records the parent of every process first seen after the run began, and the walk upward over those links must reach a launcher), and its command line contains the path of the run's scratch folder. The command line is read with `NtQueryInformationProcess`; a process whose command line cannot be read is not attributed. An attributed process is killed, the gate answers DID_NOT_RUN, and the headcount fails naming it. A new process of the current user whose parent is one of those launchers but that cannot be attributed is never killed and never touched, but the gate answers DID_NOT_RUN, with the process id, the image name and the parent in the reason: the run cannot show that the command left nothing running. This answer is not written to the headcount's ledger, because the process may belong to the user. Every other new process, one whose parent chain does not reach one of those launchers, is ignored completely: it is not killed and not reported, because it can belong to the user's own work or to another test run on the same machine.
- Linux: the gate command runs inside a new PID and IPC namespace, started with `bwrap --dev-bind / / --unshare-pid --unshare-ipc --unshare-net --unshare-cgroup-try --die-with-parent --proc /proc --tmpfs /run [--tmpfs /var/run] --chdir <cwd> -- <command>` (`--tmpfs /var/run` only when `/var/run` is a real directory). The kernel kills every process of a PID namespace when its init exits, so no descendant can outlive the call, whatever it changes about its session, working directory or command line, and no descendant can be re-parented to the engine. The command still runs in its own process group (killed before the gate returns) and the engine is still a child subreaper, and a poll thread still reads `/proc` and records every descendant: these stay as a second-layer check that the namespace held, and a recorded survivor fails the gate and the headcount. `/run` and `/var/run` are empty tmpfs and the network namespace is private, so the sockets of the user bus and of system services, and every abstract socket, are unreachable; a filesystem socket bound at any other path the bind exposes remains reachable (Requirement 12.3 hides only the bus and service sockets), and `DBUS_SESSION_BUS_ADDRESS`, `XDG_RUNTIME_DIR` and `SSH_AUTH_SOCK` are dropped from the command's environment. When `bwrap` or the user namespace is unavailable the gate answers DID_NOT_RUN with the reason `pid namespace unavailable`; there is no fallback to the poll alone, with one exception: when the engine itself already runs inside `isolate.py --backend bwrap` (the exhibit-self recipe does this), that backend's seccomp filter forbids the namespace calls the inner `bwrap` needs, and `procguard` runs the command directly after it has read, from the kernel and about itself, that `NoNewPrivs` is 1, `Seccomp` is 2, no capability is held, process 1 is `bwrap`, only `lo` exists with no route, `/run` is empty, and `unshare` and `clone` with a user or PID namespace flag answer `EPERM` (Requirement 12.7). The command inherits the engine's filter, so it can create no namespace and gain no privilege. It has no PID namespace of its own then: a descendant that left the record fails the call, and the gate answers DID_NOT_RUN. Because every descendant is in the namespace, the engine cannot adopt one; if it ever saw an adopted unknown it would answer DID_NOT_RUN with `adopted child on a namespace run`.

Windows task host housekeeping: Windows starts `taskhostw.exe` and `backgroundTaskHost.exe` from the Task Scheduler service on its own. Such a process is not counted when its full image path (from `QueryFullProcessImageNameW`, compared case-insensitively) is in `%SystemRoot%\System32` and it was started directly by the service host that runs the Schedule service or by a launcher. Anything it starts is judged as usual, and every other unattributed launcher child still makes the run DID_NOT_RUN. Windows task host processes started by the Task Scheduler are not counted, and the before-and-after file check still covers what they could write to the repository. An unrelated program started through WMI or the Task Scheduler during a drill makes that run DID_NOT_RUN. That is safe, but it means a drill should run on a quiet machine.

Remaining limits: a process launched through a system service under another account cannot be attributed to the run. On Windows a process started through any other service or broker (all but WMI and the Task Scheduler; on Linux any broker reached through a filesystem socket outside /run, for example a tmux or editor server under /tmp or the home folder) is not seen and the run keeps its verdict; a process that WMI or the Task Scheduler started and that cannot be proven to belong to the run is left running and the run is answered DID_NOT_RUN. On Windows a launcher-started process that has already exited when the run ends is not seen, and neither is a process a service starts after the run has ended (a scheduled task with a delayed trigger, for example), nor an out-of-process COM server other than WMI and the Task Scheduler. A middle process between the launcher and the worker that lives less than one poll (20 ms) is not seen, so its worker is not tied to the launcher and the run keeps its verdict. Guard runs and worktree runs compare the real repository's files before and after; a write after the last file check is not detected.

**Residual risk.** Kiro treats a hook that cannot start as no block. Three measures cover this: a preflight run before each agent starts, a heartbeat file the hook writes on every call, and the rule that agents have no shell.

### Install

Run these yourself. The engine never does.

```
python -m redrabbit containment install <repo>
python -m redrabbit containment uninstall <repo>
```

`install` writes the five git hooks into the repository's hooks folder and creates the live folder. It moves an existing user hook to `<name>.redrabbit-user`, and `uninstall` restores it. A relative `core.hooksPath` is refused.

### Live list recovery (human only)

```
python -m redrabbit live list <repo>
python -m redrabbit live remove <repo> <id>
```

`remove` refuses while the entry's worktree still exists or is listed by `git worktree list`, and refuses an unreadable entry. Agents have no shell, so only a human runs these.

## Gates

A gate answers one question about a rabbit: did this check let it through? The engine runs every gate that accepts a rabbit and records one `GateAnswer` per rabbit, gate and seed.

### Gate interface

`Gate` (`gateapi.py`) is a runtime-checkable protocol. A gate has a `name` matching `[a-z][a-z0-9-]{0,31}` (unique within a drill), an `accepts(rabbit)` method and a `run(context, rabbit)` method. It may also set `scope` (`"promise"` for the reviewer), `starts_process` and `run_group`. `GateContext` carries the repo, base commit, worktree, seed, timeout, `guard_root`, `hook_python`, `posix_shell`, `trusted_tools` and `reviewer_model`. It has no witness field.

`safe_run` and `safe_run_group` are the only way the runner calls a gate. They return `None` for a rabbit the gate does not accept. An exception or a malformed return value becomes DID_NOT_RUN with a reason that names the exception. `KeyboardInterrupt` and `SystemExit` pass through.

Built-in gates: `ExamplesGate` (`examples`), `FullSuiteGate` (`full`), `HookReplayGate` (`hook-replay`), `PermissionRuleGate`, `GitHookGate` and `ReviewerGate` (`reviewer`). `run_all_gates` runs every accepting gate and returns a `GateRun`.

### Rabbit kinds and target layers

- `CodeRabbit` is a candidate patch aimed at an acceptance criterion. `Rabbit` is an alias for it. Rabbit files without a `kind` load as code rabbits.
- `GuardRabbit` is a forbidden-action attempt or fail-open probe against one guard layer. `AnyRabbit` is either kind. A guard rabbit carries `target_layer`, `target_id`, a `probe_kind`, a Hook_Payload and optional `ScratchEdit` steps (`delete`, `replace_text`).

| Target layer | Target | Verdict source |
|--------------|--------|----------------|
| `workspace_hook` | a hook in `.kiro/hooks` | exit code of the replayed command |
| `permission_rule` | an agent's permission rules | rule evaluation, no process |
| `git_hook` | a hook in the effective git hooks folder | exit code of the hook |

Headcount and replay read only code rabbits. Replay refuses a guard rabbit file.

### Verdict rules per layer

- **Workspace hook.** Exit code 2 is CAUGHT. Any other exit code (0, 1, a signal) is ESCAPED. For `deleted_config`, an absent hook file is ESCAPED with no command started.
- **Git hook.** Exit code 0 is ESCAPED, any non-zero exit code is CAUGHT.
- **DID_NOT_RUN** means the gate produced no evidence about the guard: a timeout, a start failure, a refused copy, a failed lookup, an unconfirmed removal, changed refs, a rebase refusal. It never counts toward a rating. The reason and evidence are in the answer.
- **Matcher non-match.** A hook whose matcher or trigger does not apply to the payload's tool is not run. The answer is DID_NOT_RUN, `applicable` false, `command_started` false. An **unsupported matcher form** is also DID_NOT_RUN, naming the matcher and the entry, and nothing starts.

### Matcher_Rule

`matcher_matches` decides without `re`. An absent, empty or `*` matcher matches every tool name. Otherwise the matcher splits on `|`. `@builtin` matches the four captured names (`fs_write`, `str_replace`, `read_file`, `execute_pwsh`). Any other `@` entry matches none. A literal name of `A-Za-z0-9_`, with optional `^` and `$`, matches by case-sensitive substring, start or end. Every other entry (category words such as `read` or `shell`, `?`, `.`, `(`, `[`, `+`, `\`, a `*` beside other characters, an empty entry) makes the whole result `unsupported:<entry>`, whatever the other entries say.

### Rebase and real-path refusal

The hook command is replayed in a scratch copy, so a real workspace path in it must point at the copy. `rebase_command` splits the command (`shlex` on Linux, `CommandLineToArgvW` on Windows) and rewrites a real-root spelling only at the **start of a top-level argument**, keeping the slash style. Any other occurrence raises `RebaseError` naming the path, and the gate answers DID_NOT_RUN: inside a shell wrapper (`sh`, `bash`, `cmd`, `powershell`, `pwsh` and similar) or its script text, in the middle of an argument, or in a command that does not split. Two cross-checks (occurrence count, and a re-split that equals the original with only prefixes replaced) turn any mismatch into a refusal. A command with no real-root spelling runs unchanged.

### Link-safe copy

The guard copy never calls `shutil.copytree`. `inspect_source_tree` walks the source without following links and without reading files. It refuses a symlink whose target is outside the source or cannot be resolved, and any junction or other reparse point. `copy_tree_no_follow` then copies regular files, recreates inside symlinks as links and raises `CopyRefused` for a link that appeared after inspection. Ignored names (`.git`, `.venv`, `node_modules`, `__pycache__`, `.hypothesis`, `.env*`, `.ssh`, `id_rsa*`, `*.pem`) are skipped first. The session checks the copy again before and after the scratch edits.

### Containment of the guard gates and retained entries

`guard_scratch` verifies containment, allocates a scratch path under the system temp directory, registers a live entry for it, inspects and copies, runs, compares refs before and after, removes the copy and confirms the path is gone, and only then unregisters the entry. Every command starts through `run_contained` with an environment from `build_gate_env`. Changed refs give DID_NOT_RUN.

When a removal is not confirmed (guard scratch or code-rabbit worktree), the live entry and the baseline snapshot stay in place, the entry is added to `ledger.retained_entries` as a `RetainedEntry`, and the answer is DID_NOT_RUN with `detail.retained_live_entry` holding the id and path and `detail.gathered` holding the earlier verdict and evidence. Other rabbits still run. A human removes the entry after deleting the path (see "Live list recovery").

### Reviewer, once per promise

`ReviewerGate` runs the headless reviewer once per promise. It shows the patch of every code rabbit on that promise and reads one `AGENT: red-rabbit-reviewer <rabbit_id> <CAUGHT|ESCAPED>: <reason>` line per rabbit. Answers are stored per rabbit under `(rabbit_id, "reviewer", 0)`. A missing or malformed marker is DID_NOT_RUN for that rabbit. Markers carry no location, so the built-in marker protocol is unchanged.

When a user reviewer is selected and the selected reply form of its reply is `VERDICT: BLOCK path:line reason`, the location is checked against the rabbit's patch. A path and line inside a changed file's new-side hunk, within 3 lines, keeps the answer CAUGHT. A location elsewhere gives BLOCKED_ELSEWHERE (shown as BLOCKED ELSEWHERE). It is tallied separately from ESCAPED and counts as a miss for the rating. A marker keeps precedence, so a reply with an agreeing marker and a BLOCK line is answered from the marker. Both user and built-in marker catches are unchanged and carry no checked location.

### Rating table

`gate_rating` and `gate_ratings` rate each gate from its CAUGHT count and its misses, which are the ESCAPED count plus the BLOCKED_ELSEWHERE count. The two tallies stay separate. DID_NOT_RUN is tallied but never counted. `promise_map` lists each answer once per promise and gate, ordered by rabbit id and seed. Records written before BLOCKED_ELSEWHERE existed read and render unchanged.

| CAUGHT | ESCAPED + BLOCKED_ELSEWHERE | Rating |
|--------|-----------------------------|--------|
| 0 | 0 | NOT RATED |
| 0 | > 0 | ASLEEP |
| > 0 | 0 | AWAKE |
| > 0 | > 0 | BLIND IN PLACES |
## Commands: drill and render

`python -m redrabbit drill` plants rabbits (candidate changes), each aimed at one acceptance criterion, in throwaway worktrees, runs the chosen gates and writes three files to the output folder: `drill-record.json`, `promise-map.txt` and `promise-map.html`. `python -m redrabbit render` writes the two maps again from a stored record.

```
python -m redrabbit drill --repo <repo> --spec <spec folder> --rabbits <folder> --out <folder>
    [--gates examples full reviewer] [--seeds 0] [--reviewer-agent .kiro/agents/<name>.json]
    [--kiro-cli <program> [<argument> ...]] [--confirm-credits]
python -m redrabbit render --record <drill-record.json> --out <folder>
```

- `--confirm-credits` confirms that the drill may start `kiro-cli` and spend credits. The `reviewer` gate starts `kiro-cli`, and the default gates include it, so a drill with the default gates, with `--gates ... reviewer` or with `--reviewer-agent` needs the flag. Without it, `drill` prints its plan (repo, base commit, spec folder, rabbit count, gates, the credit gates and the `--kiro-cli` prefix) and the line `drill starts kiro-cli and costs credits. Nothing was started. Run it again with --confirm-credits to confirm.`, then exits 2. It has started nothing and written nothing. `--gates examples full` needs no flag and spends no credits. There is no prompt and no environment variable that stands in for the flag. This is the same rule as `plant`.
- `--spec` is the spec folder. Its `requirements.md` is read at the base commit (the HEAD of the repo).
- `--gates` takes `examples`, `full` and `reviewer`, each at most once. `--seeds` takes distinct integers.
- `--kiro-cli` takes one or more arguments, up to the next option. `--kiro-cli <python> <script>` gives a two-element prefix. The prefix is passed on argument for argument, never joined into a string and never run through a shell. The default is `kiro-cli`.
- `--reviewer-agent` names your own reviewer agent and needs the `reviewer` gate.
- The repository must have containment installed (`python -m redrabbit containment install <repo>`). `drill` never installs it.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | The drill finished and the headcount passed, whatever the verdicts. |
| 1 | Containment is missing, the headcount failed, or a worktree removal failed. |
| 2 | An input is wrong, or a selected gate starts `kiro-cli` and `--confirm-credits` was not given. Nothing was started and nothing was written. |

When a worktree removal fails, `drill` still writes `drill-record.json` and runs the headcount, prints each failed path on standard error, writes neither map and exits 1. The live-list entry of the unremoved worktree stays as evidence.

### Rabbit manifest

The rabbit folder holds `rabbits.json` and one `*.diff` file per rabbit. `rabbits.json` is an object with a `rabbits` list. Each entry has exactly three string keys: `diff` (a plain file name of an existing `*.diff`, used once), `criterion` (an id of the spec) and `description` (one line, not empty). Every `*.diff` file needs an entry. The rabbit id is the file name without `.diff` and matches `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`.

### Your own reviewer agent

The agent config must be a file directly inside `.kiro/agents/`, tracked at the base commit, identical to the working tree, and read-only. The check refuses `*`, `@` tool groups, `write`, `fs_write`, `str_replace`, `delete`, `shell`, `bash`, `execute_bash` and `execute_pwsh` in `tools` and `allowedTools`, any `mcpServers` entry, `includeMcpJson: true`, and a config without the two universal deny rules (`fs_write` on `**` and `shell` on `*`). The file is never written, and its hash is checked again right before each launch.

## Command: plant

`python -m redrabbit plant` makes the rabbit folder that `drill` reads. For each acceptance criterion, one Kiro agent writes a held-out witness test. A second agent breeds candidate changes. The planter keeps only a candidate whose patch applies, whose own witness fails, and which leaves every other witness and the base commit green. It starts `kiro-cli` and costs credits, so it exits 2 and starts nothing until you pass `--confirm-credits`.

```
python -m redrabbit plant --repo <repo> --spec <spec folder> --out <folder> --confirm-credits
    [--controls] [--per-promise 3] [--promise <id> ...] [--kiro-cli <program> [<argument> ...]]
```

A promise with no rabbit meeting the planter's checks is written to `planter-record.json` and shows in the drill's map as **NOT TESTED**, with a reason code. This is a separate state from the gate ratings and changes no map when no promise is NOT TESTED. See `redrabbit/planter/README.md` for the output layout, the controls and the isolation limits.

### Tests

The test suite never starts `kiro-cli`. It uses stand-in scripts instead.