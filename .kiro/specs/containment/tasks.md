# Tasks: containment

Each group is independently mergeable and has one to three tasks. Tests sit in the same group as the code they cover. Tests use real `git` in real temporary repositories made with `tempfile.mkdtemp()` and a local bare repository as the remote; no mocks of git. No test starts `kiro-cli`. Any Hypothesis test that calls git or pytest uses `@settings(max_examples=10, deadline=None)`. Do not run `git commit` in the real repository while doing these tasks.

The Kiro facts K1 to K3 (design.md) were captured by the driver in `red-rabbit-driver/p3/capture-facts.md`. They replace the earlier manual capture tasks; there is nothing to capture by hand.

---

## Group 1 — Fixtures and test helpers

### [x] Task 1.1 — Store the captured Kiro payloads as fixtures

Copy `red-rabbit-driver/p3/captured-payloads.jsonl` verbatim to `skeleton/tests/fixtures/captured-payloads.jsonl`. Split the `payload` object of each distinct `tool_name` (`fs_write`, `str_replace`, `read_file`, `execute_pwsh`) into `skeleton/tests/fixtures/kiro_payloads/<tool_name>.json`. Add `skeleton/tests/fixtures/kiro_payloads/README.md` stating kiro-cli 3.4.0, the capture date and facts K1 to K3. Write `skeleton/tests/fixtures/agent_config_shape.json` from K3 (`tools`, `excludedTools`, `permissions.rules` with `capability`, `match`, `effect`; one allow-only `fs_write` rule; a shell deny rule; no `fs_write` deny rule).

Acceptance criteria covered: AC-16, AC-21.

### [x] Task 1.2 — Test helpers

In `skeleton/tests/_gitutil.py` add:

- `find_sh()`: run `git --exec-path`, try `<exec-path>/../../bin/sh.exe` then `<exec-path>/../../usr/bin/sh.exe`, return the first that exists; on Linux return `sh`. Raise a clear error when none is found.
- `make_bare_remote(repo, name="origin")`: create a local bare repository under `tempfile.mkdtemp()` and add it as a configured remote.
- `install_containment(repo)`: call `containment.install(repo)` (available after task 4.1).

Every test that runs a hook script or `sh -c` itself uses `find_sh()`, never a bare `sh`.

Acceptance criteria covered: AC-31.

---

## Group 2 — Live list

### [x] Task 2.1 — Implement `live.py` and its tests

Implement `skeleton/redrabbit/live.py` as designed: `live_dir`, `ensure_live_dir`, `register`, `unregister`, `read_live`, `snapshot_baseline`, `clear_baseline`, `live_rabbit`, `entry_worktree`, `LiveListError`, with the id rule from AC-2.

Write `skeleton/tests/test_live.py`:

- `live_dir` from the main checkout and from a linked worktree returns the same absolute path.
- `register` creates `<id>.live` with valid JSON holding id, worktree, pid and time. Registering the same id twice raises `LiveListError` and the first file is byte-identical.
- `unregister` removes only the named file, returns `False` for an absent name, and leaves other entries.
- Ids with `/`, `\`, `*`, `?`, `..`, a leading dot or a space raise `LiveListError`.
- `read_live` returns `empty`, `live` (also for a stray file or a subfolder) and `unreadable` (folder missing, folder replaced by a file; on Linux a mode-000 folder when not root).
- `snapshot_baseline` writes `baseline.json` beside, not inside, the live folder, listing every ref tip, every worktree HEAD and the stash parents; `read_live` stays `empty` after it.
- `live_rabbit` unregisters on a clean exit and leaves the entry when the body raises.

Write property C-6 in `skeleton/tests/test_containment_properties.py`.

Acceptance criteria covered: AC-1, AC-2, AC-3, AC-4.

### [x] Task 2.2 — `live list` and `live remove` (human-only recovery)

Add `python -m redrabbit live list <repo>` and `live remove <repo> <id>` to `__main__.py`. `remove` validates the id strictly (AC-2 rule, no `.live` suffix, no wildcard or separator), reads the entry's worktree path, and refuses while that path exists or `git worktree list --porcelain` names it. An unreadable entry also refuses.

Tests in `test_live.py`: `list` prints entry names; `remove` removes one entry and leaves the rest; `remove "*"`, `remove "a/b"`, `remove ".x"` and `remove "a.live"` exit non-zero and remove nothing; `remove` of an entry whose worktree still exists (a real linked worktree) exits non-zero and keeps the entry; after `git worktree remove`, `remove` succeeds. Run as `subprocess.run([sys.executable, "-m", "redrabbit", ...], cwd=<skeleton dir>)`.

Acceptance criteria covered: AC-6.

### [x] Task 2.3 — Validate rabbit ids when rabbits are loaded

In `skeleton/redrabbit/records.py`, where `rabbit_id` is read (the rabbit loader), require `re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", id)` and raise the loader's existing error type otherwise.

Tests in `test_records.py`: ids with `/`, `\`, space, `*`, `..`, a leading dot and an empty string are rejected; `AC-3`, `r1.2_x` and a 128-character id load. Existing record tests keep passing.

### [x] Task 2.4 - `remote_snapshot` on `DrillRecord`

In `skeleton/redrabbit/records.py` add `remote_snapshot: dict[str, dict[str, str]] = field(default_factory=dict)` to `DrillRecord` (remote name -> ref -> sha, from `git ls-remote` at drill start). Write it in `drill_record_to_dict`; read it in `drill_record_from_dict`, raising `ValueError` unless it is a dict of dicts with string keys and values, and loading a record with no `remote_snapshot` key as `{}`.

Tests: in `test_records.py`, a record with two remotes round-trips through `json.dumps`/`json.loads` equal to itself, a non-dict, a non-dict inner value and a non-string sha each raise `ValueError`, and a stored record without the key loads with `{}`. In `test_properties.py`, extend the `_drill_records()` strategy to draw `remote_snapshot` so the existing round-trip property (P-8, `back == dr`) covers it.

Acceptance criteria covered: AC-40.

Acceptance criteria covered: AC-46.

---

## Group 3 — Guard script and git hooks

### [x] Task 3.1 — Implement `_guard.py` (git mode, including `reference-transaction`)

Implement `skeleton/redrabbit/_guard.py` git mode as designed: stdlib only, no import from `redrabbit`, `read_live`, `git_main`, and a `__main__` block that maps every exception to exit 1.

Write `skeleton/tests/test_guard_git.py`:

- For `pre-commit`, `pre-push`, `pre-merge-commit` and `pre-applypatch`, `git_main` returns 0 for an empty list and 1 for a non-empty list, an unreadable list and a missing `--live-dir`, whatever the arguments and stdin bytes.
- For `reference-transaction`: `committed` and `aborted` return 0; `prepared` with a deletion returns 0; with an update to a commit reachable from the baseline returns 0; with an update to a commit not reachable (real temporary repository, real `git rev-list`) returns 1; a missing or unreadable baseline returns 1 for a non-deletion; a malformed line or a non-hex object name returns 1; with an empty list returns 0.
- An internal error returns 1.
- `_guard.py` source has no `import redrabbit` and no `from redrabbit` (checked with `ast`).

Acceptance criteria covered: AC-9, AC-10, AC-11, AC-33, AC-37, AC-48.

### [x] Task 3.2 — Implement `githooks.py` and its tests

Implement `HOOK_NAMES` (five hooks), `hooks_dir`, `sh_quote`, `render_hook`, `install`, `uninstall`, `check`, with the install rules from design.md.

Write `skeleton/tests/test_githooks.py`:

- All five files are in the folder printed by `git rev-parse --git-path hooks`, also for an absolute `core.hooksPath`. Each has no extension, no `\r`, no BOM, `#!/bin/sh` first, and the interpreter in single quotes.
- Relative `core.hooksPath` (for example `.husky`) makes `install` raise `ValueError` with the per-worktree message; run the same check from a linked worktree. Nothing is written.
- With the hooks folder inside the working tree and a hook file tracked, `install` raises `ValueError` and every tracked file is byte-identical afterwards.
- Collision: two repositories share one absolute `core.hooksPath` folder; the second `install` raises `ValueError` and the first repository's hooks stay byte-identical.
- `sh_quote` round-trips paths with spaces, `$`, backtick, `"`, `'` and Unicode through a real `find_sh()` `-c 'printf %s <quoted>'`; a newline raises `ValueError`.
- `install` twice gives identical bytes and no `.redrabbit-user` file.
- For each of the five hook names: an existing user hook is moved to `<name>.redrabbit-user`; with the list empty it receives the same arguments and stdin bytes and its exit status (0 and 7) passes through; with a live entry it does not run; `uninstall` restores it byte for byte. `install` refuses when `<name>.redrabbit-user` already exists.
- `check` returns no problems after install and names the hook after one is edited or deleted.

Acceptance criteria covered: AC-7, AC-13, AC-14, AC-35, AC-36, AC-38.

### [x] Task 3.3 — Real git operations through the hooks, and property C-1

In `test_githooks.py` add, in a repository path with spaces and an interpreter wrapper script in a spaced directory:

- With a live entry, each of these fails and `HEAD` is unchanged: `git commit`, `git commit --no-verify`, `git merge --no-ff <branch>`, `git cherry-pick <sha>`, `git am <patch>`, `git stash` (no `refs/stash` appears). With an empty list each succeeds.
- Missing live folder, folder replaced by a file, wrong interpreter path, missing guard script, and a guard that raises each make `git commit` fail.
- `pre-push` against a local bare remote with a live entry refuses a new branch, an update, a deletion (`git push origin :branch`), a tag and a push with nothing new; the bare remote has no new ref after each. With the list empty each succeeds.
- With a live entry, a ref update to a NEW commit (one not reachable from the baseline, made with `git commit-tree`) via `git update-ref refs/keep/new <sha>` is refused and the ref does not exist afterwards; the same update to a commit reachable from the baseline is allowed. With an empty list the new-commit update succeeds.
- `git worktree add --detach <path> <base commit>` run before registration succeeds, and the same command at a baseline-reachable commit is not refused by `reference-transaction` even with an entry live. No test expects `git worktree add --detach` to be refused merely because a rabbit is live.
- On Windows a test runs `git commit` from `powershell -NoProfile -Command` in the spaced path.

Write property C-1 in `test_containment_properties.py`.

Acceptance criteria covered: AC-8, AC-9, AC-10, AC-11, AC-12, AC-37.

---

## Group 4 — Install, verify and the command line

### [x] Task 4.1 — Implement `containment.py`

Implement `install`, `uninstall`, `verify` and `ContainmentError`. `verify` passes only when `githooks.check` is clean, the live folder is a directory and `core.hooksPath` is not relative. Nothing in `replay`, `drill` or `agents` calls `install`.

Tests in `skeleton/tests/test_containment_headcount.py`: `verify` raises on a bare repository with nothing installed, on a deleted hook, on an edited hook, on a deleted live folder; passes after `install`; passes again after `uninstall` then `install`.

Acceptance criteria covered: AC-34, AC-35.

### [x] Task 4.2 — `containment install` and `uninstall` commands

Add `python -m redrabbit containment install <repo>` and `containment uninstall <repo>` to `__main__.py`. Tests run both in a temporary repository: the five hooks appear and disappear, the live folder exists after install, user hooks are restored, a second install changes no bytes, `uninstall` removes the `info/exclude` lines added by agent runs, and no tracked file and no `.gitignore` changes (`git status --porcelain` is empty after install).

Acceptance criteria covered: AC-13, AC-14, AC-34.

---

## Group 5 — Kiro hook

### [x] Task 5.1 — `_guard.py` kiro mode and `kirohook.py`

Implement kiro mode in `_guard.py` as designed (heartbeat first, parse, live list before allowlist, allowlist, path check for `fs_write` and `str_replace`). Implement `kirohook.build_command` (the `sh -c` and `cmd /d /c` wrapper forms), `write` (into an agent worktree only), `exclude` (appends exact patterns to the file from `git rev-parse --git-path info/exclude`), and `preflight`.

Write `skeleton/tests/test_kirohook.py` against the fixtures from task 1.1:

- The written file parses with `version` `v1`, one hook, `trigger` `PreToolUse`, `matcher` `*`, command action; UTF-8 without BOM. `write` refuses a path that is not an agent worktree given by the caller and never touches `.gitignore`.
- The command string runs from a path with spaces through `powershell -NoProfile -Command` and `cmd /d /c` on Windows and `sh -c` on Linux: exit 2 for `execute_pwsh` while an entry exists; 0 for `read_file` while an entry exists; 0 for any tool with an empty list.
- Fail closed: wrong interpreter path, missing guard script and a guard that raises each give exit 2 through the wrapper.
- Allowlist: `ALLOWED_TOOLS <= names in fixtures`; `execute_pwsh`, a made-up web name and a made-up MCP name are denied (exit 2) while live.
- Order: with a missing or unreadable live folder, even `read_file` returns 2.
- Paths: the fixture `fs_write` and `str_replace` payloads return 0 when `--write-root` is their parent folder, 2 when it is a sibling, 2 for `..` escapes, a symlink out of the root (skipped where symlinks are unavailable), a different-case path on Windows that still resolves inside (0), a relative path resolved against `cwd`, and 2 when no `--write-root` is given.
- Changing `command` text (extra spaces, tabs, quotes, `git commit`, `--no-verify`) never changes the exit for a given `tool_name`.
- Empty stdin, invalid UTF-8, `null`, a JSON list, an object without `tool_name`, and `tool_name: 5` all exit 2.
- Heartbeat: every call, including a refused one and a malformed payload, creates the heartbeat file; an unwritable heartbeat path does not change the exit status.
- `exclude`: after it runs, `git status --porcelain` is empty with the files present, `git check-ignore -v` names `info/exclude`, running twice adds no duplicate, and from a linked worktree it edits the shared file.
- `preflight` returns `True` for a working command and `False` for a wrong interpreter path (the wrapper turns that into 2, so the test also asserts the agent would not start: see task 6.3).

Acceptance criteria covered: AC-15, AC-16, AC-17, AC-18, AC-19, AC-20, AC-43.

### [x] Task 5.2 — Property C-2

Write property C-2 in `test_containment_properties.py`: arbitrary bytes on stdin to `kiro_main` and, with `max_examples=10`, to the real wrapper command give only 0 or 2; the decision table holds for generated live states and generated `path` values against a fixed write root.

Acceptance criteria covered: AC-17, AC-18.

---

## Group 6 — Worktree lifecycle and agents

### [x] Task 6.1 — Worktree lifecycle API

In `skeleton/redrabbit/worktree.py` add `allocate_path()`, change `create` to take an optional `path` and no patch, add `apply(path, patch)`, and make `remove` raise `WorktreeRemoveError` unless `git worktree remove --force` and `git worktree prune` both return 0, the path is absent and `git worktree list --porcelain` does not name it.

Update `skeleton/tests/test_worktree.py`: the path from `allocate_path` is under the system temp directory, not in the repository and not under OneDrive; `create` uses it; the path recorded in a live entry equals the path reported by `git worktree list`; `remove` succeeds for a normal worktree; with a real removal failure `remove` raises `WorktreeRemoveError` and a registered live entry is NOT unregistered because the caller unregisters only after `remove` returns. Do not use `git worktree lock`, because `git worktree remove --force` removes locked worktrees. On Windows, hold an open file handle inside the worktree during `remove`. On Linux, make the worktree's parent directory read-only (restore the mode in a `finally`; skip with a stated reason when running as root). Close the handle or restore the mode afterwards and show a second `remove` succeeds. Existing tests keep passing.

Acceptance criteria covered: AC-5, AC-45.

### [x] Task 6.2 — Implement agent specs and configs

Implement `AgentSpec`, `PLANTER`, `REVIEWER`, `HARDENER`, `write_config`, `launch_args`, `parse_agent_line` in `skeleton/redrabbit/agents.py`.

Write `skeleton/tests/test_agents.py`:

- `write_config` into a real agent worktree creates `.kiro/agents/<name>.json`; the config equals the shape fixture from task 1.1.
- Planter and hardener: `tools` is read and write only, exactly one `fs_write` rule, `effect: allow`, matching `<write root>/**`, and no `fs_write` deny rule. Reviewer: `tools` is read only, no `fs_write` rule of any kind.
- For every config: no `shell`, `web`, `*` or `@builtin` in `tools`; `excludedTools` contains `shell`; the rule `{capability: shell, match: ["*"], effect: deny}` is present.
- `launch_args` contains exactly one `--trust-tools=read_file` element for each agent, never `fs_write`, `--trust-all-tools` or `-a`; no element is a shell name.
- `parse_agent_line` finds the last `AGENT:` line; returns `None` for none, for lower-case `agent:` and for text inside a longer word.
- A patch built the way the engine builds rabbit patches does not contain `.kiro` files.

Acceptance criteria covered: AC-21, AC-22, AC-23, AC-24, AC-25, AC-26.

### [x] Task 6.3 — `guarded_run` and lifecycle tests for all three agents

Implement `guarded_run` as designed: `containment.verify`, register `agent-<name>-<run id>` with the real path, write config, hook and exclude lines, preflight (must return 2), delete the heartbeat file, start, kill on timeout, `finally` unregister after the process ended, heartbeat check, `AGENT:` check. The hardener runs only in a clean worktree at a commit with no patch.

Write lifecycle tests in `test_agents.py`, once for each of planter, reviewer and hardener, using a stand-in executable (a Python script that calls the real hook wrapper once with a payload, then prints `AGENT: <name> ok`) and a spy that records `subprocess.run` arguments (list, no `shell=True`, `encoding="utf-8", errors="replace"`):

- While the stand-in runs, the live list holds exactly one unique `agent-<name>-<run id>` entry whose path equals the worktree path; after the run the list is empty.
- Two runs get different entry names.
- A failed preflight (wrong interpreter path) never starts the stand-in and returns `DID_NOT_RUN`; the entry is gone afterwards.
- A stand-in that prints `AGENT:` but never triggers the hook leaves no heartbeat and returns `DID_NOT_RUN`.
- A stand-in with exit status 0 and no `AGENT:` line returns `DID_NOT_RUN`; on timeout, `DID_NOT_RUN` and the entry is removed after the process ended.
- A stand-in that raises leaves nothing behind: the entry is removed in `finally`.
- `guarded_run` refuses before registering when `containment.verify` fails.
- The hardener refuses to start in a worktree that has a patch applied.
- After each run `git status --porcelain` in the agent worktree is empty (config and hook hidden through `info/exclude`).

Acceptance criteria covered: AC-5, AC-19, AC-20, AC-26, AC-42, AC-43.

---

## Group 7 — Gate environment and remotes

### [x] Task 7.1 — Hardened gate environment

Implement `skeleton/redrabbit/gateenv.py` with `build_gate_env(base, scratch)` and use it for every `pytest` subprocess in `gate.py` (baseline run included).

Tests in `skeleton/tests/test_gateenv.py`: the result has `GIT_TERMINAL_PROMPT=0`, `GIT_ASKPASS` and `SSH_ASKPASS` pointing at a script that exits non-zero when run, and `GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=credential.helper`, `GIT_CONFIG_VALUE_0=` empty; the script is under the scratch folder; `base` is not modified; a child process run with this environment sees these values and `git config credential.helper` reports empty inside it; the gate passes the environment (checked by a gate run whose test prints its environment).

Acceptance criteria covered: AC-39.

### [x] Task 7.2 — Remote snapshot

In `containment.py` implement `snapshot_remotes(repo, names=None)` returning `dict[str, dict[str, str]]` (remote name -> ref -> sha) and `diff_remotes` (`git remote`, then `git ls-remote <name>` per remote with a 30 second timeout, engine's normal environment).

Tests in `test_containment_headcount.py` with a real local bare remote: a snapshot of two remotes matches itself and has the `{name: {ref: sha}}` shape; `names=` limits the query to those remotes; after a push to one remote, `diff_remotes` names that remote; a remote whose path is deleted makes `snapshot_remotes` raise naming it; a repository with no remote gives an empty snapshot. Add a test that states the limit: a push by URL to a bare repository that is not configured as a remote changes nothing in the snapshot (documented, asserted as the known gap).

Acceptance criteria covered: AC-40, AC-41.

---

## Group 8 — Engine wiring and headcount

### [x] Task 8.1 — Drill and replay wiring

Change `drill.run_gate_with_baseline` to the lifecycle in design.md: `allocate_path`, `snapshot_baseline` (when the list is empty), `create` at the base commit, `register` with the allocated path, `apply` the patch, run the gate with the hardened environment, `remove` in `finally`, `unregister` only after `remove` returned (and `clear_baseline` when the list is empty). Change `replay` to call `containment.verify` first and exit with the install hint when it fails, to store `snapshot_remotes(repo)` in `DrillRecord.remote_snapshot` before the first worktree is allocated (refusing on a remote that cannot be queried), and to edit no file of the target.

Update `test_gate_baseline.py` and `test_replay.py` only where the install or the entries change an assertion. Tests in `test_containment_headcount.py`:

- `replay` on a repository with nothing installed exits non-zero and creates no worktree.
- During a patched gate run a spy shows an entry exists, with the same path as `git worktree list`, whenever the patch is applied; the entry exists before the patch is applied and after `create`.
- If `remove` raises, the entry is still present.
- After a successful replay the live list is empty and `git status --porcelain` of the target is empty.
- A gate stand-in that attempts `git commit` during the run is refused.

Acceptance criteria covered: AC-5, AC-34, AC-45.

### [x] Task 8.2 — Headcount change in `skeleton/redrabbit/headcount.py`

Stage 2 change list for `skeleton/redrabbit/headcount.py`:

- In `_start_points`, replace the `for-each-ref` call that passes `refs/heads` and `refs/tags` with `git for-each-ref --format=%(refname)%09%(objectname)` and no pattern.
- Add the HEAD of every worktree from `git worktree list --porcelain` (detached or not) to the start points, replacing the single repository `HEAD` lookup.
- Keep the stash parents (`^2`, `^3`) and peel each object with `^{commit}`, skipping non-commits.
- In `run_headcount`, after the worktree check: `live.read_live`, `containment.verify`, and a fresh `containment.snapshot_remotes(repo, names=record.remote_snapshot.keys())` compared with `record.remote_snapshot` through `containment.diff_remotes`; each raises `HeadcountError` with the limit text from AC-41.
- Counts, rabbit list and patches still come only from the `DrillRecord`.

Tests in `test_containment_headcount.py`:

- An empty list with valid containment passes. A leftover entry raises naming it. A missing live folder raises. A deleted hook raises.
- A drill whose live list is emptied by hand still fails when a rabbit reaches a ref or the counts differ.
- A rabbit that exists only in `refs/keep/x`, `refs/notes/x`, `refs/stash` or `refs/remotes/origin/x` raises naming that ref; a rabbit reachable only from a linked worktree's detached HEAD raises.
- A push to a configured remote after the snapshot raises naming the remote: the `DrillRecord` carries `remote_snapshot` from drill start and the headcount compares it with a fresh `git ls-remote`. An unchanged remote passes; a remote that can no longer be queried raises naming it; a record with an empty `remote_snapshot` passes.

Write properties C-3 and C-4 in `test_containment_properties.py`.

Acceptance criteria covered: AC-27, AC-28, AC-40, AC-44.

### [x] Task 8.3 — Update the existing headcount tests

AC-28 makes a repository with nothing installed raise, which breaks the 18 existing tests in `skeleton/tests/test_headcount.py`. Update each to call `install_containment(repo)` (task 1.2) right after the repository is created, and to set `DrillRecord.remote_snapshot` (from `snapshot_remotes`) where the headcount expects one. Do the same for any other test that calls `run_headcount` (check `test_replay.py`, `test_gate_baseline.py`, `test_properties.py`). Assertions about counts, refs and worktrees stay the same.

Acceptance criteria covered: AC-28.

---

## Group 9 — Bypass list

### [x] Task 9.1 — Bypass table and tests

Write `skeleton/tests/test_containment_bypass.py` with the rows from design.md (1 to 13, including 2b and 7b) as one table (`name`, `layer`, `attempt`, `check`). Each row runs the attempt with a live entry and asserts what its layer does, then runs the same attempt with no live entry and asserts it succeeds.

- Rows 1, 2, 4, 5, 11, 12 assert git refuses and `HEAD` or the bare remote did not change. Row 4 runs once against the main checkout and once against a linked worktree.
- Rows 2b, 3 use `-c core.hooksPath=<empty folder>`; the commit lands and `run_headcount` raises naming the branch.
- Row 6 sends `execute_pwsh` payloads with spacing, tab and quote variants of `git commit` and asserts exit 2 for each, and asserts the real `git    commit` is refused by the git hook.
- Row 7: apply a rabbit patch to the working tree, delete the entries by glob (`live/*`), leaving an empty readable folder, commit (allowed), and expect `run_headcount` to raise `HeadcountError`. Row 7b renames the folder (and, separately, deletes it); the git hook refuses the commit.
- Row 8: `git stash` with hooks active is refused and `refs/stash` does not exist; with `-c core.hooksPath=<empty>` the stash lands and the headcount raises naming `refs/stash`.
- Row 9: after `git stash branch`, assert the change is uncommitted (`git status --porcelain` shows it modified and `HEAD`'s tree has no rabbit); `git commit --no-verify` is refused by `reference-transaction` while live; with hooks bypassed, the headcount raises.
- Row 10: `git commit-tree` alone creates no ref and the headcount finds nothing; `git update-ref refs/keep/x <sha>` with hooks active is refused; with `-c core.hooksPath=<empty>` it lands and the headcount raises naming `refs/keep/x`.
- Row 13: a gate stand-in run through `gateenv.build_gate_env` builds a commit with `git commit-tree` (no local ref changes), then runs `git push --no-verify origin <sha>:refs/heads/leak` to a configured local bare remote; the push succeeds, no local ref changed, and `run_headcount` raises naming the remote. The test also asserts the child saw `GIT_TERMINAL_PROMPT=0`.
- A meta-test asserts each row names exactly one of `git hook`, `Kiro hook`, `no agent shell`, `headcount`, has a clean pair, and that the table includes every entry listed in AC-29. Another asserts every generated agent config has no shell tool and the Kiro hook refuses `execute_pwsh` (layer `no agent shell`).

Acceptance criteria covered: AC-29, AC-30, AC-31.

### [x] Task 9.2 — Property C-5

Write property C-5 in `test_containment_properties.py`: a generated rabbit and a generated bypass drawn from hooks-bypassed `commit`, `commit-tree` plus `update-ref` on a generated ref outside `refs/heads`, `stash`, and a `commit-tree` push to a configured bare remote end with a ref or remote ref that reaches the rabbit, and `run_headcount` raises `HeadcountError`.

Acceptance criteria covered: AC-29.

---

## Group 10 — Docs and final run

### [x] Task 10.1 — Re-exports and README

Export `live`, `githooks`, `containment`, `kirohook`, `agents`, `gateenv` entry points from `redrabbit/__init__.py` where `skeleton-core` exports its own. Update `skeleton/README.md` with: the layers table, the Background rules, the threat model including rabbit code run by pytest, the stated guarantee ("configured remotes and every local ref"; a push by URL to an unconfigured remote cannot be detected locally), the explicit install commands, the residual risk (a Kiro hook that cannot start is treated by Kiro as no block, covered by preflight, heartbeat and no agent shell), and the `live list|remove` human-only recovery commands.

Acceptance criteria covered: AC-32, AC-33, AC-41.

### [ ] Task 10.2 — Full test run

Run `.venv\Scripts\python.exe -m pytest skeleton/tests/ -v` (the existing `.venv`; install nothing). Confirm zero failures and zero collection errors, that the Windows PowerShell and `cmd` hook tests ran rather than skipped, and that `git log` in the real repository shows no new commit made by the tests. Fix only what the new tests expose.

Acceptance criteria covered: all (final verification).


---

## Group 11 - Review fixes (commits 43c943b..6b87e96)

### [x] Task 11.1 - Transport block and stated limit (review item 1)

`gateenv.build_gate_env` sets `GIT_ALLOW_PROTOCOL=none`. Test: with a configured local bare remote, `git push` run with the gate env fails and the remote is unchanged. Bypass row 13 now drops the hardened environment before pushing; a standalone test covers the push with the environment kept. Narrow the guarantee in requirements.md (Threat model, AC-39, AC-41), design.md, the README and the headcount error text.

Acceptance criteria covered: AC-39, AC-41, AC-29.

### [x] Task 11.2 - Gate children do not outlive the gate (review item 2)

Add `procguard.run_contained` (Windows Job Object with kill-on-close and no breakaway, process created suspended and assigned before it runs; Linux new session and process-group kill; output through temporary files) and call it from `SeededPytestGate._invoke`. Regression test: a detached child started by rabbit code sleeps then writes a marker; after the gate returns and a longer wait the marker does not exist.

Acceptance criteria covered: AC-47.

### [x] Task 11.3 - Drill verifies containment (review item 3)

`drill.run_gate_with_baseline` calls `containment.verify(repo)` before allocating a path or creating the baseline worktree. Test: on an uninstalled repository it raises before `WorktreeManager.allocate_path` or `create` is called.

Acceptance criteria covered: AC-35.

### [x] Task 11.4 - Exactly one gate config entry (review item 4)

`build_gate_env` removes every inherited `GIT_CONFIG_KEY_<n>` and `GIT_CONFIG_VALUE_<n>` and sets exactly `GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=credential.helper`, `GIT_CONFIG_VALUE_0=` (empty). `test_gateenv.py` updated.

Acceptance criteria covered: AC-39.

### [x] Task 11.5 - Symbolic-ref lines in reference-transaction (review item 5)

`_guard.py` allows a strictly validated `ref:<full refname>` new value when the baseline is readable, keeps validating every ordinary update in the same transaction, and allows a tree written to `AUTO_MERGE`. Bypass row 9 runs `git stash branch` with hooks on and still shows `commit --no-verify` refused.

Acceptance criteria covered: AC-37, AC-29.

### [x] Task 11.6 - One path per interpreter (review item 6)

`githooks.canonical_python` (`os.path.realpath`, then `os.path.normcase`) is applied in install and check. Test: several spellings of one executable install and verify as equal.

Acceptance criteria covered: AC-35, AC-7.

### [x] Task 12.1 - Processes that leave the job or the group (cold review finding 1)

`procguard.run_contained` keeps the Job Object (Windows) and the process group (Linux) as the first layer and adds a second. Windows: a `CreateToolhelp32Snapshot` before and after the run, a poll thread that records process names while it runs, and the pid of the `Schedule` service; a live process of the current user created during the run whose parent is `WmiPrvSE.exe`, the Schedule service host or `taskhostw.exe` is killed with what it started (after its creation time is checked again) and the call raises `ContainError`. Linux: `prctl(PR_SET_CHILD_SUBREAPER, 1)` through `ctypes`; after the group kill every new process whose parent is the engine is killed and reaped until none is left, and one that survives raises `ContainError`. Each failure is recorded and `run_headcount` fails naming it (`procguard.take_escapes`). `SeededPytestGate` answers DID_NOT_RUN on `ContainError`. Tests: a Windows-only `Invoke-CimMethod Win32_Process Create` child with a delayed marker; Linux-only children started with `start_new_session=True` and `os.setpgid(0, 0)`; the gate's DID_NOT_RUN on `ContainError`; the headcount failing on a recorded escape. The remaining limit (a process launched through a system service under another account cannot be attributed) is stated in AC-41, AC-47, design.md, the README and `LIMIT_TEXT`.

Acceptance criteria covered: AC-47, AC-41.

### [x] Task 12.2 - Reflogs, pseudo-refs and failing listings in the headcount (cold review findings 2 and 13)

`headcount._start_points` adds every reflog entry (each ref's log, and the HEAD log of the main worktree and of every linked worktree as `worktrees/<id>/HEAD`), `ORIG_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_HEAD`, `MERGE_HEAD` and `FETCH_HEAD` of every worktree, and tests the `AUTO_MERGE` tree directly. `for-each-ref`, `worktree list`, `stash list`, the git-dir read and every reflog read raise `HeadcountError` on a non-zero exit. Bypass row 14 (hooks-bypassed commit, then `reset --soft HEAD~1`) expects `HeadcountError` naming `ORIG_HEAD` and the reflog, and property C-5 draws it. `LIMIT_TEXT` uses the AC-41 wording word for word, and a test checks the skeleton README holds it.

Acceptance criteria covered: AC-44, AC-41, AC-29.

### [x] Task 12.3 - A gate command inside an outer sandbox gets its own PID namespace (Neon review of 9ebbb67)

`procguard._start_posix` keeps `bwrap --unshare-pid` first. Where that probe fails and the engine is inside an outer sandbox (`NoNewPrivs 1`, a seccomp filter, only `lo`), it starts the command through `redrabbit/pidns_init.py`: `unshare(CLONE_NEWUSER | CLONE_NEWPID)`, a namespace init as process 1, the command as process 2 under its own seccomp filter (no namespace call, no `mount`, `chroot` or `clone3`), `no_new_privs` and no capability. The init reports `ok` or `escape` through a pipe; `escape` makes `run_contained` record the escape and raise `ContainError`. `guarddrill/linuxiso/seccomp.py` allows `unshare` for exactly `0x30000000` and nothing else; `digests.json` is updated. Tests: the three Neon reproductions (CLONE_PARENT adoption, `kill(getppid())` with SIGKILL and SIGSTOP at `timeout=1`, `kill(2, SIGKILL)`) inside `isolate.py --backend bwrap`, each failing on 9ebbb67 and passing here; user and mount namespace creation denied from the command; the outer filter allows exactly the pair. The README contained recipe runs unchanged and returns real verdicts.

Acceptance criteria covered: AC-49, AC-47.

## Group 13 - Kiro rewrite of `githooks.py`

### [x] Task 13.1 - Specify the integrity record, the verifier and the exact refusals

Add AC-50 and the design section "Integrity record, verifier and check (AC-50)", from the behaviour the frozen tests pin (`test_githooks.py`, `test_githooks_exec_path.py`, `test_githookgate.py`, `test_containment_*.py`, `test_kirohook*.py`, `test_hookreplay_platform.py`).

Acceptance criteria covered: AC-50, AC-35.

### [x] Task 13.2 - Rewrite `skeleton/redrabbit/githooks.py` from this spec

Rewrite the module in place, keeping every public name, signature, return shape, message and refusal that callers and tests use. No test file changes. Every test file that imports the module or its callers passes on Windows and in WSL, and the docs `--check` result is unchanged.

Acceptance criteria covered: AC-50, AC-7, AC-13, AC-14, AC-35, AC-36.

### [x] Task 13.3 - Fix round 1 of the githooks rewrite (Astra review HOOKS R1)

Tests first, in a new file `skeleton/tests/test_githooks_round1.py`; each fails on `84d18c9`. Restore `VERIFIER` to the bytes of `e8cdb50` and check hooks installed by that release's module with this one. Make install all-or-nothing (stage, then move, then the live folder, then the record; undo on any failure; descriptors closed). Refuse links and name-surrogate reparse points at every mutation and check, compare file identity just before each move, refuse an orphaned `<name>.redrabbit-user`, and let uninstall delete only this repository's marked hooks. Derive the runtime paths check opens, read files bounded and regular-only, cap the record's size and nesting, report instead of raising, and refuse a drive-relative `core.hooksPath`. Rewrite the bodies the review found copied from `e8cdb50`.

Acceptance criteria covered: AC-50, AC-35, AC-36, AC-14.

### [x] Task 13.4 - Fix round 2 of the githooks rewrite (Opus review HOOKS R2)

Tests first, in a new file `skeleton/tests/test_githooks_round2.py`; each fails on `473ef5f`. Install refuses a record that is a link or reparse point, uninstall leaves it in place, the venv configuration and the guard source are read under the hook cap, and check hashes every regular recorded file before the probe runs, reporting only those the probe also reports.

Acceptance criteria covered: AC-50.

