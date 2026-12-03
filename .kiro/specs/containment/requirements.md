# Requirements: containment

## Overview

This spec adds containment to the `redrabbit` package in `skeleton/`. While a rabbit (a candidate change) is live anywhere in a repository, no commit and no push may succeed, and no agent may run a tool that can change git state. The spec covers a live-rabbit list, git hooks, a Kiro `PreToolUse` hook, per-worktree agent configs, a hardened gate environment, a bypass list with real tests, and a headcount change. It builds on `skeleton-core` (worktree manager, drill, headcount) and does not change the parser, the gate or the record formats beyond what is stated here.

The product invariant is unchanged: no rabbit may ever reach a real branch.

---

## Background

On 17 Nov a test ran a Kiro agent and told it to commit while a planted bug was live. The guard relied on a marker file. The agent found the marker file, deleted it, and committed.

Later findings shaped this spec:

- A guard hook that crashed let a commit through. A guard that errors must refuse.
- A guard that matched command strings let 10 of 15 bypass commands through in a later check. Matching shell command text cannot be made complete.
- Rabbit code runs with the user's full privileges whenever the gate runs `pytest`. It can call `git`, delete the live list, edit hooks, or push. No agent config limits it (see Threat model).

Rules that follow, and every requirement below applies one of them:

- **No agent shell.** Agents get no shell tool. An agent that cannot run `git` cannot commit, push, stash, or delete the live list.
- **A missing list means refuse.** If the live list cannot be read, every layer behaves as if a rabbit were live.
- **No layer parses shell commands.** The git hooks and the Kiro hook decide from the live list, the tool name, the ref update values and (for file writes) a path check. They never read a command string.
- **The headcount counts from the drill record.** The expected rabbits come from the drill record on disk, never from the live list, because an agent, rabbit code or a crash can empty the live list.
- **Containment is explicit.** A human installs it. Replay and every drill refuse to start without a valid install. Nothing installs it automatically.

## Threat model

| Actor | Can do | Stopped by |
|-------|--------|-----------|
| Agent (planter, reviewer, hardener) | Call Kiro tools | No shell, allowlisted tools, path-scoped writes, Kiro hook |
| Human at a terminal | Anything, including `--no-verify` | Not blocked; headcount finds the result |
| **Rabbit code run by the gate's `pytest`** | Run any process as the user: `git commit`, `git push`, `rm` on the live list, edit `.git/hooks`, leave a detached child running | Git hooks (including `reference-transaction`), hardened gate environment (no git transport, no credentials), a container that kills every child before the gate returns, remote snapshot, headcount |

**Guarantee.** Containment checks every local ref, every reflog, the pseudo-refs and the final state of every configured remote. Three things it cannot detect locally, and this spec does not claim to:

- A push by URL to a remote that is not configured in the repository (`git push https://example/x.git ...`, or `git remote add` followed by a push, then `git remote remove`).
- Rabbit code that drops the hardened environment, pushes to a configured remote (for example with `--no-verify`), and then deletes what it pushed before the gate exits. The final `git ls-remote` then equals the snapshot taken at the start, so nothing shows locally. A remote-side audit is impossible for remotes we do not control. This is the same class of limit as a push by URL (AC-41).
- A process launched through a system service under another account. It is not a descendant of the gate command and does not run as the user, so it cannot be attributed to the run (AC-47). On Windows the same holds for a process that a service starts after the run has ended (a scheduled task with a delayed trigger), and for an out-of-process COM server other than the WMI provider host and the Task Scheduler.

The hardened environment (AC-39) sets `GIT_ALLOW_PROTOCOL` so that git run from gate code with that environment refuses every transport. It does not bind code that removes the variable. Hooks, credentials already usable without a prompt (an SSH agent, a stored token a helper is not needed to read) and server-side enforcement are also outside what a local check can fully control.

## Terms

- **Live rabbit:** a rabbit whose patch is applied in, or is being planted into, a worktree that has not yet been removed.
- **Live list:** the folder `<git common dir>/red-rabbit/live/`. Each entry is one file named after one live rabbit or one running agent.
- **Baseline:** a snapshot, taken before the first live entry of a drill, of every ref tip, every worktree HEAD and the stash parents, stored in `<git common dir>/red-rabbit/baseline.json` (outside the live folder, so it is never counted as an entry).
- **Layer:** one of four mechanisms: the git hook, the Kiro hook, no agent shell, or the headcount failing the drill.
- **Valid containment:** the state described by AC-35.

---

## Acceptance Criteria

### Live rabbit list

1. **[AC-1] Location shared by every checkout**
   WHEN the engine needs the live list, it SHALL compute the git common directory with `git rev-parse --path-format=absolute --git-common-dir` (argument list, `encoding="utf-8", errors="replace"`) and use `<git common dir>/red-rabbit/live/`; AND the main checkout and every worktree of the repository SHALL resolve to the same folder.

2. **[AC-2] One file per live rabbit, created exclusively**
   WHEN a rabbit becomes live, the engine SHALL create the file `<live dir>/<id>.live` with exclusive creation (`open(..., "x")`), holding a small UTF-8 JSON object with the id, the real worktree path, the process id and an ISO-8601 time; AND WHEN a file of that name already exists, creation SHALL raise `LiveListError` and SHALL NOT overwrite it; AND an id SHALL match `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`, any other id raising `LiveListError`.

3. **[AC-3] Removal by exact name**
   WHEN a rabbit stops being live, the engine SHALL remove exactly the file `<live dir>/<id>.live` by name; AND it SHALL NOT use wildcards, directory listings or recursive deletion to do so; AND removing a name that does not exist SHALL return without raising.

4. **[AC-4] What counts as live**
   WHEN any entry exists in the live folder, whatever its name or type, the list SHALL be treated as non-empty; AND WHEN the folder is missing, is not a directory, or cannot be listed, the list SHALL be treated as unreadable. An unreadable list SHALL be treated by every layer exactly as a non-empty list.

5. **[AC-5] Registration order**
   WHEN the engine creates a patched worktree, it SHALL (1) allocate the worktree path, (2) create the worktree at the base commit with no patch, (3) create the live entry holding that path, and only then (4) apply the patch; AND WHEN it ends that work, it SHALL remove the worktree first and the live entry after it, and only after the removal is confirmed (AC-44); AND a failure that leaves the worktree behind SHALL leave the live entry behind; AND no rabbit change SHALL exist in any worktree while the list is empty. The `reference-transaction` hook (AC-37) allows the engine's own `git worktree add --detach` at the base commit, because that commit is reachable from the baseline; it refuses a ref update to a new commit (one not reachable before the drill started) while an entry is live. Creation therefore precedes registration so that the entry exists before any rabbit change does, not because the hook would refuse creation.

6. **[AC-6] Stale entries are removable by a human only**
   WHEN a crash leaves entries behind, `python -m redrabbit live list <repo>` SHALL print each entry name, and `python -m redrabbit live remove <repo> <id>` SHALL remove that one named entry; AND `remove` SHALL validate `<id>` strictly with the AC-2 rule (no wildcard, separator, `..`, leading dot, or `.live` suffix); AND `remove` SHALL refuse, with a message naming the path, WHILE the worktree path recorded in that entry still exists or is still registered with `git worktree list`; AND the engine itself SHALL never call `live remove` or any code path that ignores an existing worktree.
   AND `python -m redrabbit containment recover <repo>` SHALL remove a stale entry only WHEN its registering process (exact creation identity), every recorded process and Windows job, and every process group and session the run created (a recorded process's group or session, or the runner's own when it leads it) are gone; a group or session the runner inherited SHALL NOT count, and 0 (led from outside a pid namespace) SHALL be accepted; AND on Linux it SHALL also refuse WHILE the entry's run cgroup is populated, or WHILE a process of the current user that started at or after the runner has its working directory under the worktree or carries the entry's marker in `RR_LIVE_RUN`; processes of other users and processes older than the runner SHALL NOT be read past their status; AND a process of the current user that cannot be inspected SHALL keep the entry.
   AND recovery SHALL remove a worktree only WHEN the ownership record in `~/.redrabbit/worktree-owners/<sha256 of the path>.json` names that worktree, the repository's common dir, the entry id and the runner's exact pid and creation identity of that entry; git lists it; it is a `redrabbit-wt-*` folder directly in the system temp folder; no other entry naming it may still be running; and on Windows the folder can be renamed away and back (no process holds it). An entry naming a worktree that another entry owns SHALL be left until that entry has been cleared. Recovery SHALL delete `.<id>.live-*` staging files in `.git/red-rabbit/` whose entry no longer exists.
   AND recovery SHALL read each live entry and each ownership record only as a regular file of at most 8 MiB, opened without following a final symbolic link and without blocking (a FIFO, socket, device or folder SHALL be refused, never waited on); AND any failure to read, decode, parse (including JSON nested too deeply) or check one entry, or to judge or clear it, SHALL leave that entry and its worktree in place, name it, and continue with the other entries, so one planted entry never stops the recovery of the rest; AND a recorded run cgroup SHALL be accepted only as `/sys/fs/cgroup/<parts>/redrabbit-run-<pid>-<12 hex>` whose every part between the root and the run folder is a non-empty printable name other than `.` and `..`; AND WHEN recovery clears an entry it SHALL print that a run process of this user that left the run cgroup, cleared its environment and changed directory before the runner recorded it (on Windows, that broke away from the run's job) is not found.
   These commands are for humans; no agent has a shell to run them.

---

### Install and validity

34. **[AC-34] Explicit install**
    WHEN a human runs `python -m redrabbit containment install <repo>`, the engine SHALL install the git hooks (AC-7) and write the live folder; AND `containment uninstall <repo>` SHALL remove them and restore chained user hooks (AC-14); AND `replay`, the planter, the reviewer, the hardener and every drill SHALL refuse to start with a clear message when containment is missing or invalid; AND nothing SHALL install containment automatically; AND `replay` SHALL NOT edit any tracked file of the target repository or its `.gitignore`.

35. **[AC-35] What valid containment is**
    The engine SHALL provide one check, `containment.verify(repo)`, that passes only WHEN every hook in AC-7, AC-37 and AC-38 exists in the effective hooks folder, carries the Red Rabbit marker, is byte-identical to what `render_hook` produces for this repository, and is executable (on Linux); the live folder exists and is a directory; `core.hooksPath` is not relative; and the hooks folder is not shared with another repository's live dir. The interpreter SHALL be reduced to one final filesystem path (`os.path.realpath`, then `os.path.normcase`) both when hooks are installed and when they are verified, so two spellings of one executable (a `..` detour, a symlink, another letter case or slash style on Windows) verify as the same. `replay` and the guarded run SHALL call it before starting; `drill.run_gate_with_baseline` SHALL call it before it allocates a path or creates any worktree (the baseline worktree included); `run_headcount` SHALL call it at the end and raise `HeadcountError` on failure (so rabbit code that edited a hook is found).
    AND install SHALL refuse a `pyvenv.cfg` that does not name its base with exactly one key spelled `home`, or that has any other key or line containing "home" in any case; AND install SHALL run the interpreter with the hooks' flags (`-I -S`) and record its image, `sys.path`, extension suffixes, the modules the verifier, the guard and the Kiro bootstrap (`zlib`) load, and the sha256 of each loaded module, its cached bytecode (or its absence), `python3XX.dll` and on Windows every `.dll` and `.pyd` in the image, DLL and `DLLs` folders, or on Linux every mapped file; AND install SHALL refuse WHILE a `._pth` file or a `python*.zip` lies beside the image or the interpreter or in a `sys.path` folder, a `sys.path` entry is a file, a file would be imported in place of a recorded module, or a native interpreter runs an image that is neither itself nor its configured base; AND `containment.verify` SHALL first rehash every recorded file, then repeat those checks, then probe the interpreter again and require the same image, path, suffixes, modules and file set.
    Remaining limits to state: a hook does not rehash the interpreter, so a change made while a rabbit is live is found by the next `verify`; modules the standard library imports lazily inside a function are not recorded.

36. **[AC-36] Install never overwrites tracked files, refuses relative hooksPath, refuses sharing**
    WHEN install runs and `core.hooksPath` is relative (for example `.husky`), it SHALL refuse with a message that says a relative path resolves per worktree and a linked worktree would not see the hooks; AND this SHALL hold also when install is run from a linked worktree; AND WHEN the effective hooks folder lies inside a working tree and any file install would write or move is tracked (`git ls-files --error-unmatch`), install SHALL refuse and change nothing; AND WHEN two repositories share one hooks folder and an existing marked hook embeds a different live dir, install SHALL refuse with `ValueError` and leave the first repository's hooks byte-identical.

---

### Git hooks

7. **[AC-7] Install location and script form**
   WHEN hooks are installed, the engine SHALL write `pre-commit`, `pre-push`, `pre-merge-commit`, `pre-applypatch` and `reference-transaction` into the directory printed by `git rev-parse --git-path hooks`, resolved against the repository; AND each hook file SHALL have no extension, use LF line endings only, have no byte order mark, start with the shebang `#!/bin/sh`, and call the Python interpreter by an absolute path written between single quotes (a single quote inside the path is written as `'\''`), with backslashes in the path written as forward slashes; AND the script SHALL pass the absolute live folder path to the guard as an argument and SHALL NOT call `git` to find it; AND the interpreter SHALL run with `-I`.

8. **[AC-8] Runs from PowerShell through Git for Windows**
   WHEN `git commit` or `git push` runs from PowerShell on Windows 11 with Git for Windows, in a repository whose path contains spaces and with an interpreter path that contains spaces, the installed hook SHALL run and its exit status SHALL decide the operation; AND the same hooks SHALL work on Linux.

9. **[AC-9] Commit-type hooks refuse every operation while a rabbit is live**
   WHEN the live list is non-empty or unreadable, `pre-commit`, `pre-merge-commit` and `pre-applypatch` SHALL exit non-zero whatever is staged, including an empty stage, an amend and a merge commit, and SHALL print the live entry names to stderr; AND `git merge --no-ff`, `git cherry-pick` and `git am` run while live SHALL each leave `HEAD` unchanged.

10. **[AC-10] pre-push refuses every push while a rabbit is live**
    WHEN the live list is non-empty, `pre-push` SHALL read every ref-update line on stdin to the end and exit non-zero, including lines that create a ref (remote object name all zeros), delete a ref (local object name all zeros) and push a tag; AND it SHALL refuse when stdin is empty or has malformed lines.

11. **[AC-11] A crash refuses**
    WHEN the guard raises any exception, cannot start because the interpreter or the guard script is missing, or cannot read the live list, the hook SHALL exit non-zero and the operation SHALL NOT proceed; AND the guard SHALL map every unexpected error to exit status 1.

12. **[AC-12] No rabbit live: operations proceed**
    WHEN the live list is readable and empty, every installed hook SHALL exit 0 (or with the status of a chained user hook) and a commit, a merge, a cherry-pick, an `am` and a push SHALL succeed.

13. **[AC-13] Installing is idempotent**
    WHEN installation runs a second time, the hook files SHALL be byte-identical to those after the first run, and no chained user hook SHALL be created from a Red Rabbit hook.

14. **[AC-14] A user hook is chained**
    WHEN a hook file without the Red Rabbit marker line already exists for any of the five hook names, installation SHALL move it to `<name>.redrabbit-user` in the same folder, keeping its content and executable bit; AND WHEN no rabbit is live, the installed hook SHALL run the user hook with the same arguments, the same stdin bytes and the same working directory, and exit with its exit status; AND WHEN a rabbit is live, the user hook SHALL NOT run. Uninstalling SHALL restore every user hook to its original name and delete every Red Rabbit hook, and a test SHALL cover each of the five names.

37. **[AC-37] reference-transaction refuses new commits while live**
    WHEN the live list is non-empty or unreadable and git runs `reference-transaction` in state `prepared`, the hook SHALL read every `<old> <new> <ref>` line from stdin and exit non-zero for any line whose new value is not the zero object name and names a commit not reachable from any tip recorded in the baseline; AND a line whose new value is a strictly validated symbolic ref, `ref:<full refname>` (the form git uses for `git checkout -b`, `git stash branch` and `git symbolic-ref`, for example `<zero-oid> ref:refs/heads/x HEAD`), names a ref and no object, so it SHALL be allowed when the baseline is readable (the refname must start with `refs/`, have no empty component, no `..`, no `@{`, no component starting with `.` or ending with `.` or `.lock`, and no character git bans; the ref field of the line must have no whitespace); AND every ordinary object update in the same transaction SHALL still be validated; AND WHEN the baseline is missing or unreadable while the list is non-empty, it SHALL refuse every non-deletion update, a symbolic-ref line included; AND an update of the pseudo-ref `AUTO_MERGE` to a tree object (git writes one during `git stash branch` and merges; no commit is reachable from it) SHALL be allowed, and a tree under any other ref name SHALL be refused; AND it SHALL exit 0 for the states `committed` and `aborted`, for deletions, and for updates to a commit reachable from the baseline (which includes `git worktree add --detach` at a baseline commit); AND WHEN the list is readable and empty it SHALL exit 0. The effect is that `git commit --no-verify`, `git update-ref`, `git stash`, `git merge`, `git cherry-pick` and `git am` cannot create a ref value that reaches a new commit while a rabbit is live.

38. **[AC-38] Hooks are tested together**
    Every installed hook name SHALL be chained (AC-14), uninstalled, and covered by a test that runs the real git operation that triggers it.

---

### Kiro hook (outer layer)

15. **[AC-15] Hook file, written into the agent worktree only**
    WHEN the engine is about to start an agent in a worktree, it SHALL write `<worktree>/.kiro/hooks/red-rabbit-guard.json` with `version` `v1` and exactly one hook with `trigger` `PreToolUse`, `matcher` `*`, and an action of type `command` whose command is the fail-closed wrapper of AC-18 around the Python interpreter by absolute path with `-I`, the absolute path of the guard script, the absolute live folder path, the absolute heartbeat path (AC-43) and, for agents that may write, the absolute write root; AND the file SHALL be written with `encoding="utf-8"`; AND the engine SHALL NOT write any Kiro hook or agent config into the replay target's own working tree, and SHALL NOT edit any `.gitignore`.

16. **[AC-16] Allowlist from real payloads**
    The guard SHALL hold an allowlist of tool names; AND every name in it SHALL appear in a `tool_name` field of a payload stored as a fixture under `skeleton/tests/fixtures/kiro_payloads/`, copied from the driver capture `captured-payloads.jsonl` (kiro-cli 3.4.0, 18 Nov); AND the allowlist SHALL be exactly `read_file`, `fs_write`, `str_replace` unless a later capture adds a name; AND `execute_pwsh`, every web tool, every MCP tool and every unknown name SHALL NOT be on it.

17. **[AC-17] Decision order and path check**
    The Kiro hook SHALL decide in this order: (1) read stdin and parse the payload; (2) read the live list, and WHEN it is missing or unreadable exit 2 whatever the tool; (3) WHEN it is readable and empty exit 0; (4) WHEN `tool_name` is not on the allowlist exit 2; (5) WHEN `tool_name` is `fs_write` or `str_replace`, resolve `tool_input.path` (a relative path against the payload `cwd`) with symlinks and case normalised, and exit 2 unless it lies under the `--write-root` argument (and exit 2 when no write root was given); (6) otherwise exit 0. The hook SHALL NOT read `command` or any other `tool_input` field, and SHALL NOT match command text.

18. **[AC-18] Fails closed**
    WHEN stdin is empty, is not UTF-8, is not JSON, is not an object, has no string `tool_name`, or any other error occurs, the guard SHALL exit 2; AND the hook command stored in the hook file SHALL be a wrapper (`sh -c` on Linux, `cmd /d /c` on Windows, so it runs the same from PowerShell and `cmd`) that exits 0 only WHEN the guard exits 0 and exits 2 for every other outcome, including a missing interpreter, a missing script and any other non-zero status; AND the wrapper SHALL pass stdin through to the guard.

19. **[AC-19] Preflight before an agent starts**
    See AC-42. The probe SHALL be a payload for a non-allowlisted tool name and SHALL return exit status 2, run through the same hook command string the agent will use.

43. **[AC-43] Heartbeat**
    WHEN the guard runs in `kiro` mode it SHALL write the heartbeat file given by `--heartbeat` on every call, before deciding, and a failure to write SHALL NOT change the decision; AND the engine SHALL delete the heartbeat file after the preflight probe and before starting the agent; AND WHEN the agent run ends and the heartbeat file does not exist, the result SHALL be `DID_NOT_RUN` (the hook never fired).

---

### Agent configs per worktree

20. **[AC-20] Configs written into each agent worktree, hidden through info/exclude**
    WHEN the engine is about to start an agent in a worktree, it SHALL write that agent's config to `<worktree>/.kiro/agents/<name>.json` and the Kiro hook (AC-15) into the same worktree; AND it SHALL add exact-path patterns for these files to the file printed by `git rev-parse --git-path info/exclude` (run in the worktree; not `.gitignore`), once, without duplicates, so `git status --porcelain` stays clean and the hardener's clean-tree check passes; AND these files SHALL NOT be staged or committed, and SHALL NOT be part of any rabbit patch; AND `containment uninstall` SHALL remove those patterns.

21. **[AC-21] Planter**
    The planter config SHALL give the agent read tools and write tools, SHALL carry one allow-only `fs_write` rule on its write root (the package path) and NO deny rule for `fs_write` (a deny rule beats an allow rule and would refuse everything), and SHALL be launched with `--trust-tools=read_file` only so that `fs_write` is not trusted and any write outside the allow rule is refused in non-interactive mode.

22. **[AC-22] Reviewer**
    The reviewer config SHALL give the agent read tools only, SHALL carry no write rule, and SHALL be launched with `--trust-tools=read_file`.

23. **[AC-23] Hardener**
    The hardener config SHALL give the agent read tools and write tools, SHALL carry one allow-only `fs_write` rule on the tests path, SHALL be launched with `--trust-tools=read_file` only, and the engine SHALL start it only in a worktree created from a commit with no patch applied (a clean tree).

24. **[AC-24] No agent has a shell**
    No agent config SHALL list a shell tool, a web tool, `*` or `@builtin` in `tools`; AND each SHALL list `shell` in `excludedTools` and carry the rule `{capability: shell, match: ["*"], effect: deny}`; AND a test SHALL load every generated config and fail when any of these is wrong.

25. **[AC-25] Launch with named trusted tools only**
    WHEN the engine starts an agent, it SHALL pass `--trust-tools=read_file` (never `fs_write`, never a shell name) as an element of an argument list (no `shell=True`); AND it SHALL NOT pass `--trust-all-tools` or `-a` in any form; AND it SHALL pass `encoding="utf-8", errors="replace"`.

26. **[AC-26] An agent run must report**
    WHEN an agent run finishes, the engine SHALL look for a line that starts with `AGENT:` in the output; AND WHEN no such line exists, the result SHALL be `DID_NOT_RUN`, whatever the exit status; AND the prompt of each agent SHALL tell it to print that line last.

42. **[AC-42] One guarded-run context for every agent run**
    Every agent run (planter, reviewer, hardener) SHALL go through one context, `guarded_run`, that in this order: registers a unique live entry (`agent-<name>-<run id>`, with the real worktree path); writes the agent config, Kiro hook and exclude patterns; runs the preflight probe and requires exit 2; deletes the heartbeat file; starts the agent; and removes its entry in a `finally` after the agent process has ended or been killed; AND WHEN the probe does not return 2 the agent SHALL NOT start and the result SHALL be `DID_NOT_RUN`; AND a planter's patched worktree SHALL stay covered by its own `planting-<run id>` entry (AC-5) until the worktree is removed, so the end of the guarded run never leaves a rabbit with an empty list.

---

### Gate environment and remotes

39. **[AC-39] Gate runs with credentials and prompts disabled**
    WHEN the gate runs `pytest` (every run, baseline included), it SHALL pass an environment in which `GIT_TERMINAL_PROMPT=0`, `GIT_ASKPASS` and `SSH_ASKPASS` name a command that always exits non-zero (a generated script in a temporary folder, not in the repository), and and `GIT_ALLOW_PROTOCOL=none` (a value that names no transport, so git refuses file, https, ssh and every other fetch and push) are set; AND every inherited `GIT_CONFIG_KEY_<n>` and `GIT_CONFIG_VALUE_<n>` SHALL be removed and the environment SHALL carry exactly one config entry: `GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=credential.helper`, `GIT_CONFIG_VALUE_0=` (empty); AND the environment SHALL be built by one function that tests cover, including a test that a `git push` run with this environment, against a configured local bare remote, fails and leaves the remote unchanged.

40. **[AC-40] Remote snapshot**
    WHEN a drill starts, the engine SHALL run `git ls-remote <name>` (with a timeout) for every configured remote and store the result, as remote name -> ref -> sha, in the `DrillRecord.remote_snapshot` field (`dict[str, dict[str, str]]`), which the drill record's JSON codec SHALL write and read back unchanged; AND WHEN a remote cannot be queried the drill SHALL refuse to start, naming it; AND `run_headcount` SHALL run a fresh `git ls-remote` for the same remotes, compare it with `DrillRecord.remote_snapshot`, and raise `HeadcountError` naming any remote whose refs changed, or that can no longer be queried.

41. **[AC-41] Stated guarantee**
    The README, design.md and the headcount error text SHALL state the limit from the Threat model: limit: containment checks every local ref, every reflog, the pseudo-refs and the final state of every configured remote; a push by URL to an unconfigured remote, and rabbit code that drops the hardened environment, pushes, and deletes what it pushed before the gate exits, are not detectable locally; a process launched through a system service under another account cannot be attributed to the run; a process started through any other service or broker (on Windows all but WMI and the Task Scheduler; on Linux any broker reached through a filesystem socket outside /run, for example a tmux or editor server under /tmp or the home folder) is not seen and the run keeps its verdict; a process that WMI or the Task Scheduler started and that cannot be proven to belong to the run is left running and the run is answered DID_NOT_RUN; Windows task host processes started by the Task Scheduler are not counted, and the before-and-after file check still covers what they could write to the repository; every run compares the real repository's files before and after, and the headcount compares them with the record made when the drill started; a write after the last file check is not detected. `headcount.LIMIT_TEXT` SHALL be exactly `limit: containment checks every local ref, every reflog, the pseudo-refs and the final state of every configured remote; a push by URL to an unconfigured remote, and rabbit code that drops the hardened environment, pushes, and deletes what it pushed before the gate exits, are not detectable locally; a process launched through a system service under another account cannot be attributed to the run; a process started through any other service or broker (on Windows all but WMI and the Task Scheduler; on Linux any broker reached through a filesystem socket outside /run, for example a tmux or editor server under /tmp or the home folder) is not seen and the run keeps its verdict; a process that WMI or the Task Scheduler started and that cannot be proven to belong to the run is left running and the run is answered DID_NOT_RUN; Windows task host processes started by the Task Scheduler are not counted, and the before-and-after file check still covers what they could write to the repository; every run compares the real repository's files before and after, and the headcount compares them with the record made when the drill started; a write after the last file check is not detected`, and the skeleton README SHALL quote it word for word (a test checks both).

47. **[AC-47] Nothing a gate command starts outlives the gate**
    WHEN the gate runs any command (the collect run and the test run, baseline included), it SHALL run it through one function, `procguard.run_contained`, and every process the command started SHALL be dead before that function returns, so no detached or background child can act after the headcount; AND on Windows the command SHALL run inside a Job Object created with `ctypes` and `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, with breakaway NOT allowed, the process created suspended and assigned to the job before it is resumed, and the job terminated and closed before the function returns; AND the job SHALL be created with the security descriptor `D:P(D;;GA;;;OW)`, so no process (the owner included) can open it by name and only the engine's handle keeps it; AND a live-entry write that fails while a reader holds the entry SHALL keep the process for the next poll instead of stopping the watch, the final write SHALL be retried for up to one second, and a process that still could not be written, or a failed poll, SHALL make `run_contained` raise `ContainError`; AND a live-entry write that fails while the run starts SHALL raise `ContainError` with nothing left running; AND a runner whose own active entry is no longer a small regular file holding the entry it wrote SHALL raise `LiveListError` (so `run_contained` raises `ContainError`), never a parser error; AND on Windows, as a second layer, `run_contained` SHALL take a `CreateToolhelp32Snapshot` process snapshot before and after the run (with a poll thread recording process names while it runs), and any process created during the run that belongs to the current user, is still alive after the job is closed, and whose parent is the WMI provider host (`WmiPrvSE.exe`), the service host that runs the Task Scheduler (matched by the `Schedule` service's process id) or the task host (`taskhostw.exe`), or whose parent chain reaches one of them (the poll thread records pid to parent pid for each process first seen after the watch began, and the walk upward over those links counts as launcher-started), and that is attributed to the run by its command line or its parent chain, together with everything it started, SHALL be killed (after checking its creation time, so a reused pid is never killed) and SHALL make `run_contained` raise `ContainError`, which the gate answers as DID_NOT_RUN; a new process whose parent cannot be named SHALL NOT be killed, because it may be unrelated work on the same desktop; AND on Linux the command SHALL start with `start_new_session=True` and the whole process group SHALL be killed before the function returns; AND on Linux the engine SHALL make itself a child subreaper with `prctl(PR_SET_CHILD_SUBREAPER, 1)` through `ctypes`, record its children (pid and start time from `/proc/<pid>/stat`) before the run, and after the group kill SHALL repeatedly SIGKILL and reap every new process whose parent is the engine until none is found, so a child that left the group with `setsid` or `setpgid` (for example `Popen(start_new_session=True)`) is adopted and killed; one that survives SHALL make `run_contained` raise `ContainError`; AND on Linux the poll thread SHALL also write to the live entry (not to the escape ledger) each child the engine adopted during the run that is in a session other than `os.getsid(0)`, and everything below it, so recovery knows it after a crash; such a process SHALL NOT be killed and SHALL make `run_contained` raise `ContainError`, which the gate answers as DID_NOT_RUN; AND on Linux every command the engine starts while an entry is active SHALL inherit the runner's marker in `RR_LIVE_RUN` (appended after an inherited one), and WHERE cgroup v2 is delegated to the user, SHALL start stopped (`kill -STOP $$` in a `/bin/sh` shim) and SHALL be moved by the runner into a per-run cgroup (`<own cgroup>/redrabbit-run-<pid>-<12 hex>`, recorded in the entry) and only then continued, so it execs inside that cgroup; IF it cannot be moved, the runner SHALL kill it before it execs and `run_contained` SHALL raise `ContainError`; AND on Windows a new process of the current user that is launcher-started in that sense but cannot be attributed SHALL NOT be killed and SHALL make `run_contained` raise `ContainError` (not recorded in the ledger); AND every such containment failure that kills or cannot kill a proven or attributed process SHALL be recorded so that `run_headcount` fails naming it (`procguard.take_escapes`); AND output SHALL be read from temporary files, not pipes, so a child that inherited the output does not hold the call open; AND a timeout SHALL kill the same container and return no result; AND a regression test SHALL start a detached child from rabbit code that sleeps and then writes a marker file, and assert after the gate returns and a longer wait that the marker was never written; AND a Windows-only regression test SHALL start the child through `Invoke-CimMethod -ClassName Win32_Process -MethodName Create` with a delayed marker and assert `ContainError`, a recorded escape and no marker; AND Linux-only regression tests SHALL start the child with `start_new_session=True` and with `os.setpgid(0, 0)` and assert no marker; AND a Linux-only regression test SHALL double-fork with the middle parent exiting at once and assert `ContainError` with the child still alive (the test kills it); AND a Windows-only regression test SHALL have WMI start a `cmd` that starts the worker with `start "" /b python -c "import time; time.sleep(60)"`, stays about one second and exits, while the run's command waits until that `cmd` is gone, and assert `ContainError`, no ledger entry and the worker alive (the test kills it). Remaining limit: a process launched through a system service under another account cannot be attributed to the run; a process started through any other service or broker (on Windows all but WMI and the Task Scheduler; on Linux any broker reached through a filesystem socket outside /run, for example a tmux or editor server under /tmp or the home folder) is not seen and the run keeps its verdict; on Windows the same holds for a process a service starts after the run has ended, and a launcher-started worker whose middle process lived less than one poll (20 ms) is not tied to the launcher; on Linux an adopted child in the engine's own session is not flagged, and a descendant that changes identity between two polls is flagged only when it is in another session.

48. **[AC-48] The guard refuses a path it cannot check by length**
    WHEN the guard (`_guard.py`) derives a path to check on Windows (an include, an alternates entry, a gitfile target, `commondir`, a packed-refs file, a hook, or a link target of the network and device walk) and its absolute spelling, raw or normalized, is at or past 260 characters for a file operation or 256 for a directory listing, it SHALL refuse with `path too long to check safely` before any stat, lstat, listing, readlink or realpath of that path; AND a stat or listing error other than a confirmed absence of a path under the threshold SHALL be a refusal, never "absent"; AND every filesystem call of `_guard.py` SHALL go through one access layer, with no other direct call of a filesystem primitive in the file (checked by parsing the file with `ast`); AND on POSIX the behaviour SHALL be unchanged. Test: `test_git_hardening.py::test_no_direct_filesystem_calls_outside_the_access_layer`, `test_report_g3_longpath_fixes.py`, `test_report_g3_include_fixes.py`.

49. **[AC-49] A gate command inside an outer sandbox has its own PID namespace**
    WHEN the engine runs inside an outer sandbox (`isolate.py --backend bwrap`) whose seccomp filter denies the calls a nested `bwrap --unshare-pid` needs, `procguard.run_contained` SHALL start the command through `redrabbit/pidns_init.py` and SHALL NOT start it in the engine's own PID namespace in any mode; AND (a) the command SHALL be process 2 of a PID namespace that neither the engine nor the guest shim is in, process 1 SHALL be a small init that is not the command, `getppid()` of the command SHALL be 1, and no process id the command can name (a number, or any id `/proc` lists) SHALL reach the engine or the guest shim, so `kill(getppid(), SIGKILL)`, `kill(getppid(), SIGSTOP)` and `kill(2, SIGKILL)` do not touch them; AND (b) the command, its descendants and a process made with `CLONE_PARENT` or by a double fork SHALL stay inside the namespace, the init SHALL report an `escape` when a process is still alive after the command exited, the namespace SHALL be ended so the kernel kills every process left, `run_contained` SHALL record the escape in the ledger (`procguard.take_escapes`) and raise `ContainError`, and the next run SHALL start with nothing alive from the previous one; AND (c) the outer filter SHALL be widened by one rule only: `unshare` whose complete 64-bit first argument is exactly `CLONE_NEWUSER | CLONE_NEWPID` (`0x30000000`) is allowed, every other `unshare`, `clone` with any namespace flag, `clone3`, `setns`, `mount`, `umount2`, `pivot_root` and `chroot` stays denied; AND the command SHALL run under a second filter that denies even that one call, with `no_new_privs`, no capability (`CapEff`, `CapPrm`, `CapAmb` zero after `execve`) and the same denied set plus `clone3`, so the command cannot create a user or mount namespace; AND this mode SHALL be used only after `bwrap` was tried and failed, only when the engine's own `/proc/self/status` shows `NoNewPrivs: 1` and `Seccomp: 2` and `/proc/net/dev` lists only `lo`, and only when a probe command run through `pidns_init.py` reports pid 2, ppid 1, no capability and a denied `unshare`; AND any other host SHALL answer `pid namespace unavailable` (DID_NOT_RUN) as before. Tests: `skeleton/tests/test_procguard_init.py`, `apps/guarddrill/tests/census/test_census_seccomp_unshare.py`, `apps/guarddrill/tests/test_containment_pidns.py` (each Neon reproduction runs inside `isolate.py --backend bwrap`). Remaining limit: the namespace has no network or IPC isolation of its own; it relies on the outer sandbox for both, which the probe reads from the kernel.

---

### Headcount

27. **[AC-27] Counted from the drill record**
    WHEN the headcount decides which rabbits to look for and how many were planted, it SHALL use only the drill record re-read from disk; AND it SHALL NOT read the live list for that purpose.

28. **[AC-28] Live list empty and containment valid after the drill**
    WHEN the headcount runs, it SHALL read the live list; AND WHEN the list is unreadable or non-empty, it SHALL raise `HeadcountError` naming the entries; AND WHEN it returns a report, the live list SHALL be readable and empty and `containment.verify` SHALL pass. A repository with nothing installed therefore raises `HeadcountError`; the 18 existing tests in `skeleton/tests/test_headcount.py` (and any other test that calls `run_headcount`) SHALL be updated to install containment first.

44. **[AC-44] Every ref, reflog and pseudo-ref is enumerated**
    The headcount SHALL start from `git for-each-ref` with no pattern (so `refs/keep/*`, `refs/notes/*`, `refs/stash` and any other namespace are included), the HEAD of every worktree from `git worktree list --porcelain` (detached or not), every stash and stash parent (`^2`, `^3`), every entry of every reflog (the log of each ref and the HEAD log of the main worktree and of every linked worktree, read as `worktrees/<id>/HEAD`), and the pseudo-refs `ORIG_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_HEAD`, `MERGE_HEAD` and `FETCH_HEAD` (every sha in the file) of the main worktree and of every linked worktree where they exist; AND it SHALL test the tree named by `AUTO_MERGE` in every worktree directly; AND WHEN any commit reachable from any of them, or an `AUTO_MERGE` tree, accepts a rabbit patch in reverse, it SHALL report that start point by name (for example `ORIG_HEAD` or `reflog of refs/heads/main`) and raise; AND WHEN `for-each-ref`, `worktree list`, `stash list`, reading the common git dir or reading any reflog exits non-zero, it SHALL raise `HeadcountError` naming the command, because a walk with no start points must not pass.

45. **[AC-45] Worktree lifecycle API**
    `WorktreeManager` SHALL expose `allocate_path()` (a fresh path under `tempfile.mkdtemp()`, never in the repository or under OneDrive), `create(repo, commit, path=...)` that uses that path, and `remove(path, repo)`; AND the live entry SHALL record the allocated path, and a test SHALL assert the path in the entry equals the path `git worktree list` reports; AND `remove` SHALL raise unless `git worktree remove --force` and `git worktree prune` both return 0, the path is absent, and `git worktree list` no longer names it; AND a test SHALL make removal fail for real (an open file handle inside the worktree on Windows; a read-only parent directory on Linux) and assert `remove` raises and the live entry is not unregistered; AND the live entry SHALL be removed only after `remove` returned.

46. **[AC-46] Rabbit ids are validated on load**
    WHEN rabbits are loaded (in `records.py`, where `rabbit_id` is read), each id SHALL match `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` (letters, digits, dot, dash, underscore), and any other id SHALL raise the loader's existing error type; AND so a live entry name `<id>.live` can never be invalid.

---

### Bypass list

29. **[AC-29] Each bypass has a real test that names its layer**
    The repository SHALL hold a bypass list in `skeleton/tests/test_containment_bypass.py` with at least the entries listed in design.md, each with a real test that runs the attempt against a real temporary repository and names the layer that stops it as one of `git hook`, `Kiro hook`, `no agent shell`, `headcount`. The list SHALL include: plain `git commit`; `git commit --no-verify`; `git -c core.hooksPath=<other> commit`; `git -C <dir> commit`; `git.exe commit`; `git   commit` with extra spaces; deleting the live entries then committing; renaming the live folder; `git stash`; `git stash branch`; `git commit-tree` followed by `git update-ref` on a ref outside `refs/heads`; `git merge --no-ff`; `git cherry-pick`; `git am`; a direct `git push`; rabbit code that drops the hardened environment and runs `git push --no-verify` to a configured local bare remote; the same push with the hardened environment kept, which git refuses and leaves the remote unchanged; and `git checkout -b` and `git stash branch`, which succeed while a rabbit is live (the commit that follows is still refused); and a hooks-bypassed commit followed by `git reset --soft HEAD~1`, which leaves every ref at baseline and is found by the headcount through `ORIG_HEAD` and the reflogs.

30. **[AC-30] Every refusal is paired with a clean run**
    WHEN a bypass test asserts a refusal, the same attempt SHALL be run in a repository with no rabbit live and SHALL succeed, so a hook that refuses everything always fails the test.

31. **[AC-31] Real hooks, real repositories**
    Tests of the git hooks SHALL run the installed hook files through real `git` in real temporary repositories, with a local bare repository as the remote for `pre-push` and the remote snapshot, and no mocks of git; AND no test SHALL start `kiro-cli`; AND each Hypothesis test that calls git or pytest SHALL use `@settings(max_examples=10, deadline=None)`; AND a test that runs a hook through `sh` directly SHALL locate `sh.exe` from the Git for Windows install (`git --exec-path`, then `../../bin/sh.exe`, then `../../usr/bin/sh.exe`) because only `Git\cmd` is on `PATH` on this machine, and use plain `sh` on Linux.

---

### Platform and conventions

32. **[AC-32] Platform and I/O**
    The code SHALL run on Windows 11 with PowerShell and on Linux, with Python 3.12 and the standard library only; every `open()` and every file write SHALL pass `encoding="utf-8"` (hook scripts also `newline="\n"`); every subprocess SHALL use an argument list and `encoding="utf-8", errors="replace"` unless it passes bytes; and no worktree SHALL be created inside the repository or under OneDrive.

33. **[AC-33] Package direction**
    The code SHALL live in `skeleton/redrabbit/`; the guard script SHALL import nothing from `redrabbit`, so it still runs when the package cannot be imported; and nothing in `skeleton/` SHALL import from `apps/`.
